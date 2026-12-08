"""Spec 0042 N-11: a new note can say which of the agent's own notes it replaces."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from assay_wiki.modules.retrieval.module import _note_command
from tests.conftest import module_of, request_for


def retrieval(chassis: Any) -> Any:
    return module_of(chassis, "retrieval")


def gate(chassis: Any) -> Any:
    module_of(chassis, "scan").rescan()
    return module_of(chassis, "preflight").verdict()


def test_the_replaced_note_is_retired_and_only_the_new_one_is_found(
    chassis: Any, vault: Path
) -> None:
    module = retrieval(chassis)
    old = module.note("scout-1", "Release state", "Version 0.3 of the console is released.")
    new = module.note(
        "scout-1",
        "Release state",
        "Version 0.4 of the console is released.",
        supersedes=old.data["path"],
    )
    assert new.kind == "submitted" and new.codes == ("RETR_NOTED", "RETR_RETIRED")
    assert not (vault / old.data["path"]).exists()
    superseded = new.data["superseded"]
    assert superseded["path"] == old.data["path"]
    tombstone = vault / superseded["tombstone"]
    assert tombstone.is_file() and "0.3" in tombstone.read_text(encoding="utf-8")
    (record,) = (vault / "data" / "sources-retired").glob("src-*.json")
    assert new.data["path"] in json.loads(record.read_text(encoding="utf-8"))["reason"]
    hits = module.find("console released version").data["results"]
    assert [hit["path"] for hit in hits] == [new.data["path"]]
    assert gate(chassis).state == "no_work"


def test_a_note_that_is_not_the_agents_own_is_refused_and_nothing_is_written(
    chassis: Any, vault: Path
) -> None:
    module = retrieval(chassis)
    other = module.note("scout-2", "Port", "The console listens on 8123.")
    for target in (other.data["path"], "raw/notebook/scout-1/missing.md", "wiki/a.md", "../x.md"):
        refused = module.note("scout-1", "Port", "The console listens on 18123.", supersedes=target)
        assert refused.kind == "refused" and refused.codes == ("RETR_RETIRE_INVALID",), target
        assert refused.data["supersedes"] == target.strip()
    assert not (vault / "raw" / "notebook" / "scout-1").exists()
    assert (vault / other.data["path"]).is_file()


def test_a_full_notebook_can_still_replace_a_note(chassis: Any, monkeypatch: Any) -> None:
    monkeypatch.setattr(module_of(chassis, "scan"), "effective_max_files", lambda: 4)
    module = retrieval(chassis)
    first = module.note("scout-1", "One", "First note.")
    assert module.note("scout-2", "Two", "Second note.").kind == "submitted"
    assert module.note("scout-1", "Three", "Third note.").codes == ("RETR_NOTEBOOK_QUOTA",)
    replaced = module.note(
        "scout-1", "One", "First note, corrected.", supersedes=first.data["path"]
    )
    assert replaced.codes == ("RETR_NOTED", "RETR_RETIRED")


def test_an_edited_old_note_keeps_the_new_one_and_says_why_it_stayed(
    chassis: Any, vault: Path
) -> None:
    module = retrieval(chassis)
    old = module.note("scout-1", "Fact", "Something true.")
    (vault / old.data["path"]).write_text("Something else entirely.\n", encoding="utf-8")
    new = module.note("scout-1", "Fact", "Something truer.", supersedes=old.data["path"])
    assert new.kind == "submitted" and new.codes == ("RETR_NOTED", "RETR_RETIRE_INVALID")
    assert (vault / new.data["path"]).is_file() and (vault / old.data["path"]).is_file()
    assert new.data["superseded_error"] == "SOURCE_DRIFT"


def test_the_same_text_again_retires_nothing(chassis: Any, vault: Path) -> None:
    module = retrieval(chassis)
    old = module.note("scout-1", "Fact", "Something true.")
    other = module.note("scout-1", "Other", "Something else.")
    again = module.note("scout-1", "Fact", "Something true.", supersedes=other.data["path"])
    assert again.kind == "duplicate"
    assert (vault / other.data["path"]).is_file() and (vault / old.data["path"]).is_file()


def test_the_command_takes_supersedes(chassis: Any, vault: Path) -> None:
    module = retrieval(chassis)
    old = module.note("scout-1", "Port", "The console listens on 8123.")
    request = request_for(
        chassis,
        agent="scout-1",
        title="Port",
        body="The console listens on 18123.",
        file="",
        kind="note",
        supersedes=old.data["path"],
        as_json=True,
    )
    assert _note_command(request) == 0
    assert not (vault / old.data["path"]).exists()
