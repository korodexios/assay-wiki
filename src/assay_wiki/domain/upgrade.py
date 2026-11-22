"""upgrade: declared version edges, a plan id for consent, and hash-checked rollback.

An upgrade is a ladder. The vault records the version it was written at, the contract declares
the edges between versions, and nothing moves without a preview whose plan id the apply must
repeat. A file the human edited is compared field by field with what the kit last wrote: a
provably disjoint edit merges, anything else becomes an ordinary Review case.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from assay_wiki.contract.validate import load_schema, validate_payload
from assay_wiki.errors import ContractViolation
from assay_wiki.version import POLICY_VERSION, PROTOCOL_VERSION, SCHEMA_VERSION, stamps

from .fsio import atomic_write_bytes, atomic_write_text
from .jsonio import loads as json_loads

MIGRATION_KEY: str = "migration"
STATE_SCHEMA: str = "schemas/vault_state.schema.json"
UPGRADE_SCHEMA: str = "schemas/upgrade.schema.json"
STATE_VERSION_FIELD: str = "vault_version"
ORIGIN_VERSION: str = "0"
UNKNOWN_ACTOR: str = "unknown"

EMITTED_CODES: tuple[str, ...] = (
    "UPGRADE_STATE_REPORTED",
    "UPGRADE_STATE_MISSING",
    "UPGRADE_EDGE_UNDECLARED",
    "UPGRADE_CLASS_UNDECLARED",
    "UPGRADE_PLAN_PREVIEWED",
    "UPGRADE_PLAN_REQUIRED",
    "UPGRADE_PLAN_STALE",
    "UPGRADE_PLAN_TOO_LARGE",
    "UPGRADE_NOTHING_TO_DO",
    "UPGRADE_APPLIED",
    "UPGRADE_SNAPSHOT_RECORDED",
    "UPGRADE_MERGE_KEPT",
    "UPGRADE_COLLISION_QUEUED",
    "UPGRADE_ROLLBACK_PREVIEWED",
    "UPGRADE_ROLLBACK_APPLIED",
    "UPGRADE_ROLLBACK_HASH_MISMATCH",
    "UPGRADE_RECORD_INVALID",
)

ACTION_WRITE_STATE: str = "write_state"
ACTION_ADD_MARKERS: str = "add_role_markers"
ACTION_APPLY: str = "apply"
ACTION_ADOPT: str = "adopt"
ACTION_KEEP: str = "keep"
ACTION_REPLACE: str = "replace"
ACTION_MERGE: str = "merge"
ACTION_UNCHANGED: str = "unchanged"
ACTION_COLLISION: str = "collision"

WRITING_ACTIONS: tuple[str, ...] = (ACTION_APPLY, ACTION_ADOPT, ACTION_REPLACE, ACTION_MERGE)
KEEP_POLICY: str = "keep"
MERGE_POLICY: str = "merge"
REPLACE_POLICY: str = "replace"

DEFAULT_MIGRATION: dict[str, Any] = {
    "state_file": "data/state.json",
    "upgrade_folder": "data/upgrades",
    "snapshot_folder": "var/upgrades",
    "max_plan_actions": 24,
    "kit_vault_version": "1",
    "exclude": ["data/state.json", "data/upgrades/**", "data/projections/**", "var/**"],
    "edges": [],
    "classes": [],
}

FIELD_VALUES: dict[str, str] = {
    "schema_version": SCHEMA_VERSION,
    "protocol_version": PROTOCOL_VERSION,
    "policy_version": POLICY_VERSION,
}


def migration_rules(contract: Mapping[str, Any]) -> dict[str, Any]:
    """Return the pinned migration rules, filled from the frozen defaults."""
    declared = contract.get(MIGRATION_KEY) or {}
    rules = dict(DEFAULT_MIGRATION)
    for key, value in declared.items():
        rules[key] = value
    return rules


def load_state_schema(contract_dir: Path) -> Mapping[str, Any]:
    """Read the pinned schema of the vault state record."""
    return load_schema(contract_dir, STATE_SCHEMA)


def load_upgrade_schema(contract_dir: Path) -> Mapping[str, Any]:
    """Read the pinned schema of one durable upgrade record."""
    return load_schema(contract_dir, UPGRADE_SCHEMA)


def tree_hashes(root: Path) -> dict[str, str]:
    """Fingerprint every file under one folder, so a preview can prove it wrote nothing."""
    found: dict[str, str] = {}
    if not root.is_dir():
        return found
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        try:
            data = path.read_bytes()
        except OSError:
            continue
        found[str(path.relative_to(root))] = hashlib.sha256(data).hexdigest()
    return found


def state_path(root: Path, rules: Mapping[str, Any]) -> Path:
    """Return the vault state record's path."""
    return root / str(rules["state_file"])


