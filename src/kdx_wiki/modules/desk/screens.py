"""The desk's answers for the console's own screens (spec 0049): reader, pages, search, overview.

The console of the chassis draws them (``kernel/ui_reader.py``, ``ui_pages.py``, ``ui_search.py``,
``ui_overview.py``); here is only what they say, in the reader's language. Text an agent wrote
is Markdown the console draws from DOM nodes. Words of the wiki itself always come before it, and
in a proposal of several notes each text is a quote, so no text can pass for the wiki's own.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from typing import Any

from kdx_core.kernel.ui_overview import bar, event, overview, part
from kdx_core.kernel.ui_pages import page, pages_payload
from kdx_core.kernel.ui_reader import MAX_ITEMS, MAX_KEY, document, item, items_payload

from kdx_wiki.texts import N_, Words

MAX_TITLE = 160
MAX_NOTE = 240
MAX_LISTED = 200
"""Titles a folder's own page lists."""
MAX_SHARES = 8
"""Pieces of a bar with a name of their own; the rest is one piece."""
RECENT = 8
UNFILED = "unfiled"
"""The row of Review that stands for the notes no proposal covers yet."""

_BREAKS = re.compile(r"[\x00-\x20\x7f]+")
_MARKS = re.compile(r"[#*`>|~]+|(?:(?<=\s)|^)(?:[-+] (?:\[[ xX]\] )?)")
_SPECIAL = re.compile(r"([\\`*_\[\]<>#|~!])")
_HEADER = re.compile(r"\A---\n.*?\n---(?:\n|\Z)", re.S)

KINDS: Mapping[str, str] = {
    "proposal_apply": N_("New notes for the wiki"),
    "proposal_hold": N_("A proposal the checks held back"),
    "drift": N_("A source changed after it was captured"),
    "collision": N_("Two notes want the same place"),
    "contradiction": N_("Two notes disagree"),
    "overlap": N_("Two notes cover the same thing"),
    "injection": N_("A text that tries to give orders"),
    "trust_change": N_("A change of trust"),
    "retirement": N_("A note to retire"),
}
FRESH: Mapping[str, str] = {
    "current": N_("The author's current version"),
    "replaced": N_("Replaced by a newer note"),
    "withdrawn": N_("Withdrawn by its author"),
}
OUTDATED = ("replaced", "withdrawn")
ANSWERS: Mapping[str, str] = {
    "approve": N_("Approved by {who}"),
    "modify": N_("Approved with changes by {who}"),
    "reject": N_("Rejected by {who}"),
    "defer": N_("Put off by {who}"),
}
TIERS: Mapping[str, str] = {
    "bronze": N_("Not checked by a person"),
    "silver": N_("Checked by a person"),
    "gold": N_("A person vouched for it"),
}
TIER_STATES: Mapping[str, str] = {"silver": "done", "gold": "ok"}
PROBLEMS: Mapping[str, str] = {
    "documentation changed upstream and is not yet vouched for": N_(
        "The documentation has a newer version nobody has checked"
    ),
    "a link points at a note that does not exist": N_("A link leads to a note that does not exist"),
    "a note is not readable UTF-8 text": N_("A note cannot be read as text"),
    "a note has no body": N_("A note is empty"),
    "there are more notes than search covers": N_("Search does not reach every note"),
    "a captured source was edited after it was recorded": N_(
        "A stored source was edited afterwards"
    ),
    "a source record is damaged": N_("A source record is damaged"),
    "a documentation corpus record is damaged": N_("A documentation record is damaged"),
    "a note is too large for Obsidian and small models": N_("A note is too long for small models"),
}


# ------------------------------------------------------------------ small parts


def line(text: Any, limit: int = MAX_TITLE) -> str:
    """Return *text* as one line of at most *limit* characters, as a list can show it."""
    one = _BREAKS.sub(" ", str(text)).strip()
    return one if len(one) <= limit else one[: limit - 1].rstrip() + "…"


def excerpt(text: Any) -> str:
    """Return the first words of a note without the marks of Markdown."""
    return line(_MARKS.sub("", str(text)), MAX_NOTE)


def literal(text: Any) -> str:
    """Return one line that Markdown shows exactly as it is written."""
    return _SPECIAL.sub(r"\\\1", line(text))


