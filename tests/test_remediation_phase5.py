"""Phase 5 of REMEDIATION_PLAN.md: configuration, layout validation, module hygiene."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tests.conftest import module_of


def test_every_module_has_a_state_and_the_chassis_has_a_repr(chassis: Any) -> None:
    """A2-06/A-10: each module goes through the base class, so `repr(chassis)` works."""
    for record in chassis.registry.all() if hasattr(chassis.registry, "all") else ():
        assert record.module.state is not None
    assert "raised in repr" not in repr(chassis)
    assert module_of(chassis, "policy").state is not None


def test_layer_names_reject_absolute_drive_and_dot_paths() -> None:
    """A2-05/A-08: a folder name is a plain relative path, never a drive, stream or dot."""
    from assay_wiki.domain.layout import normalize_layer_name

    for bad in ("C:/Windows", "C:foo", "//server/share", ".", "./", "a/./b", "raw:stream", "CON"):
        assert normalize_layer_name(bad) == "", bad
    assert normalize_layer_name("raw/") == "raw"
    assert normalize_layer_name("wiki" + chr(92) + "topics") == "wiki/topics"


def test_state_and_contract_folders_may_not_sit_inside_a_layer() -> None:
    """A2-05: durable records in the capture layer would be scanned as captures."""
    from assay_wiki.domain.layout import VaultLayout

    layout = VaultLayout(
        root=Path("."),
        layer_folders={"raw": "raw", "review": "review", "wiki": "wiki"},
        creation_roots=("wiki/inbox",),
        durable_dir="raw/state",
        disposable_dir="var",
        contract_dir="../outside",
    )
    codes = {item.code for item in layout.findings()}
    assert "ROLE_DIRS_COLLIDE" in codes or "LAYER_NESTED" in codes or "LAYER_NAME_INVALID" in codes
    assert layout.findings(), "an unusable durable or contract folder must be reported"


def test_forbidden_prefixes_match_case_insensitively(
    chassis: Any, vault: Path, monkeypatch: Any
) -> None:
    """A-07: `wiki/SECRET/x.md` is the same forbidden place as `wiki/secret/x.md`."""
    txn = module_of(chassis, "txn")
    monkeypatch.setattr(txn, "_forbidden", ("wiki/secret/",))
    assert txn._target_allowed("wiki/secret/x.md", "wiki") is False
    assert txn._target_allowed("wiki/SECRET/x.md", "wiki") is False
    assert txn._target_allowed("wiki/inbox/x.md", "wiki") is True


def test_scan_never_widens_the_published_file_limit(chassis: Any) -> None:
    """A2-11: config may tighten the published max_files, never raise it."""
    scan = module_of(chassis, "scan")
    published = module_of(chassis, "policy").view().limits["max_files"]
    assert 0 < scan.effective_max_files() <= published


def test_a_stamp_mismatch_stops_the_work(chassis: Any) -> None:
    """A2-10: kit.json disagreeing with the code is a bundle failure, not a footnote."""
    selfcheck = module_of(chassis, "selfcheck")
    first = selfcheck.verify()
    assert first is not None and first.ok
    report = selfcheck.verify(extra_stamp_problems=("kit: code 0.1.0, kit.json 9",))
    assert report is not None and not report.ok
    assert any(item.kind == "stamp" for item in report.drifted)
    restored = selfcheck.verify()
    assert restored is not None and restored.ok


def test_move_paths_are_plain_visible_markdown_names() -> None:
    """B2-06: no hidden or empty segments, no tombstones, no reserved names, `.md` only."""
    from assay_wiki.domain.knowledge import DEFAULT_RULES, path_is_safe

    rules = dict(DEFAULT_RULES)
    assert path_is_safe("wiki/topics/ok.md", rules)
    for bad in (
        "wiki/x.txt",
        "wiki//x.md",
        "wiki/./y.md",
        "wiki/topics/CON.md",
        "wiki/topics/dot..md",
    ):
        assert not path_is_safe(bad, rules), bad
