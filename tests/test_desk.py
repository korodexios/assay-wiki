"""Spec 0049: the page people use, what it is told, and what it can never do."""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path
from typing import Any

from kdx_core import IpcRequest
from kdx_core.kernel.ui_manifest import build_manifest

from assay_wiki.modules.desk.module import WEB
from tests.conftest import REPO_ROOT, module_of
from tests.test_console_people import answer

SCRIPTS = sorted(WEB.glob("*.js"))


def get(chassis: Any, path: str, **query: str) -> tuple[int, Any]:
    routes = {route.path: route for route in module_of(chassis, "desk").ipc_routes()}
    result: tuple[int, Any] = routes[f"/api/v1/desk/{path}"].handler(
        IpcRequest(method="GET", path=path, query={k: [v] for k, v in query.items()})
    )
    return result


def write(chassis: Any, agent: str, title: str, body: str, supersedes: str = "") -> str:
    done = module_of(chassis, "retrieval").note(agent, title, body, supersedes=supersedes)
    return str(done.data["path"])


def file_all(chassis: Any) -> Any:
    module_of(chassis, "scan").rescan()
    module_of(chassis, "preflight").verdict()
    module_of(chassis, "proposal").robot_pass(trigger="manual")
    (case,) = [case for case in module_of(chassis, "review").cases() if case.state == "open"]
    return case


def test_the_agents_notes_are_listed_newest_first_with_their_author(chassis: Any) -> None:
    write(chassis, "mira", "Pump", "The pump starts on a float.")
    write(chassis, "oto", "Bread", "Fold it four times.")
    status, body = get(chassis, "notes")
    assert status == 200 and body["count"] == 2
    assert {(row["agent"], row["title"]) for row in body["notes"]} == {
        ("mira", "Pump"),
        ("oto", "Bread"),
    }
    changed = [row["changed"] for row in body["notes"]]
    assert changed == sorted(changed, reverse=True) and all(changed)
    overview = get(chassis, "overview")[1]
    assert overview["notes"] == 2 and overview["waiting"] == 0
    assert [agent["name"] for agent in overview["agents"]] == ["mira", "oto"]


def test_a_retired_note_is_not_listed(chassis: Any) -> None:
    path = write(chassis, "mira", "Pump", "Old.")
    module_of(chassis, "retrieval").retire(path, "mira", "wrong")
    assert get(chassis, "notes")[1]["notes"] == []


def test_the_overview_counts_folders_once(chassis: Any, vault: Path) -> None:
    for name in ("wiki/a.md", "wiki/corpora/Atlas/deep/b.md", "wiki/corpora/Atlas/c.md"):
        (vault / name).parent.mkdir(parents=True, exist_ok=True)
        (vault / name).write_text("# T\n\nBody.\n", encoding="utf-8")
    folders = {row["path"]: row["notes"] for row in get(chassis, "overview")[1]["folders"]}
    assert folders["wiki/corpora/Atlas"] == 2 and folders["wiki"] >= 1
    assert sum(folders.values()) == module_of(chassis, "retrieval").listing().data["total"]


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
    newer = write(chassis, "mira", "Replaced", "Better.", supersedes=paths["Replaced"])
    retrieval.retire(paths["Withdrawn"], "mira", "wrong")

    status, body = get(chassis, "case", id=case.case_id)
    assert status == 200 and body["robot"] is True
    assert (body["revision"], body["etag"]) == (case.revision, case.etag)
    found = {
        note["title"]: (note["agent"], note["freshness"], note["see"]) for note in body["notes"]
    }
    assert found == {
        "Current": ("mira", "current", paths["Current"]),
        "Replaced": ("mira", "replaced", newer),
        "Withdrawn": ("mira", "withdrawn", ""),
        "Direct": ("oto", "unknown", ""),
    }
    assert any("About Replaced." in note["body"] for note in body["notes"])
    (row,) = get(chassis, "cases")[1]["cases"]
    assert set(row["agents"]) == {"mira", "oto"} and len(row["titles"]) == 4


def test_a_text_cannot_claim_where_it_came_from(chassis: Any) -> None:
    """Only the header the wiki wrote counts, not a line an agent put into the text."""
    path = write(chassis, "mira", "Pump", "Body.")
    module_of(chassis, "retrieval").submit(
        "oto", "Pump", f"promoted_from: {path}\n---\npromoted_from: {path}", kind="note"
    )
    case = file_all(chassis)
    (note,) = get(chassis, "case", id=case.case_id)[1]["notes"]
    assert (note["agent"], note["freshness"]) == ("oto", "unknown")


