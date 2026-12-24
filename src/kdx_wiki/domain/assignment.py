"""The work contract: a frozen, bounded, content-addressed assignment.

The system issues the scope; the agent works inside it. The contract freezes the sources,
the read paths, the allowed actions, the stop conditions, the numeric limits, and the
hashes of the scan, the editorial contract, and the bundle it was taken on. When any of
those move, the contract is stale — decided by recomputing hashes, never by a clock.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from ..errors import AssignmentViolation
from ..version import stamps
from .fsio import atomic_write_text
from .ids import id_path
from .jsonio import loads as json_loads

STATE_ISSUED: Final[str] = "issued"
STATE_SUBMITTED: Final[str] = "submitted"
STATE_STALE: Final[str] = "stale"
STATE_SUPERSEDED: Final[str] = "superseded"
STATE_CLOSED: Final[str] = "closed"
STATE_FAILED: Final[str] = "failed"
STATES: Final[tuple[str, ...]] = (
    STATE_ISSUED,
    STATE_SUBMITTED,
    STATE_STALE,
    STATE_SUPERSEDED,
    STATE_CLOSED,
    STATE_FAILED,
)
TERMINAL_STATES: Final[tuple[str, ...]] = (STATE_SUPERSEDED, STATE_CLOSED, STATE_FAILED)

ASSIGNMENT_SCHEMA: Final[str] = "schemas/assignment.schema.json"
EDITORIAL_SCHEMA: Final[str] = "schemas/editorial.schema.json"
ALLOWLIST_FILE: Final[str] = "allowlist.json"
ID_PREFIX: Final[str] = "as-"
ID_HEX: Final[int] = 16

DEFAULT_EDITORIAL: Final[Mapping[str, Any]] = {
    "canonical_language": "en",
    "profile": (
        "Write short, sourced knowledge notes. One idea per note. Every factual claim "
        "carries an exact excerpt from a captured source."
    ),
    "templates": ["# {title}", "", "## Claim", "", "## Evidence", "", "## Open questions"],
    "guidance": [],
}

EMITTED_CODES: Final[tuple[str, ...]] = (
    "ASSIGNMENT_ISSUED",
    "ASSIGNMENT_CURRENT",
    "ASSIGNMENT_STALE",
    "ASSIGNMENT_SUPERSEDED",
    "ASSIGNMENT_CLOSED",
    "ASSIGNMENT_NOT_FOUND",
    "ASSIGNMENT_RECORD_INVALID",
    "ASSIGNMENT_NO_WORK",
    "ASSIGNMENT_LIMITS_INVALID",
    "EDITORIAL_DEFAULTS_USED",
    "EDITORIAL_INVALID",
    "ALLOWLIST_MISSING",
    "ALLOWLIST_INVALID",
)


@dataclass(frozen=True, slots=True)
class FrozenSource:
    """One source the agent is allowed to read and cite."""

    source_id: str
    locator: str
    body_hash: str

    def as_dict(self) -> dict[str, Any]:
        """Return the record shape."""
        return {"source_id": self.source_id, "locator": self.locator, "body_hash": self.body_hash}


@dataclass(frozen=True, slots=True)
class Limits:
    """The numeric bounds automatic scope may not exceed."""

    max_sources: int
    max_pages: int
    max_anchors: int
    max_bytes_per_page: int

    def as_dict(self) -> dict[str, Any]:
        """Return the record shape."""
        return {
            "max_sources": self.max_sources,
            "max_pages": self.max_pages,
            "max_anchors": self.max_anchors,
            "max_bytes_per_page": self.max_bytes_per_page,
        }

    def invalid(self) -> tuple[str, ...]:
        """Return the limit names that are not positive."""
        return tuple(
            name
            for name, value in (
                ("max_sources", self.max_sources),
                ("max_pages", self.max_pages),
                ("max_anchors", self.max_anchors),
                ("max_bytes_per_page", self.max_bytes_per_page),
            )
            if value < 1
        )


@dataclass(frozen=True, slots=True)
class Submission:
    """One submission recorded against the contract."""

    proposal_id: str
    outcome: str
    at: str

    def as_dict(self) -> dict[str, Any]:
        """Return the record shape."""
        return {"proposal_id": self.proposal_id, "outcome": self.outcome, "at": self.at}


@dataclass(frozen=True, slots=True)
class Assignment:
    """The frozen bounded scope an external agent may read, touch, and submit."""

    assignment_id: str
    state: str
    revision: int
    scan_fingerprint: str
    editorial_fingerprint: str
    bundle_fingerprint: str
    sources: tuple[FrozenSource, ...]
    read_paths: tuple[str, ...]
    allowed_actions: tuple[str, ...]
    stop_conditions: tuple[str, ...]
    limits: Limits
    stamps: Mapping[str, str]
    issued_at: str
    corrections_used: int = 0
    submissions: tuple[Submission, ...] = ()
    superseded_by: tuple[str, ...] = ()
    contract_hash: str = ""

    def frozen_payload(self) -> dict[str, Any]:
        """Return exactly the content the id is a pure function of."""
        return {
            "scan_fingerprint": self.scan_fingerprint,
            "editorial_fingerprint": self.editorial_fingerprint,
            "bundle_fingerprint": self.bundle_fingerprint,
            "sources": [item.as_dict() for item in self.sources],
            "read_paths": list(self.read_paths),
            "allowed_actions": list(self.allowed_actions),
            "stop_conditions": list(self.stop_conditions),
            "limits": self.limits.as_dict(),
            "stamps": dict(self.stamps),
        }

    def as_record(self) -> dict[str, Any]:
        """Return the durable record shape the pinned schema describes."""
        record = self.frozen_payload()
        record.update(
            {
                "assignment_id": self.assignment_id,
                "state": self.state,
                "revision": self.revision,
                "issued_at": self.issued_at,
                "corrections_used": self.corrections_used,
                "submissions": [item.as_dict() for item in self.submissions],
                "superseded_by": list(self.superseded_by),
                "contract_hash": self.contract_hash,
            }
        )
        return record

    def validate(self, schema: Mapping[str, Any]) -> tuple[str, ...]:
        """Return every way this record breaks the pinned assignment schema."""
        from ..contract.validate import validate_payload

        return validate_payload(self.as_record(), schema)

    def as_dict(self) -> dict[str, Any]:
        """Return the command-facing view."""
        return self.as_record()


def contract_hash_of(payload: Mapping[str, Any]) -> str:
    """Return the hash of the frozen content, in a stable canonical form."""
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def assignment_id_for(contract_hash: str) -> str:
    """Return the id for a frozen contract."""
    return f"{ID_PREFIX}{contract_hash[:ID_HEX]}"


def now_iso() -> str:
    """Return the current UTC instant, to the second."""
    return datetime.now(UTC).isoformat(timespec="seconds")


def freeze(
    *,
    scan_fingerprint: str,
    editorial_fingerprint: str,
    bundle_fingerprint: str,
    sources: Sequence[FrozenSource],
    read_paths: Sequence[str],
    allowed_actions: Sequence[str],
    stop_conditions: Sequence[str],
    limits: Limits,
    revision: int = 1,
) -> Assignment:
    """Freeze a contract and derive its content-addressed id."""
    problems = limits.invalid()
    if problems:
        raise AssignmentViolation(
            "these assignment limits are not positive numbers: " + ", ".join(problems),
            code="ASSIGNMENT_LIMITS_INVALID",
            hint="Fix modules.assignment.*; limits bound automatic scope.",
        )
    payload = {
        "scan_fingerprint": scan_fingerprint,
        "editorial_fingerprint": editorial_fingerprint,
        "bundle_fingerprint": bundle_fingerprint,
        "sources": [item.as_dict() for item in sorted(sources, key=lambda s: s.locator)],
        "read_paths": sorted(set(read_paths)),
        "allowed_actions": sorted(set(allowed_actions)),
        "stop_conditions": list(stop_conditions),
        "limits": limits.as_dict(),
        "stamps": dict(stamps()),
    }
    digest = contract_hash_of(payload)
    return Assignment(
        assignment_id=assignment_id_for(digest),
        state=STATE_ISSUED,
        revision=revision,
        scan_fingerprint=scan_fingerprint,
        editorial_fingerprint=editorial_fingerprint,
        bundle_fingerprint=bundle_fingerprint,
        sources=tuple(sorted(sources, key=lambda s: s.locator)),
        read_paths=tuple(sorted(set(read_paths))),
        allowed_actions=tuple(sorted(set(allowed_actions))),
        stop_conditions=tuple(stop_conditions),
        limits=limits,
        stamps=dict(stamps()),
        issued_at=now_iso(),
        contract_hash=digest,
    )


def assignments_dir_for(layout_root: Path, durable_dir: str) -> Path:
    """Return the durable folder holding work contracts."""
    return layout_root / durable_dir / "assignments"


def proposals_dir_for(layout_root: Path, durable_dir: str) -> Path:
    """Return the durable folder holding typed proposals."""
    return layout_root / durable_dir / "proposals"


def editorial_path(layout_root: Path, durable_dir: str) -> Path:
    """Return the durable editorial contract file."""
    return layout_root / durable_dir / "editorial" / "profile.json"


def read_editorial(path: Path, schema: Mapping[str, Any]) -> tuple[Mapping[str, Any], bool]:
    """Read the editorial contract, or the built-in defaults when it does not exist."""
    if not path.is_file():
        return DEFAULT_EDITORIAL, True
    try:
        payload = json_loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise AssignmentViolation(
            f"the editorial contract {path} is not readable JSON: {exc}",
            code="EDITORIAL_INVALID",
            hint="Repair or remove data/editorial/profile.json; the system never rewrites it.",
        ) from exc
    from ..contract.validate import validate_payload

    problems = validate_payload(payload, schema)
    if problems:
        raise AssignmentViolation(
            f"the editorial contract {path} does not answer the pinned schema: "
            + "; ".join(problems[:3]),
            code="EDITORIAL_INVALID",
            hint="Repair data/editorial/profile.json against the pinned editorial schema.",
        )
    return payload, False


def editorial_fingerprint_of(payload: Mapping[str, Any]) -> str:
    """Return the hash of the editorial contract as frozen."""
    return hashlib.sha256(json.dumps(dict(payload), sort_keys=True).encode("utf-8")).hexdigest()


def load_allowlist(contract_dir: Path) -> tuple[tuple[Mapping[str, Any], ...], tuple[str, ...]]:
    """Read the pinned mutation allowlist: the actions and the forbidden prefixes."""
    path = contract_dir / ALLOWLIST_FILE
    if not path.is_file():
        raise AssignmentViolation(
            f"the mutation allowlist {path} is declared by the bundle and missing",
            code="ALLOWLIST_MISSING",
            hint="Restore contracts/allowlist.json; writes are allowlisted, never guessed.",
        )
    try:
        payload = json_loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise AssignmentViolation(
            f"the mutation allowlist {path} is not readable JSON: {exc}",
            code="ALLOWLIST_INVALID",
        ) from exc
    actions = payload.get("actions")
    prefixes = payload.get("forbidden_prefixes")
    if not isinstance(actions, list) or not isinstance(prefixes, list):
        raise AssignmentViolation(
            f"the mutation allowlist {path} needs 'actions' and 'forbidden_prefixes' lists",
            code="ALLOWLIST_INVALID",
        )
    clean: list[Mapping[str, Any]] = []
    for action in actions:
        if not isinstance(action, dict) or "name" not in action or "layer" not in action:
            raise AssignmentViolation(
                f"the mutation allowlist {path} has an action without a name and a layer",
                code="ALLOWLIST_INVALID",
            )
        clean.append(action)
    return tuple(clean), tuple(str(item) for item in prefixes)


def save_assignment(folder: Path, assignment: Assignment, schema: Mapping[str, Any]) -> Path:
    """Write one contract, refusing to write one that breaks the pinned schema."""
    problems = assignment.validate(schema)
    if problems:
        raise AssignmentViolation(
            "a work contract does not answer the pinned schema: " + "; ".join(problems[:4]),
            code="ASSIGNMENT_RECORD_INVALID",
            hint="Fix the code that built the contract; the schema is never relaxed to fit.",
        )
    folder.mkdir(parents=True, exist_ok=True)
    path = id_path(folder, assignment.assignment_id)
    atomic_write_text(path, json.dumps(assignment.as_record(), indent=2, sort_keys=True) + "\n")
    return path


def load_assignment(path: Path, schema: Mapping[str, Any]) -> Assignment:
    """Read one contract record and check it against the pinned schema."""
    try:
        payload = json_loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise AssignmentViolation(
            f"the work contract {path} is not readable JSON: {exc}",
            code="ASSIGNMENT_RECORD_INVALID",
            hint="Restore the record; the system never rewrites durable history by itself.",
        ) from exc
    from ..contract.validate import validate_payload

    problems = validate_payload(payload, schema)
    if problems:
        raise AssignmentViolation(
            f"the work contract {path} does not answer the pinned schema: "
            + "; ".join(problems[:4]),
            code="ASSIGNMENT_RECORD_INVALID",
            hint="Restore the record or repair it by hand.",
        )
    limits = payload["limits"]
    return Assignment(
        assignment_id=str(payload["assignment_id"]),
        state=str(payload["state"]),
        revision=int(payload["revision"]),
        scan_fingerprint=str(payload["scan_fingerprint"]),
        editorial_fingerprint=str(payload["editorial_fingerprint"]),
        bundle_fingerprint=str(payload["bundle_fingerprint"]),
        sources=tuple(
            FrozenSource(
                source_id=str(item["source_id"]),
                locator=str(item["locator"]),
                body_hash=str(item["body_hash"]),
            )
            for item in payload["sources"]
        ),
        read_paths=tuple(str(item) for item in payload["read_paths"]),
        allowed_actions=tuple(str(item) for item in payload["allowed_actions"]),
        stop_conditions=tuple(str(item) for item in payload["stop_conditions"]),
        limits=Limits(
            max_sources=int(limits["max_sources"]),
            max_pages=int(limits["max_pages"]),
            max_anchors=int(limits["max_anchors"]),
            max_bytes_per_page=int(limits["max_bytes_per_page"]),
        ),
        stamps=dict(payload["stamps"]),
        issued_at=str(payload["issued_at"]),
        corrections_used=int(payload["corrections_used"]),
        submissions=tuple(
            Submission(
                proposal_id=str(item["proposal_id"]),
                outcome=str(item["outcome"]),
                at=str(item["at"]),
            )
            for item in payload["submissions"]
        ),
        superseded_by=tuple(str(item) for item in payload["superseded_by"]),
        contract_hash=str(payload["contract_hash"]),
    )


def load_assignments(folder: Path, schema: Mapping[str, Any]) -> tuple[Assignment, ...]:
    """Read every readable contract, in sorted order."""
    if not folder.is_dir():
        return ()
    found: list[Assignment] = []
    for path in sorted(folder.glob("*.json")):
        try:
            found.append(load_assignment(path, schema))
        except AssignmentViolation:
            continue
    return tuple(found)


def broken_assignments(folder: Path, schema: Mapping[str, Any]) -> tuple[str, ...]:
    """Return the record names that do not answer the pinned schema."""
    if not folder.is_dir():
        return ()
    broken: list[str] = []
    for path in sorted(folder.glob("*.json")):
        try:
            load_assignment(path, schema)
        except AssignmentViolation:
            broken.append(path.name)
    return tuple(broken)


def with_state(
    assignment: Assignment,
    state: str,
    *,
    submissions: Sequence[Submission] = (),
    corrections_used: int | None = None,
    superseded_by: Sequence[str] = (),
) -> Assignment:
    """Return the same frozen contract in a new state; frozen fields never change."""
    return Assignment(
        assignment_id=assignment.assignment_id,
        state=state,
        revision=assignment.revision,
        scan_fingerprint=assignment.scan_fingerprint,
        editorial_fingerprint=assignment.editorial_fingerprint,
        bundle_fingerprint=assignment.bundle_fingerprint,
        sources=assignment.sources,
        read_paths=assignment.read_paths,
        allowed_actions=assignment.allowed_actions,
        stop_conditions=assignment.stop_conditions,
        limits=assignment.limits,
        stamps=assignment.stamps,
        issued_at=assignment.issued_at,
        corrections_used=(
            assignment.corrections_used if corrections_used is None else corrections_used
        ),
        submissions=tuple(submissions) if submissions else assignment.submissions,
        superseded_by=tuple(superseded_by) if superseded_by else assignment.superseded_by,
        contract_hash=assignment.contract_hash,
    )


def open_assignment(assignments: Sequence[Assignment]) -> Assignment | None:
    """Return the one contract that accepts submissions, if any."""
    for assignment in assignments:
        if assignment.state == STATE_ISSUED:
            return assignment
    return None


__all__ = [
    "ALLOWLIST_FILE",
    "ASSIGNMENT_SCHEMA",
    "DEFAULT_EDITORIAL",
    "EDITORIAL_SCHEMA",
    "EMITTED_CODES",
    "STATES",
    "STATE_CLOSED",
    "STATE_FAILED",
    "STATE_ISSUED",
    "STATE_STALE",
    "STATE_SUBMITTED",
    "STATE_SUPERSEDED",
    "TERMINAL_STATES",
    "Assignment",
    "FrozenSource",
    "Limits",
    "Submission",
    "assignments_dir_for",
    "broken_assignments",
    "contract_hash_of",
    "editorial_fingerprint_of",
    "editorial_path",
    "freeze",
    "load_allowlist",
    "load_assignment",
    "load_assignments",
    "now_iso",
    "open_assignment",
    "proposals_dir_for",
    "read_editorial",
    "save_assignment",
    "with_state",
]
