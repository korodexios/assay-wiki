"""Specs 0011 and 0012 acceptance: phase-checkpointed transactions and terminal receipts."""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
from typing import Any

from assay_wiki.contract.validate import load_schema, validate_payload
from assay_wiki.domain.receipts import (
    RECEIPT_SCHEMA,
    broken_receipts,
    load_receipts,
    pass_receipt_for,
    receipts_dir_for,
)
from assay_wiki.domain.transactions import (
    PHASES,
    TXN_SCHEMA,
    broken_transactions,
    interrupted,
    load_transaction,
    load_transactions,
    transaction_id_for,
    transactions_dir_for,
)
from assay_wiki.modules.receipts.module import _list_command, _show_command
from assay_wiki.modules.txn.module import (
    _apply_command,
    _health_command,
)
from assay_wiki.modules.txn.module import (
    _list_command as _txn_list_command,
)
from assay_wiki.modules.txn.module import (
    _show_command as _txn_show_command,
)
from tests.conftest import REPO_ROOT, module_of, request_for

SCHEMA_DIR = REPO_ROOT / "contracts"


def txn(chassis: Any) -> Any:
    """Return the transaction module."""
    return module_of(chassis, "txn")


def receipts(chassis: Any) -> Any:
    """Return the receipts module."""
    return module_of(chassis, "receipts")


def approved(
    chassis: Any, vault: Path, text: str = "The chassis is read-only and centrally maintained."
) -> Any:
    """Drive the spine to an approved decision and return the whole chain."""
    from tests.test_proposal import (
        NOTE_TEXT,
        coverage_for,
        open_contract,
        page,
        payload_for,
        submit,
    )

    assignment = open_contract(chassis, vault, text=text)
    source = assignment.sources[0]
    payload = payload_for(assignment, source, pages=[page(source)])
    result = submit(chassis, payload)
    assert result.kind == "accepted", result.codes
    assert NOTE_TEXT and coverage_for(assignment)
    cases = [item for item in module_of(chassis, "review").cases() if item.kind == "proposal_apply"]
    assert len(cases) == 1, [item.kind for item in module_of(chassis, "review").cases()]
    decision = module_of(chassis, "review").decide(cases[0].case_id, action="approve", actor="alex")
    assert decision.kind == "recorded", decision.codes
    return {
        "assignment": assignment,
        "typed": result.typed,
        "case": cases[0],
        "decision": decision.decision,
    }


def folder(vault: Path) -> Path:
    """Return the durable transaction folder."""
    return transactions_dir_for(vault, "data")


def receipt_folder(vault: Path) -> Path:
    """Return the durable receipt folder."""
    return receipts_dir_for(vault, "data")


def note_of(chassis: Any, chain: dict[str, Any]) -> Path:
    """Return the knowledge note one operation targets."""
    layout = module_of(chassis, "vault").layout()
    target = (
        chain["typed"].operations[0]["target"]
        if isinstance(chain["typed"].operations[0], dict)
        else chain["typed"].operations[0].target
    )
    root: Path = layout.root
    return root / str(target)


def test_the_phase_order_is_a_pinned_contract(chassis: Any) -> None:
    assert PHASES == ("prepared", "files_applied", "backup_recorded", "committed", "finalized")
    contract = json.loads((SCHEMA_DIR / "transaction_phases.json").read_text(encoding="utf-8"))
    assert contract["terminal"] == ["finalized", "aborted", "recovered"]
    assert contract["crash_recovery"]["committed"] == "complete"


def test_the_transaction_id_is_a_pure_function_of_the_plan() -> None:
    plan = {
        "subject": "decision:dc-1",
        "operations": [{"action": "create_note", "target": "wiki/inbox/a.md"}],
    }
    assert transaction_id_for(plan) == transaction_id_for(plan)
    assert transaction_id_for(plan).startswith("tx-")
    other = {"subject": "decision:dc-2", "operations": plan["operations"]}
    assert transaction_id_for(plan) != transaction_id_for(other)


def test_apply_walks_every_phase_and_writes_the_note(chassis: Any, vault: Path) -> None:
    chain = approved(chassis, vault)
    result = txn(chassis).apply_decision(chain["decision"].decision_id)
    assert result.kind == "applied", result.codes
    assert result.transaction.phase == "finalized"
    journal = [entry.phase for entry in result.transaction.journal]
    assert journal == list(PHASES)
    note = note_of(chassis, chain)
    assert note.is_file() and "read-only" in note.read_text(encoding="utf-8")
    record = json.loads(
        (folder(vault) / f"{result.transaction.transaction_id}.json").read_text(encoding="utf-8")
    )
    assert validate_payload(record, load_schema(SCHEMA_DIR, TXN_SCHEMA)) == ()
    stored = load_transaction(
        folder(vault) / f"{result.transaction.transaction_id}.json",
        load_schema(SCHEMA_DIR, TXN_SCHEMA),
    )
    assert stored.mode == "reviewed"
    assert stored.decision_id == chain["decision"].decision_id


