"""Projections: derived views of durable truth, and the lint over the knowledge layer.

Nothing here is an authority. Every view is a pure function of the durable records and the
knowledge notes, so the same state always produces byte-identical output, and a projection
that disagrees with durable truth is replaced rather than negotiated with.
"""

from __future__ import annotations

import hashlib
import json
import os
import posixpath
import re
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from .cases import (
    STATE_APPLIED,
    STATE_CLOSED,
    STATE_DECIDED,
    STATE_OPEN,
    STATE_STALE,
    load_cases,
)
from .decisions import load_decisions
from .fsio import sorted_posix
from .layout import VaultLayout
from .receipts import Receipt, broken_receipts, load_receipts
from .shards import ShardStore
from .sources import load_records
from .transactions import (
    PHASE_ABORTED,
    PHASE_FINALIZED,
    PHASE_RECOVERED,
    broken_transactions,
    interrupted,
    load_transactions,
)

CATALOG_SCHEMA: Final[str] = "schemas/catalog.schema.json"
COUNTS_SCHEMA: Final[str] = "schemas/counts.schema.json"
PROJECTION_FILES: Final[tuple[str, ...]] = (
    "catalog.json",
    "counts.json",
    "index.md",
    "review.md",
)
ACTIVITY_FILE: Final[str] = "activity.log"

EMITTED_CODES: Final[tuple[str, ...]] = (
    "PROJECTION_REBUILT",
    "PROJECTION_UNCHANGED",
    "PROJECTION_STALE",
    "PROJECTION_INVALID",
    "ACTIVITY_REBUILT",
    "LINT_OK",
    "LINT_NOTE_UNREADABLE",
    "LINT_NOTE_EMPTY",
    "LINT_LINK_BROKEN",
)

LINK_PATTERN: Final[re.Pattern[str]] = re.compile(r"\[[^\]]*\]\(([^)\s]+)[^)]*\)")
WIKILINK_PATTERN: Final[re.Pattern[str]] = re.compile(r"\[\[([^\[\]]+)\]\]")
CODE_PATTERN: Final[re.Pattern[str]] = re.compile(r"(`{3,}|~{3,}).*?\1|`[^`\n]*`", re.DOTALL)
#: The page a link to a folder opens: its index, else its README (case does not matter).
LANDING_STEMS: Final[frozenset[str]] = frozenset({"index", "readme"})
#: What a link may end in and still name a note; anything else is an asset or a code sample.
NOTE_SUFFIXES: Final[frozenset[str]] = frozenset({"", ".md", ".markdown"})
HEADING_PATTERN: Final[re.Pattern[str]] = re.compile(r"^#{1,6}\s+(.*\S.*)$", re.MULTILINE)


@dataclass(frozen=True, slots=True)
class NoteEntry:
    """One knowledge note as the catalog sees it."""

    path: str
    title: str
    hash: str
    bytes: int
    links: tuple[str, ...]
    #: The other names the note answers to (front matter `aliases`); not part of the catalog.
    aliases: tuple[str, ...] = ()
    #: Whether the text is only white space; not part of the catalog (the lint reads it).
    blank: bool = False

    def as_dict(self) -> dict[str, Any]:
        """Return the record shape the pinned catalog schema describes."""
        return {
            "path": self.path,
            "title": self.title,
            "hash": self.hash,
            "bytes": self.bytes,
            "links": list(self.links),
        }


@dataclass(frozen=True, slots=True)
class UnreadableNote:
    """A knowledge note that could not be read as text."""

    path: str
    detail: str


@dataclass(frozen=True, slots=True)
class Finding:
    """One lint finding: the code, the path, and what is wrong."""

    code: str
    path: str
    detail: str

    def as_dict(self) -> dict[str, Any]:
        """Return the command-facing view."""
        return {"code": self.code, "path": self.path, "detail": self.detail}


def projections_dir_for(layout_root: Path, durable_dir: str) -> Path:
    """Return the derived projection folder."""
    return layout_root / durable_dir / "projections"


def activity_dir_for(layout_root: Path, durable_dir: str) -> Path:
    """Return the derived activity-log folder."""
    return layout_root / durable_dir / "activity"


