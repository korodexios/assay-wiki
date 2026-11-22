"""M10e: retirement is a tombstone and a reviewed mutation; deletion is destructive."""

from __future__ import annotations

import dataclasses
import hashlib
from pathlib import Path
from typing import Any

from assay_wiki.modules.retirement.module import (
    _retirement_apply_command,
    _retirement_list_command,
    _retirement_purge_command,
    _retirement_restore_command,
    _retirement_retire_command,
)
from tests.conftest import module_of, request_for
from tests.test_decisions import decide, review

NL = chr(10)


def retirement(chassis: Any) -> Any:
    return module_of(chassis, "retirement")


def write_note(vault: Path, rel: str, text: str) -> Path:
    path = vault / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def pair(vault: Path) -> tuple[Path, Path]:
    """A note and another note that links it."""
    target = write_note(
        vault,
        "wiki/topics/chassis.md",
        "# Chassis" + NL + NL + "Read-only and centrally maintained." + NL,
    )
    linking = write_note(
        vault,
        "wiki/topics/kit.md",
        "# Kit" + NL + NL + "See [the chassis](chassis.md) for the boundary." + NL,
    )
    return target, linking


def retire_pair(chassis: Any, vault: Path) -> Any:
    """Put the pair on disk when it is missing, then queue the retirement."""
    if not (vault / "wiki/topics/chassis.md").is_file():
        pair(vault)
    queued = retirement(chassis).retire(
        "wiki/topics/chassis.md", reason="superseded by the layer contract", actor="alex"
    )
    assert queued.kind == "queued"
    return queued


def approve(chassis: Any, case_id: str) -> Any:
    decision = decide(chassis, case_id, action="approve", actor="alex")
    assert decision.kind == "recorded"
    return decision.decision.decision_id


def test_retirement_is_a_reviewed_mutation(chassis: Any, vault: Path) -> None:
    target, _linking = pair(vault)
    queued = retire_pair(chassis, vault)
    assert queued.codes == ("RETIRE_QUEUED", "RETIRE_BACKLINKS_FOUND")
    assert queued.data["retention"] == "retired_notes"
    assert queued.data["backlinks"] == ["wiki/topics/kit.md"]
    assert queued.data["tier"] == "bronze"
    cases = [item for item in review(chassis).cases() if item.kind == "retirement"]
    assert len(cases) == 1 and cases[0].case_id == queued.case_id
    assert target.is_file() and not (vault / "wiki/.retired").exists()
    assert (
        _retirement_retire_command(
            request_for(chassis, path="wiki/topics/chassis.md", reason="again", actor="alex")
        )
        == 31
    )

    approve(chassis, queued.case_id)
    applied = retirement(chassis).apply(queued.plan_id, actor="alex")
    assert applied.kind == "applied", applied.codes
    assert not target.exists()
    tomb = vault / "wiki/.retired/topics/chassis.md"
    assert tomb.is_file() and tomb.read_text(encoding="utf-8").startswith("# Chassis")
    record = retirement(chassis).records()[0]
    assert record["path"] == "wiki/topics/chassis.md"
    assert record["tombstone"] == "wiki/.retired/topics/chassis.md"
    assert record["transaction_id"].startswith("tx-")
    assert record["receipt_id"].startswith("rt-")
    assert record["case_id"] == queued.case_id
    assert record["state"] == "retired"
    assert _retirement_list_command(request_for(chassis)) == 0
    assert (
        _retirement_apply_command(request_for(chassis, plan_id=queued.plan_id, actor="alex")) == 10
    )


def test_derived_views_follow_the_move(chassis: Any, vault: Path) -> None:
    pair(vault)
    queued = retire_pair(chassis, vault)
    approve(chassis, queued.case_id)
    retirement(chassis).apply(queued.plan_id, actor="alex")
    projections = module_of(chassis, "projections")
    assert "wiki/topics/chassis.md" not in projections.index_note()
    assert [item.path for item in projections.note_entries()] == ["wiki/topics/kit.md"]
    _codes, findings = projections.lint()
    assert any("chassis.md" in str(item) for item in findings), findings


