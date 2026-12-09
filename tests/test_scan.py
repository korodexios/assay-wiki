"""Spec 0005 acceptance: one deterministic pass, one fingerprint, zero writes."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from assay_wiki.domain.scan import ScanFinding, ScanReport, scan_capture_layer
from assay_wiki.domain.sources import SourceIdentity, file_hash_of
from assay_wiki.modules.scan.module import _scan_command, layout_fingerprint
from tests.conftest import module_of, request_for

STAMPS = {"kit": "0.2.1", "schema": "1", "protocol": "1", "policy": "1"}


def record(locator: str, body: str, *, source_id: str = "src-0000000000000001") -> SourceIdentity:
    """Build a source record for a locator holding *body*."""
    data = body.encode("utf-8")
    return SourceIdentity(
        source_id=source_id,
        body_hash=file_hash_of(data),
        file_hash=file_hash_of(data),
        locator=locator,
        captured_at="2026-01-01T00:00:00+00:00",
        stamps=STAMPS,
    )


def scan(layer: Path, records: tuple[SourceIdentity, ...] = (), **overrides: Any) -> ScanReport:
    """Run one scan with the default bounds, overridable per test."""
    return scan_capture_layer(
        layer_root=layer,
        records=records,
        max_files=overrides.get("max_files", 5000),
        max_bytes=overrides.get("max_bytes", 2097152),
        contract_fingerprint="contract-fixture",
        layout_fingerprint="layout-fixture",
        stamps=STAMPS,
    )


def layer_of(tmp_path: Path, files: dict[str, str | bytes]) -> Path:
    """Write a capture layer and return its root."""
    layer = tmp_path / "raw"
    layer.mkdir(parents=True, exist_ok=True)
    for name, payload in files.items():
        target = layer / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(payload, bytes):
            target.write_bytes(payload)
        else:
            target.write_text(payload, encoding="utf-8")
    return layer


def test_an_unchanged_layer_scans_clean_and_stays_put(tmp_path: Path) -> None:
    layer = layer_of(tmp_path, {"a.md": "one\n"})
    first = scan(layer, (record("a.md", "one\n"),))
    second = scan(layer, (record("a.md", "one\n"),))
    assert first.fingerprint == second.fingerprint
    assert first.changed is False
    assert first.codes() == ("SCAN_OK",)
    assert first.files_scanned == 1 and first.registered == 1


def test_any_byte_change_moves_the_fingerprint(tmp_path: Path) -> None:
    layer = layer_of(tmp_path, {"a.md": "one\n"})
    before = scan(layer).fingerprint
    (layer / "a.md").write_text("one!\n", encoding="utf-8")
    assert scan(layer).fingerprint != before


def test_the_fingerprint_covers_the_bundle_the_layout_and_the_stamps(tmp_path: Path) -> None:
    layer = layer_of(tmp_path, {"a.md": "one\n"})
    base = scan(layer)
    other = scan_capture_layer(
        layer_root=layer,
        records=(),
        max_files=5000,
        max_bytes=2097152,
        contract_fingerprint="other-contract",
        layout_fingerprint="layout-fixture",
        stamps=STAMPS,
    )
    assert base.fingerprint != other.fingerprint
    stamped = scan_capture_layer(
        layer_root=layer,
        records=(),
        max_files=5000,
        max_bytes=2097152,
        contract_fingerprint="contract-fixture",
        layout_fingerprint="layout-fixture",
        stamps={"kit": "9.9.9", "schema": "1", "protocol": "1", "policy": "1"},
    )
    assert stamped.fingerprint != base.fingerprint


def test_a_new_file_is_reported_as_new(tmp_path: Path) -> None:
    layer = layer_of(tmp_path, {"a.md": "one\n", "b.md": "two\n"})
    report = scan(layer, (record("a.md", "one\n"),))
    assert report.new_locators == ("b.md",)
    assert report.changed is True
    assert "SOURCE_NEW" in report.codes()


def test_an_edited_registered_file_is_drift(tmp_path: Path) -> None:
    layer = layer_of(tmp_path, {"a.md": "edited\n"})
    report = scan(layer, (record("a.md", "one\n"),))
    assert report.drifted_locators == ("a.md",)
    assert "SOURCE_DRIFT" in report.codes()


def test_a_vanished_file_is_reported_and_the_record_survives(tmp_path: Path) -> None:
    layer = layer_of(tmp_path, {})
    kept = record("a.md", "one\n")
    report = scan(layer, (kept,))
    assert report.vanished_locators == ("a.md",)
    assert report.registered == 1
    assert "SOURCE_MISSING" in report.codes()


def test_two_locators_with_one_body_are_reported_once(tmp_path: Path) -> None:
    layer = layer_of(tmp_path, {"a.md": "same\n", "nested/b.md": "same\n"})
    report = scan(layer)
    assert report.duplicates == (("a.md", "nested/b.md"),)
    assert [item for item in report.findings if item.code == "SOURCE_DUPLICATE"]


def test_hidden_and_cached_names_are_never_scanned(tmp_path: Path) -> None:
    layer = layer_of(tmp_path, {".gitkeep": "", "__pycache__/x.md": "junk\n", "a.md": "one\n"})
    report = scan(layer)
    assert report.files_scanned == 1


def test_a_non_text_file_is_ignored_not_guessed(tmp_path: Path) -> None:
    layer = layer_of(tmp_path, {"a.md": "one\n", "blob.bin": b"\xff\xfe"})
    report = scan(layer)
    assert report.ignored == (("blob.bin", "SCAN_FILE_IGNORED"),)
    assert "SCAN_FILE_IGNORED" in report.codes()
    assert report.files_scanned == 2


def test_too_many_files_holds_for_review_instead_of_erroring(tmp_path: Path) -> None:
    layer = layer_of(tmp_path, {f"n{i}.md": "x\n" for i in range(5)})
    report = scan(layer, max_files=3)
    assert "SCAN_SCOPE_EXCEEDED" in report.codes()
    assert report.files_scanned == 3
    assert report.changed is True


def test_an_oversize_file_is_not_opened(tmp_path: Path) -> None:
    layer = layer_of(tmp_path, {"big.md": "x" * 500})
    report = scan(layer, max_bytes=100)
    assert "SCAN_SCOPE_EXCEEDED" in report.codes()
    assert any(item.locator == "big.md" for item in report.findings)


def test_a_missing_layer_is_reported_not_invented(tmp_path: Path) -> None:
    report = scan(tmp_path / "nowhere")
    assert "SCAN_LAYER_MISSING" in report.codes()
    assert report.files_scanned == 0


def test_the_report_renders_as_json(tmp_path: Path) -> None:
    layer = layer_of(tmp_path, {"a.md": "one\n"})
    payload = scan(layer).as_dict()
    assert json.dumps(payload)
    assert payload["findings"][0]["code"] == "SOURCE_NEW"
    assert ScanFinding("SCAN_OK").as_dict() == {"code": "SCAN_OK", "locator": "", "detail": ""}


def test_the_scan_writes_nothing(tmp_path: Path) -> None:
    layer = layer_of(tmp_path, {"a.md": "one\n"})
    before = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*"))
    scan(layer)
    after = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*"))
    assert before == after


def test_the_layout_fingerprint_tracks_the_layout() -> None:
    from assay_wiki.domain.layout import LAYER_RAW, LAYER_REVIEW, LAYER_WIKI, VaultLayout

    def layout(root: Path, raw: str) -> VaultLayout:
        return VaultLayout(
            root=root,
            layer_folders={LAYER_RAW: raw, LAYER_REVIEW: "review", LAYER_WIKI: "wiki"},
            creation_roots=("wiki/inbox",),
            durable_dir="data",
            disposable_dir="var",
            contract_dir="contracts",
        )

    assert layout_fingerprint(None) != layout_fingerprint(layout(Path("/v"), "raw"))
    assert layout_fingerprint(layout(Path("/v"), "raw")) != layout_fingerprint(
        layout(Path("/v"), "capture")
    )
    assert layout_fingerprint(layout(Path("/v"), "raw")) == layout_fingerprint(
        layout(Path("/v"), "raw")
    )


def test_the_module_scans_at_boot_and_reports_it(chassis: Any, vault: Path) -> None:
    (vault / "raw" / "note.md").write_text("one\n", encoding="utf-8")
    module = module_of(chassis, "scan")
    assert module.report() is not None
    report = module.rescan()
    assert report is not None and report.new_locators == ("note.md",)
    checks = module.diagnostics()
    assert any(check.name == "source-new" for check in checks)
    assert module.health()["changed"] is True


def test_the_scan_command_reports_its_band(chassis: Any, vault: Path) -> None:
    (vault / "raw" / "note.md").write_text("one\n", encoding="utf-8")
    assert _scan_command(request_for(chassis)) == 0
    assert _scan_command(request_for(chassis, as_json=True)) == 0


def test_a_missing_capture_layer_blocks_the_scan(chassis: Any, vault: Path) -> None:
    import shutil

    shutil.rmtree(vault / "raw")
    module_of(chassis, "scan").rescan()
    assert _scan_command(request_for(chassis)) == 12
