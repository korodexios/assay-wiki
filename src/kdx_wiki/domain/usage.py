"""Usage: what the readers of this base ask, what they read, and what finds nothing.

One line per question or read, kept in the vault's own `data/usage/` as one file a month and
sent nowhere. The oldest months go by themselves. A line that cannot be written is dropped: a
search never fails because of its own statistics. Pure apart from the two file helpers.
"""

from __future__ import annotations

import contextlib
import json
import time
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from .jsonio import loads as json_loads
from .retrieval import fold

EMITTED_CODES: Final[tuple[str, ...]] = ()

USAGE_FOLDER: Final[str] = "usage"
KEPT_MONTHS: Final[int] = 6
MAX_QUESTION: Final[int] = 200
MAX_PATHS: Final[int] = 8
MAX_FILE_BYTES: Final[int] = 8 * 1024 * 1024
LISTED: Final[int] = 20
DAY: Final[float] = 86400.0
ASKING: Final[tuple[str, ...]] = ("find", "context")


def record(folder: Path, entry: Mapping[str, Any], *, now: float | None = None) -> None:
    """Append one line to this month's file, and let go of the months beyond the kept ones."""
    at = time.time() if now is None else now
    target = folder / (time.strftime("%Y-%m", time.gmtime(at)) + ".jsonl")
    line = json.dumps({"at": round(at, 1), **entry}, ensure_ascii=False, sort_keys=True) + "\n"
    with contextlib.suppress(OSError):
        fresh = not target.exists()
        folder.mkdir(parents=True, exist_ok=True)
        if not fresh and target.stat().st_size > MAX_FILE_BYTES:
            return
        with target.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(line)
        if fresh:
            for old in sorted(folder.glob("????-??.jsonl"))[:-KEPT_MONTHS]:
                old.unlink(missing_ok=True)


def entries(folder: Path, *, since: float) -> list[dict[str, Any]]:
    """Every readable line not older than *since*, oldest first; a broken line is skipped."""
    first = time.strftime("%Y-%m", time.gmtime(max(since, 0)))
    found: list[dict[str, Any]] = []
    for path in sorted(folder.glob("????-??.jsonl")):
        if path.stem < first:
            continue
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                entry = json_loads(line)
            except ValueError:
                continue
            at = entry.get("at") if isinstance(entry, dict) else None
            if isinstance(at, int | float) and at >= since:
                found.append(entry)
    return sorted(found, key=lambda entry: float(entry["at"]))


def unanswered(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Questions whose latest answer was empty, most often asked first."""
    last: dict[str, dict[str, Any]] = {}
    for row in rows:
        question = str(row.get("q", ""))
        if row.get("what") not in ASKING or not question:
            continue
        key = " ".join(sorted(fold(question).split()))
        if row.get("n"):
            last.pop(key, None)
            continue
        times = int(last.get(key, {}).get("times", 0)) + 1
        last[key] = {"question": question, "times": times, "last": float(row["at"])}
    return sorted(last.values(), key=lambda item: (-item["times"], -item["last"]))


def report(
    rows: Sequence[Mapping[str, Any]], notes: Sequence[Mapping[str, Any]], *, large: int
) -> dict[str, Any]:
    """The numbers a person can act on; *notes* are the notebook notes that live now."""
    asked = [row for row in rows if row.get("what") in ASKING]
    reads: Counter[str] = Counter()
    where: dict[str, str] = {}
    for row in rows:
        for title, path in zip(row.get("titles", ()), row.get("paths", ()), strict=False):
            where[str(title)] = str(path)
            if row.get("what") != "find":
                reads[str(title)] += 1
    missed = unanswered(rows)
    quiet = [note for note in notes if str(note["title"]) not in where]
    heavy = sorted(
        (note for note in notes if int(note["bytes"]) > large), key=lambda n: -int(n["bytes"])
    )
    return {
        "since": float(rows[0]["at"]) if rows else 0.0,
        "questions": len(asked),
        "found_nothing": sum(1 for row in asked if not row.get("n")),
        "reads": sum(1 for row in rows if row.get("what") == "read"),
        "by_reader": dict(Counter(str(row.get("who", "")) for row in rows).most_common(LISTED)),
        "unanswered": missed[:LISTED],
        "most_read": [
            {"title": title, "path": where[title], "times": times}
            for title, times in reads.most_common(LISTED)
        ],
        "never_shown": [
            {"title": note["title"], "path": note["path"], "bytes": note["bytes"]}
            for note in quiet[:LISTED]
        ],
        "never_shown_total": len(quiet),
        "large_notes": [
            {"title": note["title"], "path": note["path"], "bytes": note["bytes"]}
            for note in heavy[:LISTED]
        ],
        "notes": len(notes),
    }


__all__ = ["DAY", "EMITTED_CODES", "USAGE_FOLDER", "entries", "record", "report", "unanswered"]
