"""Spec 0021 acceptance: the knowledge hierarchy is the user's, and a move is reviewed."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from assay_wiki.modules.layout.module import (
    _layout_notes_command,
    _layout_reorganize_command,
)
from tests.conftest import module_of, request_for
from tests.test_decisions import decide, review


def layout(chassis: Any) -> Any:
    """Return the layout module."""
    return module_of(chassis, "layout")


def write_note(vault: Path, rel: str, text: str) -> Path:
    """Put one knowledge note on disk and return its path."""
    path = vault / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def digest(text: str) -> str:
    """Return the content hash that identifies a note."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_the_knowledge_tree_is_reported_from_the_notes(chassis: Any, vault: Path) -> None:
    empty = layout(chassis).notes()
    assert empty.kind == "empty"
    assert empty.codes == ("LAYOUT_NOTES_EMPTY",)
    write_note(vault, "wiki/inbox/chassis.md", "# Chassis\n\nRead-only and centrally maintained.\n")
    write_note(vault, "wiki/topics/deep/posture.md", "# Posture\n")
    before = sorted(str(item.relative_to(vault)) for item in vault.rglob("*"))
    report = layout(chassis).notes()
    assert report.kind == "reported"
    assert report.codes == ("LAYOUT_NOTES_REPORTED", "LAYOUT_PLACEMENT_OUTSIDE_ROOT")
    assert "LAYOUT_PLACEMENT_OUTSIDE_ROOT" in report.codes
    assert report.creation_roots == ("wiki/inbox",)
    by_path = {str(item["path"]): item for item in report.notes}
    assert sorted(by_path) == ["wiki/inbox/chassis.md", "wiki/topics/deep/posture.md"]
    assert by_path["wiki/inbox/chassis.md"]["at_creation_root"] is True
    assert by_path["wiki/topics/deep/posture.md"]["at_creation_root"] is False
    assert by_path["wiki/inbox/chassis.md"]["hash"] == digest(
        "# Chassis\n\nRead-only and centrally maintained.\n"
    )
    assert report.folders == ("wiki/inbox", "wiki/topics", "wiki/topics/deep")
    assert sorted(str(item.relative_to(vault)) for item in vault.rglob("*")) == before
    assert _layout_notes_command(request_for(chassis)) == 0


def test_a_move_is_queued_and_nothing_moves(chassis: Any, vault: Path) -> None:
    path = write_note(vault, "wiki/inbox/chassis.md", "# Chassis\n\nRead-only.\n")
    result = layout(chassis).reorganize(
        "wiki/inbox/chassis.md", "wiki/topics/chassis.md", actor="alex"
    )
    assert result.kind == "queued"
    assert result.codes == ("LAYOUT_MOVE_QUEUED",)
    assert result.proposal_id.startswith("pr-") and len(result.proposal_id) == 19
    assert result.case_id.startswith("rc-")
    assert path.is_file() and not (vault / "wiki/topics/chassis.md").exists()
    cases = [item for item in review(chassis).cases() if item.kind == "reorganization"]
    assert len(cases) == 1
    assert cases[0].case_id == result.case_id
    assert cases[0].target == "wiki/topics/chassis.md"
    again = layout(chassis).reorganize(
        "wiki/inbox/chassis.md", "wiki/topics/chassis.md", actor="alex"
    )
    assert again.kind == "queued"
    assert again.case_id == result.case_id
    assert len([item for item in review(chassis).cases() if item.kind == "reorganization"]) == 1
    assert (
        _layout_reorganize_command(
            request_for(chassis, source="wiki/inbox/chassis.md", target="wiki/topics/x.md")
        )
        == 31
    )


