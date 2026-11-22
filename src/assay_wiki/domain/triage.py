"""Triage: the declared rules that bound a backlog into batches, and the ledger of what cleared.

Risk is a function of case facts the contract names — never a model, never a clock. A batch
plan binds a human's bulk decision to the exact case revisions they saw; the batch record names
the decisions and receipts it produced, and is a ledger entry, not a second authority.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from assay_wiki.contract.validate import validate_payload
from assay_wiki.errors import ContractViolation

from .fsio import atomic_write_text
from .ids import id_path
from .jsonio import loads as json_loads

NL = chr(10)

TRIAGE_CONTRACT = "triage.json"
BATCH_SCHEMA = "batch.schema.json"
HUMAN_FIELDS = "human_fields.json"
REVIEW_ACTIONS = "review_actions.json"

OUTCOME_APPLIED = "applied"
OUTCOME_REPLAY = "replay"
OUTCOME_STALE = "stale"
OUTCOME_REFUSED = "refused"

EMITTED_CODES: tuple[str, ...] = (
    "TRIAGE_PLANNED",
    "TRIAGE_APPLIED",
    "TRIAGE_PARTIAL",
    "TRIAGE_NOTHING_NEW",
    "TRIAGE_REPLAYED",
    "TRIAGE_ITEM_STALE",
    "TRIAGE_ITEM_REFUSED",
    "TRIAGE_EXCEPTION_QUEUED",
    "TRIAGE_CLUSTER_EMPTY",
    "TRIAGE_BATCH_TOO_LARGE",
    "TRIAGE_PLAN_STALE",
    "TRIAGE_PLAN_REQUIRED",
    "TRIAGE_PLAN_UNKNOWN",
    "TRIAGE_ACTION_NOT_ALLOWED",
    "TRIAGE_NO_CASES",
    "TRIAGE_RECORD_INVALID",
)


@dataclass(frozen=True, slots=True)
class TriageRules:
    """What the pinned triage contract says a batch is, and what must stay individual."""

    cluster_keys: tuple[str, ...]
    folder_depth: int
    batch_bound: int
    queue_bound: int
    exception_kinds: tuple[str, ...]
    deferral_limit: int
    evidence_limit: int
    kind_weights: Mapping[str, int]
    per_deferral: int
    per_evidence: int
    attested_target: int
    protected_target: int
    batch_folder: str
    plan_folder: str
    batch_prefix: str


def triage_rules(contract_dir: Path) -> TriageRules | None:
    """Read the pinned triage contract; a malformed one is named, not guessed."""
    try:
        payload = json_loads((contract_dir / TRIAGE_CONTRACT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    weights = payload.get("risk_weights")
    if not isinstance(weights, dict):
        return None
    kinds = weights.get("kind")
    return TriageRules(
        cluster_keys=tuple(str(item) for item in payload.get("cluster_keys", ())),
        folder_depth=int(payload.get("folder_depth", 2) or 2),
        batch_bound=int(payload.get("batch_bound", 0) or 0),
        queue_bound=int(payload.get("queue_bound", 0) or 0),
        exception_kinds=tuple(str(item) for item in payload.get("exception_kinds", ())),
        deferral_limit=int(payload.get("deferral_limit", 0) or 0),
        evidence_limit=int(payload.get("evidence_limit", 0) or 0),
        kind_weights={str(k): int(v) for k, v in (kinds or {}).items()}
        if isinstance(kinds, dict)
        else {},
        per_deferral=int(weights.get("per_deferral", 0) or 0),
        per_evidence=int(weights.get("per_evidence", 0) or 0),
        attested_target=int(weights.get("attested_target", 0) or 0),
        protected_target=int(weights.get("protected_target", 0) or 0),
        batch_folder=str(payload.get("batch_folder", "")),
        plan_folder=str(payload.get("plan_folder", "")),
        batch_prefix=str(payload.get("batch_id_prefix", "bt-")) or "bt-",
    )


def load_contract(contract_dir: Path, name: str) -> Mapping[str, Any] | None:
    """Read one contract document the triage rules consult, or name its absence."""
    try:
        payload = json_loads((contract_dir / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def folder_of(target: str, depth: int) -> str:
    """The user's folder a case points at, to the declared depth."""
    parts = [part for part in target.split("/") if part and part != "."]
    if depth > 0:
        parts = parts[:depth]
    return "/".join(parts)


def lane_of(human_fields: Mapping[str, Any] | None, kind: str) -> str:
    """The derived lane of a case type; an unregistered type has no lane."""
    if not human_fields:
        return ""
    lanes = human_fields.get("lanes") or {}
    return str(lanes.get(kind, ""))


