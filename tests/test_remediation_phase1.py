"""Phase 1 of REMEDIATION_PLAN.md: every test here failed before its fix (see AUDIT.md ids)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.conftest import module_of
from tests.test_corpus import docs_corpus
from tests.test_decisions import decide
from tests.test_gardening import garden, gardening_chassis, plans, trio
from tests.test_import import outside
from tests.test_language import NOTE, language, language_chassis, render, write_note
from tests.test_research import research, research_chassis
from tests.test_retirement import pair, retire_pair, retirement


@pytest.mark.parametrize("action", ["reject", "defer"])
def test_retire_apply_refuses_when_the_human_did_not_approve(
    chassis: Any, vault: Path, action: str
) -> None:
    """D2-01 (retirement): a rejected or deferred case must never be applied."""
    target, _linking = pair(vault)
    queued = retire_pair(chassis, vault)
    decided = decide(chassis, queued.case_id, action=action, actor="alex")
    assert decided.kind == "recorded"
    applied = retirement(chassis).apply(queued.plan_id, actor="alex")
    assert applied.kind != "applied", applied.codes
    assert target.is_file()
    assert not (vault / "wiki/.retired").exists()


def test_the_review_module_names_who_may_apply(chassis: Any, vault: Path) -> None:
    """The shared rule: only a case a human decided with an applying action may be applied."""
    review = module_of(chassis, "review")
    assert review.authorizes_apply("no-such-case") is False


@pytest.mark.parametrize("action", ["reject", "defer"])
def test_garden_apply_holds_a_child_the_human_did_not_approve(vault: Path, action: str) -> None:
    """D2-01: a rejected or deferred garden link must stay out of the wiki."""
    with gardening_chassis(vault) as instance:
        trio(vault)
        planned = garden(instance).plan()
        garden(instance).propose(planned.plan_id)
        before = (vault / "wiki/topics/a-core.md").read_bytes()
        case_id = str(plans(vault)[0]["operations"][0]["case_id"])
        decided = module_of(instance, "review").decide(case_id, action=action, actor="alex")
        assert decided.kind == "recorded", decided.codes
        applied = garden(instance).apply(planned.plan_id, actor="alex")
        assert applied.data["applied"] == 0, applied.codes
        assert (vault / "wiki/topics/a-core.md").read_bytes() == before


@pytest.mark.parametrize("action", ["reject", "defer"])
def test_language_switch_does_not_apply_without_human_approval(vault: Path, action: str) -> None:
    """D2-02: a switch the human rejected or deferred must not be recorded or applied."""
    with language_chassis(vault) as instance:
        write_note(vault, "wiki/topics/chassis.md", NOTE)
        render(instance)
        render(instance, into="en", text=NOTE)
        queued = language(instance).switch("de", actor="alex")
        case = next(
            item for item in module_of(instance, "review").cases() if item.kind == "language_switch"
        )
        decide(instance, case.case_id, action=action, actor="alex")
    with language_chassis(vault, canonical="de") as moved:
        result = language(moved).switch_apply(queued.plan_id, actor="alex")
        assert result.kind != "applied", result.codes
        assert language(moved).migrations() == ()


def test_an_id_is_never_a_path(chassis: Any, vault: Path) -> None:
    """H-01/H-02: ids from the command line must not reach outside their own folder."""
    victim = vault / "var" / "locks" / "precious.json"
    victim.parent.mkdir(parents=True, exist_ok=True)
    victim.write_text('{"a": 1}', encoding="utf-8")
    humanio = module_of(chassis, "humanio")
    released = humanio.unlock("../precious", surface="")
    assert victim.is_file(), "unlock deleted a file outside the lock folder"
    assert released.kind != "released"
    backslash, nul = chr(92), chr(0)
    for bad in ("../x", ".." + backslash + "x", "a/b", "/abs", "C:/abs", "", ".", "..", "x" + nul):
        assert humanio.unlock(bad, surface="").kind != "released"


def test_safe_id_path_accepts_real_ids_and_refuses_the_rest() -> None:
    from assay_wiki.domain.ids import id_path, is_safe_id

    folder = Path("some") / "folder"
    for good in ("rc-0123456789abcdef", "a" * 64, "tx-1", "0001-up-abc", "snake_name"):
        assert is_safe_id(good)
        assert id_path(folder, good) == folder / f"{good}.json"
    for bad in ("../x", "a/b", "a" + chr(92) + "b", "", ".", "..", ".hidden", "x" * 129, "a b"):
        assert not is_safe_id(bad)
        assert not id_path(folder, bad).is_file()


@pytest.mark.parametrize("name", ["../../wiki/pwn", "a/b", "..", "x" * 80, "Upper", "-lead", ""])
def test_a_corpus_name_cannot_leave_the_capture_layer(chassis: Any, vault: Path, name: str) -> None:
    """C2-11: an explicit --corpus name is validated before anything is planned or written."""
    folder = outside(vault, "corpus")
    docs_corpus(folder)
    planned = module_of(chassis, "corpus").refresh(str(folder), corpus=name)
    if name == "":
        assert planned.kind == "planned"  # no name given: derived safely from the folder
        return
    assert planned.kind == "refused", planned.codes
    assert planned.codes == ("CORPUS_NAME_INVALID",)
    assert not list((vault / "wiki").rglob("guide.md"))


def test_a_malformed_research_package_is_a_registered_refusal(vault: Path) -> None:
    """A-01: RSRCH_PACKAGE_INVALID used to be returned but was not in the registry."""
    with research_chassis(vault) as instance:
        refused = research(instance).intake({}, actor="alex")
        assert refused.kind == "refused"
        assert refused.codes == ("RSRCH_PACKAGE_INVALID",)


def test_a_missing_contract_is_a_registered_refusal(chassis: Any, vault: Path) -> None:
    """A-02: CONTRACT_MISSING used to be returned by 14 modules but was not registered."""
    corpus = module_of(chassis, "corpus")
    corpus._rules = None
    refused = corpus.refresh("anywhere")
    assert refused.kind == "refused"
    assert refused.codes == ("CONTRACT_MISSING",)


def test_a_sweep_without_a_ledger_is_a_registered_block(
    chassis: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A2-17: BLOCKED_LEDGER_MISSING used to be returned but was not registered."""
    import sys

    sweep = module_of(chassis, "sweep")
    sweep_module = sys.modules[type(sweep).__module__]  # the copy the chassis discovered
    original = sweep_module.module_instance
    monkeypatch.setattr(
        sweep_module,
        "module_instance",
        lambda context, name: None if name == "txn" else original(context, name),
    )
    result = sweep.sweep()
    assert result.kind == "blocked"
    assert result.codes[0] == "BLOCKED_LEDGER_MISSING"


