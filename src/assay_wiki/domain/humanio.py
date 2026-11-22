"""humanio: the human-input contract as a domain object.

A review note is a projection with input. The machine block is guarded by its own hash, the
human-editable sections are an explicit allowlist, and the case record stays the only
authority. Nothing here decides anything: it renders, parses, compares, and records.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from assay_wiki.domain.cases import Case
from assay_wiki.errors import ContractViolation

from .fsio import atomic_write_text
from .ids import id_path
from .jsonio import loads as json_loads

HUMANIO_CONTRACT: str = "human_fields.json"
EDIT_SCHEMA: str = "schemas/human_edit.schema.json"

REQUIRED_KEYS: tuple[str, ...] = (
    "note_format",
    "note_folder",
    "lock_folder",
    "edit_folder",
    "machine_fields",
    "human_fields",
    "surface_pattern",
    "max_choices",
    "lanes",
)

EMITTED_CODES: tuple[str, ...] = (
    "HUMANIO_RENDERED",
    "HUMANIO_NOTE_CURRENT",
    "HUMANIO_NOTE_ABSENT",
    "HUMANIO_NOTE_STALE",
    "HUMANIO_NOTE_TAMPERED",
    "HUMANIO_MACHINE_FIELD_TAMPERED",
    "HUMANIO_NOTE_UNREADABLE",
    "HUMANIO_FIELD_NOT_ALLOWED",
    "HUMANIO_STALE",
    "HUMANIO_CASE_CLOSED",
    "HUMANIO_SURFACE_LOCKED",
    "HUMANIO_LOCK_STALE",
    "HUMANIO_LOCK_RELEASED",
    "HUMANIO_LOCK_UNKNOWN",
    "HUMANIO_EDIT_RECORDED",
    "HUMANIO_EDIT_NO_CHANGES",
    "HUMANIO_ACTOR_UNKNOWN",
    "HUMANIO_LANE_UNREGISTERED",
    "HUMANIO_CHOICES_UNBOUNDED",
    "HUMANIO_DECISION_REFUSED",
)

IDENTITY_FIELDS: tuple[str, ...] = ("case_id", "kind", "lane", "question", "choices")
MOVING_FIELDS: tuple[str, ...] = ("state", "revision", "etag")

OPEN_STATE: str = "open"
UNKNOWN_ACTOR: str = "unknown"

SECTION_PATTERN = re.compile(r"^## ([a-z_]+)\s*$")


def _digest(text: str) -> str:
    """Return the sha256 of a string, the only fingerprint this layer knows."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_humanio(contract_dir: Path) -> dict[str, Any]:
    """Read the pinned human-input contract, refusing a file that cannot be read."""
    path = contract_dir / HUMANIO_CONTRACT
    try:
        payload = json_loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ContractViolation(
            f"the human-input contract at {path.name} cannot be read",
            hint="Restore contracts/human_fields.json and re-pin the bundle.",
        ) from exc
    if not isinstance(payload, dict):
        raise ContractViolation(
            f"the human-input contract at {path.name} must hold a JSON object",
            hint="Restore contracts/human_fields.json and re-pin the bundle.",
        )
    missing = [key for key in REQUIRED_KEYS if key not in payload]
    if missing:
        raise ContractViolation(
            f"the human-input contract is missing: {', '.join(missing)}",
            hint="Declare every key in contracts/human_fields.json.",
        )
    return payload


def machine_fingerprint(block: Mapping[str, str]) -> str:
    """Return the hash of the machine block, excluding the fingerprint field itself."""
    canonical = {key: value for key, value in block.items() if key != "fingerprint"}
    return _digest(json.dumps(canonical, sort_keys=True))


def question_for(case: Case) -> str:
    """Return the one question this case asks, derived from its own record."""
    return f"{case.reason_code} on {case.target}: a {case.kind} case needs one human decision."


