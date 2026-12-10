"""Review cases: content-addressed, deduplicated, revisioned units of human attention.

Identity comes from the issue fingerprint, never a counter: the same issue detected twice
is one case with more evidence. Every case carries a revision and an ETag so a decision can
name the exact state it was made against, and a frozen base so staleness is recomputed by
hash, never by a clock.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Final

from ..errors import ReviewViolation
from ..version import stamps
from .assignment import now_iso
from .fsio import atomic_write_text
from .ids import id_path
from .jsonio import loads as json_loads

STATE_OPEN: Final[str] = "open"
STATE_DECIDED: Final[str] = "decided"
STATE_APPLIED: Final[str] = "applied"
STATE_CLOSED: Final[str] = "closed"
STATE_STALE: Final[str] = "stale"
STATES: Final[tuple[str, ...]] = (
    STATE_OPEN,
    STATE_DECIDED,
    STATE_APPLIED,
    STATE_CLOSED,
    STATE_STALE,
)
TERMINAL_STATES: Final[tuple[str, ...]] = (STATE_APPLIED, STATE_CLOSED)

CASE_SCHEMA: Final[str] = "schemas/case.schema.json"
DECISION_SCHEMA: Final[str] = "schemas/decision.schema.json"
REVIEW_ACTIONS_FILE: Final[str] = "review_actions.json"
ID_PREFIX: Final[str] = "rc-"
ID_HEX: Final[int] = 16
ETAG_HEX: Final[int] = 12

EMITTED_CODES: Final[tuple[str, ...]] = (
    "CASE_OPENED",
    "CASE_DEDUPLICATED",
    "CASE_EVIDENCE_MERGED",
    "CASE_EVIDENCE_INVALID",
    "CASE_TYPE_UNKNOWN",
    "CASE_NOT_FOUND",
    "CASE_NO_WORK",
    "CASE_NOT_OPEN",
    "CASE_RECORD_INVALID",
    "CASE_STALE",
    "CASE_CLOSED",
    "APPLY_READY",
    "APPLY_BLOCKED",
)


@dataclass(frozen=True, slots=True)
class Evidence:
    """One piece of evidence: it must name something the durable record set knows."""

    kind: str
    hash: str
    locator: str = ""
    source_id: str = ""
    proposal_id: str = ""
    detail: str = ""

    def as_dict(self) -> dict[str, Any]:
        """Return the record shape, omitting the fields this item does not carry."""
        built: dict[str, Any] = {"kind": self.kind, "hash": self.hash}
        for key in ("locator", "source_id", "proposal_id", "detail"):
            value = getattr(self, key)
            if value:
                built[key] = value
        return built

    def key(self) -> str:
        """Return the identity of this evidence item for deduplication."""
        return json.dumps(self.as_dict(), sort_keys=True)


@dataclass(frozen=True, slots=True)
class OperationBase:
    """The live hash an operation was written against, frozen into the case."""

    target: str
    base_hash: str | None

    def as_dict(self) -> dict[str, Any]:
        """Return the record shape."""
        return {"target": self.target, "base_hash": self.base_hash}


@dataclass(frozen=True, slots=True)
class CaseBase:
    """The frozen world the case was opened on; staleness is recomputed against it."""

    bundle_fingerprint: str
    assignment_id: str = ""
    assignment_contract_hash: str = ""
    proposal_id: str = ""
    operations: tuple[OperationBase, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        """Return the record shape, omitting what the case does not reference."""
        built: dict[str, Any] = {"bundle_fingerprint": self.bundle_fingerprint}
        if self.assignment_id:
            built["assignment_id"] = self.assignment_id
        if self.assignment_contract_hash:
            built["assignment_contract_hash"] = self.assignment_contract_hash
        if self.proposal_id:
            built["proposal_id"] = self.proposal_id
        if self.operations:
            built["operations"] = [item.as_dict() for item in self.operations]
        return built


@dataclass(frozen=True, slots=True)
class Deferral:
    """One recorded deferral: attention postponed, never silently dropped."""

    at: str
    actor: str
    note: str

    def as_dict(self) -> dict[str, Any]:
        """Return the record shape."""
        return {"at": self.at, "actor": self.actor, "note": self.note}


@dataclass(frozen=True, slots=True)
class Case:
    """One unit of human attention, identified by its issue fingerprint."""

    case_id: str
    kind: str
    target: str
    reason_code: str
    issue_fingerprint: str
    occurrence: int
    state: str
    revision: int
    etag: str
    evidence: tuple[Evidence, ...]
    base: CaseBase
    opened_at: str
    updated_at: str
    last_change_hash: str
    deferrals: tuple[Deferral, ...] = ()
    decision_ids: tuple[str, ...] = ()
    stamps: Mapping[str, str] = field(default_factory=dict)

    def as_record(self) -> dict[str, Any]:
        """Return the durable record shape the pinned schema describes."""
        return {
            "case_id": self.case_id,
            "kind": self.kind,
            "target": self.target,
            "reason_code": self.reason_code,
            "issue_fingerprint": self.issue_fingerprint,
            "occurrence": self.occurrence,
            "state": self.state,
            "revision": self.revision,
            "etag": self.etag,
            "evidence": [item.as_dict() for item in self.evidence],
            "base": self.base.as_dict(),
            "opened_at": self.opened_at,
            "updated_at": self.updated_at,
            "deferrals": [item.as_dict() for item in self.deferrals],
            "decision_ids": list(self.decision_ids),
            "last_change_hash": self.last_change_hash,
            "stamps": dict(self.stamps),
        }

    def validate(self, schema: Mapping[str, Any]) -> tuple[str, ...]:
        """Return every way this record breaks the pinned case schema."""
        from ..contract.validate import validate_payload

        return validate_payload(self.as_record(), schema)

    def as_dict(self) -> dict[str, Any]:
        """Return the command-facing view."""
        return self.as_record()


def issue_fingerprint_for(kind: str, target: str, reason_code: str) -> str:
    """Return the fingerprint of the issue, the identity of one review question."""
    payload = {"type": kind, "target": target, "reason": reason_code}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def case_id_for(issue_fingerprint: str, occurrence: int) -> str:
    """Return the id for one occurrence of one issue."""
    payload = {"issue_fingerprint": issue_fingerprint, "occurrence": occurrence}
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
    return f"{ID_PREFIX}{digest[:ID_HEX]}"


def last_change_hash_for(
    evidence: Sequence[Evidence],
    state: str,
    deferrals: Sequence[Deferral],
    decision_ids: Sequence[str],
) -> str:
    """Return the hash of everything that changed about the case."""
    payload = {
        "evidence": [item.as_dict() for item in evidence],
        "state": state,
        "deferrals": [item.as_dict() for item in deferrals],
        "decision_ids": list(decision_ids),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def etag_for(case_id: str, revision: int, issue_fingerprint: str, last_change: str) -> str:
    """Return the ETag a decision must name to prove it saw this state."""
    joined = f"{case_id}|{revision}|{issue_fingerprint}|{last_change}"
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:ETAG_HEX]


def open_case(
    *,
    kind: str,
    target: str,
    reason_code: str,
    evidence: Sequence[Evidence],
    base: CaseBase,
    operations: Sequence[OperationBase] = (),
    occurrence: int = 1,
) -> Case:
    """Open a case over one issue at one occurrence."""
    if operations:
        base = replace(base, operations=tuple(operations))
    fingerprint = issue_fingerprint_for(kind, target, reason_code)
    identity = case_id_for(fingerprint, occurrence)
    stamp = last_change_hash_for(tuple(evidence), STATE_OPEN, (), ())
    moment = now_iso()
    return Case(
        case_id=identity,
        kind=kind,
        target=target,
        reason_code=reason_code,
        issue_fingerprint=fingerprint,
        occurrence=occurrence,
        state=STATE_OPEN,
        revision=1,
        etag=etag_for(identity, 1, fingerprint, stamp),
        evidence=tuple(evidence),
        base=base,
        opened_at=moment,
        updated_at=moment,
        last_change_hash=stamp,
        stamps=dict(stamps()),
    )


def merge_evidence(case: Case, evidence: Sequence[Evidence]) -> Case:
    """Append new evidence; identical evidence changes nothing."""
    known = {item.key() for item in case.evidence}
    added = [item for item in evidence if item.key() not in known]
    if not added:
        return case
    merged = (*case.evidence, *added)
    stamp = last_change_hash_for(merged, case.state, case.deferrals, case.decision_ids)
    revision = case.revision + 1
    return replace(
        case,
        evidence=tuple(merged),
        revision=revision,
        last_change_hash=stamp,
        etag=etag_for(case.case_id, revision, case.issue_fingerprint, stamp),
        updated_at=now_iso(),
    )


def with_state(
    case: Case,
    state: str,
    *,
    decision_ids: Sequence[str] = (),
    deferrals: Sequence[Deferral] = (),
) -> Case:
    """Move the case to a new state; its identity and base never change."""
    decisions = tuple(decision_ids) if decision_ids else case.decision_ids
    deferred = tuple(deferrals) if deferrals else case.deferrals
    stamp = last_change_hash_for(case.evidence, state, deferred, decisions)
    revision = case.revision + 1
    return replace(
        case,
        state=state,
        revision=revision,
        decision_ids=decisions,
        deferrals=deferred,
        last_change_hash=stamp,
        etag=etag_for(case.case_id, revision, case.issue_fingerprint, stamp),
        updated_at=now_iso(),
    )


def cases_dir_for(layout_root: Path, durable_dir: str) -> Path:
    """Return the durable folder holding the cases."""
    return layout_root / durable_dir / "review" / "cases"


def load_review_actions(
    contract_dir: Path,
) -> tuple[Mapping[str, Any], tuple[str, ...]]:
    """Read the pinned review contract: the types, their bounded actions, human fields."""
    path = contract_dir / REVIEW_ACTIONS_FILE
    if not path.is_file():
        raise ReviewViolation(
            f"the review contract {path} is declared by the bundle and missing",
            code="CASE_TYPE_UNKNOWN",
            hint="Restore contracts/review_actions.json.",
        )
    try:
        payload = json_loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ReviewViolation(
            f"the review contract {path} is not readable JSON: {exc}",
            code="CASE_TYPE_UNKNOWN",
        ) from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("types"), list):
        raise ReviewViolation(
            f"the review contract {path} needs a 'types' list",
            code="CASE_TYPE_UNKNOWN",
        )
    fields = payload.get("human_fields")
    if not isinstance(fields, list) or not fields:
        raise ReviewViolation(
            f"the review contract {path} needs a non-empty 'human_fields' list",
            code="DECISION_FIELDS_INVALID",
        )
    return payload, tuple(str(item) for item in fields)


def actions_for(contract: Mapping[str, Any], kind: str) -> tuple[str, ...]:
    """Return the bounded actions this case type allows, or an empty tuple."""
    for entry in contract.get("types", ()):
        if isinstance(entry, dict) and entry.get("type") == kind:
            allowed = entry.get("actions")
            if isinstance(allowed, list):
                return tuple(str(item) for item in allowed)
    return ()


def case_types(contract: Mapping[str, Any]) -> tuple[str, ...]:
    """Return every case type the review contract declares."""
    found: list[str] = []
    for entry in contract.get("types", ()):
        if isinstance(entry, dict) and entry.get("type"):
            found.append(str(entry["type"]))
    return tuple(found)


def save_case(folder: Path, case: Case, schema: Mapping[str, Any]) -> Path:
    """Write one case, refusing to write one that breaks the pinned schema."""
    problems = case.validate(schema)
    if problems:
        raise ReviewViolation(
            "a review case does not answer the pinned schema: " + "; ".join(problems[:4]),
            code="CASE_RECORD_INVALID",
            hint="Fix the code that built it; the schema is never relaxed to fit.",
        )
    folder.mkdir(parents=True, exist_ok=True)
    path = id_path(folder, case.case_id)
    atomic_write_text(path, json.dumps(case.as_record(), indent=2, sort_keys=True) + "\n")
    return path


def load_case(path: Path, schema: Mapping[str, Any]) -> Case:
    """Read one case record and check it against the pinned schema."""
    from ..contract.validate import validate_payload

    try:
        payload = json_loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ReviewViolation(
            f"the review case {path} is not readable JSON: {exc}",
            code="CASE_RECORD_INVALID",
        ) from exc
    problems = validate_payload(payload, schema)
    if problems:
        raise ReviewViolation(
            f"the review case {path} does not answer the pinned schema: " + "; ".join(problems[:4]),
            code="CASE_RECORD_INVALID",
        )
    base = payload["base"]
    operations = base.get("operations", [])
    return Case(
        case_id=str(payload["case_id"]),
        kind=str(payload["kind"]),
        target=str(payload["target"]),
        reason_code=str(payload["reason_code"]),
        issue_fingerprint=str(payload["issue_fingerprint"]),
        occurrence=int(payload["occurrence"]),
        state=str(payload["state"]),
        revision=int(payload["revision"]),
        etag=str(payload["etag"]),
        evidence=tuple(
            Evidence(
                kind=str(item["kind"]),
                hash=str(item["hash"]),
                locator=str(item.get("locator", "")),
                source_id=str(item.get("source_id", "")),
                proposal_id=str(item.get("proposal_id", "")),
                detail=str(item.get("detail", "")),
            )
            for item in payload["evidence"]
        ),
        base=CaseBase(
            bundle_fingerprint=str(base["bundle_fingerprint"]),
            assignment_id=str(base.get("assignment_id", "")),
            assignment_contract_hash=str(base.get("assignment_contract_hash", "")),
            proposal_id=str(base.get("proposal_id", "")),
            operations=tuple(
                OperationBase(
                    target=str(item["target"]),
                    base_hash=item.get("base_hash"),
                )
                for item in operations
            ),
        ),
        opened_at=str(payload["opened_at"]),
        updated_at=str(payload["updated_at"]),
        last_change_hash=str(payload["last_change_hash"]),
        deferrals=tuple(
            Deferral(at=str(item["at"]), actor=str(item["actor"]), note=str(item["note"]))
            for item in payload["deferrals"]
        ),
        decision_ids=tuple(str(item) for item in payload["decision_ids"]),
        stamps=dict(payload["stamps"]),
    )


def load_cases(folder: Path, schema: Mapping[str, Any]) -> tuple[Case, ...]:
    """Read every readable case, in sorted order."""
    if not folder.is_dir():
        return ()
    found: list[Case] = []
    for path in sorted(folder.glob("*.json")):
        try:
            found.append(load_case(path, schema))
        except ReviewViolation:
            continue
    return tuple(found)


def broken_cases(folder: Path, schema: Mapping[str, Any]) -> tuple[str, ...]:
    """Return the case record names that do not answer the pinned schema."""
    if not folder.is_dir():
        return ()
    broken: list[str] = []
    for path in sorted(folder.glob("*.json")):
        try:
            load_case(path, schema)
        except ReviewViolation:
            broken.append(path.name)
    return tuple(broken)


def find_active(cases: Sequence[Case], issue_fingerprint: str) -> Case | None:
    """Return the open case for an issue, if one is open."""
    for item in cases:
        if item.issue_fingerprint == issue_fingerprint and item.state == STATE_OPEN:
            return item
    return None


def next_occurrence(cases: Sequence[Case], issue_fingerprint: str) -> int:
    """Return the occurrence number for a re-detected closed issue."""
    seen = [item.occurrence for item in cases if item.issue_fingerprint == issue_fingerprint]
    return (max(seen) + 1) if seen else 1


def replaced_ids(cases: Sequence[Any]) -> set[str]:
    """Stale cases a newer occurrence of the same issue took over (spec 0009 re-detect).

    They stay as history but wait for nobody: Review, triage, the sweep and the problem list
    all leave them out (spec 0048 C-8).
    """
    latest: dict[str, int] = {}
    for item in cases:
        latest[item.issue_fingerprint] = max(latest.get(item.issue_fingerprint, 0), item.occurrence)
    return {
        item.case_id
        for item in cases
        if item.state == STATE_STALE and item.occurrence < latest[item.issue_fingerprint]
    }


__all__ = [
    "CASE_SCHEMA",
    "DECISION_SCHEMA",
    "EMITTED_CODES",
    "REVIEW_ACTIONS_FILE",
    "STATES",
    "STATE_APPLIED",
    "STATE_CLOSED",
    "STATE_DECIDED",
    "STATE_OPEN",
    "STATE_STALE",
    "Case",
    "CaseBase",
    "Deferral",
    "Evidence",
    "OperationBase",
    "actions_for",
    "broken_cases",
    "case_id_for",
    "case_types",
    "cases_dir_for",
    "etag_for",
    "find_active",
    "issue_fingerprint_for",
    "last_change_hash_for",
    "load_case",
    "load_cases",
    "load_review_actions",
    "merge_evidence",
    "next_occurrence",
    "open_case",
    "replaced_ids",
    "save_case",
    "with_state",
]
