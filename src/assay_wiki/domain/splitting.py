"""Split one oversized note into parts along its own headings.

Obsidian slows down and then fails on very large notes, so a note past the health limit is
cut at its headings into smaller notes that sit in a folder named after it, and the note itself
becomes an index that links to them. Nothing is summarised or reworded: every part is an exact
slice of the original body, and the slices put back in order are the body.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, Final

NL: Final[str] = chr(10)
DEFAULT_PART_BYTES: Final[int] = 200_000
MIN_PART_BYTES: Final[int] = 20_000
_HEADING: Final[re.Pattern[str]] = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t#]*$")
_FENCE: Final[re.Pattern[str]] = re.compile(r"^\s*(`{3,}|~{3,})")
_INTERNAL: Final[re.Pattern[str]] = re.compile(r"\]\(#|\[\[#")


@dataclass(frozen=True, slots=True)
class Part:
    """One new note: where it goes, what it is called, and the exact text of its slice."""

    path: str
    title: str
    slice: str
    text: str


@dataclass(frozen=True, slots=True)
class SplitPlan:
    """The notes a split would write, bound to the exact bytes it was made from."""

    plan_id: str
    path: str
    base_hash: str
    max_bytes: int
    index_text: str
    lead: str
    parts: tuple[Part, ...]
    internal_links: int

    def summary(self) -> dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "path": self.path,
            "base_hash": self.base_hash,
            "max_bytes": self.max_bytes,
            "parts": [
                {"path": part.path, "title": part.title, "bytes": len(part.text.encode("utf-8"))}
                for part in self.parts
            ],
            "internal_links": self.internal_links,
        }


def size_of(text: str) -> int:
    return len(text.encode("utf-8"))


def clamp(max_bytes: int) -> int:
    """A part is never made smaller than the floor, and zero means the default."""
    return max(MIN_PART_BYTES, max_bytes) if max_bytes else DEFAULT_PART_BYTES


def _front_matter(text: str) -> tuple[str, str]:
    """Return the note's front matter (with its delimiters) and everything after it."""
    lines = text.split(NL)
    if not lines or lines[0].rstrip() != "---":
        return "", text
    for end in range(1, len(lines)):
        if lines[end].rstrip() == "---":
            return NL.join(lines[: end + 1]) + NL, NL.join(lines[end + 1 :])
    return "", text


def _sections(body: str, level: int) -> list[tuple[str, str]]:
    """Cut a body in front of every heading of exactly this level, outside code fences."""
    cuts: list[tuple[int, str]] = []
    fence = ""
    offset = 0
    for line in body.split(NL):
        marker = _FENCE.match(line)
        if marker:
            token = marker.group(1)[0]
            fence = "" if fence == token else (fence or token)
        elif not fence:
            match = _HEADING.match(line)
            if match and len(match.group(1)) == level:
                cuts.append((offset, match.group(2).strip()))
        offset += len(line) + 1
    if not cuts:
        return [("", body)]
    pieces: list[tuple[str, str]] = []
    if cuts[0][0]:
        pieces.append(("", body[: cuts[0][0]]))
    for index, (start, title) in enumerate(cuts):
        stop = cuts[index + 1][0] if index + 1 < len(cuts) else len(body)
        pieces.append((title, body[start:stop]))
    return pieces


def _paragraphs(text: str, limit: int) -> list[str]:
    """Cut a heading-free slice at blank lines outside code fences, keeping every byte."""
    pieces: list[str] = []
    current: list[str] = []
    size = 0
    fence = ""
    lines = text.split(NL)
    for index, line in enumerate(lines):
        last = index == len(lines) - 1
        chunk = line if last else line + NL
        marker = _FENCE.match(line)
        if marker:
            token = marker.group(1)[0]
            fence = "" if fence == token else (fence or token)
        current.append(chunk)
        size += size_of(chunk)
        if size >= limit and not fence and not line.strip():
            pieces.append("".join(current))
            current, size = [], 0
    if current:
        pieces.append("".join(current))
    return pieces


def _fit(text: str, title: str, limit: int, level: int) -> list[tuple[str, str]]:
    """Cut one slice until each piece fits, going one heading level deeper each time."""
    if size_of(text) <= limit:
        return [(title, text)]
    if level <= 6:
        inner = _sections(text, level)
        if len(inner) > 1:
            out: list[tuple[str, str]] = []
            for name, piece in inner:
                out.extend(_fit(piece, name or title, limit, level + 1))
            return out
        return _fit(text, title, limit, level + 1)
    cut = _paragraphs(text, limit)
    return [(f"{title} ({number + 1})", piece) for number, piece in enumerate(cut)]