def lane_for(contract: Mapping[str, Any], kind: str) -> tuple[str, tuple[str, ...]]:
    """Return the derived lane for a case type, failing closed when it is unregistered."""
    lanes = contract.get("lanes") or {}
    lane = str(lanes.get(kind, ""))
    if not lane:
        return "", ("HUMANIO_LANE_UNREGISTERED",)
    return lane, ()


def choices_for(
    actions: Mapping[str, Any], kind: str, max_choices: int
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Return the bounded resolution choices a case type declares."""
    declared: list[str] = []
    for entry in actions.get("types", ()):
        if str(entry.get("type", "")) == kind:
            declared = [str(item) for item in entry.get("actions", ())]
            break
    if len(declared) > int(max_choices):
        return tuple(declared), ("HUMANIO_CHOICES_UNBOUNDED",)
    return tuple(declared), ()


def render_note(
    contract: Mapping[str, Any],
    case: Case,
    *,
    lane: str,
    choices: Sequence[str],
    fields: Mapping[str, str],
) -> str:
    """Render the note: the guarded machine block, then the allowlisted human sections."""
    block: dict[str, str] = {
        "assay": "review-case",
        "note_format": str(contract.get("note_format", "1")),
        "case_id": case.case_id,
        "kind": case.kind,
        "state": case.state,
        "revision": str(case.revision),
        "etag": case.etag,
        "lane": lane,
        "question": question_for(case),
        "choices": ", ".join(choices),
    }
    block["fingerprint"] = machine_fingerprint(block)
    lines = ["---"]
    for key in contract.get("machine_fields", ()) or block:
        lines.append(f"{key}: {block.get(key, '')}")
    lines.append(f"fingerprint: {block['fingerprint']}")
    lines.append("---")
    lines.append("")
    for name in contract.get("human_fields", ()):
        lines.append(f"## {name}")
        lines.append(str(fields.get(name, "")))
        lines.append("")
    return chr(10).join(lines).rstrip() + chr(10)


def parse_note(
    text: str, contract: Mapping[str, Any]
) -> tuple[dict[str, str], dict[str, str], tuple[str, ...]]:
    """Split a note into its machine block and its human sections, naming any problem."""
    problems: list[str] = []
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, {}, ("HUMANIO_NOTE_UNREADABLE",)
    try:
        end = next(index for index in range(1, len(lines)) if lines[index].strip() == "---")
    except StopIteration:
        return {}, {}, ("HUMANIO_NOTE_UNREADABLE",)
    block: dict[str, str] = {}
    for line in lines[1:end]:
        if not line.strip() or ":" not in line:
            problems.append("HUMANIO_NOTE_UNREADABLE")
            continue
        key, _, value = line.partition(":")
        block[key.strip()] = value.strip()
    missing = [key for key in contract.get("machine_fields", ()) if key not in block]
    if "fingerprint" not in block or missing:
        return block, {}, ("HUMANIO_NOTE_UNREADABLE",)
    human = sections(lines[end + 1 :], contract, problems)
    return block, human, tuple(dict.fromkeys(problems))


def sections(
    lines: Sequence[str], contract: Mapping[str, Any], problems: list[str]
) -> dict[str, str]:
    """Read the human-editable sections, refusing anything off the allowlist."""
    allowed = set(contract.get("human_fields", ()))
    found: dict[str, str] = {}
    name = ""
    buffer: list[str] = []
    for line in lines:
        match = SECTION_PATTERN.match(line)
        if match:
            if name:
                flush(name, buffer, found, allowed, problems)
            name = match.group(1)
            buffer = []
            continue
        if name:
            buffer.append(line)
    if name:
        flush(name, buffer, found, allowed, problems)
    return found


def flush(
    name: str,
    buffer: list[str],
    found: dict[str, str],
    allowed: set[str],
    problems: list[str],
) -> None:
    """Store one parsed section, or name it as unallowed."""
    if name not in allowed or name in found:
        problems.append("HUMANIO_FIELD_NOT_ALLOWED")
        return
    found[name] = chr(10).join(buffer).strip()


def current_fields(case: Case) -> dict[str, str]:
    """Return the human sections a freshly rendered note carries for this case."""
    return {"title": "", "body": "", "target": case.target}


def changed_fields(found: Mapping[str, str], case: Case) -> tuple[str, ...]:
    """Return the allowlisted fields the human actually changed."""
    base = current_fields(case)
    return tuple(name for name, value in sorted(found.items()) if base.get(name, "") != value)


def machine_disagreement(
    block: Mapping[str, str], case: Case, lane: str, choices: Sequence[str]
) -> tuple[str, ...]:
    """Name how a self-consistent machine block disagrees with the live case."""
    live = {
        "case_id": case.case_id,
        "kind": case.kind,
        "lane": lane,
        "question": question_for(case),
        "choices": ", ".join(choices),
    }
    if any(str(block.get(key, "")) != value for key, value in live.items()):
        return ("HUMANIO_MACHINE_FIELD_TAMPERED",)
    moved = {
        "state": case.state,
        "revision": str(case.revision),
        "etag": case.etag,
    }
    if any(str(block.get(key, "")) != value for key, value in moved.items()):
        return ("HUMANIO_NOTE_STALE",)
    return ()


@dataclass(frozen=True, slots=True)
class LockRecord:
    """One surface's hold on one case, bound to the revision that surface saw."""

    case_id: str
    surface: str
    revision: int
    etag: str

    def as_dict(self) -> dict[str, Any]:
        """Return the disposable record shape."""
        return {
            "case_id": self.case_id,
            "surface": self.surface,
            "revision": self.revision,
            "etag": self.etag,
        }


def lock_path_for(folder: Path, case_id: str) -> Path:
    """Return the disposable lock file for one case."""
    return id_path(folder, case_id)


def read_lock(folder: Path, case_id: str) -> LockRecord | None:
    """Read one lock, or None when no surface holds the case."""
    path = lock_path_for(folder, case_id)
    try:
        payload = json_loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    try:
        revision = int(payload.get("revision", 0))
    except (TypeError, ValueError):
        return None
    return LockRecord(
        case_id=str(payload.get("case_id", case_id)),
        surface=str(payload.get("surface", "")),
        revision=revision,
        etag=str(payload.get("etag", "")),
    )


def write_lock(folder: Path, record: LockRecord) -> Path:
    """Write one lock, creating the disposable folder only when it is needed."""
    folder.mkdir(parents=True, exist_ok=True)
    path = lock_path_for(folder, record.case_id)
    atomic_write_text(path, json.dumps(record.as_dict(), indent=2, sort_keys=True) + chr(10))
    return path


def clear_lock(folder: Path, case_id: str) -> bool:
    """Remove one lock, reporting whether anything was removed."""
    path = lock_path_for(folder, case_id)
    if not path.is_file():
        return False
    path.unlink()
    return True


def list_locks(folder: Path) -> tuple[LockRecord, ...]:
    """Return every held lock, oldest name first, skipping unreadable ones."""
    if not folder.is_dir():
        return ()
    records: list[LockRecord] = []
    for path in sorted(folder.glob("*.json")):
        record = read_lock(folder, path.stem)
        if record is not None:
            records.append(record)
    return tuple(records)


def edits_dir_for(layout_root: Path, durable_dir: str, edit_folder: str) -> Path:
    """Return the durable folder holding the structural edit records."""
    prefix = f"{durable_dir}/"
    relative = edit_folder if edit_folder.startswith(prefix) else f"{durable_dir}/{edit_folder}"
    return layout_root / relative


@dataclass(frozen=True, slots=True)
class HumanEdit:
    """One structural capture of a human edit: hashes, fields, actor, decision link."""

    schema_version: str
    edit_id: str
    case_id: str
    case_revision: int
    case_etag: str
    surface: str
    actor: str
    changed_fields: tuple[str, ...]
    before_hash: str
    after_hash: str
    note_path: str
    decision_id: str
    stamps: Mapping[str, str] = field(default_factory=dict)

    def as_record(self) -> dict[str, Any]:
        """Return the durable record shape the pinned schema describes."""
        return {
            "schema_version": self.schema_version,
            "edit_id": self.edit_id,
            "case_id": self.case_id,
            "case_revision": self.case_revision,
            "case_etag": self.case_etag,
            "surface": self.surface,
            "actor": self.actor,
            "changed_fields": list(self.changed_fields),
            "before_hash": self.before_hash,
            "after_hash": self.after_hash,
            "note_path": self.note_path,
            "decision_id": self.decision_id,
            "stamps": dict(self.stamps),
        }


def new_edit(record: Mapping[str, Any]) -> HumanEdit:
    """Build one edit record, deriving its identity from its own content."""
    identity = json.dumps(
        {
            "case_id": record.get("case_id", ""),
            "case_revision": record.get("case_revision", 0),
            "surface": record.get("surface", ""),
            "after_hash": record.get("after_hash", ""),
        },
        sort_keys=True,
    )
    payload = dict(record)
    payload["edit_id"] = "he-" + _digest(identity)[:16]
    return HumanEdit(
        schema_version=str(payload.get("schema_version", "1")),
        edit_id=str(payload["edit_id"]),
        case_id=str(payload["case_id"]),
        case_revision=int(payload["case_revision"]),
        case_etag=str(payload["case_etag"]),
        surface=str(payload["surface"]),
        actor=str(payload["actor"]),
        changed_fields=tuple(str(item) for item in payload.get("changed_fields", ())),
        before_hash=str(payload["before_hash"]),
        after_hash=str(payload["after_hash"]),
        note_path=str(payload["note_path"]),
        decision_id=str(payload["decision_id"]),
        stamps=dict(payload.get("stamps", {})),
    )


def load_edits(folder: Path, schema: Mapping[str, Any]) -> tuple[HumanEdit, ...]:
    """Read the durable edit records through the pinned schema, skipping broken ones."""
    from assay_wiki.contract.validate import load_schema, validate_payload

    if not folder.is_dir():
        return ()
    resolved = schema or load_schema(folder.parent.parent, EDIT_SCHEMA)
    edits: list[HumanEdit] = []
    for path in sorted(folder.glob("*.json")):
        try:
            payload = json_loads(path.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if validate_payload(payload, resolved):
            continue
        try:
            edits.append(
                HumanEdit(
                    schema_version=str(payload["schema_version"]),
                    edit_id=str(payload["edit_id"]),
                    case_id=str(payload["case_id"]),
                    case_revision=int(payload["case_revision"]),
                    case_etag=str(payload["case_etag"]),
                    surface=str(payload["surface"]),
                    actor=str(payload["actor"]),
                    changed_fields=tuple(str(item) for item in payload["changed_fields"]),
                    before_hash=str(payload["before_hash"]),
                    after_hash=str(payload["after_hash"]),
                    note_path=str(payload["note_path"]),
                    decision_id=str(payload["decision_id"]),
                    stamps=dict(payload.get("stamps", {})),
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    return tuple(edits)


def save_edit(folder: Path, edit: HumanEdit, schema: Mapping[str, Any]) -> Path:
    """Write one edit record, refusing to write one that breaks the pinned schema."""
    from assay_wiki.contract.validate import validate_payload

    record = edit.as_record()
    problems = validate_payload(record, schema)
    if problems:
        raise ContractViolation(
            "the human edit record breaks its pinned schema: " + "; ".join(problems),
            hint="Report it: the edit capture is a contract failure.",
        )
    folder.mkdir(parents=True, exist_ok=True)
    path = id_path(folder, edit.edit_id)
    atomic_write_text(path, json.dumps(record, indent=2, sort_keys=True) + chr(10))
    return path


def note_path_for(layout_root: Path, note_folder: str, case_id: str) -> Path:
    """Return the note path for one case inside the review layer."""
    return id_path(layout_root / note_folder, case_id, ".md")
