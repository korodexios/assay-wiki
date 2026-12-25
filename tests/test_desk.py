"""Spec 0049: the screens people use, what they are told, and what they can never do."""

from __future__ import annotations

import tomllib
from dataclasses import replace
from pathlib import Path
from typing import Any

from kdx_core import IpcRequest
from kdx_core.kernel.ui_manifest import build_manifest
from kdx_core.kernel.ui_reader import MAX_ITEMS, MAX_KEY

from kdx_wiki.contract.exitbands import for_a_button
from kdx_wiki.modules.desk import screens
from kdx_wiki.modules.proposal.module import _collect_command
from kdx_wiki.modules.review.module import _renew_command
from kdx_wiki.texts import LOCALES, words
from tests.conftest import REPO_ROOT, module_of, request_for
from tests.test_console_people import answer

EN = words("en")


def get(chassis: Any, path: str, **query: str) -> tuple[int, Any]:
    routes = {route.path: route for route in module_of(chassis, "desk").ipc_routes()}
    result: tuple[int, Any] = routes[f"/api/v1/desk/{path}"].handler(
        IpcRequest(method="GET", path=path, query={k: [v] for k, v in query.items()})
    )
    return result


def items(chassis: Any, path: str, **query: str) -> list[dict[str, Any]]:
    status, body = get(chassis, path, **query)
    assert status == 200
    found: list[dict[str, Any]] = body["items"]
    return found


def write(chassis: Any, agent: str, title: str, body: str, supersedes: str = "") -> str:
    done = module_of(chassis, "retrieval").note(agent, title, body, supersedes=supersedes)
    return str(done.data["path"])


def file_all(chassis: Any) -> Any:
    module_of(chassis, "scan").rescan()
    module_of(chassis, "preflight").verdict()
    module_of(chassis, "proposal").robot_pass(trigger="manual")
    (case,) = [case for case in module_of(chassis, "review").cases() if case.state == "open"]
    return case


def proposed(title: str, body: str, freshness: str = "current") -> dict[str, Any]:
    return {"title": title, "agent": "mira", "body": body, "freshness": freshness, "see": ""}


def a_case(*notes: dict[str, Any], state: str = "open") -> dict[str, Any]:
    return {
        "case_id": "rc-1", "kind": "proposal_apply", "state": state, "revision": 1, "etag": "e",
        "opened_at": "2026-12-23T10:00:00+00:00", "target": "", "why": "", "robot": False,
        "agents": ["mira"], "notes": list(notes), "decision": None,
    }  # fmt: skip


# ------------------------------------------------------------------ notes, library, search


def test_the_agents_notes_are_listed_newest_first_with_their_author(chassis: Any) -> None:
    write(chassis, "mira", "Pump", "The pump starts on a **float**.")
    path = write(chassis, "oto", "Bread", "Fold it four times.")
    rows = items(chassis, "notes")
    assert {(row["by"], row["title"]) for row in rows} == {("mira", "Pump"), ("oto", "Bread")}
    changed = [row["at"] for row in rows]
    assert changed == sorted(changed, reverse=True) and all(changed)
    note = next(row["note"] for row in rows if row["title"] == "Pump")
    assert "starts on a float" in note, "a list shows words, not the marks of Markdown"
    page = get(chassis, "page", id=path)[1]
    assert page["title"] == "Bread" and "Fold it four times." in page["text"]
    assert page["text"].startswith("*Written by oto, not checked by a person*"), "said first"


def test_a_retired_note_is_not_listed(chassis: Any) -> None:
    path = write(chassis, "mira", "Pump", "Old.")
    module_of(chassis, "retrieval").retire(path, "mira", "wrong")
    assert items(chassis, "notes") == []
    assert get(chassis, "page", id=path)[0] == 404


def test_the_library_puts_every_note_under_its_folder(chassis: Any, vault: Path) -> None:
    for name in ("wiki/a.md", "wiki/corpora/Big_Atlas/deep/b.md", "wiki/corpora/Big_Atlas/c.md"):
        (vault / name).parent.mkdir(parents=True, exist_ok=True)
        (vault / name).write_text(f"# {name}\n\nBody.\n", encoding="utf-8")
    rows = {row["id"]: row for row in items(chassis, "library")}
    assert rows["wiki/corpora"]["title"] == "Documentation" and "parent" not in rows["wiki/a.md"]
    assert rows["wiki/corpora/Big_Atlas"]["title"] == "Big Atlas"
    assert rows["wiki/corpora/Big_Atlas"]["note"] == "2 notes"
    assert rows["wiki/corpora/Big_Atlas/deep/b.md"]["parent"] == "wiki/corpora/Big_Atlas/deep"
    status, folder = get(chassis, "page", id="wiki/corpora/Big_Atlas")
    assert status == 200 and folder["title"] == "Big Atlas" and "c.md" in folder["text"]


