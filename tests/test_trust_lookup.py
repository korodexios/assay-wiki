"""tiers_of looks a few notes up one by one; it must see exactly what the layer walk sees."""

from __future__ import annotations

import os
from pathlib import Path, PurePosixPath
from typing import Any

import pytest

from assay_wiki.modules.trust.module import DIRECT_LOOKUP_PATHS
from tests.conftest import module_of


def _write(path: Path, text: str = "# Note\n\nBody.\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_direct_lookup_matches_the_layer_walk(chassis: Any, vault: Path, tmp_path: Path) -> None:
    wiki = vault / "wiki"
    _write(wiki / "a.md")
    _write(wiki / "topics" / "b.md")
    _write(wiki / ".hidden" / "c.md")
    _write(wiki / "topics" / ".d.md")
    _write(wiki / "topics" / "e.txt")
    _write(wiki / "UPPER.MD")
    outside = tmp_path / "outside"
    _write(outside / "f.md")
    (wiki / "linked").symlink_to(outside, target_is_directory=True)
    (wiki / "topics" / "g.md").symlink_to(wiki / "a.md")
    (wiki / "topics" / "dir.md").mkdir()
    trust = module_of(chassis, "trust")
    asked = [
        "wiki/a.md",
        "wiki/topics/b.md",
        "wiki/.hidden/c.md",
        "wiki/topics/.d.md",
        "wiki/topics/e.txt",
        "wiki/UPPER.MD",
        "wiki/linked/f.md",
        "wiki/topics/g.md",
        "wiki/topics/dir.md",
        "wiki/missing.md",
        "wiki/topics/../a.md",
        "wiki//a.md",
        "raw/a.md",
        "wiki",
    ]
    walked = {path: entry for path, entry in trust.note_entries() if path in asked}
    assert trust._entries_of(asked) == walked
    assert set(walked) == {"wiki/a.md", "wiki/topics/b.md", "wiki/topics/g.md"}
    many = asked + [f"wiki/none-{number}.md" for number in range(DIRECT_LOOKUP_PATHS)]
    assert trust.tiers_of(asked) == {
        path: tier for path, tier in trust.tiers_of(many).items() if path in asked
    }


def _walk_as_before(folder: Path, prefix: str, glob: str) -> tuple[tuple[str, Path], ...]:
    """The layer walk as it was written first (rglob), the reference for the faster one."""
    found: list[tuple[str, Path]] = []
    for path in sorted(folder.rglob(glob)):
        if not path.is_file() or path.name.startswith("."):
            continue
        relative = prefix + "/" + path.relative_to(folder).as_posix()
        if any(part.startswith(".") for part in PurePosixPath(relative).parts):
            continue
        found.append((relative, path))
    return tuple(found)


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_the_layer_walk_keeps_its_notes_and_their_order(
    chassis: Any, vault: Path, tmp_path: Path
) -> None:
    wiki = vault / "wiki"
    for rel in ("a.md", "a-b.md", "a/b.md", "a/c/d.md", "a.b/e.md", "Z.md", "z/.x/y.md", "n.MD"):
        _write(wiki / rel)
    outside = tmp_path / "outside"
    _write(outside / "f.md")
    (wiki / "linked").symlink_to(outside, target_is_directory=True)
    (wiki / "a" / "g.md").symlink_to(wiki / "a.md")
    (wiki / "a" / "broken.md").symlink_to(wiki / "gone.md")
    trust = module_of(chassis, "trust")
    assert trust.note_entries() == _walk_as_before(wiki, "wiki", "*.md")
