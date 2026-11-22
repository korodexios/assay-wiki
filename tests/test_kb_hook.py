"""Spec 0046 H-1..H-3: the memory reminder hook is short, citable and never blocks."""

from __future__ import annotations

import io
import json

import pytest

from assay_wiki import kb_client, kb_hook


def test_terms_keep_the_longest_distinct_words() -> None:
    query = kb_hook.terms("how do I configure the opnsense firewall rules for opnsense vlans")
    assert "opnsense" in query and "firewall" in query and "how" not in query.split()
    assert query.split().count("opnsense") == 1


def test_render_is_empty_without_a_match_and_citable_with_one() -> None:
    assert kb_hook.render({"verdict": "empty", "data": {"pieces": []}}) == ""
    block = kb_hook.render(
        {"verdict": "found", "data": {"pieces": [{"path": "wiki/a.md", "line": 7, "text": "x  y"}]}}
    )
    assert "wiki/a.md:7 - x y" in block


def test_a_short_prompt_asks_nothing() -> None:
    assert kb_hook.run(io.StringIO(json.dumps({"prompt": "ahoj"})), {}) == ""


def test_run_asks_for_context_and_prints_a_block(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[tuple[str, dict[str, object]]] = []

    def fake(name: str, arguments: dict[str, object], env: object, timeout: float = 0.0) -> str:
        asked.append((name, arguments))
        return json.dumps(
            {"verdict": "found", "data": {"pieces": [{"path": "p.md", "line": 1, "text": "t"}]}}
        )

    monkeypatch.setattr(kb_client, "get", fake)
    out = kb_hook.run(
        io.StringIO(json.dumps({"prompt": "explain the opnsense firewall rules"})), {}
    )
    assert asked[0][0] == "context" and "p.md:1" in out


def test_main_is_silent_on_any_failure(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO("not json"))
    kb_hook.main()
    assert capsys.readouterr().out == ""


def test_one_odd_word_falls_back_to_single_terms(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake(name: str, arguments: dict[str, object], env: object, timeout: float = 0.0) -> str:
        found = arguments["q"] == "opnsense"
        data = {"pieces": [{"path": "opnsense/p.md", "line": 1, "text": "t"}]} if found else {}
        return json.dumps({"verdict": "found" if found else "empty", "data": data})

    monkeypatch.setattr(kb_client, "get", fake)
    out = kb_hook.run(io.StringIO(json.dumps({"prompt": "nastavim opnsense pravidla teraz"})), {})
    assert "opnsense/p.md:1" in out


def test_a_single_word_fallback_needs_the_word_in_path_or_heading() -> None:
    table = {
        "verdict": "found",
        "data": {
            "pieces": [
                {
                    "path": "wiki/llama/cli.md",
                    "heading": "Common params",
                    "line": 9,
                    "text": "default",
                }
            ]
        },
    }
    assert kb_hook.render(table, "default", full=False) == ""
    assert "cli.md:9" in kb_hook.render(table, "llama", full=False)
    assert "cli.md:9" in kb_hook.render(table, "default threads", full=True)


def test_terms_drop_sentence_punctuation() -> None:
    assert kb_hook.terms("please configure the firewall.") == "please configure firewall"


def test_candidates_are_deterministic_and_keep_prompt_order_on_ties() -> None:
    assert kb_hook.candidates("abcd wxyz longer") == ["abcd wxyz longer", "longer", "abcd", "wxyz"]
    assert kb_hook.candidates("single") == ["single"]


def test_every_call_fits_the_hook_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    timeouts: list[float] = []

    def fake(name: str, arguments: dict[str, object], env: object, timeout: float = 0.0) -> str:
        timeouts.append(timeout)
        return json.dumps({"verdict": "empty", "data": {}})

    monkeypatch.setattr(kb_client, "get", fake)
    kb_hook.run(io.StringIO(json.dumps({"prompt": "alpha bravo charlie delta echo"})), {})
    assert len(timeouts) == 1 + kb_hook.MAX_FALLBACKS
    assert sum(timeouts) < 6


def test_a_partial_match_of_the_full_query_is_dropped() -> None:
    """H-5: search ranks a note matching part of the query; the hook shows only full matches."""
    piece = {"path": "wiki/a.md", "line": 2, "text": "t", "matched": ["core", "implementuj"]}
    answer = {"verdict": "found", "data": {"pieces": [piece]}}
    assert kb_hook.render(answer, "stiahni nove core implementuj", full=True) == ""
    assert "wiki/a.md:2" in kb_hook.render(answer, "core implementuj", full=True)
    piece["matched"] = ["nove", "core"]
    assert "wiki/a.md:2" in kb_hook.render(answer, "nové core", full=True)
    piece["matched"] = ["llama", "cpp", "server"]
    assert "wiki/a.md:2" in kb_hook.render(answer, "llama.cpp server", full=True)


def test_a_fallback_word_needs_the_path_of_third_party_docs() -> None:
    """H-5: under wiki/corpora a single word names some heading almost always."""
    piece = {
        "path": "wiki/corpora/llama_cpp/README.md",
        "heading": "Core Diffusion Parameters",
        "line": 1,
        "text": "t",
        "matched": ["core"],
    }
    answer = {"verdict": "found", "data": {"pieces": [piece]}}
    assert kb_hook.render(answer, "core", full=False) == ""
    piece["matched"] = ["llama"]
    assert "README.md:1" in kb_hook.render(answer, "llama", full=False)
    piece["matched"] = ["core"]
    piece["path"] = "wiki/notes/core.md"
    assert "wiki/notes/core.md:1" in kb_hook.render(answer, "core", full=False)
    piece["path"], piece["heading"] = "wiki/notes/x.md", "Scoring"
    assert kb_hook.render(answer, "core", full=False) == ""  # a whole word, not a substring
