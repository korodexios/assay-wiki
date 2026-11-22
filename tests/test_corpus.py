"""M10d: a corpus refresh runs a declared adapter, validates it, and shows a classified diff."""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

from assay_wiki.modules.corpus.module import (
    _corpus_adapters_command,
    _corpus_apply_command,
    _corpus_list_command,
    _corpus_refresh_command,
)
from tests.conftest import module_of, request_for
from tests.test_import import outside, sources, write_note

NL = chr(10)
FENCE = chr(96) * 3


def corpus(chassis: Any) -> Any:
    return module_of(chassis, "corpus")


def docs_corpus(folder: Path, files: dict[str, str] | None = None) -> Path:
    """A corpus in the chassis documentation dialect: headings, fences, tables."""
    body = files or {
        "guide.md": (
            "# Guide"
            + NL
            + NL
            + "## Setup"
            + NL
            + NL
            + "Read the manual."
            + NL
            + NL
            + "## Run"
            + NL
            + NL
            + FENCE
            + "bash"
            + NL
            + "kdx run --once"
            + NL
            + FENCE
            + NL
        ),
        "cli.md": (
            "# CLI"
            + NL
            + NL
            + "## Commands"
            + NL
            + NL
            + "| name | what |"
            + NL
            + "| --- | --- |"
            + NL
            + "| run | one pass |"
            + NL
            + NL
            + "## Flags"
            + NL
            + NL
            + "Every command answers with --json."
            + NL
        ),
    }
    for rel, text in body.items():
        write_note(folder, rel, text)
    return folder


def obsidian_corpus(folder: Path, files: dict[str, str] | None = None) -> Path:
    body = files or {
        "daily.md": (
            "---"
            + NL
            + "tags:"
            + NL
            + "  - daily"
            + NL
            + "---"
            + NL
            + NL
            + "Linked to [[topics/chassis|the chassis]] and [[topics/kit]]. #note"
            + NL
        ),
        "topics/chassis.md": (
            "---"
            + NL
            + "tags:"
            + NL
            + "  - topic"
            + NL
            + "---"
            + NL
            + NL
            + "The chassis is read-only. See [[daily]]. #note"
            + NL
        ),
        "topics/kit.md": (
            "---"
            + NL
            + "tags:"
            + NL
            + "  - topic"
            + NL
            + "---"
            + NL
            + NL
            + "The kit is the contract bundle. #note"
            + NL
        ),
    }
    for rel, text in body.items():
        write_note(folder, rel, text)
    return folder


def counts(plan: Any) -> dict[str, int]:
    return {str(item["action"]): int(item["count"]) for item in plan.data["summary"]}


def cite_note(chassis: Any, vault: Path, relative: str, source_ids: tuple[str, ...]) -> None:
    """Write a knowledge note through the spine, citing exactly those source ids."""
    from assay_wiki.domain.cases import CaseBase, Evidence

    review = module_of(chassis, "review")
    identity = module_of(chassis, "identity")
    evidence = []
    for source_id in source_ids:
        record = identity.find(source_id)
        assert record is not None, source_id
        evidence.append(
            Evidence(
                kind="source",
                hash=str(record.file_hash),
                source_id=source_id,
                locator=str(record.locator),
            )
        )
    case = review.open(
        "drift",
        relative,
        "SOURCE_NEW",
        tuple(evidence),
        CaseBase(bundle_fingerprint=""),
    )
    decided = review.decide(case.case_id, action="approve", actor="alex")
    assert decided.kind == "recorded", decided.codes
    body = "# Page" + NL + NL + "Grounded in the corpus." + NL
    applied = module_of(chassis, "txn").apply_operations(
        [{"action": "create_note", "target": relative, "body": body}],
        subject="decision:" + str(decided.decision.decision_id),
        mode="reviewed",
        decision_id=str(decided.decision.decision_id),
    )
    assert applied.kind == "applied", applied.codes


def reopened(chassis: Any) -> list[Any]:
    return [
        item
        for item in module_of(chassis, "review").cases()
        if item.reason_code == "CORPUS_REOPENED"
    ]


def refresh_record(chassis: Any, plan_id: str) -> dict[str, Any]:
    for record in corpus(chassis).refreshes():
        if str(record["plan_id"]) == plan_id:
            return dict(record)
    raise AssertionError("no refresh record carries " + plan_id)


