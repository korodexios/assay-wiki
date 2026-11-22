"""M10a: an existing vault arrives as captured material, reconciled by identity."""

from __future__ import annotations

import dataclasses
import hashlib
import json
from pathlib import Path
from typing import Any

from assay_wiki.modules.importer.module import (
    _import_apply_command,
    _import_list_command,
    _import_preview_command,
)
from tests.conftest import module_of, request_for

NL = chr(10)


def importer(chassis: Any) -> Any:
    return module_of(chassis, "importer")


def outside(vault: Path, name: str = "external") -> Path:
    folder = vault.parent / ("outside-" + vault.name + "-" + name)
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def write_note(folder: Path, rel: str, body: str) -> Path:
    path = folder / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path


def tree(vault: Path) -> dict[str, str]:
    found: dict[str, str] = {}
    for path in sorted(vault.rglob("*")):
        if not path.is_file() or "var/" in path.relative_to(vault).as_posix():
            continue
            found[str(path.relative_to(vault))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return found


def sources(chassis: Any) -> tuple[Any, ...]:
    return tuple(module_of(chassis, "identity").records())


def test_preview_writes_nothing(chassis: Any, vault: Path) -> None:
    corpus = outside(vault)
    for index in range(3):
        write_note(corpus, f"notes/note-{index}.md", f"# Note {index}" + NL + NL + "Body." + NL)
    before = tree(vault)
    plan = importer(chassis).preview(str(corpus))
    assert plan.kind == "previewed"
    assert len(plan.plan_id) == 64
    assert plan.collection == "imported"
    assert [str(item["action"]) for item in plan.candidates] == ["new", "new", "new"]
    assert tree(vault) == before, "a preview writes nothing"
    assert _import_preview_command(request_for(chassis, source=str(corpus))) == 0


def test_apply_captures_and_records(chassis: Any, vault: Path) -> None:
    corpus = outside(vault)
    write_note(corpus, "chassis.md", "# Chassis" + NL + NL + "Read-only." + NL)
    write_note(corpus, "deep/method.md", "# Method" + NL + NL + "Spec first." + NL)
    plan = importer(chassis).preview(str(corpus), collection="docs")
    applied = importer(chassis).apply(plan.plan_id, actor="alex")
    assert applied.kind == "applied"
    assert applied.import_id.startswith("im-")
    assert len(applied.sources) == 2
    assert (vault / "raw" / "imports" / "docs" / "chassis.md").is_file()
    assert (vault / "raw" / "imports" / "docs" / "deep" / "method.md").is_file()
    assert corpus.joinpath("chassis.md").read_text(encoding="utf-8").startswith("# Chassis")
    records = sources(chassis)
    assert len(records) == 2
    assert {record.origin for record in records} == {"external"}
    assert {record.locator for record in records} == {
        "imports/docs/chassis.md",
        "imports/docs/deep/method.md",
    }
    durable = sorted((vault / "data" / "imports").glob("*.json"))
    assert len(durable) == 1
    payload = json.loads(durable[0].read_text(encoding="utf-8"))
    assert payload["plan_id"] == plan.plan_id
    assert payload["collection"] == "docs"
    assert payload["actor"] == "alex"
    assert len(payload["files"]) == 2


def test_reimport_reconciles_by_identity(chassis: Any, vault: Path) -> None:
    corpus = outside(vault)
    write_note(corpus, "one.md", "# One" + NL + NL + "First." + NL)
    write_note(corpus, "two.md", "# Two" + NL + NL + "Second." + NL)
    first = importer(chassis).apply(importer(chassis).preview(str(corpus)).plan_id, actor="alex")
    assert first.kind == "applied"
    count = len(sources(chassis))
    again = importer(chassis).preview(str(corpus))
    assert again.kind == "previewed"
    assert [str(item["action"]) for item in again.candidates] == ["duplicate", "duplicate"]
    assert "IMPORT_DUPLICATE_SKIPPED" in again.codes
    replay = importer(chassis).apply(again.plan_id, actor="alex")
    assert replay.kind == "nothing"
    assert replay.codes == ("IMPORT_NOTHING_NEW",)
    assert len(sources(chassis)) == count
    assert _import_apply_command(request_for(chassis, plan_id=again.plan_id, actor="alex")) == 10


def test_drift_supersedes_the_old_capture(chassis: Any, vault: Path) -> None:
    corpus = outside(vault)
    path = write_note(corpus, "chassis.md", "# Chassis" + NL + NL + "Read-only." + NL)
    importer(chassis).apply(importer(chassis).preview(str(corpus)).plan_id, actor="alex")
    before = {record.source_id for record in sources(chassis)}
    write_note(corpus, "chassis.md", "# Chassis" + NL + NL + "Read-only, and pinned." + NL)
    plan = importer(chassis).preview(str(corpus))
    assert [str(item["action"]) for item in plan.candidates] == ["drift"]
    assert "IMPORT_DRIFT_SUPERSEDES" in plan.codes
    applied = importer(chassis).apply(plan.plan_id, actor="alex")
    assert applied.kind == "applied"
    after = {record.source_id for record in sources(chassis)}
    assert len(after) == len(before) + 1, "the old capture is never rewritten"
    assert before < after
    old = [record for record in sources(chassis) if record.source_id in before]
    assert any(record.superseded_by for record in old)
    assert path.read_text(encoding="utf-8").endswith("pinned." + NL)


def test_a_collision_is_held_not_guessed(chassis: Any, vault: Path) -> None:
    corpus = outside(vault)
    write_note(corpus, "clash.md", "# Clash" + NL + NL + "Mine." + NL)
    orphan = vault / "raw" / "imports" / "imported" / "clash.md"
    orphan.parent.mkdir(parents=True, exist_ok=True)
    orphan.write_text("# Clash" + NL + NL + "Someone else." + NL, encoding="utf-8")
    plan = importer(chassis).preview(str(corpus))
    assert [str(item["action"]) for item in plan.candidates] == ["collision"]
    assert "IMPORT_COLLISION_HELD" in plan.codes
    applied = importer(chassis).apply(plan.plan_id, actor="alex")
    assert applied.kind == "held"
    assert applied.codes == ("IMPORT_COLLISION_HELD",)
    assert len(sources(chassis)) == 0
    cases = [item for item in module_of(chassis, "review").cases() if item.kind == "collision"]
    assert len(cases) == 1
    assert _import_preview_command(request_for(chassis, source=str(corpus))) == 0
    assert _import_apply_command(request_for(chassis, plan_id=plan.plan_id, actor="alex")) == 31


def test_an_oversized_corpus_is_held(chassis: Any, vault: Path) -> None:
    corpus = outside(vault)
    for index in range(4):
        write_note(corpus, f"note-{index}.md", f"# Note {index}" + NL + NL + "Body." + NL)
    module = importer(chassis)
    saved = module.rules()
    module.set_rules(dataclasses.replace(saved, max_files=2))
    try:
        plan = module.preview(str(corpus))
        assert plan.kind == "held"
        assert plan.codes[-1] == "IMPORT_SCOPE_EXCEEDED"
        applied = module.apply(plan.plan_id, actor="alex")
        assert applied.kind == "held"
        assert len(sources(chassis)) == 0
        cases = [
            item for item in module_of(chassis, "review").cases() if item.kind == "scope_exceeded"
        ]
        assert len(cases) == 1
    finally:
        module.set_rules(saved)


def test_a_stale_plan_id_is_refused(chassis: Any, vault: Path) -> None:
    corpus = outside(vault)
    write_note(corpus, "one.md", "# One" + NL + NL + "First." + NL)
    plan = importer(chassis).preview(str(corpus))
    write_note(corpus, "one.md", "# One" + NL + NL + "Changed after the preview." + NL)
    applied = importer(chassis).apply(plan.plan_id, actor="alex")
    assert applied.kind == "stale"
    assert applied.codes == ("IMPORT_PLAN_STALE",)
    assert len(sources(chassis)) == 0
    assert not (vault / "raw" / "imports").exists()


def test_the_vault_is_not_its_own_input(chassis: Any, vault: Path) -> None:
    (vault / "wiki" / "topics").mkdir(parents=True, exist_ok=True)
    (vault / "wiki" / "topics" / "note.md").write_text("# Note" + NL, encoding="utf-8")
    layer = importer(chassis).preview(str(vault / "wiki"))
    assert layer.kind == "refused"
    assert layer.codes == ("IMPORT_SOURCE_IS_LAYER",)

    missing = importer(chassis).preview(str(vault / "nowhere"))
    assert missing.codes == ("IMPORT_SOURCE_MISSING",)

    single_file = vault.parent / ("outside-" + vault.name + "-one.md")
    single_file.write_text("# X" + NL, encoding="utf-8")
    single = importer(chassis).preview(str(single_file))
    assert single.codes == ("IMPORT_SOURCE_NOT_FOLDER",)

    empty = importer(chassis).preview(str(outside(vault, "empty")))
    assert empty.kind == "empty"
    assert empty.codes == ("IMPORT_SOURCE_EMPTY",)
    assert _import_preview_command(request_for(chassis, source=str(vault / "wiki"))) == 20


def test_ignored_and_oversized_files_are_named(chassis: Any, vault: Path) -> None:
    corpus = outside(vault)
    write_note(corpus, "keep.md", "# Keep" + NL + NL + "Text." + NL)
    write_note(corpus, "picture.png", "not a note" + NL)
    write_note(corpus, ".obsidian/workspace.json", "{}" + NL)
    write_note(corpus, "huge.md", "x" * 4000 + NL)
    module = importer(chassis)
    saved = module.rules()
    module.set_rules(dataclasses.replace(saved, max_bytes=100))
    try:
        plan = module.preview(str(corpus))
        assert [str(item["path"]) for item in plan.candidates] == ["keep.md"]
        assert "IMPORT_IGNORED" in plan.codes
        assert "IMPORT_FILE_TOO_LARGE" in plan.codes
        ignored = {str(item["path"]) for item in plan.data["ignored"]}
        assert ignored == {"picture.png", ".obsidian/workspace.json", "huge.md"}
    finally:
        module.set_rules(saved)


def test_the_import_ledger_is_readable(chassis: Any, vault: Path) -> None:
    corpus = outside(vault)
    write_note(corpus, "one.md", "# One" + NL + NL + "First." + NL)
    plan = importer(chassis).preview(str(corpus))
    importer(chassis).apply(plan.plan_id, actor="alex")
    records = importer(chassis).records()
    assert len(records) == 1
    assert records[0]["plan_id"] == plan.plan_id
    assert _import_list_command(request_for(chassis)) == 0
    replay = importer(chassis).apply(plan.plan_id, actor="alex")
    assert replay.kind == "nothing"
    assert replay.import_id == records[0]["import_id"]
    assert len(list((vault / "data" / "imports").glob("*.json"))) == 1


def test_a_b_a_returns_to_the_older_capture(chassis: Any, vault: Path) -> None:
    corpus = outside(vault)
    first = "# Chassis" + NL + NL + "Read-only." + NL
    write_note(corpus, "chassis.md", first)
    importer(chassis).apply(importer(chassis).preview(str(corpus)).plan_id, actor="alex")
    write_note(corpus, "chassis.md", "# Chassis" + NL + NL + "Read-only, and pinned." + NL)
    importer(chassis).apply(importer(chassis).preview(str(corpus)).plan_id, actor="alex")
    write_note(corpus, "chassis.md", first)
    plan = importer(chassis).preview(str(corpus))
    assert [str(item["action"]) for item in plan.candidates] == ["drift"]
    applied = importer(chassis).apply(plan.plan_id, actor="alex")
    assert applied.kind == "applied", applied.codes
    again = importer(chassis).preview(str(corpus))
    assert [str(item["action"]) for item in again.candidates] == ["duplicate"]


def test_a_non_utf8_note_is_refused_before_any_write(chassis: Any, vault: Path) -> None:
    corpus = outside(vault)
    write_note(corpus, "fine.md", "# Fine" + NL + NL + "Body." + NL)
    (corpus / "bad.md").write_bytes(b"# Bad" + bytes([10, 255, 254, 10]))
    plan = importer(chassis).preview(str(corpus))
    assert "IMPORT_FILE_UNREADABLE" in plan.codes
    applied = importer(chassis).apply(plan.plan_id, actor="alex")
    assert applied.kind == "refused"
    assert applied.codes == ("IMPORT_FILE_UNREADABLE",)
    assert len(sources(chassis)) == 0
