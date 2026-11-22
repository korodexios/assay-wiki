"""Import: the rules that decide how an existing corpus arrives, and the ledger that records it.

Import never touches the user's folder. It reads candidates, classifies them against the
durable source records by identity, and records what it captured. Every judgement the kit
cannot make becomes a Review case, never a guess.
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
from assay_wiki.domain.sources import body_hash_of, file_hash_of
from assay_wiki.errors import ContractViolation

from .fsio import atomic_write_text, sorted_posix
from .ids import id_path
from .jsonio import loads as json_loads

NL = chr(10)

IMPORT_CONTRACT = "import.json"
IMPORT_SCHEMA = "import.schema.json"
ACTION_NEW = "new"
ACTION_DUPLICATE = "duplicate"
ACTION_DRIFT = "drift"
ACTION_COLLISION = "collision"
WRITING_ACTIONS = (ACTION_NEW, ACTION_DRIFT)

EMITTED_CODES: tuple[str, ...] = (
    "IMPORT_PREVIEWED",
    "IMPORT_APPLIED",
    "IMPORT_NOTHING_NEW",
    "IMPORT_DUPLICATE_SKIPPED",
    "IMPORT_DRIFT_SUPERSEDES",
    "IMPORT_COLLISION_HELD",
    "IMPORT_SCOPE_EXCEEDED",
    "IMPORT_IGNORED",
    "IMPORT_SOURCE_MISSING",
    "IMPORT_SOURCE_NOT_FOLDER",
    "IMPORT_SOURCE_IS_LAYER",
    "IMPORT_SOURCE_EMPTY",
    "IMPORT_FILE_UNREADABLE",
    "IMPORT_FILE_TOO_LARGE",
    "IMPORT_PLAN_STALE",
    "IMPORT_PLAN_REQUIRED",
    "IMPORT_RECORD_INVALID",
)


@dataclass(frozen=True, slots=True)
class ImportRules:
    """What the pinned import contract says a corpus is and how far one import may go."""

    note_extensions: tuple[str, ...]
    ignore_folders: tuple[str, ...]
    ignore_extensions: tuple[str, ...]
    max_files: int
    max_bytes: int
    capture_prefix: str
    origin: str
    default_collection: str
    collection_pattern: re.Pattern[str]
    import_folder: str
    plan_folder: str
    collision_case: str
    scope_case: str


def import_rules(contract_dir: Path) -> ImportRules | None:
    """Read the pinned import contract; a malformed one is named, not guessed."""
    try:
        payload = json_loads((contract_dir / IMPORT_CONTRACT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    extensions = _strings(payload.get("note_extensions"))
    if not extensions:
        return None
    pattern = str(payload.get("collection_pattern", ""))
    try:
        compiled = re.compile(pattern or "^[a-z][a-z0-9_-]{1,39}$")
    except re.error:
        return None
    return ImportRules(
        note_extensions=extensions,
        ignore_folders=_strings(payload.get("ignore_folders")),
        ignore_extensions=_strings(payload.get("ignore_extensions")),
        max_files=int(payload.get("max_files_per_import", 0) or 0),
        max_bytes=int(payload.get("max_bytes_per_file", 0) or 0),
        capture_prefix=str(payload.get("capture_prefix", "imports")) or "imports",
        origin=str(payload.get("origin", "external")) or "external",
        default_collection=str(payload.get("default_collection", "imported")) or "imported",
        collection_pattern=compiled,
        import_folder=str(payload.get("import_folder", "")),
        plan_folder=str(payload.get("plan_folder", "")),
        collision_case=str(payload.get("collision_case", "collision")) or "collision",
        scope_case=str(payload.get("scope_case", "scope_exceeded")) or "scope_exceeded",
    )


def _strings(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(str(item) for item in value if isinstance(item, str))


def is_note(path: Path, rules: ImportRules) -> bool:
    return path.suffix.lower() in rules.note_extensions


def is_ignored(path: Path, rules: ImportRules) -> bool:
    parts = path.parts
    if any(part in rules.ignore_folders for part in parts):
        return True
    return path.suffix.lower() in rules.ignore_extensions


def walk_candidates(
    folder: Path, rules: ImportRules
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Read every candidate file and name what the contract leaves out."""
    candidates: list[dict[str, Any]] = []
    ignored: list[dict[str, str]] = []
    for path in sorted_posix(folder.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(folder)
        if path.is_symlink():
            ignored.append({"path": relative.as_posix(), "reason": "symlink"})
            continue
        if path.name.startswith("."):
            ignored.append({"path": relative.as_posix(), "reason": "dot file"})
            continue
        if is_ignored(relative, rules):
            ignored.append({"path": relative.as_posix(), "reason": "ignored by contract"})
            continue
        if not is_note(path, rules):
            ignored.append({"path": relative.as_posix(), "reason": "not a note"})
            continue
        try:
            size = path.stat().st_size
            if rules.max_bytes > 0 and size > rules.max_bytes:
                # Named so the preview can say "too large"; the bytes are never loaded.
                candidates.append(
                    {"path": relative.as_posix(), "size": size, "file_hash": "", "body_hash": ""}
                )
                continue
            data = path.read_bytes()
        except OSError:
            ignored.append({"path": relative.as_posix(), "reason": "unreadable"})
            continue
        candidates.append(
            {
                "path": relative.as_posix(),
                "size": len(data),
                "file_hash": file_hash_of(data),
                "body_hash": body_hash_of(data.decode("utf-8", errors="replace")),
            }
        )
    return candidates, ignored


def target_locator(rules: ImportRules, collection: str, relative: str) -> str:
    """Where one candidate lands inside the capture layer."""
    return rules.capture_prefix + "/" + collection + "/" + relative


def plan_id_for(collection: str, source_root: str, candidates: Sequence[Mapping[str, Any]]) -> str:
    """Bind a preview to the exact corpus, locators, and actions it saw."""
    payload = {
        "collection": collection,
        "source_root": source_root,
        "candidates": [
            [
                str(item["path"]),
                str(item["locator"]),
                str(item["file_hash"]),
                str(item["body_hash"]),
                str(item["action"]),
            ]
            for item in candidates
        ],
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def import_id_for(plan_id: str) -> str:
    return (
        "im-"
        + hashlib.sha256(
            json.dumps({"plan_id": plan_id}, sort_keys=True).encode("utf-8")
        ).hexdigest()[:16]
    )


def import_folder_for(root: Path, rules: ImportRules) -> Path:
    return root / rules.import_folder


def plan_folder_for(root: Path, rules: ImportRules) -> Path:
    return root / rules.plan_folder


def save_plan(root: Path, rules: ImportRules, plan: Mapping[str, Any]) -> Path | None:
    """Record a preview where apply can find it: disposable consent, never authority."""
    if not rules.plan_folder:
        return None
    folder = plan_folder_for(root, rules)
    folder.mkdir(parents=True, exist_ok=True)
    path = id_path(folder, str(plan["plan_id"]))
    atomic_write_text(path, json.dumps(dict(plan), indent=2, sort_keys=True) + NL)
    return path


def load_plan(root: Path, rules: ImportRules, plan_id: str) -> Mapping[str, Any] | None:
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


def new_import(
    *,
    import_id: str,
    plan_id: str,
    collection: str,
    source_root: str,
    files: Sequence[Mapping[str, Any]],
    sources: Sequence[str],
    actor: str,
    stamps: Mapping[str, str],
) -> dict[str, Any]:
    return {
        "schema_version": "1",
        "import_id": import_id,
        "plan_id": plan_id,
        "collection": collection,
        "source_root": source_root,
        "files": [dict(item) for item in files],
        "sources": list(sources),
        "actor": actor,
        "stamps": dict(stamps),
    }


def save_import(folder: Path, record: Mapping[str, Any], schema: Mapping[str, Any] | None) -> Path:
    """Write one durable import record, refusing one that breaks its pinned schema."""
    folder.mkdir(parents=True, exist_ok=True)
    if schema is not None:
        problems = validate_payload(dict(record), schema)
        if problems:
            raise ContractViolation(
                "import record is invalid: " + "; ".join(problems[:4]),
                hint="Report it: the import ledger is a contract failure.",
            )
    existing = sorted(folder.glob("*.json"))
    sequence = len(existing) + 1
    path = id_path(folder, f"{sequence:04d}-" + str(record["import_id"]))
    atomic_write_text(path, json.dumps(dict(record), indent=2, sort_keys=True) + NL)
    return path


def load_imports(folder: Path, schema: Mapping[str, Any] | None) -> tuple[dict[str, Any], ...]:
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


def broken_imports(folder: Path, schema: Mapping[str, Any] | None) -> tuple[str, ...]:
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


def recorded_plan_ids(records: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
    return tuple(str(item.get("plan_id", "")) for item in records)


def record_for_plan(records: Sequence[Mapping[str, Any]], plan_id: str) -> Mapping[str, Any] | None:
    for record in records:
        if str(record.get("plan_id", "")) == plan_id:
            return record
    return None
