"""M9: trust tiers are hash-bound metadata; Gold needs a human attestation.

Drift re-opens Review for the affected note only."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from assay_wiki.modules.trust.module import (
    _trust_attest_command,
    _trust_change_command,
    _trust_check_command,
    _trust_report_command,
)
from tests.conftest import module_of, request_for

NL = chr(10)


def trust(chassis: Any) -> Any:
    return module_of(chassis, "trust")


def write_note(vault: Path, rel: str, body: str) -> Path:
    path = vault / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def body_of(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---" + NL):
        return text
    end = text.index(NL + "---" + NL, 3) + len(NL + "---" + NL)
    return text[end:]


def edit_body(vault: Path, rel: str, body: str) -> Path:
    """A human edits the body and leaves the machine block where it is."""
    path = vault / rel
    text = path.read_text(encoding="utf-8")
    if text.startswith("---" + NL):
        end = text.index(NL + "---" + NL, 3) + len(NL + "---" + NL)
        path.write_text(text[:end] + body, encoding="utf-8")
    else:
        path.write_text(body, encoding="utf-8")
    return path


def by_path(report: Any) -> dict[str, dict[str, Any]]:
    return {str(item["path"]): item for item in report.notes}


def test_a_fresh_note_is_bronze(chassis: Any, vault: Path) -> None:
    empty = trust(chassis).report()
    assert empty.kind == "empty"
    assert _trust_report_command(request_for(chassis)) == 10

    path = write_note(vault, "wiki/inbox/chassis.md", "# Chassis" + NL + NL + "Read-only.  " + NL)
    before = path.read_bytes()
    report = trust(chassis).report()
    assert report.kind == "reported"
    assert "TRUST_REPORTED" in report.codes
    assert "TRUST_TIER_DEFAULTED" in report.codes
    item = by_path(report)["wiki/inbox/chassis.md"]
    assert item["tier"] == "bronze"
    assert item["state"] == "defaulted"
    assert item["provenance"]["origin"] == "unknown"
    assert item["provenance"]["sources"] == []
    assert path.read_bytes() == before, "a report writes nothing"
    assert _trust_report_command(request_for(chassis)) == 0


def test_a_machine_reviewer_caps_at_silver(chassis: Any, vault: Path) -> None:
    path = write_note(vault, "wiki/inbox/chassis.md", "# Chassis" + NL + NL + "Read-only." + NL)
    body = body_of(path)
    raised = trust(chassis).change(
        "wiki/inbox/chassis.md",
        "silver",
        actor="reviewer-1",
        actor_kind="machine",
    )
    assert raised.kind == "applied"
    assert "TRUST_TIER_CURRENT" in raised.codes
    text = path.read_text(encoding="utf-8")
    assert "tier: silver" in text
    assert digest(body_of(path)) == digest(body), "the body is untouched"

    refused = trust(chassis).change(
        "wiki/inbox/chassis.md",
        "gold",
        actor="reviewer-1",
        actor_kind="machine",
    )
    assert refused.kind == "refused"
    assert refused.codes == ("TRUST_CEILING_REACHED",)
    assert path.read_text(encoding="utf-8") == text
    assert (
        _trust_change_command(
            request_for(
                chassis,
                path="wiki/inbox/chassis.md",
                tier="gold",
                actor="reviewer-1",
                actor_kind="machine",
            )
        )
        == 20
    )


def test_a_human_attestation_makes_gold(chassis: Any, vault: Path) -> None:
    first = write_note(vault, "wiki/inbox/one.md", "# One" + NL + NL + "First note." + NL)
    second = write_note(vault, "wiki/topics/two.md", "# Two" + NL + NL + "Second note." + NL)
    before = (first.read_bytes(), second.read_bytes())
    plan = trust(chassis).attest(
        ["wiki/inbox/one.md", "wiki/topics/two.md"], tier="gold", actor="alex"
    )
    assert plan.kind == "previewed"
    assert len(plan.plan_id) == 64
    assert {str(item["path"]) for item in plan.notes} == {
        "wiki/inbox/one.md",
        "wiki/topics/two.md",
    }
    assert (first.read_bytes(), second.read_bytes()) == before, "a preview writes nothing"

    applied = trust(chassis).apply_attestation(plan.plan_id, tier="gold", actor="alex")
    assert applied.kind == "recorded"
    assert applied.attestation_id.startswith("at-")
    assert applied.receipts and all(str(item).startswith("rt-") for item in applied.receipts)
    for path in (first, second):
        text = path.read_text(encoding="utf-8")
        assert "tier: gold" in text
        assert applied.attestation_id in text
    records = list((vault / "data" / "trust" / "attestations").glob("*.json"))
    assert len(records) == 1
    durable = json.loads(records[0].read_text(encoding="utf-8"))
    assert durable["tier"] == "gold"
    assert durable["actor"] == "alex"
    assert len(durable["notes"]) == 2

    report = trust(chassis).report()
    assert all(item["tier"] == "gold" and item["state"] == "current" for item in report.notes)
    assert "TRUST_TIER_CURRENT" in report.codes


def test_an_edited_gold_note_goes_stale(chassis: Any, vault: Path) -> None:
    kept = write_note(vault, "wiki/inbox/kept.md", "# Kept" + NL + NL + "Unchanged." + NL)
    moved = write_note(vault, "wiki/inbox/moved.md", "# Moved" + NL + NL + "Was this." + NL)
    assert moved.is_file()
    plan = trust(chassis).attest(
        ["wiki/inbox/kept.md", "wiki/inbox/moved.md"], tier="gold", actor="alex"
    )
    trust(chassis).apply_attestation(plan.plan_id, tier="gold", actor="alex")
    edit_body(vault, "wiki/inbox/moved.md", "# Moved" + NL + NL + "Now this." + NL)

    report = trust(chassis).report()
    items = by_path(report)
    assert items["wiki/inbox/moved.md"]["tier"] == "gold"
    assert items["wiki/inbox/moved.md"]["state"] == "stale"
    assert items["wiki/inbox/kept.md"]["state"] == "current"
    assert "TRUST_TIER_STALE" in report.codes

    drift = trust(chassis).check()
    assert drift.kind == "drift"
    assert drift.codes == ("TRUST_CHANGE_QUEUED",)
    assert _trust_check_command(request_for(chassis)) == 31
    cases = [item for item in module_of(chassis, "review").cases() if item.kind == "trust_change"]
    assert len(cases) == 1
    assert cases[0].target == "wiki/inbox/moved.md"
    assert kept.read_bytes().startswith(b"---" + NL.encode("utf-8"))


def test_a_corpus_keeps_its_tier(chassis: Any, vault: Path) -> None:
    paths = [f"wiki/topics/note-{index}.md" for index in range(7)]
    for index, rel in enumerate(paths):
        write_note(vault, rel, f"# Note {index}" + NL + NL + "Body." + NL)
    plan = trust(chassis).attest(paths, tier="gold", actor="alex")
    applied = trust(chassis).apply_attestation(plan.plan_id, tier="gold", actor="alex")
    assert applied.kind == "recorded"
    edit_body(vault, "wiki/topics/note-3.md", "# Note 3" + NL + NL + "Edited." + NL)

    items = by_path(trust(chassis).report())
    stale = [item for item in items.values() if item["state"] == "stale"]
    assert len(stale) == 1
    assert stale[0]["path"] == "wiki/topics/note-3.md"
    assert sum(1 for item in items.values() if item["tier"] == "gold") == 7


def test_an_attestation_crosses_the_batch_boundary(chassis: Any, vault: Path) -> None:
    """T-10: 45 notes under max_operations=20 is three receipts and one attestation."""
    paths = []
    for index in range(45):
        relative = f"wiki/inbox/n{index:02d}.md"
        write_note(vault, relative, f"# Note {index}" + NL + NL + "Body." + NL)
        paths.append(relative)
    assert module_of(chassis, "txn").max_operations() == 20

    plan = trust(chassis).attest(paths, tier="gold", actor="alex")
    assert plan.kind == "previewed", plan.codes
    applied = trust(chassis).apply_attestation(plan.plan_id, tier="gold", actor="alex")
    assert applied.kind == "recorded", applied.codes
    assert len(applied.receipts) >= 3, applied.receipts
    assert len(set(applied.receipts)) == len(applied.receipts)

    records = trust(chassis).attestations()
    assert len(records) == 1
    assert len(records[0]["notes"]) == 45
    assert sorted(str(item) for item in records[0]["receipts"]) == sorted(applied.receipts)

    ledger = [str(item.subject) for item in module_of(chassis, "receipts").receipts()]
    assert len([name for name in ledger if name.startswith("attest:")]) == len(applied.receipts)

    report = trust(chassis).report()
    assert report.data["tiers"] == {"gold": 45}
    assert all(str(item["state"]) == "current" for item in report.notes)

    before = sorted(path.name for path in (vault / "data" / "trust").rglob("*.json"))
    again = trust(chassis).apply_attestation(plan.plan_id, tier="gold", actor="alex")
    assert again.kind == "nothing"
    assert again.attestation_id == applied.attestation_id
    assert sorted(path.name for path in (vault / "data" / "trust").rglob("*.json")) == before
    assert len(module_of(chassis, "receipts").receipts()) == len(ledger)


def test_an_attestation_leaves_the_derived_views_honest(chassis: Any, vault: Path) -> None:
    """T-11: an apply outside the sweep still leaves projections and the activity log current."""
    write_note(vault, "wiki/inbox/chassis.md", "# Chassis" + NL + NL + "Read-only." + NL)
    plan = trust(chassis).attest(["wiki/inbox/chassis.md"], tier="gold", actor="alex")
    applied = trust(chassis).apply_attestation(plan.plan_id, tier="gold", actor="alex")
    assert applied.kind == "recorded", applied.codes

    projections = module_of(chassis, "projections")
    current, codes, _data = projections.status()
    assert current is True, codes
    assert (vault / "data" / "projections" / "catalog.json").is_file()
    assert (vault / "data" / "projections" / "counts.json").is_file()
    log = vault / "data" / "activity" / "activity.log"
    assert log.is_file()
    assert applied.receipts[0] in log.read_text(encoding="utf-8")
    assert projections.rebuild().kind == "unchanged"


def test_an_attestation_follows_a_reviewed_move(chassis: Any, vault: Path) -> None:
    """T-9: the grant names the note, not the folder, so a reviewed move does not orphan it."""
    from assay_wiki.domain import trust as tr
    from tests.test_decisions import decide

    text = "# Chassis" + NL + NL + "Read-only and centrally maintained." + NL
    write_note(vault, "wiki/inbox/chassis.md", text)
    plan = trust(chassis).attest(["wiki/inbox/chassis.md"], tier="gold", actor="alex")
    applied = trust(chassis).apply_attestation(plan.plan_id, tier="gold", actor="alex")
    assert applied.kind == "recorded", applied.codes

    queued = module_of(chassis, "layout").reorganize(
        "wiki/inbox/chassis.md", "wiki/topics/chassis.md", actor="alex"
    )
    assert queued.kind == "queued", queued.codes
    decision = decide(chassis, queued.case_id, action="approve", actor="alex")
    assert decision.kind == "recorded", decision.codes
    moved = module_of(chassis, "txn").apply_decision(decision.decision.decision_id)
    assert moved.kind == "applied", moved.codes
    assert "LAYOUT_MOVE_IDENTITY_KEPT" in moved.codes

    edges = tr.move_edges(module_of(chassis, "receipts").receipts())
    aliases = tr.path_aliases(edges, "wiki/topics/chassis.md")
    assert "wiki/inbox/chassis.md" in aliases

    records = trust(chassis).attestations()
    hits = tr.attestations_for_path(records, "wiki/topics/chassis.md", aliases)
    assert [str(item["attestation_id"]) for item in hits] == [applied.attestation_id]

    live = digest(body_of(vault / "wiki" / "topics" / "chassis.md"))
    events, current = tr.verification_leg(records, "wiki/topics/chassis.md", live, aliases)
    assert current is True
    assert len(events) == 1 and events[0]["current"] is True

    entry = by_path(trust(chassis).report())["wiki/topics/chassis.md"]
    assert entry["tier"] == "gold"
    assert entry["state"] == "current"
    assert entry["provenance"]["attestation_current"] is True
    assert [item["attestation_id"] for item in entry["provenance"]["verification"]] == [
        applied.attestation_id
    ]

    stored = json.loads(
        (vault / "data" / "trust" / "attestations" / f"{applied.attestation_id}.json").read_text(
            encoding="utf-8"
        )
    )
    assert [str(item["path"]) for item in stored["notes"]] == ["wiki/inbox/chassis.md"], (
        "the durable grant is history: the ledger resolves it, the record is never rewritten"
    )


def test_a_stale_plan_id_is_refused(chassis: Any, vault: Path) -> None:
    path = write_note(vault, "wiki/inbox/one.md", "# One" + NL + NL + "First." + NL)
    plan = trust(chassis).attest(["wiki/inbox/one.md"], tier="gold", actor="alex")
    write_note(vault, "wiki/inbox/one.md", "# One" + NL + NL + "Changed after the preview." + NL)
    applied = trust(chassis).apply_attestation(plan.plan_id, tier="gold", actor="alex")
    assert applied.kind == "stale"
    assert applied.codes == ("TRUST_ATTESTATION_STALE",)
    assert not path.read_text(encoding="utf-8").startswith("---")
    assert not list((vault / "data" / "trust").rglob("*.json"))
    assert (
        _trust_attest_command(
            request_for(
                chassis, path="wiki/inbox/one.md", tier="gold", actor="alex", actor_kind="human"
            )
        )
        == 0
    )


def test_demotion_keeps_history(chassis: Any, vault: Path) -> None:
    path = write_note(vault, "wiki/inbox/one.md", "# One" + NL + NL + "First." + NL)
    body = body_of(path)
    plan = trust(chassis).attest(["wiki/inbox/one.md"], tier="gold", actor="alex")
    trust(chassis).apply_attestation(plan.plan_id, tier="gold", actor="alex")
    lowered = trust(chassis).change("wiki/inbox/one.md", "silver", actor="alex")
    assert lowered.kind == "applied"
    assert "tier: silver" in path.read_text(encoding="utf-8")
    assert digest(body_of(path)) == digest(body), "demotion never rewrites the body"
    assert list((vault / "data" / "trust" / "attestations").glob("*.json"))

    again = trust(chassis).change("wiki/inbox/one.md", "silver", actor="alex")
    assert again.kind == "nothing"
    assert again.codes == ("TRUST_TIER_UNCHANGED",)


def test_a_malformed_block_is_named_not_guessed(chassis: Any, vault: Path) -> None:
    path = write_note(
        vault,
        "wiki/inbox/broken.md",
        "---"
        + NL
        + "assay:"
        + NL
        + "  tier: gold"
        + NL
        + "  bound_hash: nope"
        + NL
        + "---"
        + NL
        + NL
        + "Body."
        + NL,
    )
    report = trust(chassis).report()
    item = by_path(report)["wiki/inbox/broken.md"]
    assert item["tier"] == "unknown"
    assert item["state"] == "unknown"
    assert "TRUST_FRONT_MATTER_INVALID" in report.codes
    assert "TRUST_TIER_UNKNOWN" in report.codes

    refused = trust(chassis).change("wiki/inbox/broken.md", "silver", actor="alex")
    assert refused.kind == "refused"
    assert refused.codes == ("TRUST_FRONT_MATTER_INVALID",)
    assert (
        _trust_change_command(
            request_for(chassis, path="wiki/inbox/broken.md", tier="silver", actor="alex")
        )
        == 20
    )
    assert path.read_text(encoding="utf-8").count("bound_hash") == 1


def test_an_attestation_is_idempotent_and_honest_about_its_ceiling(
    chassis: Any, vault: Path
) -> None:
    write_note(vault, "wiki/inbox/one.md", "# One" + NL + NL + "First." + NL)
    plan = trust(chassis).attest(["wiki/inbox/one.md"], tier="gold", actor="alex")
    first = trust(chassis).apply_attestation(plan.plan_id, tier="gold", actor="alex")
    assert first.kind == "recorded"
    files = sorted(path.name for path in (vault / "data" / "trust").rglob("*.json"))
    replay = trust(chassis).apply_attestation(plan.plan_id, tier="gold", actor="alex")
    assert replay.kind == "nothing"
    assert replay.attestation_id == first.attestation_id
    assert sorted(path.name for path in (vault / "data" / "trust").rglob("*.json")) == files

    machine = trust(chassis).attest(
        ["wiki/inbox/one.md"], tier="gold", actor="reviewer-1", actor_kind="machine"
    )
    assert machine.kind == "refused"
    assert machine.codes == ("TRUST_CEILING_REACHED",)

    empty = trust(chassis).attest([], tier="gold", actor="alex")
    assert empty.kind == "nothing"
    assert empty.codes == ("TRUST_ATTESTATION_EMPTY",)
