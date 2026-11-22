"""Spec 0006 acceptance: the change gate, its bands, and its determinism assertion."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from assay_wiki.domain.run import CallLedger
from assay_wiki.domain.verdict import (
    STATE_BLOCKED,
    STATE_NO_WORK,
    STATE_WORK_REQUIRED,
    Blocker,
    Verdict,
)
from assay_wiki.errors import DeterminismViolation
from assay_wiki.modules.preflight.module import _preflight_command
from tests.conftest import module_of, request_for


def tree(root: Path) -> list[str]:
    """Return every path under a folder, so a write anywhere is visible."""
    return sorted(item.relative_to(root).as_posix() for item in root.rglob("*"))


def gate(chassis: Any) -> Any:
    """Return the preflight module with a fresh scan behind it."""
    module_of(chassis, "scan").rescan()
    return module_of(chassis, "preflight")


def test_an_unchanged_vault_is_no_work_at_band_10(chassis: Any, vault: Path) -> None:
    verdict = gate(chassis).verdict()
    assert verdict.state == STATE_NO_WORK
    assert verdict.band == 10
    assert verdict.changes == ()
    assert verdict.blockers == ()
    assert _preflight_command(request_for(chassis)) == 10


def test_no_work_writes_no_state_at_all(chassis: Any, vault: Path) -> None:
    before = tree(vault / "data")
    preflight = gate(chassis)
    preflight.verdict()
    preflight.verdict()
    assert tree(vault / "data") == before


def test_a_deterministic_verdict_asserts_zero_calls(chassis: Any) -> None:
    verdict = gate(chassis).verdict()
    ledger = verdict.ledger
    assert ledger is not None
    assert ledger.model_calls == 0 and ledger.memory_calls == 0
    assert ledger.scan_completed is True


def test_a_new_source_is_work_required_naming_it(chassis: Any, vault: Path) -> None:
    (vault / "raw" / "loose.md").write_text("not captured\n", encoding="utf-8")
    verdict = gate(chassis).verdict()
    assert verdict.state == STATE_WORK_REQUIRED
    assert verdict.band == 11
    assert verdict.changes == ("loose.md",)
    assert _preflight_command(request_for(chassis)) == 11


def test_drift_is_work_required_naming_the_locator(chassis: Any, vault: Path) -> None:
    note = vault / "raw" / "note.md"
    note.write_text("captured\n", encoding="utf-8")
    module_of(chassis, "identity").capture(note)
    note.write_text("edited after capture\n", encoding="utf-8")
    verdict = gate(chassis).verdict()
    assert verdict.state == STATE_WORK_REQUIRED
    assert verdict.changes == ("note.md",)


def test_a_vanished_record_is_work_required(chassis: Any, vault: Path) -> None:
    note = vault / "raw" / "note.md"
    note.write_text("captured\n", encoding="utf-8")
    module_of(chassis, "identity").capture(note)
    note.unlink()
    verdict = gate(chassis).verdict()
    assert verdict.state == STATE_WORK_REQUIRED and verdict.changes == ("note.md",)


def test_the_verdict_is_bound_to_the_scan_fingerprint(chassis: Any) -> None:
    report = module_of(chassis, "scan").rescan()
    verdict = gate(chassis).verdict()
    assert report is not None
    assert verdict.fingerprint == report.fingerprint
    assert gate(chassis).verdict().fingerprint == verdict.fingerprint


def test_contract_drift_blocks_even_when_there_is_work(chassis: Any, vault: Path) -> None:
    (vault / "raw" / "loose.md").write_text("new\n", encoding="utf-8")
    selfcheck = module_of(chassis, "selfcheck")
    import sys

    holder: Any = sys.modules[type(selfcheck).__module__]
    original = holder.CONTRACT_PINS
    drift = type(original[0])(
        path=original[0].path,
        sha256="0" * 64,
        classification=original[0].classification,
        merge_policy=original[0].merge_policy,
    )
    holder.CONTRACT_PINS = (drift,)
    try:
        selfcheck.verify()
        verdict = gate(chassis).verdict()
        assert verdict.state == STATE_BLOCKED
        assert verdict.band == 12
        assert [item.code for item in verdict.blockers] == ["BLOCKED_CONTRACT_DRIFT"]
        assert _preflight_command(request_for(chassis)) == 12
    finally:
        holder.CONTRACT_PINS = original
        selfcheck.verify()


def test_a_registered_blocker_beats_work(chassis: Any, vault: Path) -> None:
    (vault / "raw" / "loose.md").write_text("new\n", encoding="utf-8")
    preflight = gate(chassis)
    preflight.register_blocker_source(
        "txn",
        lambda: (
            Blocker(
                "BLOCKED_INTERRUPTED_TRANSACTION", "a transaction never finished", ("txn-1",), "txn"
            ),
        ),
    )
    verdict = preflight.verdict()
    assert verdict.state == STATE_BLOCKED and verdict.band == 12
    assert verdict.blockers[0].source == "txn"
    assert "txn" in preflight.blocker_sources()
    assert _preflight_command(request_for(chassis)) == 12


def test_a_broken_layout_blocks_the_gate(chassis: Any, vault: Path) -> None:
    import shutil

    shutil.rmtree(vault / "raw")
    (vault / "raw").write_text("a file where a layer root belongs\n", encoding="utf-8")
    verdict = gate(chassis).verdict()
    assert verdict.state == STATE_BLOCKED
    assert {item.code for item in verdict.blockers} >= {"BLOCKED_LAYOUT"}


def test_a_model_call_breaks_the_determinism_assertion(chassis: Any) -> None:
    ledger = CallLedger()
    ledger.note_scan()
    ledger.note_model("synthesis")
    with pytest.raises(DeterminismViolation):
        gate(chassis).verdict(ledger)


def test_a_memory_call_breaks_it_too(chassis: Any) -> None:
    ledger = CallLedger()
    ledger.note_scan()
    ledger.note_recall("native")
    with pytest.raises(DeterminismViolation):
        gate(chassis).verdict(ledger)


def test_recall_before_the_scan_is_a_violation() -> None:
    ledger = CallLedger()
    with pytest.raises(DeterminismViolation):
        ledger.note_recall("native")
    ledger.note_scan()
    ledger.note_recall("native")
    assert ledger.memory_calls == 1
    ledger.note_model("m")
    ledger.note_path("raw/a.md")
    assert ledger.total_calls == 2
    assert ledger.as_dict()["consulted"] == ["memory:native", "model:m", "raw/a.md"]


def test_the_command_reports_an_assertion_failure_at_band_50(
    chassis: Any, monkeypatch: Any
) -> None:
    preflight = gate(chassis)

    def broken() -> Verdict:
        raise DeterminismViolation("a deterministic run made 1 model and 0 memory calls")

    monkeypatch.setattr(preflight, "verdict", broken)
    assert _preflight_command(request_for(chassis)) == 50


def test_the_command_reports_a_early_recall_at_band_50(chassis: Any, monkeypatch: Any) -> None:
    preflight = gate(chassis)

    def broken() -> Verdict:
        raise DeterminismViolation(
            "a memory recall was recorded before the deterministic scan completed"
        )

    monkeypatch.setattr(preflight, "verdict", broken)
    assert _preflight_command(request_for(chassis)) == 50


def test_diagnostics_speak_the_verdict(chassis: Any, vault: Path) -> None:
    preflight = gate(chassis)
    checks = preflight.diagnostics()
    assert [check.name for check in checks] == ["verdict"]
    assert "no_work" in checks[0].message

    (vault / "raw" / "loose.md").write_text("new\n", encoding="utf-8")
    module_of(chassis, "scan").rescan()
    preflight.verdict()
    assert "work_required" in preflight.diagnostics()[0].message

    preflight.register_blocker_source(
        "review", lambda: (Blocker("BLOCKED_STALE_HUMAN_INPUT", "a decision is stale"),)
    )
    preflight.verdict()
    blocked = preflight.diagnostics()
    assert blocked[0].name == "blocked-stale-human-input"
    assert blocked[0].severity.value == "error"


def test_a_gate_that_never_answered_is_an_error(chassis: Any, monkeypatch: Any) -> None:
    preflight = module_of(chassis, "preflight")
    monkeypatch.setattr(preflight, "_verdict", None)
    checks = preflight.diagnostics()
    assert checks[0].severity.value == "error"


def test_health_reports_the_last_answer(chassis: Any, vault: Path) -> None:
    preflight = gate(chassis)
    preflight.verdict()
    data = preflight.health()
    assert data["state"] == STATE_NO_WORK and data["band"] == 10
    assert data["fingerprint"] and data["blockers"] == []


def test_a_verdict_renders_as_json() -> None:
    verdict = Verdict(
        state=STATE_BLOCKED,
        band=12,
        fingerprint="abc",
        blockers=(Blocker("BLOCKED_LAYOUT", "no layout", ("raw",), "vault"),),
        ledger=CallLedger(),
    )
    payload = verdict.as_dict()
    assert payload["blockers"][0]["source"] == "vault"
    assert payload["ledger"]["scan_completed"] is False
    assert Verdict(state=STATE_NO_WORK, band=10, fingerprint="x").as_dict()["blockers"] == []