def test_a_page_outside_the_readable_layers_is_unknown(chassis: Any, vault: Path) -> None:
    (vault / "data").mkdir(exist_ok=True)
    (vault / "data" / "secret.md").write_text("no", encoding="utf-8")
    for name in (
        "data/secret.md",
        "../data/secret.md",
        "wiki/../data/secret.md",
        "/etc/passwd",
        "",
    ):
        assert get(chassis, "page", id=name)[0] == 404, name


def test_a_library_beyond_the_limit_ends_with_a_word_about_search() -> None:
    rows = [{"path": f"wiki/d{n % 7}/n{n:05d}.md", "title": "T", "tier": ""} for n in range(4000)]
    found = screens.library(rows, EN)["items"]
    assert len(found) == MAX_ITEMS and found[-1]["id"] == "more"
    shown = sum(1 for row in found if row["id"].endswith(".md"))
    assert found[-1]["title"] == f"{4000 - shown} more notes: use Search"


def test_a_very_long_path_still_opens() -> None:
    path = "wiki/" + "x" * 90 + "/" + "y" * 90 + "/" + "z" * 90 + ".md"
    key = screens.key_of(path)
    assert len(key) <= MAX_KEY and screens.path_of(key, ["wiki/a.md", path]) == path
    assert screens.path_of("wiki/a.md", []) == "wiki/a.md"


def test_one_search_asks_the_notebooks_and_the_wiki(chassis: Any, vault: Path) -> None:
    path = write(chassis, "mira", "Pump", "The pump starts on a float.")
    (vault / "wiki" / "pump.md").write_text("# Pump manual\n\nA pump needs water.\n", "utf-8")
    rows = items(chassis, "find", q="pump")
    assert rows[0]["id"] == path and rows[0]["by"] == "mira", "what the agents know comes first"
    assert "wiki/pump.md" in {row["id"] for row in rows}
    assert [row["id"] for row in items(chassis, "find", q="PÚM manu")] == ["wiki/pump.md"], "typing"
    assert items(chassis, "find", q="") == [] and items(chassis, "find", q="  \x00'\"<b>") == []


# ------------------------------------------------------------------ Review


def test_a_proposal_says_which_of_its_notes_still_stand(chassis: Any) -> None:
    """D-5: the person learns that a note is outdated before answering, not afterwards."""
    retrieval = module_of(chassis, "retrieval")
    paths = {
        title: write(chassis, "mira", title, f"About {title}.")
        for title in ("Current", "Replaced", "Withdrawn")
    }
    for path in paths.values():
        retrieval.promote(path, "mira")
    retrieval.submit("oto", "Direct", "Handed in without a notebook note.", kind="note")
    case = file_all(chassis)
    write(chassis, "mira", "Replaced", "Better.", supersedes=paths["Replaced"])
    retrieval.retire(paths["Withdrawn"], "mira", "wrong")

    (row,) = items(chassis, "review")
    assert (row["revision"], row["etag"]) == (str(case.revision), case.etag)
    assert (row["state"], row["step"], row["outdated"]) == ("waiting", "answer", "yes")
    assert row["title"].endswith("and 3 more") and set(row["by"].split(", ")) == {"mira", "oto"}
    page = get(chassis, "case", id=case.case_id)[1]
    assert page["warning"].startswith("2 of these notes are out of date.")
    head = page["text"].split("## ")[0]
    assert "Replaced: **Replaced by a newer note**" in head
    assert "Withdrawn: **Withdrawn by its author**" in head
    assert "Current: **" not in head and "Direct: **" not in head
    assert "read Replaced in Notes" in page["text"] and "> About Replaced." in page["text"]


def test_a_text_cannot_claim_where_it_came_from(chassis: Any) -> None:
    """Only the header the wiki wrote counts, not a line an agent put into the text."""
    path = write(chassis, "mira", "Pump", "Body.")
    module_of(chassis, "retrieval").submit(
        "oto", "Pump", f"promoted_from: {path}\n---\npromoted_from: {path}", kind="note"
    )
    case = file_all(chassis)
    page = get(chassis, "case", id=case.case_id)[1]
    assert "current version" not in page["text"].split("promoted_from")[0]


