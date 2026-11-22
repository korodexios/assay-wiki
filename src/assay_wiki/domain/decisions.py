"""Decisions: typed human actions on one exact case revision.

A decision names the revision and ETag it saw; approval re-runs deterministic validation
against live state before anything is queued. Decisions are immutable and append-only: a
changed mind is a new decision on a new revision, never an edit of the old one.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from ..errors import ReviewViolation
from ..version import stamps
from .assignment import now_iso
from .cases import Case
from .fsio import atomic_write_text
from .ids import id_path
from .jsonio import loads as json_loads

DECISION_SCHEMA: Final[str] = "schemas/decision.schema.json"
ID_PREFIX: Final[str] = "dc-"
ID_HEX: Final[int] = 16

OUTCOME_RECORDED: Final[str] = "recorded"
OUTCOME_REPLAY: Final[str] = "replay"
OUTCOME_STALE: Final[str] = "stale"
OUTCOME_REFUSED: Final[str] = "refused"
OUTCOMES: Final[tuple[str, ...]] = (
    OUTCOME_RECORDED,
    OUTCOME_REPLAY,
    OUTCOME_STALE,
    OUTCOME_REFUSED,
)

APPLY_ACTIONS: Final[tuple[str, ...]] = (
    "approve",
    "modify",
    "resolve_prefer_source",
    "resolve_keep_both_scoped",
    "resolve_rename_target",
    "resolve_split",
    "demote_silver",
)

EMITTED_CODES: Final[tuple[str, ...]] = (
    "DECISION_RECORDED",
    "DECISION_REPLAY",
    "DECISION_MALFORMED",
    "DECISION_ACTION_NOT_ALLOWED",
    "DECISION_UNKNOWN_CASE",
    "DECISION_STALE",
    "DECISION_REVALIDATION_FAILED",
    "DECISION_FIELDS_INVALID",
    "DECISION_DEFERRED",
    "DECISION_REJECTED",
    "CASE_NOT_OPEN",
    "APPLY_READY",
    "APPLY_BLOCKED",
)


@dataclass(frozen=True, slots=True)
class RevalidationCheck:
    """One named revalidation result, kept so the receipt can explain itself."""

    name: str
    ok: bool
    detail: str = ""

    def as_dict(self) -> dict[str, Any]:
        """Return the record shape."""
        built: dict[str, Any] = {"name": self.name, "ok": self.ok}
        if self.detail:
            built["detail"] = self.detail
        return built


@dataclass(frozen=True, slots=True)
class Revalidation:
    """The deterministic answer to 'is the world this decision assumes still live?'."""

    ok: bool
    checks: tuple[RevalidationCheck, ...]

    def as_dict(self) -> dict[str, Any]:
        """Return the record shape."""
        return {"ok": self.ok, "checks": [item.as_dict() for item in self.checks]}

    def failed(self) -> tuple[str, ...]:
        """Return the names of the checks that did not hold."""
        return tuple(item.name for item in self.checks if not item.ok)


@dataclass(frozen=True, slots=True)
class Decision:
    """One immutable typed action on one exact case revision."""

    decision_id: str
    case_id: str
    case_revision: int
    case_etag: str
    action: str
    fields: Mapping[str, str]
    actor: str
    note: str
    outcome: str
    reason_codes: tuple[str, ...]
    stamps: Mapping[str, str]
    decided_at: str
    revalidation: Revalidation

    def frozen_payload(self) -> dict[str, Any]:
        """Return exactly the content the id is a pure function of."""
        return {
            "case_id": self.case_id,
            "action": self.action,
            "revision": self.case_revision,
            "fields": dict(sorted(self.fields.items())),
            "actor": self.actor,
            "note": self.note,
        }

    def as_record(self) -> dict[str, Any]:
        """Return the durable record shape the pinned schema describes."""
        return {
            "decision_id": self.decision_id,
            "case_id": self.case_id,
            "case_revision": self.case_revision,
            "case_etag": self.case_etag,
            "action": self.action,
            "fields": dict(sorted(self.fields.items())),
            "actor": self.actor,
            "note": self.note,
            "outcome": self.outcome,
            "reason_codes": list(self.reason_codes),
            "stamps": dict(self.stamps),
            "decided_at": self.decided_at,
            "revalidation": self.revalidation.as_dict(),
        }

    def validate(self, schema: Mapping[str, Any]) -> tuple[str, ...]:
        """Return every way this record breaks the pinned decision schema."""
        from ..contract.validate import validate_payload

        return validate_payload(self.as_record(), schema)

    def as_dict(self) -> dict[str, Any]:
        """Return the command-facing view."""
        return self.as_record()


@dataclass(frozen=True, slots=True)
class DecisionResult:
    """What deciding did: the kind, the codes that explain it, and the record."""

    kind: str
    codes: tuple[str, ...]
    decision: Decision | None = None
    case: Case | None = None
    problems: tuple[str, ...] = ()


def decision_id_for(payload: Mapping[str, Any]) -> str:
    """Return the id of one decision payload: the same payload always gives the same id."""
    digest = hashlib.sha256(json.dumps(dict(payload), sort_keys=True).encode("utf-8")).hexdigest()
    return f"{ID_PREFIX}{digest[:ID_HEX]}"


def build_decision(
    case: Case,
    *,
    action: str,
    fields: Mapping[str, str],
    actor: str,
    note: str,
    outcome: str,
    reason_codes: Sequence[str],
    revalidation: Revalidation,
) -> Decision:
    """Build one decision record and derive its content-addressed id."""
    shell = Decision(
        decision_id="",
        case_id=case.case_id,
        case_revision=case.revision,
        case_etag=case.etag,
        action=action,
        fields=dict(fields),
        actor=actor or "unknown",
        note=note,
        outcome=outcome,
        reason_codes=tuple(reason_codes),
        stamps=dict(stamps()),
        decided_at=now_iso(),
        revalidation=revalidation,
    )
    return Decision(
        decision_id=decision_id_for(shell.frozen_payload()),
        case_id=shell.case_id,
        case_revision=shell.case_revision,
        case_etag=shell.case_etag,
        action=shell.action,
        fields=shell.fields,
        actor=shell.actor,
        note=shell.note,
        outcome=shell.outcome,
        reason_codes=shell.reason_codes,
        stamps=shell.stamps,
        decided_at=shell.decided_at,
        revalidation=shell.revalidation,
    )


def revalidate(
    case: Case,
    *,
    live_hash: Callable[[str], str | None],
    bundle_fingerprint: str,
    assignment_contract_hash: str | None,
    proposal_present: bool,
    target_allowed: Callable[[str], bool],
) -> Revalidation:
    """Re-check the frozen base against live state; nothing here guesses."""
    checks: list[RevalidationCheck] = [
        RevalidationCheck(
            name="bundle",
            ok=bool(bundle_fingerprint) and case.base.bundle_fingerprint == bundle_fingerprint,
            detail="" if bundle_fingerprint == case.base.bundle_fingerprint else "the bundle moved",
        ),
        RevalidationCheck(
            name="proposal_record",
            ok=(not case.base.proposal_id) or proposal_present,
            detail="" if proposal_present else "the proposal record is gone",
        ),
        RevalidationCheck(
            name="assignment_contract",
            ok=((not case.base.assignment_contract_hash) and True)
            or (case.base.assignment_contract_hash == (assignment_contract_hash or "")),
            detail=""
            if not case.base.assignment_contract_hash
            else (
                "the contract moved"
                if case.base.assignment_contract_hash != (assignment_contract_hash or "")
                else ""
            ),
        ),
    ]
    for operation in case.base.operations:
        current = live_hash(operation.target)
        checks.append(
            RevalidationCheck(
                name="base_hashes",
                ok=current == operation.base_hash,
                detail="" if current == operation.base_hash else f"{operation.target} moved",
            )
        )
        checks.append(
            RevalidationCheck(
                name="targets_allowlisted",
                ok=target_allowed(operation.target),
                detail="" if target_allowed(operation.target) else f"{operation.target} refused",
            )
        )
    return Revalidation(
        ok=all(item.ok for item in checks),
        checks=tuple(checks),
    )


def decisions_dir_for(layout_root: Path, durable_dir: str) -> Path:
    """Return the durable folder holding the decisions."""
    return layout_root / durable_dir / "review" / "decisions"


def save_decision(folder: Path, decision: Decision, schema: Mapping[str, Any]) -> Path:
    """Write one decision, refusing to write one that breaks the pinned schema."""
    problems = decision.validate(schema)
    if problems:
        raise ReviewViolation(
            "a decision does not answer the pinned schema: " + "; ".join(problems[:4]),
            code="DECISION_MALFORMED",
            hint="Fix the code that built it; the schema is never relaxed to fit.",
        )
    folder.mkdir(parents=True, exist_ok=True)
    path = id_path(folder, decision.decision_id)
    atomic_write_text(path, json.dumps(decision.as_record(), indent=2, sort_keys=True) + "\n")
    return path


def load_decision(path: Path, schema: Mapping[str, Any]) -> Decision:
    """Read one decision record and check it against the pinned schema."""
    from ..contract.validate import validate_payload

    try:
        payload = json_loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ReviewViolation(
            f"the decision {path} is not readable JSON: {exc}",
            code="DECISION_MALFORMED",
        ) from exc
    problems = validate_payload(payload, schema)
    if problems:
        raise ReviewViolation(
            f"the decision {path} does not answer the pinned schema: " + "; ".join(problems[:4]),
            code="DECISION_MALFORMED",
        )
    revalidation = payload["revalidation"]
    return Decision(
        decision_id=str(payload["decision_id"]),
        case_id=str(payload["case_id"]),
        case_revision=int(payload["case_revision"]),
        case_etag=str(payload["case_etag"]),
        action=str(payload["action"]),
        fields={str(k): str(v) for k, v in payload["fields"].items()},
        actor=str(payload["actor"]),
        note=str(payload["note"]),
        outcome=str(payload["outcome"]),
        reason_codes=tuple(str(item) for item in payload["reason_codes"]),
        stamps=dict(payload["stamps"]),
        decided_at=str(payload["decided_at"]),
        revalidation=Revalidation(
            ok=bool(revalidation["ok"]),
            checks=tuple(
                RevalidationCheck(
                    name=str(item["name"]),
                    ok=bool(item["ok"]),
                    detail=str(item.get("detail", "")),
                )
                for item in revalidation["checks"]
            ),
        ),
    )


def load_decisions(folder: Path, schema: Mapping[str, Any]) -> tuple[Decision, ...]:
    """Read every readable decision, in sorted order."""
    if not folder.is_dir():
        return ()
    found: list[Decision] = []
    for path in sorted(folder.glob("*.json")):
        try:
            found.append(load_decision(path, schema))
        except ReviewViolation:
            continue
    return tuple(found)


def broken_decisions(folder: Path, schema: Mapping[str, Any]) -> tuple[str, ...]:
    """Return the decision record names that do not answer the pinned schema."""
    if not folder.is_dir():
        return ()
    broken: list[str] = []
    for path in sorted(folder.glob("*.json")):
        try:
            load_decision(path, schema)
        except ReviewViolation:
            broken.append(path.name)
    return tuple(broken)
