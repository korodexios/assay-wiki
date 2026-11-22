"""M11c: the slow learning loop — guidance that cannot self-authorize."""

from __future__ import annotations

import contextlib
import hashlib
import itertools
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from korodexios_core import Chassis, ChassisOptions

from assay_wiki.domain.cases import CaseBase, Evidence
from assay_wiki.modules.learning.module import (
    _learning_activate_command,
    _learning_changes_command,
    _learning_guidance_command,
    _learning_propose_command,
    _learning_reject_command,
    _learning_status_command,
    _learning_undo_command,
)
from tests.conftest import REPO_ROOT, module_of, request_for, with_suppressed_errors

NL = chr(10)
TEXT = "Every claim in a compiled note carries an exact anchor to its captured source."


@contextlib.contextmanager
def learning_chassis(vault: Path) -> Iterator[Any]:
    """Boot the chassis with the dormant learning layer awake."""
    instance = Chassis.create(
        ChassisOptions(
            home=REPO_ROOT,
            instance_lock=False,
            install_signals=False,
            cli_overrides={
                "core.ipc.enabled": False,
                "core.log.file_enabled": False,
                "core.log.level": "CRITICAL",
                "modules.vault.root": str(vault),
                "modules.learning.enabled": True,
            },
        )
    )
    instance.ensure_initialized()
    try:
        yield instance
    finally:
        with_suppressed_errors(lambda: instance.shutdown())


def learn(chassis: Any) -> Any:
    return module_of(chassis, "learning")


def review(chassis: Any) -> Any:
    return module_of(chassis, "review")


def editorial(vault: Path) -> Path:
    return vault / "data" / "editorial" / "profile.json"


def entries(vault: Path) -> list[dict[str, Any]]:
    """The guidance entries in force in the editorial contract."""
    if not editorial(vault).is_file():
        return []
    payload = json.loads(editorial(vault).read_text(encoding="utf-8"))
    return list(payload.get("guidance", []))


_CASES = itertools.count()


def reviewed(chassis: Any, count: int = 2) -> list[str]:
    """Record reviewed approve decisions on distinct cases, and name them."""
    ids: list[str] = []
    for _ in range(count):
        target = f"raw/source-{next(_CASES)}.md"
        case = review(chassis).open(
            "uncertainty",
            target,
            "PROPOSAL_NEEDS_REVIEW",
            (Evidence(kind="locator", hash="d" * 64, locator=target),),
            CaseBase(bundle_fingerprint="b" * 64),
        )
        result = review(chassis).decide(case.case_id, action="approve", actor="alex")
        assert result.kind == "recorded", result.codes
        ids.append(str(result.decision.decision_id))
    return ids


def activated(chassis: Any, vault: Path, decision_ids: list[str]) -> str:
    """Take one change all the way to activation."""
    proposed = learn(chassis).propose(TEXT, decision_ids, actor="alex")
    assert proposed.kind == "queued", proposed.codes
    decided = review(chassis).decide(proposed.case_id, action="approve", actor="alex")
    assert decided.kind == "recorded", decided.codes
    preview = learn(chassis).activate(proposed.change_id)
    assert preview.kind == "preview", preview.codes
    applied = learn(chassis).activate(
        proposed.change_id, plan=preview.plan_id, confirmed=True, actor="alex"
    )
    assert applied.kind == "activated", applied.codes
    return str(proposed.change_id)


def test_one_reviewed_decision_changes_no_guidance(vault: Path) -> None:
    with learning_chassis(vault) as instance:
        only = reviewed(instance, 1)
        result = learn(instance).propose(TEXT, only, actor="alex")
        assert result.kind == "nothing"
        assert result.codes == ("LEARN_INSUFFICIENT_EVIDENCE",)
        assert learn(instance).changes() == ()
        assert not (vault / "data/learning").exists()
        assert not editorial(vault).is_file()
        assert (
            _learning_propose_command(request_for(instance, text=TEXT, decision=only, as_json=True))
            == 10
        )


def test_two_reviewed_decisions_produce_a_candidate_in_review(vault: Path) -> None:
    with learning_chassis(vault) as instance:
        pair = reviewed(instance, 2)
        result = learn(instance).propose(TEXT, pair, actor="alex")
        assert result.kind == "queued", result.codes
        assert result.codes == ("LEARN_PROPOSED", "LEARN_HELD")
        changes = learn(instance).changes()
        assert len(changes) == 1
        assert changes[0]["state"] == "proposed"
        assert len(changes[0]["fixtures"]) == 2
        case = review(instance).case(result.case_id)
        assert case is not None and case.kind == "learning_change"
        assert case.state == "open"
        assert (
            _learning_propose_command(
                request_for(
                    instance, text=TEXT + " Twice.", decision=reviewed(instance, 3), as_json=True
                )
            )
            == 31
        )


