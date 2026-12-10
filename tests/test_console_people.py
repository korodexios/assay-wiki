"""Spec 0048: a person answers Review in the console with buttons, reading words, not hashes."""

from __future__ import annotations

import re
import tomllib
from dataclasses import replace
from pathlib import Path
from typing import Any

from korodexios_core import IpcRequest
from korodexios_core.kernel.po import parse_po
from korodexios_core.kernel.ui_manifest import build_manifest

from assay_wiki.domain.decisions import load_decisions
from assay_wiki.modules.review.module import _settle_command, _sync_command
from assay_wiki.texts import DOMAIN, LOCALES
from tests.conftest import module_of, request_for

MODULES = Path(__file__).resolve().parents[1] / "src" / "assay_wiki" / "modules"
CONSOLE_MODULES = ("retrieval", "review", "trust")
HASH = re.compile(r"\b[0-9a-f]{32,}\b")
VISIBLE_KEYS = ("title", "help", "label", "empty", "heading", "text")


def declaration(name: str) -> Any:
    toml = tomllib.loads((MODULES / name / "kdx_module.toml").read_text(encoding="utf-8"))
    return toml["ui"]


def get(module: Any, path: str, **query: str) -> tuple[int, Any]:
    routes = {route.path: route for route in module.ipc_routes()}
    result: tuple[int, Any] = routes[path].handler(
        IpcRequest(method="GET", path=path, query={k: [v] for k, v in query.items()})
    )
    return result


def filed_case(chassis: Any, title: str = "Pump", body: str = "The pump starts on a float.") -> Any:
    """An agent hands in a note and the robot files it: one open case waits for a person."""
    module_of(chassis, "retrieval").submit("claude", title, body, kind="note")
    module_of(chassis, "scan").rescan()
    module_of(chassis, "preflight").verdict()
    _status, result = module_of(chassis, "proposal").robot_pass(trigger="manual")
    assert result is not None and result.kind == "accepted", result
    (case,) = [case for case in module_of(chassis, "review").cases() if case.state == "open"]
    return case


def answer(chassis: Any, action: str, case: Any, **options: Any) -> int:
    values = {
        "case_id": case.case_id,
        "revision": str(case.revision),
        "etag": case.etag,
        "note": "",
        "as_json": False,
    }
    values.update(options)
    return _settle_command(request_for(chassis, **values), action)


def test_the_review_list_has_buttons_that_carry_revision_and_etag() -> None:
    """C-1: Approve, Reject and Later on every row; the person never types a revision."""
    manifest = build_manifest([(name, declaration(name)) for name in CONSOLE_MODULES])
    assert manifest["issues"] == []
    review = next(entry for entry in manifest["modules"] if entry["module"] == "review")
    cases = next(panel for panel in review["panels"] if panel["id"] == "cases")
    actions = {action["id"]: action for action in cases["actions"]}
    assert set(actions) == {"approve", "reject", "defer"}
    # Reject opens the command's form with the row filled in: the person writes only why
    assert actions["reject"]["form"] is True and "form" not in actions["approve"]
    for action in actions.values():
        assert action["command"] == f"review {action['id']}"
        assert action["args"] == {
            "case_id": "{case_id}",
            "revision": "{revision}",
            "etag": "{etag}",
        }
    assert actions["approve"]["confirm"] is True
    assert cases["detail"]["source"] == "/api/v1/review/read?id={case_id}"
    assert cases["status"]["column"] == "status" and cases["counts"].startswith("/api/v1/")
    assert set(cases["status"]["map"].values()) <= {"waiting", "error", "running", "done"}
    shown = {column["key"] for column in cases["columns"]}
    assert shown.isdisjoint({"case_id", "etag", "revision", "kind", "reason"})
    assert not any(
        panel["type"] == "form" and panel["command"] == "decide" for panel in review["panels"]
    )
    assert {card["id"] for card in review["cards"]} == {"waiting", "submissions"}


