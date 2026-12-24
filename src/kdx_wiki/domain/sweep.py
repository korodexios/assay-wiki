"""The completion sweep: what durable records say is authorized, and what they do not.

The sweep is a rule, not a reviewer. It never authors knowledge and never decides a case;
it finishes decisions a human already recorded, and reports everything still owed to a
human as action required.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from .cases import STATE_APPLIED, STATE_DECIDED, STATE_OPEN, STATE_STALE

KIND_APPLIED: Final[str] = "applied"
KIND_REPLAYED: Final[str] = "replayed"
KIND_ACTION: Final[str] = "action_required"
KIND_NOTHING: Final[str] = "nothing"
KIND_BLOCKED: Final[str] = "blocked"
KIND_REFUSED: Final[str] = "refused"

AUTHORIZED_STATES: Final[tuple[str, ...]] = (STATE_DECIDED, STATE_APPLIED)

EMITTED_CODES: Final[tuple[str, ...]] = (
    "BLOCKED_LEDGER_MISSING",
    # owned by the policy domain, emitted here when the pass cap stops the sweep
    "POLICY_SCOPE_EXCEEDED",
    "SWEEP_APPLIED",
    "SWEEP_REPLAYED",
    "SWEEP_NOTHING",
    "SWEEP_ACTION_REQUIRED",
    "SWEEP_STALE",
    "SWEEP_ZERO_CALLS",
)


@dataclass(frozen=True, slots=True)
class SweepPlan:
    """What the durable records authorize, before anything runs."""

    to_apply: tuple[str, ...]
    pending: tuple[str, ...]
    action_required: int
    stale: int
    orphaned: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        """Return the plan in command-facing form."""
        return {
            "to_apply": list(self.to_apply),
            "pending": list(self.pending),
            "action_required": self.action_required,
            "stale": self.stale,
            "orphaned": list(self.orphaned),
        }


def decision_subject(decision_id: str) -> str:
    """Return the receipt subject a decision apply is recorded under."""
    return "decision:" + decision_id


def plan(decisions: Sequence[Mapping[str, Any]], cases: Sequence[Mapping[str, Any]]) -> SweepPlan:
    """Read the durable records and say what the sweep may do.

    A decision is authorized while its case still stands: a case that was reopened is
    owed a fresh decision, and a stale case is history until a human decides again on the
    live revision. A closed case (rejected, deferred, resolved) is finished business.
    """
    by_case: dict[str, Mapping[str, Any]] = {
        str(row.get("case_id", "")): row for row in cases if row.get("case_id")
    }
    pending: list[str] = []
    finished: list[str] = []
    orphaned: list[str] = []
    for row in decisions:
        decision_id = str(row.get("decision_id", ""))
        if not decision_id:
            continue
        case = by_case.get(str(row.get("case_id", "")))
        if case is None:
            orphaned.append(decision_id)
            continue
        # A decided case still owes work; an applied one only replays, and costs nothing.
        state = str(case.get("state", ""))
        if state == STATE_DECIDED:
            pending.append(decision_subject(decision_id))
        elif state == STATE_APPLIED:
            finished.append(decision_subject(decision_id))
    # A stale case a newer occurrence of the same issue took over is history (spec 0048 C-8).
    latest: dict[str, int] = {}
    for case in cases:
        issue = str(case.get("issue_fingerprint", ""))
        latest[issue] = max(latest.get(issue, 0), int(case.get("occurrence", 0) or 0))
    stale = sum(
        1
        for case in cases
        if str(case.get("state", "")) == STATE_STALE
        and int(case.get("occurrence", 0) or 0) >= latest[str(case.get("issue_fingerprint", ""))]
    )
    action_required = stale + sum(1 for case in cases if str(case.get("state", "")) == STATE_OPEN)
    return SweepPlan(
        to_apply=tuple(pending + finished),
        pending=tuple(pending),
        action_required=action_required,
        stale=stale,
        orphaned=tuple(orphaned),
    )


__all__ = [
    "AUTHORIZED_STATES",
    "EMITTED_CODES",
    "KIND_ACTION",
    "KIND_APPLIED",
    "KIND_BLOCKED",
    "KIND_NOTHING",
    "KIND_REFUSED",
    "KIND_REPLAYED",
    "SweepPlan",
    "decision_subject",
    "plan",
]
