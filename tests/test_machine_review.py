"""M10c: a decision model may review, and its ceiling is Silver."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

import pytest

from assay_wiki.domain.cases import CaseBase, Evidence
from assay_wiki.modules.machinereview.module import (
    _machine_posture_command,
    _machine_review_command,
    _machine_verdicts_command,
)
from tests.conftest import module_of, request_for
from tests.test_triage import open_apply_cases

NL = chr(10)


def machine(chassis: Any) -> Any:
    return module_of(chassis, "machinereview")


def trust(chassis: Any) -> Any:
    return module_of(chassis, "trust")


def review(chassis: Any) -> Any:
    return module_of(chassis, "review")


def submit(chassis: Any, vault: Path, payload: Any, name: str = "verdict.json") -> Any:
    path = vault.parent / ("verdict-" + vault.name + "-" + name)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return machine(chassis).review(str(path))


def verdict_for(case: Any, **options: Any) -> dict[str, Any]:
    name = str(options.pop("model", "reviewmodel"))
    version = str(options.pop("version", "1.0"))
    return {
        "schema_version": "1",
        "case_id": case.case_id,
        "revision": int(options.pop("revision", case.revision)),
        "etag": str(options.pop("etag", case.etag)),
        "verdict": str(options.pop("verdict", "accept")),
        "confidence": float(options.pop("confidence", 0.7)),
        "rationale": str(options.pop("rationale", "the excerpt matches the capture")),
        "model": {"name": name, "version": version},
        "invoker": str(options.pop("invoker", "host")),
    }


def open_case(chassis: Any, kind: str, target: str, reason: str) -> Any:
    return review(chassis).open(
        kind,
        target,
        reason,
        (Evidence(kind="hash", hash="a" * 64, locator=target),),
        CaseBase(bundle_fingerprint="b" * 64),
    )


def verdict_records(chassis: Any) -> tuple[Any, ...]:
    return tuple(machine(chassis).verdicts())


def tier_of(chassis: Any, path: str) -> str:
    report = trust(chassis).report()
    for item in report.notes:
        if str(item["path"]) == path:
            return str(item["tier"])
    return ""


def test_a_verdict_reads_the_note_it_decides_not_the_whole_layer(
    chassis: Any, vault: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reviewer asks the trust layer for one note; it never re-scans the knowledge layer."""
    cases = open_apply_cases(chassis, vault, count=1)
    folder = vault / "wiki" / "inbox"
    folder.mkdir(parents=True, exist_ok=True)
    for index in range(1, 12):
        (folder / f"other-{index}.md").write_text(f"# Other {index}" + NL, encoding="utf-8")
    trust_module = trust(chassis)
    scans: list[int] = []
    original = trust_module.report

    def counting() -> Any:
        scans.append(1)
        return original()

    monkeypatch.setattr(trust_module, "report", counting)
    result = submit(chassis, vault, verdict_for(cases[0]))
    assert result.kind == "applied", result.codes
    assert "MACHINE_TIER_APPLIED" in result.codes
    assert scans == [], "one verdict must not re-scan every note to learn one note's tier"


def test_a_machine_accept_lands_silver_with_the_model_named(chassis: Any, vault: Path) -> None:
    cases = open_apply_cases(chassis, vault, count=1)
    result = submit(chassis, vault, verdict_for(cases[0]))
    assert result.kind == "applied"
    assert "MACHINE_APPLIED" in result.codes
    assert "MACHINE_TIER_APPLIED" in result.codes
    assert result.verdict_id.startswith("mv-")
    note = vault / "wiki" / "inbox" / "note-0.md"
    assert note.is_file()
    assert tier_of(chassis, "wiki/inbox/note-0.md") == "silver"
    assert "tier: silver" in note.read_text(encoding="utf-8")
    records = verdict_records(chassis)
    assert len(records) == 1
    record = records[0]
    assert record["outcome"] == "applied"
    assert record["model"] == {"name": "reviewmodel", "version": "1.0"}
    assert record["decision_id"].startswith("dc-")
    assert record["receipt_id"].startswith("rt-")
    assert record["tier_before"] == "bronze"
    assert record["tier_after"] == "silver"
    assert record["confidence"] == 0.7
    assert record["tier_actor"] == "machine:reviewmodel"
    assert record["tier_receipt_id"].startswith("rt-")
    assert module_of(chassis, "receipts").receipt(record["tier_receipt_id"]) is not None
    decided = review(chassis).case(cases[0].case_id)
    assert decided is not None and decided.state == "applied"
    path = vault.parent / ("verdict-" + vault.name + "-verdict.json")
    assert _machine_review_command(request_for(chassis, verdict_file=str(path))) == 10


