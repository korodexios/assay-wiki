"""Links, code and headings found in a note's text in linear time, whatever the text is.

Notes come from agents, so their text is not to be trusted to be reasonable. The regular
expressions used before backtracked: 64 KB of ``[`` kept one search busy for minutes, and
because the interpreter lock is held during a match, the whole daemon with it. Every function
here moves forward only, so its time grows with the length of the text and nothing else, and
returns what those expressions returned.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Final, NamedTuple

EMITTED_CODES: Final[tuple[str, ...]] = ()

_CODE_START: Final[re.Pattern[str]] = re.compile(r"`|~{3}")
_SPAN: Final[re.Pattern[str]] = re.compile(r"`[^`\n]*+`")
_SPACE: Final[re.Pattern[str]] = re.compile(r"\s")
_LINK_TITLE: Final[re.Pattern[str]] = re.compile(r"\s++\"[^\"]*+\"\)")
_WIKI_STOP: Final[re.Pattern[str]] = re.compile(r"[|#]")
_TAG_RUN: Final[re.Pattern[str]] = re.compile(r"(?:^|(?<=\s))#(?=\w)([\w/-]++)")
_NOT_DIGIT: Final[re.Pattern[str]] = re.compile(r"[^\W\d]")
#: A longer run of fence marks counts as this many: no writer needs more to nest a fence.
MAX_FENCE: Final[int] = 16
MIN_FENCE: Final[int] = 3


class WikiLink(NamedTuple):
    """One ``[[target#part|label]]`` and where it stands."""

    start: int
    end: int
    target: str
    label: str | None


def without_code(text: str) -> str:
    """The text with every fenced block and inline code span replaced by one space."""
    out: list[str] = []
    kept = position = 0
    # A closing mark that is not found after one place is not there after a later one either.
    missing: set[str] = set()
    while (found := _CODE_START.search(text, position)) is not None:
        start = found.start()
        mark = text[start]
        length = 1
        while length < MAX_FENCE and text.startswith(mark, start + length):
            length += 1
        end = -1
        for size in range(length, MIN_FENCE - 1, -1):
            fence = mark * size
            if fence in missing:
                continue
            closing = text.find(fence, start + size)
            if closing >= 0:
                end = closing + size
                break
            missing.add(fence)
        if end < 0 and mark == "`" and (span := _SPAN.match(text, start)) is not None:
            end = span.end()
        if end < 0:
            position = start + 1
            continue
        out.append(text[kept:start])
        out.append(" ")
        kept = position = end
    out.append(text[kept:])
    return "".join(out)


def _links(text: str, read: Callable[[int, int], tuple[str, int] | None]) -> list[str]:
    """The targets *read* accepts, one call per ``[label](`` that has a ``)`` after it.

    *read* gets the start of the target and the place of that ``)``; it answers with the
    target and the end of the link, or None when this is no link.
    """
    found: list[str] = []
    position = label_floor = 0
    closing = -1
    while (at := text.find("](", position)) >= 0:
        begin = at + 2
        if closing < begin:
            closing = text.find(")", begin)
            if closing < 0:
                break
        position = at + 1
        # A label holds no ``]``, so it starts after the last one and after the last link.
        if text.rfind("[", max(label_floor, text.rfind("]", label_floor, at) + 1), at) < 0:
            label_floor = position
            continue
        link = read(begin, closing)
        if link is not None:
            found.append(link[0])
            position = link[1]
        label_floor = position
    return found


def link_targets(text: str) -> list[str]:
    """Targets of ``[label](target)`` and ``[label](target "title")``; no spaces in a target."""
    space = title_end = -1

    def read(begin: int, closing: int) -> tuple[str, int] | None:
        nonlocal space, title_end
        if space < begin:
            match = _SPACE.search(text, begin)
            space = match.start() if match is not None else len(text)
            title = _LINK_TITLE.match(text, space)
            title_end = title.end() if title is not None else -1
        stop = min(space, closing)
        end = closing + 1 if stop == closing else title_end
        return (text[begin:stop], end) if stop > begin and end >= 0 else None

    return _links(text, read)


def loose_link_targets(text: str) -> list[str]:
    """Targets of ``[label](target ...)`` with anything but ``)`` after the target."""
    space = -1

    def read(begin: int, closing: int) -> tuple[str, int] | None:
        nonlocal space
        if space < begin:
            match = _SPACE.search(text, begin)
            space = match.start() if match is not None else len(text)
        stop = min(space, closing)
        return (text[begin:stop], closing + 1) if stop > begin else None

    return _links(text, read)


def whole_link_targets(text: str) -> list[str]:
    """Everything between the brackets of ``[label](...)``, spaces and title included."""
    return _links(
        text,
        lambda begin, closing: (text[begin:closing], closing + 1) if closing > begin else None,
    )


def wiki_links(text: str, *, parts: bool = True) -> list[WikiLink]:
    """The ``[[target]]`` links; with ``parts=False`` one that names a ``#part`` is not a link."""
    found: list[WikiLink] = []
    position = 0
    while (end := text.find("]", position)) >= 0:
        opening = text.find("[[", position, end) if text.startswith("]]", end) else -1
        position = end + 1
        while opening >= 0:
            begin = opening + 2
            stop = _WIKI_STOP.search(text, begin, end)
            cut = stop.start() if stop is not None else end
            if cut == begin:
                opening = text.find("[[", opening + 1, end)
            elif parts or stop is None or (text[cut] == "|" and cut + 1 < end):
                label = text[cut + 1 : end] if text[cut : cut + 1] == "|" else None
                found.append(WikiLink(opening, end + 2, text[begin:cut], label))
                position = end + 2
                break
            else:
                opening = text.find("[[", cut, end)
    return found


def heading_of(line: str) -> tuple[int, str] | None:
    """(level, text) of a Markdown heading line, closing marks dropped; None for other lines."""
    rest = line.lstrip("#")
    level = len(line) - len(rest)
    if not 1 <= level <= 6:
        return None
    words = rest.lstrip(" \t")
    space = len(rest) - len(words)
    if not space or (not words and space < 2):
        return None
    return level, (words.rstrip(" \t#") or words[:1]).strip()


def tags_of(line: str) -> list[str]:
    """The inline ``#tags`` of one line: letters, digits, ``_/-``, and not only digits."""
    return [run for run in _TAG_RUN.findall(line) if _NOT_DIGIT.search(run)]
