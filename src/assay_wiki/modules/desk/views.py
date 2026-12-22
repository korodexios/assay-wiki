"""What the desk page is told about notes and cases: codes and facts, never sentences.

The page speaks the reader's language, so a word such as "replaced" travels as a code and the
page has the sentence for it (spec 0049 D-6).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from assay_wiki.domain.cases import Case
from assay_wiki.domain.decisions import Decision

ORIGIN_KEY = "promoted_from:"
"""The submission's header line that names the notebook note it was copied from."""


@dataclass(frozen=True, slots=True)
class Shelf:
    """The notebook notes a reader may see, looked up by path and by title."""

    rows: tuple[Mapping[str, Any], ...]

    def has(self, path: str) -> bool:
        """Return True when the note is still in the notebook."""
        return any(row["path"] == path for row in self.rows)

    def titled(self, title: str, agent: str) -> str:
        """Return the path of the agent's live note with this title, or ''."""
        for row in self.rows:
            if row["title"] == title and row["agent"] == agent:
                return str(row["path"])
        return ""


def agents(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Return each agent with its number of notes and its latest change, busiest first."""
    found: dict[str, dict[str, Any]] = {}
    for row in rows:
        entry = found.setdefault(row["agent"], {"name": row["agent"], "notes": 0, "latest": 0.0})
        entry["notes"] += 1
        entry["latest"] = max(entry["latest"], row["changed"])
    return sorted(found.values(), key=lambda item: (-item["notes"], item["name"]))


def origin_of(text: str) -> str:
    """Return the notebook path a submission's header names, or '' (only the header counts)."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return ""
    for line in lines[1:]:
        if line.strip() == "---":
            return ""
        if line.startswith(ORIGIN_KEY):
            return line[len(ORIGIN_KEY) :].strip()
    return ""


def submissions_of(proposal: Any) -> dict[str, str]:
    """Return the submission each proposed note was filed from, by file name."""
    found: dict[str, str] = {}
    for item in getattr(proposal, "coverage", ()) or ():
        candidate = str(item.get("candidate", ""))
        parts = PurePosixPath(candidate).parts
        if len(parts) == 3 and parts[0] == "agents":
            found[parts[2]] = candidate
    return found


def authors(proposal: Any) -> list[str]:
    """Return the agents whose notes a proposal writes; the robot reads more than it files."""
    filed = submissions_of(proposal)
    names: list[str] = []
    for operation in getattr(proposal, "operations", ()) or ():
        candidate = filed.get(PurePosixPath(str(operation.target)).name, "")
        if candidate and candidate.split("/")[1] not in names:
            names.append(candidate.split("/")[1])
    return names


def freshness(title: str, agent: str, origin: str, shelf: Shelf) -> tuple[str, str]:
    """Say whether a proposed note still stands: (code, path of the note to read instead).

    ``current``: the note it was copied from is still in the notebook. ``replaced``: the agent
    has a newer note of that title. ``withdrawn``: the agent retired it. ``unknown``: it was
    handed in without a notebook note behind it.
    """
    if not origin:
        return "unknown", ""
    if shelf.has(origin):
        return "current", origin
    newer = shelf.titled(title, agent)
    return ("replaced", newer) if newer else ("withdrawn", "")


def proposed_notes(
    proposal: Any, shelf: Shelf, read: Callable[[str], str], name_of: Callable[[Any], str]
) -> list[dict[str, Any]]:
    """Return every note a proposal would write, whole, with whether it still stands."""
    filed = submissions_of(proposal)
    notes: list[dict[str, Any]] = []
    for operation in tuple(getattr(proposal, "operations", ()) or ()):
        candidate = filed.get(PurePosixPath(str(operation.target)).name, "")
        agent = PurePosixPath(candidate).parts[1] if candidate else ""
        title = name_of(operation)
        origin = origin_of(read(candidate)) if candidate else ""
        state, instead = freshness(title, agent, origin, shelf)
        notes.append(
            {
                "title": title,
                "agent": agent,
                "body": str(operation.body or ""),
                "target": str(operation.target),
                "action": str(operation.action),
                "freshness": state,
                "see": instead,
            }
        )
    return notes


def last_decision(case: Case, decisions: Sequence[Decision]) -> dict[str, Any] | None:
    """Return the newest answer a person gave to *case*, or None."""
    mine = [item for item in decisions if item.case_id == case.case_id]
    if not mine:
        return None
    last = max(mine, key=lambda item: item.decided_at)
    return {
        "action": last.action,
        "actor": last.actor,
        "note": last.note,
        "at": last.decided_at,
    }
