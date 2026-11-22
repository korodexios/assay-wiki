"""Spec 0007 acceptance: the frozen bounded work contract and its staleness by hash."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from assay_wiki.contract.validate import load_schema, validate_payload
from assay_wiki.domain.assignment import (
    ASSIGNMENT_SCHEMA,
    DEFAULT_EDITORIAL,
    STATE_ISSUED,
    STATE_STALE,
    Assignment,
    FrozenSource,
    Limits,
    broken_assignments,
    editorial_fingerprint_of,
    freeze,
    load_assignment,
    save_assignment,
)
from assay_wiki.domain.assignment import (
    assignments_dir_for as assignments_dir,
)
from assay_wiki.errors import AssignmentViolation
from assay_wiki.modules.assignment.module import (
    _current_command,
    _issue_command,
    _list_command,
    _show_command,
)
from tests.conftest import REPO_ROOT, module_of, request_for

ASSIGNMENT_LIMITS = Limits(max_sources=40, max_pages=12, max_anchors=60, max_bytes_per_page=16384)


def discovered(name: str) -> Any:
    """Return the module namespace the chassis actually imported and runs."""
    import sys

    return sys.modules[f"korodexios_ext_modules_{name}.module"]


def gate(chassis: Any) -> Any:
    """Refresh the scan and return the change gate's verdict."""
    module_of(chassis, "scan").rescan()
    return module_of(chassis, "preflight").verdict()


def assign(chassis: Any) -> Any:
    """Return the assignment module."""
    return module_of(chassis, "assignment")


def raw_note(vault: Path, name: str = "chassis.md") -> Path:
    """Write one capture-layer note and return its path."""
    path = vault / "raw" / name
    path.write_text(
        "# Chassis\n\nThe chassis is read-only and centrally maintained.\n",
        encoding="utf-8",
    )
    return path


def issued(chassis: Any, vault: Path) -> Any:
    """Freeze a contract over one new source and return it."""
    raw_note(vault)
    gate(chassis)
    kind, assignment = assign(chassis).issue()
    assert kind == "issued", kind
    assert assignment is not None
    return assignment


def test_an_unchanged_vault_freezes_nothing(chassis: Any, vault: Path) -> None:
    gate(chassis)
    assert assign(chassis).issue() == ("no_work", None)
    assert not assignments_dir(vault, "data").exists()
    assert _issue_command(request_for(chassis)) == 10


def test_a_new_source_freezes_a_bounded_contract(chassis: Any, vault: Path) -> None:
    assignment = issued(chassis, vault)
    assert assignment.state == STATE_ISSUED
    assert [item.locator for item in assignment.sources] == ["chassis.md"]
    assert assignment.sources[0].source_id.startswith("src-")
    assert assignment.read_paths[0] == "raw/chassis.md"
    assert "wiki/inbox" in assignment.read_paths
    assert assignment.allowed_actions == (
        "add_link",
        "create_note",
        "delete_note",
        "move_note",
        "record_uncertainty",
        "revise_note",
    )
    assert assignment.limits == assign(chassis).limits()
    assert any("verbatim" in line for line in assignment.stop_conditions)
    assert assignment.stamps["kit"]


def test_the_id_is_a_pure_function_of_the_frozen_content() -> None:
    def build(scan: str) -> Assignment:
        return freeze(
            scan_fingerprint=scan,
            editorial_fingerprint="e" * 64,
            bundle_fingerprint="b" * 64,
            sources=(FrozenSource("src-aaaa", "a.md", "h" * 64),),
            read_paths=("raw/a.md",),
            allowed_actions=("create_note",),
            stop_conditions=("stop",),
            limits=ASSIGNMENT_LIMITS,
        )

    first = build("s" * 64)
    assert first.assignment_id == build("s" * 64).assignment_id
    assert first.assignment_id != build("t" * 64).assignment_id
    assert first.assignment_id == "as-" + first.contract_hash[:16]


def test_an_identical_world_reissues_the_same_contract(chassis: Any, vault: Path) -> None:
    assignment = issued(chassis, vault)
    gate(chassis)
    kind, again = assign(chassis).issue()
    assert kind == "current"
    assert again is not None and again.assignment_id == assignment.assignment_id
    assert _issue_command(request_for(chassis)) == 11