def test_a_case_row_and_its_details_read_as_words(chassis: Any, vault: Path) -> None:
    """C-2, C-3: titles, author and the proposed text; hashes stay in Technical details."""
    case = filed_case(chassis, "Greenhouse", "Water the greenhouse every second day.")
    review = module_of(chassis, "review")
    status, body = get(review, "/api/v1/review/cases")
    assert status == 200 and body["open"] == 1
    (row,) = body["cases"]
    assert row["what"] == "1 note: Greenhouse"
    assert row["who"] == "claude" and row["status"] == "waits for you"
    assert "Water the greenhouse every second day." in row["text"]
    assert row["revision"] == case.revision and row["etag"] == case.etag
    status, read = get(review, "/api/v1/review/read", id=case.case_id)
    assert status == 200
    view = read["case"]
    assert view["What"] == "New notes for the wiki" and view["From"] == "claude"
    assert "Water the greenhouse every second day." in view["Note 1: Greenhouse"]
    assert "no AI read it" in view["Before you decide"]
    readable = {key: value for key, value in view.items() if key[:1].isupper()}
    assert not any(HASH.search(str(value)) for value in readable.values())
    assert list(view).index("etag") > list(view).index("Where it goes"), "words come first"
    assert view["etag"] == case.etag and view["case_id"] == case.case_id
    assert get(review, "/api/v1/review/read", id="rc-nope")[0] == 404


def test_the_bubbles_count_what_needs_a_person(chassis: Any, vault: Path) -> None:
    """C-4 on core 0.11: a count per state, orange for a waiting case, none once it is done."""
    case = filed_case(chassis)
    review = module_of(chassis, "review")
    assert get(review, "/api/v1/review/counts", of="cases")[1] == {"waiting": 1, "error": 0}
    assert answer(chassis, "approve", case) == 0
    assert get(review, "/api/v1/review/counts")[1] == {"waiting": 0, "error": 0}


def test_a_rejection_needs_a_reason(chassis: Any, vault: Path) -> None:
    """C-1: the form Reject opens asks why; without a reason nothing is decided."""
    case = filed_case(chassis)
    assert answer(chassis, "reject", case) == 20
    assert answer(chassis, "reject", case, note="   ") == 20
    assert module_of(chassis, "review").case(case.case_id).state == "open"


def test_approve_decides_and_writes_the_note_in_one_step(chassis: Any, vault: Path) -> None:
    """C-1: a person's "yes" ends with the note in the wiki and the case applied."""
    case = filed_case(chassis, "Pump", "The pump starts on a float.")
    assert answer(chassis, "approve", case) == 0
    review = module_of(chassis, "review")
    assert review.case(case.case_id).state == "applied"
    written = list((vault / "wiki" / "inbox" / "claude").glob("*.md"))
    assert len(written) == 1 and "The pump starts on a float." in written[0].read_text("utf-8")
    assert get(review, "/api/v1/review/counts", of="cases")[1]["waiting"] == 0


def test_reject_records_the_reason_and_writes_nothing(chassis: Any, vault: Path) -> None:
    case = filed_case(chassis)
    assert answer(chassis, "reject", case, note="Not true in winter.") == 0
    review = module_of(chassis, "review")
    assert review.case(case.case_id).state == "closed"
    assert not list((vault / "wiki").rglob("inbox/**/*.md"))
    decisions = load_decisions(review.decisions_folder(), review.decision_schema())
    assert [item.note for item in decisions] == ["Not true in winter."]


def test_a_button_pressed_on_an_old_row_is_refused(chassis: Any, vault: Path) -> None:
    """The row's revision and ETag are checked: an outdated row never writes."""
    case = filed_case(chassis)
    assert answer(chassis, "approve", case, etag="0" * 12) == 40
    assert not list((vault / "wiki").rglob("inbox/**/*.md"))
    assert answer(chassis, "approve", case, revision="x") != 0


def test_waiting_agent_notes_are_seen_until_they_are_filed(chassis: Any, vault: Path) -> None:
    """C-5: an agent's note with no case yet shows in the list, on the badge and on Home."""
    module_of(chassis, "retrieval").submit("scout", "Pump", "The pump starts on a float.")
    review = module_of(chassis, "review")
    review._submissions_cache = None
    rows = get(review, "/api/v1/review/submissions")[1]
    assert rows["count"] == 1 and rows["submissions"][0]["agent"] == "scout"
    assert get(review, "/api/v1/review/counts")[1] == {"waiting": 1, "error": 0}
    assert get(review, "/api/v1/review/counts", of="cases")[1]["waiting"] == 0
    module_of(chassis, "preflight").verdict()
    module_of(chassis, "proposal").robot_pass(trigger="manual")
    # no cache reset: a filed note leaves the list at once, the scan is not walked again
    assert get(review, "/api/v1/review/submissions")[1]["count"] == 0
    assert get(review, "/api/v1/review/counts", of="submissions")[1]["waiting"] == 0
    assert get(review, "/api/v1/review/counts", of="cases")[1]["waiting"] == 1


