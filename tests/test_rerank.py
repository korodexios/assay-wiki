"""Spec 0043 stage 2: the reranker, one model at a time, and kb models."""

from __future__ import annotations

import importlib.util
import sys
import threading
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import REPO_ROOT, module_of
from tests.test_embeddings import chassis_with
from tests.test_retrieval import EMBEDDER, doc, note, seed

# A reranker that likes the word "espresso" and logs when it ran.
RERANKER = doc(
    "import json, sys, time, pathlib",
    "data = json.load(sys.stdin)",
    "log = pathlib.Path(sys.argv[1])",
    "log.open('a').write('rerank ' + str(time.time()) + chr(10))",
    "docs = data['documents']",
    "print(json.dumps({'scores': [float(d.lower().count('espresso')) for d in docs]}))",
)
LOGGING_EMBEDDER = doc(
    "import json, sys, time, pathlib",
    "data = json.load(sys.stdin)",
    "pathlib.Path(sys.argv[1]).open('a').write('embed ' + str(time.time()) + chr(10))",
    "def vec(t):",
    "    t = t.lower()",
    "    return [t.count('coffee') + t.count('espresso'), t.count('chassis'), 0.01]",
    "print(json.dumps({'vectors': [vec(t) for t in data['texts']]}))",
)


def load_tool() -> Any:
    spec = importlib.util.spec_from_file_location("rerank_tool", REPO_ROOT / "tools" / "rerank.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["rerank_tool"] = module
    spec.loader.exec_module(module)
    return module


def test_the_tool_reads_results_in_any_order_and_refuses_gaps() -> None:
    tool = load_tool()
    answer = {
        "results": [{"index": 1, "relevance_score": 0.1}, {"index": 0, "relevance_score": 0.9}]
    }
    assert tool.scores_of(answer, 2) == [0.9, 0.1]
    assert tool.scores_of({"scores": [1, 2]}, 2) == [1.0, 2.0]
    cases: list[Any] = [
        {"results": [{"index": 0, "relevance_score": 1.0}]},
        {"results": [{"index": 5, "relevance_score": 1.0}, {"index": 0, "relevance_score": 1.0}]},
        {"results": [{"index": 0, "relevance_score": "x"}, {"index": 1, "relevance_score": 1}]},
        {"nothing": True},
        [],
    ]
    for broken in cases:
        with pytest.raises(ValueError):
            tool.scores_of(broken, 2)


def setup(vault: Path, tmp_path: Path) -> tuple[Path, Path, Path]:
    seed(vault)
    note(vault, "wiki/topics/drinks.md", doc("# Drinks", "", "Espresso is a strong coffee brew."))
    note(vault, "wiki/topics/tea.md", doc("# Tea", "", "Tea is a coffee alternative."))
    log = tmp_path / "calls.log"
    embed = tmp_path / "embed.py"
    rank = tmp_path / "rank.py"
    embed.write_text(LOGGING_EMBEDDER, encoding="utf-8")
    rank.write_text(RERANKER, encoding="utf-8")
    return log, embed, rank


def with_models(vault: Path, embed: Path, rank: Path, log: Path, **extra: Any) -> Any:
    instance = chassis_with(
        vault,
        embed,
        reranker_command=f'"{sys.executable}" "{rank}" "{log}"',
        reranker_model="toy-rank",
        **extra,
    )
    return instance


def test_rerank_reorders_the_best_hits_and_scores_them(vault: Path, tmp_path: Path) -> None:
    log, embed, rank = setup(vault, tmp_path)
    embed.write_text(LOGGING_EMBEDDER.replace("sys.argv[1]", repr(str(log))), encoding="utf-8")
    instance = with_models(
        vault, embed, rank, log, embedder_command=f'"{sys.executable}" "{embed}"'
    )
    try:
        module = module_of(instance, "retrieval")
        found = module.find("coffee", rerank=True)
        assert (
            found.data["mode"] == "lexical+rerank" and "RETR_RERANK_UNAVAILABLE" not in found.codes
        )
        top = found.data["results"][0]
        assert top["path"] == "wiki/topics/drinks.md" and top["rerank_score"] >= 1.0
        assert all("rerank_score" in row for row in found.data["results"])
    finally:
        instance.shutdown()


def test_a_reranker_that_is_missing_or_broken_leaves_the_ranking(
    vault: Path, tmp_path: Path
) -> None:
    seed(vault)
    note(vault, "wiki/topics/drinks.md", doc("# Drinks", "", "Espresso is a strong coffee brew."))
    embed = tmp_path / "embed.py"
    embed.write_text(EMBEDDER, encoding="utf-8")
    instance = chassis_with(vault, embed)
    try:
        module = module_of(instance, "retrieval")
        plain = module.find("coffee", semantic=True)
        asked = module.find("coffee", semantic=True, rerank=True)  # none configured
        assert "RETR_RERANK_UNAVAILABLE" in asked.codes or asked.data["mode"] == "hybrid"
        assert [r["path"] for r in asked.data["results"]] == [
            r["path"] for r in plain.data["results"]
        ]
    finally:
        instance.shutdown()
    broken = tmp_path / "broken.py"
    broken.write_text("import sys; sys.exit(3)", encoding="utf-8")
    instance = chassis_with(
        vault, embed, reranker_command=f'"{sys.executable}" "{broken}"', reranker_model="x"
    )
    try:
        module = module_of(instance, "retrieval")
        result = module.find("coffee", semantic=True, rerank=True)
        assert "RETR_RERANK_UNAVAILABLE" in result.codes
        assert result.data["mode"] == "hybrid"
        assert [r["path"] for r in result.data["results"]] == [
            r["path"] for r in plain.data["results"]
        ]
    finally:
        instance.shutdown()


def test_the_embedder_finishes_before_the_reranker_starts(vault: Path, tmp_path: Path) -> None:
    log, embed, rank = setup(vault, tmp_path)
    embed.write_text(LOGGING_EMBEDDER.replace("sys.argv[1]", repr(str(log))), encoding="utf-8")
    instance = with_models(vault, embed, rank, log)
    try:
        module = module_of(instance, "retrieval")
        found = module.find("coffee", semantic=True, rerank=True)
        assert found.data["mode"] == "hybrid+rerank"
    finally:
        instance.shutdown()
    kinds = [line.split()[0] for line in log.read_text(encoding="utf-8").splitlines()]
    assert "rerank" in kinds and kinds.index("rerank") > max(
        i for i, kind in enumerate(kinds) if kind == "embed"
    )
    assert kinds.count("rerank") == 1


def test_rerank_default_makes_semantic_rerank(vault: Path, tmp_path: Path) -> None:
    log, embed, rank = setup(vault, tmp_path)
    embed.write_text(LOGGING_EMBEDDER.replace("sys.argv[1]", repr(str(log))), encoding="utf-8")
    instance = with_models(vault, embed, rank, log, rerank_default=True)
    try:
        found = module_of(instance, "retrieval").find("coffee", semantic=True)
        assert found.data["mode"] == "hybrid+rerank"
    finally:
        instance.shutdown()


def test_a_busy_model_lock_gives_the_lexical_answer(vault: Path, tmp_path: Path) -> None:
    log, embed, rank = setup(vault, tmp_path)
    embed.write_text(LOGGING_EMBEDDER.replace("sys.argv[1]", repr(str(log))), encoding="utf-8")
    instance = with_models(vault, embed, rank, log)
    try:
        module = module_of(instance, "retrieval")
        rules = module.rules()
        object.__setattr__(rules, "model_lock_seconds", 0)
        paths = module._context.paths
        held = paths.lock("retrieval-models", timeout=1.0)
        try:
            blocked: dict[str, Any] = {}

            def other() -> None:
                blocked["result"] = module.find("coffee", semantic=True, rerank=True)

            # The same process cannot take an OS lock twice, so use a second thread's attempt.
            thread = threading.Thread(target=other)
            thread.start()
            thread.join(10)
            result = blocked["result"]
            assert "RETR_MODEL_BUSY" in result.codes
            assert result.data["mode"] == "lexical" and result.data["results"]
        finally:
            held.release()
        assert not log.exists() or "rerank" not in log.read_text(encoding="utf-8")
        free = module.find("coffee", semantic=True, rerank=True)
        assert "RETR_MODEL_BUSY" not in free.codes and free.data["mode"] == "hybrid+rerank"
    finally:
        instance.shutdown()


def test_models_reports_state_and_a_probe_calls_each_once(vault: Path, tmp_path: Path) -> None:
    log, embed, rank = setup(vault, tmp_path)
    embed.write_text(LOGGING_EMBEDDER.replace("sys.argv[1]", repr(str(log))), encoding="utf-8")
    instance = with_models(vault, embed, rank, log)
    try:
        module = module_of(instance, "retrieval")
        state = module.models()
        assert state.kind == "models" and state.codes == ("RETR_MODELS",)
        assert state.data["embedder"]["configured"] and state.data["reranker"]["configured"]
        assert state.data["embedder"]["coverage"]["covered"] == 0
        assert not log.exists()  # no probe: no model was called
        probed = module.models(probe=True)
        assert probed.data["reranker"]["probe"]["status"] in {"ok", "degraded"}
        assert probed.data["embedder"]["probe"]["dimension"] == 3
    finally:
        instance.shutdown()


def test_models_without_commands_say_off(chassis: Any, vault: Path) -> None:
    seed(vault)
    shown = module_of(chassis, "retrieval").models(probe=True)
    assert shown.data["embedder"]["configured"] is False
    assert shown.data["reranker"]["probe"] == {"status": "off"}
