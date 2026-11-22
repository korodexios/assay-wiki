"""retirement: the tombstone ledger, and the rules a retirement must satisfy.

A retired note is not deleted: its body moves into the tombstone folder and its payload is
retained under the published retention class until a human purges it. This layer owns the
declarations, the ids, and the durable records; the module drives the ordinary spine.
"""

from __future__ import annotations

import hashlib
import json
import posixpath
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

RETIREMENT_CONTRACT: str = "retirement.json"
RETIREMENT_SCHEMA: str = "schemas/retirement.schema.json"

STATE_RETIRED: str = "retired"
STATE_RESTORED: str = "restored"
STATE_PURGED: str = "purged"

EMITTED_CODES: tuple[str, ...] = (
    "RETIRE_QUEUED",
    "RETIRE_APPLIED",
    "RETIRE_REPLAYED",
    "RETIRE_RESTORED",
    "RETIRE_PURGED",
    "RETIRE_NOT_RETIRED",
    "RETIRE_BACKLINKS_FOUND",
    "RETIRE_PATH_OCCUPIED",
    "RETIRE_STALE",
    "RETIRE_UNDO_REFUSED",
    "RETIRE_SCOPE_EXCEEDED",
    "RETIRE_HELD",
    "RETIRE_PLAN_UNKNOWN",
    "RETIRE_CASE_UNKNOWN",
    "RETIRE_RECORD_INVALID",
    "RETIRE_UNCONFIRMED",
)


@dataclass(frozen=True, slots=True)
class RetirementRules:
    """The pinned retirement contract."""

    tombstone_folder: str
    record_folder: str
    plan_folder: str
    record_prefix: str
    case_kind: str
    retention_class: str
    max_notes_per_plan: int
    purge_requires_confirmation: bool
    restore_requires_exact_path: bool
    backlink_action: str
    reason_bounds: tuple[int, int]


def retirement_rules(contract_dir: Path) -> RetirementRules | None:
    """Read the pinned retirement contract."""
    try:
        payload = json_loads((contract_dir / RETIREMENT_CONTRACT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    bounds = payload.get("reason_bounds", [1, 500])
    padded = [*bounds, 1, 500] if isinstance(bounds, list) else [1, 500]
    low, high = padded[:2]
    return RetirementRules(
        tombstone_folder=str(payload.get("tombstone_folder", "wiki/.retired")),
        record_folder=str(payload.get("record_folder", "data/retirement")),
        plan_folder=str(payload.get("plan_folder", "var/retirement/plans")),
        record_prefix=str(payload.get("record_prefix", "ret-")),
        case_kind=str(payload.get("case_kind", "retirement")),
        retention_class=str(payload.get("retention_class", "retired_notes")),
        max_notes_per_plan=int(payload.get("max_notes_per_plan", 20)),
        purge_requires_confirmation=bool(payload.get("purge_requires_confirmation", True)),
        restore_requires_exact_path=bool(payload.get("restore_requires_exact_path", True)),
        backlink_action=str(payload.get("backlink_action", "report")),
        reason_bounds=(int(low), int(high)),
    )


def tombstone_for(rules: RetirementRules, path: str) -> str:
    """Where a retired note lives: the same shape, under the tombstone folder."""
    parts = path.split("/")
    inside = "/".join(parts[1:]) if len(parts) > 1 else path
    return posixpath.normpath(rules.tombstone_folder + "/" + inside)


def retirement_id_for(rules: RetirementRules, plan_id: str) -> str:
    """Identify the durable record of one applied retirement."""
    return rules.record_prefix + hashlib.sha256(plan_id.encode("utf-8")).hexdigest()[:16]


def plan_id_for(binding: Sequence[str]) -> str:
    """Bind a preview to exactly what it saw."""
    payload = json.dumps(list(binding), sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def record_folder_for(root: Path, rules: RetirementRules) -> Path:
    """The durable tombstone ledger."""
    return root / rules.record_folder


def plan_folder_for(root: Path, rules: RetirementRules) -> Path:
    """The disposable retirement consent."""
    return root / rules.plan_folder


def save_plan(folder: Path, plan_id: str, payload: Mapping[str, Any]) -> Path:
    """Write the disposable plan the apply must name."""
    folder.mkdir(parents=True, exist_ok=True)
    path = id_path(folder, plan_id)
    atomic_write_text(path, json.dumps(dict(payload), indent=2, sort_keys=True) + NL)
    return path


def load_plan(folder: Path, plan_id: str) -> dict[str, Any] | None:
    """Read one disposable plan, if it is still there."""
    path = id_path(folder, plan_id)
    if not path.is_file():
        return None
    try:
        payload = json_loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def save_record(folder: Path, record: Mapping[str, Any], schema: Mapping[str, Any]) -> Path:
    """Write one retirement record, refusing to write a broken one."""
    problems = validate_payload(dict(record), schema)
    if problems:
        raise ContractViolation(
            "retirement record is invalid: " + "; ".join(str(item) for item in problems[:4]),
            hint="Report it: the tombstone ledger is a contract failure.",
        )
    folder.mkdir(parents=True, exist_ok=True)
    path = id_path(folder, str(record["retirement_id"]))
    atomic_write_text(path, json.dumps(dict(record), indent=2, sort_keys=True) + NL)
    return path


def load_records(folder: Path, schema: Mapping[str, Any]) -> tuple[dict[str, Any], ...]:
    """Read every retirement record that satisfies its contract."""
    found, _broken = read_records(folder, schema)
    return found


def read_records(
    folder: Path, schema: Mapping[str, Any]
) -> tuple[tuple[dict[str, Any], ...], tuple[str, ...]]:
    """Read the ledger and name the records that broke their contract."""
    if not folder.is_dir():
        return (), ()
    good: list[dict[str, Any]] = []
    broken: list[str] = []
    for path in sorted(folder.glob("ret-*.json")):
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