def test_a_moved_scan_makes_the_open_contract_stale(chassis: Any, vault: Path) -> None:
    assignment = issued(chassis, vault)
    (vault / "raw" / "second.md").write_text("another input\n", encoding="utf-8")
    gate(chassis)
    assert assign(chassis).is_stale(assignment) is True
    assert _current_command(request_for(chassis)) == 40
    _, replacement = assign(chassis).issue()
    stored = load_assignment(
        assignments_dir(vault, "data") / f"{assignment.assignment_id}.json",
        load_schema(REPO_ROOT / "contracts", ASSIGNMENT_SCHEMA),
    )
    assert stored.state == STATE_STALE
    assert replacement is not None and replacement.revision == 2


def test_a_moved_editorial_contract_makes_it_stale(chassis: Any, vault: Path) -> None:
    assignment = issued(chassis, vault)
    profile = vault / "data" / "editorial" / "profile.json"
    profile.parent.mkdir(parents=True, exist_ok=True)
    profile.write_text(
        json.dumps(
            {
                "canonical_language": "cs",
                "profile": "Kazde tvrzeni nese presny excerpt ze zdroje.",
                "templates": ["# {title}"],
                "guidance": [{"text": "keep notes short", "source_decision": "dec-1"}],
            }
        ),
        encoding="utf-8",
    )
    gate(chassis)
    assert assign(chassis).is_stale(assignment) is True


def test_bundle_drift_blocks_the_contract(chassis: Any, vault: Path, monkeypatch: Any) -> None:
    raw_note(vault)
    gate(chassis)
    monkeypatch.setattr(
        discovered("assignment"),
        "bundle_report",
        lambda context: SimpleReport(ok=False, fingerprint="0" * 64),
    )
    assert assign(chassis).issue() == ("blocked", None)
    assert _issue_command(request_for(chassis)) == 12


class SimpleReport:
    """A stand-in bundle report: drift is the only thing the gate reads from it."""

    def __init__(self, *, ok: bool, fingerprint: str) -> None:
        self.ok = ok
        self.fingerprint = fingerprint


def test_a_missing_bundle_fingerprint_reads_as_stale(
    chassis: Any, vault: Path, monkeypatch: Any
) -> None:
    assignment = issued(chassis, vault)
    monkeypatch.setattr(discovered("assignment"), "bundle_report", lambda context: None)
    assert assign(chassis).fingerprints() is None
    assert assign(chassis).is_stale(assignment) is True


def test_the_editorial_defaults_are_frozen_and_reported(chassis: Any, vault: Path) -> None:
    editorial, used_defaults = assign(chassis).editorial()
    assert used_defaults is True
    assert editorial == DEFAULT_EDITORIAL
    assignment = issued(chassis, vault)
    assert assignment.editorial_fingerprint == editorial_fingerprint_of(DEFAULT_EDITORIAL)
    assert _issue_command(request_for(chassis)) == 11


def test_an_unreadable_editorial_contract_is_an_error(chassis: Any, vault: Path) -> None:
    profile = vault / "data" / "editorial" / "profile.json"
    profile.parent.mkdir(parents=True, exist_ok=True)
    profile.write_text("{not json", encoding="utf-8")
    with pytest.raises(AssignmentViolation) as raised:
        assign(chassis).editorial()
    assert raised.value.code == "EDITORIAL_INVALID"
    profile.write_text('{"canonical_language": "en"}', encoding="utf-8")
    with pytest.raises(AssignmentViolation) as raised:
        assign(chassis).editorial()
    assert raised.value.code == "EDITORIAL_INVALID"


def test_non_positive_limits_are_refused() -> None:
    with pytest.raises(AssignmentViolation) as raised:
        freeze(
            scan_fingerprint="s" * 64,
            editorial_fingerprint="e" * 64,
            bundle_fingerprint="b" * 64,
            sources=(FrozenSource("src-aaaa", "a.md", "h" * 64),),
            read_paths=("raw/a.md",),
            allowed_actions=("create_note",),
            stop_conditions=("stop",),
            limits=Limits(max_sources=0, max_pages=1, max_anchors=1, max_bytes_per_page=1),
        )
    assert raised.value.code == "ASSIGNMENT_LIMITS_INVALID"


def test_a_frozen_record_answers_the_pinned_schema(chassis: Any, vault: Path) -> None:
    assignment = issued(chassis, vault)
    schema = load_schema(REPO_ROOT / "contracts", ASSIGNMENT_SCHEMA)
    path = assignments_dir(vault, "data") / f"{assignment.assignment_id}.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert validate_payload(payload, schema) == ()
    assert assignment.validate(schema) == ()