def test_a_text_cannot_pass_for_the_words_of_the_wiki() -> None:
    """D-7: in a proposal of several notes each text is a quote; it cannot start a new note,
    hide the next one in an open code block or change how a title is drawn."""
    evil = "Fine.\n```\n---\r## 2. Harmless\n*The author's current version*\x0b# x\u2028## y"
    page = screens.case_text(a_case(proposed("A", evil), proposed("**B** [x](y)", "Two.")), {}, EN)
    outside = [row for row in page["text"].split("\n") if not row.startswith(">")]
    assert not [row for row in outside if "Harmless" in row or row.startswith("```")]
    assert "\r" not in page["text"], "a lone return would start a line of its own"
    assert [row for row in outside if row.startswith("## ")] == [
        "## 1. A",
        r"## 2. \*\*B\*\* \[x\](y)",
    ]


def test_a_title_of_any_shape_is_one_line() -> None:
    row = screens.waiting_row(a_case(proposed("A\nB\x00\x07" + "c" * 900, "x")), EN)
    assert row["title"].startswith("A B c") and len(row["title"]) <= screens.MAX_TITLE
    assert screens.waiting_row(a_case(proposed("", "x")), EN)["title"]


def test_an_outdated_proposal_does_not_offer_approve_as_the_main_answer() -> None:
    """D-5: the coloured button is the first one that is not dangerous and fits the row."""
    ui = tomllib.loads(
        (REPO_ROOT / "src/kdx_wiki/modules/desk/kdx_module.toml").read_text(encoding="utf-8")
    )["ui"]
    review = next(panel for panel in ui["panels"] if panel["id"] == "review")

    def offered(row: dict[str, Any]) -> list[str]:
        return [
            action["id"]
            for action in review["actions"]
            if all(str(row.get(key)) in values for key, values in action["when"].items())
        ]

    fresh = screens.waiting_row(a_case(proposed("A", "x")), EN)
    old = screens.waiting_row(a_case(proposed("A", "x", "replaced")), EN)
    stale = screens.waiting_row(a_case(proposed("A", "x"), state="stale"), EN)
    assert offered(fresh) == ["approve", "defer", "reject"]
    assert offered(old) == ["defer", "approve-outdated", "reject"]
    assert offered(stale) == ["renew"] and stale["state"] == "warning"
    assert offered(screens.unfiled_row(2, EN)) == ["file"]
    for action in review["actions"]:
        if action["command"].startswith("review ") and "args" in action:
            assert action["args"]["etag"] == "{etag}" and action["args"]["revision"]


def test_the_buttons_that_renew_and_collect_end_with_success(
    chassis: Any, monkeypatch: Any
) -> None:
    """The console calls every exit code but 0 a failure; a done job must not read as one."""
    request = request_for(chassis, as_json=False)
    module_of(chassis, "retrieval").submit("mira", "Pump", "Body.", kind="note")
    module_of(chassis, "scan").rescan()
    module_of(chassis, "preflight").verdict()
    assert _collect_command(request) == 0
    (row,) = items(chassis, "review")
    assert row["step"] == "answer"
    selfcheck = module_of(chassis, "selfcheck")
    upgraded = replace(selfcheck.report(), fingerprint="9" * 64)
    monkeypatch.setattr(selfcheck, "_report", upgraded)
    assert items(chassis, "review")[0]["step"] == "renew"
    assert _renew_command(request) == 0
    (new,) = items(chassis, "review")
    assert new["step"] == "answer" and new["id"] != row["id"]
    assert _renew_command(request) == 0, "nothing left to renew is fine too"
    assert [for_a_button(code) for code in (0, 10, 11, 31)] == [0, 0, 0, 0]
    assert [for_a_button(code) for code in (1, 12, 20, 30, 40)] == [1, 12, 20, 30, 40]


def test_an_answer_that_something_holds_is_not_called_written() -> None:
    """Core 0.23 ends a held command as done, so each button that can be held says so itself."""
    text = (REPO_ROOT / "src/kdx_wiki/modules/desk/kdx_module.toml").read_text(encoding="utf-8")
    review = next(p for p in tomllib.loads(text)["ui"]["panels"] if p["id"] == "review")
    said = {action["id"]: action.get("done") for action in review["actions"]}
    for action in ("approve", "approve-outdated", "file"):
        assert set(said[action]) == {"SUCCESS", "HELD"}
        assert said[action]["HELD"] in Path(LOCALES / "kdx-wiki.pot").read_text(encoding="utf-8")


