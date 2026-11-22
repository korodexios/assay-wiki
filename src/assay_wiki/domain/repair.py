"""layout: the vault as one plain folder, and the narrow scope the kit may repair.

A check writes nothing. A repair touches only kit infrastructure that is uniquely identified
by its own marker, and only behind a plan id that binds the apply to a zero-write preview.
Knowledge layers are always manual.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from assay_wiki.errors import ContractViolation

from .fsio import atomic_write_text
from .ids import id_path
from .jsonio import loads as json_loads

LAYOUT_CONTRACT: str = "layout.json"
REPAIR_SCHEMA: str = "schemas/repair.schema.json"

REQUIRED_KEYS: tuple[str, ...] = (
    "marker_file",
    "kit_identity",
    "markers",
    "repairable",
    "manual",
    "max_plan_actions",
    "projections_folder",
    "repair_folder",
    "candidate_scan_depth",
    "candidate_scan_max_entries",
)

EMITTED_CODES: tuple[str, ...] = (
    "LAYOUT_INTACT",
    "LAYOUT_FINDINGS",
    "LAYOUT_LAYER_MISSING",
    "LAYOUT_ROLE_MISSING",
    "LAYOUT_MARKER_MISSING",
    "LAYOUT_MARKER_FOREIGN",
    "LAYOUT_MARKER_OK",
    "LAYOUT_PROJECTIONS_ABSENT",
    "LAYOUT_CONTRACTS_OK",
    "LAYOUT_KNOWLEDGE_MANUAL",
    "LAYOUT_PLAN_PREVIEWED",
    "LAYOUT_PLAN_REQUIRED",
    "LAYOUT_PLAN_STALE",
    "LAYOUT_PLAN_TOO_LARGE",
    "LAYOUT_NOTHING_TO_REPAIR",
    "LAYOUT_REPAIRED",
    "LAYOUT_AMBIGUOUS_SOURCE",
    "LAYOUT_RECORD_INVALID",
)

ACTION_CREATE_FOLDER: str = "create_folder"
ACTION_CREATE_MARKER: str = "create_marker"
ACTION_ADOPT: str = "adopt_candidate"
ACTION_REBUILD: str = "rebuild_projections"
ACTION_MANUAL: str = "manual"

ROLE_DURABLE: str = "durable"
ROLE_DISPOSABLE: str = "disposable"
ROLES: tuple[str, ...] = (ROLE_DURABLE, ROLE_DISPOSABLE)

UNKNOWN_ACTOR: str = "unknown"


def _digest(text: str) -> str:
    """Return the sha256 of a canonical string."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_layout(contract_dir: Path) -> dict[str, Any]:
    """Read the pinned layout contract, refusing a file that cannot be read."""
    path = contract_dir / LAYOUT_CONTRACT
    try:
        payload = json_loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ContractViolation(
            f"the layout contract at {path.name} cannot be read",
            hint="Restore contracts/layout.json and re-pin the bundle.",
        ) from exc
    if not isinstance(payload, dict):
        raise ContractViolation(
            f"the layout contract at {path.name} must hold a JSON object",
            hint="Restore contracts/layout.json and re-pin the bundle.",
        )
    missing = [key for key in REQUIRED_KEYS if key not in payload]
    if missing:
        raise ContractViolation(
            f"the layout contract is missing: {', '.join(missing)}",
            hint="Declare every key in contracts/layout.json.",
        )
    return payload


def marker_name(contract: Mapping[str, Any]) -> str:
    """Return the marker file name."""
    return str(contract.get("marker_file", ".assay-wiki.json"))


def expected_marker(contract: Mapping[str, Any], role: str) -> dict[str, str]:
    """Return the marker identity one role folder must carry."""
    markers = contract.get("markers") or {}
    declared = markers.get(role) or {}
    return {
        "role": str(declared.get("role", role)),
        "kit_identity": str(contract.get("kit_identity", "")),
    }


def read_marker(folder: Path, name: str) -> dict[str, Any] | None:
    """Read one folder's marker, or None when it carries none."""
    path = folder / name
    if not path.is_file():
        return None
    try:
        payload = json_loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}