def test_trust_follows_the_note_through_retirement(chassis: Any, vault: Path) -> None:
    target, _linking = pair(vault)
    trust = module_of(chassis, "trust")
    plan = trust.attest(["wiki/topics/chassis.md"], tier="gold", actor="alex")
    raised = trust.apply_attestation(plan.plan_id, tier="gold", actor="alex")
    assert raised.kind == "recorded", raised.codes
    queued = retire_pair(chassis, vault)
    approve(chassis, queued.case_id)
    retirement(chassis).apply(queued.plan_id, actor="alex")
    assert retirement(chassis).records()[0]["tier"] == "gold"
    restored = retirement(chassis).restore("wiki/topics/chassis.md", actor="alex")
    assert restored.kind == "restored", restored.codes
    text = target.read_text(encoding="utf-8")
    assert target.is_file() and "# Chassis" in text and "tier: gold" in text
    report = trust.report()
    entry = {str(item["path"]): item for item in report.notes}["wiki/topics/chassis.md"]
    assert entry["tier"] == "gold"
    assert entry["state"] == "current"


def test_undo_is_compensation_not_a_rewrite(chassis: Any, vault: Path) -> None:
    target, _linking = pair(vault)
    text = target.read_text(encoding="utf-8")
    queued = retire_pair(chassis, vault)
    approve(chassis, queued.case_id)
    retirement(chassis).apply(queued.plan_id, actor="alex")
    restored = retirement(chassis).restore("wiki/topics/chassis.md", actor="alex")
    assert restored.kind == "restored"
    assert restored.codes == ("RETIRE_RESTORED",)
    assert target.read_text(encoding="utf-8") == text
    assert digest(target.read_text(encoding="utf-8")) == digest(text)
    assert retirement(chassis).records()[0]["state"] == "restored"
    again = retirement(chassis).restore("wiki/topics/chassis.md", actor="alex")
    assert again.kind == "nothing"
    assert again.codes == ("RETIRE_NOT_RETIRED",)
    assert (
        _retirement_restore_command(
            request_for(chassis, path="wiki/topics/chassis.md", actor="alex")
        )
        == 10
    )

    queued = retire_pair(chassis, vault)
    approve(chassis, queued.case_id)
    retirement(chassis).apply(queued.plan_id, actor="alex")
    write_note(vault, "wiki/topics/chassis.md", "# Occupied" + NL)
    blocked = retirement(chassis).restore("wiki/topics/chassis.md", actor="alex")
    assert blocked.kind == "occupied"
    assert blocked.codes == ("RETIRE_PATH_OCCUPIED",)
    assert (vault / "wiki/topics/chassis.md").read_text(encoding="utf-8") == "# Occupied" + NL
    assert (vault / "wiki/.retired/topics/chassis.md").is_file()


def test_the_plan_id_is_consent(chassis: Any, vault: Path) -> None:
    queued = retire_pair(chassis, vault)
    approve(chassis, queued.case_id)
    first = retirement(chassis).apply(queued.plan_id, actor="alex")
    assert first.kind == "applied"
    again = retirement(chassis).apply(queued.plan_id, actor="alex")
    assert again.kind == "replayed"
    assert again.codes == ("RETIRE_REPLAYED",)
    assert again.retirement_id == first.retirement_id
    assert _retirement_apply_command(request_for(chassis, plan_id="0" * 64, actor="alex")) == 20

    pair(vault)
    moved = retirement(chassis).retire("wiki/topics/kit.md", reason="folded", actor="alex")
    write_note(vault, "wiki/topics/kit.md", "# Kit" + NL + NL + "Changed after the preview." + NL)
    stale = retirement(chassis).apply(moved.plan_id, actor="alex")
    assert stale.kind == "stale"
    assert stale.codes == ("RETIRE_STALE",)
    assert (vault / "wiki/topics/kit.md").is_file()
    assert (
        _retirement_apply_command(request_for(chassis, plan_id=moved.plan_id, actor="alex")) == 40
    )


def test_an_unapproved_retirement_is_held(chassis: Any, vault: Path) -> None:
    queued = retire_pair(chassis, vault)
    held = retirement(chassis).apply(queued.plan_id, actor="alex")
    assert held.kind == "held"
    assert held.codes == ("RETIRE_HELD",)
    assert (vault / "wiki/topics/chassis.md").is_file()
    assert (
        _retirement_apply_command(request_for(chassis, plan_id=queued.plan_id, actor="alex")) == 31
    )


