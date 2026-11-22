"""Spec 0010 acceptance: typed decisions on an exact revision, with apply-time revalidation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from assay_wiki.contract.validate import load_schema, validate_payload
from assay_wiki.domain.cases import CaseBase, Evidence
from assay_wiki.domain.decisions import DECISION_SCHEMA, load_decisions
from assay_wiki.domain.decisions import decisions_dir_for as decisions_dir
from assay_wiki.modules.review.module import _decide_command
from tests.conftest import REPO_ROOT, module_of, request_for


def discovered(name: str) -> Any:
    import sys

    return sys.modules[f"korodexios_ext_modules_{name}.module"]


SCHEMA_DIR = REPO_ROOT / "contracts"


def review(chassis: Any) -> Any:
    """Return the review module."""
    return module_of(chassis, "review")


def open_drift_case(chassis: Any, target: str = "raw/note.md") -> Any:
    """Open a drift case with a live locator as its evidence."""
    return review(chassis).open(
        "drift",
        target,
        "SOURCE_DRIFT",
        (Evidence(kind="locator", hash="e" * 64, locator="raw/note.md"),),
        CaseBase(bundle_fingerprint="b" * 64),
    )


def decide(chassis: Any, case_id: str, **options: Any) -> Any:
    """Take one decision through the module."""
    return review(chassis).decide(case_id, **options)


def test_approve_on_the_live_revision_is_recorded(chassis: Any, vault: Path) -> None:
    case = open_drift_case(chassis)
    result = decide(chassis, case.case_id, action="approve", actor="alex")
    assert result.kind == "recorded"
    assert "APPLY_READY" in result.codes
    assert "DECISION_RECORDED" in result.codes
    stored = review(chassis).case(case.case_id)
    assert stored is not None and stored.state == "decided"
    assert stored.decision_ids == (result.decision.decision_id,)
    path = decisions_dir(vault, "data") / f"{result.decision.decision_id}.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert validate_payload(payload, load_schema(SCHEMA_DIR, DECISION_SCHEMA)) == ()
    assert payload["actor"] == "alex"
    fresh = open_drift_case(chassis, "raw/cli.md")
    assert _decide_command(request_for(chassis, case_id=fresh.case_id, action="approve")) == 0


def test_an_absent_actor_is_recorded_as_unknown(chassis: Any, vault: Path) -> None:
    case = open_drift_case(chassis)
    result = decide(chassis, case.case_id, action="reject")
    assert result.decision.actor == "unknown"


def test_a_stale_revision_is_refused_and_marks_the_case_stale(chassis: Any, vault: Path) -> None:
    case = open_drift_case(chassis)
    result = decide(chassis, case.case_id, action="approve", revision=case.revision + 3)
    assert result.kind == "stale"
    assert result.codes == ("DECISION_STALE",)
    stored = review(chassis).case(case.case_id)
    assert stored is not None and stored.state == "stale"
    assert (
        decisions_dir(vault, "data").is_dir() is False
        or list(decisions_dir(vault, "data").glob("*")) == []
    )
    assert (
        _decide_command(
            request_for(chassis, case_id=case.case_id, action="approve", revision=case.revision + 3)
        )
        == 40
    )


def test_an_etag_mismatch_is_refused_the_same_way(chassis: Any, vault: Path) -> None:
    case = open_drift_case(chassis)
    result = decide(chassis, case.case_id, action="approve", etag="000000000000")
    assert result.kind == "stale"
    assert result.codes == ("DECISION_STALE",)


def test_an_action_the_type_forbids_is_refused(chassis: Any, vault: Path) -> None:
    case = review(chassis).open(
        "injection",
        "wiki/inbox/x.md",
        "PROPOSAL_INJECTION_SUSPECTED",
        (Evidence(kind="locator", hash="e" * 64, locator="raw/note.md"),),
        CaseBase(bundle_fingerprint="b" * 64),
    )
    result = decide(chassis, case.case_id, action="approve")
    assert result.kind == "refused"
    assert result.codes == ("DECISION_ACTION_NOT_ALLOWED",)
    assert _decide_command(request_for(chassis, case_id=case.case_id, action="approve")) == 20


def test_modify_requires_a_field_on_the_allowlist(chassis: Any, vault: Path) -> None:
    case = open_drift_case(chassis)
    empty = decide(chassis, case.case_id, action="modify")
    assert empty.codes == ("DECISION_FIELDS_INVALID",)
    off = decide(chassis, case.case_id, action="modify", fields={"trust": "gold"})
    assert off.codes == ("DECISION_FIELDS_INVALID",)
    good = decide(chassis, case.case_id, action="modify", fields={"body": "kept by hand"})
    assert good.kind == "recorded"
    assert good.decision.fields == {"body": "kept by hand"}


def test_defer_keeps_the_case_open_with_a_new_revision(chassis: Any, vault: Path) -> None:
    case = open_drift_case(chassis)
    result = decide(chassis, case.case_id, action="defer", note="wait for the upstream fix")
    assert result.kind == "recorded"
    assert "DECISION_DEFERRED" in result.codes
    stored = review(chassis).case(case.case_id)
    assert stored is not None and stored.state == "open" and stored.revision == case.revision + 1
    assert stored.deferrals[0].note == "wait for the upstream fix"


def test_reject_closes_the_case_and_writes_no_knowledge(chassis: Any, vault: Path) -> None:
    case = open_drift_case(chassis)
    before = sorted(item.relative_to(vault).as_posix() for item in (vault / "wiki").rglob("*"))
    result = decide(chassis, case.case_id, action="reject", actor="alex")
    assert "DECISION_REJECTED" in result.codes
    stored = review(chassis).case(case.case_id)
    assert stored is not None and stored.state == "closed"
    after = sorted(item.relative_to(vault).as_posix() for item in (vault / "wiki").rglob("*"))
    assert before == after


def test_the_same_decision_twice_is_a_replay(chassis: Any, vault: Path) -> None:
    case = open_drift_case(chassis)
    first = decide(chassis, case.case_id, action="reject", actor="alex")
    second = decide(chassis, case.case_id, action="reject", actor="alex")
    assert second.codes == ("DECISION_REPLAY",)
    assert second.decision.decision_id == first.decision.decision_id
    assert (
        len(load_decisions(decisions_dir(vault, "data"), load_schema(SCHEMA_DIR, DECISION_SCHEMA)))
        == 1
    )


def test_apply_time_revalidation_degrades_a_decision_to_stale(chassis: Any, vault: Path) -> None:
    note = vault / "wiki" / "inbox" / "chassis.md"
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text("# Chassis\n", encoding="utf-8")
    live = module_of(chassis, "proposal")._live_hash(note)
    case = review(chassis).open(
        "proposal_hold",
        "wiki/inbox/chassis.md",
        "PROPOSAL_HELD",
        (Evidence(kind="locator", hash="e" * 64, locator="raw/note.md"),),
        CaseBase(bundle_fingerprint="b" * 64),
        operations=[{"target": "wiki/inbox/chassis.md", "base_hash": live}],
    )
    note.write_text("# Chassis\n\nA human edited it after the case opened.\n", encoding="utf-8")
    result = decide(chassis, case.case_id, action="approve")
    assert result.kind == "stale"
    assert "APPLY_BLOCKED" in result.codes
    assert "DECISION_REVALIDATION_FAILED" in result.codes
    stored = review(chassis).case(case.case_id)
    assert stored is not None and stored.state == "stale"
    assert _decide_command(request_for(chassis, case_id=case.case_id, action="approve")) == 40


def test_revalidation_passes_when_live_state_still_matches(chassis: Any, vault: Path) -> None:
    note = vault / "wiki" / "inbox" / "chassis.md"
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text("# Chassis\n", encoding="utf-8")
    live = module_of(chassis, "proposal")._live_hash(note)
    case = review(chassis).open(
        "proposal_hold",
        "wiki/inbox/chassis.md",
        "PROPOSAL_HELD",
        (Evidence(kind="locator", hash="e" * 64, locator="raw/note.md"),),
        CaseBase(bundle_fingerprint="b" * 64),
        operations=[{"target": "wiki/inbox/chassis.md", "base_hash": live}],
    )
    result = decide(chassis, case.case_id, action="approve")
    assert result.kind == "recorded"
    assert result.decision.revalidation.ok is True


def test_bundle_drift_makes_a_decision_stale(chassis: Any, vault: Path, monkeypatch: Any) -> None:
    case = open_drift_case(chassis)
    monkeypatch.setattr(
        discovered("review"),
        "bundle_report",
        lambda context: DriftBundle(ok=True, fingerprint="9" * 64),
    )
    result = decide(chassis, case.case_id, action="approve")
    assert result.kind == "stale"
    assert result.codes == ("DECISION_STALE",)


class DriftBundle:
    """A stand-in bundle report with a moved fingerprint."""

    def __init__(self, *, ok: bool, fingerprint: str) -> None:
        self.ok = ok
        self.fingerprint = fingerprint


def test_a_decision_on_a_terminal_case_is_refused(chassis: Any, vault: Path) -> None:
    case = open_drift_case(chassis)
    decide(chassis, case.case_id, action="reject", actor="alex")
    again = decide(chassis, case.case_id, action="approve")
    assert again.kind == "refused"
    assert "CASE_NOT_OPEN" in again.codes
    assert _decide_command(request_for(chassis, case_id=case.case_id, action="approve")) == 20


def test_a_decision_naming_no_case_is_refused(chassis: Any, vault: Path) -> None:
    result = decide(chassis, "rc-nope0000000000", action="approve")
    assert result.codes == ("DECISION_UNKNOWN_CASE",)
    assert (
        _decide_command(request_for(chassis, case_id="rc-nope0000000000", action="approve")) == 20
    )


def test_a_malformed_decision_payload_is_fatal(chassis: Any, vault: Path) -> None:
    case = open_drift_case(chassis)
    assert _decide_command(request_for(chassis, case_id=case.case_id, action="")) == 20
    assert (
        _decide_command(
            request_for(chassis, case_id=case.case_id, action="approve", field=["not=pair"])
        )
        == 20
    )


def test_decisions_are_immutable_and_append_only(chassis: Any, vault: Path) -> None:
    case = open_drift_case(chassis)
    first = decide(chassis, case.case_id, action="defer", note="later")
    second = decide(chassis, case.case_id, action="reject", actor="alex")
    assert first.decision.decision_id != second.decision.decision_id
    stored = review(chassis).case(case.case_id)
    assert stored is not None and stored.decision_ids == (
        first.decision.decision_id,
        second.decision.decision_id,
    )
    folder = decisions_dir(vault, "data")
    names = sorted(p.name for p in folder.glob("*.json"))
    assert len(names) == 2
