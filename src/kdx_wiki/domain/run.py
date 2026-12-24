"""The run ledger: what a run actually consulted, and how many calls it made.

A deterministic command does not merely avoid models and memory — it *asserts* zero of
each. The ledger is where that assertion is checked, and it records only what was really
consulted, which is what makes query economy provable rather than aspirational.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Final

from ..errors import DeterminismViolation

EMITTED_CODES: Final[tuple[str, ...]] = ("RECALL_BEFORE_SCAN",)


@dataclass(slots=True)
class CallLedger:
    """Counts of model and memory calls, and the paths a run actually opened."""

    model_calls: int = 0
    memory_calls: int = 0
    consulted: list[str] = field(default_factory=list)
    scan_completed: bool = False

    def note_scan(self) -> None:
        """Mark the deterministic scan as complete; recall may follow it."""
        self.scan_completed = True

    def note_model(self, name: str = "") -> None:
        """Record one model call."""
        self.model_calls += 1
        if name:
            self.consulted.append(f"model:{name}")

    def note_recall(self, name: str = "") -> None:
        """Record one memory recall; a recall before the scan is a determinism violation."""
        if not self.scan_completed:
            raise DeterminismViolation(
                "a memory recall was recorded before the deterministic scan completed",
                hint="Scan first: the deterministic pass always precedes any recall.",
            )
        self.memory_calls += 1
        if name:
            self.consulted.append(f"memory:{name}")

    def note_path(self, path: str) -> None:
        """Record one path actually opened."""
        self.consulted.append(path)

    @property
    def total_calls(self) -> int:
        """Return the combined model and memory call count."""
        return self.model_calls + self.memory_calls

    def assert_deterministic(self) -> None:
        """Fail closed when a deterministic run made a model or memory call."""
        if self.total_calls:
            raise DeterminismViolation(
                f"a deterministic run made {self.model_calls} model and {self.memory_calls} "
                "memory calls",
                hint="Find the call: the deterministic path asserts zero.",
            )

    def as_dict(self) -> dict[str, Any]:
        """Return what a run consulted, and how much it cost to consult it."""
        return {
            "model_calls": self.model_calls,
            "memory_calls": self.memory_calls,
            "consulted": list(self.consulted),
            "scan_completed": self.scan_completed,
        }