def test_a_real_change_is_classified_and_shown(chassis: Any, vault: Path) -> None:
    folder = outside(vault, "corpus")
    docs_corpus(folder)
    first = corpus(chassis).refresh(str(folder), corpus="chassis-docs")
    assert first.kind == "planned"
    assert first.data["type"] == "korodexios-docs"
    assert first.data["adapter_version"] == "1"
    applied = corpus(chassis).apply(first.plan_id, actor="alex")
    assert applied.kind == "applied"
    assert len(sources(chassis)) == 2

    write_note(
        folder,
        "guide.md",
        "# Guide" + NL + NL + "## Setup" + NL + NL + "Read the manual twice." + NL,
    )
    second = corpus(chassis).refresh(str(folder), corpus="chassis-docs")
    assert second.kind == "planned"
    assert counts(second) == {
        "content_changed": 1,
        "new": 0,
        "formatting_only": 0,
        "removed": 0,
        "unchanged": 1,
    }
    assert (
        _corpus_refresh_command(
            request_for(chassis, source=str(folder), corpus_name="chassis-docs")
        )
        == 0
    )
    before = len(sources(chassis))
    done = corpus(chassis).apply(second.plan_id, actor="alex")
    assert done.kind == "applied"
    assert len(sources(chassis)) == before + 1
    module_of(chassis, "scan").rescan()
    # The apply superseded the old capture at the same locator, so the live record
    # matches the live bytes: the change is fully settled, no phantom drift remains.
    assert module_of(chassis, "preflight").verdict().state == "no_work"
    assert _corpus_apply_command(request_for(chassis, plan_id=second.plan_id, actor="alex")) == 10
    assert _corpus_list_command(request_for(chassis)) == 0


def test_apply_supersedes_the_previous_capture_by_identity(chassis: Any, vault: Path) -> None:
    folder = outside(vault, "corpus")
    docs_corpus(folder)
    first = corpus(chassis).refresh(str(folder), corpus="chassis-docs")
    corpus(chassis).apply(first.plan_id, actor="alex")
    old = {str(item.locator): item for item in sources(chassis)}
    old_ids = {str(item.locator): str(item.source_id) for item in sources(chassis)}
    write_note(
        folder, "guide.md", "# Guide" + NL + NL + "## Setup" + NL + NL + "Changed content." + NL
    )
    second = corpus(chassis).refresh(str(folder), corpus="chassis-docs")
    done = corpus(chassis).apply(second.plan_id, actor="alex")
    assert done.kind == "applied"
    after = {str(item.locator): item for item in sources(chassis)}
    assert after["corpora/chassis-docs/guide.md"].supersedes
    superseded = [
        item
        for item in sources(chassis)
        if str(item.source_id) == old_ids["corpora/chassis-docs/guide.md"]
    ]
    assert superseded and superseded[0].superseded_by
    assert (
        after["corpora/chassis-docs/cli.md"].source_id
        == old["corpora/chassis-docs/cli.md"].source_id
    )
    record = next(item for item in corpus(chassis).corpora() if item["name"] == "chassis-docs")
    assert record["adapter"] == "korodexios-docs"
    assert record["adapter_version"] == "1"
    assert record["classification"]["score"] >= 2


def test_a_formatting_only_refresh_is_no_work(chassis: Any, vault: Path) -> None:
    folder = outside(vault, "corpus")
    docs_corpus(folder)
    first = corpus(chassis).refresh(str(folder), corpus="chassis-docs")
    corpus(chassis).apply(first.plan_id, actor="alex")
    before = len(sources(chassis))
    write_note(
        folder,
        "guide.md",
        "# Guide"
        + NL
        + NL
        + "##   Setup"
        + NL
        + NL
        + "Read the manual."
        + NL
        + NL
        + "##   Run"
        + NL
        + NL
        + FENCE
        + "bash"
        + NL
        + "kdx run --once"
        + NL
        + FENCE
        + NL
        + NL
        + NL,
    )
    write_note(
        folder,
        "cli.md",
        "# CLI"
        + NL
        + NL
        + "##   Commands"
        + NL
        + NL
        + "| name | what |"
        + NL
        + "| --- | --- |"
        + NL
        + "| run | one pass |"
        + NL
        + NL
        + "##   Flags"
        + NL
        + NL
        + "Every command answers with --json."
        + NL,
    )
    again = corpus(chassis).refresh(str(folder), corpus="chassis-docs")
    assert again.kind == "nothing"
    assert "CORPUS_NO_CHANGE" in again.codes
    assert "CORPUS_FORMATTING_ONLY" in again.codes
    assert counts(again)["formatting_only"] == 2
    assert len(sources(chassis)) == before
    assert (
        _corpus_refresh_command(
            request_for(chassis, source=str(folder), corpus_name="chassis-docs")
        )
        == 10
    )


