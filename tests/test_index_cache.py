"""The persistent caches are derived and disposable: they save time and never change an answer."""

from __future__ import annotations

import contextlib
import shutil
from pathlib import Path
from typing import Any

from assay_wiki.domain import projections as pj
from assay_wiki.domain.services import vault_layout
from assay_wiki.domain.shards import SHARD_BYTES_LIMIT, ShardStore, oversized
from tests.conftest import module_of
from tests.test_retrieval import doc, note, retrieval

NL = chr(10)


def seed(vault: Path) -> None:
    note(vault, "wiki/a.md", doc("# Tunnels", "", "WireGuard tunnels and keys."))
    note(vault, "wiki/b.md", doc("# Firewall", "", "Rules, NAT and ports. See [[a]]."))


def answers(chassis: Any) -> list[tuple[str, float]]:
    result = retrieval(chassis).find("wireguard tunnels")
    return [(row["path"], row["score"]) for row in result.data["results"]]


def forget(chassis: Any) -> None:
    module = retrieval(chassis)
    module._parsed, module._indexes, module._stores = {}, {}, {}


def test_the_saved_index_gives_the_same_answers_and_survives_deletion(
    chassis: Any, vault: Path
) -> None:
    seed(vault)
    first = answers(chassis)
    folder = vault / "var" / "retrieval" / "index-wiki"
    assert first
    assert list(folder.glob("??.json"))
    assert not oversized(folder)

    forget(chassis)
    assert answers(chassis) == first, "read back from the saved index"
    shutil.rmtree(folder)
    forget(chassis)
    assert answers(chassis) == first
    assert list(folder.glob("??.json")), "rebuilt when gone"


def test_a_saved_index_does_not_read_the_text_until_it_is_needed(chassis: Any, vault: Path) -> None:
    import os
    import time

    seed(vault)
    old = time.time() - 3600
    for name in ("a.md", "b.md"):
        os.utime(vault / "wiki" / name, (old, old))
    answers(chassis)  # builds and saves the index while the files are quiet
    forget(chassis)
    index = retrieval(chassis)._index("wiki")
    assert sorted(index.notes) == ["wiki/a.md", "wiki/b.md"]
    note_a = index.notes["wiki/a.md"]
    assert note_a.text == "" and note_a.loader is not None, "nothing was read for the body"
    assert "WireGuard" in note_a.body and note_a.text, "read on first use"


def test_a_changed_note_is_never_served_from_an_old_index(chassis: Any, vault: Path) -> None:
    seed(vault)
    assert answers(chassis)
    note(vault, "wiki/a.md", doc("# Tunnels", "", "Nothing about that here anymore."))
    forget(chassis)
    assert all(path != "wiki/a.md" for path, _ in answers(chassis))


def test_a_shard_store_ignores_garbage_and_other_keys(tmp_path: Path) -> None:
    store = ShardStore(tmp_path / "s", "k1")
    store.put("wiki/a.md", {"hash": "h"})
    store.save()
    assert ShardStore(tmp_path / "s", "k1").items == {"wiki/a.md": {"hash": "h"}}
    assert ShardStore(tmp_path / "s", "other").items == {}
    for shard in (tmp_path / "s").glob("??.json"):
        shard.write_text("not json", encoding="utf-8")
    assert ShardStore(tmp_path / "s", "k1").items == {}


def test_no_cache_file_is_near_the_size_limit_for_a_few_thousand_notes(
    chassis: Any, vault: Path
) -> None:
    body = " ".join(f"word{n}" for n in range(300))
    for number in range(400):
        note(vault, f"wiki/many/n{number}.md", doc(f"# Note {number}", "", body, f"x{number}"))
    answers(chassis)
    layout = vault_layout(chassis.context)
    assert layout is not None
    pj.knowledge_notes(layout)
    for folder in (vault / "var" / "retrieval" / "index-wiki", pj.note_cache_path(layout)):
        files = list(folder.glob("??.json"))
        assert len(files) > 50, "spread over many small files"
        assert max(item.stat().st_size for item in files) < SHARD_BYTES_LIMIT // 4


def test_note_facts_cache_follows_every_edit_even_in_the_same_instant(
    chassis: Any, vault: Path
) -> None:
    seed(vault)
    layout = vault_layout(chassis.context)
    assert layout is not None
    before = {item.path: item.hash for item in pj.knowledge_notes(layout)}
    assert list(pj.note_cache_path(layout).glob("??.json"))
    note(vault, "wiki/a.md", doc("# Tunnels", "", "WireGuard tunnels and kefs."))  # same size
    after = {item.path: item.hash for item in pj.knowledge_notes(layout)}
    assert after["wiki/a.md"] != before["wiki/a.md"] and after["wiki/b.md"] == before["wiki/b.md"]
    (vault / "wiki" / "b.md").unlink()
    assert [item.path for item in pj.knowledge_notes(layout)] == ["wiki/a.md"]


