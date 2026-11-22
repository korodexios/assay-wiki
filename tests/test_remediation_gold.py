"""Phases 1.6/1.7 of REMEDIATION_PLAN.md: the Gold boundary (AUDIT.md T-01..C2-04, MR-01)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from assay_wiki.domain import trust as tr
from assay_wiki.modules.trust.module import _trust_attest_command, _trust_change_command
from tests.conftest import module_of, request_for
from tests.test_machine_review import submit as submit_verdict
from tests.test_machine_review import verdict_for
from tests.test_trust import body_of, edit_body, trust, write_note

NL = chr(10)
PATH = "wiki/inbox/one.md"


def gold_note(chassis: Any, vault: Path, rel: str = PATH) -> Path:
    path = write_note(vault, rel, "# One" + NL + NL + "First." + NL)
    plan = trust(chassis).attest([rel], tier="gold", actor="alex")
    assert trust(chassis).apply_attestation(plan.plan_id, tier="gold", actor="alex").kind == (
        "recorded"
    )
    return path


def tier_state(chassis: Any, rel: str = PATH) -> tuple[str, str]:
    for item in trust(chassis).report().notes:
        if str(item["path"]) == rel:
            return str(item["tier"]), str(item["state"])
    return "", ""


def open_revise_case(chassis: Any, vault: Path, target: str) -> list[Any]:
    """Drive the spine to one open case whose proposal revises an existing note."""
    from assay_wiki.domain.transactions import hash_of
    from tests.test_proposal import page, payload_for, submit
    from tests.test_triage import SENTENCE

    (vault / "raw" / "src-0.md").write_text(
        "# Note 0" + NL + NL + SENTENCE + NL,
        encoding="utf-8",
    )
    module_of(chassis, "scan").rescan()
    module_of(chassis, "preflight").verdict()
    kind, assignment = module_of(chassis, "assignment").issue()
    assert kind in ("issued", "current") and assignment is not None, kind
    source = next(item for item in assignment.sources if item.locator == "src-0.md")
    coverage = [{"candidate": source.locator, "disposition": "page", "reason": "one claim"}]
    live = hash_of((vault / target).read_bytes())
    payload = payload_for(
        assignment,
        source,
        pages=[page(source, target=target, action="revise_note", base_hash=live)],
        coverage=coverage,
    )
    outcome = submit(chassis, payload)
    assert outcome.kind == "accepted", outcome.codes
    return [item for item in module_of(chassis, "review").cases() if item.state == "open"]


@pytest.mark.parametrize("kind", [None, "", "robot"])
def test_attest_and_change_need_an_explicit_actor_kind(
    chassis: Any, vault: Path, kind: str | None
) -> None:
    """T-01: a missing or invalid --actor-kind is refused, never defaulted to human."""
    path = write_note(vault, PATH, "# One" + NL + NL + "First." + NL)
    before = path.read_bytes()
    options: dict[str, Any] = {"actor": "alex", "tier": "gold", "path": [PATH]}
    if kind is not None:
        options["actor_kind"] = kind
    assert _trust_attest_command(request_for(chassis, **options)) != 0
    options["path"] = PATH
    assert _trust_change_command(request_for(chassis, **options)) != 0
    assert path.read_bytes() == before


def test_an_attest_preview_and_apply_with_an_explicit_human_kind_still_work(
    chassis: Any, vault: Path
) -> None:
    write_note(vault, PATH, "# One" + NL + NL + "First." + NL)
    options: dict[str, Any] = {
        "actor": "alex",
        "actor_kind": "human",
        "tier": "gold",
        "path": [PATH],
    }
    assert _trust_attest_command(request_for(chassis, **options)) == 0


def test_a_hand_written_gold_block_is_never_current_gold(chassis: Any, vault: Path) -> None:
    """C2-01: the block in the note text is a claim; only an attestation record makes Gold."""
    rules = trust(chassis).rules()
    body = "# One" + NL + NL + "First." + NL
    fields = {
        "tier": "gold",
        "attestation": "at-0123456789abcdef",
        "bound_hash": tr.body_hash(body),
        "origin": "human",
    }
    write_note(vault, PATH, tr.render_block(fields, rules) + body)
    tier, state = tier_state(chassis)
    assert (tier, state) != ("gold", "current")
    assert trust(chassis).tier_of(PATH) != "gold"


def test_change_to_gold_always_goes_through_an_attestation(chassis: Any, vault: Path) -> None:
    """C2-03: `trust change --tier gold` cannot make Gold without an attestation record."""
    write_note(vault, PATH, "# One" + NL + NL + "First." + NL)
    result = trust(chassis).change(PATH, "gold", actor="alex", actor_kind="human")
    assert result.kind == "refused"
    assert tier_state(chassis)[0] != "gold"
    assert not list((vault / "data" / "trust" / "attestations").glob("*.json"))


def test_a_rebind_cannot_turn_edited_gold_back_into_gold(chassis: Any, vault: Path) -> None:
    """C2-03: re-binding after an edit must not carry the old attestation onto new bytes."""
    gold_note(chassis, vault)
    edit_body(vault, PATH, "# One" + NL + NL + "Changed." + NL)
    operation, _codes = trust(chassis).rebind_operation(PATH)
    assert operation is not None
    assert "tier: gold" not in str(operation["body"])


def test_a_proposal_cannot_replace_the_trust_block(chassis: Any, vault: Path) -> None:
    """C2-01/C2-02: a revise_note from outside trust keeps the live block; the edit reads stale."""
    path = gold_note(chassis, vault)
    txn = module_of(chassis, "txn")
    result = txn.apply_operations(
        [
            {
                "action": "revise_note",
                "target": PATH,
                "base_hash": txn.live_hash(PATH),
                "body": "# One" + NL + NL + "Rewritten." + NL,
            }
        ],
        subject="test:phase16-revise",
        mode="reviewed",
        actor="alex",
    )
    assert result.kind == "applied", result.codes
    assert "tier: gold" in path.read_text(encoding="utf-8")
    assert tier_state(chassis) == ("gold", "stale")


def test_a_machine_accept_on_a_gold_note_holds_and_keeps_gold(chassis: Any, vault: Path) -> None:
    """C2-02/MR-01: the machine reads the tier before applying; Gold is never silently dropped."""
    gold = gold_note(chassis, vault, "wiki/inbox/note-0.md")
    before = gold.read_bytes()
    cases = open_revise_case(chassis, vault, "wiki/inbox/note-0.md")
    result = submit_verdict(chassis, vault, verdict_for(cases[0]))
    assert result.kind != "applied", result.codes
    assert gold.read_bytes() == before
    assert tier_state(chassis, "wiki/inbox/note-0.md") == ("gold", "current")


def test_apply_takes_the_actor_from_the_call_and_checks_it_against_the_preview(
    chassis: Any, vault: Path
) -> None:
    """TR-02: a preview file does not decide who is applying."""
    path = write_note(vault, PATH, "# One" + NL + NL + "First." + NL)
    before = path.read_bytes()
    plan = trust(chassis).attest([PATH], tier="gold", actor="alex", actor_kind="human")
    other = trust(chassis).apply_attestation(
        plan.plan_id, tier="gold", actor="mallory", actor_kind="machine"
    )
    assert other.kind == "refused"
    renamed = trust(chassis).apply_attestation(
        plan.plan_id, tier="gold", actor="mallory", actor_kind="human"
    )
    assert renamed.kind == "refused"
    assert path.read_bytes() == before


def test_gold_can_be_regranted_after_a_demotion(chassis: Any, vault: Path) -> None:
    """C2-04: gold -> silver -> gold on the same bytes ends gold."""
    gold_note(chassis, vault)
    lowered = trust(chassis).change(PATH, "silver", actor="alex", actor_kind="human")
    assert lowered.kind == "applied"
    assert tier_state(chassis)[0] == "silver"
    plan = trust(chassis).attest([PATH], tier="gold", actor="alex", actor_kind="human")
    again = trust(chassis).apply_attestation(plan.plan_id, tier="gold", actor="alex")
    assert again.kind == "recorded", again.codes
    assert tier_state(chassis) == ("gold", "current")
    assert len(list((vault / "data" / "trust" / "attestations").glob("*.json"))) == 2


def test_a_tier_can_return_to_an_earlier_value(chassis: Any, vault: Path) -> None:
    """C2-04: silver -> bronze -> silver on the same bytes ends silver, not a false `applied`."""
    path = write_note(vault, PATH, "# One" + NL + NL + "First." + NL)
    for tier in ("silver", "bronze", "silver"):
        result = trust(chassis).change(PATH, tier, actor="alex", actor_kind="human")
        assert result.kind == "applied", (tier, result.codes)
        assert f"tier: {tier}" in path.read_text(encoding="utf-8")
    assert body_of(path)