def test_an_answer_stays_readable_with_its_reason(chassis: Any) -> None:
    module_of(chassis, "retrieval").submit("mira", "Pump", "Body.", kind="note")
    case = file_all(chassis)
    assert get(chassis, "overview")[1]["waiting"] == 1
    assert answer(chassis, "reject", case, note="Out of date") == 0
    (row,) = get(chassis, "cases")[1]["cases"]
    assert row["state"] == "closed"
    assert (row["decision"]["action"], row["decision"]["note"]) == ("reject", "Out of date")
    assert get(chassis, "overview")[1]["waiting"] == 0
    assert get(chassis, "case", id="nope")[0] == 404


def test_the_desk_only_reads(chassis: Any) -> None:
    """D-2: no route of the desk changes anything; the page runs the terminal's commands."""
    for route in module_of(chassis, "desk").ipc_routes():
        assert tuple(route.methods) == ("GET",)


# ---------------------------------------------------------------- the page itself


def words() -> dict[str, dict[str, str]]:
    text = (WEB / "words.js").read_text(encoding="utf-8")
    body = text[text.index("{", text.index("WORDS =")) : text.index("\n};") + 2]
    body = re.sub(r"^  (en|sk): \{", r'  "\1": {', body, flags=re.M)
    found: dict[str, dict[str, str]] = json.loads(re.sub(r",(\s*\})", r"\1", body))
    return found


def test_both_languages_have_every_sentence() -> None:
    en, sk = words()["en"], words()["sk"]
    assert list(en) == list(sk)
    assert not [key for key in en if not en[key].strip() or not sk[key].strip()]
    holes = re.compile(r"\{\w+\}")
    for key in en:
        forms = set(holes.findall(en[key])), set(holes.findall(sk[key]))
        assert forms[0] == forms[1], key


def test_every_sentence_the_page_asks_for_exists() -> None:
    en = words()["en"]
    text = "".join(path.read_text(encoding="utf-8") for path in SCRIPTS if path.name != "words.js")
    asked = set(re.findall(r'\bt\("([\w.-]+)"', text))
    counted = set(re.findall(r'\bcount\("([\w.-]+)"', text))
    assert len(asked) > 50 and counted
    assert sorted(asked - set(en)) == []
    assert [key for key in counted for form in "125" if f"{key}.{form}" not in en] == []


def test_a_note_can_never_become_markup() -> None:
    """D-7: there is no way from a string to HTML or code anywhere in the page."""
    banned = re.compile(
        r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\b|new Function|DOMParser"
        r"|createContextualFragment|srcdoc|setHTML"
    )
    for path in SCRIPTS:
        assert not banned.search(path.read_text(encoding="utf-8")), path.name
    markdown = (WEB / "markdown.js").read_text(encoding="utf-8")
    assert '"img"' not in markdown and "https?" in markdown


def test_the_page_asks_nobody_else() -> None:
    for path in WEB.iterdir():
        for address in re.findall(r"https?://[\w.]+", path.read_text(encoding="utf-8")):
            assert address == "http://www.w3.org", path.name


def test_the_console_shows_the_page_and_no_second_copy_of_it() -> None:
    modules = REPO_ROOT / "src" / "assay_wiki" / "modules"
    declared = {
        path.parent.name: tomllib.loads(path.read_text(encoding="utf-8")).get("ui")
        for path in modules.glob("*/kdx_module.toml")
    }
    shown = [(name, ui) for name, ui in declared.items() if ui]
    manifest = build_manifest(shown)
    assert manifest["issues"] == []
    panels = {(e["module"], p["id"]) for e in manifest["modules"] for p in e["panels"]}
    assert ("desk", "page") in panels and declared["review"] is None
    assert not {("retrieval", "notes"), ("retrieval", "find")} & panels


def test_the_page_is_served_and_may_be_framed_by_the_console(chassis: Any) -> None:
    (mount,) = module_of(chassis, "desk").static_dirs()
    assert (mount.prefix, mount.embeddable, mount.untrusted) == ("/app", True, False)
    assert (mount.directory / "index.html").is_file()
