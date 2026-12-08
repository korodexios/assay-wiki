"""Import rules: a bad contract is refused, odd files are named, plans and records read back."""

from __future__ import annotations

import contextlib
import dataclasses
import json
from pathlib import Path

import pytest

from assay_wiki.domain import importer as im
from assay_wiki.errors import ContractViolation
from tests.conftest import REPO_ROOT

SCHEMA = {
    "type": "object",
    "required": ["schema_version", "import_id"],
    "properties": {"schema_version": {"type": "string"}, "import_id": {"type": "string"}},
}


def rules() -> im.ImportRules:
    found = im.import_rules(REPO_ROOT / "contracts")
    assert found is not None
    return found


def contract(tmp_path: Path, text: str) -> Path:
    folder = tmp_path / "contracts"
    folder.mkdir(exist_ok=True)
    (folder / im.IMPORT_CONTRACT).write_text(text, encoding="utf-8")
    return folder


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        "[1, 2]",
        json.dumps({"note_extensions": []}),
        json.dumps({"note_extensions": [".md", 3]}) + "x",
        json.dumps({"note_extensions": [".md"], "collection_pattern": "(unclosed"}),
    ],
)
def test_a_malformed_import_contract_is_refused(tmp_path: Path, text: str) -> None:
    assert im.import_rules(contract(tmp_path, text)) is None


def test_a_missing_contract_is_refused(tmp_path: Path) -> None:
    assert im.import_rules(tmp_path) is None


def test_a_bare_contract_gets_the_documented_defaults(tmp_path: Path) -> None:
    found = im.import_rules(contract(tmp_path, json.dumps({"note_extensions": [".md", 7]})))
    assert found is not None
    assert found.note_extensions == (".md",)
    assert found.capture_prefix == "imports" and found.origin == "external"
    assert found.default_collection == "imported" and found.max_files == 0
    assert found.collection_pattern.fullmatch("notes") and not found.collection_pattern.fullmatch(
        "Notes"
    )


def test_every_left_out_file_is_named_with_its_reason(tmp_path: Path) -> None:
    folder = tmp_path / "corpus"
    (folder / "sub").mkdir(parents=True)
    (folder / "sub" / "a.md").write_text("# A\n", encoding="utf-8")
    (folder / ".hidden.md").write_text("# H\n", encoding="utf-8")
    (folder / "picture.png").write_bytes(b"\x89PNG")
    (folder / "script.py").write_text("print()\n", encoding="utf-8")
    (folder / ".obsidian").mkdir()
    (folder / ".obsidian" / "x.md").write_text("# X\n", encoding="utf-8")
    (folder / "big.md").write_bytes(b"x" * 40)
    with contextlib.suppress(OSError):
        (folder / "link.md").symlink_to(folder / "sub" / "a.md")
    small = dataclasses.replace(rules(), max_bytes=20)
    candidates, ignored = im.walk_candidates(folder, small)
    reasons = {item["path"]: item["reason"] for item in ignored}
    assert reasons[".hidden.md"] == "dot file"
    assert reasons["picture.png"] == "ignored by contract"
    assert reasons["script.py"] == "not a note"
    assert reasons[".obsidian/x.md"] in {"dot file", "ignored by contract"}
    if (folder / "link.md").is_symlink():
        assert reasons["link.md"] == "symlink"
    by_path = {item["path"]: item for item in candidates}
    assert by_path["sub/a.md"]["file_hash"] and by_path["sub/a.md"]["size"] == 4
    # Too large: named so the preview can say so, never read.
    assert by_path["big.md"] == {"path": "big.md", "size": 40, "file_hash": "", "body_hash": ""}


def test_a_plan_reads_back_and_an_odd_id_finds_nothing(tmp_path: Path) -> None:
    plan = {"plan_id": "a" * 64, "files": []}
    path = im.save_plan(tmp_path, rules(), plan)
    assert path is not None and path.parent == im.plan_folder_for(tmp_path, rules())
    assert im.load_plan(tmp_path, rules(), "a" * 64) == plan
    assert im.load_plan(tmp_path, rules(), "../../etc/passwd") is None
    assert im.load_plan(tmp_path, rules(), "b" * 64) is None
    path.write_text("[1]", encoding="utf-8")
    assert im.load_plan(tmp_path, rules(), "a" * 64) is None
    path.write_text("{broken", encoding="utf-8")
    assert im.load_plan(tmp_path, rules(), "a" * 64) is None
    nowhere = dataclasses.replace(rules(), plan_folder="")
    assert im.save_plan(tmp_path, nowhere, plan) is None
    assert im.load_plan(tmp_path, nowhere, "a" * 64) is None


def test_import_records_are_numbered_checked_and_read_back(tmp_path: Path) -> None:
    folder = tmp_path / "imports"
    assert im.load_imports(folder, SCHEMA) == () and im.broken_imports(folder, SCHEMA) == ()
    first = im.new_import(
        import_id="im-1",
        plan_id="p1",
        collection="notes",
        source_root="/x",
        files=[{"path": "a.md"}],
        sources=["s1"],
        actor="alex",
        stamps={"kit": "1"},
    )
    path = im.save_import(folder, first, SCHEMA)
    assert path.name == "0001-im-1.json"
    second = dict(first, import_id="im-2", plan_id="p2")
    assert im.save_import(folder, second, None).name == "0002-im-2.json"
    with pytest.raises(ContractViolation):
        im.save_import(folder, {"import_id": 5}, SCHEMA)
    (folder / "0003-bad.json").write_text("{not json", encoding="utf-8")
    (folder / "0004-list.json").write_text("[]", encoding="utf-8")
    (folder / "0005-wrong.json").write_text(json.dumps({"import_id": 1}), encoding="utf-8")
    records = im.load_imports(folder, SCHEMA)
    assert [item["import_id"] for item in records] == ["im-1", "im-2"]
    assert len(im.load_imports(folder, None)) == 3
    assert im.broken_imports(folder, SCHEMA) == (
        "0003-bad.json",
        "0004-list.json",
        "0005-wrong.json",
    )
    assert im.broken_imports(folder, None) == ()
    assert im.recorded_plan_ids(records) == ("p1", "p2")
    assert im.record_for_plan(records, "p2") == records[1]
    assert im.record_for_plan(records, "p9") is None
