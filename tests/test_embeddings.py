"""Spec 0043: vectors in small files, partial coverage, a plan before an embedding run."""

from __future__ import annotations

import random
import sys
from pathlib import Path
from typing import Any

from assay_wiki.domain import vectors as vt
from assay_wiki.domain.shards import SHARD_BYTES_LIMIT, ShardStore, oversized
from tests.conftest import module_of
from tests.test_retrieval import EMBEDDER, doc, note, seed

# ---------------------------------------------------------------------------- pure vectors


def test_a_vector_survives_packing_and_is_a_quarter_of_the_text() -> None:
    vector = vt.normalise([random.Random(1).random() for _ in range(4096)])
    text = vt.pack(vector)
    back = vt.unpack(text)
    assert len(back) == 4096
    assert max(abs(a - b) for a, b in zip(vector, back, strict=True)) < 1e-6
    assert len(text) < 23_000  # JSON numbers would be ~80 KB


def test_shortening_keeps_the_head_and_the_length_one() -> None:
    short = vt.shorten([3.0, 4.0, 100.0, 100.0], 2)
    assert short == [0.6, 0.8]
    assert vt.shorten([3.0, 4.0], 0) == [0.6, 0.8]
    assert vt.shorten([3.0, 4.0], 9) == [0.6, 0.8]  # longer than the vector: all kept
    assert vt.dot([1.0, 0.0], [1.0, 0.0, 0.0]) == 0.0  # different spaces never match


def test_pieces_start_with_the_title_and_one_piece_is_the_old_behaviour() -> None:
    body = "Alpha. " * 300
    one = vt.split_chunks("Title", body, 500, 1)
    assert len(one) == 1 and one[0].startswith("Title" + chr(10)) and len(one[0]) <= 500
    text = "# One" + chr(10) + body + chr(10) + "# Two" + chr(10) + body
    many = vt.split_chunks("Title", text, 500, 4)
    assert 2 <= len(many) <= 4 and all(len(piece) <= 500 for piece in many)
    assert vt.split_chunks("", "", 500, 4) == []


def test_another_model_or_setting_is_another_store() -> None:
    base = vt.fingerprint("m1", 0, 1500, 1, "")
    assert base == vt.fingerprint("m1", 0, 1500, 1, "")
    others = {
        vt.fingerprint("m2", 0, 1500, 1, ""),
        vt.fingerprint("m1", 1024, 1500, 1, ""),
        vt.fingerprint("m1", 0, 1500, 4, ""),
        vt.fingerprint("m1", 0, 1500, 1, "doc: "),
    }
    assert len(others | {base}) == 5


def test_four_thousand_dimension_vectors_stay_in_small_files(tmp_path: Path) -> None:
    generator = random.Random(7)
    store = ShardStore(tmp_path / "v", "k", depth=vt.VECTOR_DEPTH)
    for number in range(1500):
        vector = vt.normalise([generator.random() for _ in range(4096)])
        store.put(vt.chunk_name(f"wiki/n{number}.md", 0), {"h": "x", "n": 1, "v": vt.pack(vector)})
    store.save()
    files = list((tmp_path / "v").glob("???.json"))
    assert files and not oversized(tmp_path / "v", vt.VECTOR_DEPTH)
    assert max(item.stat().st_size for item in files) < SHARD_BYTES_LIMIT
    again = ShardStore(tmp_path / "v", "k", depth=vt.VECTOR_DEPTH)
    assert len(again.items) == 1500
    assert ShardStore(tmp_path / "v", "other", depth=vt.VECTOR_DEPTH).items == {}


# ---------------------------------------------------------------------------- the module


def chassis_with(vault: Path, script: Path, **extra: Any) -> Any:
    from korodexios_core import Chassis, ChassisOptions

    from tests.conftest import REPO_ROOT

    overrides: dict[str, Any] = {
        "core.ipc.enabled": False,
        "core.log.file_enabled": False,
        "core.log.level": "CRITICAL",
        "modules.vault.root": str(vault),
        "modules.retrieval.embedder_command": f'"{sys.executable}" "{script}"',
        "modules.retrieval.embedder_model": "toy",
        # a machine-local kdx.local.yml must not bring a real reranker into these tests
        "modules.retrieval.reranker_command": "",
        "modules.retrieval.reranker_model": "",
    }
    overrides.update({f"modules.retrieval.{key}": value for key, value in extra.items()})
    instance = Chassis.create(
        ChassisOptions(
            home=REPO_ROOT, instance_lock=False, install_signals=False, cli_overrides=overrides
        )
    )
    instance.ensure_initialized()
    return instance


