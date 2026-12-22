"""Remediation phase 2: crash safety (audit findings R-01, R-02, E2-09, E2-10)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from assay_wiki.contract.validate import load_schema
from assay_wiki.domain.transactions import TXN_SCHEMA, load_transaction
from tests.conftest import module_of
from tests.test_recovery_undo import (
    SCHEMA_DIR,
    approved,
    crash_during,
    folder,
    note,
    recovery,
    txn,
)


def test_a_write_that_dies_midway_is_compensated_not_aborted(chassis: Any, vault: Path) -> None:
    """R-01/E2-09: files written while the journal still says `prepared` are put back."""
    chain = approved(chassis, vault)
    module = txn(chassis)
    original = module._write_files

    def write_then_fail(*args: Any, **kwargs: Any) -> None:
        original(*args, **kwargs)
        raise OSError("disk went away after the files were written")

    module._write_files = write_then_fail
    with pytest.raises(OSError):
        module.apply_decision(chain["decision"].decision_id)
    module._write_files = original
    assert note(chassis, chain).is_file()
    stuck = module.interrupted()
    assert len(stuck) == 1 and stuck[0].phase == "prepared"

    result = recovery(chassis).recover()
    assert result.kind == "compensated", result.codes
    assert not note(chassis, chain).exists()
    stored = load_transaction(
        folder(vault) / f"{stuck[0].transaction_id}.json", load_schema(SCHEMA_DIR, TXN_SCHEMA)
    )
    assert stored.phase == "recovered"


def test_a_truncated_journal_blocks_the_gate_and_does_not_stop_recovery(
    chassis: Any, vault: Path
) -> None:
    """R-02/E2-10: one unreadable journal is a blocker, and the others still recover."""
    chain = approved(chassis, vault)
    crash_during(chassis, chain, "files_applied")
    broken = folder(vault) / "tx-0123456789abcdef.json"
    broken.write_bytes(b'{"transaction_id": "tx-0123456789abcdef", "phase": "prep')

    verdict = module_of(chassis, "preflight").verdict()
    assert verdict.band == 12, "an unreadable journal must block the change gate"

    result = recovery(chassis).recover()
    assert result.kind == "aborted", result.codes
    assert "TXN_RECORD_INVALID" in result.codes
    assert result.problems == ("tx-0123456789abcdef.json",)
    assert recovery(chassis).interrupted() == ()
    assert module_of(chassis, "preflight").verdict().band == 12, "the broken one still blocks"


def case_state(chassis: Any, chain: dict[str, Any]) -> str:
    case = module_of(chassis, "review").case(chain["decision"].case_id)
    assert case is not None
    return str(case.state)


def test_recovery_from_a_commit_also_completes_the_review_case(chassis: Any, vault: Path) -> None:
    """R-03: a case whose apply was finished by recovery is `applied`, not `decided` forever."""
    chain = approved(chassis, vault)
    crash_during(chassis, chain, "finalized")
    assert case_state(chassis, chain) == "decided"
    recovery(chassis).recover()
    assert case_state(chassis, chain) == "applied"


def test_a_replayed_apply_completes_the_case(chassis: Any, vault: Path) -> None:
    """R-03: applying again after the receipt exists switches the case, it does not just replay."""
    chain = approved(chassis, vault)
    first = txn(chassis).apply_decision(chain["decision"].decision_id)
    assert first.kind == "applied"
    module_of(chassis, "review").force_state(chain["decision"].case_id, "decided")
    again = txn(chassis).apply_decision(chain["decision"].decision_id)
    assert again.kind == "replay"
    assert case_state(chassis, chain) == "applied"


def test_a_crash_after_the_receipt_does_not_write_a_second_one(chassis: Any, vault: Path) -> None:
    """R-04: the receipt exists, the journal says `committed`; recovery adds no duplicate."""
    chain = approved(chassis, vault)
    module = txn(chassis)
    original = module._record

    def record(transaction: Any, phase: str, *args: Any, **kwargs: Any) -> Any:
        if phase == "finalized":
            raise OSError("died after the receipt was saved")
        return original(transaction, phase, *args, **kwargs)

    module._record = record
    with pytest.raises(OSError):
        module.apply_decision(chain["decision"].decision_id)
    module._record = original
    assert len(module.receipts()) == 1
    result = recovery(chassis).recover()
    assert result.kind == "finished", result.codes
    assert len(module.receipts()) == 1, "recovery must reuse the receipt that already exists"


def test_a_receipt_is_never_overwritten(chassis: Any, vault: Path) -> None:
    """A2-07: saving a different receipt under an existing id is refused and changes nothing."""
    import dataclasses

    from assay_wiki.domain.receipts import RECEIPT_SCHEMA, receipts_dir_for, save_receipt
    from assay_wiki.errors import TransactionViolation

    chain = approved(chassis, vault)
    txn(chassis).apply_decision(chain["decision"].decision_id)
    receipt = txn(chassis).receipts()[0]
    folder_path = receipts_dir_for(vault, "data")
    path = next(folder_path.glob("*.json"))
    before = path.read_bytes()
    schema = load_schema(SCHEMA_DIR, RECEIPT_SCHEMA)
    forged = dataclasses.replace(receipt, reason_codes=("TXN_FINALIZED",), changed=False)
    with pytest.raises(TransactionViolation):
        save_receipt(folder_path, forged, schema)
    assert path.read_bytes() == before
    assert save_receipt(folder_path, receipt, schema) == path


def test_a_decision_that_died_before_the_case_was_saved_is_completed_on_repeat(
    chassis: Any, vault: Path
) -> None:
    """V-02/E2-21: the decision is on disk, the case is not updated; repeating finishes the job."""
    import sys

    from tests.test_triage import open_case

    review = module_of(chassis, "review")
    case = open_case(chassis, "proposal_hold", "wiki/inbox/x.md", "PROPOSAL_HELD")
    module: Any = sys.modules[type(review).__module__]
    original = module.save_case

    def fail(*args: Any, **kwargs: Any) -> Any:
        raise OSError("died between the decision and the case")

    module.save_case = fail
    try:
        with pytest.raises(OSError):
            review.decide(case.case_id, action="reject", actor="alex")
    finally:
        module.save_case = original
    stuck = review.case(case.case_id)
    assert stuck is not None and stuck.state == "open" and not stuck.decision_ids

    again = review.decide(case.case_id, action="reject", actor="alex")
    assert again.kind == "recorded", again.codes
    done = review.case(case.case_id)
    assert done is not None and done.state == "closed" and len(done.decision_ids) == 1


def test_two_operations_on_one_target_are_refused(chassis: Any, vault: Path) -> None:
    """R-06: a second write would clobber the first and make compensation impossible."""
    module = txn(chassis)
    result = module.apply_operations(
        [
            {"action": "create_note", "target": "wiki/inbox/dup.md", "body": "# One" + chr(10)},
            {"action": "create_note", "target": "wiki/inbox/dup.md", "body": "# Two" + chr(10)},
        ],
        subject="test:duplicate-targets",
        mode="reviewed",
        actor="alex",
    )
    assert result.kind == "refused", result.codes
    assert "TXN_PLAN_INVALID" in result.codes
    assert not (vault / "wiki" / "inbox" / "dup.md").exists()
    assert module.interrupted() == ()


def test_a_target_edited_between_plan_and_write_is_stale_not_overwritten(
    chassis: Any, vault: Path
) -> None:
    """R-07: live hashes are checked again right before the files are written."""
    target = vault / "wiki" / "inbox" / "race.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"# Race" + bytes([10]) + bytes([10]) + b"Original." + bytes([10]))
    module = txn(chassis)
    base = module.live_hash("wiki/inbox/race.md")
    original = module._stage

    def edit_then_stage(*args: Any, **kwargs: Any) -> Any:
        target.write_bytes(b"# Race" + bytes([10]) + bytes([10]) + b"Human edit." + bytes([10]))
        return original(*args, **kwargs)

    module._stage = edit_then_stage
    try:
        result = module.apply_operations(
            [
                {
                    "action": "revise_note",
                    "target": "wiki/inbox/race.md",
                    "base_hash": base,
                    "body": "# Race" + chr(10) + chr(10) + "Machine text." + chr(10),
                }
            ],
            subject="test:race",
            mode="reviewed",
            actor="alex",
        )
    finally:
        module._stage = original
    assert result.kind == "stale", result.codes
    assert b"Human edit." in target.read_bytes()
    assert module.interrupted() == ()


def test_two_writers_never_run_a_transaction_at_once(chassis: Any, vault: Path) -> None:
    """R-07/E3: a second apply while the first holds the vault lock is blocked, not interleaved."""
    from assay_wiki.domain.fsio import exclusive_lock

    module = txn(chassis)
    layout = module_of(chassis, "vault").layout()
    assert layout is not None
    lock = layout.root / layout.disposable_dir / "locks" / "txn.lock"
    operation = {"action": "create_note", "target": "wiki/inbox/locked.md", "body": "# L" + chr(10)}
    with exclusive_lock(lock):
        blocked = module.apply_operations(
            [operation], subject="test:locked", mode="reviewed", actor="alex"
        )
        assert blocked.kind == "blocked", blocked.codes
        assert not (vault / "wiki" / "inbox" / "locked.md").exists()
    done = module.apply_operations(
        [operation], subject="test:locked", mode="reviewed", actor="alex"
    )
    assert done.kind == "applied", done.codes
    with exclusive_lock(lock):  # LockHeld here would mean a normal apply kept the lock
        pass
