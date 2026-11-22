"""The preflight verdict: no_work, work_required, or blocked, with its published band.

Blocked always beats proceed. A verdict always names its reason codes, and for
work_required it names exactly what changed."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

from .run import CallLedger

STATE_NO_WORK: Final[str] = "no_work"
STATE_WORK_REQUIRED: Final[str] = "work_required"
STATE_BLOCKED: Final[str] = "blocked"
VERDICT_BANDS: Final[dict[str, int]] = {
    STATE_NO_WORK: 10,
    STATE_WORK_REQUIRED: 11,
    STATE_BLOCKED: 12,
}

EMITTED_CODES: Final[tuple[str, ...]] = (
    "NO_WORK",
    "WORK_REQUIRED",
    "BLOCKED_CONTRACT_DRIFT",
    "BLOCKED_LAYOUT",
    "BLOCKED_INTERRUPTED_TRANSACTION",
    "BLOCKED_STALE_HUMAN_INPUT",
    "DETERMINISM_ASSERT_FAILED",
)


@dataclass(frozen=True, slots=True)
class Blocker:
    """One reason nothing new may start, named by the module that found it."""

    code: str
    message: str
    paths: tuple[str, ...] = ()
    source: str = ""


@dataclass(frozen=True, slots=True)
class Verdict:
    """The change gate's answer, bound to the fingerprint of the inputs that produced it."""

    state: str
    band: int
    fingerprint: str
    changes: tuple[str, ...] = ()
    blockers: tuple[Blocker, ...] = ()
    ledger: CallLedger | None = None

    def as_dict(self) -> dict[str, Any]:
        """Return the machine-readable verdict."""
        return {
            "state": self.state,
            "band": self.band,
            "fingerprint": self.fingerprint,
            "changes": list(self.changes),
            "blockers": [
                {
                    "code": item.code,
                    "message": item.message,
                    "paths": list(item.paths),
                    "source": item.source,
                }
                for item in self.blockers
            ],
            "ledger": self.ledger.as_dict() if self.ledger is not None else {},
        }