#: A saved fact is trusted only when the file had been quiet this long before it was read, so a
#: rewrite within the filesystem's timestamp tick can never hide behind an old signature.
RACY_NS: Final[int] = 2_000_000_000
NOTE_CACHE_VERSION: Final[str] = "notes-3"
NOTE_CACHE_FOLDER: Final[str] = "cache/notes"
_STORES: dict[str, ShardStore] = {}


def note_cache_path(layout: VaultLayout) -> Path:
    """Where the derived note facts live: shard files in the disposable folder."""
    return layout.root / layout.disposable_dir / NOTE_CACHE_FOLDER


def _facts_store(layout: VaultLayout) -> ShardStore:
    folder = note_cache_path(layout)
    key = str(folder)
    if key not in _STORES:
        _STORES[key] = ShardStore(folder, NOTE_CACHE_VERSION)
    return _STORES[key]


def _facts_of(entry: os.DirEntry[str], relative: str, store: ShardStore) -> dict[str, Any] | None:
    """What one note says about itself: hash, size, title, links, or why it cannot be read."""
    try:
        stat = entry.stat()
    except OSError:
        return None
    signature = [stat.st_mtime_ns, stat.st_size]
    saved = store.items.get(relative)
    if (
        saved is not None
        and saved.get("sig") == signature
        and int(saved.get("seen", 0)) - stat.st_mtime_ns > RACY_NS
    ):
        return saved
    try:
        data = Path(entry.path).read_bytes()
    except OSError:
        return None
    facts: dict[str, Any] = {
        "sig": signature,
        "seen": time.time_ns(),
        "hash": hashlib.sha256(data).hexdigest(),
        "bytes": len(data),
        "error": "",
        "title": "",
        "links": [],
        "aliases": [],
        "blank": False,
    }
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        facts["error"] = f"not UTF-8: {exc}"
    else:
        if text.startswith("﻿"):
            text = text[1:]
        facts["title"] = title_of(text, Path(entry.path))
        facts["links"] = list(links_of(text))
        facts["aliases"] = list(aliases_of(text))
        facts["blank"] = not text.strip()
    store.put(relative, facts)
    return facts


def _markdown_files(folder: str) -> list[tuple[str, os.DirEntry[str]]]:
    """Every regular .md file below a folder as (path below it, entry), in posix text order.

    Symlinked folders are not followed and symlinked files are left out, as the notes layer
    always did; scandir hands back the file's stat without a second call.
    """
    found: list[tuple[str, os.DirEntry[str]]] = []
    pending = [("", folder)]
    while pending:
        prefix, here = pending.pop()
        try:
            with os.scandir(here) as entries:
                for entry in entries:
                    name = entry.name
                    if entry.is_symlink():
                        continue
                    if entry.is_dir():
                        pending.append((prefix + name + "/", entry.path))
                    elif name.lower().endswith(".md") and not name.startswith("."):
                        found.append((prefix + name, entry))
        except OSError:
            continue
    found.sort(key=lambda item: item[0])
    return found


def _scan_notes(layout: VaultLayout) -> tuple[tuple[NoteEntry, ...], tuple[UnreadableNote, ...]]:
    """One walk of the knowledge layer: the readable notes and the ones that are not text."""
    folder = layout.layer_path("wiki")
    base = layout.layer_folder("wiki") + "/"
    store = _facts_store(layout)
    notes: list[NoteEntry] = []
    unreadable: list[UnreadableNote] = []
    seen: set[str] = set()
    for below, entry in _markdown_files(str(folder)):
        relative = base + below
        hidden = below.startswith(".") or "/." in below
        facts = _facts_of(entry, relative, store)
        if facts is None:
            if not hidden:
                try:
                    Path(entry.path).read_bytes()
                except OSError as exc:
                    unreadable.append(UnreadableNote(relative, str(exc)))
            continue
        seen.add(relative)
        if facts["error"]:
            unreadable.append(UnreadableNote(relative, str(facts["error"])))
            continue
        if hidden:
            continue
        notes.append(
            NoteEntry(
                path=relative,
                title=str(facts["title"]),
                hash=str(facts["hash"]),
                bytes=int(facts["bytes"]),
                links=tuple(str(item) for item in facts["links"]),
                aliases=tuple(str(item) for item in facts.get("aliases", ())),
                blank=bool(facts.get("blank", False)),
            )
        )
    store.drop_except(seen)
    store.save()
    return tuple(notes), tuple(unreadable)


