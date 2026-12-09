"""A decision keeps the derived views current (spec 0010, D-13)."""

from __future__ import annotations

from typing import Any

from assay_wiki.domain.cases import CaseBase, Evidence
from tests.conftest import module_of


def current(chassis: Any) -> bool:
    fresh, _codes, _data = module_of(chassis, "projections").status()
    return bool(fresh)


def opened(chassis: Any, target: str = "raw/note.md") -> Any:
    """Open a drift case, then bring the views up to date so only the decision can move them."""
    case = module_of(chassis, "review").open(
        "drift",
        target,
        "SOURCE_DRIFT",
        (Evidence(kind="locator", hash="e" * 64, locator="raw/note.md"),),
        CaseBase(bundle_fingerprint="b" * 64),
    )
    module_of(chassis, "projections").rebuild()
    assert current(chassis)
    return case


def test_a_reject_leaves_the_views_current(chassis: Any) -> None:
    case = opened(chassis)
    result = module_of(chassis, "review").decide(case.case_id, action="reject", actor="alex")
    assert result.kind == "recorded"
    assert result.case.state == "closed"
    assert current(chassis)


def test_an_approve_and_a_defer_leave_the_views_current(chassis: Any) -> None:
    review = module_of(chassis, "review")
    first = opened(chassis)
    approved = review.decide(first.case_id, action="approve", actor="alex")
    assert approved.kind == "recorded"
    assert current(chassis)
    second = opened(chassis, "raw/other.md")
    deferred = review.decide(second.case_id, action="defer", actor="alex", note="later")
    assert deferred.kind == "recorded"
    assert current(chassis)


def test_a_stale_revision_leaves_the_views_current(chassis: Any) -> None:
    case = opened(chassis)
    result = module_of(chassis, "review").decide(
        case.case_id, action="reject", revision=case.revision + 5, actor="alex"
    )
    assert result.kind == "stale"
    assert module_of(chassis, "review").case(case.case_id).state == "stale"
    assert current(chassis)


def test_a_refused_decision_writes_no_view(chassis: Any) -> None:
    case = opened(chassis)
    projections = module_of(chassis, "projections")
    before = projections.stored()
    refused = module_of(chassis, "review").decide(case.case_id, action="no_such_action")
    assert refused.kind == "refused"
    assert projections.stored() == before