def test_an_obsidian_corpus_enters_through_its_own_adapter(chassis: Any, vault: Path) -> None:
    folder = outside(vault, "corpus")
    obsidian_corpus(folder)
    plan = corpus(chassis).refresh(str(folder), corpus="vault-notes")
    assert plan.kind == "planned"
    assert plan.data["type"] == "obsidian-vault"
    applied = corpus(chassis).apply(plan.plan_id, actor="alex")
    assert applied.kind == "applied"
    captured = {str(item.locator): item for item in sources(chassis)}
    text = (vault / "raw" / "corpora" / "vault-notes" / "daily.md").read_text(encoding="utf-8")
    assert "[[topics/chassis|the chassis]]" not in text
    assert "[the chassis](topics/chassis.md)" in text
    nested = (vault / "raw" / "corpora" / "vault-notes" / "topics" / "chassis.md").read_text(
        encoding="utf-8"
    )
    assert "[daily](../daily.md)" in nested
    assert not text.startswith("---")
    assert captured["corpora/vault-notes/daily.md"].origin == "external"


def test_an_unclassifiable_corpus_is_held_until_a_human_chooses(chassis: Any, vault: Path) -> None:
    folder = outside(vault, "corpus")
    write_note(folder, "guide.rst", "Guide" + NL + "=====" + NL + NL + "Text." + NL)
    held = corpus(chassis).refresh(str(folder), corpus="rst-docs")
    assert held.kind == "held"
    assert held.codes[0] == "CORPUS_TYPE_UNKNOWN"
    cases = [item for item in module_of(chassis, "review").cases() if item.kind == "scope_exceeded"]
    assert len(cases) == 1
    assert (
        _corpus_refresh_command(request_for(chassis, source=str(folder), corpus_name="rst-docs"))
        == 31
    )
    chosen = corpus(chassis).refresh(str(folder), corpus="rst-docs", adapter="plain-markdown")
    assert chosen.kind == "planned"
    assert chosen.data["chosen_by"] == "human"
    applied = corpus(chassis).apply(chosen.plan_id, actor="alex")
    assert applied.kind == "applied"
    record = next(item for item in corpus(chassis).corpora() if item["name"] == "rst-docs")
    assert record["adapter"] == "plain-markdown"
    assert record["chosen_by"] == "alex"


def test_an_ambiguous_corpus_is_held_with_both_scores(chassis: Any, vault: Path) -> None:
    folder = outside(vault, "corpus")
    write_note(
        folder,
        "one.md",
        "# One" + NL + NL + "## Two" + NL + NL + "## Three" + NL + NL + "Body." + NL,
    )
    write_note(folder, "two.md", "Just a paragraph of ordinary prose here." + NL)
    held = corpus(chassis).refresh(str(folder), corpus="mixed")
    assert held.kind == "held"
    assert held.codes[0] == "CORPUS_TYPE_AMBIGUOUS"
    scores = {str(row["adapter"]): int(row["value"]) for row in held.data["signals"]}
    assert scores["korodexios-docs"] == scores["plain-markdown"]
    assert (
        _corpus_refresh_command(request_for(chassis, source=str(folder), corpus_name="mixed")) == 31
    )


def test_a_drifted_adapter_declaration_refuses_the_refresh(chassis: Any, vault: Path) -> None:
    folder = outside(vault, "corpus")
    docs_corpus(folder)
    module = corpus(chassis)
    saved = module.rules()
    widened = [
        dataclasses.replace(adapter, version="2") if adapter.type == "korodexios-docs" else adapter
        for adapter in saved.adapters
    ]
    module.set_rules(dataclasses.replace(saved, adapters=tuple(widened)))
    try:
        refused = module.refresh(str(folder), corpus="chassis-docs")
        assert refused.kind == "refused"
        assert refused.codes == ("CORPUS_ADAPTER_MISMATCH",)
        assert (
            _corpus_refresh_command(
                request_for(chassis, source=str(folder), corpus_name="chassis-docs")
            )
            == 20
        )
    finally:
        module.set_rules(saved)


