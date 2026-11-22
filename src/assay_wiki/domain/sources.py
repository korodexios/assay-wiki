"""Source identity: precise, hash-bound, and never inferred.

A source is captured material. Its identity is a normalized-body hash, a stored-file
hash, a canonicalized locator, and an explicit family chain. Editing a captured source is
drift — a signal — and the record is never rewritten: a new capture is added instead.
"""

from __future__ import annotations

import hashlib
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from ..contract.validate import validate_payload
from ..errors import SourceViolation
from ..version import stamps
from .fsio import atomic_write_text
from .ids import id_path
from .jsonio import loads as json_loads

ORIGINS: Final[tuple[str, ...]] = ("unknown", "external", "human", "ai", "mixed")
SOURCE_SCHEMA: Final[str] = "schemas/source.schema.json"
ID_PREFIX: Final[str] = "src-"
ID_HEX: Final[int] = 16
HASH_HEX: Final[int] = 64

EMITTED_CODES: Final[tuple[str, ...]] = (
    "SOURCE_CAPTURED",
    "SOURCE_ALREADY_REGISTERED",
    "SOURCE_NEW",
    "SOURCE_DRIFT",
    "SOURCE_MISSING",
    "SOURCE_DUPLICATE",
    "SOURCE_LOCATOR_INVALID",
    "SOURCE_OUTSIDE_LAYER",
    "SOURCE_UNREADABLE",
    "SOURCE_RECORD_INVALID",
    "SOURCE_SUPERSEDES_UNKNOWN",
    "SOURCE_NOT_FOUND",
    "SOURCE_SET_OK",
)


def normalize_body(text: str) -> str:
    """Fold line endings, trim trailing spaces, collapse blank runs, and normalize NFC."""
    folded = text.replace("\r\n", "\n").replace("\r", "\n")
    kept: list[str] = []
    blanks = 0
    for line in folded.split("\n"):
        trimmed = line.rstrip()
        if trimmed == "":
            blanks += 1
            if blanks > 1:
                continue
        else:
            blanks = 0
        kept.append(trimmed)
    while kept and kept[-1] == "":
        kept.pop()
    return unicodedata.normalize("NFC", "\n".join(kept))


def body_hash_of(text: str) -> str:
    """Return the hash of the normalized body."""
    return hashlib.sha256(normalize_body(text).encode("utf-8")).hexdigest()


def file_hash_of(data: bytes) -> str:
    """Return the hash of the exact stored bytes."""
    return hashlib.sha256(data).hexdigest()


def source_id_for(body_hash: str) -> str:
    """Return the source id for a body hash: identical bodies are one source."""
    return f"{ID_PREFIX}{body_hash[:ID_HEX]}"


@dataclass(frozen=True, slots=True)
class SourceIdentity:
    """One captured source, as the ledger knows it."""

    source_id: str
    body_hash: str
    file_hash: str
    locator: str
    captured_at: str
    origin: str = "unknown"
    language: str | None = None
    supersedes: tuple[str, ...] = ()
    superseded_by: tuple[str, ...] = ()
    stamps: Mapping[str, str] = field(default_factory=dict)

    def as_record(self) -> dict[str, Any]:
        """Return the durable record shape the pinned schema describes."""
        return {
            "source_id": self.source_id,
            "body_hash": self.body_hash,
            "file_hash": self.file_hash,
            "locator": self.locator,
            "captured_at": self.captured_at,
            "origin": self.origin,
            "language": self.language,
            "supersedes": list(self.supersedes),
            "superseded_by": list(self.superseded_by),
            "stamps": dict(self.stamps),
        }

    def as_dict(self) -> dict[str, Any]:
        """Return the same view as the record, for command output."""
        return self.as_record()

    def validate(self, schema: Mapping[str, Any]) -> tuple[str, ...]:
        """Return every way this record breaks the pinned source schema."""
        return validate_payload(self.as_record(), schema)


@dataclass(frozen=True, slots=True)
class CaptureResult:
    """What a capture did: the identity it settled on, the code that says why, and the path."""

    identity: SourceIdentity
    outcome_code: str
    path: Path | None


def canonical_locator(layout_root: Path, layer_root: Path, target: Path) -> str:
    """Return the vault-relative canonical locator for a path inside the capture layer."""
    resolved = Path(target)
    if not resolved.is_absolute():
        resolved = layout_root / resolved
    try:
        relative = resolved.resolve().relative_to(layer_root.resolve())
    except ValueError as exc:
        raise SourceViolation(
            f"{resolved} is not inside the capture layer {layer_root}",
            code="SOURCE_OUTSIDE_LAYER",
            hint="Capture into the raw layer; knowledge and review material is never captured.",
        ) from exc
    parts = [part for part in relative.as_posix().split("/") if part and part != "."]
    if not parts or any(part == ".." for part in parts):
        raise SourceViolation(
            f"{relative.as_posix()!r} is not a usable locator",
            code="SOURCE_LOCATOR_INVALID",
            hint="Use a relative POSIX path with no '.' or '..' segment.",
        )
    return "/".join(parts)


def read_bytes(path: Path) -> bytes:
    """Read a source file's bytes, refusing anything that is not UTF-8 text."""
    try:
        data = path.read_bytes()
    except FileNotFoundError as exc:
        raise SourceViolation(
            f"{path} is not there to capture",
            code="SOURCE_MISSING",
            hint="Capture needs an existing file; a missing path is a loss, not a read error.",
        ) from exc
    except OSError as exc:
        raise SourceViolation(
            f"{path} could not be read: {exc.strerror or exc}",
            code="SOURCE_UNREADABLE",
            hint="Check the file; binary material enters through a declared adapter.",
        ) from exc
    try:
        data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SourceViolation(
            f"{path} is not UTF-8 text",
            code="SOURCE_UNREADABLE",
            hint="Binary or mis-encoded material needs a declared adapter, not a capture.",
        ) from exc
    return data


