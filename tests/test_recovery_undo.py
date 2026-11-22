"""Specs 0013 and 0014 acceptance: conservative recovery and compensating undo."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from assay_wiki.contract.validate import load_schema
from assay_wiki.domain.receipts import RECEIPT_SCHEMA, load_receipts
from assay_wiki.domain.receipts import receipts_dir_for as receipts_dir
from assay_wiki.domain.transactions import (
    TXN_SCHEMA,
    interrupted,
    load_transaction,
    load_transactions,
    transactions_dir_for,
)
from assay_wiki.modules.recovery.module import _recover_command, _report_command
from assay_wiki.modules.txn.module import _undo_command
from tests.conftest import REPO_ROOT, module_of, request_for

SCHEMA_DIR = REPO_ROOT / "contracts"


def txn(chassis: Any) -> Any:
    """Return the transaction module."""
    return module_of(chassis, "txn")


def recovery(chassis: Any) -> Any:
    """Return the recovery module."""
    return module_of(chassis, "recovery")


def folder(vault: Path) -> Path:
    """Return the durable transaction folder."""
    return transactions_dir_for(vault, "data")


def crash_during(chassis: Any, chain: dict[str, Any], phase: str) -> str:
    """Apply an approved decision and die during one phase; return the transaction id."""
    module = txn(chassis)
    module.crash_at = phase
    try:
        result = module.apply_decision(chain["decision"].decision_id)
    except BaseException:
        stuck = interrupted(
            load_transactions(folder(vault_of(chassis)), load_schema(SCHEMA_DIR, TXN_SCHEMA))
        )
        assert len(stuck) == 1
        return stuck[0].transaction_id
    finally:
        module.crash_at = ""
    raise AssertionError(f"the crash at {phase} did not happen: {result.kind}")


def vault_of(chassis: Any) -> Path:
    """Return the vault root the chassis is running against."""
    layout = module_of(chassis, "vault").layout()
    assert layout is not None
    root: Path = layout.root
    return root


def approved(chassis: Any, vault: Path) -> dict[str, Any]:
    """Drive the spine to an approved decision."""
    from tests.test_transactions import approved as drive

    chain: dict[str, Any] = drive(chassis, vault)
    return chain


def automatic(chassis: Any, vault: Path) -> dict[str, Any]:
    """Apply an accepted proposal through the bounded automatic promotion path."""
    chain = approved(chassis, vault)
    module = txn(chassis)
    module.crash_at = ""
    result = module.apply_proposal(chain["typed"].proposal_id, mode="automatic")
    assert result.kind == "applied", result.codes
    chain["apply"] = result
    return chain


def note(chassis: Any, chain: dict[str, Any]) -> Path:
    """Return the note the transaction wrote."""
    operation = chain["typed"].operations[0]
    target = operation["target"] if isinstance(operation, dict) else operation.target
    return vault_of(chassis) / str(target)


def test_a_crash_before_any_write_aborts_the_journal(chassis: Any, vault: Path) -> None:
    chain = approved(chassis, vault)
    transaction_id = crash_during(chassis, chain, "files_applied")
    assert not note(chassis, chain).exists()
    result = recovery(chassis).recover()
    assert result.kind == "aborted", result.codes
    stored = load_transaction(
        folder(vault) / f"{transaction_id}.json", load_schema(SCHEMA_DIR, TXN_SCHEMA)
    )
    assert stored.phase == "aborted"
    receipts = load_receipts(receipts_dir(vault, "data"), load_schema(SCHEMA_DIR, RECEIPT_SCHEMA))
    assert [item.verdict for item in receipts] == ["failed"]
    assert [item.subject for item in receipts] == [f"transaction:{transaction_id}"]
    assert interrupted(load_transactions(folder(vault), load_schema(SCHEMA_DIR, TXN_SCHEMA))) == ()


def test_a_crash_after_the_files_were_applied_is_compensated(chassis: Any, vault: Path) -> None:
    chain = approved(chassis, vault)
    transaction_id = crash_during(chassis, chain, "backup_recorded")
    assert note(chassis, chain).is_file()
    result = recovery(chassis).recover()
    assert result.kind == "compensated", result.codes
    assert "RECOVERY_COMPLETED" in result.codes
    assert not note(chassis, chain).exists()
    stored = load_transaction(
        folder(vault) / f"{transaction_id}.json", load_schema(SCHEMA_DIR, TXN_SCHEMA)
    )
    assert stored.phase == "recovered"
    receipts = load_receipts(receipts_dir(vault, "data"), load_schema(SCHEMA_DIR, RECEIPT_SCHEMA))
    assert [item.verdict for item in receipts] == ["pass"]


def test_a_crash_after_commit_is_finished_from_the_commit(chassis: Any, vault: Path) -> None:
    chain = approved(chassis, vault)
    transaction_id = crash_during(chassis, chain, "finalized")
    assert note(chassis, chain).is_file()
    assert load_receipts(receipts_dir(vault, "data"), load_schema(SCHEMA_DIR, RECEIPT_SCHEMA)) == ()
    result = recovery(chassis).recover()
    assert result.kind == "finished", result.codes
    assert "RECOVERY_FINISHED" in result.codes
    assert note(chassis, chain).is_file()
    stored = load_transaction(
        folder(vault) / f"{transaction_id}.json", load_schema(SCHEMA_DIR, TXN_SCHEMA)
    )
    assert stored.phase == "finalized"
    receipts = load_receipts(receipts_dir(vault, "data"), load_schema(SCHEMA_DIR, RECEIPT_SCHEMA))
    assert [item.verdict for item in receipts] == ["pass"]


def test_recovery_never_overwrites_a_post_crash_human_edit(chassis: Any, vault: Path) -> None:
    chain = approved(chassis, vault)
    transaction_id = crash_during(chassis, chain, "backup_recorded")
    note(chassis, chain).write_text("# A human wrote this after the crash\n", encoding="utf-8")
    result = recovery(chassis).recover()
    assert result.kind == "conflict", result.codes
    assert "RECOVERY_CONFLICT" in result.codes
    assert (
        note(chassis, chain).read_text(encoding="utf-8") == "# A human wrote this after the crash\n"
    )
    stored = load_transaction(
        folder(vault) / f"{transaction_id}.json", load_schema(SCHEMA_DIR, TXN_SCHEMA)
    )
    assert stored.phase == "files_applied"
    assert _recover_command(request_for(chassis)) == 41


def test_recovery_is_idempotent(chassis: Any, vault: Path) -> None:
    chain = approved(chassis, vault)
    crash_during(chassis, chain, "backup_recorded")
    assert recovery(chassis).recover().kind == "compensated"
    before = sorted(p.name for p in folder(vault).glob("*"))
    again = recovery(chassis).recover()
    assert again.kind == "nothing"
    assert again.codes == ("RECOVERY_NOTHING_TO_DO",)
    assert sorted(p.name for p in folder(vault).glob("*")) == before
    assert _recover_command(request_for(chassis)) == 10


def test_recovery_compensates_a_create_without_any_staged_bytes(chassis: Any, vault: Path) -> None:
    """A create records an absent pre-state, so compensation needs no backup copy."""
    chain = approved(chassis, vault)
    transaction_id = crash_during(chassis, chain, "backup_recorded")
    staging = vault / "var" / "staging" / transaction_id
    assert staging.is_dir()
    for path in sorted(staging.rglob("*"), reverse=True):
        if path.is_file():
            path.unlink()
    result = recovery(chassis).recover()
    assert result.kind == "compensated", result.codes
    assert not note(chassis, chain).exists()


def test_recovery_refuses_when_the_staged_pre_state_is_gone(chassis: Any, vault: Path) -> None:
    """A revise cannot be undone by guesswork when its backup copy is gone."""
    chain = approved(chassis, vault)
    target = note(chassis, chain)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("# Written by hand first\n", encoding="utf-8")
    module = txn(chassis)
    module.crash_at = "backup_recorded"
    relative = target.relative_to(vault).as_posix()
    try:
        module.apply_operations(
            [
                {
                    "action": "revise_note",
                    "target": relative,
                    "base_hash": module.live_hash(relative),
                    "body": "# Revised after the crash\n",
                    "sources": (),
                    "anchors": (),
                }
            ],
            subject="revise:staged-pre-state",
            mode="automatic",
        )
    except BaseException:
        pass
    finally:
        module.crash_at = ""
    assert target.read_text(encoding="utf-8") == "# Revised after the crash\n"
    stuck = interrupted(load_transactions(folder(vault), load_schema(SCHEMA_DIR, TXN_SCHEMA)))
    assert len(stuck) == 1
    staging = vault / "var" / "staging" / stuck[0].transaction_id
    for path in sorted(staging.rglob("*"), reverse=True):
        if path.is_file():
            path.unlink()
    result = recovery(chassis).recover()
    assert result.kind == "refused", result.codes
    assert "RECOVERY_BACKUP_MISSING" in result.codes
    assert target.read_text(encoding="utf-8") == "# Revised after the crash\n"
    stored = load_transaction(
        folder(vault) / f"{stuck[0].transaction_id}.json",
        load_schema(SCHEMA_DIR, TXN_SCHEMA),
    )
    assert stored.phase == "files_applied"


def test_a_broken_journal_is_a_validation_failure(chassis: Any, vault: Path) -> None:
    folder(vault).mkdir(parents=True, exist_ok=True)
    folder(vault).joinpath("tx-broken00000000.json").write_text(
        '{"phase": "prepared"}', encoding="utf-8"
    )
    assert _recover_command(request_for(chassis)) == 20
    assert recovery(chassis).recover().kind == "refused"


def test_the_gate_stays_blocked_until_recovery_clears_it(chassis: Any, vault: Path) -> None:
    chain = approved(chassis, vault)
    crash_during(chassis, chain, "files_applied")
    assert module_of(chassis, "preflight").verdict().band == 12
    assert _report_command(request_for(chassis)) == 0
    assert recovery(chassis).recover().kind == "aborted"
    assert module_of(chassis, "preflight").verdict().band != 12


def test_undo_of_an_automatic_promotion_compensates_it(chassis: Any, vault: Path) -> None:
    chain = automatic(chassis, vault)
    transaction_id = chain["apply"].transaction.transaction_id
    journal_before = (folder(vault) / f"{transaction_id}.json").read_bytes()
    receipts_before = sorted(p.name for p in receipts_dir(vault, "data").glob("*"))
    result = txn(chassis).undo(transaction_id)
    assert result.kind == "compensated", result.codes
    assert not note(chassis, chain).exists()
    assert result.receipt is not None and result.receipt.compensates == transaction_id
    assert (folder(vault) / f"{transaction_id}.json").read_bytes() == journal_before
    assert sorted(p.name for p in receipts_dir(vault, "data").glob("*")) != receipts_before
    assert _undo_command(request_for(chassis, transaction_id=transaction_id)) == 42


def test_undo_refuses_when_the_result_hash_moved(chassis: Any, vault: Path) -> None:
    chain = automatic(chassis, vault)
    transaction_id = chain["apply"].transaction.transaction_id
    note(chassis, chain).write_text("# Newer content a human added\n", encoding="utf-8")
    result = txn(chassis).undo(transaction_id)
    assert result.kind == "refused"
    assert "UNDO_HASH_MISMATCH" in result.codes and "UNDO_REFUSED" in result.codes
    assert note(chassis, chain).read_text(encoding="utf-8") == "# Newer content a human added\n"
    assert _undo_command(request_for(chassis, transaction_id=transaction_id)) == 42


def test_a_reviewed_apply_undoes_through_review(chassis: Any, vault: Path) -> None:
    chain = approved(chassis, vault)
    applied = txn(chassis).apply_decision(chain["decision"].decision_id)
    result = txn(chassis).undo(applied.transaction.transaction_id)
    assert result.kind == "refused"
    assert result.codes == ("UNDO_THROUGH_REVIEW", "UNDO_REFUSED")
    assert note(chassis, chain).is_file()


def test_undo_twice_is_refused(chassis: Any, vault: Path) -> None:
    chain = automatic(chassis, vault)
    transaction_id = chain["apply"].transaction.transaction_id
    assert txn(chassis).undo(transaction_id).kind == "compensated"
    again = txn(chassis).undo(transaction_id)
    assert again.kind == "refused"
    assert again.codes == ("UNDO_ALREADY_COMPENSATED", "UNDO_REFUSED")


def test_undo_needs_the_original_receipt(chassis: Any, vault: Path) -> None:
    chain = approved(chassis, vault)
    transaction_id = crash_during(chassis, chain, "files_applied")
    recovery(chassis).recover()
    result = txn(chassis).undo(transaction_id)
    assert result.kind == "refused"
    assert result.codes == ("UNDO_RECEIPT_MISSING", "UNDO_REFUSED")
    assert _undo_command(request_for(chassis, transaction_id=transaction_id)) == 20


def test_undo_of_an_unknown_transaction_is_refused(chassis: Any, vault: Path) -> None:
    result = txn(chassis).undo("tx-nope0000000000")
    assert result.kind == "refused"
    assert result.codes == ("TXN_NOT_FOUND", "UNDO_REFUSED")
    assert _undo_command(request_for(chassis, transaction_id="tx-nope0000000000")) == 20


def test_undo_of_a_revise_restores_the_before_bytes(chassis: Any, vault: Path) -> None:
    chain = automatic(chassis, vault)
    target = (
        chain["typed"].operations[0]["target"]
        if isinstance(chain["typed"].operations[0], dict)
        else chain["typed"].operations[0].target
    )
    note_path = vault_of(chassis) / str(target)
    note_path.write_text("# Original by hand\n", encoding="utf-8")
    assignment_module = module_of(chassis, "assignment")
    live = txn(chassis).live_hash(str(target))
    operations = [
        {
            "action": "revise_note",
            "target": str(target),
            "base_hash": live,
            "body": "# Revised by the agent\n",
            "title": "Revised",
            "sources": (
                chain["typed"].operations[0]["sources"]
                if isinstance(chain["typed"].operations[0], dict)
                else chain["typed"].operations[0].sources
            ),
            "anchors": (),
        }
    ]
    applied = txn(chassis).apply_operations(
        operations, subject=f"revise:{chain['typed'].proposal_id}", mode="automatic"
    )
    assert applied.kind == "applied", applied.codes
    assert note_path.read_text(encoding="utf-8") == "# Revised by the agent\n"
    undone = txn(chassis).undo(applied.transaction.transaction_id)
    assert undone.kind == "compensated", undone.codes
    assert note_path.read_text(encoding="utf-8") == "# Original by hand\n"
    assert assignment_module is not None