def knowledge_scan(
    layout: VaultLayout,
) -> tuple[tuple[NoteEntry, ...], tuple[UnreadableNote, ...]]:
    """The readable notes and the unreadable ones from one walk (both cost the same walk)."""
    return _scan_notes(layout)


def knowledge_notes(layout: VaultLayout) -> tuple[NoteEntry, ...]:
    """Return every readable knowledge note, in path order."""
    return _scan_notes(layout)[0]


def unreadable_notes(layout: VaultLayout) -> tuple[UnreadableNote, ...]:
    """Return the knowledge notes that are not readable UTF-8 text."""
    return _scan_notes(layout)[1]


def title_of(text: str, path: Path) -> str:
    """Return the note title: its first heading, or the file stem."""
    if text.startswith("\ufeff"):
        text = text[1:]
    match = HEADING_PATTERN.search(text)
    if match is not None:
        return match.group(1).strip()
    return path.stem


def aliases_of(text: str) -> tuple[str, ...]:
    """The `aliases` (or `alias`) a note declares in its front matter, as Obsidian reads them.

    Both the inline list (`aliases: [a, b]`) and the block list (`- a` lines) are read; quotes
    are dropped. A note without front matter has no aliases.
    """
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return ()
    found: list[str] = []
    collecting = False
    for line in lines[1:]:
        if line.strip() in {"---", "..."}:
            break
        stripped = line.strip()
        if collecting and stripped.startswith("- "):
            found.append(stripped[2:])
            continue
        collecting = False
        key, sep, value = line.partition(":")
        if not sep or line[:1].isspace() or key.strip() not in {"aliases", "alias"}:
            continue
        value = value.strip()
        if not value:
            collecting = True
        elif value.startswith("[") and value.endswith("]"):
            found.extend(value[1:-1].split(","))
        else:
            found.append(value)
    cleaned = (item.strip().strip(chr(34) + chr(39)).strip() for item in found)
    return tuple(dict.fromkeys(item for item in cleaned if item))


def links_of(text: str) -> tuple[str, ...]:
    """Return the markdown and wikilink targets, in order of first appearance, deduplicated."""
    seen: list[str] = []
    text = CODE_PATTERN.sub(" ", text)
    for match in LINK_PATTERN.finditer(text):
        target = match.group(1).strip()
        if target and target not in seen:
            seen.append(target)
    for match in WIKILINK_PATTERN.finditer(text):
        target = match.group(1).split("|", 1)[0].split("#", 1)[0].strip()
        if target and target not in seen:
            seen.append(target)
    return tuple(seen)


def _stem(path: str) -> str:
    """The file stem of a vault-relative posix path, as ``Path(path).stem`` gives it, without
    building a Path for each of thousands of notes."""
    return posixpath.splitext(posixpath.basename(path))[0]


def stem_index(notes: Sequence[NoteEntry]) -> dict[str, list[str]]:
    """Note paths by file stem, nearest to the layer root first: the lookup a bare link needs.

    Built once per lint, so resolving thousands of links never walks the folder again.
    """
    found: dict[str, list[str]] = {}
    for note in notes:
        found.setdefault(_stem(note.path), []).append(note.path)
    for paths in found.values():
        paths.sort(key=lambda item: (len(item.split("/")), item))
    return found


def resolve_link(
    layout: VaultLayout,
    note_path: str,
    target: str,
    stems: Mapping[str, Sequence[str]] | None = None,
) -> str:
    """Resolve one link target to a vault-relative knowledge path."""
    if "://" in target or target.startswith("#") or target.startswith("mailto:"):
        return ""
    cleaned = target.split("#", 1)[0].split("?", 1)[0].strip()
    if not cleaned:
        return ""
    base = Path(note_path).parent
    resolved = (base / cleaned) if not cleaned.startswith("/") else Path(cleaned.lstrip("/"))
    parts = [item for item in resolved.parts if item != "."]
    wiki = layout.layer_folder("wiki")
    normalised: list[str] = []
    for item in parts:
        if item == "..":
            if normalised:
                normalised.pop()
            continue
        normalised.append(item)
    if not normalised or normalised[0] != wiki:
        return ""
    if Path(normalised[-1]).suffix == "":
        normalised[-1] = normalised[-1] + ".md"
    resolved_path = "/".join(normalised)
    if "/" in cleaned or (layout.layer_path("wiki") / Path(*normalised[1:])).is_file():
        return resolved_path
    # A bare name (an Obsidian wikilink or an extension-less link) that does not
    # resolve relatively: search the knowledge layer for one note with that stem.
    stem = Path(normalised[-1]).stem
    if stems is not None:
        return stems[stem][0] if stems.get(stem) else resolved_path
    folder = layout.layer_path("wiki")
    matches = sorted(
        (item for item in folder.rglob(stem + ".md") if item.is_file()),
        key=lambda item: (len(item.relative_to(folder).parts), item.relative_to(folder).as_posix()),
    )
    if matches:
        return wiki + "/" + matches[0].relative_to(folder).as_posix()
    return resolved_path


