"""What an agent's token, an agent's text and two requests at once must not be able to do."""

from __future__ import annotations

import io
import json
import threading
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from kdx_core import Chassis
from kdx_core.kernel.cli_contract import CliRequest

from assay_wiki.domain import markup, projections, retrieval
from assay_wiki.domain.fsio import LockHeld, exclusive_lock, record_writer
from assay_wiki.modules.language.module import _language_translate_command
from assay_wiki.modules.retrieval.module import _int, _note_command, _submit_command
from tests.conftest import REPO_ROOT, module_of

SECRET = "invented-owner-key-4711"
SIZE = 60_000


def call(chassis: Chassis, role: str | None, **options: Any) -> CliRequest:
    """A command as the daemon hands it over; no role means a local terminal."""
    options = {"as_json": True, **options}
    request = CliRequest(
        context=chassis.context,
        command="test",
        namespace=SimpleNamespace(**options),
        options=options,
    )
    if role is None:
        return request
    ranks = ("viewer", "contributor", "operator", "admin")
    caller = SimpleNamespace(
        name="scout",
        source="user",
        role=role,
        allows=lambda needed: ranks.index(role) >= ranks.index(needed),
    )
    return SimpleNamespace(  # type: ignore[return-value]
        context=request.context,
        option=request.option,
        flag=request.flag,
        caller=caller,
    )


# ------------------------------------------------------------- files on the daemon's machine


@pytest.mark.parametrize("command", [_note_command, _submit_command])
@pytest.mark.parametrize("role", ["contributor", "operator"])
def test_a_remote_agent_cannot_make_the_daemon_read_a_file(
    chassis: Chassis,
    vault: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    command: Callable[[Any], int],
    role: str,
) -> None:
    secret = tmp_path / "owner.key"
    secret.write_text(SECRET, encoding="utf-8")
    code = command(call(chassis, role, title="A trip", file=str(secret), agent="scout"))
    printed = capsys.readouterr().out
    assert code == 20
    assert "RETR_SUBMIT_INVALID" in printed and "--body" in printed
    assert not any(SECRET in p.read_text("utf-8") for p in (vault / "raw").rglob("*.md"))