def _proposal_case(chassis: Any, vault: Path) -> Any:
    from tests.test_proposal import coverage_for, open_contract, page, payload_for, submit

    text = "The chassis is read-only and centrally maintained."
    assignment = open_contract(chassis, vault, text=text)
    source = assignment.sources[0]
    result = submit(chassis, payload_for(assignment, source, pages=[page(source)]))
    assert result.kind == "accepted" and coverage_for(assignment)
    case = next(c for c in module_of(chassis, "review").cases() if c.kind == "proposal_apply")
    return result.typed, case


def test_modify_applies_the_text_the_human_chose(chassis: Any, vault: Path) -> None:
    """M-01 / spec 0010: the modified fields are carried into the apply."""
    typed, case = _proposal_case(chassis, vault)
    note = vault / str(typed.operations[0].target)
    chosen = "# Chosen title\n\nThis sentence was written by the human."
    decided = module_of(chassis, "review").decide(
        case.case_id, action="modify", fields={"body": chosen}, actor="alex"
    )
    assert decided.kind == "recorded", decided.codes
    applied = module_of(chassis, "txn").apply_decision(decided.decision.decision_id)
    assert applied.kind == "applied", applied.codes
    text = note.read_text(encoding="utf-8")
    assert "written by the human" in text
    assert str(typed.operations[0].body).strip() not in text


def test_modify_can_retarget_to_a_new_note(chassis: Any, vault: Path) -> None:
    typed, case = _proposal_case(chassis, vault)
    other = "wiki/inbox/moved-by-hand.md"
    decided = module_of(chassis, "review").decide(
        case.case_id, action="modify", fields={"target": other}, actor="alex"
    )
    applied = module_of(chassis, "txn").apply_decision(decided.decision.decision_id)
    assert applied.kind == "applied", applied.codes
    assert (vault / other).is_file()
    assert not (vault / str(typed.operations[0].target)).exists()