def test_apply_writes_exactly_one_terminal_receipt(chassis: Any, vault: Path) -> None:
    chain = approved(chassis, vault)
    result = txn(chassis).apply_decision(chain["decision"].decision_id)
    stored = load_receipts(receipt_folder(vault), load_schema(SCHEMA_DIR, RECEIPT_SCHEMA))
    assert len(stored) == 1
    receipt = stored[0]
    assert receipt.verdict == "pass"
    assert receipt.changed is True
    assert receipt.subject == f"decision:{chain['decision'].decision_id}"
    assert receipt.transaction_id == result.transaction.transaction_id
    target = receipt.operations[0].target
    assert [item.hash for item in receipt.result_hashes if item.target == target] == [
        receipt.operations[0].after_hash
    ]
    assert pass_receipt_for(stored, receipt.subject) is not None
    payload = json.loads(
        (receipt_folder(vault) / f"{receipt.receipt_id}.json").read_text(encoding="utf-8")
    )
    assert validate_payload(payload, load_schema(SCHEMA_DIR, RECEIPT_SCHEMA)) == ()
    assert payload["transaction"]["transaction_id"] == receipt.transaction_id


def test_the_case_reaches_applied(chassis: Any, vault: Path) -> None:
    chain = approved(chassis, vault)
    txn(chassis).apply_decision(chain["decision"].decision_id)
    stored = module_of(chassis, "review").case(chain["case"].case_id)
    assert stored is not None and stored.state == "applied"


def test_retrying_an_apply_returns_the_original_receipt(chassis: Any, vault: Path) -> None:
    chain = approved(chassis, vault)
    first = txn(chassis).apply_decision(chain["decision"].decision_id)
    before = sorted(p.name for p in folder(vault).glob("*"))
    again = txn(chassis).apply_decision(chain["decision"].decision_id)
    assert again.kind == "replay"
    assert again.codes == ("TXN_ALREADY_APPLIED", "RECEIPT_REPLAY")
    assert again.receipt is not None and again.receipt.receipt_id == first.receipt.receipt_id
    assert sorted(p.name for p in folder(vault).glob("*")) == before
    assert len(load_receipts(receipt_folder(vault), load_schema(SCHEMA_DIR, RECEIPT_SCHEMA))) == 1
    assert _apply_command(request_for(chassis, decision_id=chain["decision"].decision_id)) == 0


def test_a_target_off_the_allowlist_is_refused(chassis: Any, vault: Path, monkeypatch: Any) -> None:
    from dataclasses import replace

    chain = approved(chassis, vault)
    typed = chain["typed"]
    moved = replace(typed, operations=(replace(typed.operations[0], target="raw/out-of-place.md"),))
    proposal = module_of(chassis, "proposal")
    monkeypatch.setattr(proposal, "find", lambda proposal_id: moved)
    result = txn(chassis).apply_proposal(typed.proposal_id, mode="reviewed")
    assert result.kind == "refused"
    assert "TXN_TARGET_NOT_ALLOWLISTED" in result.codes
    assert not (vault / "raw" / "out-of-place.md").exists()
    assert not folder(vault).exists() or list(folder(vault).glob("*")) == []


def test_an_unknown_action_is_refused_fail_closed(
    chassis: Any, vault: Path, monkeypatch: Any
) -> None:
    from dataclasses import replace

    chain = approved(chassis, vault)
    typed = chain["typed"]
    moved = replace(typed, operations=(replace(typed.operations[0], action="teleport_note"),))
    proposal = module_of(chassis, "proposal")
    monkeypatch.setattr(proposal, "find", lambda proposal_id: moved)
    result = txn(chassis).apply_proposal(typed.proposal_id, mode="reviewed")
    assert result.kind == "refused"
    assert "TXN_TARGET_NOT_ALLOWLISTED" in result.codes


def test_a_moved_base_hash_is_stale(chassis: Any, vault: Path) -> None:
    chain = approved(chassis, vault)
    operation = chain["typed"].operations[0]
    target = operation["target"] if isinstance(operation, dict) else operation.target
    note = vault / str(target)
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text("# Written by hand\n", encoding="utf-8")
    result = txn(chassis).apply_decision(chain["decision"].decision_id)
    assert result.kind == "stale"
    assert result.codes == ("TXN_BASE_HASH_STALE",)
    assert note.read_text(encoding="utf-8") == "# Written by hand\n"
    assert list(receipt_folder(vault).glob("*")) == [] if receipt_folder(vault).exists() else True
    assert _apply_command(request_for(chassis, decision_id=chain["decision"].decision_id)) == 40


