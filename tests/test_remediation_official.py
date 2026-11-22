"""Phase 1.6b: official documentation a human places is Gold (`corpus apply --official`)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from assay_wiki.modules.corpus.module import _corpus_apply_command
from tests.conftest import module_of, request_for
from tests.test_corpus import corpus, docs_corpus
from tests.test_import import outside, write_note

NL = chr(10)
GUIDE = "wiki/corpora/chassis-docs/guide.md"
CLI = "wiki/corpora/chassis-docs/cli.md"


def planned(chassis: Any, vault: Path) -> tuple[Path, Any]:
    folder = outside(vault, "corpus")
    docs_corpus(folder)
    plan = corpus(chassis).refresh(str(folder), corpus="chassis-docs")
    assert plan.kind == "planned", plan.codes
    return folder, plan


def tiers(chassis: Any) -> dict[str, tuple[str, str]]:
    report = module_of(chassis, "trust").report()
    return {str(item["path"]): (str(item["tier"]), str(item["state"])) for item in report.notes}


def test_an_official_apply_makes_every_note_gold_with_a_human_attestation(
    chassis: Any, vault: Path
) -> None:
    _folder, plan = planned(chassis, vault)
    done = corpus(chassis).apply(
        plan.plan_id, actor="alex", actor_kind="human", official=True
    )
    assert done.kind == "applied", done.codes
    assert tiers(chassis)[GUIDE] == ("gold", "current")
    assert tiers(chassis)[CLI] == ("gold", "current")
    records = list((vault / "data" / "trust" / "attestations").glob("*.json"))
    assert len(records) == 1
    text = (vault / GUIDE).read_text(encoding="utf-8")
    assert "origin: external" in text and "Read the manual." in text


def test_an_official_apply_needs_a_named_human(chassis: Any, vault: Path) -> None:
    _folder, plan = planned(chassis, vault)
    for kwargs in (
        {"actor": "", "actor_kind": "human"},
        {"actor": "alex", "actor_kind": ""},
        {"actor": "bot", "actor_kind": "machine"},
    ):
        refused = corpus(chassis).apply(plan.plan_id, official=True, **kwargs)
        assert refused.kind == "refused", (kwargs, refused.codes)
    assert not (vault / "wiki" / "corpora").exists()
    assert not (vault / "raw" / "corpora").exists(), "a refused official apply captures nothing"


def test_the_command_takes_official_and_actor_kind(chassis: Any, vault: Path) -> None:
    _folder, plan = planned(chassis, vault)
    request = request_for(
        chassis, plan_id=plan.plan_id, actor="alex", actor_kind="human", official=True
    )
    assert _corpus_apply_command(request) == 0
    assert tiers(chassis)[GUIDE] == ("gold", "current")


def test_a_plain_apply_makes_no_gold(chassis: Any, vault: Path) -> None:
    _folder, plan = planned(chassis, vault)
    done = corpus(chassis).apply(plan.plan_id, actor="alex")
    assert done.kind == "applied", done.codes
    assert not (vault / "wiki" / "corpora").exists()


def test_a_machine_cannot_revise_an_official_note(chassis: Any, vault: Path) -> None:
    _folder, plan = planned(chassis, vault)
    corpus(chassis).apply(plan.plan_id, actor="alex", actor_kind="human", official=True)
    txn = module_of(chassis, "txn")
    result = txn.apply_operations(
        [
            {
                "action": "revise_note",
                "target": GUIDE,
                "base_hash": txn.live_hash(GUIDE),
                "body": "# Guide" + NL + NL + "Rewritten." + NL,
            }
        ],
        subject="test:official-revise",
        mode="reviewed",
        actor="automation",
    )
    assert result.kind == "held", result.codes
    assert "ACCESS_PROTECTED_TAG" in result.codes


def test_a_changed_source_makes_the_note_stale_until_it_is_attested_again(
    chassis: Any, vault: Path
) -> None:
    folder, plan = planned(chassis, vault)
    corpus(chassis).apply(plan.plan_id, actor="alex", actor_kind="human", official=True)
    write_note(
        folder, "guide.md", "# Guide" + NL + NL + "## Setup" + NL + NL + "Changed content." + NL
    )
    second = corpus(chassis).refresh(str(folder), corpus="chassis-docs")
    done = corpus(chassis).apply(second.plan_id, actor="alex")
    assert done.kind == "applied", done.codes
    assert tiers(chassis)[GUIDE] == ("gold", "stale")
    assert "Changed content." in (vault / GUIDE).read_text(encoding="utf-8")
    assert tiers(chassis)[CLI] == ("gold", "current")

    regranted = corpus(chassis).apply(
        second.plan_id, actor="alex", actor_kind="human", official=True
    )
    assert regranted.kind == "applied", (regranted.codes, regranted.data)
    assert tiers(chassis)[GUIDE] == ("gold", "current")
    assert len(list((vault / "data" / "trust" / "attestations").glob("*.json"))) == 2
