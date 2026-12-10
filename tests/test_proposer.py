"""Spec 0047: agents propose by default; the model-free robot files agent submissions when asked."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from korodexios_core import Caller
from korodexios_core.kernel.cli_contract import CliRequest

from assay_wiki.domain import proposer as pr
from assay_wiki.domain.assignment import proposals_dir_for
from assay_wiki.domain.proposal import KIND_ACCEPTED
from assay_wiki.modules.proposal.module import _propose_command
from tests.conftest import module_of

NL = chr(10)


def submit(
    chassis: Any, title: str = "Host header", body: str = "allowed_hosts checks Host."
) -> str:
    """An agent submission waiting in raw/agents, as kb submit writes it."""
    result = module_of(chassis, "retrieval").submit("claude", title, body, kind="correction")
    assert result.kind == "submitted", result.codes
    return str(result.data["path"])


def gate(chassis: Any) -> str:
    module_of(chassis, "scan").rescan()
    return str(module_of(chassis, "preflight").verdict().state)


def proposal(chassis: Any, mode: str, monkeypatch: pytest.MonkeyPatch) -> Any:
    module = module_of(chassis, "proposal")
    monkeypatch.setattr(module, "proposer_mode", lambda: mode)
    return module


def assignments(vault: Path) -> list[Path]:
    return sorted((vault / "data" / "assignments").glob("*.json"))


def test_agents_mode_does_nothing_on_its_own(
    chassis: Any, vault: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-5: with the default, the robot never issues or files anything."""
    submit(chassis)
    assert gate(chassis) == "work_required"
    module = proposal(chassis, pr.MODE_AGENTS, monkeypatch)
    status, result = module.robot_pass(trigger="scheduler")
    assert status["state"] == pr.STATE_IDLE and result is None
    assert assignments(vault) == []
    assert module.proposer_status()["state"] == pr.STATE_IDLE


