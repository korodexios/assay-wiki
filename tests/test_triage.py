"""M10b: a backlog is cleared in plan-id-confirmed batches, never one case at a time."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

from assay_wiki.domain.cases import CaseBase, Evidence
from assay_wiki.modules.triage.module import (
    _triage_apply_command,
    _triage_batches_command,
    _triage_plan_command,
    _triage_queue_command,
)
from tests.conftest import module_of, request_for

NL = chr(10)
SENTENCE = "The chassis is read-only and centrally maintained."


def triage(chassis: Any) -> Any:
    return module_of(chassis, "triage")


def review(chassis: Any) -> Any:
    return module_of(chassis, "review")


def txn(chassis: Any) -> Any:
    return module_of(chassis, "txn")


def open_apply_cases(chassis: Any, vault: Path, count: int = 3) -> list[Any]:
    """Drive the spine to one open case per proposal, all in one creation root."""
    from tests.test_proposal import page, payload_for, submit

    for index in range(count):
        (vault / "raw" / f"src-{index}.md").write_text(
            f"# Note {index}" + NL + NL + SENTENCE + NL, encoding="utf-8"
        )
    for index in range(count):
        module_of(chassis, "scan").rescan()
        module_of(chassis, "preflight").verdict()
        kind, assignment = module_of(chassis, "assignment").issue()
        assert kind in ("issued", "current") and assignment is not None, kind
        locator = f"src-{index}.md"
        source = next(item for item in assignment.sources if item.locator == locator)
        coverage = [
            {
                "candidate": item.locator,
                "disposition": "page" if item.locator == locator else "no_page",
                "reason": "one claim" if item.locator == locator else "answered elsewhere",
            }
            for item in assignment.sources
        ]
        payload = payload_for(
            assignment,
            source,
            pages=[page(source, target=f"wiki/inbox/note-{index}.md")],
            coverage=coverage,
        )
        result = submit(chassis, payload)
        assert result.kind == "accepted", result.codes
    cases = [item for item in review(chassis).cases() if item.state == "open"]
    assert len(cases) == count, [(item.kind, item.target) for item in cases]
    return cases


def open_case(chassis: Any, kind: str, target: str, reason: str) -> Any:
    """Open one case by hand: the shape a subsystem hands to Review."""
    return review(chassis).open(
        kind,
        target,
        reason,
        (Evidence(kind="hash", hash="a" * 64, locator=target),),
        CaseBase(bundle_fingerprint="b" * 64),
    )


def receipts(chassis: Any) -> tuple[Any, ...]:
    return tuple(module_of(chassis, "receipts").receipts())


def test_a_cluster_is_cleared_in_one_operation(chassis: Any, vault: Path) -> None:
    open_apply_cases(chassis, vault, count=3)
    plan = triage(chassis).plan()
    assert plan.kind == "planned"
    assert len(plan.plan_id) == 64
    assert len(plan.clusters) == 1
    cluster = plan.clusters[0]
    assert cluster["kind"] == "proposal_apply"
    assert cluster["lane"] == "knowledge"
    assert cluster["folder"] == "wiki/inbox"
    assert cluster["size"] == 3
    assert len(plan.items) == 3
    applied = triage(chassis).apply(plan.plan_id, action="approve", actor="alex")
    assert applied.kind == "applied"
    assert applied.batch_id.startswith("bt-")
    assert [item["outcome"] for item in applied.items] == ["applied", "applied", "applied"]
    assert len(receipts(chassis)) == 3
    for index in range(3):
        assert (vault / "wiki" / "inbox" / f"note-{index}.md").is_file()
    durable = sorted((vault / "data" / "triage" / "batches").glob("*.json"))
    assert len(durable) == 1
    payload = json.loads(durable[0].read_text(encoding="utf-8"))
    assert payload["plan_id"] == plan.plan_id
    assert payload["action"] == "approve"
    assert payload["actor"] == "alex"
    assert len(payload["items"]) == 3
    assert all(item["decision_id"].startswith("dc-") for item in payload["items"])
    assert all(item["receipt_id"].startswith("rt-") for item in payload["items"])
    assert review(chassis).case(plan.items[0]["case_id"]).state == "applied"


def test_replaying_a_batch_is_a_no_op(chassis: Any, vault: Path) -> None:
    open_apply_cases(chassis, vault, count=2)
    plan = triage(chassis).plan()
    first = triage(chassis).apply(plan.plan_id, action="approve", actor="alex")
    assert first.kind == "applied"
    again = triage(chassis).apply(plan.plan_id, action="approve", actor="alex")
    assert again.kind == "nothing"
    assert again.codes == ("TRIAGE_NOTHING_NEW",)
    assert again.batch_id == first.batch_id
    assert len(receipts(chassis)) == 2
    assert len(list((vault / "data" / "triage" / "batches").glob("*.json"))) == 1
    assert (
        _triage_apply_command(
            request_for(chassis, plan_id=plan.plan_id, action="approve", actor="alex")
        )
        == 10
    )


def test_a_moved_case_lands_stale_and_the_rest_land_applied(chassis: Any, vault: Path) -> None:
    cases = open_apply_cases(chassis, vault, count=3)
    plan = triage(chassis).plan()
    moved = plan.items[1]["case_id"]
    review(chassis).decide(moved, action="defer", actor="alex", note="not yet")
    applied = triage(chassis).apply(plan.plan_id, action="approve", actor="alex")
    assert applied.kind == "partial"
    assert "TRIAGE_ITEM_STALE" in applied.codes
    outcomes = [item["outcome"] for item in applied.items]
    assert outcomes.count("applied") == 2
    assert outcomes.count("stale") == 1
    assert len(receipts(chassis)) == 2
    assert review(chassis).case(moved).state == "stale"
    assert cases[1].case_id == moved
    second = triage(chassis).plan()
    assert second.kind == "empty"
    assert second.codes == ("TRIAGE_CLUSTER_EMPTY",)
    assert [item["case_id"] for item in second.exceptions] == [moved]
    assert second.exceptions[0]["why"] == "stale"


def test_exceptions_are_never_batched(chassis: Any, vault: Path) -> None:
    open_apply_cases(chassis, vault, count=2)
    clash = open_case(chassis, "collision", "wiki/inbox/clash.md", "IMPORT_COLLISION_HELD")
    plan = triage(chassis).plan()
    assert [item["case_id"] for item in plan.items] != [clash.case_id]
    assert clash.case_id not in {item["case_id"] for item in plan.items}
    assert [item["case_id"] for item in plan.exceptions] == [clash.case_id]
    assert plan.exceptions[0]["reason"] == "TRIAGE_EXCEPTION_QUEUED"
    applied = triage(chassis).apply(plan.plan_id, action="approve", actor="alex")
    assert applied.kind == "applied"
    assert review(chassis).case(clash.case_id).state == "open"
    queue = triage(chassis).queue()
    assert queue.kind == "queued"
    assert "TRIAGE_EXCEPTION_QUEUED" in queue.codes
    assert [item["case_id"] for item in queue.exceptions] == [clash.case_id]
    assert _triage_queue_command(request_for(chassis)) == 31


def test_the_batch_bound_is_honoured(chassis: Any, vault: Path) -> None:
    open_apply_cases(chassis, vault, count=3)
    module = triage(chassis)
    saved = module.rules()
    module.set_rules(dataclasses.replace(saved, batch_bound=2))
    try:
        first = module.plan()
        assert first.kind == "planned"
        assert len(first.items) == 2
        assert "TRIAGE_BATCH_TOO_LARGE" in first.codes
        assert module.apply(first.plan_id, action="approve", actor="alex").kind == "applied"
        second = module.plan()
        assert len(second.items) == 1
        assert "TRIAGE_BATCH_TOO_LARGE" not in second.codes
        assert module.apply(second.plan_id, action="approve", actor="alex").kind == "applied"
        assert len(receipts(chassis)) == 3
        assert len(list((vault / "data" / "triage" / "batches").glob("*.json"))) == 2
    finally:
        module.set_rules(saved)


def test_an_illegal_action_decides_nothing(chassis: Any, vault: Path) -> None:
    open_apply_cases(chassis, vault, count=2)
    plan = triage(chassis).plan()
    refused = triage(chassis).apply(plan.plan_id, action="resolve_rename_target", actor="alex")
    assert refused.kind == "refused"
    assert refused.codes == ("TRIAGE_ACTION_NOT_ALLOWED",)
    assert len(receipts(chassis)) == 0
    assert not (vault / "wiki" / "inbox" / "note-0.md").exists()
    assert (
        _triage_apply_command(
            request_for(chassis, plan_id=plan.plan_id, action="resolve_rename_target", actor="alex")
        )
        == 20
    )


def test_a_stale_plan_writes_nothing(chassis: Any, vault: Path) -> None:
    cases = open_apply_cases(chassis, vault, count=1)
    plan = triage(chassis).plan()
    review(chassis).decide(cases[0].case_id, action="reject", actor="alex")
    applied = triage(chassis).apply(plan.plan_id, action="approve", actor="alex")
    assert applied.kind == "stale"
    assert applied.codes == ("TRIAGE_PLAN_STALE",)
    assert len(receipts(chassis)) == 0
    assert not (vault / "data" / "triage").exists()
    unknown = triage(chassis).apply("f" * 64, action="approve", actor="alex")
    assert unknown.kind == "refused"
    assert unknown.codes == ("TRIAGE_PLAN_UNKNOWN",)


def test_risk_is_declared_and_deterministic(chassis: Any, vault: Path) -> None:
    open_apply_cases(chassis, vault, count=2)
    clash = open_case(chassis, "collision", "wiki/inbox/clash.md", "IMPORT_COLLISION_HELD")
    drift = open_case(chassis, "drift", "raw/src-0.md", "SOURCE_DRIFT")
    first = triage(chassis).plan()
    second = triage(chassis).plan()
    assert [item["case_id"] for item in first.items] == [item["case_id"] for item in second.items]
    assert first.plan_id == second.plan_id
    scores = {item["case_id"]: item["risk"] for item in first.exceptions}
    assert scores[clash.case_id] > scores[drift.case_id]
    deferred = review(chassis).decide(drift.case_id, action="defer", actor="alex", note="later")
    assert deferred.kind == "recorded"
    after = triage(chassis).plan()
    later = next(item for item in after.exceptions if item["case_id"] == drift.case_id)
    assert later["risk"] > scores[drift.case_id]


def test_the_batch_ledger_is_readable(chassis: Any, vault: Path) -> None:
    open_apply_cases(chassis, vault, count=2)
    plan = triage(chassis).plan()
    assert _triage_plan_command(request_for(chassis)) == 0
    applied = triage(chassis).apply(plan.plan_id, action="approve", actor="alex")
    assert applied.kind == "applied"
    records = triage(chassis).batches()
    assert len(records) == 1
    assert records[0]["batch_id"] == applied.batch_id
    assert _triage_batches_command(request_for(chassis)) == 0
    empty = triage(chassis).plan()
    assert empty.kind == "empty"
    assert empty.codes == ("TRIAGE_NO_CASES",)
    assert _triage_plan_command(request_for(chassis)) == 10