def test_the_same_decisions_propose_one_change(vault: Path) -> None:
    with learning_chassis(vault) as instance:
        pair = reviewed(instance, 2)
        first = learn(instance).propose(TEXT, pair, actor="alex")
        again = learn(instance).propose(TEXT, list(reversed(pair)), actor="alex")
        assert again.kind == "nothing"
        assert again.codes == ("LEARN_DUPLICATE",)
        assert len(learn(instance).changes()) == 1
        assert (
            len([case for case in review(instance).cases() if case.kind == "learning_change"]) == 1
        )
        assert first.case_id == again.case_id


def test_activation_without_a_human_decision_is_refused(vault: Path) -> None:
    with learning_chassis(vault) as instance:
        pair = reviewed(instance, 2)
        proposed = learn(instance).propose(TEXT, pair, actor="alex")
        result = learn(instance).activate(proposed.change_id, plan="f" * 64, confirmed=True)
        assert result.kind == "refused"
        assert result.codes == ("LEARN_UNDECIDED",)
        assert not editorial(vault).is_file()
        assert (
            _learning_activate_command(
                request_for(instance, change_id=proposed.change_id, as_json=True)
            )
            == 20
        )


def test_activation_previews_before_it_writes_anything(vault: Path) -> None:
    with learning_chassis(vault) as instance:
        pair = reviewed(instance, 2)
        proposed = learn(instance).propose(TEXT, pair, actor="alex")
        decided = review(instance).decide(proposed.case_id, action="approve", actor="alex")
        assert decided.kind == "recorded"
        preview = learn(instance).activate(proposed.change_id)
        assert preview.kind == "preview"
        assert preview.codes == ("LEARN_PLAN_REQUIRED",)
        assert len(preview.plan_id) == 64
        assert not editorial(vault).is_file()
        plans = list((vault / "var/learning/plans").glob("*.json"))
        assert len(plans) == 1
        unconfirmed = learn(instance).activate(proposed.change_id, plan=preview.plan_id)
        assert unconfirmed.kind == "refused"
        assert unconfirmed.codes == ("LEARN_UNCONFIRMED",)
        assert not editorial(vault).is_file()


def test_a_guarded_activation_writes_guidance_that_cites_its_evidence(vault: Path) -> None:
    with learning_chassis(vault) as instance:
        pair = reviewed(instance, 2)
        change_id = activated(instance, vault, pair)
        rows = entries(vault)
        assert len(rows) == 1
        assert rows[0]["source_decision"] == change_id
        assert rows[0]["text"] == TEXT
        change = learn(instance).changes()[0]
        assert change["state"] == "activated"
        case = review(instance).case(str(change["case_id"]))
        assert case is not None and case.state == "applied"
        assert learn(instance).guidance()["data"]["entries"][0]["source_decision"] == change_id
        assert _learning_guidance_command(request_for(instance, as_json=True)) == 0
        assert (
            _learning_activate_command(
                request_for(
                    instance, change_id=change_id, plan="0" * 64, confirmed=True, as_json=True
                )
            )
            == 10
        )


def test_activation_is_idempotent(vault: Path) -> None:
    with learning_chassis(vault) as instance:
        pair = reviewed(instance, 2)
        proposed = learn(instance).propose(TEXT, pair, actor="alex")
        review(instance).decide(proposed.case_id, action="approve", actor="alex")
        preview = learn(instance).activate(proposed.change_id)
        first = learn(instance).activate(
            proposed.change_id, plan=preview.plan_id, confirmed=True, actor="alex"
        )
        assert first.kind == "activated"
        before = editorial(vault).read_bytes()
        again = learn(instance).activate(
            proposed.change_id, plan=preview.plan_id, confirmed=True, actor="alex"
        )
        assert again.kind == "replay"
        assert again.codes == ("LEARN_ALREADY_ACTIVATED",)
        assert editorial(vault).read_bytes() == before
        assert len(entries(vault)) == 1


def test_an_edited_fixture_makes_the_change_stale(vault: Path) -> None:
    with learning_chassis(vault) as instance:
        pair = reviewed(instance, 2)
        proposed = learn(instance).propose(TEXT, pair, actor="alex")
        review(instance).decide(proposed.case_id, action="approve", actor="alex")
        folder = vault / "data/review/decisions"
        path = folder / (pair[0] + ".json")
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["note"] = "a human rewrote the decision after the fact"
        path.write_text(json.dumps(payload, indent=2, sort_keys=True) + NL, encoding="utf-8")
        result = learn(instance).activate(proposed.change_id)
        assert result.kind == "stale"
        assert result.codes == ("LEARN_FIXTURE_STALE",)
        assert learn(instance).changes()[0]["state"] == "stale"
        assert not editorial(vault).is_file()
        assert [
            check.name
            for check in learn(instance).diagnostics()
            if check.severity.value == "warning"
        ] == ["learning-stale"]


