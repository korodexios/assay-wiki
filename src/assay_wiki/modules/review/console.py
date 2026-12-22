"""What a person sees of Review in the console: plain words and buttons (spec 0048).

The console must not ask a person for a revision, an ETag or a fingerprint. Each case row
carries them for the row buttons, and the readable view shows what the case is about: the
notes an agent proposes (title, author, text) or, for other kinds, one sentence. The
technical record follows, folded by the console under "Technical details".

Labels in the answers are plain English: a route does not learn the page's language from the
core. The texts of the panels themselves are translated (locales/).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from pathlib import PurePosixPath
from typing import Any

from assay_wiki.domain.cases import Case, replaced_ids

KIND_WORDS: Mapping[str, str] = {
    "proposal_apply": "New notes for the wiki",
    "proposal_hold": "A proposal the checks held back",
    "drift": "A source changed after it was captured",
    "collision": "Two notes want the same place",
    "contradiction": "Two notes disagree",
    "overlap": "Two notes cover the same ground",
    "injection": "A text that tries to give orders",
    "garden_link": "A suggested link between notes",
    "language_switch": "A note in another language",
    "learning_change": "A change to what the system learned",
    "reorganization": "Notes to move or regroup",
    "retirement": "A note to retire",
    "scope_exceeded": "A change bigger than the limits allow",
    "trust_change": "A change of trust level",
    "uncertainty": "Something an agent was not sure about",
    "upgrade_merge": "A change to merge after an upgrade",
}
"""One plain sentence per case kind (contracts/review_actions.json lists the kinds)."""

STATE_WORDS: Mapping[str, str] = {
    "open": "waits for you",
    "stale": "out of date",
    "decided": "approved, not written yet",
    "applied": "done",
    "closed": "closed",
    "replaced": "replaced by a newer case",
}
"""What each case state means to a person; the console shows these, never the bare state."""

STATES: Mapping[str, str] = {
    "open": "waiting",
    "stale": "error",
    "decided": "running",
    "applied": "done",
    "closed": "done",
    "replaced": "done",
}
"""The core's six words (0.11): orange waits for a person, red is out of date, grey is done."""


def counts(shown: Mapping[str, str]) -> dict[str, int]:
    """How many cases need a person, per core state; *shown* maps case ids to shown states."""
    found: dict[str, int] = {}
    for state in shown.values():
        word = STATES.get(state, "")
        if state in NEEDS_A_PERSON and word:
            found[word] = found.get(word, 0) + 1
    return found


ATTENTION: Mapping[str, int] = {
    "open": 0,
    "stale": 1,
    "decided": 2,
    "applied": 3,
    "closed": 4,
    "replaced": 5,
}
"""Cases that need a person first (open, then stale), then the rest."""

NEEDS_A_PERSON = ("open", "stale")
MAX_TITLES = 3
MAX_PREVIEW = 600
"""Characters of each proposed note the case list shows; Details shows the whole text."""
CREATE_ACTIONS = ("create_note",)


def kind_words(kind: str) -> str:
    """Return the plain sentence for a case kind; an unknown kind reads as its own words."""
    return KIND_WORDS.get(kind, kind.replace("_", " ").capitalize())


def replaced(cases: Iterable[Case]) -> set[str]:
    """Stale cases a newer occurrence of the same issue took over; history, nobody's work."""
    return replaced_ids(tuple(cases))


def shown_state(case: Case, gone: set[str]) -> str:
    """The state a person sees: a stale case with a newer occurrence reads as replaced."""
    return "replaced" if case.case_id in gone else case.state


def by_attention(cases: Sequence[Case]) -> list[Case]:
    """Cases that need a human first, then the rest, each group newest first."""
    gone = replaced(cases)
    ordered = sorted(cases, key=lambda item: item.opened_at, reverse=True)
    return sorted(ordered, key=lambda item: ATTENTION.get(shown_state(item, gone), 9))


def waiting_count(cases: Iterable[Case]) -> int:
    """How many cases wait for a person: open, or stale with no newer case taking over."""
    listed = tuple(cases)
    gone = replaced(listed)
    return len(
        [item for item in listed if item.state in NEEDS_A_PERSON and item.case_id not in gone]
    )


def proposals_by_id(proposals: Iterable[Any]) -> dict[str, Any]:
    """Index typed proposals once per answer instead of reading them per case."""
    return {str(item.proposal_id): item for item in proposals}


