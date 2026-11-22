"""machine: the durable shape of a decision model's verdict on a Review case.

A verdict is evidence about a model's judgement, never authority. This layer owns the pinned
contract that describes verdicts, the identity of a verdict submission (so a replay is
recognised), and the durable verdict ledger. Nothing here decides anything: the module turns
a verdict into an ordinary decision, transaction, and receipt."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from assay_wiki.contract.validate import validate_payload
from assay_wiki.domain.layout import VaultLayout
from assay_wiki.errors import ContractViolation

from .fsio import atomic_write_text
from .ids import id_path
from .jsonio import loads as json_loads

MACHINE_CONTRACT: str = "machine.json"
VERDICT_SCHEMA: str = "schemas/verdict.schema.json"
VERDICT_RECORD_SCHEMA: str = "schemas/verdict_record.schema.json"

OUTCOME_APPLIED: str = "applied"
OUTCOME_HELD: str = "held"
OUTCOME_REJECTED: str = "rejected"
OUTCOME_DISAGREED: str = "disagreed"
OUTCOME_STALE: str = "stale"
OUTCOME_REFUSED: str = "refused"

RECORDED_OUTCOMES: tuple[str, ...] = (
    OUTCOME_APPLIED,
    OUTCOME_HELD,
    OUTCOME_REJECTED,
    OUTCOME_DISAGREED,
    OUTCOME_STALE,
    OUTCOME_REFUSED,
)

EMITTED_CODES: tuple[str, ...] = (
    "MACHINE_APPLIED",
    "MACHINE_HELD",
    "MACHINE_REJECTED",
    "MACHINE_REPLAYED",
    "MACHINE_TIER_APPLIED",
    "MACHINE_CEILING_KEPT",
    "MACHINE_DISAGREEMENT_QUEUED",
    "MACHINE_SCOPE_EXCEEDED",
    "MACHINE_DISABLED",
    "MACHINE_CASE_STALE",
    "MACHINE_TIER_REFUSED",
    "MACHINE_VERDICT_INVALID",
    "MACHINE_CASE_UNKNOWN",
    "MACHINE_HUMAN_ONLY",
    "MACHINE_RECORD_INVALID",
)


@dataclass(frozen=True)
class MachineRules:
    """The pinned machine-review contract, read once and held in memory."""

    verdicts: Mapping[str, str]
    ceiling: str
    human_only: tuple[str, ...]
    max_per_run: int
    model_name_pattern: str
    model_version_pattern: str
    rationale_min: int
    rationale_max: int
    confidence_min: float
    confidence_max: float
    verdict_folder: str
    disagreement_case: str
    actor_prefix: str


def machine_rules(contract_dir: Path) -> MachineRules | None:
    """Read and check the pinned machine-review contract."""
    path = contract_dir / MACHINE_CONTRACT
    try:
        payload = json_loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    verdicts = payload.get("verdicts")
    bounds = payload.get("rationale_bounds")
    confidence = payload.get("confidence_bounds")
    if (
        not isinstance(verdicts, dict)
        or not isinstance(bounds, list)
        or len(bounds) != 2
        or not isinstance(confidence, list)
        or len(confidence) != 2
    ):
        return None
    return MachineRules(
        verdicts={str(key): str(value) for key, value in verdicts.items()},
        ceiling=str(payload.get("ceiling_tier", "silver")),
        human_only=tuple(str(item) for item in payload.get("human_only_kinds", ())),
        max_per_run=int(payload.get("max_verdicts_per_run", 8)),
        model_name_pattern=str(payload.get("model_name_pattern", "")),
        model_version_pattern=str(payload.get("model_version_pattern", "")),
        rationale_min=int(bounds[0]),
        rationale_max=int(bounds[1]),
        confidence_min=float(confidence[0]),
        confidence_max=float(confidence[1]),
        verdict_folder=str(payload.get("verdict_folder", "data/machine/verdicts")),
        disagreement_case=str(payload.get("disagreement_case", "contradiction")),
        actor_prefix=str(payload.get("actor_prefix", "machine")),
    )


def verdict_id_for(payload: Mapping[str, Any]) -> str:
    """Identify one verdict submission by its exact content."""
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
    return "mv-" + digest[:16]


def verdict_ids_for(payloads: Sequence[Mapping[str, Any]]) -> str:
    """Identify a whole submission, so a repeated batch is recognised."""
    digest = hashlib.sha256(json.dumps(list(payloads), sort_keys=True).encode("utf-8")).hexdigest()
    return digest[:16]


def actor_for(rules: MachineRules, model: Mapping[str, Any]) -> str:
    """Name the model as the actor: provenance, never authority."""
    return rules.actor_prefix + ":" + str(model.get("name", ""))


def verdict_folder_for(layout: VaultLayout, rules: MachineRules) -> Path:
    """The durable ledger of verdicts the machine has produced."""
    return layout.root / rules.verdict_folder


def save_verdict(
    folder: Path,
    verdict_id: str,
    record: Mapping[str, Any],
    schema: Mapping[str, Any],
) -> Path:
    """Write one verdict record, refusing to write one that breaks the contract."""
    problems = validate_payload(dict(record), schema)
    if problems:
        raise ContractViolation(
            "machine verdict record is invalid: " + "; ".join(str(item) for item in problems[:4]),
            hint="Report it: the verdict ledger is a contract failure.",
        )
    folder.mkdir(parents=True, exist_ok=True)
    path = id_path(folder, verdict_id)
    atomic_write_text(path, json.dumps(record, indent=2, sort_keys=True) + chr(10))
    return path


def load_verdicts(folder: Path, schema: Mapping[str, Any]) -> tuple[dict[str, Any], ...]:
    """Read every verdict record that satisfies the contract, in id order."""
    if not folder.is_dir():
        return ()
    found: list[dict[str, Any]] = []
    for path in sorted(folder.glob("*.json")):
        try:
            payload = json_loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(payload, dict) or validate_payload(payload, schema):
            continue
        found.append(payload)
    return tuple(found)


def broken_verdicts(folder: Path, schema: Mapping[str, Any]) -> tuple[str, ...]:
    """Name the verdict records that no longer satisfy the contract."""
    if not folder.is_dir():
        return ()
    broken: list[str] = []
    for path in sorted(folder.glob("*.json")):
        try:
            payload = json_loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            broken.append(path.name)
            continue
        if not isinstance(payload, dict) or validate_payload(payload, schema):
            broken.append(path.name)
    return tuple(broken)


def verdict_record_for_plan(folder: Path, verdict_id: str) -> dict[str, Any] | None:
    """Return the recorded outcome of a verdict, if it was ever recorded."""
    path = id_path(folder, verdict_id)
    if not path.is_file():
        return None
    try:
        payload = json_loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def new_verdict(
    *,
    verdict_id: str,
    case_id: str,
    submission: str,
    verdict: str,
    model: Mapping[str, Any],
    invoker: str,
    confidence: float,
    rationale: str,
    revision: int,
    etag: str,
    stamps: Mapping[str, Any],
) -> dict[str, Any]:
    """The ledger shape of one verdict, before any outcome is known."""
    return {
        "schema_version": "1",
        "verdict_id": verdict_id,
        "case_id": case_id,
        "submission": submission,
        "verdict": verdict,
        "model": dict(model),
        "invoker": invoker,
        "confidence": confidence,
        "rationale": rationale,
        "revision": revision,
        "etag": etag,
        "outcome": "",
        "decision_id": "",
        "receipt_id": "",
        "tier_before": "",
        "tier_after": "",
        "tier_actor": "",
        "tier_receipt_id": "",
        "case_opened": "",
        "stamps": dict(stamps),
    }


def write_verdict_fields(record: dict[str, Any], **fields: Any) -> dict[str, Any]:
    """Fill the outcome fields of a verdict record."""
    updated = dict(record)
    for key, value in fields.items():
        updated[key] = value
    return updated
