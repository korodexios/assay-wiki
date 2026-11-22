"""learning: slow guidance rebuilt from immutable reviewed decisions.

Guidance is advice carried into every frozen work contract. It is rebuilt from decisions
that already happened, verified by hash against the durable ledger, put to Review, and
activated only through a distinct guarded step. This layer owns the declarations, the
deterministic fixture verification, the ids, and the change ledger.
"""

from __future__ import annotations

import hashlib
import json
import re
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

LEARNING_CONTRACT: str = "learning.json"
CHANGE_SCHEMA: str = "schemas/change.schema.json"

STATE_PROPOSED: str = "proposed"
STATE_ACTIVATED: str = "activated"
STATE_REJECTED: str = "rejected"
STATE_STALE: str = "stale"

TARGET_GUIDANCE: str = "editorial.guidance"

EMITTED_CODES: tuple[str, ...] = (
    "LEARN_READY",
    "LEARN_GUIDANCE_LISTED",
    "LEARN_PROPOSED",
    "LEARN_INSUFFICIENT_EVIDENCE",
    "LEARN_DUPLICATE",
    "LEARN_DECISION_UNKNOWN",
    "LEARN_DECISION_NOT_REVIEWED",
    "LEARN_TARGET_REFUSED",
    "LEARN_AUTHORITY_WIDENING",
    "LEARN_GUIDANCE_FULL",
    "LEARN_HELD",
    "LEARN_FIXTURE_STALE",
    "LEARN_UNDECIDED",
    "LEARN_PLAN_REQUIRED",
    "LEARN_PLAN_STALE",
    "LEARN_UNCONFIRMED",
    "LEARN_ACTIVATED",
    "LEARN_ALREADY_ACTIVATED",
    "LEARN_REJECTED",
    "LEARN_UNDO_RESTORED",
    "LEARN_UNDO_CONFLICT",
    "LEARN_RECORD_INVALID",
    "LEARN_CHANGE_UNKNOWN",
    "LEARN_EMPTY",
    "LEARN_NOT_ACTIVATED",
)


@dataclass(frozen=True, slots=True)
class LearningRules:
    """The pinned learning contract."""

    change_folder: str
    plan_folder: str
    change_prefix: str
    case_kind: str
    target: str
    targets: tuple[str, ...]
    min_reviewed_decisions: int
    max_guidance_entries: int
    max_text_chars: int
    accepted_actions: tuple[str, ...]
    authority_patterns: tuple[str, ...]