def _pack(pieces: Sequence[tuple[str, str]], limit: int) -> list[tuple[str, str]]:
    """Join neighbouring small pieces so a split makes few notes, not many tiny ones."""
    packed: list[tuple[str, str]] = []
    for title, piece in pieces:
        if packed and size_of(packed[-1][1]) + size_of(piece) <= limit:
            packed[-1] = (packed[-1][0], packed[-1][1] + piece)
        else:
            packed.append((title, piece))
    return packed


#: Characters Obsidian does not allow in a note name or in a link target or alias.
_FORBIDDEN: Final[re.Pattern[str]] = re.compile(r'[\\/:*?"<>|#^\[\]{}%]')


def _name(title: str) -> str:
    """A readable note name: spaces and words, none of the characters Obsidian rejects."""
    plain = _FORBIDDEN.sub(" ", title)
    plain = re.sub(r"[\s_-]+", " ", plain).strip(" .")
    return plain[:60].strip(" .") or "Part"


def _yaml_text(value: str) -> str:
    return '"' + value.replace(chr(92), chr(92) * 2).replace('"', chr(92) + '"') + '"'


def _lead_of(body: str, limit: int) -> tuple[str, str]:
    """The title and introduction in front of the first section stay on the index note."""
    fence = ""
    offset = 0
    headings = 0
    for line in body.split(NL):
        marker = _FENCE.match(line)
        if marker:
            token = marker.group(1)[0]
            fence = "" if fence == token else (fence or token)
        elif not fence:
            match = _HEADING.match(line)
            if match:
                if len(match.group(1)) >= 2:
                    break
                headings += 1
        offset += len(line) + 1
    else:
        return "", body
    if offset == 0 or headings > 1 or size_of(body[:offset]) > limit // 2:
        return "", body
    return body[:offset], body[offset:]


def plan_split(
    path: str, text: str, base_hash: str, title: str, max_bytes: int = 0
) -> SplitPlan | None:
    """Make the split plan for one note, or None when it already fits (or cannot be cut)."""
    limit = clamp(max_bytes)
    text = text.replace(chr(13) + NL, NL)
    front, body = _front_matter(text)
    if size_of(text) <= limit:
        return None
    lead, body = _lead_of(body, limit)
    pieces = _pack(_fit(body, title, limit, 1), limit)
    if len(pieces) < 2:
        return None
    pure = PurePosixPath(path)
    folder = pure.with_suffix("")
    labels = [_name(name or title) for name, _ in pieces]
    targets = [
        f"{folder.as_posix()}/{number:02d} {label}.md" for number, label in enumerate(labels, 1)
    ]
    inside = folder.name + "/"
    links = [inside + PurePosixPath(target).stem for target in targets]
    owner = "[[" + pure.stem + "]]"
    parts: list[Part] = []
    for number, (piece, label, target) in enumerate(
        zip((text for _, text in pieces), labels, targets, strict=True), 1
    ):
        props = [
            f"title: {_yaml_text(title + ': ' + label)}",
            f"part_of: {_yaml_text(owner)}",
            f"part: {number}",
            f"parts: {len(pieces)}",
        ]
        nav = [f"Part {number} of {len(pieces)} of {owner}"]
        if number > 1:
            props.append(f"previous: {_yaml_text('[[' + links[number - 2] + ']]')}")
            nav.append(f"previous: [[{links[number - 2]}|{labels[number - 2]}]]")
        if number < len(pieces):
            props.append(f"next: {_yaml_text('[[' + links[number] + ']]')}")
            nav.append(f"next: [[{links[number]}|{labels[number]}]]")
        head = "---" + NL + NL.join(props) + NL + "---" + NL
        text_ = head + "> " + " · ".join(nav) + NL + NL + piece
        parts.append(Part(path=target, title=label, slice=piece, text=text_))
    here = pure.parent.as_posix() + "/"
    listing = NL.join(
        "- [[" + part.path.removeprefix(here).removesuffix(".md") + "|" + part.title + "]]"
        for part in parts
    )
    index_body = lead.rstrip(NL) + NL + NL if lead.strip() else ""
    index_text = front + index_body + "## Parts" + NL + NL + listing + NL
    plan_id = hashlib.sha256(
        json.dumps(
            {"path": path, "base": base_hash, "limit": limit, "parts": [p.path for p in parts]},
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()
    return SplitPlan(
        plan_id=plan_id,
        path=path,
        base_hash=base_hash,
        max_bytes=limit,
        index_text=index_text,
        lead=lead,
        parts=tuple(parts),
        internal_links=len(_INTERNAL.findall(body)),
    )


def lossless(plan: SplitPlan, text: str) -> bool:
    """Whether the lead text and the slices, put back in order, are the original body."""
    _, body = _front_matter(text.replace(chr(13) + NL, NL))
    return plan.lead + "".join(part.slice for part in plan.parts) == body
