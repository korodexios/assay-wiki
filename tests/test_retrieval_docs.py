"""Spec 0037, R-14 and R-15: official documentation is found first and listed on its own."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from assay_wiki.modules.retrieval.module import _docs_command, _find_command, _health_command
from tests.conftest import module_of, request_for
from tests.test_corpus import corpus, docs_corpus
from tests.test_import import outside, write_note

NL = chr(10)


def official(chassis: Any, vault: Path) -> Path:
    folder = outside(vault, "official")
    docs_corpus(folder)
    plan = corpus(chassis).refresh(str(folder), corpus="chassis-docs")
    done = corpus(chassis).apply(plan.plan_id, actor="alex", actor_kind="human", official=True)
    assert done.kind == "applied", done.codes
    return folder


def retrieval(chassis: Any) -> Any:
    return module_of(chassis, "retrieval")


def test_official_documentation_outranks_an_ordinary_note_that_matches_better(
    chassis: Any, vault: Path
) -> None:
    official(chassis, vault)
    path = vault / "wiki" / "topics" / "setup-tips.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(
        (
            NL.join(["# Setup tips", "", "Setup setup setup: read the manual manual manual."]) + NL
        ).encode()
    )
    found = retrieval(chassis).find("setup manual")
    rows = found.data["results"]
    assert rows[0]["path"].startswith("wiki/corpora/chassis-docs/"), rows
    assert rows[0]["tier"] == "gold"
    assert "wiki/topics/setup-tips.md" in [row["path"] for row in rows]


def test_docs_and_corpus_restrict_the_search(chassis: Any, vault: Path) -> None:
    official(chassis, vault)
    path = vault / "wiki" / "topics" / "setup-tips.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((NL.join(["# Setup tips", "", "Setup the manual."]) + NL).encode())
    only = retrieval(chassis).find("setup manual", docs=True)
    assert only.data["results"] and all(
        row["path"].startswith("wiki/corpora/") for row in only.data["results"]
    )
    one = retrieval(chassis).find("manual", corpus="chassis-docs")
    assert {row["path"] for row in one.data["results"]} == {"wiki/corpora/chassis-docs/guide.md"}
    assert retrieval(chassis).find("manual", corpus="other-docs").kind == "empty"
    for bad in ("../x", "a/b", ""):
        if bad:
            assert retrieval(chassis).find("manual", corpus=bad).codes == ("RETR_CORPUS_UNKNOWN",)


def test_docs_lists_each_corpus_with_its_trust(chassis: Any, vault: Path) -> None:
    assert retrieval(chassis).docs().kind == "empty"
    folder = official(chassis, vault)
    listed = retrieval(chassis).docs()
    assert listed.kind == "docs" and listed.codes == ("RETR_DOCS",)
    row = listed.data["corpora"][0]
    assert row["corpus"] == "chassis-docs" and row["files"] == 2 and row["notes"] == 2
    assert row["gold"] == 2 and row["stale"] == 0 and row["adapter_version"]
    assert row["search"] == "kdx kb find QUERY --corpus chassis-docs"
    write_note(
        folder,
        "guide.md",
        NL.join(["# Guide", "", "## Setup", "", "Read the manual twice.", ""]),
    )
    plan = corpus(chassis).refresh(str(folder), corpus="chassis-docs")
    assert corpus(chassis).apply(plan.plan_id, actor="alex").kind == "applied"
    after = retrieval(chassis).docs().data["corpora"][0]
    assert after["stale"] == 1 and after["gold"] == 1, after


def test_the_commands_and_the_guide_know_about_docs(chassis: Any, vault: Path) -> None:
    official(chassis, vault)
    assert _docs_command(request_for(chassis, as_json=True)) == 0
    ask = {"query": ["manual"], "as_json": True, "docs": True, "corpus": "", "semantic": False}
    assert _find_command(request_for(chassis, **ask)) == 0
    ask["corpus"] = "../x"
    assert _find_command(request_for(chassis, **ask)) == 20
    text = retrieval(chassis).guide().data["text"]
    assert "wiki/corpora/<name>/" in text and "--docs" in text


def test_a_corpus_keeps_its_identity_when_its_folder_moves(chassis: Any, vault: Path) -> None:
    """The same vault on another machine finds the same corpus, whatever the source path is."""
    first = outside(vault, "one")
    docs_corpus(first)
    plan = corpus(chassis).refresh(str(first), corpus="chassis-docs")
    assert corpus(chassis).apply(plan.plan_id, actor="alex", actor_kind="human").kind == "applied"
    moved = outside(vault, "two")
    docs_corpus(moved)
    again = corpus(chassis).refresh(str(moved), corpus="chassis-docs")
    assert {row["action"]: row["count"] for row in again.data["summary"]}["unchanged"] == 2
    write_note(moved, "guide.md", NL.join(["# Guide", "", "## Setup", "", "Read twice.", ""]))
    plan = corpus(chassis).refresh(str(moved), corpus="chassis-docs")
    assert corpus(chassis).apply(plan.plan_id, actor="alex").kind == "applied"
    assert len(list((vault / "data" / "corpora").glob("cp-*.json"))) == 1


def test_a_corpus_larger_than_one_attestation_is_written_in_several(
    chassis: Any, vault: Path, monkeypatch: Any
) -> None:
    """The contract caps notes per attestation; a bigger corpus must not be refused for it."""
    import dataclasses

    trust = module_of(chassis, "trust")
    monkeypatch.setattr(trust, "_rules", dataclasses.replace(trust._rules, max_notes=1))
    folder = outside(vault, "official")
    docs_corpus(folder)
    plan = corpus(chassis).refresh(str(folder), corpus="chassis-docs")
    done = corpus(chassis).apply(plan.plan_id, actor="alex", actor_kind="human", official=True)
    assert done.kind == "applied", done.codes
    row = retrieval(chassis).docs().data["corpora"][0]
    assert row["notes"] == 2 and row["gold"] == 2
    assert len(trust.attestations()) == 2


def test_health_says_what_needs_a_human_and_how_to_start(chassis: Any, vault: Path) -> None:
    assert retrieval(chassis).problems().codes == ("RETR_HEALTHY",)
    folder = official(chassis, vault)
    path = vault / "wiki" / "topics" / "broken.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((NL.join(["# Broken", "", "See [gone](missing-note.md)."]) + NL).encode())
    write_note(folder, "guide.md", NL.join(["# Guide", "", "## Setup", "", "Changed.", ""]))
    plan = corpus(chassis).refresh(str(folder), corpus="chassis-docs")
    assert corpus(chassis).apply(plan.plan_id, actor="alex").kind == "applied"
    found = retrieval(chassis).problems()
    assert found.kind == "attention" and found.codes == ("RETR_ATTENTION",)
    problems = {item["problem"]: item for item in found.data["items"]}
    stale = problems["documentation changed upstream and is not yet vouched for"]
    assert stale["where"] == "chassis-docs" and "--official" in stale["do"]
    assert "a link points at a note that does not exist" in problems
    assert _health_command(request_for(chassis, as_json=True)) == 30


def test_health_flags_a_note_too_large_for_editors(
    chassis: Any, vault: Path, monkeypatch: Any
) -> None:
    import dataclasses

    module = retrieval(chassis)
    monkeypatch.setattr(module, "_rules", dataclasses.replace(module._rules, large_note_bytes=1000))
    path = vault / "wiki" / "topics" / "huge.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(("# Huge" + NL + NL + "word " * 400 + NL).encode())
    found = module.problems()
    items = {item["problem"]: item for item in found.data["items"]}
    big = items["a note is too large for Obsidian and small models"]
    assert big["count"] == 1 and "huge.md" in big["where"][0]
    monkeypatch.setattr(module, "_rules", dataclasses.replace(module._rules, max_notes=1))
    assert "there are more notes than search covers" in {
        item["problem"] for item in module.problems().data["items"]
    }


def test_a_broken_link_inside_a_corpus_is_inherited_not_work(chassis: Any, vault: Path) -> None:
    """Spec 0037 R-17: the copy's dead links came with the source; a person's own stay work."""
    corpus_note = vault / "wiki" / "corpora" / "lib" / "guide.md"
    corpus_note.parent.mkdir(parents=True, exist_ok=True)
    corpus_note.write_text("# Guide\n\nSee [the API](api.md).\n", encoding="utf-8")
    health = retrieval(chassis).problems()
    assert health.data["inherited_links"] == 1
    assert not any("link" in str(item["problem"]) for item in health.data["items"])
    checks = {check.name: check for check in module_of(chassis, "projections").diagnostics()}
    assert checks["corpus-links"].severity.value == "info"
    assert "lint" not in checks
    own = vault / "wiki" / "inbox" / "mine.md"
    own.parent.mkdir(parents=True, exist_ok=True)
    own.write_text("# Mine\n\nSee [missing](gone.md).\n", encoding="utf-8")
    health = retrieval(chassis).problems()
    links = [item for item in health.data["items"] if "link" in str(item["problem"])]
    assert links and links[0]["where"] == ["wiki/inbox/mine.md"]
    lint = [c for c in module_of(chassis, "projections").diagnostics() if c.name == "lint"]
    assert len(lint) == 1 and lint[0].severity.value == "warning"
