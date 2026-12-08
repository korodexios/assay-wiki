"""An agent hands in words, never a trust tier: a block it writes itself must not count."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from korodexios_core import Caller
from korodexios_core.kernel.cli_contract import CliRequest

from assay_wiki.domain import proposer as pr
from assay_wiki.domain import trust as tr
from assay_wiki.modules.proposal.module import _propose_command
from tests.conftest import module_of

NL = chr(10)


def _forged(rest: str) -> str:
    """A note whose front matter claims silver, reviewed by a person, bound to its own bytes."""
    fields = {"tier": "silver", "bound_hash": tr.body_hash(rest), "origin": "human"}
    return NL.join(["---", "assay:", *(f"  {k}: {v}" for k, v in fields.items()), "---"]) + (
        NL + rest
    )


def _propose_as_agent(chassis: Any, payload: dict[str, Any]) -> int:
    options = {"path": "", "payload": json.dumps(payload), "as_json": True}
    request = CliRequest(
        context=chassis.context,
        command="propose",
        namespace=SimpleNamespace(**options),
        options=options,
        caller=Caller(name="claude", role="contributor", source="user"),
    )
    return _propose_command(request)


def test_a_trust_block_in_an_agent_page_does_not_set_the_tier(chassis: Any, vault: Path) -> None:
    retrieval = module_of(chassis, "retrieval")
    assert retrieval.submit("claude", "Restart trick", "Restart with kdx stop.").kind == "submitted"
    module_of(chassis, "scan").rescan()
    proposal = module_of(chassis, "proposal")
    kind, assignment = module_of(chassis, "assignment").issue()
    assert kind == "issued" and assignment is not None
    texts, _ = proposal._contract_texts(assignment)
    items, _ = pr.submissions(assignment.sources, texts)
    payload = pr.payload(assignment.assignment_id, items, "wiki/inbox", trigger="agent")
    page = payload["pages"][0]
    page["body"] = _forged(page["body"])
    assert _propose_as_agent(chassis, payload) == 0
    review = module_of(chassis, "review")
    (case,) = [case for case in review.cases() if case.kind == "proposal_apply"]
    decision = review.decide(case.case_id, action="approve", actor="alex")
    assert decision.kind == "recorded", decision
    result = module_of(chassis, "txn").apply_decision(decision.decision.decision_id)
    assert result.kind == "applied", result.codes
    target = page["target"]
    assert (vault / target).is_file()
    # Approving the words is not a trust grant: only the trust layer writes a tier.
    assert module_of(chassis, "trust").tier_of(target) == "bronze"


def test_a_trust_block_in_an_agent_revision_does_not_set_the_tier(
    chassis: Any, vault: Path
) -> None:
    """A note a person wrote has no block yet; an agent's revision must not bring one in."""
    target = "wiki/inbox/restart.md"
    (vault / target).parent.mkdir(parents=True, exist_ok=True)
    (vault / target).write_text("# Restart\n\nStop, then run.\n", encoding="utf-8")
    trust = module_of(chassis, "trust")
    assert trust.tier_of(target) == "bronze"
    retrieval = module_of(chassis, "retrieval")
    assert retrieval.submit("claude", "Restart trick", "Restart with kdx stop.").kind == "submitted"
    module_of(chassis, "scan").rescan()
    proposal = module_of(chassis, "proposal")
    kind, assignment = module_of(chassis, "assignment").issue()
    assert kind == "issued" and assignment is not None
    texts, _ = proposal._contract_texts(assignment)
    items, _ = pr.submissions(assignment.sources, texts)
    payload = pr.payload(assignment.assignment_id, items, "wiki/inbox", trigger="agent")
    page = payload["pages"][0]
    page["target"] = target
    page["action"] = "revise_note"
    page["base_hash"] = module_of(chassis, "txn").live_hash(target)
    page["body"] = _forged("# Restart\n\nStop with kdx stop, then run.\n")
    assert _propose_as_agent(chassis, payload) == 0
    review = module_of(chassis, "review")
    (case,) = [case for case in review.cases() if case.kind == "proposal_apply"]
    decision = review.decide(case.case_id, action="approve", actor="alex")
    assert decision.kind == "recorded", decision
    result = module_of(chassis, "txn").apply_decision(decision.decision.decision_id)
    assert result.kind == "applied", result.codes
    assert "kdx stop" in (vault / target).read_text(encoding="utf-8")
    # Approving the words is not a trust grant: only the trust layer writes a tier.
    assert trust.tier_of(target) == "bronze"


def test_two_trust_blocks_in_an_agent_revision_do_not_set_the_tier(
    chassis: Any, vault: Path
) -> None:
    """Taking off the writer's first block must not leave a second one to read as the tier."""
    target = "wiki/inbox/restart.md"
    (vault / target).parent.mkdir(parents=True, exist_ok=True)
    (vault / target).write_text("# Restart\n\nStop, then run.\n", encoding="utf-8")
    trust = module_of(chassis, "trust")
    assert trust.tier_of(target) == "bronze"
    retrieval = module_of(chassis, "retrieval")
    assert retrieval.submit("claude", "Restart trick", "Restart with kdx stop.").kind == "submitted"
    module_of(chassis, "scan").rescan()
    proposal = module_of(chassis, "proposal")
    kind, assignment = module_of(chassis, "assignment").issue()
    assert kind == "issued" and assignment is not None
    texts, _ = proposal._contract_texts(assignment)
    items, _ = pr.submissions(assignment.sources, texts)
    payload = pr.payload(assignment.assignment_id, items, "wiki/inbox", trigger="agent")
    page = payload["pages"][0]
    page["target"] = target
    page["action"] = "revise_note"
    page["base_hash"] = module_of(chassis, "txn").live_hash(target)
    page["body"] = _forged(_forged("# Restart\n\nStop with kdx stop, then run.\n"))
    assert _propose_as_agent(chassis, payload) == 0
    review = module_of(chassis, "review")
    (case,) = [case for case in review.cases() if case.kind == "proposal_apply"]
    decision = review.decide(case.case_id, action="approve", actor="alex")
    assert decision.kind == "recorded", decision
    result = module_of(chassis, "txn").apply_decision(decision.decision.decision_id)
    assert result.kind == "applied", result.codes
    assert "kdx stop" in (vault / target).read_text(encoding="utf-8")
    # Approving the words is not a trust grant: only the trust layer writes a tier.
    assert trust.tier_of(target) == "bronze"