def write_marker(folder: Path, name: str, identity: Mapping[str, str]) -> Path:
    """Write one marker, creating the folder only when the plan already created it."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    atomic_write_text(path, json.dumps(dict(identity), indent=2, sort_keys=True) + chr(10))
    return path


def marker_matches(contract: Mapping[str, Any], role: str, marker: Mapping[str, Any]) -> bool:
    """Say whether a marker is exactly what this kit expects for that role."""
    wanted = expected_marker(contract, role)
    return all(str(marker.get(key, "")) == value for key, value in wanted.items())


def findings_fingerprint(findings: Sequence[Mapping[str, Any]]) -> str:
    """Return a clock-free fingerprint of what the check found."""
    rows = sorted(
        (str(item.get("code", "")), str(item.get("path", "")), str(item.get("detail", "")))
        for item in findings
    )
    return _digest(json.dumps(rows, sort_keys=True))


def plan_id_for(actions: Sequence[str], paths: Sequence[str], fingerprint: str) -> str:
    """Return the id that binds an apply to one preview."""
    return _digest(
        json.dumps(
            {"actions": list(actions), "paths": list(paths), "fingerprint": fingerprint},
            sort_keys=True,
        )
    )


def scan_candidates(
    root: Path,
    name: str,
    *,
    exclude: Sequence[str],
    depth: int,
    max_entries: int,
) -> tuple[str, ...]:
    """Return the vault-relative folders that carry a marker, in deterministic order."""
    found: list[str] = []
    skipped = {str(item) for item in exclude}
    seen = 0
    stack: list[tuple[Path, int]] = [(root, 0)]
    while stack:
        folder, level = stack.pop()
        if level > int(depth):
            continue
        for child in sorted(folder.iterdir()):
            if not child.is_dir() or child.name.startswith("."):
                continue
            seen += 1
            if seen > int(max_entries):
                return tuple(found)
            relative = child.relative_to(root).as_posix()
            if relative in skipped:
                continue
            if (child / name).is_file():
                found.append(relative)
                continue
            stack.append((child, level + 1))
    return tuple(found)


def repair_folder_for(root: Path, folder: str) -> Path:
    """Return the durable folder holding the repair records."""
    return root / folder


@dataclass(frozen=True, slots=True)
class RepairRecord:
    """One applied repair: the plan it ran, the paths it touched, the layout before/after."""

    schema_version: str
    repair_id: str
    plan_id: str
    layout_fingerprint: str
    actions: tuple[str, ...]
    paths: tuple[str, ...]
    before_fingerprint: str
    after_fingerprint: str
    actor: str
    stamps: Mapping[str, str] = field(default_factory=dict)

    def as_record(self) -> dict[str, Any]:
        """Return the durable record shape the pinned schema describes."""
        return {
            "schema_version": self.schema_version,
            "repair_id": self.repair_id,
            "plan_id": self.plan_id,
            "layout_fingerprint": self.layout_fingerprint,
            "actions": list(self.actions),
            "paths": list(self.paths),
            "before_fingerprint": self.before_fingerprint,
            "after_fingerprint": self.after_fingerprint,
            "actor": self.actor,
            "stamps": dict(self.stamps),
        }


def new_repair(record: Mapping[str, Any]) -> RepairRecord:
    """Build one repair record, deriving its identity from its own content."""
    identity = json.dumps(
        {
            "plan_id": record.get("plan_id", ""),
            "actions": record.get("actions", []),
            "paths": record.get("paths", []),
        },
        sort_keys=True,
    )
    return RepairRecord(
        schema_version=str(record.get("schema_version", "1")),
        repair_id="rp-" + _digest(identity)[:16],
        plan_id=str(record["plan_id"]),
        layout_fingerprint=str(record["layout_fingerprint"]),
        actions=tuple(str(item) for item in record.get("actions", ())),
        paths=tuple(str(item) for item in record.get("paths", ())),
        before_fingerprint=str(record["before_fingerprint"]),
        after_fingerprint=str(record["after_fingerprint"]),
        actor=str(record.get("actor", UNKNOWN_ACTOR)),
        stamps=dict(record.get("stamps", {})),
    )


def save_repair(folder: Path, repair: RepairRecord, schema: Mapping[str, Any]) -> Path:
    """Write one repair record, refusing to write one that breaks the pinned schema."""
    from assay_wiki.contract.validate import validate_payload

    record = repair.as_record()
    problems = validate_payload(record, schema)
    if problems:
        raise ContractViolation(
            "the layout repair record breaks its pinned schema: " + "; ".join(problems),
            hint="Report it: the repair capture is a contract failure.",
        )
    folder.mkdir(parents=True, exist_ok=True)
    path = id_path(folder, repair.repair_id)
    atomic_write_text(path, json.dumps(record, indent=2, sort_keys=True) + chr(10))
    return path


def load_repairs(folder: Path, schema: Mapping[str, Any]) -> tuple[RepairRecord, ...]:
    """Read the durable repair records through the pinned schema."""
    from assay_wiki.contract.validate import validate_payload

    if not folder.is_dir():
        return ()
    records: list[RepairRecord] = []
    for path in sorted(folder.glob("*.json")):
        try:
            payload = json_loads(path.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if validate_payload(payload, schema):
            continue
        try:
            records.append(
                RepairRecord(
                    schema_version=str(payload["schema_version"]),
                    repair_id=str(payload["repair_id"]),
                    plan_id=str(payload["plan_id"]),
                    layout_fingerprint=str(payload["layout_fingerprint"]),
                    actions=tuple(str(item) for item in payload["actions"]),
                    paths=tuple(str(item) for item in payload["paths"]),
                    before_fingerprint=str(payload["before_fingerprint"]),
                    after_fingerprint=str(payload["after_fingerprint"]),
                    actor=str(payload["actor"]),
                    stamps=dict(payload.get("stamps", {})),
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    return tuple(records)
