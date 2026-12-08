"""The search's walk of a layer: the same notes, in the same order, as the Path version."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import module_of


def _walk_as_before(folder: Path, prefix: str, extensions: tuple[str, ...]) -> list[str]:
    candidates: list[Path] = []
    for here, folders, names in os.walk(folder):
        folders[:] = sorted(
            name
            for name in folders
            if not name.startswith(".") and not os.path.islink(os.path.join(here, name))
        )
        for name in names:
            if name.startswith(".") or Path(name).suffix.lower() not in extensions:
                continue
            if os.path.islink(os.path.join(here, name)):
                continue
            candidates.append(Path(here, name))
    return [
        prefix + "/" + path.relative_to(folder).as_posix()
        for path in sorted(candidates, key=lambda item: item.as_posix())
    ]


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_the_walk_keeps_its_notes_and_their_order(
    chassis: Any, vault: Path, tmp_path: Path
) -> None:
    wiki = vault / "wiki"
    names = ("a.md", "a-b.md", "a/b.md", "a/c/d.MD", "a.b/e.txt", "Z.md", "z/.x/y.md", "n.pdf")
    for rel in names:
        (wiki / rel).parent.mkdir(parents=True, exist_ok=True)
        (wiki / rel).write_text("# Note\n\nBody.\n", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "f.md").write_text("# F\n", encoding="utf-8")
    (wiki / "linked").symlink_to(outside, target_is_directory=True)
    (wiki / "a" / "g.md").symlink_to(wiki / "a.md")
    retrieval = module_of(chassis, "retrieval")
    rules = retrieval._rules
    walked = [relative for relative, _path in retrieval._readable("wiki")]
    assert walked == _walk_as_before(wiki, "wiki", rules.note_extensions)
    assert walked[:3] == ["wiki/Z.md", "wiki/a-b.md", "wiki/a.b/e.txt"]
