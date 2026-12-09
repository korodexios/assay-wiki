"""Spec 0016 acceptance: the model-free completion sweep."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from assay_wiki.contract.validate import load_schema
from assay_wiki.domain.run import CallLedger
from assay_wiki.domain.transactions import (
    TXN_SCHEMA,
    interrupted,
    load_transactions,
    transactions_dir_for,
)
from assay_wiki.errors import DeterminismViolation
from assay_wiki.modules.sweep.module import _sweep_command
from tests.conftest import REPO_ROOT, module_of, request_for

SCHEMA_DIR = REPO_ROOT / "contracts"


def sweep(chassis: Any) -> Any:
    """Return the sweep module."""
    return module_of(chassis, "sweep")


def decided(chassis: Any, vault: Path) -> dict[str, Any]:
    """Drive the spine to a decided case with nothing applied yet."""
    from tests.test_transactions import approved

    chain: dict[str, Any] = approved(chassis, vault)
    return chain


def folder(vault: Path) -> Path:
    """Return the durable journal folder."""
    return transactions_dir_for(vault, "data")


def test_the_sweep_applies_a_recorded_decision(chassis: Any, vault: Path) -> None:
    chain = decided(chassis, vault)
    result = sweep(chassis).sweep()
    assert result.kind == "applied", result.codes
    assert result.applied == [f"decision:{chain['decision'].decision_id}"]
    assert result.model_calls == 0 and result.memory_calls == 0
    stored = module_of(chassis, "review").case(chain["case"].case_id)
    assert stored is not None and stored.state == "applied"
    assert len(list(folder(vault).glob("*.json"))) == 1
    assert (vault / "wiki/inbox/chassis.md").is_file()
    assert (vault / "data/projections/index.md").is_file()
    assert _sweep_command(request_for(chassis)) == 0


def test_the_sweep_is_idempotent(chassis: Any, vault: Path) -> None:
    decided(chassis, vault)
    first = sweep(chassis).sweep()
    assert first.kind == "applied"
    journals = sorted(p.name for p in folder(vault).glob("*.json"))
    projections = sorted(
        (path.name, path.read_bytes()) for path in (vault / "data/projections").glob("*")
    )
    again = sweep(chassis).sweep()
    assert again.kind == "replayed"
    assert again.codes == ("SWEEP_REPLAYED", "SWEEP_ZERO_CALLS")
    assert again.applied == []
    assert sorted(p.name for p in folder(vault).glob("*.json")) == journals
    assert (
        sorted((path.name, path.read_bytes()) for path in (vault / "data/projections").glob("*"))
        == projections
    )
    assert _sweep_command(request_for(chassis)) == 0


def test_open_cases_are_action_required_never_done(chassis: Any, vault: Path) -> None:
    chain = decided(chassis, vault)
    module_of(chassis, "review").force_state(chain["case"].case_id, "open")
    result = sweep(chassis).sweep()
    assert result.kind == "action_required"
    assert "SWEEP_ACTION_REQUIRED" in result.codes
    assert result.action_required == 1
    assert result.applied == []
    assert not folder(vault).exists() or list(folder(vault).glob("*")) == []
    assert _sweep_command(request_for(chassis)) == 31


def test_a_stale_case_is_reported_as_stale(chassis: Any, vault: Path) -> None:
    chain = decided(chassis, vault)
    module_of(chassis, "review").force_state(chain["case"].case_id, "stale")
    result = sweep(chassis).sweep()
    assert result.kind == "action_required"
    assert "SWEEP_STALE" in result.codes
    assert result.stale == 1
    assert _sweep_command(request_for(chassis)) == 31


def test_an_empty_vault_is_no_work(chassis: Any, vault: Path) -> None:
    result = sweep(chassis).sweep()
    assert result.kind == "nothing"
    assert result.codes == ("SWEEP_NOTHING", "SWEEP_ZERO_CALLS")
    assert _sweep_command(request_for(chassis)) == 10


def test_an_interrupted_journal_blocks_the_sweep(chassis: Any, vault: Path) -> None:
    from tests.test_recovery_undo import crash_during

    chain = decided(chassis, vault)
    crash_during(chassis, chain, "files_applied")
    stuck = interrupted(load_transactions(folder(vault), load_schema(SCHEMA_DIR, TXN_SCHEMA)))
    assert len(stuck) == 1
    result = sweep(chassis).sweep()
    assert result.kind == "blocked"
    assert "BLOCKED_TRANSACTION" in result.codes
    assert result.applied == []
    assert _sweep_command(request_for(chassis)) == 12
    module_of(chassis, "recovery").recover()
    after = sweep(chassis).sweep()
    assert after.kind == "applied", after.codes
    assert _sweep_command(request_for(chassis)) == 0


def test_the_sweep_asserts_zero_calls(chassis: Any) -> None:
    ledger = CallLedger()
    ledger.note_scan()
    ledger.assert_deterministic()
    ledger.note_model("decision-model")
    try:
        ledger.assert_deterministic()
    except DeterminismViolation as exc:
        assert exc.exit_code == 50
    else:  # pragma: no cover - the branch under test raises
        raise AssertionError("a deterministic sweep must refuse after a model call")


def test_the_sweep_never_authors_knowledge_on_its_own(chassis: Any, vault: Path) -> None:
    chain = decided(chassis, vault)
    module_of(chassis, "review").force_state(chain["case"].case_id, "open")
    # The decision already built the views (spec 0010, D-13); the sweep must not touch them.
    before = module_of(chassis, "projections").stored()
    sweep(chassis).sweep()
    assert not (vault / "wiki/inbox/chassis.md").exists()
    assert module_of(chassis, "projections").stored() == before