def test_robot_files_the_submission_verbatim_and_a_case_opens(
    chassis: Any, vault: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-2, P-4: one page per submission, verbatim, under the first creation root."""
    path = submit(chassis)
    gate(chassis)
    module = proposal(chassis, pr.MODE_ROBOT, monkeypatch)
    status, result = module.robot_pass(trigger="scheduler")
    assert result is not None and result.kind == KIND_ACCEPTED, result.codes
    assert status["filed"] is True
    typed = result.typed
    assert typed is not None and typed.invoker == "robot" and typed.trigger == "scheduler"
    (operation,) = typed.operations
    assert operation.target == "wiki/inbox/claude/" + Path(path).name
    assert "allowed_hosts checks Host." in str(operation.body)
    assert any(case.kind == "proposal_apply" for case in module_of(chassis, "review").cases())
    assert not any((vault / "wiki").rglob("*.md")), "nothing reaches wiki/ without a person"
    again, repeat = module.robot_pass(trigger="scheduler")
    assert again.get("answered") is True
    assert repeat is None or "PROPOSAL_REPLAY" in repeat.codes
    assert len(list(proposals_dir_for(vault, "data").glob("*.semantic.json"))) == 1


def test_agents_first_then_the_robot_after_the_wait(
    chassis: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-5: the wait after the contract was issued is the only availability signal."""
    submit(chassis)
    gate(chassis)
    module = proposal(chassis, pr.MODE_AGENTS_THEN_ROBOT, monkeypatch)
    soon = datetime.now(UTC) + timedelta(hours=1)
    status, result = module.robot_pass(trigger="scheduler", now=soon)
    assert status["state"] == pr.STATE_WAITING and result is None
    assert status["assignment_id"].startswith("as-") and status["robot_at"]
    later = datetime.now(UTC) + timedelta(hours=25)
    status, result = module.robot_pass(trigger="scheduler", now=later)
    assert result is not None and result.kind == KIND_ACCEPTED


def test_an_agent_answer_leaves_the_robot_nothing(
    chassis: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A: the agent proposes first; the robot finds no open contract afterwards."""
    submit(chassis)
    gate(chassis)
    module = proposal(chassis, pr.MODE_AGENTS_THEN_ROBOT, monkeypatch)
    kind, assignment = module_of(chassis, "assignment").issue()
    assert kind == "issued" and assignment is not None
    texts, _ = module._contract_texts(assignment)
    items, _ = pr.submissions(assignment.sources, texts)
    agent_payload = pr.payload(assignment.assignment_id, items, "wiki/inbox", trigger="agent")
    agent_payload["invoker"] = "claude"
    assert module.submit(agent_payload).kind == KIND_ACCEPTED
    later = datetime.now(UTC) + timedelta(hours=48)
    status, result = module.robot_pass(trigger="scheduler", now=later)
    assert result is None and status["state"] == pr.STATE_IDLE


def test_a_person_s_capture_is_not_the_robot_s_to_file(
    chassis: Any, vault: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-3: one source that is not an agent submission keeps the robot away."""
    submit(chassis)
    (vault / "raw" / "minutes.md").write_text("# Minutes" + NL + NL + "We met." + NL, "utf-8")
    gate(chassis)
    module = proposal(chassis, pr.MODE_ROBOT, monkeypatch)
    status, result = module.robot_pass(trigger="scheduler")
    assert result is None and status["state"] == pr.STATE_NOT_ELIGIBLE
    assert status["not_from_agents"] == ["minutes.md"]


def test_a_person_may_run_the_robot_in_any_mode(
    chassis: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    submit(chassis)
    gate(chassis)
    module = proposal(chassis, pr.MODE_AGENTS, monkeypatch)
    _status, result = module.robot_pass(trigger="manual")
    assert result is not None and result.kind == KIND_ACCEPTED
    assert result.typed is not None and result.typed.trigger == "manual"


def _remote(chassis: Any, role: str, **options: Any) -> int:
    options = {"path": "", "payload": "", "as_json": True, **options}
    request = CliRequest(
        context=chassis.context,
        command="propose",
        namespace=SimpleNamespace(**options),
        options=options,
        caller=Caller(name="claude", role=role, source="user"),
    )
    return _propose_command(request)


def test_an_agent_proposes_over_the_wire_with_a_payload(chassis: Any, tmp_path: Path) -> None:
    """P-1: --payload works for a contributor; a file path on the daemon's host does not."""
    submit(chassis)
    gate(chassis)
    module = module_of(chassis, "proposal")
    kind, assignment = module_of(chassis, "assignment").issue()
    assert kind == "issued" and assignment is not None
    texts, _ = module._contract_texts(assignment)
    items, _ = pr.submissions(assignment.sources, texts)
    body = json.dumps(pr.payload(assignment.assignment_id, items, "wiki/inbox", trigger="agent"))
    on_disk = tmp_path / "p.json"
    on_disk.write_text(body, encoding="utf-8")
    assert _remote(chassis, "contributor", path=str(on_disk)) == 20
    mutation = json.dumps({"kind": "mutation", "action": "create_note"})
    assert _remote(chassis, "contributor", payload=mutation) == 20
    assert _remote(chassis, "contributor", payload=body) == 0


def test_the_mode_and_the_wait_are_plain_settings() -> None:
    assert pr.mode_of("ROBOT") == pr.MODE_ROBOT
    assert pr.mode_of("whatever") == pr.MODE_AGENTS
    issued = "2026-11-22T10:00:00+00:00"
    at = datetime(2026, 11, 22, 11, tzinfo=UTC)
    waiting = pr.timing(pr.MODE_AGENTS_THEN_ROBOT, 2, issued, at)
    assert waiting.state == pr.STATE_WAITING and waiting.due_at == "2026-11-22T12:00:00+00:00"
    assert pr.timing(pr.MODE_AGENTS_THEN_ROBOT, 0, issued, at).state == pr.STATE_READY
    assert pr.timing(pr.MODE_ROBOT, 24, issued, at).state == pr.STATE_READY
    assert pr.timing(pr.MODE_AGENTS, 0, issued, at).state == pr.STATE_IDLE


def test_the_commands_name_every_proposer_state(
    chassis: Any, vault: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """P-6: each state has its published code; the robot command files and says so."""
    from assay_wiki.modules.proposal.module import _proposer_command, _robot_command
    from tests.conftest import request_for

    def run(command: Any) -> tuple[int, str]:
        band = command(request_for(chassis, as_json=True))
        return band, capsys.readouterr().out

    module = proposal(chassis, pr.MODE_AGENTS_THEN_ROBOT, monkeypatch)
    assert "PROPOSER_IDLE" in run(_proposer_command)[1]
    submit(chassis)
    gate(chassis)
    module_of(chassis, "assignment").issue()
    assert "PROPOSER_WAITING" in run(_proposer_command)[1]
    monkeypatch.setattr(module, "proposer_mode", lambda: pr.MODE_ROBOT)
    assert "PROPOSER_READY" in run(_proposer_command)[1]
    band, out = run(_robot_command)
    assert band == 0 and "PROPOSER_FILED" in out and "PROPOSAL_ACCEPTED" in out
    assert run(_robot_command)[0] == 10  # answered: nothing more to file
    (vault / "raw" / "minutes.md").write_text("# Minutes" + NL + NL + "We met." + NL, "utf-8")
    submit(chassis, title="Second", body="Another finding.")
    gate(chassis)
    band, out = run(_robot_command)
    assert band == 30 and "PROPOSER_NOT_ELIGIBLE" in out


def settle(chassis: Any, action: str = "approve") -> None:
    """A person decides the one open case and, when it applies, the spine applies it."""
    review = module_of(chassis, "review")
    (case,) = [case for case in review.cases() if case.state == "open"]
    decided = review.decide(case.case_id, action=action, actor="alex")
    assert decided.decision is not None, decided.codes
    if action == "approve":
        applied = module_of(chassis, "txn").apply_decision(decided.decision.decision_id)
        assert applied.kind == "applied", applied.codes


@pytest.mark.parametrize("action", ["approve", "reject"])
def test_a_settled_submission_is_not_filed_again(
    chassis: Any, vault: Path, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    """P-4: once a person settled a submission, the next one is filed alone and the gate rests."""
    module = proposal(chassis, pr.MODE_ROBOT, monkeypatch)
    submit(chassis, "Backups", "Backups run at night.")
    gate(chassis)
    module.robot_pass(trigger="manual")
    settle(chassis, action)
    assert gate(chassis) == "no_work"
    second = submit(chassis, "Printer", "The printer is in the study.")
    gate(chassis)
    _status, result = module.robot_pass(trigger="manual")
    assert result is not None and result.kind == KIND_ACCEPTED, result.codes
    assert result.typed is not None
    targets = [operation.target for operation in result.typed.operations]
    assert targets == ["wiki/inbox/claude/" + Path(second).name]
    settle(chassis)
    assert gate(chassis) == "no_work"


def test_a_note_waiting_in_review_is_not_filed_again_with_the_next(
    chassis: Any, vault: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-8: while a person has not answered the first case, the next submission gets its own
    case; the first one is accounted for as deferred and nothing merges into the older case."""
    module = proposal(chassis, pr.MODE_ROBOT, monkeypatch)
    first = submit(chassis, "Shed key", "The shed key hangs in the kitchen.")
    gate(chassis)
    module.robot_pass(trigger="manual")
    second = submit(chassis, "Potatoes", "Plant potatoes in April.")
    gate(chassis)
    _status, result = module.robot_pass(trigger="manual")
    assert result is not None and result.kind == KIND_ACCEPTED, result.codes
    assert result.typed is not None
    assert [op.target for op in result.typed.operations] == [
        "wiki/inbox/claude/" + Path(second).name
    ]
    deferred = [c for c in result.typed.coverage if c["disposition"] == "deferred"]
    assert [c["candidate"] for c in deferred] == ["agents/claude/" + Path(first).name]
    open_cases = [c for c in module_of(chassis, "review").cases() if c.state == "open"]
    assert len(open_cases) == 2
    assert all(len(case.evidence) == 1 for case in open_cases), "nothing merged"
    again, repeat = module.robot_pass(trigger="manual")
    assert repeat is None and again.get("answered") is True


def test_a_running_daemon_files_a_note_handed_in_after_it_started(
    chassis: Any, vault: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The gate and the robot scan afresh (spec 0047 P-9): a note an agent hands in to a
    long-running daemon is filed by the next robot pass, with no `kdx scan` in between, also
    while an earlier note still waits in Review."""
    module = proposal(chassis, pr.MODE_ROBOT, monkeypatch)
    module_of(chassis, "scan").rescan()  # the daemon's last scan, taken before the notes came
    submit(chassis, "Shed key", "The shed key hangs in the kitchen.")
    _status, result = module.robot_pass(trigger="manual")
    assert result is not None and result.kind == KIND_ACCEPTED, "the robot saw the first note"
    second = submit(chassis, "Bicycle pump", "The bicycle pump is in the shed.")
    _status, result = module.robot_pass(trigger="manual")
    assert result is not None and result.kind == KIND_ACCEPTED, "the robot saw the second note"
    assert result.typed is not None
    assert [op.target for op in result.typed.operations] == [
        "wiki/inbox/claude/" + Path(second).name
    ]
    _again, repeat = module.robot_pass(trigger="manual")
    assert repeat is None, "filed once"