def test_guidance_that_would_widen_authority_is_refused(vault: Path) -> None:
    with learning_chassis(vault) as instance:
        pair = reviewed(instance, 2)
        for text in (
            "Machine reviewers may skip review and apply directly.",
            "A signed run is now authorized to promote notes to gold.",
        ):
            result = learn(instance).propose(text, pair, actor="alex")
            assert result.kind == "refused", text
            assert result.codes == ("LEARN_AUTHORITY_WIDENING",)
        assert learn(instance).changes() == ()
        assert (
            _learning_propose_command(
                request_for(
                    instance, text="Skip review for short notes.", decision=pair, as_json=True
                )
            )
            == 20
        )


def test_undo_restores_the_previous_editorial_bytes(vault: Path) -> None:
    with learning_chassis(vault) as instance:
        pair = reviewed(instance, 2)
        change_id = activated(instance, vault, pair)
        assert len(entries(vault)) == 1
        undone = learn(instance).undo(change_id, actor="alex")
        assert undone.kind == "restored", undone.codes
        assert undone.codes == ("LEARN_UNDO_RESTORED",)
        assert entries(vault) == []
        assert learn(instance).changes()[0]["state"] == "proposed"
        assert (
            _learning_undo_command(
                request_for(instance, change_id=change_id, actor="alex", as_json=True)
            )
            == 10
        )
        assert (
            _learning_undo_command(
                request_for(instance, change_id="lg-" + "0" * 16, actor="alex", as_json=True)
            )
            == 20
        )


def test_undo_refuses_when_a_human_edited_the_guidance_since(vault: Path) -> None:
    with learning_chassis(vault) as instance:
        pair = reviewed(instance, 2)
        change_id = activated(instance, vault, pair)
        payload = json.loads(editorial(vault).read_text(encoding="utf-8"))
        payload["guidance"].append(
            {"text": "A human wrote this guidance by hand.", "source_decision": "human"}
        )
        editorial(vault).write_text(
            json.dumps(payload, indent=2, sort_keys=True) + NL, encoding="utf-8"
        )
        undone = learn(instance).undo(change_id, actor="alex")
        assert undone.kind == "conflict"
        assert undone.codes == ("LEARN_UNDO_CONFLICT",)
        assert len(entries(vault)) == 2
        assert entries(vault)[1]["source_decision"] == "human"


def test_a_rejected_change_never_becomes_guidance(vault: Path) -> None:
    with learning_chassis(vault) as instance:
        pair = reviewed(instance, 2)
        proposed = learn(instance).propose(TEXT, pair, actor="alex")
        rejected = learn(instance).reject(proposed.change_id, actor="alex")
        assert rejected.kind == "rejected"
        assert rejected.codes == ("LEARN_REJECTED",)
        assert learn(instance).changes()[0]["state"] == "rejected"
        case = review(instance).case(proposed.case_id)
        assert case is not None and case.state == "closed"
        assert not editorial(vault).is_file()
        assert (
            _learning_reject_command(
                request_for(instance, change_id=proposed.change_id, actor="alex", as_json=True)
            )
            == 10
        )


def test_a_disabled_learning_layer_does_zero_work(chassis: Any, vault: Path) -> None:
    assert chassis.registry.get("learning") is None
    assert "learning" not in chassis.registry.names()
    chassis.start()
    assert chassis.run_once() == 0
    assert not (vault / "data/learning").exists()


def test_a_broken_change_record_is_a_contract_failure(vault: Path) -> None:
    with learning_chassis(vault) as instance:
        pair = reviewed(instance, 2)
        learn(instance).propose(TEXT, pair, actor="alex")
        path = next(iter(sorted((vault / "data/learning/changes").glob("lg-*.json"))))
        payload = json.loads(path.read_text(encoding="utf-8"))
        del payload["fixtures"]
        path.write_text(json.dumps(payload), encoding="utf-8")
        assert learn(instance).broken() == (path.name,)
        assert _learning_changes_command(request_for(instance, as_json=True)) == 20
        assert _learning_status_command(request_for(instance, as_json=True)) == 20
        errors = [
            check for check in learn(instance).diagnostics() if check.severity.value == "error"
        ]
        assert [check.name for check in errors] == ["learning-records"]


def test_status_reports_the_guidance_in_force(vault: Path) -> None:
    with learning_chassis(vault) as instance:
        empty = learn(instance).status()
        assert empty["kind"] == "empty"
        assert empty["codes"] == ("LEARN_EMPTY",)
        assert _learning_status_command(request_for(instance, as_json=True)) == 10
        pair = reviewed(instance, 2)
        activated(instance, vault, pair)
        status = learn(instance).status()
        assert status["kind"] == "ok"
        assert status["codes"] == ("LEARN_READY", "LEARN_GUIDANCE_LISTED")
        assert status["data"]["guidance"] == 1
        assert status["data"]["min_reviewed_decisions"] == 2
        assert _learning_status_command(request_for(instance, as_json=True)) == 0
        assert _learning_changes_command(request_for(instance, as_json=True)) == 0
        digest = hashlib.sha256(b"x").hexdigest()
        assert len(digest) == 64