def test_a_tampered_record_is_named_and_skipped(chassis: Any, vault: Path) -> None:
    assignment = issued(chassis, vault)
    folder = assignments_dir(vault, "data")
    schema = load_schema(REPO_ROOT / "contracts", ASSIGNMENT_SCHEMA)
    (folder / "as-deadbeefdeadbeef.json").write_text('{"state": "issued"}', encoding="utf-8")
    assert broken_assignments(folder, schema) == ("as-deadbeefdeadbeef.json",)
    names = [check.name for check in assign(chassis).diagnostics()]
    assert "record-invalid" in names
    assert assign(chassis).record(assignment.assignment_id) is not None


def test_a_record_that_breaks_the_schema_is_refused_on_write(chassis: Any, vault: Path) -> None:
    assignment = issued(chassis, vault)
    broken = Assignment(
        assignment_id=assignment.assignment_id,
        state="issued",
        revision=0,
        scan_fingerprint=assignment.scan_fingerprint,
        editorial_fingerprint=assignment.editorial_fingerprint,
        bundle_fingerprint=assignment.bundle_fingerprint,
        sources=assignment.sources,
        read_paths=assignment.read_paths,
        allowed_actions=assignment.allowed_actions,
        stop_conditions=assignment.stop_conditions,
        limits=assignment.limits,
        stamps=assignment.stamps,
        issued_at=assignment.issued_at,
        contract_hash=assignment.contract_hash,
    )
    with pytest.raises(AssignmentViolation) as raised:
        save_assignment(
            assignments_dir(vault, "data"),
            broken,
            load_schema(REPO_ROOT / "contracts", ASSIGNMENT_SCHEMA),
        )
    assert raised.value.code == "ASSIGNMENT_RECORD_INVALID"


def test_a_missing_allowlist_is_an_error(chassis: Any, vault: Path, monkeypatch: Any) -> None:
    from assay_wiki.domain.assignment import load_allowlist

    monkeypatch.setattr(
        "assay_wiki.modules.assignment.module.contract_dir_of", lambda context: vault / "contracts"
    )
    with pytest.raises(AssignmentViolation) as raised:
        load_allowlist(vault / "contracts")
    assert raised.value.code == "ALLOWLIST_MISSING"
    (vault / "contracts").mkdir(parents=True, exist_ok=True)
    (vault / "contracts" / "allowlist.json").write_text('{"actions": [{}]}', encoding="utf-8")
    with pytest.raises(AssignmentViolation) as raised:
        load_allowlist(vault / "contracts")
    assert raised.value.code == "ALLOWLIST_INVALID"


def test_a_drifted_source_is_frozen_with_its_registered_identity(chassis: Any, vault: Path) -> None:
    path = raw_note(vault)
    captured = module_of(chassis, "identity").capture(path)
    path.write_text(
        "# Chassis\n\nThe chassis is read-only, centrally maintained, never edited here.\n",
        encoding="utf-8",
    )
    gate(chassis)
    kind, assignment = assign(chassis).issue()
    assert kind == "issued"
    assert assignment is not None
    assert assignment.sources[0].source_id == captured.identity.source_id
    assert assignment.sources[0].body_hash == captured.identity.body_hash
    assert any("drifted" in line for line in assignment.stop_conditions)


def test_assign_commands_answer_unknown_ids_and_list(chassis: Any, vault: Path) -> None:
    assignment = issued(chassis, vault)
    assert _show_command(request_for(chassis, assignment_id=assignment.assignment_id)) == 0
    assert _show_command(request_for(chassis, assignment_id="as-nope0000000000")) == 20
    assert _show_command(request_for(chassis)) == 20
    assert _list_command(request_for(chassis)) == 0
    assert _current_command(request_for(chassis)) == 11


def test_a_stale_open_contract_is_reported_by_diagnostics(chassis: Any, vault: Path) -> None:
    issued(chassis, vault)
    (vault / "raw" / "second.md").write_text("more input\n", encoding="utf-8")
    gate(chassis)
    names = [check.name for check in assign(chassis).diagnostics()]
    assert "assignment-stale" in names


def test_the_health_report_names_the_open_contract(chassis: Any, vault: Path) -> None:
    assignment = issued(chassis, vault)
    health = assign(chassis).health()
    assert health["open"] == assignment.assignment_id
    assert health["contracts"] == 1
    assert health["allowlist_actions"]