def test_unreadable_notes_come_from_the_same_walk(chassis: Any, vault: Path) -> None:
    seed(vault)
    (vault / "wiki" / "bad.md").write_bytes(b"\xff\xfe broken")
    layout = vault_layout(chassis.context)
    assert layout is not None
    assert [item.path for item in pj.unreadable_notes(layout)] == ["wiki/bad.md"]
    assert "wiki/bad.md" not in [item.path for item in pj.knowledge_notes(layout)]


def test_a_big_catalog_is_split_into_parts_under_the_limit(chassis: Any, vault: Path) -> None:
    import json

    from assay_wiki.contract.validate import validate_payload

    notes = [
        {
            "path": f"wiki/n{n}.md",
            "title": "T" * 80,
            "hash": "a" * 64,
            "bytes": n,
            "links": ["l" * 60 + str(k) for k in range(5)],
        }
        for n in range(6000)
    ]
    payload = {"schema_version": "1", "state_fingerprint": "f" * 64, "notes": notes}
    parts = pj.catalog_parts(payload)
    assert "catalog.json" in parts and len(parts) > 1
    assert all(len(text.encode("utf-8")) < SHARD_BYTES_LIMIT for text in parts.values())
    schema = module_of(chassis, "projections")._catalog_schema
    again: list[Any] = []
    for text in parts.values():
        part = json.loads(text)
        assert not validate_payload(part, schema)
        again.extend(part["notes"])
    assert again == notes


def test_a_big_corpus_plan_is_saved_in_chunks_and_read_back_whole(tmp_path: Path) -> None:
    from assay_wiki.domain import corpus as cp

    rows = [{"path": f"wiki/n{n}.md", "text": "word " * 2000} for n in range(300)]
    plan = {"plan_id": "p" * 64, "corpus": "docs", "rows": rows}
    path = cp.save_plan(tmp_path, "p" * 64, plan)
    files = list(tmp_path.rglob("*.json"))
    assert len(files) > 2 and all(item.stat().st_size < SHARD_BYTES_LIMIT for item in files)
    assert path.is_file()
    assert cp.load_plan(tmp_path, "p" * 64) == plan
    small = {"plan_id": "q" * 64, "rows": rows[:3]}
    cp.save_plan(tmp_path, "q" * 64, small)
    assert cp.load_plan(tmp_path, "q" * 64) == small


def test_a_crash_while_a_chunked_record_is_rewritten_leaves_the_old_record_whole(
    tmp_path: Path, monkeypatch: Any
) -> None:
    from assay_wiki.domain import fsio, shards

    path = tmp_path / "cp-0000000000000000.json"
    old = {"name": "docs", "files": [{"path": f"a{n}", "text": "x" * 500} for n in range(2000)]}
    shards.write_chunked(path, old, "files", indent=2)
    new = {"name": "docs", "files": [{"path": f"b{n}", "text": "y" * 500} for n in range(2500)]}
    real = fsio.atomic_write_text

    def crash_on_head(target: Path, text: str) -> None:
        if target == path:
            raise OSError("power cut")
        real(target, text)

    monkeypatch.setattr(shards, "atomic_write_text", crash_on_head)
    with contextlib.suppress(OSError):
        shards.write_chunked(path, new, "files", indent=2)
    assert shards.read_chunked(path) == old, "the old head still reads its own chunks"
    monkeypatch.setattr(shards, "atomic_write_text", real)
    shards.write_chunked(path, new, "files", indent=2)
    assert shards.read_chunked(path) == new
    assert len([item for item in path.with_suffix(".d").iterdir() if item.is_dir()]) == 1
    shards.write_chunked(path, {"name": "docs", "files": []}, "files", indent=2)
    assert not path.with_suffix(".d").exists(), "a short record leaves no chunk folder behind"


def test_a_damaged_chunk_is_a_broken_record_and_health_names_it(
    chassis: Any, vault: Path, monkeypatch: Any
) -> None:
    from assay_wiki.domain import shards
    from tests.test_retrieval_docs import official

    monkeypatch.setattr(shards, "CHUNK_BYTES", 200)
    official(chassis, vault)
    corpus = module_of(chassis, "corpus")
    assert len(corpus.corpora()) == 1 and corpus.broken_records() == []
    chunk = next(vault.rglob("cp-*.d/*/00000.json"))
    chunk.write_text("[]" + NL, encoding="utf-8")
    assert corpus.corpora() == () and corpus.broken_records() != []
    items = retrieval(chassis).problems().data["items"]
    assert any("corpus record is damaged" in item["problem"] for item in items)
    assert any(check.name == "corpus-records" for check in corpus.diagnostics())


def test_a_record_chunked_before_generations_still_reads(tmp_path: Path) -> None:
    import json

    from assay_wiki.domain import shards

    path = tmp_path / "cp-0000000000000000.json"
    (tmp_path / "cp-0000000000000000.d").mkdir()
    (tmp_path / "cp-0000000000000000.d" / "00000.json").write_text(json.dumps([1, 2]) + NL)
    (tmp_path / "cp-0000000000000000.d" / "00001.json").write_text(json.dumps([3]) + NL)
    path.write_text(json.dumps({"name": "docs", "files": [], "chunked": {"files": 2}}) + NL)
    assert shards.read_chunked(path) == {"name": "docs", "files": [1, 2, 3]}
