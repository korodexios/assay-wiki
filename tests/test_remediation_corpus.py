"""Phase 4.5: the corpus parser and diff (audit findings C2-12, C2-14, C2-15, C2-16)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from assay_wiki.domain import corpus as cp
from tests.conftest import module_of
from tests.test_corpus import docs_corpus
from tests.test_import import outside

NL = chr(10)
FENCE = chr(96) * 3


def decl(chassis: Any, name: str) -> Any:
    rules = module_of(chassis, "corpus").rules()
    return next(item for item in rules.adapters if item.type == name)


def candidate(path: str, text: str) -> cp.Candidate:
    return cp.Candidate(path=path, text=text, file_hash="0" * 64, extension=".md")


def test_a_horizontal_rule_is_not_an_unterminated_frontmatter() -> None:
    """C2-14: `---` in the middle of a note must not truncate it."""
    text = "# Title" + NL + NL + "Before." + NL + NL + "---" + NL + NL + "After." + NL
    assert cp.strip_frontmatter(text) == text


def test_frontmatter_with_crlf_or_at_the_very_end_is_recognised() -> None:
    assert cp.frontmatter_end("---" + NL + "tags: a" + NL + "---") != -1
    crlf = ("---" + NL + "tags: a" + NL + "---" + NL + "Body." + NL).replace(NL, "\r\n")
    assert cp.strip_frontmatter(crlf).strip() == "Body."


def test_a_callout_keeps_its_words(chassis: Any) -> None:
    """C2-14: the callout marker is decoration, so losing its word is not lost content."""
    text = "# Title" + NL + NL + "> [!warning] Careful here" + NL
    assert cp.content_lost(decl(chassis, "kdx-docs"), [candidate("a.md", text)])[0] == ""


def test_ordinary_links_are_not_broken(chassis: Any) -> None:
    """C2-14: mail links, titled links and asset images resolve outside the corpus."""
    text = "# T" + NL + NL + '[m](mailto:a@b.c) [a](b.md "Title") ![i](assets/pic.png)' + NL
    found = cp.broken_links(
        decl(chassis, "kdx-docs"), [candidate("a.md", text), candidate("b.md", "# B" + NL)]
    )
    assert found == ("", "")


def test_links_to_other_kinds_of_file_are_not_the_corpus_claim(chassis: Any) -> None:
    """A dead link to upstream source code is ignored, a dead link to a document is not."""
    text = "# T" + NL + NL + "[c](common/parser.h) [h](../frontend/page.html) [d](gone.md)" + NL
    found = cp.broken_links(decl(chassis, "kdx-docs"), [candidate("a.md", text)])
    assert found == ("a.md", "gone.md")


def test_a_site_link_without_the_extension_names_the_page(chassis: Any) -> None:
    text = "# T" + NL + NL + "[g](./guide) [d](docs/) [x](./nowhere)" + NL
    pages = [
        candidate("a.md", text),
        candidate("guide.md", "# G" + NL),
        candidate("docs/one.md", "# 1" + NL),
    ]
    found = cp.broken_links(decl(chassis, "kdx-docs"), pages)
    assert found == ("a.md", "./nowhere")


def test_code_that_looks_like_a_link_is_not_a_link(chassis: Any) -> None:
    """A C++ lambda in a fence or a span is code, not a dead link."""
    text = (
        "# T"
        + NL
        + NL
        + FENCE
        + "cpp"
        + NL
        + "run([&](builder & p) {});"
        + NL
        + FENCE
        + NL
        + NL
        + "Use `[&](cb & p)` here."
        + NL
    )
    found = cp.broken_links(decl(chassis, "kdx-docs"), [candidate("a.md", text)])
    assert found == ("", "")


def test_a_markdown_table_is_detected() -> None:
    assert cp.TABLE.search("| name | what |" + NL + "| --- | --- |" + NL + "| run | one |" + NL)


def test_code_blocks_keep_their_spacing() -> None:
    """C2-15: heading normalisation must not rewrite what is inside a fence."""
    text = FENCE + NL + "#   comment" + NL + NL + NL + NL + "x" + NL + FENCE + NL
    assert cp.normalize_heading_spacing(text) == text


def test_only_declared_extensions_and_small_files_are_read(chassis: Any, vault: Path) -> None:
    """C2-16: a .json or oversize file in a corpus is not captured."""
    folder = outside(vault, "walk")
    docs_corpus(folder)
    (folder / "data.json").write_text("{}", encoding="utf-8")
    (folder / "huge.md").write_text("x" * (cp.MAX_FILE_BYTES + 1), encoding="utf-8")
    rules = module_of(chassis, "corpus").rules()
    paths = {item.path for item in cp.walk_corpus(folder, rules)}
    assert "data.json" not in paths and "huge.md" not in paths
    assert "guide.md" in paths


def test_a_source_that_returns_to_an_older_version_is_registered_again(
    chassis: Any, vault: Path
) -> None:
    """C2-13: v1 -> v2 -> v1 ends with v1 as the live capture and no drift."""
    identity = module_of(chassis, "identity")
    path = vault / "raw" / "n.md"
    v1 = ("# Note" + NL + NL + "First." + NL).encode("utf-8")
    v2 = ("# Note" + NL + NL + "Second." + NL).encode("utf-8")
    path.write_bytes(v1)
    first = identity.capture(path)
    path.write_bytes(v2)
    second = identity.capture(path, supersede_locator=True)
    assert second.identity.source_id != first.identity.source_id
    path.write_bytes(v1)
    third = identity.capture(path, supersede_locator=True)
    assert third.identity.source_id == first.identity.source_id
    assert identity.drift() == ()
    live = [r for r in identity.records() if not r.superseded_by]
    assert [r.source_id for r in live] == [first.identity.source_id]


def test_an_oversize_import_file_is_never_read(chassis: Any, vault: Path, monkeypatch: Any) -> None:
    """IM-01: size is checked before the bytes are loaded."""
    from pathlib import Path as P

    from assay_wiki.domain import importer as imp
    from tests.test_import import write_note

    folder = outside(vault, "big-src")
    write_note(folder, "small.md", "# S" + NL + NL + "ok." + NL)
    write_note(folder, "big.md", "x" * 2_000_000)
    reads: list[str] = []
    original = P.read_bytes

    def spy(self: Any) -> bytes:
        reads.append(self.name)
        return original(self)

    monkeypatch.setattr(P, "read_bytes", spy)
    rules = module_of(chassis, "importer").rules()
    imp.walk_candidates(folder, rules)
    assert "big.md" not in reads


def test_a_note_with_crlf_endings_can_be_retired_and_restored_exactly(
    chassis: Any, vault: Path
) -> None:
    """C2-23/B2-03: a move keeps the bytes it moves, whatever they are."""
    from tests.test_retirement import approve, pair, retire_pair, retirement

    target, _linking = pair(vault)
    original = target.read_bytes().replace(bytes([10]), bytes([13, 10]))
    target.write_bytes(original)
    queued = retire_pair(chassis, vault)
    approve(chassis, queued.case_id)
    applied = retirement(chassis).apply(queued.plan_id, actor="alex")
    assert applied.kind == "applied", applied.codes
    restored = retirement(chassis).restore("wiki/topics/chassis.md", actor="alex")
    assert restored.kind == "restored", restored.codes
    assert target.read_bytes() == original


def test_a_file_the_adapter_rewrites_is_unchanged_on_the_next_refresh(
    chassis: Any, vault: Path
) -> None:
    """C2-12: the registration remembers the external bytes, not only the normalized capture."""
    from tests.test_corpus import counts, obsidian_corpus

    folder = outside(vault, "rewritten")
    obsidian_corpus(folder)
    corpus = module_of(chassis, "corpus")
    first = corpus.refresh(str(folder), corpus="rewritten")
    assert corpus.apply(first.plan_id, actor="alex").kind == "applied"
    second = corpus.refresh(str(folder), corpus="rewritten")
    summary = counts(second)
    assert summary["unchanged"] == 3 and sum(summary.values()) == 3, summary
