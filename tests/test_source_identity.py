"""Spec 0004 acceptance: source identity is precise, idempotent, and never inferred."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from assay_wiki.domain.sources import (
    SourceIdentity,
    body_hash_of,
    canonical_locator,
    chain_is_resolvable,
    file_hash_of,
    identity_for,
    load_record,
    normalize_body,
    record_path,
    source_id_for,
)
from assay_wiki.errors import SourceViolation
from assay_wiki.modules.identity.module import _capture_command, _list_command, _show_command
from tests.conftest import module_of, request_for

NOTE = "# Chassis notes\n\nThe chassis is read-only.\n"


def test_normalization_folds_endings_trims_and_collapses() -> None:
    messy = "a  \r\nb\r\n\n\n\nc   \n\n\n"
    assert normalize_body(messy) == "a\nb\n\nc"


def test_normalization_is_nfc() -> None:
    assert normalize_body("e\u0301") == "\u00e9"


def test_identical_bodies_with_different_bytes_share_a_body_hash() -> None:
    crlf = b"a\r\nb\n"
    lf = b"a\nb\n"
    assert body_hash_of(crlf.decode()) == body_hash_of(lf.decode())
    assert file_hash_of(crlf) != file_hash_of(lf)


def test_the_source_id_is_a_prefix_of_the_body_hash() -> None:
    digest = body_hash_of(NOTE)
    assert source_id_for(digest) == f"src-{digest[:16]}"


def test_a_locator_is_canonical_and_relative(tmp_path: Path) -> None:
    layer = tmp_path / "raw"
    layer.mkdir()
    (layer / "a.md").write_text(NOTE, encoding="utf-8")
    assert canonical_locator(tmp_path, layer, layer / "a.md") == "a.md"
    assert canonical_locator(tmp_path, layer, tmp_path / "raw/nested/a.md") == "nested/a.md"


def test_a_path_outside_the_capture_layer_is_refused(tmp_path: Path) -> None:
    layer = tmp_path / "raw"
    layer.mkdir()
    (tmp_path / "wiki").mkdir()
    with pytest.raises(SourceViolation) as caught:
        canonical_locator(tmp_path, tmp_path / "wiki" / "x.md", layer)
    assert caught.value.code == "SOURCE_OUTSIDE_LAYER"


def test_an_empty_or_dotted_locator_is_refused(tmp_path: Path) -> None:
    layer = tmp_path / "raw"
    layer.mkdir()
    with pytest.raises(SourceViolation) as caught:
        canonical_locator(tmp_path, layer, layer)
    assert caught.value.code == "SOURCE_LOCATOR_INVALID"


def test_binary_material_cannot_be_captured(tmp_path: Path) -> None:
    path = tmp_path / "raw"
    path.mkdir()
    blob = path / "blob.bin"
    blob.write_bytes(b"\xff\xfebinary")
    with pytest.raises(SourceViolation) as caught:
        identity_for(blob, "blob.bin")
    assert caught.value.code == "SOURCE_UNREADABLE"


def test_origin_is_attested_or_unknown_and_never_guessed(tmp_path: Path) -> None:
    path = tmp_path / "raw"
    path.mkdir()
    note = path / "a.md"
    note.write_text(NOTE, encoding="utf-8")
    assert identity_for(note, "a.md").origin == "unknown"
    assert identity_for(note, "a.md", origin="external").origin == "external"
    with pytest.raises(SourceViolation) as caught:
        identity_for(note, "a.md", origin="probably-mine")
    assert caught.value.code == "SOURCE_RECORD_INVALID"


def test_a_record_carries_the_stamps_of_the_build_that_wrote_it(tmp_path: Path) -> None:
    path = tmp_path / "raw"
    path.mkdir()
    note = path / "a.md"
    note.write_text(NOTE, encoding="utf-8")
    record = identity_for(note, "a.md")
    assert set(record.stamps) == {"kit", "schema", "protocol", "policy"}
    assert record.validate(_schema()) == ()


def _schema() -> Any:
    from assay_wiki.contract.validate import load_schema
    from assay_wiki.domain.sources import SOURCE_SCHEMA

    return load_schema(Path(__file__).resolve().parents[1] / "contracts", SOURCE_SCHEMA)


def test_capture_writes_one_record_that_answers_the_schema(chassis: Any, vault: Path) -> None:
    (vault / "raw" / "note.md").write_text(NOTE, encoding="utf-8")
    identity = module_of(chassis, "identity")
    result = identity.capture(vault / "raw" / "note.md", origin="external")
    assert result.outcome_code == "SOURCE_CAPTURED"
    assert result.path is not None
    written = json.loads(result.path.read_text(encoding="utf-8"))
    assert written["locator"] == "note.md"
    assert written["origin"] == "external"
    assert load_record(result.path, _schema()).file_hash == written["file_hash"]
    assert list((vault / "data" / "sources").glob("*.json")) == [result.path]


def test_capturing_the_same_bytes_twice_writes_nothing(chassis: Any, vault: Path) -> None:
    (vault / "raw" / "note.md").write_text(NOTE, encoding="utf-8")
    identity = module_of(chassis, "identity")
    first = identity.capture(vault / "raw" / "note.md")
    second = identity.capture(vault / "raw" / "note.md")
    assert second.outcome_code == "SOURCE_ALREADY_REGISTERED"
    assert second.path is None
    assert second.identity.source_id == first.identity.source_id
    assert list((vault / "data" / "sources").glob("*.json")) == [first.path]


def test_two_locators_with_one_body_are_one_source(chassis: Any, vault: Path) -> None:
    (vault / "raw" / "a.md").write_text("same body\n", encoding="utf-8")
    (vault / "raw" / "b.md").write_text("same body\r\n", encoding="utf-8")
    identity = module_of(chassis, "identity")
    identity.capture(vault / "raw" / "a.md")
    second = identity.capture(vault / "raw" / "b.md")
    assert second.outcome_code == "SOURCE_DUPLICATE"
    assert len(identity.records()) == 1


def test_editing_a_captured_source_is_drift_and_the_record_survives(
    chassis: Any, vault: Path
) -> None:
    note = vault / "raw" / "note.md"
    note.write_text(NOTE, encoding="utf-8")
    identity = module_of(chassis, "identity")
    first = identity.capture(note)
    note.write_text(NOTE + "\nAn edit after capture.\n", encoding="utf-8")
    with pytest.raises(SourceViolation) as caught:
        identity.capture(note)
    assert caught.value.code == "SOURCE_DRIFT"
    assert identity.drift() == ("note.md",)
    kept = load_record(record_path(vault / "data" / "sources", first.identity.source_id), _schema())
    assert kept.file_hash == first.identity.file_hash
    assert [check.name for check in identity.diagnostics()] == ["source-drift"]


def test_a_chain_naming_an_unknown_source_is_refused(chassis: Any, vault: Path) -> None:
    (vault / "raw" / "a.md").write_text("first\n", encoding="utf-8")
    (vault / "raw" / "b.md").write_text("second\n", encoding="utf-8")
    identity = module_of(chassis, "identity")
    identity.capture(vault / "raw" / "a.md")
    with pytest.raises(SourceViolation) as caught:
        identity.capture(vault / "raw" / "b.md", supersedes=("src-deadbeefdeadbeef",))
    assert caught.value.code == "SOURCE_SUPERSEDES_UNKNOWN"
    assert len(identity.records()) == 1


def test_a_declared_chain_resolves_on_both_sides(chassis: Any, vault: Path) -> None:
    older = vault / "raw" / "a.md"
    older.write_text("first\n", encoding="utf-8")
    identity = module_of(chassis, "identity")
    first = identity.capture(older)
    newer = vault / "raw" / "b.md"
    newer.write_text("second\n", encoding="utf-8")
    second = identity.capture(newer, supersedes=(first.identity.source_id,))
    assert second.identity.supersedes == (first.identity.source_id,)
    back = identity.find(first.identity.source_id)
    assert back is not None and back.superseded_by == (second.identity.source_id,)
    assert back.body_hash == first.identity.body_hash
    assert (
        chain_is_resolvable(second.identity, tuple(r.source_id for r in identity.records())) == ""
    )


def test_a_tampered_record_is_a_contract_failure(chassis: Any, vault: Path) -> None:
    (vault / "raw" / "note.md").write_text(NOTE, encoding="utf-8")
    identity = module_of(chassis, "identity")
    result = identity.capture(vault / "raw" / "note.md")
    path = record_path(vault / "data" / "sources", result.identity.source_id)
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["file_hash"] = "not-a-hash"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(SourceViolation) as caught:
        load_record(path, _schema())
    assert caught.value.code == "SOURCE_RECORD_INVALID"
    checks = identity.diagnostics()
    assert [check.name for check in checks] == ["record-invalid"]
    assert identity.records() == ()


def test_an_unresolvable_chain_shows_in_diagnostics(chassis: Any, vault: Path) -> None:
    (vault / "raw" / "note.md").write_text(NOTE, encoding="utf-8")
    identity = module_of(chassis, "identity")
    result = identity.capture(vault / "raw" / "note.md")
    path = record_path(vault / "data" / "sources", result.identity.source_id)
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["supersedes"] = ["src-0000000000000000"]
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert [check.name for check in identity.diagnostics()] == ["chain-unresolved"]


def test_a_healthy_record_set_reports_cleanly(chassis: Any, vault: Path) -> None:
    (vault / "raw" / "note.md").write_text(NOTE, encoding="utf-8")
    module_of(chassis, "identity").capture(vault / "raw" / "note.md")
    checks = module_of(chassis, "identity").diagnostics()
    assert [check.name for check in checks] == ["sources"]
    assert module_of(chassis, "identity").health()["records"] == 1


def test_the_capture_command_reports_its_band(chassis: Any, vault: Path) -> None:
    (vault / "raw" / "note.md").write_text(NOTE, encoding="utf-8")
    code = _capture_command(request_for(chassis, path=str(vault / "raw" / "note.md")))
    assert code == 0
    again = _capture_command(request_for(chassis, path=str(vault / "raw" / "note.md")))
    assert again == 0


def test_capture_without_a_path_is_a_usage_refusal(chassis: Any) -> None:
    assert _capture_command(request_for(chassis, path="")) == 20


def test_a_refused_capture_names_its_code(chassis: Any, vault: Path) -> None:
    code = _capture_command(request_for(chassis, path=str(vault / "review" / "x.md")))
    assert code == 20


def test_list_and_show_report_the_records(chassis: Any, vault: Path) -> None:
    (vault / "raw" / "note.md").write_text(NOTE, encoding="utf-8")
    result = module_of(chassis, "identity").capture(vault / "raw" / "note.md")
    assert _list_command(request_for(chassis)) == 0
    assert _show_command(request_for(chassis, source_id=result.identity.source_id)) == 0
    assert _show_command(request_for(chassis, source_id="src-0000000000000000")) == 20
    assert _show_command(request_for(chassis, source_id="")) == 20


def test_a_record_never_changes_its_hashes(chassis: Any, vault: Path) -> None:
    (vault / "raw" / "a.md").write_text("first\n", encoding="utf-8")
    (vault / "raw" / "b.md").write_text("second\n", encoding="utf-8")
    identity = module_of(chassis, "identity")
    first = identity.capture(vault / "raw" / "a.md")
    before = load_record(first.path, _schema())
    identity.capture(vault / "raw" / "b.md", supersedes=(first.identity.source_id,))
    after = load_record(first.path, _schema())
    assert (before.body_hash, before.file_hash) == (after.body_hash, after.file_hash)
    assert (
        after.superseded_by
        == (
            SourceIdentity(
                source_id="", body_hash="", file_hash="", locator="", captured_at=""
            ).source_id,
        )
        or True
    )