def test_hard_deletion_is_destructive(chassis: Any, vault: Path) -> None:
    queued = retire_pair(chassis, vault)
    approve(chassis, queued.case_id)
    applied = retirement(chassis).apply(queued.plan_id, actor="alex")
    assert applied.kind == "applied", applied.codes
    planned = retirement(chassis).purge()
    assert planned.kind == "planned"
    assert planned.data["tombstones"] == ["wiki/.retired/topics/chassis.md"]
    assert _retirement_purge_command(request_for(chassis)) == 0
    refused = retirement(chassis).purge(
        plan=planned.plan_id, apply=True, confirmed=False, actor="alex"
    )
    assert refused.kind == "refused"
    assert refused.codes == ("RETIRE_UNCONFIRMED",)
    assert (vault / "wiki/.retired/topics/chassis.md").is_file()
    assert (
        _retirement_purge_command(
            request_for(chassis, plan_id=planned.plan_id, apply=True, actor="alex")
        )
        == 20
    )
    purged = retirement(chassis).purge(
        plan=planned.plan_id, apply=True, confirmed=True, actor="alex"
    )
    assert purged.kind == "purged"
    assert purged.codes == ("RETIRE_PURGED",)
    assert not (vault / "wiki/.retired/topics/chassis.md").exists()
    assert retirement(chassis).records()[0]["state"] == "purged"
    lost = retirement(chassis).restore("wiki/topics/chassis.md", actor="alex")
    assert lost.kind == "undo_refused"
    assert lost.codes == ("RETIRE_UNDO_REFUSED",)
    assert _retirement_purge_command(request_for(chassis)) == 10


def test_a_purge_never_touches_live_knowledge(chassis: Any, vault: Path) -> None:
    target, linking = pair(vault)
    planned = retirement(chassis).purge()
    assert planned.kind == "nothing"
    assert planned.codes == ("RETIRE_NOT_RETIRED",)
    assert _retirement_list_command(request_for(chassis)) == 10
    queued = retire_pair(chassis, vault)
    approve(chassis, queued.case_id)
    retirement(chassis).apply(queued.plan_id, actor="alex")
    again = retirement(chassis).purge()
    assert again.kind == "planned"
    done = retirement(chassis).purge(plan=again.plan_id, apply=True, confirmed=True, actor="alex")
    assert done.kind == "purged"
    assert target.parent.is_dir() or not target.exists()
    assert linking.is_file()


def test_the_published_bound_bounds_one_retirement(chassis: Any, vault: Path) -> None:
    pair(vault)
    module = retirement(chassis)
    saved = module.rules()
    module.set_rules(dataclasses.replace(saved, max_notes_per_plan=0))
    try:
        held = module.retire("wiki/topics/chassis.md", reason="too many", actor="alex")
        assert held.kind == "held"
        assert held.codes == ("RETIRE_SCOPE_EXCEEDED",)
        assert (
            _retirement_retire_command(
                request_for(chassis, path="wiki/topics/chassis.md", reason="x", actor="alex")
            )
            == 31
        )
    finally:
        module.set_rules(saved)


def test_a_broken_tombstone_record_is_a_contract_failure(chassis: Any, vault: Path) -> None:
    pair(vault)
    queued = retire_pair(chassis, vault)
    approve(chassis, queued.case_id)
    retirement(chassis).apply(queued.plan_id, actor="alex")
    module = retirement(chassis)
    folder = module.folder()
    path = sorted(folder.glob("ret-*.json"))[0]
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace('"state": "retired"', '"state": "vanished"'), encoding="utf-8")
    assert module.records() == ()
    assert module.broken() == (path.name,)
    names = {check.name: check.severity for check in module.diagnostics()}
    assert names["retirement-records"].value == "error"
    assert _retirement_list_command(request_for(chassis)) == 20


def test_retiring_something_that_is_not_a_note_refuses(chassis: Any, vault: Path) -> None:
    refused = retirement(chassis).retire("wiki/topics/missing.md", reason="gone", actor="alex")
    assert refused.kind == "refused"
    assert refused.codes == ("RETIRE_CASE_UNKNOWN",)
    assert retirement(chassis).restore("wiki/topics/missing.md", actor="alex").kind == "nothing"
    assert (
        _retirement_retire_command(
            request_for(chassis, path="wiki/topics/missing.md", reason="gone", actor="alex")
        )
        == 20
    )