def test_every_console_text_has_a_slovak_translation() -> None:
    """C-7: the panels a person reads are translated; a new text without one fails here."""
    catalogue = {
        entry.msgid: entry.msgstr
        for entry in parse_po((LOCALES / "sk" / f"{DOMAIN}.po").read_text(encoding="utf-8"))
    }
    texts: list[str] = []

    def walk(value: Any, key: str = "") -> None:
        if isinstance(value, dict):
            for name, item in value.items():
                walk(item, name)
        elif isinstance(value, list):
            for item in value:
                walk(item, key)
        elif isinstance(value, str) and key in VISIBLE_KEYS:
            texts.append(value)

    for name in CONSOLE_MODULES:
        ui = declaration(name)
        assert ui["i18n"] == DOMAIN
        walk(ui)
    missing = sorted({text for text in texts if not catalogue.get(text)} - {"what"})
    assert missing == []


def test_after_an_upgrade_the_case_can_still_be_answered(
    chassis: Any, vault: Path, monkeypatch: Any
) -> None:
    """C-8: a new contract bundle makes an open case stale; Refresh opens it again (spec 0009
    re-detect as a new occurrence), the old one reads as replaced and Approve works again."""
    old = filed_case(chassis)
    selfcheck = module_of(chassis, "selfcheck")
    upgraded = replace(selfcheck.report(), fingerprint="9" * 64)
    monkeypatch.setattr(selfcheck, "_report", upgraded)
    review = module_of(chassis, "review")
    assert _sync_command(request_for(chassis, as_json=False)) == 31
    assert review.case(old.case_id).state == "stale"
    (new,) = [case for case in review.cases() if case.state == "open"]
    assert new.case_id != old.case_id and new.occurrence == old.occurrence + 1
    assert new.base.bundle_fingerprint == "9" * 64
    rows = {row["case_id"]: row for row in get(review, "/api/v1/review/cases")[1]["cases"]}
    assert rows[old.case_id]["status"] == "replaced by a newer case"
    assert get(review, "/api/v1/review/counts")[1] == {"waiting": 1, "error": 0}
    assert _sync_command(request_for(chassis, as_json=False)) == 10  # nothing more to do
    assert module_of(chassis, "sweep").plan().stale == 0, "the replaced case is history"
    queued = module_of(chassis, "triage").queue().data.get("exceptions", [])
    assert old.case_id not in {item["case_id"] for item in queued}, "triage leaves it out too"
    listed = {item["problem"] for item in module_of(chassis, "retrieval").problems().data["items"]}
    assert "a decision is waiting for a human" in listed
    assert "a case went stale and must be reopened" not in listed, "the problem list too"
    assert answer(chassis, "approve", new) == 0
    assert list((vault / "wiki" / "inbox" / "claude").glob("*.md"))


def test_a_case_outdated_by_an_upgrade_reads_stale_before_any_button(
    chassis: Any, vault: Path, monkeypatch: Any
) -> None:
    """Staleness is recomputed: the list shows red with what to do, nothing is written."""
    case = filed_case(chassis)
    selfcheck = module_of(chassis, "selfcheck")
    monkeypatch.setattr(selfcheck, "_report", replace(selfcheck.report(), fingerprint="8" * 64))
    review = module_of(chassis, "review")
    (row,) = get(review, "/api/v1/review/cases")[1]["cases"]
    assert row["status"] == "out of date" and review.case(case.case_id).state == "open"
    view = get(review, "/api/v1/review/read", id=case.case_id)[1]["case"]
    assert view["Status"] == "out of date" and "Refresh the list" in view["What to do"]
    assert get(review, "/api/v1/review/counts")[1] == {"waiting": 0, "error": 1}