def identity_for(
    path: Path, locator: str, *, origin: str = "unknown", language: str | None = None
) -> SourceIdentity:
    """Build the identity for the bytes at *path*, with no inference of any kind."""
    if origin not in ORIGINS:
        raise SourceViolation(
            f"origin {origin!r} is not one of {', '.join(ORIGINS)}",
            code="SOURCE_RECORD_INVALID",
            hint="Authorship origin is attested, never inferred: use 'unknown' when unsure.",
        )
    data = read_bytes(path)
    body = body_hash_of(data.decode("utf-8"))
    return SourceIdentity(
        source_id=source_id_for(body),
        body_hash=body,
        file_hash=file_hash_of(data),
        locator=locator,
        captured_at=datetime.now(UTC).isoformat(timespec="seconds"),
        origin=origin,
        language=language,
        stamps=stamps(),
    )


def record_path(sources_dir: Path, source_id: str) -> Path:
    """Return the durable path of one source record."""
    return id_path(sources_dir, source_id)


def write_record(sources_dir: Path, identity: SourceIdentity, schema: Mapping[str, Any]) -> Path:
    """Write one record, refusing to write one that breaks the pinned schema."""
    problems = identity.validate(schema)
    if problems:
        raise SourceViolation(
            "a source record does not answer to the pinned schema: " + "; ".join(problems[:4]),
            code="SOURCE_RECORD_INVALID",
            hint="Fix the code that built the record; the schema is never relaxed to fit.",
        )
    sources_dir.mkdir(parents=True, exist_ok=True)
    path = record_path(sources_dir, identity.source_id)
    atomic_write_text(
        path,
        __import__("json").dumps(identity.as_record(), indent=2, sort_keys=True) + "\n",
    )
    return path


def load_record(path: Path, schema: Mapping[str, Any]) -> SourceIdentity:
    """Read one record and check it against the pinned schema."""
    try:
        payload = json_loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SourceViolation(
            f"the source record {path} is not readable JSON: {exc}",
            code="SOURCE_RECORD_INVALID",
            hint="Restore the record; the system never rewrites durable history by itself.",
        ) from exc
    problems = validate_payload(payload, schema)
    if problems:
        raise SourceViolation(
            f"the source record {path} does not answer to the pinned schema: "
            + "; ".join(problems[:4]),
            code="SOURCE_RECORD_INVALID",
            hint="Restore the record or repair it by hand.",
        )
    return SourceIdentity(
        source_id=str(payload["source_id"]),
        body_hash=str(payload["body_hash"]),
        file_hash=str(payload["file_hash"]),
        locator=str(payload["locator"]),
        captured_at=str(payload["captured_at"]),
        origin=str(payload["origin"]),
        language=payload.get("language"),
        supersedes=tuple(str(item) for item in payload.get("supersedes", [])),
        superseded_by=tuple(str(item) for item in payload.get("superseded_by", [])),
        stamps=dict(payload.get("stamps", {})),
    )


def load_records(sources_dir: Path, schema: Mapping[str, Any]) -> tuple[SourceIdentity, ...]:
    """Read every source record, in sorted order."""
    if not sources_dir.is_dir():
        return ()
    return tuple(load_record(path, schema) for path in sorted(sources_dir.glob("*.json")))


def chain_is_resolvable(identity: SourceIdentity, known: Sequence[str]) -> str:
    """Return the first chain id that does not exist, or an empty string."""
    for named in (*identity.supersedes, *identity.superseded_by):
        if named not in known:
            return named
    return ""


def sources_dir_for(layout_root: Path, durable_dir: str) -> Path:
    """Return the durable folder that holds source records."""
    return layout_root / durable_dir / "sources"


#: The pinned schema of a retirement record, and the durable folder that holds them.
RETIREMENT_SCHEMA: Final[str] = "schemas/source_retirement.schema.json"


def retired_dir_for(layout_root: Path, durable_dir: str) -> Path:
    """Return the durable folder that holds source retirement records."""
    return layout_root / durable_dir / "sources-retired"


def write_retirement(folder: Path, record: Mapping[str, Any], schema: Mapping[str, Any]) -> Path:
    """Write one retirement record, refusing one that breaks the pinned schema.

    A retirement says a registered capture left the capture layer on purpose: its bytes were
    kept as a tombstone, and the scan no longer expects them at the locator. It never rewrites
    the source record itself.
    """
    problems = validate_payload(dict(record), schema)
    if problems:
        raise SourceViolation(
            "a retirement record does not answer to the pinned schema: " + "; ".join(problems[:4]),
            code="SOURCE_RECORD_INVALID",
            hint="Fix the code that built the record; the schema is never relaxed to fit.",
        )
    folder.mkdir(parents=True, exist_ok=True)
    path = record_path(folder, str(record["source_id"]))
    atomic_write_text(
        path, __import__("json").dumps(dict(record), indent=2, sort_keys=True) + chr(10)
    )
    return path


def load_retirements(folder: Path, schema: Mapping[str, Any]) -> tuple[dict[str, Any], ...]:
    """Every readable retirement record; a broken one is left out, so its source counts as gone."""
    if not folder.is_dir():
        return ()
    found: list[dict[str, Any]] = []
    for path in sorted(folder.glob(ID_PREFIX + "*.json")):
        try:
            payload = json_loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(payload, dict) and not validate_payload(payload, schema):
            found.append(payload)
    return tuple(found)
