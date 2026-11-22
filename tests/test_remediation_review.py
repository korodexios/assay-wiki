"""Findings of the independent review of the remediation branch (phase 7.5)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from assay_wiki.domain.proposal import with_human_fields
from tests.conftest import module_of
from tests.test_recovery_undo import approved, crash_during, recovery
from tests.test_recovery_undo import txn as txn_of

NL = chr(10)


def test_recovery_does_not_compensate_a_third_partys_edit(chassis: Any, vault: Path) -> None:
    """A journal that never wrote anything is aborted even if someone else touched the target."""
    chain = approved(chassis, vault)
    crash_during(chassis, chain, "files_applied")
    operation = chain["typed"].operations[0]
    target = vault / str(operation["target"] if isinstance(operation, dict) else operation.target)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"# Written by a person" + NL.encode())
    result = recovery(chassis).recover()
    assert result.kind == "aborted", result.codes
    assert target.read_bytes() == b"# Written by a person" + NL.encode()


def test_recovery_waits_for_a_live_writer(chassis: Any, vault: Path) -> None:
    """The recovery pass takes the same vault lock as the transaction spine."""
    from assay_wiki.domain.fsio import exclusive_lock

    layout = module_of(chassis, "vault").layout()
    assert layout is not None
    chain = approved(chassis, vault)
    crash_during(chassis, chain, "files_applied")
    with exclusive_lock(layout.root / layout.disposable_dir / "locks" / "txn.lock"):
        result = recovery(chassis).recover()
    assert result.kind != "aborted", result.codes
    assert "BLOCKED_TRANSACTION" in result.codes
    assert txn_of(chassis).interrupted(), "nothing was recovered under a live writer"


def test_targets_that_differ_only_in_case_or_form_are_duplicates(chassis: Any, vault: Path) -> None:
    result = txn_of(chassis).apply_operations(
        [
            {"action": "create_note", "target": "wiki/inbox/Same.md", "body": "# A" + NL},
            {"action": "create_note", "target": "wiki/inbox/x/../same.md", "body": "# B" + NL},
        ],
        subject="test:case-dup",
        mode="reviewed",
        actor="alex",
    )
    assert result.kind == "refused", result.codes


@pytest.mark.parametrize("line", ["Tags: [No-AI-Revision]", "tags: [no-ai-revision] # keep"])
def test_protected_tags_survive_case_and_comments(line: str) -> None:
    from assay_wiki.domain.tags import note_tags

    assert "no-ai-revision" in note_tags("---" + NL + line + NL + "---" + NL + "# T" + NL)


def test_modify_cannot_turn_a_delete_into_a_write() -> None:
    from assay_wiki.domain.proposal import Operation

    delete = Operation(
        action="delete_note",
        target="wiki/inbox/x.md",
        base_hash="0" * 64,
        title="",
        body="",
        sources=(),
        anchors=(),
    )
    operations, problem = with_human_fields((delete,), {"body": "New text"}, lambda path: None)
    assert problem, "a delete is not rewritten into a revise"
    assert operations[0].action == "delete_note"


def test_a_sweep_refusal_keeps_its_own_codes() -> None:
    from assay_wiki.domain.sweep import plan

    scheduled = plan([], [{"case_id": "rc-0000000000000001", "state": "stale"}])
    assert scheduled.stale == 1 and scheduled.action_required == 1