def state_fingerprint(
    layout: VaultLayout,
    *,
    bundle_fingerprint: str,
    durable_dirs: Sequence[str] = (),
    scan: tuple[tuple[NoteEntry, ...], tuple[UnreadableNote, ...]] | None = None,
) -> str:
    """Return the hash of every durable record and knowledge note.

    *scan* is a walk of the knowledge layer the caller already made in the same reading.

    The fingerprint is the identity of the state a projection was derived from. It covers
    durable records by file hash and knowledge notes by content hash, so any change to
    what the system knows changes it, and nothing time-based does.
    """
    entries: list[tuple[str, str, str]] = []
    roots: list[tuple[str, Path]] = []
    durable = layout.root / layout.durable_dir
    for name in durable_dirs or ("sources", "review", "transactions", "receipts"):
        roots.append((name, durable / name))
    for kind, root in roots:
        if root.is_dir():
            for path in sorted_posix(root.rglob("*")):
                if not path.is_file():
                    continue
                try:
                    data = path.read_bytes()
                except OSError:
                    continue
                entries.append(
                    (kind, path.relative_to(root).as_posix(), hashlib.sha256(data).hexdigest())
                )
    notes, unreadable = scan if scan is not None else _scan_notes(layout)
    for note in notes:
        entries.append(("note", note.path, note.hash))
    for item in unreadable:
        entries.append(("note-unreadable", item.path, ""))
    payload = {"bundle": bundle_fingerprint, "entries": entries}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def catalog_payload(notes: Sequence[NoteEntry], fingerprint: str) -> dict[str, Any]:
    """Return the catalog projection."""
    return {
        "schema_version": "1",
        "state_fingerprint": fingerprint,
        "notes": [item.as_dict() for item in notes],
    }


CATALOG_PART_BYTES: Final[int] = 400_000


def catalog_parts(payload: Mapping[str, Any]) -> dict[str, str]:
    """The catalog as files that each stay under the size limit.

    The first part is ``catalog.json``; a big vault continues in ``catalog.2.json`` and so on.
    Every part is a complete catalog under the pinned schema with its share of the notes.
    """
    notes = list(payload.get("notes", ()))
    groups: list[list[Any]] = [[]]
    size = 0
    for item in notes:
        weight = len(json.dumps(item, separators=(",", ":"))) + 1
        if groups[-1] and size + weight > CATALOG_PART_BYTES:
            groups.append([])
            size = 0
        groups[-1].append(item)
        size += weight
    parts: dict[str, str] = {}
    for number, group in enumerate(groups, start=1):
        name = "catalog.json" if number == 1 else f"catalog.{number}.json"
        body = {**payload, "notes": group}
        parts[name] = json.dumps(body, separators=(",", ":"), sort_keys=True) + chr(10)
    return parts


_EXTRA_PART: Final[re.Pattern[str]] = re.compile(r"^(catalog|index)\.\d+\.(json|md)$")


def is_catalog_part(name: str) -> bool:
    """The catalog file or one of its continuation parts."""
    return name == "catalog.json" or bool(re.match(r"^catalog\.\d+\.json$", name))


def is_extra_part(name: str) -> bool:
    """A continuation part (``catalog.2.json``, ``index.2.md``) that exists only for a big vault."""
    return bool(_EXTRA_PART.match(name))