def read_state(
    root: Path, rules: Mapping[str, Any], schema: Mapping[str, Any]
) -> tuple[str, str, bool]:
    """Read the version the vault was last written at: (version, problem, present)."""
    path = state_path(root, rules)
    if not path.is_file():
        return ORIGIN_VERSION, "", False
    try:
        payload = json_loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "", "unreadable", True
    if not isinstance(payload, dict):
        return "", "not an object", True
    problems = validate_payload(payload, schema)
    if problems:
        return "", problems[0], True
    return str(payload.get(STATE_VERSION_FIELD, "")), "", True


def new_state(version: str, kit_identity: str) -> dict[str, Any]:
    """Build the durable state record for one vault version."""
    return {
        "schema_version": SCHEMA_VERSION,
        STATE_VERSION_FIELD: version,
        "kit_identity": kit_identity,
        "stamps": dict(stamps()),
    }


def save_state(root: Path, rules: Mapping[str, Any], payload: Mapping[str, Any]) -> None:
    """Write the vault state record."""
    path = state_path(root, rules)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, json.dumps(payload, indent=2, sort_keys=True) + chr(10))


def edge_for(rules: Mapping[str, Any], current: str) -> Mapping[str, Any] | None:
    """Return the one declared edge leaving a version, or None when there is none."""
    edges: list[Mapping[str, Any]] = list(rules.get("edges", []))
    for edge in edges:
        if str(edge.get("from", "")) == current:
            return edge
    return None


def edge_id(edge: Mapping[str, Any]) -> str:
    """Name one edge the way a record and a report name it."""
    return str(edge.get("from", "")) + "->" + str(edge.get("to", ""))


