"""The projections diagnostics (run by the chassis at every start) walk the notes once."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from assay_wiki.domain import projections as pj
from tests.conftest import module_of


def test_diagnostics_walk_the_knowledge_layer_once(
    chassis: Any, vault: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for number in range(3):
        (vault / "wiki" / f"n{number}.md").write_text(f"# N{number}\n\nSee [[n0]].\n")
    (vault / "wiki" / "broken.md").write_text("# Broken\n\nSee [[missing]].\n")
    walks: list[int] = []
    original = pj._scan_notes

    def counted(layout: Any) -> Any:
        walks.append(1)
        return original(layout)

    monkeypatch.setattr(pj, "_scan_notes", counted)
    module = module_of(chassis, "projections")
    checks = module.diagnostics()
    assert len(walks) == 1, f"{len(walks)} walks"
    assert checks
    codes, findings = module.lint()
    assert findings and any(item["path"] == "wiki/broken.md" for item in findings), codes