def test_a_move_is_applied_through_the_spine(chassis: Any, vault: Path) -> None:
    text = "# Chassis\n\nRead-only and centrally maintained.\n"
    path = write_note(vault, "wiki/inbox/chassis.md", text)
    queued = layout(chassis).reorganize(
        "wiki/inbox/chassis.md", "wiki/topics/chassis.md", actor="alex"
    )
    case = review(chassis).case(queued.case_id)
    assert case is not None
    decision = decide(chassis, case.case_id, action="approve", actor="alex")
    assert decision.kind == "recorded"
    applied = module_of(chassis, "txn").apply_decision(decision.decision.decision_id)
    assert applied.kind == "applied", applied.codes
    assert not path.exists()
    moved = vault / "wiki/topics/chassis.md"
    assert moved.read_text(encoding="utf-8") == text
    assert applied.receipt is not None
    hashes = {item.target: item.hash for item in applied.receipt.result_hashes}
    assert hashes["wiki/topics/chassis.md"] == digest(text)
    assert not hashes["wiki/inbox/chassis.md"]
    assert "LAYOUT_MOVE_IDENTITY_KEPT" in applied.codes
    names = [check.name for check in module_of(chassis, "proposal").diagnostics()]
    assert "proposal-held" not in names, "an applied move is not waiting in Review"
    replay = module_of(chassis, "txn").apply_decision(decision.decision.decision_id)
    assert replay.kind == "replay"
    assert replay.receipt is not None
    assert replay.receipt.receipt_id == applied.receipt.receipt_id
    refused = module_of(chassis, "txn").undo(applied.transaction.transaction_id)
    assert refused.kind == "refused"
    assert refused.codes == ("UNDO_THROUGH_REVIEW", "UNDO_REFUSED")


def test_the_path_rules_refuse_a_move_that_cannot_be_reviewed(chassis: Any, vault: Path) -> None:
    write_note(vault, "wiki/inbox/chassis.md", "# Chassis\n")
    write_note(vault, "wiki/inbox/taken.md", "# Taken\n")
    absent = layout(chassis).reorganize("wiki/inbox/gone.md", "wiki/topics/gone.md", actor="alex")
    assert absent.kind == "refused"
    assert absent.codes == ("LAYOUT_MOVE_SOURCE_ABSENT",)
    taken = layout(chassis).reorganize("wiki/inbox/chassis.md", "wiki/inbox/taken.md", actor="alex")
    assert taken.codes == ("LAYOUT_MOVE_TARGET_EXISTS",)
    outside = layout(chassis).reorganize(
        "wiki/inbox/chassis.md", "raw/inbox/chassis.md", actor="alex"
    )
    assert outside.codes == ("LAYOUT_MOVE_OUTSIDE_LAYER",)
    reserved = layout(chassis).reorganize(
        "wiki/inbox/chassis.md", "wiki/.projections/index.md", actor="alex"
    )
    assert reserved.codes == ("LAYOUT_MOVE_RESERVED_PATH",)
    deep = "/".join(["wiki"] + ["level"] * 7 + ["note.md"])
    unsafe = layout(chassis).reorganize("wiki/inbox/chassis.md", deep, actor="alex")
    assert unsafe.codes == ("LAYOUT_PATH_UNSAFE",)
    same = layout(chassis).reorganize(
        "wiki/inbox/chassis.md", "wiki/inbox/chassis.md", actor="alex"
    )
    assert same.kind == "nothing"
    assert same.codes == ("LAYOUT_MOVE_UNCHANGED",)
    assert sorted(p.name for p in (vault / "wiki/inbox").iterdir()) == ["chassis.md", "taken.md"]
    assert not (vault / "wiki/topics").exists()
    assert (
        _layout_reorganize_command(
            request_for(chassis, source="wiki/inbox/gone.md", target="wiki/topics/gone.md")
        )
        == 20
    )


def test_a_move_never_bypasses_review(chassis: Any, vault: Path) -> None:
    text = "# Chassis\n"
    write_note(vault, "wiki/inbox/chassis.md", text)
    txn = module_of(chassis, "txn")
    operation = {
        "action": "move_note",
        "source": "wiki/inbox/chassis.md",
        "target": "wiki/topics/chassis.md",
        "base_hash": digest(text),
        "body": text,
    }
    planned, problems = txn.plan([operation], actor="human")
    assert problems == ()
    assert [item.action for item in planned] == ["create_note", "delete_note"]
    assert planned[0].target == "wiki/topics/chassis.md"
    assert planned[1].target == "wiki/inbox/chassis.md"
    automatic = txn.apply_operations(
        [operation], subject="move:automatic", mode="automatic", actor="automation"
    )
    assert automatic.kind == "refused"
    assert automatic.codes == ("LAYOUT_MOVE_NOT_REVIEWED",)
    assert (vault / "wiki/inbox/chassis.md").is_file()
    stale = txn.plan([{**operation, "base_hash": "0" * 64}], actor="human")[1]
    assert stale and str(stale[0]).startswith("TXN_BASE_HASH_STALE")
    missing = txn.plan([{**operation, "source": "wiki/inbox/gone.md"}], actor="human")[1]
    assert missing and str(missing[0]).startswith("LAYOUT_MOVE_SOURCE_ABSENT")