def test_no_machine_path_reaches_gold(chassis: Any, vault: Path) -> None:
    cases = open_apply_cases(chassis, vault, count=1)
    submit(chassis, vault, verdict_for(cases[0]))
    refused = trust(chassis).change(
        "wiki/inbox/note-0.md", "gold", actor="machine:reviewmodel", actor_kind="machine"
    )
    assert refused.kind == "refused"
    assert "TRUST_CEILING_REACHED" in refused.codes
    assert tier_of(chassis, "wiki/inbox/note-0.md") == "silver"
    direct = trust(chassis).change("wiki/inbox/note-0.md", "gold", actor="alex", actor_kind="human")
    assert direct.kind == "refused", "Gold comes only from an attestation record"
    plan = trust(chassis).attest(["wiki/inbox/note-0.md"], tier="gold", actor="alex")
    gold = trust(chassis).apply_attestation(plan.plan_id, tier="gold", actor="alex")
    assert gold.kind == "recorded"
    assert tier_of(chassis, "wiki/inbox/note-0.md") == "gold"
    later = open_case(chassis, "proposal_hold", "wiki/inbox/note-0.md", "PROPOSAL_HELD")
    held = submit(chassis, vault, verdict_for(later), name="later.json")
    assert "MACHINE_CEILING_KEPT" in held.codes
    assert tier_of(chassis, "wiki/inbox/note-0.md") == "gold"


def test_a_hold_keeps_the_case_open_with_the_rationale(chassis: Any, vault: Path) -> None:
    cases = open_apply_cases(chassis, vault, count=1)
    payload = verdict_for(cases[0], verdict="hold", rationale="needs a second source")
    path = vault.parent / ("verdict-" + vault.name + "-hold.json")
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert _machine_review_command(request_for(chassis, verdict_file=str(path))) == 0
    result = machine(chassis).review(str(path))
    assert result.kind == "replay"
    assert result.codes == ("MACHINE_REPLAYED",)
    case = review(chassis).case(cases[0].case_id)
    assert case is not None and case.state == "open" and len(case.deferrals) == 1
    assert case.deferrals[0].note == "needs a second source"
    assert not (vault / "wiki" / "inbox" / "note-0.md").exists()
    assert verdict_records(chassis)[0]["outcome"] == "held"


def test_a_reject_closes_the_case_without_touching_trust(chassis: Any, vault: Path) -> None:
    cases = open_apply_cases(chassis, vault, count=1)
    result = submit(chassis, vault, verdict_for(cases[0], verdict="reject"))
    assert result.kind == "rejected"
    assert result.codes == ("MACHINE_REJECTED",)
    case = review(chassis).case(cases[0].case_id)
    assert case is not None and case.state == "closed"
    assert not (vault / "wiki" / "inbox" / "note-0.md").exists()
    assert verdict_records(chassis)[0]["outcome"] == "rejected"
    assert verdict_records(chassis)[0]["tier_after"] == ""


def test_disagreement_becomes_a_contradiction_case(chassis: Any, vault: Path) -> None:
    cases = open_apply_cases(chassis, vault, count=1)
    human = review(chassis).decide(cases[0].case_id, action="approve", actor="alex", note="yes")
    assert human.kind == "recorded"
    moved = review(chassis).case(cases[0].case_id)
    payload = verdict_for(
        cases[0],
        verdict="reject",
        revision=moved.revision,
        etag=moved.etag,
    )
    path = vault.parent / ("verdict-" + vault.name + "-clash.json")
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert _machine_review_command(request_for(chassis, verdict_file=str(path))) == 31
    result = machine(chassis).review(str(path))
    assert result.kind == "replay"
    assert result.codes == ("MACHINE_REPLAYED",)
    clashes = [item for item in review(chassis).cases() if item.kind == "contradiction"]
    assert len(clashes) == 1
    assert clashes[0].target == cases[0].target
    assert verdict_records(chassis)[0]["outcome"] == "disagreed"
    assert review(chassis).decision(human.decision.decision_id) is not None


def test_a_moved_case_is_refused_stale(chassis: Any, vault: Path) -> None:
    cases = open_apply_cases(chassis, vault, count=1)
    review(chassis).decide(cases[0].case_id, action="defer", actor="alex", note="wait")
    moved = review(chassis).case(cases[0].case_id)
    path = vault.parent / ("verdict-" + vault.name + "-stale.json")
    path.write_text(json.dumps(verdict_for(cases[0])), encoding="utf-8")
    assert _machine_review_command(request_for(chassis, verdict_file=str(path))) == 40
    result = machine(chassis).review(str(path))
    assert result.kind == "stale", "a stale verdict is re-evaluated, not replayed (C2-21)"
    assert moved is not None and len(moved.decision_ids) == 1
    assert review(chassis).decision(moved.decision_ids[0]).actor == "alex"
    assert verdict_records(chassis)[0]["outcome"] == "stale"


