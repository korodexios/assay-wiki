"""interchange: export-only knowledge, provenance, and a redacted support document.

Knowledge leaves the vault through one door that only opens outward. This layer owns the
declarations, the ids, the manifest and support documents, the redaction rules, and the
durable export ledger. It never imports and never mutates the knowledge layer.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from assay_wiki.contract.validate import validate_payload
from assay_wiki.errors import ContractViolation

from .fsio import atomic_write_text
from .ids import id_path
from .jsonio import loads as json_loads

NL = chr(10)

INTERCHANGE_CONTRACT: str = "interchange.json"
EXPORT_SCHEMA: str = "schemas/export_record.schema.json"

KIND_KNOWLEDGE: str = "knowledge"
KIND_PROVENANCE: str = "provenance"
KIND_SUPPORT: str = "support"

STATE_PREVIEWED: str = "previewed"
STATE_WRITTEN: str = "written"
STATE_REPLAYED: str = "replayed"
STATE_STALE: str = "stale"

DEST_REQUIRED: str = "required"
DEST_INSIDE: str = "inside"

EMITTED_CODES: tuple[str, ...] = (
    "INTX_READY",
    "INTX_EMPTY",
    "INTX_PREVIEW",
    "INTX_EXPORTED",
    "INTX_REPLAYED",
    "INTX_HELD",
    "INTX_DESTINATION_REQUIRED",
    "INTX_KIND_UNKNOWN",
    "INTX_DESTINATION_INSIDE",
    "INTX_DESTINATION_UNWRITABLE",
    "INTX_PLAN_UNKNOWN",
    "INTX_STALE",
    "INTX_LIMIT_EXCEEDED",
    "INTX_RECORD_INVALID",
    "INTX_REDACTED",
)


@dataclass(frozen=True, slots=True)
class InterchangeRules:
    """The pinned interchange contract."""

    export_folder: str
    state_folder: str
    export_prefix: str
    kinds: tuple[str, ...]
    manifest_name: str
    notes_folder: str
    provenance_name: str
    support_name: str
    max_notes: int
    max_document_chars: int


def interchange_rules(contract_dir: Path) -> InterchangeRules | None:
    """Read the pinned interchange contract."""
    try:
        payload = json_loads((contract_dir / INTERCHANGE_CONTRACT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    return InterchangeRules(
        export_folder=str(payload.get("export_folder", "data/interchange/exports")),
        state_folder=str(payload.get("state_folder", "var/interchange")),
        export_prefix=str(payload.get("export_prefix", "ix-")),
        kinds=tuple(str(item) for item in payload.get("kinds", (KIND_KNOWLEDGE,))),
        manifest_name=str(payload.get("manifest_name", "manifest.json")),
        notes_folder=str(payload.get("notes_folder", "knowledge")),
        provenance_name=str(payload.get("provenance_name", "provenance.json")),
        support_name=str(payload.get("support_name", "support.json")),
        max_notes=int(payload.get("max_notes", 400)),
        max_document_chars=int(payload.get("max_document_chars", 200000)),
    )


def export_id_for(kind: str, destination: str, manifest_fingerprint: str) -> str:
    """Identify one export by its kind, destination, and exact manifest."""
    payload = json.dumps([kind, str(Path(destination)), manifest_fingerprint], sort_keys=True)
    return "ix-" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def manifest_for(
    kind: str,
    fingerprint: str,
    counts: Mapping[str, int],
    rows: Sequence[Mapping[str, str]],
    stamps: Mapping[str, str],
) -> dict[str, Any]:
    """The manifest that binds an export to the exact state it was read from."""
    return {
        "schema_version": "1",
        "kind": kind,
        "fingerprint": fingerprint,
        "counts": dict(counts),
        "notes": [
            {"path": str(row["path"]), "hash": str(row["hash"])}
            for row in rows
        ],
        "stamps": dict(stamps),
    }


def manifest_fingerprint(manifest: Mapping[str, Any]) -> str:
    """A clock-free fingerprint of one manifest."""
    payload = json.dumps(dict(manifest), sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def destination_problem(destination: str, vault_root: Path) -> str:
    """Why a destination is refused, or nothing when the host may write there."""
    if not destination.strip():
        return DEST_REQUIRED
    target = Path(destination).expanduser()
    try:
        resolved = target.resolve()
    except OSError:
        return DEST_REQUIRED
    root = vault_root.resolve()
    if resolved == root or root in resolved.parents or resolved in root.parents:
        # Inside the vault, or a folder that contains it: either way the bundle (and its
        # manifest) would land among files this system does not own.
        return DEST_INSIDE
    return ""


FORBIDDEN_KEYS: tuple[str, ...] = ("body", "text", "excerpt", "secret", "token", "credential")


def _keys_of(value: Any) -> Iterable[str]:
    """Every mapping key anywhere in a document, however deeply nested."""
    if isinstance(value, Mapping):
        for key, item in value.items():
            yield str(key)
            yield from _keys_of(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _keys_of(item)


def _root_forms(vault_root: str) -> tuple[str, ...]:
    """The vault root as it may be written: native, forward slashes, JSON-escaped, any case."""
    forms = {vault_root, vault_root.replace("\\", "/"), json.dumps(vault_root)[1:-1]}
    return tuple(sorted(form.lower() for form in forms if form))


def redaction_problems(
    document: Mapping[str, Any], vault_root: str, paths: Iterable[str]
) -> tuple[str, ...]:
    """Name anything a support document must never carry: paths, bodies, secrets."""
    text = json.dumps(dict(document), sort_keys=True)
    lowered = text.lower()
    problems: list[str] = []
    if any(form in lowered for form in _root_forms(vault_root)):
        problems.append("vault_root")
    for path in paths:
        if path and ('"' + path + '"') in text:
            problems.append("path:" + path)
    present = set(_keys_of(document))
    for key in FORBIDDEN_KEYS:
        if key in present:
            problems.append("key:" + key)
    return tuple(problems)


def export_folder_for(root: Path, rules: InterchangeRules) -> Path:
    """The durable export ledger."""
    return root / rules.export_folder


def save_record(folder: Path, record: Mapping[str, Any], schema: Mapping[str, Any]) -> Path:
    """Write one durable export record, refusing to write a broken one."""
    problems = validate_payload(dict(record), schema)
    if problems:
        raise ContractViolation(
            "export record is invalid: " + "; ".join(str(item) for item in problems[:4]),
            hint="Report it: the export ledger is a contract failure.",
        )
    folder.mkdir(parents=True, exist_ok=True)
    path = id_path(folder, str(record["export_id"]))
    atomic_write_text(path, json.dumps(dict(record), indent=2, sort_keys=True) + NL)
    return path


def read_records(
    folder: Path, schema: Mapping[str, Any]
) -> tuple[tuple[dict[str, Any], ...], tuple[str, ...]]:
    """Read the export ledger and name the records that broke their contract."""
    if not folder.is_dir():
        return (), ()
    good: list[dict[str, Any]] = []
    broken: list[str] = []
    for path in sorted(folder.glob("ix-*.json")):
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


def load_record(folder: Path, export_id: str) -> dict[str, Any] | None:
    """Read one export record by id."""
    path = id_path(folder, export_id)
    if not path.is_file():
        return None
    try:
        payload = json_loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def note_relative(path: str, layer: str) -> str:
    """The path an exported note carries inside the bundle, below the notes folder."""
    pure = PurePosixPath(path)
    parts = pure.parts
    if parts and parts[0] == layer:
        parts = parts[1:]
    return "/".join(parts)
