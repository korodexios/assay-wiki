"""An index read from the saved cache equals the one built from the notes, whatever it holds."""

from __future__ import annotations

from pathlib import Path

from assay_wiki.domain import retrieval as rt
from assay_wiki.domain.shards import ShardStore

NL = chr(10)
RULES = rt.retrieval_rules(Path(__file__).resolve().parent.parent / "contracts")


def notes() -> list[rt.ParsedNote]:
    assert RULES is not None
    texts = {
        "wiki/a.md": "# Alpha" + NL + NL + "Backup snapshots are kept for fourteen days." + NL,
        "wiki/b.md": "---" + NL + "tags: [zfs]" + NL + "---" + NL + "# Beta" + NL + "Pool." + NL,
        "wiki/c.md": "# Gamma" + NL + NL + "## Proxy" + NL + "Caddy reloads; backup." + NL,
    }
    return [rt.parse_note(path, text.encode("utf-8"), RULES) for path, text in texts.items()]


def same(left: rt.Index, right: rt.Index) -> None:
    assert left.bags == right.bags
    assert list(left.document_frequency.items()) == list(right.document_frequency.items())
    assert left.lengths == right.lengths and left.average_length == right.average_length


def test_a_cached_index_equals_a_fresh_one(tmp_path: Path) -> None:
    assert RULES is not None
    fresh = rt.build_index(notes(), RULES)
    store = ShardStore(tmp_path / "cache", "k")
    rt.build_index(notes(), RULES, store)
    store.save()
    again = ShardStore(tmp_path / "cache", "k")
    same(rt.build_index(notes(), RULES, again), fresh)
    assert type(next(iter(fresh.document_frequency.values()))) is int


def test_a_hand_edited_cache_entry_is_read_as_numbers(tmp_path: Path) -> None:
    assert RULES is not None
    fresh = rt.build_index(notes(), RULES)
    store = ShardStore(None, "k")
    rt.build_index(notes(), RULES, store)
    entry = store.items["wiki/a.md"]
    entry["bag"] = {word: str(weight) for word, weight in entry["bag"].items()}
    entry["length"] = str(entry["length"])
    built = rt.build_index(notes(), RULES, store)
    same(built, fresh)
    assert all(type(weight) is float for weight in built.bags["wiki/a.md"].values())
