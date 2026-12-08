"""tools/notebook_review.py: similar and outdated notebook notes, found without changing a byte."""

from __future__ import annotations

import os
from pathlib import Path

from tools import notebook_review as nr


def snapshot(vault: Path) -> dict[str, tuple[bytes, int]]:
    return {
        path.relative_to(vault).as_posix(): (path.read_bytes(), path.stat().st_mtime_ns)
        for path in sorted(vault.rglob("*"))
        if path.is_file()
    }


def test_it_finds_the_repeated_subjects_and_changes_nothing(tmp_path: Path) -> None:
    truth = nr.synthetic(tmp_path, 200, 11)
    before = snapshot(tmp_path)
    found = nr.review(tmp_path)
    assert snapshot(tmp_path) == before
    quality = nr.score(found, truth)
    assert quality["precision"] >= 0.95 and quality["recall"] >= 0.7, quality


def test_the_newest_note_heads_its_group_and_agents_stay_apart(tmp_path: Path) -> None:
    folder = tmp_path / "raw" / "notebook"
    texts = {
        "claude/a.md": "# Restic restore\n\nRestore with restic restore latest --target /srv.\n",
        "claude/b.md": "# Restic restore\n\nRestore with restic restore latest --target /data.\n",
        "hermes/c.md": "# Restic restore\n\nRestore with restic restore latest --target /srv.\n",
        "claude/d.md": "# Coffee machine\n\nDescale the coffee machine every month.\n",
    }
    for stamp, (name, text) in enumerate(texts.items()):
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        os.utime(path, (1_000_000 + stamp, 1_000_000 + stamp))
    found = nr.review(tmp_path)
    (group,) = found["groups"]
    assert group["agent"] == "claude"
    assert group["newest"]["path"].endswith("claude/b.md")
    assert [item["path"].rsplit("/", 2)[-2:] for item in group["older"]] == [["claude", "a.md"]]