def key_of(path: str) -> str:
    """Return the id of a note on the screens: its path, or a short hash of a very long one."""
    if len(path) <= MAX_KEY:
        return path
    return "h" + hashlib.sha256(path.encode("utf-8")).hexdigest()[:32]


def path_of(key: str, paths: Iterable[str]) -> str:
    """Return the path *key* stands for; an ordinary key is the path itself."""
    if "/" in key or not key.startswith("h"):
        return key
    return next((path for path in paths if len(path) > MAX_KEY and key_of(path) == key), key)


def body_of(text: str, title: str) -> str:
    """Return a note's text without its header and without a first heading that repeats *title*."""
    body = _HEADER.sub("", text.replace("\r\n", "\n"), count=1).lstrip("\n")
    first, _, rest = body.partition("\n")
    if first.startswith("#") and first.strip("# \t") == title.strip():
        return rest.lstrip("\n")
    return body


def quoted(text: str) -> str:
    """Return *text* as a quote: a heading, a rule or an open code block in it ends with it."""
    return "\n".join("> " + row for row in text.splitlines())


def _moment(value: Any) -> float:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _folder(name: str, say: Words) -> str:
    return say.translate("Documentation") if name == "corpora" else line(name.replace("_", " "))


# ------------------------------------------------------------------ notes and the library