def test_mangled_adapter_output_fails_closed(chassis: Any, vault: Path) -> None:
    folder = outside(vault, "corpus")
    obsidian_corpus(
        folder,
        files={
            "daily.md": (
                "---"
                + NL
                + "tags:"
                + NL
                + "  - daily"
                + NL
                + "---"
                + NL
                + NL
                + "Linked to [[topics/chassis|the chassis]]. #note"
                + NL
            ),
            "topics/chassis.md": "---"
            + NL
            + "tags:"
            + NL
            + "  - topic"
            + NL
            + NL
            + "The chassis is read-only. #note"
            + NL,
        },
    )
    held = corpus(chassis).refresh(str(folder), corpus="vault-notes")
    assert held.kind == "held"
    assert held.codes[0] == "CORPUS_CONTENT_LOST"
    assert held.data["path"] == "topics/chassis.md"
    assert sources(chassis) == ()
    assert (
        _corpus_refresh_command(request_for(chassis, source=str(folder), corpus_name="vault-notes"))
        == 31
    )

    broken = outside(vault, "links")
    obsidian_corpus(
        broken,
        files={
            "daily.md": (
                "---"
                + NL
                + "tags:"
                + NL
                + "  - daily"
                + NL
                + "---"
                + NL
                + NL
                + "Linked to [[nowhere]]. #note"
                + NL
            ),
        },
    )
    again = corpus(chassis).refresh(str(broken), corpus="vault-links")
    # a link that already points at nothing in the source is the author's loose end: reported,
    # never a reason to refuse the whole corpus
    assert again.kind == "planned", again.codes
    assert again.data["dead_links"]["count"] == 1
    assert again.data["dead_links"]["examples"][0]["path"] == "daily.md"
    assert sources(chassis) == ()

    moved = outside(vault, "moved")
    obsidian_corpus(
        moved,
        files={
            "index.md": "# Index" + NL + NL + "See [[deep]]." + NL,
            "topics/deep.md": "# Deep" + NL + NL + "Here." + NL,
        },
    )
    # a wiki link that resolves by name in the source but not once rewritten is the system's
    # fault, and does hold
    held = corpus(chassis).refresh(str(moved), corpus="vault-moved")
    assert held.kind == "held" and held.codes[0] == "CORPUS_LINK_BROKEN"


def test_the_plan_id_is_consent(chassis: Any, vault: Path) -> None:
    folder = outside(vault, "corpus")
    docs_corpus(folder)
    plan = corpus(chassis).refresh(str(folder), corpus="chassis-docs")
    first = corpus(chassis).apply(plan.plan_id, actor="alex")
    assert first.kind == "applied"
    again = corpus(chassis).apply(plan.plan_id, actor="alex")
    assert again.kind == "replayed"
    assert again.codes == ("CORPUS_PLAN_REPLAYED",)
    assert again.refresh_id == first.refresh_id
    assert _corpus_apply_command(request_for(chassis, plan_id="0" * 64, actor="alex")) == 20


def test_a_corpus_that_moves_after_the_preview_makes_the_plan_stale(
    chassis: Any, vault: Path
) -> None:
    folder = outside(vault, "corpus")
    docs_corpus(folder)
    plan = corpus(chassis).refresh(str(folder), corpus="chassis-docs")
    write_note(folder, "extra.md", "# Extra" + NL + NL + "## More" + NL + NL + "Late arrival." + NL)
    stale = corpus(chassis).apply(plan.plan_id, actor="alex")
    assert stale.kind == "stale"
    assert stale.codes == ("CORPUS_STALE",)
    assert sources(chassis) == ()
    assert _corpus_apply_command(request_for(chassis, plan_id=plan.plan_id, actor="alex")) == 40


def test_the_published_bound_bounds_one_refresh(chassis: Any, vault: Path) -> None:
    folder = outside(vault, "corpus")
    docs_corpus(folder)
    module = corpus(chassis)
    saved = module.rules()
    module.set_rules(dataclasses.replace(saved, max_files=1))
    try:
        held = module.refresh(str(folder), corpus="chassis-docs")
        assert held.kind == "held"
        assert held.codes == ("CORPUS_SCOPE_EXCEEDED",)
        assert (
            _corpus_refresh_command(
                request_for(chassis, source=str(folder), corpus_name="chassis-docs")
            )
            == 31
        )
    finally:
        module.set_rules(saved)


