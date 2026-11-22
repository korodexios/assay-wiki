"""Spec 0009 acceptance: content-addressed deduplicated review cases."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from assay_wiki.contract.validate import load_schema, validate_payload
from assay_wiki.domain.cases import (
    CASE_SCHEMA,
    CaseBase,
    Evidence,
    OperationBase,
    case_id_for,
    cases_dir_for,
    etag_for,
    issue_fingerprint_for,
    load_case,
    load_cases,
    merge_evidence,
)
from assay_wiki.domain.cases import broken_cases as broken_case_records
from assay_wiki.errors import ReviewViolation
from assay_wiki.modules.review.module import _list_command, _show_command, _sync_command
from tests.conftest import REPO_ROOT, module_of, request_for

SCHEMA_DIR = REPO_ROOT / "contracts"


def discovered(name: str) -> Any:
    """Return the module namespace the chassis actually imported and runs."""
    import sys

    return sys.modules[f"korodexios_ext_modules_{name}.module"]


def review(chassis: Any) -> Any:
    """Return the review module."""
    return module_of(chassis, "review")


def base(bundle: str = "b" * 64) -> CaseBase:
    """Return a frozen base for a case."""
    return CaseBase(bundle_fingerprint=bundle)


def evidence(hash_hex: str = "e" * 64, locator: str = "raw/note.md") -> Evidence:
    """Return one locator evidence item."""
    return Evidence(kind="locator", hash=hash_hex, locator=locator)


def folder(vault: Path) -> Path:
    """Return the durable case folder."""
    return cases_dir_for(vault, "data")


def test_the_case_id_is_a_pure_function_of_the_issue() -> None:
    fingerprint = issue_fingerprint_for("drift", "raw/note.md", "SOURCE_DRIFT")
    assert fingerprint == issue_fingerprint_for("drift", "raw/note.md", "SOURCE_DRIFT")
    assert fingerprint != issue_fingerprint_for("drift", "raw/other.md", "SOURCE_DRIFT")
    assert case_id_for(fingerprint, 1) == case_id_for(fingerprint, 1)
    assert case_id_for(fingerprint, 1) != case_id_for(fingerprint, 2)
    assert case_id_for(fingerprint, 1).startswith("rc-")


def test_opening_a_case_writes_one_durable_record(chassis: Any, vault: Path) -> None:
    case = review(chassis).open("drift", "raw/note.md", "SOURCE_DRIFT", (evidence(),), base())
    assert case.state == "open"
    assert case.revision == 1
    assert case.etag == etag_for(case.case_id, 1, case.issue_fingerprint, case.last_change_hash)
    path = folder(vault) / f"{case.case_id}.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert validate_payload(payload, load_schema(SCHEMA_DIR, CASE_SCHEMA)) == ()


def test_the_same_issue_twice_is_one_case_with_more_evidence(chassis: Any, vault: Path) -> None:
    first = review(chassis).open("drift", "raw/note.md", "SOURCE_DRIFT", (evidence(),), base())
    again = review(chassis).open(
        "drift",
        "raw/note.md",
        "SOURCE_DRIFT",
        (evidence("f" * 64, "raw/note.md"),),
        base(),
    )
    assert again.case_id == first.case_id
    assert again.revision == 2
    assert len(again.evidence) == 2
    assert len(load_cases(folder(vault), load_schema(SCHEMA_DIR, CASE_SCHEMA))) == 1


def test_merging_identical_evidence_changes_nothing(chassis: Any, vault: Path) -> None:
    first = review(chassis).open("drift", "raw/note.md", "SOURCE_DRIFT", (evidence(),), base())
    again = review(chassis).open("drift", "raw/note.md", "SOURCE_DRIFT", (evidence(),), base())
    assert again.revision == 1
    assert again.etag == first.etag


def test_a_closed_issue_reopens_as_a_new_occurrence(chassis: Any, vault: Path) -> None:
    first = review(chassis).open("drift", "raw/note.md", "SOURCE_DRIFT", (evidence(),), base())
    closed = review(chassis).open("drift", "raw/note.md", "SOURCE_DRIFT", (evidence(),), base())
    assert closed.case_id == first.case_id
    review(chassis).force_state(first.case_id, "closed")
    again = review(chassis).open("drift", "raw/note.md", "SOURCE_DRIFT", (evidence(),), base())
    assert again.occurrence == 2
    assert again.case_id != first.case_id


def test_evidence_naming_nothing_real_is_refused(chassis: Any, vault: Path) -> None:
    bad = Evidence(kind="source", hash="a" * 64, source_id="src-0000000000000000")
    try:
        review(chassis).open("drift", "raw/note.md", "SOURCE_DRIFT", (bad,), base())
    except ReviewViolation as exc:
        assert exc.code == "CASE_EVIDENCE_INVALID"
    else:  # pragma: no cover - the branch under test raises
        raise AssertionError("an unresolvable source must be refused")
    assert not folder(vault).exists()


def test_an_unknown_case_type_is_a_contract_failure(chassis: Any, vault: Path) -> None:
    try:
        review(chassis).open("teleportation", "raw/note.md", "SOURCE_DRIFT", (evidence(),), base())
    except ReviewViolation as exc:
        assert exc.code == "CASE_TYPE_UNKNOWN"
    else:  # pragma: no cover - the branch under test raises
        raise AssertionError("an undeclared case type must be refused")


def test_sync_opens_cases_from_durable_truth(chassis: Any, vault: Path) -> None:
    (vault / "raw" / "drifted.md").write_text("first\n", encoding="utf-8")
    module_of(chassis, "identity").capture(vault / "raw" / "drifted.md")
    (vault / "raw" / "drifted.md").write_text("second\n", encoding="utf-8")
    module_of(chassis, "scan").rescan()
    opened, merged, codes = review(chassis).sync()
    assert opened == 1 and merged == 0
    assert "SOURCE_DRIFT" in codes
    assert [item.kind for item in review(chassis).cases()] == ["drift"]
    (vault / "raw" / "second.md").write_text("one\n", encoding="utf-8")
    module_of(chassis, "identity").capture(vault / "raw" / "second.md")
    (vault / "raw" / "second.md").write_text("two\n", encoding="utf-8")
    module_of(chassis, "scan").rescan()
    assert _sync_command(request_for(chassis)) == 31


def test_sync_is_idempotent_and_reports_no_work(chassis: Any, vault: Path) -> None:
    (vault / "raw" / "drifted.md").write_text("first\n", encoding="utf-8")
    module_of(chassis, "identity").capture(vault / "raw" / "drifted.md")
    (vault / "raw" / "drifted.md").write_text("second\n", encoding="utf-8")
    module_of(chassis, "scan").rescan()
    review(chassis).sync()
    before = sorted(p.name for p in folder(vault).glob("*"))
    opened, merged, _ = review(chassis).sync()
    assert (opened, merged) == (0, 0)
    assert sorted(p.name for p in folder(vault).glob("*")) == before
    assert _sync_command(request_for(chassis)) == 10


def test_a_held_proposal_earns_exactly_one_case(chassis: Any, vault: Path) -> None:
    from tests.test_proposal import (
        NOTE_TEXT,
        coverage_for,
        open_contract,
        page,
        payload_for,
        submit,
    )

    assignment = open_contract(chassis, vault)
    source = assignment.sources[0]
    big = "x" * (assignment.limits.max_bytes_per_page + 1)
    payload = payload_for(assignment, source, pages=[page(source, body=big)])
    result = submit(chassis, payload)
    assert result.kind == "held"
    cases = review(chassis).cases()
    assert [item.kind for item in cases] == ["proposal_hold"]
    assert cases[0].reason_code == "PROPOSAL_SCOPE_EXCEEDED"
    assert cases[0].base.proposal_id == result.typed.proposal_id
    assert cases[0].base.assignment_id == assignment.assignment_id
    assert NOTE_TEXT
    assert coverage_for(assignment)
    submit(chassis, payload)
    assert len(review(chassis).cases()) == 1


def test_bundle_drift_makes_an_open_case_stale(chassis: Any, vault: Path, monkeypatch: Any) -> None:
    case = review(chassis).open("drift", "raw/note.md", "SOURCE_DRIFT", (evidence(),), base())
    assert review(chassis).is_stale(case) is False
    monkeypatch.setattr(
        discovered("review"),
        "bundle_report",
        lambda context: SimpleBundle(ok=True, fingerprint="9" * 64),
    )
    assert review(chassis).is_stale(case) is True


class SimpleBundle:
    """A stand-in bundle report carrying only the fingerprint the case compares."""

    def __init__(self, *, ok: bool, fingerprint: str) -> None:
        self.ok = ok
        self.fingerprint = fingerprint


def test_a_missing_bundle_blocks_the_sync(chassis: Any, vault: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(discovered("review"), "bundle_report", lambda context: None)
    assert _sync_command(request_for(chassis)) == 12


def test_a_tampered_case_record_is_named_and_skipped(chassis: Any, vault: Path) -> None:
    case = review(chassis).open("drift", "raw/note.md", "SOURCE_DRIFT", (evidence(),), base())
    folder(vault).joinpath("rc-deadbeefdeadbeef.json").write_text(
        '{"state": "open"}', encoding="utf-8"
    )
    schema = load_schema(SCHEMA_DIR, CASE_SCHEMA)
    assert broken_case_records(folder(vault), schema) == ("rc-deadbeefdeadbeef.json",)
    assert len(review(chassis).cases()) == 1
    names = [check.name for check in review(chassis).diagnostics()]
    assert "record-invalid" in names
    assert case.state == "open"


def test_review_commands_answer_unknown_ids(chassis: Any, vault: Path) -> None:
    case = review(chassis).open("drift", "raw/note.md", "SOURCE_DRIFT", (evidence(),), base())
    assert _show_command(request_for(chassis, case_id=case.case_id)) == 0
    assert _show_command(request_for(chassis, case_id="rc-nope0000000000")) == 20
    assert _list_command(request_for(chassis)) == 0


def test_a_case_record_that_breaks_the_schema_is_refused_on_write(
    chassis: Any, vault: Path
) -> None:
    case = review(chassis).open("drift", "raw/note.md", "SOURCE_DRIFT", (evidence(),), base())
    broken = CaseBase(
        bundle_fingerprint="b" * 64,
        operations=(OperationBase(target="", base_hash=None),),
    )
    try:
        review(chassis).open(
            "drift",
            "raw/other.md",
            "SOURCE_DRIFT",
            (Evidence(kind="locator", hash="f" * 64, locator="raw/other.md"),),
            broken,
        )
    except ReviewViolation as exc:
        assert exc.code == "CASE_RECORD_INVALID"
    else:  # pragma: no cover - the branch under test raises
        raise AssertionError("a record that breaks the schema must be refused")
    assert load_case(folder(vault) / f"{case.case_id}.json", load_schema(SCHEMA_DIR, CASE_SCHEMA))


def test_merging_evidence_never_removes_it(chassis: Any, vault: Path) -> None:
    first = review(chassis).open("drift", "raw/note.md", "SOURCE_DRIFT", (evidence(),), base())
    merged = merge_evidence(first, (Evidence(kind="hash", hash="c" * 64),))
    assert len(merged.evidence) == 2
    assert merged.evidence[0].hash == "e" * 64
    assert merged.revision == first.revision + 1
