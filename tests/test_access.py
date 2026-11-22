"""Spec 0018 acceptance: intent-scoped access over registered collections."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from assay_wiki.domain.access import (
    ACTOR_HUMAN,
    AccessContract,
    ambiguous_prefixes,
    evaluate,
    load_access,
    owner,
)
from assay_wiki.modules.access.module import (
    _access_check_command,
    _access_explain_command,
    _access_list_command,
)
from tests.conftest import REPO_ROOT, module_of, request_for

SCHEMA_DIR = REPO_ROOT / "contracts"


def access(chassis: Any) -> Any:
    """Return the access module."""
    return module_of(chassis, "access")


def contract() -> AccessContract:
    """Return the pinned access contract."""
    return load_access(SCHEMA_DIR)


def test_reading_captured_material_is_allowed(chassis: Any) -> None:
    decision = access(chassis).evaluate("read", "raw/inbox/a.md")
    assert decision.allowed is True
    assert decision.collection == "raw"
    assert decision.mode == "managed"
    assert decision.codes == ("ACCESS_ALLOWED",)


def test_a_read_only_collection_refuses_writes(chassis: Any) -> None:
    refused = access(chassis).evaluate("apply", "data/ledger/ledger.jsonl")
    assert refused.allowed is False
    assert refused.codes == ("ACCESS_DENIED",)
    assert refused.mode == "read_only"
    allowed = access(chassis).evaluate("propose", "wiki/x.md")
    assert allowed.allowed is True
    assert _access_check_command(request_for(chassis, intent="apply", path="data/x.jsonl")) == 20
    assert _access_check_command(request_for(chassis, intent="read", path="data/x.jsonl")) == 0


def test_an_unregistered_path_fails_closed(chassis: Any) -> None:
    for path in ("notes/x.md", "var/lib/x", "other/x.md"):
        decision = access(chassis).evaluate("read", path)
        assert decision.codes == ("ACCESS_UNREGISTERED",), path
    assert owner(contract(), "notes/x.md")[0] is None


def test_two_collections_on_one_prefix_stop(chassis: Any) -> None:
    base = contract()
    doubled = replace(
        base,
        collections=(
            *base.collections,
            replace(base.collections[0], name="raw_again"),
        ),
    )
    assert ambiguous_prefixes(doubled) == ("raw/",)
    decision = evaluate(doubled, "read", "raw/inbox/a.md")
    assert decision.codes == ("ACCESS_AMBIGUOUS_OWNERSHIP",)
    assert decision.allowed is False


def test_no_read_is_evaluated_before_content_is_opened(chassis: Any) -> None:
    decision = access(chassis).evaluate("read", "raw/quarantine/never-written.md")
    assert decision.allowed is False
    assert decision.codes == ("ACCESS_NO_READ",)
    assert "never opened" in decision.rule
    assert (
        _access_check_command(request_for(chassis, intent="read", path="raw/quarantine/x.md")) == 20
    )


def test_a_protected_tag_holds_instead_of_failing(chassis: Any) -> None:
    decision = access(chassis).evaluate(
        "create", "wiki/x.md", tags=("attested-corpus",), actor=ACTOR_HUMAN
    )
    assert decision.kind == "held"
    assert decision.codes == ("ACCESS_PROTECTED_TAG",)
    assert (
        _access_check_command(
            request_for(chassis, intent="create", path="wiki/x.md", tags=("attested-corpus",))
        )
        == 30
    )


def test_human_synthesis_is_not_for_proposals(chassis: Any) -> None:
    refused = access(chassis).evaluate("propose", "wiki/x.md", tags=("human-synthesis",))
    assert refused.codes == ("ACCESS_DENIED",)
    assert "human-authored synthesis" in refused.rule
    allowed = access(chassis).evaluate(
        "apply", "wiki/x.md", tags=("human-synthesis",), actor=ACTOR_HUMAN
    )
    assert allowed.allowed is True


def test_a_human_collection_changes_only_through_a_human(chassis: Any) -> None:
    automation = access(chassis).evaluate("apply", "review/cases/x.json")
    assert automation.codes == ("ACCESS_DENIED",)
    assert automation.mode == "human"
    human = access(chassis).evaluate("apply", "review/cases/x.json", actor=ACTOR_HUMAN)
    assert human.allowed is True


def test_an_unknown_intent_fails_closed(chassis: Any) -> None:
    decision = access(chassis).evaluate("destroy", "wiki/x.md")
    assert decision.codes == ("ACCESS_UNREGISTERED",)
    assert decision.collection == ""


def test_an_explanation_grants_nothing(chassis: Any) -> None:
    before = access(chassis).evaluate("apply", "data/x.jsonl")
    assert before.allowed is False
    explained = access(chassis).explain("apply", "data/x.jsonl")
    assert explained["rule"]
    assert explained["grants"] is False
    assert _access_explain_command(request_for(chassis, intent="apply", path="data/x.jsonl")) == 0
    after = access(chassis).evaluate("apply", "data/x.jsonl")
    assert after.codes == before.codes


def test_the_cli_lists_the_registration(chassis: Any) -> None:
    assert _access_list_command(request_for(chassis)) == 0
    names = [item.name for item in access(chassis).contract().collections]
    assert "wiki" in names and "raw_quarantine" in names


def test_apply_revalidates_access_against_the_current_contract(
    chassis: Any, vault: Path, monkeypatch: Any
) -> None:
    from tests.test_transactions import approved

    chain = approved(chassis, vault)
    base = access(chassis).contract()
    wiki = next(item for item in base.collections if item.name == "wiki")
    stripped = replace(
        base,
        collections=tuple(
            replace(item, intents=("read", "index", "model", "advise", "propose"))
            if item.name == "wiki"
            else item
            for item in base.collections
        ),
    )
    assert wiki.intents.count("create") == 1
    monkeypatch.setattr(access(chassis), "contract", lambda: stripped)
    result = module_of(chassis, "txn").apply_decision(chain["decision"].decision_id)
    assert result.kind == "refused"
    assert "ACCESS_DENIED" in result.codes
    assert not (vault / "wiki/inbox/chassis.md").exists()
    journals = vault / "data" / "transactions"
    assert not journals.is_dir() or list(journals.glob("*")) == []