def index_parts(text: str) -> dict[str, str]:
    """The index note as files that each stay under the size limit, cut at line ends."""
    lines = text.split(chr(10))
    groups: list[list[str]] = [[]]
    size = 0
    for line in lines:
        weight = len(line.encode("utf-8")) + 1
        if groups[-1] and size + weight > CATALOG_PART_BYTES:
            groups.append([])
            size = 0
        groups[-1].append(line)
        size += weight
    parts: dict[str, str] = {}
    for number, group in enumerate(groups, start=1):
        name = "index.md" if number == 1 else f"index.{number}.md"
        tail = ["", f"Continues in index.{number + 1}.md."] if number < len(groups) else []
        parts[name] = chr(10).join([*group, *tail])
    return parts


def counts_payload(
    *,
    sources: int,
    notes: int,
    cases: Sequence[Mapping[str, Any]],
    transactions: Sequence[Mapping[str, Any]],
    receipts: Sequence[Mapping[str, Any]],
    fingerprint: str,
) -> dict[str, Any]:
    """Return the counts projection, derived from the durable records themselves."""

    def tally(rows: Iterable[Mapping[str, Any]], key: str, names: Sequence[str]) -> dict[str, int]:
        out = dict.fromkeys(names, 0)
        for row in rows:
            value = str(row.get(key, ""))
            if value in out:
                out[value] += 1
        return out

    case_counts = tally(
        cases, "state", (STATE_OPEN, STATE_DECIDED, STATE_APPLIED, STATE_CLOSED, STATE_STALE)
    )
    transaction_counts = {
        "finalized": len([row for row in transactions if row.get("phase") == PHASE_FINALIZED]),
        "aborted": len([row for row in transactions if row.get("phase") == PHASE_ABORTED]),
        "recovered": len([row for row in transactions if row.get("phase") == PHASE_RECOVERED]),
        "interrupted": len(
            [
                row
                for row in transactions
                if str(row.get("phase", ""))
                not in (PHASE_FINALIZED, PHASE_ABORTED, PHASE_RECOVERED)
            ]
        ),
    }
    receipt_counts = tally(receipts, "verdict", ("pass", "continue", "held", "failed"))
    return {
        "schema_version": "1",
        "state_fingerprint": fingerprint,
        "counts": {
            "sources": sources,
            "notes": notes,
            "cases": case_counts,
            "transactions": transaction_counts,
            "receipts": receipt_counts,
        },
    }


def index_note(
    *,
    fingerprint: str,
    notes: Sequence[NoteEntry],
    cases: Sequence[Mapping[str, Any]],
    receipts: Sequence[Mapping[str, Any]],
) -> str:
    """Return the human index note."""
    lines = [
        "# assay-wiki index",
        "",
        "Derived from state " + fingerprint + ".",
        "Never edit this note: it is rebuilt by kdx index rebuild.",
        "",
        "## Knowledge (" + str(len(notes)) + ")",
        "",
    ]
    if notes:
        for note in notes:
            lines.append("- " + note.path + " — " + note.title + " — " + note.hash[:12])
    else:
        lines.append("- none yet")
    open_cases = [row for row in cases if row.get("state") == STATE_OPEN]
    decided = [row for row in cases if row.get("state") == STATE_DECIDED]
    lines.extend(
        [
            "",
            "## Review",
            "",
            "- open cases: " + str(len(open_cases)),
            "- decided cases awaiting apply: " + str(len(decided)),
        ]
    )
    for row in open_cases:
        lines.append(
            "- "
            + str(row.get("case_id", ""))
            + " ["
            + str(row.get("kind", ""))
            + "] "
            + str(row.get("target", ""))
            + " awaits a human decision"
        )
    if not open_cases and not decided:
        lines.append("- nothing awaits a human decision, and nothing awaits apply")
    elif not open_cases:
        lines.append("- nothing awaits a human decision; run kdx sweep to apply what was decided")
    lines.extend(["", "## Receipts", ""])
    ordered = sorted(
        receipts, key=lambda row: (str(row.get("written_at", "")), str(row.get("receipt_id", "")))
    )
    if ordered:
        for row in ordered[-10:]:
            lines.append(
                "- "
                + str(row.get("receipt_id", ""))
                + " "
                + str(row.get("verdict", ""))
                + " "
                + str(row.get("subject", ""))
                + " changed="
                + ("yes" if row.get("changed") else "no")
            )
    else:
        lines.append("- no receipts yet")
    return chr(10).join(lines) + chr(10)