def class_for(path: str, classes: Sequence[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    """Return the declared class of a file, longest glob first; None when nothing declares it."""
    best: Mapping[str, Any] | None = None
    best_len = -1
    for rule in classes:
        glob = str(rule.get("glob", ""))
        if len(glob) > best_len and fnmatch.fnmatch(path, glob):
            best = rule
            best_len = len(glob)
    return best


def excluded(path: str, rules: Mapping[str, Any]) -> bool:
    """Say whether a path is kit or derived state the upgrade never plans."""
    return any(fnmatch.fnmatch(path, str(glob)) for glob in rules.get("exclude", ()))


def touched_fields(path: str, edge: Mapping[str, Any]) -> tuple[str, ...]:
    """Return the fields the edge rewrites in one file, in contract order."""
    for glob, fields in (edge.get("touches") or {}).items():
        if fnmatch.fnmatch(path, str(glob)):
            return tuple(str(each) for each in fields)
    return ()


def target_bytes(path: str, edge: Mapping[str, Any], data: bytes) -> tuple[bytes | None, str]:
    """Return the bytes the edge would write, and a problem when it cannot say."""
    fields = touched_fields(path, edge)
    if not fields:
        return None, ""
    try:
        payload = json_loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None, "not json"
    if not isinstance(payload, dict):
        return None, "not an object"
    changed = False
    for field in fields:
        value = FIELD_VALUES.get(field)
        if value is None:
            return None, "undeclared field " + field
        if str(payload.get(field, "")) != value:
            payload[field] = value
            changed = True
    if not changed:
        return data, ""
    return (json.dumps(payload, indent=2, sort_keys=True) + chr(10)).encode("utf-8"), ""


def changed_fields(recorded: bytes, live: bytes) -> tuple[str, ...] | None:
    """Return the top-level fields that differ, or None when they cannot be compared."""
    try:
        before = json_loads(recorded.decode("utf-8"))
        after = json_loads(live.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(before, dict) or not isinstance(after, dict):
        return None
    names = sorted(set(before) | set(after))
    return tuple(name for name in names if before.get(name) != after.get(name))


def plan_id_for(edge: str, actions: Sequence[str], files: Sequence[Mapping[str, Any]]) -> str:
    """Bind a plan to the edge, the actions, and the hashes they were computed against."""
    rows = [
        (str(item["path"]), str(item["action"]), str(item["live_hash"]), str(item["target_hash"]))
        for item in files
    ]
    payload = {"edge": edge, "actions": sorted(actions), "files": sorted(rows)}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def upgrade_folder(root: Path, rules: Mapping[str, Any]) -> Path:
    """Return the durable folder holding the upgrade records."""
    return root / str(rules["upgrade_folder"])


def snapshot_root(root: Path, rules: Mapping[str, Any]) -> Path:
    """Return the disposable folder holding the pre- and post-mutation snapshots."""
    return root / str(rules["snapshot_folder"])


def record_name(sequence: int, upgrade_id: str) -> str:
    """Name one record file so the newest one is the last in path order."""
    return f"{sequence:04d}-{upgrade_id}.json"


def new_upgrade(
    *,
    plan_id: str,
    edge: str,
    actions: Sequence[str],
    files: Sequence[Mapping[str, Any]],
    collisions: Sequence[str],
    actor: str,
) -> dict[str, Any]:
    """Build one durable upgrade record; its id is derived, never a clock."""
    rows = [
        (str(item["path"]), str(item["action"]), str(item["before_hash"]), str(item["after_hash"]))
        for item in files
    ]
    seed = json.dumps({"plan_id": plan_id, "edge": edge, "files": sorted(rows)}, sort_keys=True)
    return {
        "schema_version": SCHEMA_VERSION,
        "upgrade_id": "up-" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16],
        "plan_id": plan_id,
        "edge": edge,
        "actions": sorted(set(actions)),
        "files": [dict(item) for item in files],
        "collisions": sorted(collisions),
        "actor": actor or UNKNOWN_ACTOR,
        "stamps": dict(stamps()),
    }


def save_upgrade(folder: Path, record: Mapping[str, Any], schema: Mapping[str, Any]) -> Path:
    """Write one upgrade record durably, refusing a record that breaks its schema."""
    problems = validate_payload(record, schema)
    if problems:
        raise ContractViolation(
            "upgrade record "
            + str(record.get("upgrade_id", ""))
            + " breaks its schema: "
            + "; ".join(problems[:3])
        )
    folder.mkdir(parents=True, exist_ok=True)
    existing = sorted(folder.glob("*.json"))
    sequence = len(existing) + 1
    while (folder / record_name(sequence, str(record["upgrade_id"]))).exists():
        sequence += 1
    path = folder / record_name(sequence, str(record["upgrade_id"]))
    atomic_write_text(path, json.dumps(record, indent=2, sort_keys=True) + chr(10))
    return path


def load_upgrades(
    folder: Path, schema: Mapping[str, Any]
) -> tuple[list[dict[str, Any]], list[str]]:
    """Read every upgrade record in path order, naming the ones that break their schema."""
    records: list[dict[str, Any]] = []
    broken: list[str] = []
    if not folder.is_dir():
        return records, broken
    for path in sorted(folder.glob("*.json")):
        try:
            payload = json_loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            broken.append(path.name)
            continue
        if not isinstance(payload, dict) or validate_payload(payload, schema):
            broken.append(path.name)
            continue
        records.append(payload)
    return records, broken


def baseline_index(records: Sequence[Mapping[str, Any]]) -> dict[str, tuple[str, str]]:
    """Return what the kit last wrote per path, from the newest record that names it."""
    index: dict[str, tuple[str, str]] = {}
    for record in records:
        if bool(record.get("rolled_back", False)):
            continue
        upgrade_id = str(record.get("upgrade_id", ""))
        entries: list[Mapping[str, Any]] = list(record.get("files", []))
        for item in entries:
            index[str(item["path"])] = (str(item["after_hash"]), upgrade_id)
    return index


def snapshot_bytes(
    root: Path, rules: Mapping[str, Any], upgrade_id: str, path: str, side: str
) -> bytes | None:
    """Read one snapshotted copy of a file, pre- or post-mutation."""
    candidate = snapshot_root(root, rules) / upgrade_id / side / path
    if not candidate.is_file():
        return None
    try:
        return candidate.read_bytes()
    except OSError:
        return None


def write_snapshot(
    root: Path, rules: Mapping[str, Any], upgrade_id: str, path: str, side: str, data: bytes
) -> None:
    """Copy one file into the disposable snapshot of an upgrade."""
    target = snapshot_root(root, rules) / upgrade_id / side / path
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(target, data)


def record_file(folder: Path, upgrade_id: str) -> Path | None:
    """Find the durable file holding one upgrade record."""
    found: Path | None = None
    for path in sorted(folder.glob("*-*.json")):
        if path.name.endswith("-" + upgrade_id + ".json"):
            found = path
    return found


def mark_rolled_back(folder: Path, upgrade_id: str) -> bool:
    """Say durably that an upgrade was rolled back, so its plan id may run again."""
    path = record_file(folder, upgrade_id)
    if path is None:
        return False
    try:
        payload = json_loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(payload, dict):
        return False
    payload["rolled_back"] = True
    atomic_write_text(path, json.dumps(payload, indent=2, sort_keys=True) + chr(10))
    return True


def rollback_plan_id(upgrade_id: str, files: Sequence[Mapping[str, Any]]) -> str:
    """Bind a rollback plan to the record and the hashes it must find."""
    rows = [(str(item["path"]), str(item["after_hash"])) for item in files]
    payload = {"upgrade_id": upgrade_id, "files": sorted(rows)}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
