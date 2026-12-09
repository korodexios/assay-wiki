"""Spec 0047: who writes the proposal, and the model-free robot that files agent submissions.

Pure logic only: the mode and its timing, which contracts the robot may answer, and the
semantic payload it files. Zero model calls, zero memory calls: the same contract and the
same captured bytes always give the same payload, so a repeat is an intake replay.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import PurePosixPath
from typing import Any, Final

from assay_wiki.domain.retrieval import split_front_matter

MODE_AGENTS: Final[str] = "agents"
MODE_AGENTS_THEN_ROBOT: Final[str] = "agents_then_robot"
MODE_ROBOT: Final[str] = "robot"
MODES: Final[tuple[str, ...]] = (MODE_AGENTS, MODE_AGENTS_THEN_ROBOT, MODE_ROBOT)
DEFAULT_MODE: Final[str] = MODE_AGENTS
DEFAULT_WAIT_HOURS: Final[int] = 24
TICK_SECONDS: Final[float] = 600.0

AGENTS_FOLDER: Final[str] = "agents/"
INVOKER: Final[str] = "robot"

STATE_IDLE: Final[str] = "idle"
STATE_WAITING: Final[str] = "waiting"
STATE_READY: Final[str] = "ready"
STATE_NOT_ELIGIBLE: Final[str] = "not_eligible"

CODE_FOR_STATE: Final[dict[str, str]] = {
    STATE_IDLE: "PROPOSER_IDLE",
    STATE_WAITING: "PROPOSER_WAITING",
    STATE_READY: "PROPOSER_READY",
    STATE_NOT_ELIGIBLE: "PROPOSER_NOT_ELIGIBLE",
}
FILED: Final[str] = "PROPOSER_FILED"
EMITTED_CODES: Final[tuple[str, ...]] = (*CODE_FOR_STATE.values(), FILED)

UNCERTAINTY: Final[dict[str, str]] = {
    "kind": "other",
    "detail": "Filed verbatim by the model-free proposer; no model read or summarised the text.",
    "resolution_action": "A person checks the text, and edits or rejects it, in Review.",
}


def mode_of(value: Any) -> str:
    """The configured mode; anything unknown means agents only (the safe default)."""
    text = str(value or "").strip().lower()
    return text if text in MODES else DEFAULT_MODE


@dataclass(frozen=True, slots=True)
class Timing:
    """Whether the robot may answer the open contract now, and from when."""

    state: str
    due_at: str = ""


def timing(mode: str, wait_hours: int, issued_at: str, now: datetime) -> Timing:
    """P-5: the wait after the contract was issued is the only availability signal."""
    if mode == MODE_AGENTS:
        return Timing(STATE_IDLE)
    if mode == MODE_ROBOT:
        return Timing(STATE_READY)
    try:
        issued = datetime.fromisoformat(issued_at)
    except ValueError:
        return Timing(STATE_READY)  # an unreadable time never blocks the work forever
    if issued.tzinfo is None:
        issued = issued.replace(tzinfo=UTC)
    due = issued + timedelta(hours=max(wait_hours, 0))
    state = STATE_READY if now >= due else STATE_WAITING
    return Timing(state, due.isoformat(timespec="seconds"))


@dataclass(frozen=True, slots=True)
class Submission:
    """One agent submission as the robot files it."""

    source_id: str
    locator: str
    agent: str
    title: str
    body: str
    anchor: str


def submissions(
    sources: Sequence[Any], texts: Mapping[str, str]
) -> tuple[list[Submission], list[str]]:
    """P-3: the agent submissions of a contract, and the locators that are not one."""
    found: list[Submission] = []
    others: list[str] = []
    for source in sources:
        locator = str(source.locator)
        text = texts.get(str(source.source_id))
        item = _submission(str(source.source_id), locator, text) if text is not None else None
        if item is None:
            others.append(locator)
        else:
            found.append(item)
    return found, others


def _submission(source_id: str, locator: str, text: str) -> Submission | None:
    parts = PurePosixPath(locator).parts
    if not locator.startswith(AGENTS_FOLDER) or len(parts) != 3:
        return None
    fields, body, _lines = split_front_matter(text)
    agent = str(fields.get("agent", "")).strip()
    if str(fields.get("origin", "")).strip() != "ai" or agent != parts[1]:
        return None
    anchor = next((line.strip() for line in body.splitlines() if line.strip()), "")
    if not anchor or anchor not in text:
        return None
    title = " ".join(str(fields.get("title", "")).split()) or PurePosixPath(locator).stem
    return Submission(source_id, locator, agent, title[:200], body.strip(), anchor)


WAITING_REASON: Final[str] = "already waits in Review in an earlier case"


def payload(
    assignment_id: str,
    items: Sequence[Submission],
    creation_root: str,
    *,
    trigger: str,
    waiting: Sequence[Submission] = (),
) -> dict[str, Any]:
    """P-4: one verbatim page per submission, every source accounted for.

    *waiting* are submissions a page of an earlier proposal already holds in a live Review
    case (P-8): they are accounted for as ``deferred``, so the new case carries only the new
    ones and never merges into the older case.
    """
    root = creation_root.strip("/")
    pages = [
        {
            "title": item.title,
            "target": f"{root}/{item.agent}/{PurePosixPath(item.locator).name}",
            "body": f"# {item.title}\n\n{item.body}\n",
            "sources": [item.source_id],
            "anchors": [{"source_id": item.source_id, "excerpt": item.anchor}],
        }
        for item in items
    ]
    coverage = [
        {"candidate": item.locator, "disposition": "page", "reason": "filed verbatim"}
        for item in items
    ] + [
        {"candidate": item.locator, "disposition": "deferred", "reason": WAITING_REASON}
        for item in waiting
    ]
    return {
        "assignment_id": assignment_id,
        "invoker": INVOKER,
        "trigger": trigger,
        "outcome": "supported",
        "uncertainties": [dict(UNCERTAINTY)],
        "coverage": coverage,
        "pages": pages,
    }


__all__ = [
    "CODE_FOR_STATE",
    "DEFAULT_MODE",
    "DEFAULT_WAIT_HOURS",
    "EMITTED_CODES",
    "FILED",
    "MODES",
    "MODE_AGENTS",
    "MODE_AGENTS_THEN_ROBOT",
    "MODE_ROBOT",
    "STATE_IDLE",
    "STATE_NOT_ELIGIBLE",
    "STATE_READY",
    "STATE_WAITING",
    "TICK_SECONDS",
    "WAITING_REASON",
    "Submission",
    "Timing",
    "mode_of",
    "payload",
    "submissions",
    "timing",
]