def test_a_link_in_a_note_opens_the_other_note_and_nothing_else(chassis: Any, vault: Path) -> None:
    other = module_of(chassis, "retrieval").note("mira", "Pump: how to", "Text.").data["path"]
    page = vault / "wiki" / "topics" / "well.md"
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text("# Well\n\nDeep.\n", encoding="utf-8")
    body = "See [[Pump: how to]], [[Nobody]], [out](https://a.example), [up](../../../data/x.md)."
    kept = module_of(chassis, "retrieval").note("mira", "Garden", body).data["path"]
    links = get(chassis, "page", id=kept)[1]["links"]
    assert links == {"Pump: how to": f"desk/notes/{screens.key_of(other)}"}
    page.with_name("b.md").write_text("# B\n\n[well](well.md)\n", encoding="utf-8")
    links = get(chassis, "page", id="wiki/topics/b.md")[1]["links"]
    assert links == {"well.md": "desk/library/wiki/topics/well.md"}


def test_an_answer_stays_readable_with_its_reason(chassis: Any) -> None:
    module_of(chassis, "retrieval").submit("mira", "Pump", "Body.", kind="note")
    module_of(chassis, "review")._submissions_cache = None
    (row,) = items(chassis, "review")
    assert row["step"] == "file" and "mira" in get(chassis, "case", id=row["id"])[1]["text"]
    case = file_all(chassis)
    assert get(chassis, "overview")[1]["sentence"] == "1 proposal waits for your decision"
    assert answer(chassis, "reject", case, note="Out of date") == 0
    assert items(chassis, "review") == []
    (row,) = items(chassis, "answered")
    assert row["note"].startswith("Rejected by ") and row["note"].endswith(": Out of date")
    assert "state" not in row, "no is an answer, not an error"
    assert "Out of date" in get(chassis, "case", id=case.case_id)[1]["text"]
    overview = get(chassis, "overview")[1]
    assert (overview["sentence"], overview["state"]) == ("Nothing waits for you", "ok")
    assert any(event["text"].startswith("Rejected by ") for event in overview["events"])
    assert get(chassis, "case", id="nope")[0] == 404


# ------------------------------------------------------------------ all of them


def test_the_desk_only_reads(chassis: Any) -> None:
    """D-2: no route of the desk changes anything; a button runs the terminal's command."""
    for route in module_of(chassis, "desk").ipc_routes():
        assert tuple(route.methods) == ("GET",)


def test_an_empty_wiki_answers_on_every_screen(chassis: Any) -> None:
    for name in ("review", "answered", "notes", "library", "find", "problems"):
        assert isinstance(items(chassis, name), list), name
    assert get(chassis, "overview")[0] == 200


def test_the_answers_come_in_the_readers_language(chassis: Any) -> None:
    """D-6: whole sentences, counted the way the language counts."""
    assert get(chassis, "overview", locale="sk")[1]["sentence"] == "Nič na vás nečaká"
    slovak = words("sk")
    titles = [screens.unfiled_row(count, slovak)["title"] for count in (1, 3, 5)]
    assert [title.split()[1] for title in titles] == ["poznámka", "poznámky", "poznámok"]


def test_the_console_draws_every_screen_and_no_second_copy_of_it() -> None:
    modules = REPO_ROOT / "src" / "kdx_wiki" / "modules"
    declared = {
        path.parent.name: tomllib.loads(path.read_text(encoding="utf-8")).get("ui")
        for path in modules.glob("*/kdx_module.toml")
    }
    shown = [(name, ui) for name, ui in declared.items() if ui]
    manifest = build_manifest(shown)
    assert manifest["issues"] == []
    desk = next(entry for entry in manifest["modules"] if entry["module"] == "desk")
    assert {panel["id"]: panel["type"] for panel in desk["panels"]} == {
        "overview": "overview",
        "review": "reader",
        "notes": "reader",
        "library": "pages",
        "find": "search",
        "answered": "reader",
        "problems": "table",
        "usage": "overview",
        "proposals": "settings",
    }
    assert declared["review"] is None


def test_every_setting_on_a_screen_has_a_name_and_slovak_words(chassis: Any) -> None:
    """What the console draws from a settings panel is named, not a bare key."""
    slovak = words("sk")
    for module in ("retrieval", "proposal"):
        fields = module_of(chassis, module).config_schema().fields
        assert fields
        for field in fields:
            assert field.label, f"{module}.{field.name}"
            assert slovak.translate(field.label) != field.label, field.label
            assert slovak.translate(field.description) != field.description, field.description