def notes_list(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The agents' notes, newest first; the oldest beyond the limit are left to Search."""
    ordered = sorted(rows, key=lambda row: (-row["changed"], row["path"]))[:MAX_ITEMS]
    return items_payload(
        item(
            key_of(row["path"]),
            line(row["title"]) or line(row["path"]),
            note=excerpt(row["summary"]),
            by=row["agent"],
            at=row["changed"],
        )
        for row in ordered
    )


def note_text(note: Mapping[str, Any], agent: str, say: Words) -> dict[str, Any]:
    """One note whole; its first line says how far to trust it and which file it is."""
    if agent:
        trust = say.translate("Written by {who}, not checked by a person", who=agent)
    else:
        trust = say.translate(TIERS.get(str(note["tier"]), TIERS["bronze"]))
    title = line(note["title"]) or line(note["path"])
    code = str(note["path"]).replace("`", "")
    return document(
        f"*{literal(trust)}* · `{code}`\n\n{body_of(str(note['body']), title)}",
        title=title,
        links=note_links(note.get("links") or {}),
    )


def note_links(named: Mapping[str, str]) -> dict[str, str]:
    """Where each link of a note leads in this console: another note, never outside."""
    found = {}
    for name, path in named.items():
        if len(name) > MAX_TITLE or _BREAKS.sub(" ", name) != name or not name.strip():
            continue
        if path.startswith("wiki/"):
            found[name] = f"desk/library/{key_of(path)}"
        elif path.startswith("raw/notebook/"):
            found[name] = f"desk/notes/{key_of(path)}"
    return dict(list(found.items())[:MAX_LISTED])


def library(rows: Sequence[Mapping[str, Any]], say: Words) -> dict[str, Any]:
    """Every note of the wiki under its folder, in the order of the folders."""
    ordered = sorted(rows, key=lambda row: str(row["path"]).split("/"))
    counts: dict[str, int] = {}
    for row in ordered:
        for folder in _folders(str(row["path"])):
            counts[folder] = counts.get(folder, 0) + 1
    found: list[dict[str, Any]] = []
    listed: set[str] = set()
    for done, row in enumerate(ordered):
        path = str(row["path"])
        above = _folders(path)
        missing = [folder for folder in above if folder not in listed]
        if len(found) + len(missing) + 1 >= MAX_ITEMS:  # one place stays for the last row
            left = len(ordered) - done
            found.append(
                page(
                    "more",
                    say.translate_plural(
                        "{count} more note: use Search", "{count} more notes: use Search", left
                    ),
                )
            )
            break
        for folder in missing:
            listed.add(folder)
            parent = folder.rpartition("/")[0]
            found.append(
                page(
                    key_of(folder),
                    _folder(folder.rpartition("/")[2], say),
                    parent=key_of(parent) if parent in listed else "",
                    note=say.translate_plural("{count} note", "{count} notes", counts[folder]),
                )
            )
        found.append(
            page(
                key_of(path),
                line(row["title"]) or line(path),
                parent=key_of(above[-1]) if above else "",
                state=TIER_STATES.get(str(row["tier"]), ""),
            )
        )
    return pages_payload(found)


def _folders(path: str) -> list[str]:
    """The folders above *path* below the layer's own, outermost first."""
    parts = path.split("/")[:-1]
    return ["/".join(parts[:depth]) for depth in range(2, len(parts) + 1)]


def folder_text(
    folder: str, rows: Sequence[Mapping[str, Any]], say: Words
) -> dict[str, Any] | None:
    """What a folder holds, as its own page; None when no note is under it."""
    inside = [row for row in rows if str(row["path"]).startswith(folder + "/")]
    if not inside:
        return None
    count = say.translate_plural("{count} note", "{count} notes", len(inside))
    names = [f"- {literal(row['title'])}" for row in inside[:MAX_LISTED]]
    if len(inside) > MAX_LISTED:
        names.append(f"- … {len(inside) - MAX_LISTED}")
    return document(
        f"{literal(count)} · `{folder.replace(chr(96), '')}`\n\n" + "\n".join(names),
        title=_folder(folder.rpartition("/")[2], say),
    )


def results(hits: Sequence[Mapping[str, Any]], agent_of: Any, say: Words) -> dict[str, Any]:
    """What a question found, each hit once: whose note or which folder, and the passage."""
    found: dict[str, dict[str, Any]] = {}
    for hit in hits:
        path = str(hit["path"])
        folders = _folders(path)
        whose = agent_of(path) or " / ".join(
            _folder(folder.rpartition("/")[2], say) for folder in folders
        )
        found.setdefault(
            key_of(path),
            item(
                key_of(path),
                line(hit["title"]) or line(path),
                note=excerpt(hit.get("snippet", "")),
                by=line(whose),
                state=TIER_STATES.get(str(hit.get("tier", "")), ""),
            ),
        )
    return items_payload(found.values())


# ------------------------------------------------------------------ Review


def case_title(names: Sequence[str], kind: str, target: str, say: Words) -> str:
    """Name a case by its notes, or by what it is about when it proposes none."""
    names = [name for name in map(line, names) if name]
    if not names:
        about = say.translate(KINDS.get(kind, N_("A question for a person")))
        return line(f"{about}: {target}" if target else about)
    if len(names) == 1:
        return line(names[0])
    rest = say.translate("and {count} more", count=len(names) - 1)
    return f"{line(names[0], MAX_TITLE - len(rest) - 1)} {rest}"


def standing(notes: Sequence[Mapping[str, Any]]) -> int:
    """How many proposed notes their author has replaced or withdrawn meanwhile."""
    return sum(1 for note in notes if note["freshness"] in OUTDATED)


def waiting_row(case: Mapping[str, Any], say: Words) -> dict[str, Any]:
    """One case that waits; the buttons read ``step`` and ``outdated``, the command the rest."""
    old = standing(case["notes"])
    stale = case["state"] == "stale"
    if stale:
        note = say.translate("The rules changed since this was proposed. Renew it, then decide.")
    elif old:
        note = _outdated(old, say)
    else:
        note = ""
        if len(case["notes"]) == 1:
            note = excerpt(body_of(case["notes"][0]["body"], case["notes"][0]["title"]))
    return item(
        case["case_id"],
        case_title([n["title"] for n in case["notes"]], case["kind"], case["target"], say),
        state="warning" if stale else "waiting",
        note=note,
        by=", ".join(case["agents"]),
        at=case["opened_at"],
        step="renew" if stale else "answer",
        outdated="yes" if old else "no",
        revision=str(case["revision"]),
        etag=case["etag"],
    )


def unfiled_row(count: int, say: Words) -> dict[str, Any]:
    """The row that moves the notes agents handed in into Review."""
    return item(
        UNFILED,
        say.translate_plural(
            "{count} agent note is not in Review yet",
            "{count} agent notes are not in Review yet",
            count,
        ),
        state="waiting",
        step="file",
    )


def unfiled_text(rows: Sequence[Mapping[str, Any]], say: Words) -> dict[str, Any]:
    """Whose notes wait to be moved into Review."""
    names = [f"- {literal(row['agent'])}: {literal(row['file'])}" for row in rows[:MAX_LISTED]]
    intro = say.translate("Agents handed these in for the wiki. Move them to read and answer them.")
    return document(f"{literal(intro)}\n\n" + "\n".join(names))


def _outdated(old: int, say: Words) -> str:
    return say.translate_plural(
        "{count} of these notes is out of date.", "{count} of these notes are out of date.", old
    )


def _said(decision: Mapping[str, Any] | None, say: Words) -> str:
    if not decision:
        return say.translate("Closed without an answer")
    known = ANSWERS.get(str(decision["action"]), N_("Answered by {who}"))
    return say.translate(known, who=line(decision["actor"]) or "-")


def answered_row(case: Mapping[str, Any], say: Words) -> dict[str, Any]:
    """One case that has its answer, with who gave it and why."""
    decision = case["decision"]
    reason = line(decision["note"], MAX_NOTE) if decision else ""
    good = decision is not None and decision["action"] in ("approve", "modify")
    state = "running" if case["state"] == "decided" else "ok" if good else ""
    return item(
        case["case_id"],
        case_title([n["title"] for n in case["notes"]], case["kind"], case["target"], say),
        state=state,
        note=f"{_said(decision, say)}{': ' if reason else ''}{reason}"[:MAX_NOTE],
        by=", ".join(case["agents"]),
        at=decision["at"] if decision else case["opened_at"],
    )


def case_text(case: Mapping[str, Any], newer: Mapping[str, str], say: Words) -> dict[str, Any]:
    """A case whole: what the wiki says about it first, then every proposed text.

    *newer* maps the path of a replacing note to its title.
    """
    notes = case["notes"]
    waiting = case["state"] in ("open", "stale")
    old = standing(notes)
    warning = ""
    if waiting and old:
        advice = say.translate(
            "Rejecting is usually right: approving would write the old text too."
        )
        warning = f"{_outdated(old, say)} {advice}"
    elif waiting and case["robot"]:
        warning = say.translate("Filed word for word by a robot. No one has checked the text.")
    parts: list[str] = []
    if not waiting:
        parts.append(f"**{literal(_said(case['decision'], say))}**")
        if case["decision"] and case["decision"]["note"]:
            reason = say.translate("Reason")
            parts.append(f"{literal(reason)}: {literal(line(case['decision']['note'], 2000))}")
    if not notes:
        parts += [literal(line(text, 1000)) for text in (case["why"], case["target"]) if text]
    elif len(notes) == 1:
        about = _about(notes[0], newer, say, named=False)  # the head names the agent
        parts += [f"*{about}*"] if about else []
        parts.append(body_of(notes[0]["body"], notes[0]["title"]))
    else:
        if waiting:
            parts.append(
                literal(
                    say.translate_plural(
                        "If you approve, {count} note is written into the wiki.",
                        "If you approve, all {count} notes are written into the wiki together.",
                        len(notes),
                    )
                )
            )
        parts.append("\n".join(f"{n}. {_entry(note, say)}" for n, note in enumerate(notes, 1)))
        for number, note in enumerate(notes, start=1):
            parts.append(f"## {number}. {literal(note['title'])}")
            about = _about(note, newer, say)
            parts += [f"*{about}*"] if about else []
            parts.append(quoted(body_of(note["body"], note["title"])))
    title = case_title([n["title"] for n in notes], case["kind"], case["target"], say)
    return document("\n\n".join(parts), title=title, warning=warning)


def _entry(note: Mapping[str, Any], say: Words) -> str:
    if note["freshness"] not in OUTDATED:
        return literal(note["title"])
    return f"{literal(note['title'])}: **{literal(say.translate(FRESH[note['freshness']]))}**"


def _about(
    note: Mapping[str, Any], newer: Mapping[str, str], say: Words, *, named: bool = True
) -> str:
    words = [literal(note["agent"])] if note["agent"] and named else []
    if note["freshness"] in FRESH:
        words.append(literal(say.translate(FRESH[note["freshness"]])))
    if note["freshness"] == "replaced" and note["see"] in newer:
        pointer = say.translate("read {title} in Notes", title=newer[note["see"]])
        words.append(literal(pointer))
    return " · ".join(words)


# ------------------------------------------------------------------ the overview


def front(
    *,
    waiting: int,
    outdated: int,
    unfiled: int,
    notes: Sequence[Mapping[str, Any]],
    folders: Sequence[Mapping[str, Any]],
    tiers: Mapping[str, int],
    answers: Sequence[tuple[str, Mapping[str, Any]]],
    say: Words,
) -> dict[str, Any]:
    """Does anything need a person, what does the wiki hold, what happened last."""
    state = "waiting"
    if waiting + outdated:
        sentence = say.translate_plural(
            "{count} proposal waits for your decision",
            "{count} proposals wait for your decision",
            waiting + outdated,
        )
    elif unfiled:
        sentence = str(unfiled_row(unfiled, say)["title"])
    else:
        sentence, state = say.translate("Nothing waits for you"), "ok"
    shares = [(say.translate("Agent notes"), len(notes))]
    for folder in sorted(folders, key=lambda entry: -int(entry["notes"])):
        name = str(folder["path"]).rpartition("/")[2]
        own = str(folder["path"]).startswith("wiki/corpora/")
        if own:
            label = _folder(name, say)
        elif "/" in str(folder["path"]):
            label = say.translate("Wiki: {folder}", folder=_folder(name, say))
        else:
            label = say.translate("Wiki: general")
        shares.append((label, int(folder["notes"])))
    shown, rest = shares[:MAX_SHARES], shares[MAX_SHARES:]
    if rest:
        shown.append((say.translate("Other folders"), sum(count for _, count in rest)))
    total = sum(count for _, count in shares)
    bars = [
        bar(say.translate("What the wiki knows"), total, [part(*one) for one in shown if one[1]])
    ]
    kept = sum(tiers.get(tier, 0) for tier in TIERS)
    if kept:
        checked = [
            part(say.translate(TIERS[tier]), tiers[tier], state=TIER_STATES[tier])
            for tier in ("gold", "silver")
            if tiers.get(tier)
        ]
        bars.append(bar(say.translate("Checked in the wiki"), kept, checked))
    lines: list[tuple[float, str, str]] = [
        (
            float(row["changed"]),
            say.translate("{who} wrote: {title}", who=row["agent"], title=line(row["title"], 120)),
            "",
        )
        for row in sorted(notes, key=lambda row: -row["changed"])[:RECENT]
    ]
    for title, decision in answers:
        good = decision["action"] in ("approve", "modify")
        lines.append(
            (_moment(decision["at"]), f"{_said(decision, say)}: {title}", "ok" if good else "")
        )
    lines.sort(key=lambda entry: -entry[0])
    return overview(
        sentence,
        state=state,
        bars=bars,
        events=[
            event(line(text, 200), at=at or None, state=mark) for at, text, mark in lines[:RECENT]
        ],
    )


def usage(told: Mapping[str, Any], say: Words) -> dict[str, Any]:
    """Do the readers find what they ask for, what do they open, what is missing."""
    asked, missed = int(told.get("questions", 0)), int(told.get("found_nothing", 0))
    open_questions = list(told.get("unanswered", ()))
    state = "ok"
    if not asked and not told.get("reads"):
        sentence = say.translate("Nobody has asked anything yet")
    elif open_questions:
        state = "warning"
        sentence = say.translate_plural(
            "{count} question has no answer here",
            "{count} questions have no answer here",
            len(open_questions),
        )
    else:
        sentence = say.translate("Every question found something")
    bars = []
    if asked:
        answered = part(say.translate("Found something"), asked - missed, state="ok")
        nothing = part(say.translate("Found nothing"), missed, state="warning")
        bars.append(
            bar(
                say.translate("Questions in {count} days", count=told["days"]),
                asked,
                [piece for piece in (answered, nothing) if piece["value"]],
            )
        )
    opened = [
        part(line(row["title"], 120) or line(row["path"]), row["times"])
        for row in list(told.get("most_read", ()))[:MAX_SHARES]
    ]
    if opened:
        total = sum(piece["value"] for piece in opened)
        bars.append(bar(say.translate("Opened most"), total, opened))
    return overview(
        sentence,
        state=state,
        bars=bars,
        events=[
            event(
                say.translate("Found nothing: {question}", question=line(row["question"])),
                at=row["last"],
                state="warning",
            )
            for row in open_questions[:MAX_LISTED]
        ],
    )


def problems(items: Sequence[Mapping[str, Any]], say: Words) -> dict[str, Any]:
    """What the notes themselves need, in words, with the command that starts the fix."""
    return {
        "items": [
            {
                "problem": say.translate(
                    PROBLEMS.get(str(entry["problem"]), str(entry["problem"]))
                ),
                "count": entry["count"],
                "where": ", ".join(entry["where"])
                if isinstance(entry["where"], list | tuple)
                else entry["where"],
                "do": entry["do"],
            }
            for entry in items
            if entry["where"] != "review"
        ]
    }