def review_note(
    *, fingerprint: str, cases: Sequence[Mapping[str, Any]], actions: Mapping[str, Sequence[str]]
) -> str:
    """Return the review-queue projection."""
    lines = [
        "# Review queue",
        "",
        "Derived from state " + fingerprint + ". Never edit: rebuilt by kdx index rebuild.",
        "",
    ]
    live = [
        row
        for row in cases
        if str(row.get("state", "")) in (STATE_OPEN, STATE_DECIDED, STATE_STALE)
    ]
    if not live:
        lines.append("Nothing awaits a human decision.")
        return chr(10).join(lines) + chr(10)
    for row in live:
        kind = str(row.get("kind", ""))
        allowed = actions.get(kind, ())
        lines.append(
            "## " + str(row.get("case_id", "")) + " [" + kind + "] " + str(row.get("target", ""))
        )
        lines.append(
            "- state "
            + str(row.get("state", ""))
            + ", revision "
            + str(row.get("revision", ""))
            + ", etag "
            + str(row.get("etag", ""))
        )
        lines.append("- reason " + str(row.get("reason_code", "")))
        if allowed:
            lines.append("- actions: " + " ".join(allowed))
        lines.append("")
    return chr(10).join(lines) + chr(10)


def activity_log(receipts: Sequence[Receipt], broken: Sequence[str] = ()) -> str:
    """Return the human-readable activity log, rebuilt from the receipt ledger."""
    lines = [
        "# assay-wiki activity: one line per terminal receipt, oldest first.",
        "# Derived from data/receipts; rebuilt by kdx index rebuild.",
    ]
    for receipt in sorted(receipts, key=lambda item: (item.written_at, item.receipt_id)):
        lines.append(
            receipt.written_at
            + " verdict="
            + receipt.verdict
            + " subject="
            + receipt.subject
            + " txn="
            + receipt.transaction_id
            + " changed="
            + ("yes" if receipt.changed else "no")
            + " receipt="
            + receipt.receipt_id
            + " codes="
            + ",".join(receipt.reason_codes)
        )
    for name in broken:
        lines.append("# skipped unreadable receipt record: " + name)
    return chr(10).join(lines) + chr(10)


def lint_findings(
    layout: VaultLayout,
    notes: Sequence[NoteEntry],
    unreadable: Sequence[UnreadableNote],
) -> tuple[Finding, ...]:
    """Report what is wrong inside the knowledge layer, writing nothing."""
    findings: list[Finding] = []
    for item in unreadable:
        findings.append(Finding(code="LINT_NOTE_UNREADABLE", path=item.path, detail=item.detail))
    known = {note.path for note in notes}
    stems = stem_index(notes)
    folded = {path.casefold() for path in known}
    # A folder link names the folder's landing page, as documentation sites and GitHub read it.
    landing = {
        posixpath.dirname(path).casefold()
        for path in known
        if _stem(path).casefold() in LANDING_STEMS
    }
    # A bare name may name a folder that has a landing page, as `[[agent-tools]]` does.
    landing_names = {folder.rsplit("/", 1)[-1] for folder in landing}
    # Obsidian matches a bare name to a file of that name whatever its case.
    names = {_stem(path).casefold() for path in known}
    aliases = {alias.casefold() for note in notes for alias in note.aliases}
    tails = {
        "/".join(parts[start:])
        for parts in (path.removesuffix(".md").split("/") for path in known)
        for start in range(len(parts))
    }
    tails |= {
        "/".join(parts[start:])
        for parts in (
            posixpath.dirname(path).split("/")
            for path in known
            if _stem(path).casefold() in LANDING_STEMS
        )
        for start in range(len(parts))
    }
    for note in notes:
        # Whether the note is blank was read with the rest of its facts in the same walk.
        if note.blank:
            findings.append(
                Finding(code="LINT_NOTE_EMPTY", path=note.path, detail="the note has no body")
            )
        for target in note.links:
            bare = target.split("#", 1)[0].split("?", 1)[0].strip()
            if bare.endswith(("/", chr(92))) or Path(bare).suffix.lower() not in NOTE_SUFFIXES:
                continue
            resolved = resolve_link(layout, note.path, target, stems)
            if not resolved:
                continue
            if resolved in known or resolved.casefold() in folded:
                continue
            if resolved.removesuffix(".md").casefold() in landing:
                continue
            name = bare.strip().strip("/").casefold()
            if "/" not in name and (name in aliases or name in landing_names or name in names):
                continue
            if not _site_path(bare, tails):
                findings.append(
                    Finding(
                        code="LINT_LINK_BROKEN",
                        path=note.path,
                        detail="links to " + target + " which resolves to the missing " + resolved,
                    )
                )
    return tuple(findings)


