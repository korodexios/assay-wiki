"""Spec 0001 — the layer contract: classification, findings, and idempotent init."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from assay_wiki.domain.layout import (
    LAYERS,
    ROLE_CONTRACT,
    ROLE_DISPOSABLE,
    ROLE_DURABLE,
    ROLE_INFRASTRUCTURE,
    ROLE_LAYER,
    ROLE_OUTSIDE,
    ROLE_UNCLASSIFIED,
    VaultLayout,
    normalize_layer_name,
)
from assay_wiki.errors import LayoutViolation


def layout_for(root: Path, **overrides: object) -> VaultLayout:
    """Build a layout for tests, with the defaults the project ships."""
    values: dict[str, object] = {
        "root": root,
        "layer_folders": {"raw": "raw", "review": "review", "wiki": "wiki"},
        "creation_roots": ["wiki/inbox"],
        "durable_dir": "data",
        "disposable_dir": "var",
        "contract_dir": "contracts",
    }
    values.update(overrides)
    return VaultLayout(**values)  # type: ignore[arg-type]


def test_a_fresh_vault_classifies_every_role(vault: Path) -> None:
    layout = layout_for(vault)
    assert layout.findings() == ()
    assert layout.classify(vault / "raw" / "note.md").layer == "raw"
    assert layout.classify(vault / "raw" / "note.md").role == ROLE_LAYER
    assert layout.classify(vault / "wiki" / "topic" / "page.md").layer == "wiki"
    assert layout.classify(vault / "data" / "ledger.jsonl").role == ROLE_DURABLE
    assert layout.classify(vault / "var" / "staging").role == ROLE_DISPOSABLE
    assert layout.classify(vault / "contracts" / "kit.json").role == ROLE_CONTRACT
    assert layout.classify(vault / "src" / "assay_wiki").role == ROLE_INFRASTRUCTURE
    stray = layout.classify(vault / "scratch" / "thing.md")
    assert stray.role == ROLE_UNCLASSIFIED and stray.code == "PATH_UNCLASSIFIED"
    outside = layout.classify(vault.parent / "elsewhere.md")
    assert outside.role == ROLE_OUTSIDE and outside.code == "PATH_OUTSIDE_VAULT"
    assert not outside.inside_vault


def test_the_vault_root_itself_is_classified(vault: Path) -> None:
    assert layout_for(vault).classify(vault).role == "vault_root"


def test_relative_paths_resolve_against_the_root(vault: Path) -> None:
    layout = layout_for(vault)
    assert layout.relative(Path("raw/note.md")) == "raw/note.md"
    assert layout.relative(vault.parent / "outside.md") == ""


def test_missing_roots_are_reported_and_created_once(vault: Path) -> None:
    empty = vault.parent / "empty"
    empty.mkdir()
    layout = layout_for(empty)
    assert layout.missing_layers() == LAYERS
    created = layout.ensure_layers()
    assert created == LAYERS
    assert layout.ensure_layers() == ()
    assert layout.missing_layers() == ()


def test_a_layer_root_that_is_a_file_is_an_error(vault: Path) -> None:
    shutil.rmtree(vault / "review")
    (vault / "review").write_text("not a folder", encoding="utf-8")
    codes = {finding.code for finding in layout_for(vault).findings()}
    assert "LAYER_ROOT_IS_FILE" in codes


def test_nested_layer_roots_are_an_error(vault: Path) -> None:
    layout = layout_for(vault, layer_folders={"raw": "raw", "review": "raw/review", "wiki": "wiki"})
    findings = [finding for finding in layout.findings() if finding.code == "LAYER_NESTED"]
    assert findings and set(findings[0].paths) == {"raw", "raw/review"}


def test_an_unusable_layer_name_is_an_error(vault: Path) -> None:
    layout = layout_for(
        vault, layer_folders={"raw": "../elsewhere", "review": "review", "wiki": "wiki"}
    )
    assert any(finding.code == "LAYER_NAME_INVALID" for finding in layout.findings())


def test_creation_roots_must_live_in_the_knowledge_layer(vault: Path) -> None:
    layout = layout_for(vault, creation_roots=["raw/inbox"])
    findings = [
        finding for finding in layout.findings() if finding.code == "CREATION_ROOT_OUTSIDE_WIKI"
    ]
    assert findings and findings[0].paths == ("raw/inbox",)


def test_durable_and_disposable_roles_must_not_collide(vault: Path) -> None:
    layout = layout_for(vault, durable_dir="state", disposable_dir="state")
    assert any(finding.code == "ROLE_DIRS_COLLIDE" for finding in layout.findings())
    nested = layout_for(vault, durable_dir="state", disposable_dir="state/cache")
    assert any(finding.code == "ROLE_DIRS_COLLIDE" for finding in nested.findings())


def test_an_unknown_layer_name_is_a_contract_error(vault: Path) -> None:
    layout = layout_for(vault)
    with pytest.raises(LayoutViolation):
        layout.layer_folder("archive")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("raw", "raw"),
        ("wiki/inbox", "wiki/inbox"),
        ("  wiki//inbox  ", "wiki/inbox"),
        ("wiki\\inbox", "wiki/inbox"),
        ("/absolute", ""),
        ("../escape", ""),
        ("", ""),
        ("~/home", ""),
    ],
)
def test_layer_names_are_normalized_or_refused(value: str, expected: str) -> None:
    assert normalize_layer_name(value) == expected


def test_layout_reports_itself(vault: Path) -> None:
    payload = layout_for(vault).as_dict()
    assert payload["root"] == str(vault)
    assert set(payload["layers"]) == set(LAYERS)
    assert payload["purposes"]["raw"]
