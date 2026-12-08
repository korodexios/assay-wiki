"""kb context spends its budget on notes that answer, not on notes that merely share a word."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tests.conftest import module_of

NL = chr(10)


def note(vault: Path, rel: str, *lines: str) -> None:
    path = vault / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((NL.join(lines) + NL).encode("utf-8"))


def test_a_note_far_below_the_best_one_is_left_out(chassis: Any, vault: Path) -> None:
    note(
        vault,
        "wiki/backup/snapshots.md",
        "# Snapshot retention",
        "",
        "Snapshot retention: daily snapshots are kept for fourteen days, weekly snapshots for",
        "eight weeks. The retention of snapshots is checked by the snapshot job.",
    )
    for number in range(6):
        note(
            vault,
            f"wiki/misc/diary-{number}.md",
            f"# Diary {number}",
            "",
            " ".join(["The garden was watered and the bicycle was cleaned."] * 12),
            "A snapshot of the garden was taken; retention of photos is up to the family.",
        )
    module = module_of(chassis, "retrieval")
    found = module.find("snapshot retention", notebook="off")
    paths = [row["path"] for row in found.data["results"]]
    assert paths[0] == "wiki/backup/snapshots.md" and len(paths) > 1
    packed = module.context_pack("snapshot retention", tokens=1500)
    shown = [piece["path"] for piece in packed.data["pieces"]]
    assert shown == ["wiki/backup/snapshots.md"], shown