def test_a_content_change_reopens_review_for_the_notes_that_cite_it(
    chassis: Any, vault: Path
) -> None:
    """Scenario 22: changed items re-open review; unchanged ones do not."""
    folder = outside(vault, "corpus")
    docs_corpus(folder)
    write_note(
        folder,
        "extra.md",
        "# Extra" + NL + NL + "## More" + NL + NL + "Steady as she goes." + NL,
    )
    first = corpus(chassis).refresh(str(folder), corpus="chassis-docs")
    assert corpus(chassis).apply(first.plan_id, actor="alex").kind == "applied"
    ids = {str(item.locator): str(item.source_id) for item in sources(chassis)}
    cite_note(
        chassis,
        vault,
        "wiki/inbox/moved.md",
        (ids["corpora/chassis-docs/guide.md"], ids["corpora/chassis-docs/cli.md"]),
    )
    cite_note(chassis, vault, "wiki/inbox/steady.md", (ids["corpora/chassis-docs/extra.md"],))

    write_note(
        folder,
        "guide.md",
        "# Guide" + NL + NL + "## Setup" + NL + NL + "Read the manual twice." + NL,
    )
    write_note(
        folder,
        "cli.md",
        "# CLI" + NL + NL + "## Commands" + NL + NL + "Run it once, then again." + NL,
    )
    second = corpus(chassis).refresh(str(folder), corpus="chassis-docs")
    assert counts(second)["content_changed"] == 2
    done = corpus(chassis).apply(second.plan_id, actor="alex")
    assert done.kind == "applied"
    assert "CORPUS_REOPENED" in done.codes

    cases = reopened(chassis)
    assert len(cases) == 1, [item.target for item in cases]
    assert cases[0].kind == "drift"
    assert cases[0].target == "wiki/inbox/moved.md"
    cited = {str(item.source_id) for item in cases[0].evidence}
    assert cited == {ids["corpora/chassis-docs/guide.md"], ids["corpora/chassis-docs/cli.md"]}

    record = refresh_record(chassis, second.plan_id)
    assert record["opened"] == [cases[0].case_id]
    assert done.data["opened"] == [cases[0].case_id]

    replay = corpus(chassis).apply(second.plan_id, actor="alex")
    assert replay.kind == "replayed"
    assert len(reopened(chassis)) == 1


def test_a_refresh_leaves_no_uncaptured_file(chassis: Any, vault: Path) -> None:
    """D-10: the capture layer and the source records stay one-to-one."""
    first = outside(vault, "corpus-a")
    docs_corpus(first)
    alpha = corpus(chassis).refresh(str(first), corpus="alpha")
    assert corpus(chassis).apply(alpha.plan_id, actor="alex").kind == "applied"

    twin = outside(vault, "corpus-b")
    docs_corpus(twin)
    beta = corpus(chassis).refresh(str(twin), corpus="beta")
    applied = corpus(chassis).apply(beta.plan_id, actor="alex")
    assert applied.kind == "applied", applied.codes

    assert not (vault / "raw" / "corpora" / "beta" / "guide.md").exists(), (
        "a refresh may not leave a file the source records never named"
    )
    report = module_of(chassis, "scan").rescan()
    findings = {str(item.code) for item in report.findings}
    assert "SOURCE_NEW" not in findings
    assert "SOURCE_DUPLICATE" not in findings

    registration = next(
        item for item in corpus(chassis).corpora() if str(item["name"]) == "beta"
    )
    assert sorted(str(entry["locator"]) for entry in registration["files"]) == [
        "corpora/alpha/cli.md",
        "corpora/alpha/guide.md",
    ]
    assert len(sources(chassis)) == 2


def test_the_declared_adapters_are_readable(chassis: Any, vault: Path) -> None:
    declared = corpus(chassis).adapters()
    assert [item["type"] for item in declared] == [
        "korodexios-docs",
        "obsidian-vault",
        "plain-markdown",
    ]
    assert _corpus_adapters_command(request_for(chassis)) == 0
    assert _corpus_list_command(request_for(chassis)) == 10
    assert corpus(chassis).corpora() == ()