#: Where documentation corpora live when the retrieval contract does not say (spec 0037).
DEFAULT_DOCS_PREFIX: Final[str] = "wiki/corpora/"


def split_inherited(
    findings: Sequence[Mapping[str, Any]], docs_prefix: str = DEFAULT_DOCS_PREFIX
) -> tuple[list[Mapping[str, Any]], list[Mapping[str, Any]]]:
    """Separate a person's own lint findings from broken links inherited by a corpus.

    A corpus under ``docs_prefix`` is a read-only copy of someone else's documentation: a
    link there that points outside the copy came with the source, and nobody here should
    edit the copy to fix it. Those are reported for information, never as work.
    """
    prefix = docs_prefix if docs_prefix.endswith("/") else docs_prefix + "/"
    own: list[Mapping[str, Any]] = []
    inherited: list[Mapping[str, Any]] = []
    for item in findings:
        corpus = str(item.get("path", "")).startswith(prefix)
        if corpus and item.get("code") == "LINT_LINK_BROKEN":
            inherited.append(item)
        else:
            own.append(item)
    return own, inherited


def _site_path(bare: str, tails: set[str]) -> bool:
    """True when a link written the way documentation sites write it names some note.

    Sites link `guides/tips` from anywhere, meaning the page at that path below the site
    root, so a link that does not resolve beside the note still resolves if some note ends
    with that path.
    """
    wanted = posixpath.normpath(bare.lstrip("/")).removesuffix(".md").removesuffix(".markdown")
    return bool(wanted) and "/" in wanted and wanted in tails


def durable_views(
    layout: VaultLayout,
    *,
    bundle_fingerprint: str,
    receipt_records: Sequence[Mapping[str, Any]],
    case_records: Sequence[Mapping[str, Any]],
    transaction_records: Sequence[Mapping[str, Any]],
    source_count: int,
    actions: Mapping[str, Sequence[str]],
) -> dict[str, str]:
    """Return every projection file's content, keyed by file name."""
    fingerprint = state_fingerprint(layout, bundle_fingerprint=bundle_fingerprint)
    notes = knowledge_notes(layout)
    catalog = json.dumps(
        catalog_payload(notes, fingerprint), separators=(",", ":"), sort_keys=True
    ) + chr(10)
    counts = json.dumps(
        counts_payload(
            sources=source_count,
            notes=len(notes),
            cases=case_records,
            transactions=transaction_records,
            receipts=receipt_records,
            fingerprint=fingerprint,
        ),
        indent=2,
        sort_keys=True,
    ) + chr(10)
    return {
        "catalog.json": catalog,
        "counts.json": counts,
        "index.md": index_note(
            fingerprint=fingerprint, notes=notes, cases=case_records, receipts=receipt_records
        ),
        "review.md": review_note(fingerprint=fingerprint, cases=case_records, actions=actions),
        "state_fingerprint": fingerprint,
    }


__all__ = [
    "ACTIVITY_FILE",
    "CATALOG_SCHEMA",
    "COUNTS_SCHEMA",
    "DEFAULT_DOCS_PREFIX",
    "EMITTED_CODES",
    "PROJECTION_FILES",
    "Finding",
    "NoteEntry",
    "UnreadableNote",
    "activity_dir_for",
    "activity_log",
    "aliases_of",
    "broken_receipts",
    "broken_transactions",
    "catalog_parts",
    "catalog_payload",
    "counts_payload",
    "durable_views",
    "index_note",
    "index_parts",
    "interrupted",
    "is_catalog_part",
    "is_extra_part",
    "knowledge_notes",
    "knowledge_scan",
    "links_of",
    "lint_findings",
    "load_cases",
    "load_decisions",
    "load_receipts",
    "load_records",
    "load_transactions",
    "projections_dir_for",
    "resolve_link",
    "review_note",
    "split_inherited",
    "state_fingerprint",
    "stem_index",
    "title_of",
    "unreadable_notes",
]
