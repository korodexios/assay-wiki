"""The published exit bands: the stable contract hosts automate against.

The chassis passes a command's own verdict code (4-125) through unchanged and owns
0-3, 130, and 143. Everything assay-wiki reports lives inside the published bands
below, is declared in contracts/exit_bands.json, and is pinned by tests.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
from typing import Final


class ExitBand(IntEnum):
    """Every exit code assay-wiki may return, by name."""

    DONE = 0
    NO_WORK = 10
    WORK_REQUIRED = 11
    BLOCKED = 12
    VALIDATION_FAILED = 20
    CONTRACT_DRIFT = 21
    HELD = 30
    QUEUED = 31
    STALE = 40
    CONFLICT = 41
    UNDO_REFUSED = 42
    ENVIRONMENT = 50


@dataclass(frozen=True, slots=True)
class BandRange:
    """One published band: a contiguous range of codes with one meaning."""

    low: int
    high: int
    name: str

    def covers(self, code: int) -> bool:
        """Return True when *code* falls inside this band."""
        return self.low <= code <= self.high


BAND_RANGES: Final[tuple[BandRange, ...]] = (
    BandRange(0, 0, "success"),
    BandRange(10, 19, "verdict"),
    BandRange(20, 29, "validation"),
    BandRange(30, 39, "hold/review"),
    BandRange(40, 49, "concurrency/recovery"),
    BandRange(50, 59, "environment"),
)

BAND_MEANINGS: Final[dict[int, str]] = {
    int(ExitBand.DONE): (
        "success; the operation completed, and a durable operation is receipted and states "
        "whether the knowledge base changed"
    ),
    int(ExitBand.NO_WORK): (
        "verdict no_work: nothing changed, zero model calls, zero memory calls, no state written"
    ),
    int(ExitBand.WORK_REQUIRED): (
        "verdict work_required: a bounded work contract was frozen and issued"
    ),
    int(ExitBand.BLOCKED): (
        "verdict blocked: interrupted transaction, contract drift, or stale human input; nothing "
        "new starts"
    ),
    int(ExitBand.VALIDATION_FAILED): "fatal validation failure; the knowledge base is unchanged",
    int(ExitBand.CONTRACT_DRIFT): (
        "a pinned contract file changed without re-pinning; re-pin before anything runs"
    ),
    int(ExitBand.HELD): (
        "valid but gated: routed to Review; this is the dominant outcome, not an error"
    ),
    int(ExitBand.QUEUED): (
        "a review case is queued awaiting a human decision; a terminal success for an agent turn"
    ),
    int(ExitBand.STALE): (
        "the decision did not name the current revision; the knowledge base is untouched"
    ),
    int(ExitBand.CONFLICT): (
        "recovery refused to overwrite post-crash human edits or changed history"
    ),
    int(ExitBand.UNDO_REFUSED): (
        "undo refused: result hashes no longer match; newer content is preserved"
    ),
    int(ExitBand.ENVIRONMENT): (
        "the environment or the ledger is invalid; no domain work was attempted"
    ),
}


def band_range_name(code: int) -> str:
    """Return the published band a code belongs to, or an empty string when it does not."""
    for band in BAND_RANGES:
        if band.covers(code):
            return band.name
    return ""


def is_published_band(code: int) -> bool:
    """Return True when *code* is a code assay-wiki is allowed to return."""
    return code in BAND_MEANINGS


def band_meaning(code: int) -> str:
    """Return the published meaning of a code, or a plain description of an unpublished one."""
    meaning = BAND_MEANINGS.get(code)
    if meaning is not None:
        return meaning
    band = band_range_name(code)
    if band:
        return f"unpublished code inside the {band} band"
    return "outside every published band"


OUTCOME_CODES: Final[dict[int, str]] = {
    int(band): band.name
    for band in (ExitBand.NO_WORK, ExitBand.WORK_REQUIRED, ExitBand.HELD, ExitBand.QUEUED)
}
"""Codes that are a normal result, not a failure: MCP reports them without isError.

Every root command declares them (CliCommand.outcome_codes) and its subcommands inherit
them. BLOCKED stays an error on purpose: nothing new starts until someone acts.
"""

_SETTLED: Final[frozenset[int]] = frozenset(
    {int(ExitBand.NO_WORK), int(ExitBand.WORK_REQUIRED), int(ExitBand.QUEUED)}
)


def for_a_button(code: int) -> int:
    """Return the exit code of a command a person starts with a button (spec 0049 D-2).

    The console calls everything but 0 a failure. "Nothing to do" and "waits in Review" are what
    the person asked for, so they end with 0; held, blocked and refused stay failures.
    """
    return int(ExitBand.DONE) if code in _SETTLED else code