def test_the_refusal_does_not_tell_whether_the_file_exists(
    chassis: Chassis, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    there = tmp_path / "there"
    there.write_text(SECRET, encoding="utf-8")
    answers = []
    for path in (there, tmp_path / "gone"):
        _note_command(call(chassis, "contributor", title="A", file=str(path), agent="scout"))
        answers.append(capsys.readouterr().out.replace(path.name, "X"))
    assert answers[0] == answers[1]


def test_a_remote_agent_cannot_read_the_daemons_stdin(
    chassis: Chassis, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO(SECRET))
    assert _note_command(call(chassis, "contributor", title="A", file="-", agent="scout")) == 20
    capsys.readouterr()


@pytest.mark.parametrize("role", [None, "admin"])
def test_a_terminal_and_an_admin_still_send_a_file(
    chassis: Chassis, vault: Path, tmp_path: Path, role: str | None
) -> None:
    text = tmp_path / "note.md"
    text.write_text("kept from a file", encoding="utf-8")
    assert _note_command(call(chassis, role, title="A", file=str(text), agent="scout")) == 0
    kept = list((vault / "raw" / "notebook" / "scout").glob("*.md"))
    assert len(kept) == 1 and "kept from a file" in kept[0].read_text(encoding="utf-8")


def test_a_translation_text_file_follows_the_same_rule(
    chassis: Chassis,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # The module is off by default; the refusal comes before it is asked for anything.
    monkeypatch.setattr("assay_wiki.modules.language.module._module", lambda _request: object())
    secret = tmp_path / "owner.key"
    secret.write_text(SECRET, encoding="utf-8")
    code = _language_translate_command(
        call(chassis, "operator", path="wiki/a.md", into="sk", text_file=str(secret))
    )
    printed = capsys.readouterr().out
    assert code != 0 and "LANG_RECORD_INVALID" in printed and SECRET not in printed


# ----------------------------------------------------------------- text that costs no time

HOSTILE = {
    "brackets": "[" * SIZE,
    "wiki-openings": "[[" * (SIZE // 2),
    "wiki-pipes": "[[a|" * (SIZE // 4),
    "wiki-parts": "[[#" * (SIZE // 3) + "]]",
    "link-openings": "[a](" * (SIZE // 4),
    "link-openings-closed": "[a](" * (SIZE // 4) + " " * 500 + ")",
    "link-titles": '[a](b "' * (SIZE // 7) + ")",
    "backticks": "`" * SIZE,
    "backtick-steps": "".join("`" * n + "a" for n in range(300, 2, -1)),
    "tildes": "~" * SIZE,
    "number-tag": "#" + "1" * SIZE,
    "heading-spaces": "# a" + " " * SIZE + "x",
    "heading-marks": "# a" + " #" * (SIZE // 2) + "x",
    "heading-blank": "#" + " " * SIZE,
}


@pytest.mark.parametrize("text", HOSTILE.values(), ids=HOSTILE.keys())
def test_no_text_keeps_the_daemon_busy(text: str) -> None:
    rules = retrieval.retrieval_rules(REPO_ROOT / "contracts")
    assert rules is not None
    started = time.process_time()
    note = retrieval.parse_note("raw/a.md", text.encode("utf-8"), rules)
    retrieval.links_of(note, {note.path: note})
    projections.links_of(text)
    projections.title_of(text, Path("a.md"))
    markup.whole_link_targets(markup.without_code(text))
    markup.wiki_links(text, parts=False)
    markup.heading_of(text)
    # The old expressions needed minutes; a slow test machine needs well under a second.
    assert time.process_time() - started < 5


def test_links_code_and_headings_read_as_before() -> None:
    text = (
        '[one](a.md) `[no](b.md)` [two](c.md "T") ![i](d.png) [bad](e f)\n'
        "```\n[no](g.md)\n```\n[[h]] [[i#p|I]] [[#only]] [[j|]] ]( [[k]"
    )
    prose = markup.without_code(text)
    assert markup.link_targets(prose) == ["a.md", "c.md", "d.png"]
    assert markup.loose_link_targets(prose) == ["a.md", "c.md", "d.png", "e"]
    assert markup.whole_link_targets(prose) == ["a.md", 'c.md "T"', "d.png", "e f"]
    assert [link.target for link in markup.wiki_links(prose)] == ["h", "i", "j"]
    assert [link.target for link in markup.wiki_links(prose, parts=False)] == ["h"]
    assert markup.heading_of("## Two words ##") == (2, "Two words")
    assert markup.heading_of("# #") == (1, "#")
    for line in ("####### seven", "#tag", "# ", "text", ""):
        assert markup.heading_of(line) is None
    assert markup.tags_of("#a #1 #2b x#c #d/e-f #-g") == ["a", "2b", "d/e-f"]


def test_reading_a_note_does_not_read_the_links_of_every_other(
    chassis: Chassis, vault: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name, body in (("a", "[[b]]"), ("b", "[[c]]"), ("c", "none")):
        (vault / "wiki" / f"{name}.md").write_text(f"# {name}\n\n{body}\n", encoding="utf-8")
    module = module_of(chassis, "retrieval")
    asked: list[str] = []
    real = retrieval.links_of

    def counted(note: Any, *rest: Any) -> list[str]:
        asked.append(note.path)
        return real(note, *rest)

    monkeypatch.setattr(retrieval, "links_of", counted)
    assert module.read("wiki/a.md").data["links"] == ["wiki/b.md"]
    assert asked == ["wiki/a.md"]
    assert [row["path"] for row in module.related("wiki/b.md").data["backlinks"]] == ["wiki/a.md"]
    asked.clear()
    module.related("wiki/c.md")
    module.read("wiki/b.md")
    assert asked == []


def test_a_negative_count_means_the_default() -> None:
    assert [_int(value) for value in (-1, "-9", "7", "x", None)] == [0, 0, 7, 0, 0]


# ------------------------------------------------------------------------ two at once


def together(count: int, work: Callable[[int], None]) -> None:
    """Start *count* threads at the same moment and wait for them all; a failure fails here."""
    gate = threading.Barrier(count)
    failures: list[BaseException] = []

    def run(number: int) -> None:
        gate.wait()
        try:
            work(number)
        except BaseException as error:
            failures.append(error)

    threads = [threading.Thread(target=run, args=(n,)) for n in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not failures, failures


def test_a_lock_never_has_two_holders(tmp_path: Path) -> None:
    path = tmp_path / "a.lock"
    inside: list[int] = []
    crowded: list[int] = []
    end = time.monotonic() + 1.5

    def work(number: int) -> None:
        while time.monotonic() < end:
            try:
                with exclusive_lock(path):
                    inside.append(number)
                    if len(inside) > 1:
                        crowded.append(number)
                    time.sleep(0.0002)
                    inside.remove(number)
            except LockHeld:
                continue

    together(8, work)
    assert not crowded


def test_a_record_writer_waits_enters_again_and_gives_up(tmp_path: Path) -> None:
    total = [0]

    def add(_number: int) -> None:
        for _ in range(10):
            with record_writer(tmp_path), record_writer(tmp_path):
                seen = total[0]
                time.sleep(0.0005)
                total[0] = seen + 1

    together(6, add)
    assert total == [60]
    with (
        exclusive_lock(tmp_path / "locks" / "records.lock"),
        pytest.raises(LockHeld),
        record_writer(tmp_path, timeout=0.05),
    ):
        pass


def test_one_note_is_replaced_once(chassis: Chassis, vault: Path) -> None:
    module = module_of(chassis, "retrieval")
    first = module.note("scout", "Living", "zero").data["path"]
    kinds: list[str] = []

    def replace(number: int) -> None:
        result = module.note("scout", "Living", f"version {number}", supersedes=first)
        kinds.append(result.kind)

    together(5, replace)
    assert sorted(kinds) == ["refused"] * 4 + ["submitted"]
    assert len(list((vault / "raw" / "notebook" / "scout").glob("*.md"))) == 1


def test_notes_written_at_once_are_all_kept_and_the_views_are_current(
    chassis: Chassis, vault: Path
) -> None:
    module = module_of(chassis, "retrieval")

    def write(number: int) -> None:
        for step in range(3):
            assert module.note("scout", f"N{number}{step}", "text").kind == "submitted"
            assert module.find("text", notebook="only").kind == "found"

    together(4, write)
    assert len(list((vault / "raw" / "notebook" / "scout").glob("*.md"))) == 12
    assert len(module_of(chassis, "identity").records()) == 12
    assert module_of(chassis, "projections").status()[0]


def test_a_busy_vault_refuses_a_note_instead_of_failing(
    chassis: Chassis, monkeypatch: pytest.MonkeyPatch
) -> None:
    def busy(_context: Any) -> Any:
        raise LockHeld("records.lock is held by another writer")

    monkeypatch.setattr("assay_wiki.modules.retrieval.module.record_lock", busy)
    result = module_of(chassis, "retrieval").note("scout", "A", "text")
    assert (result.kind, result.codes) == ("refused", ("BLOCKED_TRANSACTION",))
    json.dumps(dict(result.data))
