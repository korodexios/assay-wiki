"""A notebook write keeps the derived views current (spec 0042, N-12)."""

from __future__ import annotations

from typing import Any

from tests.conftest import module_of


def current(chassis: Any) -> bool:
    fresh, _codes, _data = module_of(chassis, "projections").status()
    return bool(fresh)


def test_a_note_leaves_the_views_current(chassis: Any) -> None:
    module_of(chassis, "projections").rebuild()
    assert current(chassis)
    noted = module_of(chassis, "retrieval").note("scout-1", "Port", "The console listens on 8080.")
    assert noted.codes == ("RETR_NOTED",)
    assert current(chassis)


def test_a_retirement_and_a_replacement_leave_the_views_current(chassis: Any) -> None:
    retrieval = module_of(chassis, "retrieval")
    first = retrieval.note("scout-1", "Port", "The console listens on 8080.")
    second = retrieval.note("scout-1", "Host", "The console runs on host a.")
    module_of(chassis, "projections").rebuild()
    retired = retrieval.retire(first.data["path"], "scout-1", "wrong port")
    assert retired.codes == ("RETR_RETIRED",)
    assert current(chassis)
    replaced = retrieval.note(
        "scout-1", "Host", "The console runs on host b.", supersedes=second.data["path"]
    )
    assert replaced.codes == ("RETR_NOTED", "RETR_RETIRED")
    assert current(chassis)


def test_a_refused_note_writes_no_view(chassis: Any) -> None:
    projections = module_of(chassis, "projections")
    projections.rebuild()
    before = projections.stored()
    refused = module_of(chassis, "retrieval").note("../x", "Port", "text")
    assert refused.kind == "refused"
    assert projections.stored() == before