def learning_rules(contract_dir: Path) -> LearningRules | None:
    """Read the pinned learning contract."""
    try:
        payload = json_loads((contract_dir / LEARNING_CONTRACT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None

    def words(key: str, fallback: tuple[str, ...]) -> tuple[str, ...]:
        rows = payload.get(key, [])
        if not isinstance(rows, list):
            return fallback
        return tuple(str(item) for item in rows if isinstance(item, str))

    return LearningRules(
        change_folder=str(payload.get("change_folder", "data/learning/changes")),
        plan_folder=str(payload.get("plan_folder", "var/learning/plans")),
        change_prefix=str(payload.get("change_prefix", "lg-")),
        case_kind=str(payload.get("case_kind", "learning_change")),
        target=str(payload.get("target", TARGET_GUIDANCE)),
        targets=words("targets", (TARGET_GUIDANCE,)),
        min_reviewed_decisions=int(payload.get("min_reviewed_decisions", 2)),
        max_guidance_entries=int(payload.get("max_guidance_entries", 6)),
        max_text_chars=int(payload.get("max_text_chars", 240)),
        accepted_actions=words("accepted_actions", ("approve", "modify")),
        authority_patterns=words("authority_patterns", ()),
    )


def change_id_for(target: str, text: str, decision_ids: Sequence[str]) -> str:
    """Identify one candidate by the evidence and the guidance it proposes."""
    payload = json.dumps([target, text, sorted(decision_ids)], sort_keys=True)
    return "lg-" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def plan_id_for(change_id: str, editorial_hash: str, guidance_count: int) -> str:
    """Bind a zero-write preview to the exact editorial state it previewed."""
    payload = json.dumps([change_id, editorial_hash, guidance_count], sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def widening(rules: LearningRules, text: str) -> bool:
    """Whether guidance text would widen authority, which learning may never do."""
    for pattern in rules.authority_patterns:
        try:
            if re.search(pattern, text, re.IGNORECASE):
                return True
        except re.error:
            continue
    return False


def file_hash(path: Path) -> str:
    """Hash one durable record exactly as it stands."""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return ""


def fixture_for(
    decision_id: str,
    decision_path: Path,
    case_id: str,
    case_path: Path,
    case_fingerprint: str,
    case_revision: int,
    action: str,
    at: str,
) -> dict[str, Any]:
    """Freeze one reviewed decision as a replay fixture."""
    return {
        "decision_id": decision_id,
        "case_id": case_id,
        "case_fingerprint": case_fingerprint,
        "case_revision": case_revision,
        "decision_hash": file_hash(decision_path),
        "case_hash": file_hash(case_path),
        "action": action,
        "at": at,
    }


def fixture_matches(fixture: Mapping[str, Any], decision_path: Path, case_path: Path) -> bool:
    """Whether a fixture still matches the durable ledger, byte for byte."""
    if not decision_path.is_file() or not case_path.is_file():
        return False
    if file_hash(decision_path) != str(fixture["decision_hash"]):
        return False
    return file_hash(case_path) == str(fixture["case_hash"])


def change_folder_for(root: Path, rules: LearningRules) -> Path:
    """The durable learning change ledger."""
    return root / rules.change_folder


def plan_folder_for(root: Path, rules: LearningRules) -> Path:
    """The disposable preview plans, one per pending activation."""
    return root / rules.plan_folder


def save_change(folder: Path, change: Mapping[str, Any], schema: Mapping[str, Any]) -> Path:
    """Write one durable learning change, refusing to write a broken one."""
    problems = validate_payload(dict(change), schema)
    if problems:
        raise ContractViolation(
            "learning change record is invalid: " + "; ".join(str(item) for item in problems[:4]),
            hint="Report it: the learning ledger is a contract failure.",
        )
    folder.mkdir(parents=True, exist_ok=True)
    path = id_path(folder, str(change["change_id"]))
    atomic_write_text(path, json.dumps(dict(change), indent=2, sort_keys=True) + NL)
    return path


def read_changes(
    folder: Path, schema: Mapping[str, Any]
) -> tuple[tuple[dict[str, Any], ...], tuple[str, ...]]:
    """Read the change ledger and name the records that broke their contract."""
    if not folder.is_dir():
        return (), ()
    good: list[dict[str, Any]] = []
    broken: list[str] = []
    for path in sorted(folder.glob("lg-*.json")):
        try:
            payload = json_loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            broken.append(path.name)
            continue
        if isinstance(payload, dict) and not validate_payload(payload, schema):
            good.append(payload)
        else:
            broken.append(path.name)
    return tuple(good), tuple(broken)


def guidance_of(payload: Mapping[str, Any]) -> tuple[Mapping[str, Any], ...]:
    """The guidance entries in force in an editorial contract."""
    rows = payload.get("guidance", [])
    if not isinstance(rows, list):
        return ()
    return tuple(row for row in rows if isinstance(row, Mapping))


def with_guidance(payload: Mapping[str, Any], entry: Mapping[str, str]) -> dict[str, Any]:
    """Return the editorial contract with one guidance entry appended."""
    merged = dict(payload)
    kept = [
        dict(row)
        for row in guidance_of(payload)
        if str(row.get("source_decision", "")) != str(entry.get("source_decision", "-"))
    ]
    # A change is in force once: activating it again after an interrupted attempt replaces it.
    merged["guidance"] = [*kept, dict(entry)]
    return merged
