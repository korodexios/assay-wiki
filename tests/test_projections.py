"""Spec 0015 acceptance: rebuildable projections, the activity log, and the lint."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from assay_wiki.contract.validate import load_schema
from assay_wiki.modules.projections.module import (
    _index_command,
    _lint_command,
    _status_command,
)
from tests.conftest import REPO_ROOT, module_of, request_for

SCHEMA_DIR = REPO_ROOT / "contracts"


def projections(chassis: Any) -> Any:
    """Return the projections module."""
    return module_of(chassis, "projections")


def applied(chassis: Any, vault: Path) -> dict[str, Any]:
    """Drive the spine to an applied decision and return the chain."""
    from tests.test_transactions import approved

    chain: dict[str, Any] = approved(chassis, vault)
    result = module_of(chassis, "txn").apply_decision(chain["decision"].decision_id)
    assert result.kind == "applied", result.codes
    chain["apply"] = result
    return chain


def folder(vault: Path) -> Path:
    """Return the projection folder."""
    return vault / "data" / "projections"


def activity(vault: Path) -> Path:
    """Return the activity log path."""
    return vault / "data" / "activity" / "activity.log"


def projection_files(vault: Path) -> list[str]:
    """Return the projection file names that exist."""
    if not folder(vault).is_dir():
        return []
    return sorted(path.name for path in folder(vault).glob("*"))


def test_rebuild_writes_every_projection(chassis: Any, vault: Path) -> None:
    chain = applied(chassis, vault)
    result = projections(chassis).rebuild()
    assert result.kind == "rebuilt", result.codes
    assert projection_files(vault) == ["catalog.json", "counts.json", "index.md", "review.md"]
    assert activity(vault).is_file()
    catalog = json.loads((folder(vault) / "catalog.json").read_text(encoding="utf-8"))
    counts = json.loads((folder(vault) / "counts.json").read_text(encoding="utf-8"))
    assert load_schema(SCHEMA_DIR, "schemas/catalog.schema.json") is not None
    assert load_schema(SCHEMA_DIR, "schemas/counts.schema.json") is not None
    receipt = chain["apply"].receipt
    index = (folder(vault) / "index.md").read_text(encoding="utf-8")
    assert "wiki/inbox/chassis.md" in index
    assert receipt.receipt_id in index
    assert "nothing awaits a human decision, and nothing awaits apply" in index
    assert catalog["notes"][0]["path"] == "wiki/inbox/chassis.md"
    assert catalog["notes"][0]["hash"] == receipt.result_hashes[0].hash
    assert counts["counts"]["receipts"]["pass"] == 1


def test_rebuild_twice_writes_nothing(chassis: Any, vault: Path) -> None:
    applied(chassis, vault)
    first = projections(chassis).rebuild()
    assert first.kind == "rebuilt"
    before = {name: (folder(vault) / name).read_bytes() for name in projection_files(vault)}
    again = projections(chassis).rebuild()
    assert again.kind == "unchanged"
    assert again.codes == ("PROJECTION_UNCHANGED",)
    assert {name: (folder(vault) / name).read_bytes() for name in projection_files(vault)} == before
    assert _index_command(request_for(chassis)) == 10


def test_a_new_note_changes_the_fingerprint(chassis: Any, vault: Path) -> None:
    applied(chassis, vault)
    projections(chassis).rebuild()
    fingerprint = projections(chassis).state_fingerprint()
    vault.joinpath("wiki/inbox/second.md").write_text("# Second\n\nbody\n", encoding="utf-8")
    assert projections(chassis).state_fingerprint() != fingerprint
    result = projections(chassis).rebuild()
    assert result.kind == "rebuilt"
    catalog = json.loads((folder(vault) / "catalog.json").read_text(encoding="utf-8"))
    assert [item["path"] for item in catalog["notes"]] == [
        "wiki/inbox/chassis.md",
        "wiki/inbox/second.md",
    ]


def test_a_tampered_projection_is_stale_then_replaced(chassis: Any, vault: Path) -> None:
    applied(chassis, vault)
    projections(chassis).rebuild()
    pristine = (folder(vault) / "index.md").read_bytes()
    (folder(vault) / "index.md").write_text("# written by an agent\n", encoding="utf-8")
    current, codes, _ = projections(chassis).status()
    assert current is False
    assert "PROJECTION_STALE" in codes
    assert _status_command(request_for(chassis)) == 10
    assert projections(chassis).rebuild().kind == "rebuilt"
    assert (folder(vault) / "index.md").read_bytes() == pristine


def test_a_broken_projection_is_named(chassis: Any, vault: Path) -> None:
    applied(chassis, vault)
    projections(chassis).rebuild()
    (folder(vault) / "catalog.json").write_text("{not json", encoding="utf-8")
    current, codes, details = projections(chassis).status()
    assert current is False
    assert "PROJECTION_INVALID" in codes
    assert "catalog.json" in json.dumps(details)
    assert _status_command(request_for(chassis)) == 20
    names = [check.name for check in projections(chassis).diagnostics()]
    assert "projection-invalid" in names


def test_the_lint_names_a_broken_link(chassis: Any, vault: Path) -> None:
    applied(chassis, vault)
    vault.joinpath("wiki/inbox/second.md").write_text(
        "# Second\n\nsee [missing](chassis.md) and [gone](nowhere.md)\n", encoding="utf-8"
    )
    codes, findings = projections(chassis).lint()
    assert "LINT_LINK_BROKEN" in codes
    assert [item["path"] for item in findings] == ["wiki/inbox/second.md"]
    assert "nowhere.md" in findings[0]["detail"]
    assert _lint_command(request_for(chassis)) == 11


def test_the_lint_passes_a_clean_layer(chassis: Any, vault: Path) -> None:
    applied(chassis, vault)
    codes, findings = projections(chassis).lint()
    assert codes == ("LINT_OK",)
    assert findings == ()
    assert _lint_command(request_for(chassis)) == 0


def test_the_lint_reports_empty_and_unreadable_notes(chassis: Any, vault: Path) -> None:
    applied(chassis, vault)
    vault.joinpath("wiki/inbox/empty.md").write_text("\n", encoding="utf-8")
    codes, findings = projections(chassis).lint()
    assert "LINT_NOTE_EMPTY" in codes
    assert [item["path"] for item in findings] == ["wiki/inbox/empty.md"]
    vault.joinpath("wiki/inbox/binary.md").write_bytes(b"\xff\xfe not utf-8")
    codes, findings = projections(chassis).lint()
    assert "LINT_NOTE_UNREADABLE" in codes
    assert _lint_command(request_for(chassis)) == 20


def test_the_activity_log_is_rebuilt_from_the_receipt_ledger(chassis: Any, vault: Path) -> None:
    chain = applied(chassis, vault)
    projections(chassis).rebuild()
    written = activity(vault).read_text(encoding="utf-8")
    receipt = chain["apply"].receipt
    assert receipt.receipt_id in written
    assert receipt.subject in written
    assert projections(chassis).activity_log() == written
    module_of(chassis, "receipts").folder()  # the ledger is the only source of the log
    assert "changed=yes" in written


def test_a_tampered_receipt_is_named_in_the_log(chassis: Any, vault: Path) -> None:
    applied(chassis, vault)
    projections(chassis).rebuild()
    ledger = module_of(chassis, "receipts").folder()
    assert ledger is not None
    victim = sorted(ledger.glob("*.json"))[0]
    victim.write_text('{"verdict": "pass"}', encoding="utf-8")
    written = projections(chassis).activity_log()
    assert victim.name in written
    assert "skipped" in written


def test_a_rebuild_never_touches_the_layers(chassis: Any, vault: Path) -> None:
    applied(chassis, vault)
    before = sorted(
        (path.relative_to(vault).as_posix(), path.read_bytes())
        for path in vault.rglob("*")
        if path.is_file() and path.relative_to(vault).parts[0] in ("raw", "review", "wiki")
    )
    projections(chassis).rebuild()
    projections(chassis).rebuild()
    after = sorted(
        (path.relative_to(vault).as_posix(), path.read_bytes())
        for path in vault.rglob("*")
        if path.is_file() and path.relative_to(vault).parts[0] in ("raw", "review", "wiki")
    )
    assert before == after


def test_the_catalog_is_deterministic(chassis: Any, vault: Path) -> None:
    applied(chassis, vault)
    first = json.dumps(projections(chassis).catalog(), sort_keys=True)
    second = json.dumps(projections(chassis).catalog(), sort_keys=True)
    assert first == second
    assert "generated_at" not in first


def test_status_on_a_fresh_vault_reports_no_projections(chassis: Any, vault: Path) -> None:
    current, codes, _ = projections(chassis).status()
    assert current is False
    assert "PROJECTION_STALE" in codes
    assert _index_command(request_for(chassis)) == 0
    assert projection_files(vault) == ["catalog.json", "counts.json", "index.md", "review.md"]


def test_diagnostics_separate_absent_views_from_tampered_ones(chassis: Any, vault: Path) -> None:
    from korodexios_core import DiagnosticSeverity

    applied(chassis, vault)
    # The decision on the way already built the views (spec 0010, D-13): take them away to
    # see how a vault with none reports.
    views = projections(chassis)
    for place in (views.folder(), views.activity_folder()):
        for view in place.iterdir():
            view.unlink()
    absent = {(c.name, c.severity) for c in projections(chassis).diagnostics()}
    assert ("projection-stale", DiagnosticSeverity.INFO) in absent
    projections(chassis).rebuild()
    assert (
        "projection-stale",
        DiagnosticSeverity.INFO,
    ) not in {(c.name, c.severity) for c in projections(chassis).diagnostics()}
    (folder(vault) / "index.md").write_text("# an agent wrote this\n", encoding="utf-8")
    tampered = {(c.name, c.severity) for c in projections(chassis).diagnostics()}
    assert ("projection-stale", DiagnosticSeverity.WARNING) in tampered


def test_the_lint_follows_links_the_way_docs_and_obsidian_do(chassis: Any, vault: Path) -> None:
    """Folder landing pages, site-root paths, aliases and case are not broken links."""
    applied(chassis, vault)
    docs = vault / "wiki" / "docs"
    pages = {
        "guide/plugins/index.md": "# Plugins\n",
        "tools/server/README.md": "# Server\n",
        "README.md": "# Docs\n",
        "manual/firewall.md": (
            "---\ntitle: Rules\naliases:\n  - Firewall_Rule_Action\n---\n# Rules\n"
        ),
        "manual/nat.md": "---\naliases: [nat-method1, 'nat-method2']\n---\n# NAT\n",
        "guide/deep/page.md": (
            "# Page\n\n[[guide/plugins|site root]] [[plugins]] [[Firewall_Rule_Action|act]]"
            " [[nat-method2]] [up](../../tools/server) [[readme]] [[../../README]]\n"
        ),
        "tools/other/README.md": "# Other\n\n[top](../..) [gone](../embedding)\n",
    }
    for rel, text in pages.items():
        target = docs / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    codes, findings = projections(chassis).lint()
    assert "LINT_LINK_BROKEN" in codes
    assert [(item["path"], item["detail"].split(" which ")[0]) for item in findings] == [
        ("wiki/docs/tools/other/README.md", "links to ../embedding")
    ]


def test_one_status_reads_the_vault_once(
    chassis: Any, vault: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """status() used to fingerprint the whole vault five times; once is enough."""
    import assay_wiki.modules.projections.module as projections_module

    (vault / "wiki" / "a.md").write_text("# A\n\nText.\n", encoding="utf-8")
    module = module_of(chassis, "projections")
    from assay_wiki.domain.projections import state_fingerprint as real

    calls: list[int] = []

    def counted(*args: Any, **kwargs: Any) -> str:
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(projections_module, "state_fingerprint", counted)
    module.rebuild()
    calls.clear()
    current, _, details = module.status()
    assert current and len(calls) == 1
    assert details["state_fingerprint"] == module.state_fingerprint()
    assert len(calls) == 2, "outside one call nothing is remembered"
    (vault / "wiki" / "b.md").write_text("# B\n\nMore.\n", encoding="utf-8")
    assert module.status()[0] is False, "a new note makes the views stale again"


def test_the_lint_sees_a_note_turn_blank_and_back(chassis: Any, vault: Path) -> None:
    """Blankness comes from the cached facts: a byte order mark and spaces are still blank,
    and an edit is seen at once in both directions."""
    applied(chassis, vault)
    target = vault.joinpath("wiki/inbox/turns.md")
    target.write_bytes("\ufeff  \n\t\n".encode())
    codes, findings = projections(chassis).lint()
    assert codes == ("LINT_NOTE_EMPTY",)
    assert [item["path"] for item in findings] == ["wiki/inbox/turns.md"]
    target.write_text("# Back\n\nText again, a longer file.\n", encoding="utf-8")
    assert projections(chassis).lint() == (("LINT_OK",), ())