def test_scope_exceeded_holds_instead_of_erroring(
    chassis: Any, vault: Path, monkeypatch: Any
) -> None:
    chain = approved(chassis, vault)
    monkeypatch.setattr(txn(chassis), "max_operations", lambda: 0)
    result = txn(chassis).apply_decision(chain["decision"].decision_id)
    assert result.kind == "held"
    assert result.codes == ("TXN_SCOPE_EXCEEDED",)
    assert not folder(vault).exists() or list(folder(vault).glob("*")) == []


def test_an_interrupted_journal_blocks_the_change_gate(chassis: Any, vault: Path) -> None:
    chain = approved(chassis, vault)
    txn(chassis).crash_at = "files_applied"
    with contextlib.suppress(BaseException):
        txn(chassis).apply_decision(chain["decision"].decision_id)
    txn(chassis).crash_at = ""
    stuck = interrupted(load_transactions(folder(vault), load_schema(SCHEMA_DIR, TXN_SCHEMA)))
    assert len(stuck) == 1
    assert stuck[0].phase == "prepared"
    assert module_of(chassis, "preflight").verdict().band == 12
    assert _health_command(request_for(chassis)) == 0


def test_diagnostics_name_broken_records_and_interrupted_journals(
    chassis: Any, vault: Path
) -> None:
    chain = approved(chassis, vault)
    txn(chassis).apply_decision(chain["decision"].decision_id)
    folder(vault).joinpath("tx-deadbeefdeadbeef.json").write_text(
        '{"phase": "prepared"}', encoding="utf-8"
    )
    receipt_folder(vault).joinpath("rt-deadbeefdeadbeef.json").write_text(
        '{"verdict": "pass"}', encoding="utf-8"
    )
    assert broken_transactions(folder(vault), load_schema(SCHEMA_DIR, TXN_SCHEMA)) == (
        "tx-deadbeefdeadbeef.json",
    )
    assert broken_receipts(receipt_folder(vault), load_schema(SCHEMA_DIR, RECEIPT_SCHEMA)) == (
        "rt-deadbeefdeadbeef.json",
    )
    names = [check.name for check in receipts(chassis).diagnostics()]
    assert "record-invalid" in names
    assert len(receipts(chassis).receipts()) == 1


def test_receipt_and_transaction_commands_answer_unknown_ids(chassis: Any, vault: Path) -> None:
    chain = approved(chassis, vault)
    result = txn(chassis).apply_decision(chain["decision"].decision_id)
    assert (
        _txn_show_command(request_for(chassis, transaction_id=result.transaction.transaction_id))
        == 0
    )
    assert _txn_show_command(request_for(chassis, transaction_id="tx-nope0000000000")) == 20
    assert _txn_list_command(request_for(chassis)) == 0
    receipt_id = result.receipt.receipt_id if result.receipt is not None else ""
    assert _show_command(request_for(chassis, receipt_id=receipt_id)) == 0
    assert _show_command(request_for(chassis, receipt_id="rt-nope0000000000")) == 20
    assert _list_command(request_for(chassis)) == 0


def test_showing_a_journal_names_exactly_one_reason_code(
    chassis: Any, vault: Path, capsys: Any
) -> None:
    chain = approved(chassis, vault)
    result = txn(chassis).apply_decision(chain["decision"].decision_id)
    transaction_id = result.transaction.transaction_id if result.transaction else ""
    assert _txn_show_command(request_for(chassis, transaction_id=transaction_id, as_json=True)) == 0
    payload = json.loads(capsys.readouterr().out)
    assert [row["code"] for row in payload["reasons"]] == ["TXN_FINALIZED"]


def test_a_receipt_that_breaks_the_schema_is_refused_on_write(chassis: Any, vault: Path) -> None:
    chain = approved(chassis, vault)
    result = txn(chassis).apply_decision(chain["decision"].decision_id)
    assert result.receipt is not None
    broken = result.receipt.__class__(**{**result.receipt.__dict__, "receipt_id": "rt-short"})
    from assay_wiki.domain.receipts import save_receipt

    try:
        save_receipt(receipt_folder(vault), broken, load_schema(SCHEMA_DIR, RECEIPT_SCHEMA))
    except Exception as exc:
        assert str(getattr(exc, "code", "")) == "RECEIPT_RECORD_INVALID"
    else:  # pragma: no cover - the branch under test raises
        raise AssertionError("a receipt that breaks the schema must be refused")


def test_an_apply_never_touches_the_capture_layer(chassis: Any, vault: Path) -> None:
    chain = approved(chassis, vault)
    before = sorted(p.relative_to(vault).as_posix() for p in (vault / "raw").rglob("*"))
    txn(chassis).apply_decision(chain["decision"].decision_id)
    after = sorted(p.relative_to(vault).as_posix() for p in (vault / "raw").rglob("*"))
    assert before == after