def test_modify_with_an_empty_body_is_refused(chassis: Any, vault: Path) -> None:
    typed, case = _proposal_case(chassis, vault)
    decided = module_of(chassis, "review").decide(
        case.case_id, action="modify", fields={"body": "   "}, actor="alex"
    )
    applied = module_of(chassis, "txn").apply_decision(decided.decision.decision_id)
    assert applied.kind == "refused"
    assert not (vault / str(typed.operations[0].target)).exists()


def _note(vault: Path, name: str, front: str) -> tuple[Path, str]:
    import hashlib

    path = vault / "wiki" / "inbox" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    text = f"---\n{front}\n---\n# Note\n\nOriginal sentence.\n"
    path.write_text(text, encoding="utf-8")
    return path, hashlib.sha256(path.read_bytes()).hexdigest()


def _revise(chassis: Any, path: Path, base: str, actor: str) -> Any:
    return module_of(chassis, "txn").apply_operations(
        [
            {
                "action": "revise_note",
                "target": path.relative_to(path.parents[2]).as_posix(),
                "base_hash": base,
                "body": "---\ntags: [x]\n---\n# Note\n\nRevised sentence.\n",
            }
        ],
        subject=f"test:{path.stem}-{actor}",
        mode="reviewed",
        actor=actor,
    )


def test_a_note_tagged_no_ai_revision_is_held_not_revised(chassis: Any, vault: Path) -> None:
    """AC-01: the tags of the note being changed reach the access model."""
    path, base = _note(vault, "protected.md", "tags: [no-ai-revision]")
    before = path.read_bytes()
    result = _revise(chassis, path, base, "human")
    assert result.kind == "held", result.codes
    assert result.codes == ("ACCESS_PROTECTED_TAG",)
    assert path.read_bytes() == before


def test_a_human_synthesis_note_is_revised_only_by_a_person(chassis: Any, vault: Path) -> None:
    path, base = _note(vault, "mine.md", "synthesis: human")
    before = path.read_bytes()
    machine = _revise(chassis, path, base, "automation")
    assert machine.kind == "refused" and machine.codes == ("ACCESS_DENIED",)
    assert path.read_bytes() == before
    person = _revise(chassis, path, base, "human")
    assert person.kind == "applied", person.codes
    assert b"Revised sentence" in path.read_bytes()


def test_an_untagged_note_is_still_revised(chassis: Any, vault: Path) -> None:
    path, base = _note(vault, "plain.md", "tags: [topic]")
    assert _revise(chassis, path, base, "human").kind == "applied"


def test_note_tags_reads_the_front_matter_forms() -> None:
    from assay_wiki.domain.tags import note_tags

    assert note_tags("---\ntags: [a, b]\n---\nx") == ("a", "b")
    assert note_tags("---\ntags: a, b\n---\nx") == ("a", "b")
    assert note_tags("---\ntags:\n  - a\n  - 'b'\n---\nx") == ("a", "b")
    assert note_tags("---\nassay:\n  synthesis: human\n---\nx") == ("human-synthesis",)
    assert note_tags("no front matter\ntags: [a]") == ()
    assert note_tags("---\ntitle: t\n---\ntags: [a]") == ()


def test_deeply_nested_json_is_a_refusal_not_a_crash(
    chassis: Any, vault: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """P-04: 200 kB of [[[[ must produce a JSON envelope and a validation band."""
    import json

    from assay_wiki.modules.proposal.module import _propose_command
    from tests.conftest import request_for

    deep = tmp_path / "deep.json"
    deep.write_text("[" * 200_000, encoding="utf-8")
    code = _propose_command(request_for(chassis, path=str(deep), as_json=True))
    envelope = json.loads(capsys.readouterr().out)
    assert code == 20
    assert envelope["verdict"] == "malformed"


def test_the_validator_reports_depth_instead_of_overflowing() -> None:
    from assay_wiki.contract.validate import validate_payload

    nested: dict[str, Any] = {}
    cursor = nested
    for _ in range(900):
        cursor["a"] = {}
        cursor = cursor["a"]
    schema: dict[str, Any] = {"$defs": {}, "type": "object"}
    schema["properties"] = {"a": {"$ref": "#"}}
    problems = validate_payload(nested, schema)
    assert isinstance(problems, tuple)