def test_a_plan_changes_nothing_and_apply_fills_the_store(vault: Path, tmp_path: Path) -> None:
    seed(vault)
    script = tmp_path / "embed.py"
    script.write_text(EMBEDDER, encoding="utf-8")
    instance = chassis_with(vault, script)
    try:
        module = module_of(instance, "retrieval")
        plan = module.embed_index()
        assert plan.kind == "embed_plan" and plan.codes == ("RETR_EMBED_PLAN",)
        assert plan.data["covered"] == 0 and plan.data["missing"] == plan.data["notes"] > 0
        assert not (vault / "var" / "retrieval" / "vectors-wiki").exists()
        done = module.embed_index(apply=True)
        assert done.kind == "embedded" and done.codes == ("RETR_EMBED_DONE",)
        assert done.data["missing"] == 0 and done.data["embedded"] == plan.data["missing"]
        again = module.embed_index()
        assert again.data["missing"] == 0 and again.data["covered"] == again.data["notes"]
        assert list((vault / "var" / "retrieval" / "vectors-wiki").glob("???.json"))
    finally:
        instance.shutdown()


def test_a_find_embeds_a_bounded_number_and_says_it_is_partial(vault: Path, tmp_path: Path) -> None:
    seed(vault)
    for number in range(80):
        note(vault, f"wiki/topics/filler{number}.md", doc(f"# Filler {number}", "", "Some words."))
    script = tmp_path / "embed.py"
    script.write_text(EMBEDDER, encoding="utf-8")
    instance = chassis_with(vault, script)
    try:
        module = module_of(instance, "retrieval")
        first = module.find("chassis", semantic=True)
        assert first.data["mode"] == "hybrid" and "RETR_SEMANTIC_PARTIAL" in first.codes
        covered = first.data["semantic"]["covered"]
        assert 0 < covered < first.data["semantic"]["total"]
        assert first.data["results"][0]["path"] == "wiki/topics/chassis.md"
        module.embed_index(apply=True)
        full = module.find("chassis", semantic=True)
        assert "RETR_SEMANTIC_PARTIAL" not in full.codes
        assert full.data["semantic"]["covered"] == full.data["semantic"]["total"]
    finally:
        instance.shutdown()


def test_a_shortened_vector_is_stored_short_and_another_setting_starts_empty(
    vault: Path, tmp_path: Path
) -> None:
    seed(vault)
    script = tmp_path / "embed.py"
    script.write_text(EMBEDDER, encoding="utf-8")
    instance = chassis_with(vault, script, embedder_dim_use=2)
    try:
        module = module_of(instance, "retrieval")
        module.embed_index(apply=True)
        store = module._vector_store("wiki")
        stored = [item for item in store.items.values() if "v" in item]
        assert stored and all(len(vt.unpack(item["v"])) == 2 for item in stored)
    finally:
        instance.shutdown()
    other = chassis_with(vault, script)  # full length: another fingerprint
    try:
        plan = module_of(other, "retrieval").embed_index()
        assert plan.data["covered"] == 0
    finally:
        other.shutdown()


def test_without_an_embedder_a_plan_is_refused(chassis: Any, vault: Path) -> None:
    seed(vault)
    refused = module_of(chassis, "retrieval").embed_index()
    assert refused.kind == "refused" and refused.codes == ("RETR_SEMANTIC_UNAVAILABLE",)


def test_a_window_follows_the_matching_line_not_the_top_of_the_note() -> None:
    body = chr(10).join(f"line {number} " + "x" * 40 for number in range(100))
    window = vt.window_around("Title", body, 80, 300)
    assert window.startswith("Title") and "line 80 " in window and "line 0 " not in window
    assert len(window) <= 300
    assert vt.window_around("", "", 5, 100) == ""
    assert "line 99" in vt.window_around("T", body, 500, 200)