def test_human_only_case_types_are_refused(chassis: Any, vault: Path) -> None:
    clash = open_case(chassis, "collision", "wiki/inbox/clash.md", "IMPORT_COLLISION_HELD")
    result = submit(chassis, vault, verdict_for(clash))
    assert result.kind == "refused"
    assert result.codes == ("MACHINE_HUMAN_ONLY",)
    after = review(chassis).case(clash.case_id)
    assert after is not None and after.state == "open" and after.decision_ids == ()
    assert verdict_records(chassis) == ()
    assert (
        _machine_review_command(
            request_for(
                chassis,
                verdict_file=str(vault.parent / ("verdict-" + vault.name + "-verdict.json")),
            )
        )
        == 20
    )


def test_replaying_the_same_verdict_is_a_no_op(chassis: Any, vault: Path) -> None:
    cases = open_apply_cases(chassis, vault, count=1)
    payload = verdict_for(cases[0])
    first = submit(chassis, vault, payload)
    assert first.kind == "applied"
    again = submit(chassis, vault, payload, name="same.json")
    assert again.kind == "replay"
    assert again.codes == ("MACHINE_REPLAYED",)
    assert again.verdict_id == first.verdict_id
    assert len(verdict_records(chassis)) == 1


def test_a_bad_payload_or_unknown_case_is_fatal(chassis: Any, vault: Path) -> None:
    cases = open_apply_cases(chassis, vault, count=1)
    broken = verdict_for(cases[0])
    del broken["model"]
    result = submit(chassis, vault, broken, name="broken.json")
    assert result.kind == "refused"
    assert result.codes == ("MACHINE_VERDICT_INVALID",)
    ghost = verdict_for(cases[0])
    ghost["case_id"] = "rc-" + "0" * 16
    missing = submit(chassis, vault, ghost, name="ghost.json")
    assert missing.kind == "refused"
    assert missing.codes == ("MACHINE_CASE_UNKNOWN",)
    assert verdict_records(chassis) == ()


def test_a_disabled_reviewer_does_zero_work(chassis: Any, vault: Path) -> None:
    cases = open_apply_cases(chassis, vault, count=1)
    before = len(review(chassis).cases())
    module = machine(chassis)
    module.set_enabled(False)
    try:
        result = submit(chassis, vault, verdict_for(cases[0]))
        assert result.kind == "disabled"
        assert result.codes == ("MACHINE_DISABLED",)
        assert verdict_records(chassis) == ()
        assert len(review(chassis).cases()) == before
        assert review(chassis).case(cases[0].case_id).decision_ids == ()
        posture = module.posture()
        assert posture["enabled"] is False
        assert posture["verdicts"] == 0
        assert _machine_posture_command(request_for(chassis)) == 0
    finally:
        module.set_enabled(True)


def test_the_model_budget_is_a_bound(chassis: Any, vault: Path) -> None:
    cases = open_apply_cases(chassis, vault, count=3)
    payload = {"verdicts": [verdict_for(item) for item in cases]}
    module = machine(chassis)
    saved = module.rules()
    module.set_rules(dataclasses.replace(saved, max_per_run=2))
    try:
        result = submit(chassis, vault, payload)
        assert result.kind == "held"
        assert result.codes == ("MACHINE_SCOPE_EXCEEDED",)
        assert verdict_records(chassis) == ()
        assert all(len(review(chassis).case(item.case_id).decision_ids) == 0 for item in cases)
        assert (
            _machine_review_command(
                request_for(
                    chassis,
                    verdict_file=str(vault.parent / ("verdict-" + vault.name + "-verdict.json")),
                )
            )
            == 31
        )
    finally:
        module.set_rules(saved)


def test_the_verdict_ledger_is_readable(chassis: Any, vault: Path) -> None:
    cases = open_apply_cases(chassis, vault, count=1)
    applied = submit(chassis, vault, verdict_for(cases[0]))
    assert applied.kind == "applied"
    assert _machine_verdicts_command(request_for(chassis)) == 0
    posture = machine(chassis).posture()
    assert posture["enabled"] is True
    assert posture["verdicts"] == 1
    assert posture["ceiling"] == "silver"
    assert posture["budget"] >= 1


def test_a_tampered_verdict_record_is_named_not_trusted(chassis: Any, vault: Path) -> None:
    cases = open_apply_cases(chassis, vault, count=1)
    applied = submit(chassis, vault, verdict_for(cases[0]))
    assert applied.kind == "applied"
    folder = vault / "data" / "machine" / "verdicts"
    path = sorted(folder.glob("*.json"))[0]
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["outcome"] = "invented"
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert machine(chassis).broken() == (path.name,)
    assert machine(chassis).verdicts() == ()
    names = [check.name for check in machine(chassis).diagnostics()]
    assert "machine-records" in names
    assert _machine_verdicts_command(request_for(chassis)) == 10