def risk_score(
    kind: str,
    deferrals: int,
    evidence: int,
    attested: bool,
    protected: bool,
    rules: TriageRules,
) -> int:
    """Rank a case by declared facts only: no model, no clock, no inference."""
    score = int(rules.kind_weights.get(kind, 0))
    score += rules.per_deferral * max(0, deferrals)
    score += rules.per_evidence * max(0, evidence)
    if attested:
        score += rules.attested_target
    if protected:
        score += rules.protected_target
    return score


def is_exception(kind: str, deferrals: int, evidence: int, rules: TriageRules) -> str:
    """Name why a case must be read individually, or the empty string."""
    if kind in rules.exception_kinds:
        return "case type " + kind
    if rules.deferral_limit > 0 and deferrals > rules.deferral_limit:
        return "deferred " + str(deferrals) + " times"
    if rules.evidence_limit > 0 and evidence > rules.evidence_limit:
        return "carries " + str(evidence) + " pieces of evidence"
    return ""


def cluster_id(kind: str, lane: str, folder: str, members: Sequence[str]) -> str:
    """Identify one cluster by its keys and its exact membership."""
    payload = {"kind": kind, "lane": lane, "folder": folder, "members": sorted(members)}
    return (
        "cl-" + hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:16]
    )


def plan_id_for(items: Sequence[Mapping[str, Any]]) -> str:
    """Bind a plan to the exact cases, revisions, and ETags it names."""
    payload = [
        [str(item["case_id"]), int(item["revision"]), str(item["etag"])]
        for item in sorted(items, key=lambda item: str(item["case_id"]))
    ]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def batch_id_for(plan_id: str) -> str:
    return (
        "bt-"
        + hashlib.sha256(
            json.dumps({"plan_id": plan_id}, sort_keys=True).encode("utf-8")
        ).hexdigest()[:16]
    )


def batch_folder_for(root: Path, rules: TriageRules) -> Path:
    return root / rules.batch_folder


def plan_folder_for(root: Path, rules: TriageRules) -> Path:
    return root / rules.plan_folder


def save_plan(root: Path, rules: TriageRules, plan: Mapping[str, Any]) -> Path | None:
    """Record a plan where apply can find it: disposable consent, never authority."""
    if not rules.plan_folder:
        return None
    folder = plan_folder_for(root, rules)
    folder.mkdir(parents=True, exist_ok=True)
    path = id_path(folder, str(plan["plan_id"]))
    atomic_write_text(path, json.dumps(dict(plan), indent=2, sort_keys=True) + NL)
    return path


def load_plan(root: Path, rules: TriageRules, plan_id: str) -> Mapping[str, Any] | None:
    if not rules.plan_folder:
        return None
    path = id_path(plan_folder_for(root, rules), plan_id)
    if not path.is_file():
        return None
    try:
        payload = json_loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def new_batch(
    *,
    batch_id: str,
    plan_id: str,
    action: str,
    actor: str,
    note: str,
    items: Sequence[Mapping[str, Any]],
    stamps: Mapping[str, str],
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "schema_version": "1",
        "batch_id": batch_id,
        "plan_id": plan_id,
        "action": action,
        "actor": actor,
        "items": [dict(item) for item in items],
        "stamps": dict(stamps),
    }
    if note:
        record["note"] = note
    return record


def save_batch(folder: Path, record: Mapping[str, Any], schema: Mapping[str, Any] | None) -> Path:
    """Write one durable batch record, refusing one that breaks its pinned schema."""
    folder.mkdir(parents=True, exist_ok=True)
    if schema is not None:
        problems = validate_payload(dict(record), schema)
        if problems:
            raise ContractViolation(
                "batch record is invalid: " + "; ".join(problems[:4]),
                hint="Report it: the batch ledger is a contract failure.",
            )
    path = id_path(folder, str(record["batch_id"]))
    atomic_write_text(path, json.dumps(dict(record), indent=2, sort_keys=True) + NL)
    return path


def load_batches(folder: Path, schema: Mapping[str, Any] | None) -> tuple[dict[str, Any], ...]:
    if not folder.is_dir():
        return ()
    found: list[dict[str, Any]] = []
    for path in sorted(folder.glob("*.json")):
        try:
            payload = json_loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(payload, dict):
            found.append(payload)
    if schema is not None:
        found = [item for item in found if not validate_payload(item, schema)]
    return tuple(found)


def broken_batches(folder: Path, schema: Mapping[str, Any] | None) -> tuple[str, ...]:
    if schema is None or not folder.is_dir():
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


def record_for_plan(records: Sequence[Mapping[str, Any]], plan_id: str) -> Mapping[str, Any] | None:
    for record in records:
        if str(record.get("plan_id", "")) == plan_id:
            return record
    return None
