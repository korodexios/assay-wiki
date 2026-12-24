"""Spec 0050: small edits, successors, usage, one search for both lanes, a model that is off."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest

from kdx_wiki.contract.bundle import ContractPin, bundle_fingerprint
from kdx_wiki.domain import usage as us
from kdx_wiki.modules.desk import screens
from kdx_wiki.modules.retrieval.module import _find_command, _merge_lanes, _usage_command
from kdx_wiki.texts import words
from tests.conftest import module_of, request_for

NL = chr(10)


def kb(chassis: Any) -> Any:
    return module_of(chassis, "retrieval")


def page(vault: Path, rel: str, text: str) -> None:
    path = vault / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((text + NL).encode("utf-8"))


def test_an_edit_changes_one_passage_and_keeps_the_rest(chassis: Any, vault: Path) -> None:
    body = "Listens on 8123.\n\nRestart: stop, run."
    old = kb(chassis).note("scout-1", "Port", body, kind="finding")
    new = kb(chassis).edit(old.data["path"], "scout-1", "8123", "18123")
    assert new.kind == "submitted" and new.codes == ("RETR_EDITED",)
    text = (vault / new.data["path"]).read_text(encoding="utf-8")
    assert "Listens on 18123.\n\nRestart: stop, run." in text and "kind: finding" in text
    assert not (vault / old.data["path"]).exists()
    module_of(chassis, "scan").rescan()
    assert module_of(chassis, "preflight").verdict().state == "no_work"


def test_an_edit_that_is_not_exact_writes_nothing(chassis: Any, vault: Path) -> None:
    kept = kb(chassis).note("scout-1", "Port", "one two one")
    path = kept.data["path"]
    for agent, old, new in (
        ("scout-1", "one", "x"),
        ("scout-1", "three", "x"),
        ("scout-1", "", "x"),
        ("scout-1", "two", "two"),
        ("scout-2", "two", "x"),
        ("../x", "two", "x"),
    ):
        refused = kb(chassis).edit(path, agent, old, new)
        assert refused.kind == "refused" and refused.codes == ("RETR_EDIT_INVALID",), old
    assert [item.name for item in (vault / "raw/notebook/scout-1").iterdir()] == [Path(path).name]


def test_an_old_path_names_the_live_note(chassis: Any) -> None:
    first = kb(chassis).note("scout-1", "Port", "Listens on 1.").data["path"]
    second = kb(chassis).edit(first, "scout-1", "on 1", "on 2").data["path"]
    third = kb(chassis).edit(second, "scout-1", "on 2", "on 3").data["path"]
    assert kb(chassis).read(first).data["replaced_by"] == third
    assert kb(chassis).edit(second, "scout-1", "on 2", "on 4").data["replaced_by"] == third
    kb(chassis).retire(third, "scout-1", "wrong")
    assert "replaced_by" not in kb(chassis).read(first).data


def test_documentation_does_not_hide_a_note(chassis: Any, vault: Path) -> None:
    for number in range(9):
        page(vault, f"wiki/corpora/tool/p{number}.md", f"# P{number}{NL}{NL}The gallery runs.")
    note = kb(chassis).note("scout-1", "Gallery host", "The gallery runs on the blue host.")
    rows = kb(chassis).find("gallery runs").data["results"]
    assert len(rows) == 8 and rows[-1]["path"] == note.data["path"]
    assert rows[-1]["lane"] == "notebook"
    page(vault, "wiki/topics/gallery.md", f"# Gallery{NL}{NL}The gallery runs.")
    rows = kb(chassis).find("gallery runs").data["results"]
    assert [row["path"] for row in rows[-2:]] == ["wiki/topics/gallery.md", note.data["path"]]


def test_who_answers_more_of_the_question_stands_before_the_documentation() -> None:
    def row(path: str, *words: str) -> dict[str, Any]:
        return {"path": path, "matched": list(words)}

    own, docs = row("wiki/a.md", "x"), row("wiki/corpora/t/b.md", "x", "y")
    strong, weak = row("raw/notebook/s/c.md", "x", "y", "z"), row("raw/notebook/s/d.md", "x")
    ranked, noted = [docs, own], [strong, weak]

    def merged(count: int, *, by_words: bool) -> list[dict[str, Any]]:
        prefix = "wiki/corpora/"
        return _merge_lanes(ranked, noted, count, docs_prefix=prefix, by_words=by_words)

    assert merged(8, by_words=True) == [strong, docs, own, weak]
    own["matched"] += ["y", "z"]
    assert merged(8, by_words=True) == [own, strong, docs, weak]
    assert merged(3, by_words=True) == [own, strong, weak]
    assert merged(8, by_words=False) == [docs, own, strong, weak]


def test_context_holds_the_notebook_too(chassis: Any, vault: Path) -> None:
    kept = kb(chassis).note("scout-1", "Gallery host", "The gallery runs on the blue host.")
    pack = kb(chassis).context_pack("where runs the gallery")
    assert pack.codes == ("RETR_CONTEXT", "RETR_NOTEBOOK_FALLBACK")
    (piece,) = pack.data["pieces"]
    assert piece["path"] == kept.data["path"]
    assert (piece["lane"], piece["tier"]) == ("notebook", "bronze")
    for number in range(9):
        text = f"# P{number}{NL}{NL}" + "gallery runs. " * 200
        page(vault, f"wiki/corpora/tool/p{number}.md", text)
    pack = kb(chassis).context_pack("gallery runs", tokens=600)
    assert {piece.get("lane", "wiki") for piece in pack.data["pieces"]} == {"wiki", "notebook"}
    assert pack.data["used_tokens"] <= 620


def test_a_model_that_is_off_is_asked_once(chassis: Any, vault: Path, monkeypatch: Any) -> None:
    page(vault, "wiki/topics/a.md", "# Gateway")
    module, calls = kb(chassis), []
    monkeypatch.setattr(module, "_embedder", lambda: (["x"], "m"))
    monkeypatch.setattr(module, "_embed", lambda texts: calls.append(texts))
    for _ in range(3):
        found = module.find("gateway", semantic=True)
        assert found.kind == "found" and "RETR_SEMANTIC_UNAVAILABLE" in found.codes
    assert len(calls) == 1 and len(calls[0]) == 1


def ask(chassis: Any, *words: str) -> int:
    return _find_command(request_for(chassis, query=list(words), as_json=True))


def test_usage_says_what_found_nothing_until_it_does(chassis: Any, vault: Path) -> None:
    kb(chassis).note("scout-1", "Espresso", "Descale the machine monthly.")
    ask(chassis, "espresso")
    ask(chassis, "bicycle", "repair")
    ask(chassis, "Repair", "bicycle")
    answer = kb(chassis).usage()
    assert answer.codes == ("RETR_USAGE",)
    told = answer.data
    assert (told["questions"], told["found_nothing"]) == (3, 2)
    (missed,) = told["unanswered"]
    assert (missed["question"], missed["times"]) == ("Repair bicycle", 2)
    kb(chassis).note("scout-1", "Bicycle repair", "Bicycle repair needs a pump.")
    ask(chassis, "bicycle", "repair")
    told = kb(chassis).usage().data
    assert told["unanswered"] == [] and told["never_shown"] == []
    assert _usage_command(request_for(chassis, days=7, as_json=True)) == 0
    assert screens.usage(told, screens_words())["state"] == "ok"


def screens_words() -> Any:
    return words("en")


def test_usage_can_be_turned_off(chassis: Any, vault: Path, monkeypatch: Any) -> None:
    module = kb(chassis)
    monkeypatch.setattr(type(module), "config", {"usage_log": False}, raising=False)
    ask(chassis, "espresso")
    assert not (vault / "data" / us.USAGE_FOLDER).exists()


def test_the_log_keeps_six_months_and_survives_damage(tmp_path: Path) -> None:
    now = time.time()
    for month in range(9):
        us.record(tmp_path, {"what": "find", "q": "a", "n": 0}, now=now - (8 - month) * 31 * us.DAY)
    assert len(list(tmp_path.iterdir())) == us.KEPT_MONTHS
    newest = max(tmp_path.iterdir())
    newest.write_bytes(newest.read_bytes() + b'{"at": "x"}\n[1]\nbroken\xff\n')
    assert len(us.entries(tmp_path, since=now - us.DAY)) == 1
    us.record(tmp_path / newest.name, {"what": "find"})  # a folder that is a file: dropped


def test_a_release_alone_does_not_move_the_fingerprint() -> None:
    def pins(kit: str, rule: str) -> list[ContractPin]:
        return [ContractPin(path="kit.json", sha256=kit), ContractPin(path="a.json", sha256=rule)]

    assert bundle_fingerprint(pins("1", "r")) == bundle_fingerprint(pins("2", "r"))
    assert bundle_fingerprint(pins("1", "r")) != bundle_fingerprint(pins("1", "s"))


def test_the_helper_gives_up_at_once_on_a_closed_port() -> None:
    from tools.embed import reachable

    with pytest.raises(OSError):
        reachable("http://127.0.0.1:9/v1/embeddings")