def note_title(operation: Any) -> str:
    """Return a proposed note's title, else its file name."""
    title = str(getattr(operation, "title", "") or "").strip()
    return title or PurePosixPath(str(operation.target)).stem


def titles(proposal: Any) -> list[str]:
    """Return the titles of every note a proposal would write."""
    return [note_title(item) for item in getattr(proposal, "operations", ()) or ()]


def authors(proposal: Any) -> str:
    """Who the proposed notes come from: the agents whose submissions they file."""
    names: list[str] = []
    for item in getattr(proposal, "coverage", ()) or ():
        parts = PurePosixPath(str(item.get("candidate", ""))).parts
        if len(parts) >= 2 and parts[0] == "agents" and parts[1] not in names:
            names.append(parts[1])
    if names:
        return ", ".join(names)
    invoker = str(getattr(proposal, "invoker", "") or "")
    return invoker if invoker and invoker != "robot" else ""


def summary(case: Case, proposal: Any) -> str:
    """One line for the case list: the note titles when there are notes, else the kind."""
    operations = tuple(getattr(proposal, "operations", ()) or ())
    if not operations:
        return f"{kind_words(case.kind)}: {case.target}" if case.target else kind_words(case.kind)
    titles = [note_title(item) for item in operations]
    shown = ", ".join(titles[:MAX_TITLES])
    more = f" and {len(titles) - MAX_TITLES} more" if len(titles) > MAX_TITLES else ""
    count = "1 note" if len(titles) == 1 else f"{len(titles)} notes"
    return f"{count}: {shown}{more}"


def _clip(text: str) -> str:
    text = text.strip()
    return text if len(text) <= MAX_PREVIEW else text[:MAX_PREVIEW].rstrip() + " ..."


def preview(case: Case, proposal: Any) -> str:
    """The proposed text as the list shows it, so a person reads it before pressing a button."""
    operations = tuple(getattr(proposal, "operations", ()) or ())
    if not operations:
        return kind_words(case.kind)
    return "\n\n".join(_clip(str(item.body or "") or note_title(item)) for item in operations)


def row(case: Case, proposal: Any, state: str = "") -> dict[str, Any]:
    """One row of the case list: words for a person, the revision and ETag for the buttons.

    *state* is what the person sees (stale before anyone pressed a button, or replaced).
    """
    state = state or case.state
    return {
        "case_id": case.case_id,
        "what": summary(case, proposal),
        "kind": kind_words(case.kind),
        "who": authors(proposal) if proposal is not None else "",
        "text": preview(case, proposal),
        "status": STATE_WORDS.get(state, state),
        "state": state,
        "target": case.target,
        "reason": case.reason_code,
        "revision": case.revision,
        "etag": case.etag,
        "opened_at": case.opened_at,
    }


def readable(case: Case, proposal: Any, why: str = "", state: str = "") -> dict[str, Any]:
    """The case as a person reads it: what, from whom, the proposed text, what to check.

    Keys are labels and keep their order; a proposed note's key is its number and title, its
    value the text exactly as it would be written.
    """
    state = state or case.state
    view: dict[str, Any] = {
        "What": kind_words(case.kind),
        "Status": STATE_WORDS.get(state, state),
    }
    who = authors(proposal) if proposal is not None else ""
    if who:
        view["From"] = who
    operations = tuple(getattr(proposal, "operations", ()) or ())
    for number, operation in enumerate(operations, start=1):
        verb = "" if operation.action in CREATE_ACTIONS else " (changes an existing note)"
        view[f"Note {number}: {note_title(operation)}{verb}"] = str(operation.body or "").strip()
    if not operations:
        if why:
            view["Why"] = why
        if case.target:
            view["About"] = case.target
    if getattr(proposal, "invoker", "") == "robot":
        view["Before you decide"] = (
            "The robot filed this word for word; no AI read it. Check the text yourself."
        )
    else:
        checks = [
            str(item.get("detail") or "") for item in getattr(proposal, "uncertainties", ()) or ()
        ]
        checks = [text for text in checks if text]
        if checks:
            view["Before you decide"] = " ".join(dict.fromkeys(checks))
    if operations:
        view["Where it goes"] = "\n".join(str(item.target) for item in operations)
    if state == "stale":
        view["What to do"] = "Press 'Refresh the list'; the case is checked again."
    return view
