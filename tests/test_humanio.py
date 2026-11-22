"""Spec 0019 acceptance: guarded review notes, allowlisted fields, surface locking."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from assay_wiki.contract.validate import load_schema, validate_payload
from assay_wiki.domain.humanio import (
    EDIT_SCHEMA,
    HUMANIO_CONTRACT,
    machine_fingerprint,
)
from assay_wiki.modules.humanio.module import (
    _human_edit_command,
    _human_lanes_command,
    _human_lock_command,
    _human_locks_command,
    _human_render_command,
    _human_show_command,
    _human_unlock_command,
)
from tests.conftest import REPO_ROOT, module_of, request_for
from tests.test_decisions import open_drift_case, review

SCHEMA_DIR = REPO_ROOT / "contracts"


def humanio(chassis: Any) -> Any:
    """Return the human-input module."""
    return module_of(chassis, "humanio")


def note_path(vault: Path, case_id: str) -> Path:
    """The note a surface reads and answers in."""
    return vault / "review" / "cases" / f"{case_id}.md"


def front_matter(text: str) -> dict[str, str]:
    """Return the guarded machine block of a note."""
    lines = text.splitlines()
    assert lines[0] == "---"
    block: dict[str, str] = {}
    for line in lines[1:]:
        if line == "---":
            break
        key, _, value = line.partition(":")
        block[key.strip()] = value.strip()
    return block


def rewrite_section(text: str, name: str, value: str) -> str:
    """Replace one human-editable section of a note."""
    lines = text.splitlines()
    out: list[str] = []
    index = 0
    while index < len(lines):
        if lines[index] == f"## {name}":
            out.append(f"## {name}")
            out.append(value)
            index += 1
            while index < len(lines) and not lines[index].startswith("## "):
                index += 1
            continue
        out.append(lines[index])
        index += 1
    return chr(10).join(out) + chr(10)


def test_a_case_projects_into_a_guarded_note(chassis: Any, vault: Path) -> None:
    case = open_drift_case(chassis)
    result = humanio(chassis).render(case.case_id)
    assert result.kind == "rendered"
    assert result.codes == ("HUMANIO_RENDERED",)
    path = note_path(vault, case.case_id)
    block = front_matter(path.read_text(encoding="utf-8"))
    assert block["case_id"] == case.case_id
    assert block["kind"] == "drift"
    assert block["lane"] == "capture"
    assert block["revision"] == str(case.revision)
    assert block["etag"] == case.etag
    assert len(block["question"]) > 0
    assert block["choices"] == "approve, modify, defer, reject"
    again = humanio(chassis).render(case.case_id)
    assert again.kind == "current"
    assert again.codes == ("HUMANIO_NOTE_CURRENT",)


def test_an_allowlisted_field_goes_through_the_canonical_path(chassis: Any, vault: Path) -> None:
    case = open_drift_case(chassis)
    humanio(chassis).render(case.case_id)
    path = note_path(vault, case.case_id)
    path.write_text(
        rewrite_section(
            path.read_text(encoding="utf-8"), "body", "Keep both, scoped to the CLI chapter."
        ),
        encoding="utf-8",
    )
    result = humanio(chassis).edit(case.case_id, surface="cli", actor="alex")
    assert result.kind == "recorded", result.codes
    assert result.codes == ("HUMANIO_EDIT_RECORDED",)
    assert result.changed_fields == ("body",)
    stored = review(chassis).case(case.case_id)
    assert stored is not None and stored.state == "decided"
    assert stored.revision == case.revision + 1
    decision = review(chassis).decision(result.decision_id)
    assert decision is not None and decision.action == "modify"
    assert decision.fields == {"body": "Keep both, scoped to the CLI chapter."}
    edit_file = vault / "data" / "review" / "edits" / f"{result.edit_id}.json"
    payload = json.loads(edit_file.read_text(encoding="utf-8"))
    assert validate_payload(payload, load_schema(SCHEMA_DIR, EDIT_SCHEMA)) == ()
    assert payload["actor"] == "alex"
    assert payload["changed_fields"] == ["body"]
    assert payload["before_hash"] != payload["after_hash"]
    assert payload["decision_id"] == result.decision_id
    block = front_matter(path.read_text(encoding="utf-8"))
    assert block["state"] == "decided"
    assert block["revision"] == str(stored.revision)


def test_editing_a_fresh_note_records_nothing(chassis: Any, vault: Path) -> None:
    case = open_drift_case(chassis)
    humanio(chassis).render(case.case_id)
    result = humanio(chassis).edit(case.case_id, surface="cli", actor="alex")
    assert result.kind == "no_changes"
    assert result.codes == ("HUMANIO_EDIT_NO_CHANGES",)
    assert not (vault / "data" / "review" / "edits").is_dir()


def test_a_tampered_machine_field_stops_safely(chassis: Any, vault: Path) -> None:
    case = open_drift_case(chassis)
    humanio(chassis).render(case.case_id)
    path = note_path(vault, case.case_id)
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("revision: 1", "revision: 9", 1), encoding="utf-8")
    result = humanio(chassis).edit(case.case_id, surface="cli", actor="alex")
    assert result.kind == "refused"
    assert result.codes == ("HUMANIO_NOTE_TAMPERED",)
    tampered = text.replace("revision: 1", "revision: 9", 1)
    assert path.read_text(encoding="utf-8") == tampered, (
        "the refusal writes nothing: the tamper stays exactly where the human left it"
    )
    stored = review(chassis).case(case.case_id)
    assert stored is not None and stored.revision == case.revision
    assert not (vault / "data" / "review" / "edits").is_dir()


def test_a_self_consistent_machine_field_lie_is_named(chassis: Any, vault: Path) -> None:
    case = open_drift_case(chassis)
    humanio(chassis).render(case.case_id)
    path = note_path(vault, case.case_id)
    block = front_matter(path.read_text(encoding="utf-8"))
    block["kind"] = "contradiction"
    block.pop("fingerprint")
    block["fingerprint"] = machine_fingerprint(block)
    body = path.read_text(encoding="utf-8").split("---", 2)[2]
    rebuilt = (
        "---"
        + chr(10)
        + chr(10).join(f"{key}: {value}" for key, value in block.items())
        + chr(10)
        + "---"
        + body
    )
    path.write_text(rebuilt, encoding="utf-8")
    result = humanio(chassis).edit(case.case_id, surface="cli", actor="alex")
    assert result.kind == "refused"
    assert result.codes == ("HUMANIO_MACHINE_FIELD_TAMPERED",)


def test_a_stale_note_is_refused_not_merged(chassis: Any, vault: Path) -> None:
    case = open_drift_case(chassis)
    humanio(chassis).render(case.case_id)
    moved = review(chassis).decide(case.case_id, action="defer", actor="alex", note="later")
    assert moved.kind == "recorded"
    path = note_path(vault, case.case_id)
    path.write_text(
        rewrite_section(path.read_text(encoding="utf-8"), "body", "typed against the old state"),
        encoding="utf-8",
    )
    result = humanio(chassis).edit(case.case_id, surface="cli", actor="alex")
    assert result.kind == "stale"
    assert result.codes == ("HUMANIO_NOTE_STALE",)
    assert result.data["current_revision"] == str(moved.case.revision)
    assert review(chassis).case(case.case_id) is not None
    assert review(chassis).case(case.case_id).state == "open"


def test_an_unregistered_section_grants_nothing(chassis: Any, vault: Path) -> None:
    case = open_drift_case(chassis)
    humanio(chassis).render(case.case_id)
    path = note_path(vault, case.case_id)
    path.write_text(
        path.read_text(encoding="utf-8")
        + chr(10)
        + "## verdict"
        + chr(10)
        + "approved by hand"
        + chr(10),
        encoding="utf-8",
    )
    result = humanio(chassis).edit(case.case_id, surface="cli", actor="alex")
    assert result.kind == "refused"
    assert result.codes == ("HUMANIO_FIELD_NOT_ALLOWED",)


def test_two_surfaces_never_race(chassis: Any, vault: Path) -> None:
    case = open_drift_case(chassis)
    taken = humanio(chassis).lock(case.case_id, surface="desk")
    assert taken.kind == "locked"
    blocked = humanio(chassis).render(case.case_id, surface="phone")
    assert blocked.kind == "locked"
    assert blocked.codes == ("HUMANIO_SURFACE_LOCKED",)
    assert "desk" in blocked.data["holder"]
    humanio(chassis).render(case.case_id, surface="desk")
    path = note_path(vault, case.case_id)
    path.write_text(
        rewrite_section(path.read_text(encoding="utf-8"), "title", "Chassis is read-only"),
        encoding="utf-8",
    )
    mine = humanio(chassis).edit(case.case_id, surface="desk", actor="alex")
    assert mine.kind == "recorded", mine.codes
    assert mine.changed_fields == ("title",)
    released = humanio(chassis).unlock(case.case_id, surface="desk")
    assert released.codes == ("HUMANIO_LOCK_RELEASED",)
    assert humanio(chassis).lock(case.case_id, surface="phone").kind == "locked"


def test_a_lock_under_a_moved_case_is_stale_and_never_stolen(chassis: Any, vault: Path) -> None:
    case = open_drift_case(chassis)
    humanio(chassis).lock(case.case_id, surface="desk")
    review(chassis).decide(case.case_id, action="defer", actor="alex", note="later")
    report = humanio(chassis).locks()
    assert report["stale"] == [case.case_id]
    other = humanio(chassis).edit(case.case_id, surface="phone", actor="alex")
    assert other.kind == "locked"
    assert other.codes == ("HUMANIO_LOCK_STALE",)
    assert humanio(chassis).locks()["held"][0]["surface"] == "desk"


def test_lanes_are_derived_and_bounded(chassis: Any, vault: Path) -> None:
    open_drift_case(chassis, "raw/a.md")
    open_drift_case(chassis, "raw/b.md")
    lanes = humanio(chassis).lanes()
    assert [item["lane"] for item in lanes] == ["capture"]
    assert lanes[0]["open"] == 2
    assert lanes[0]["kinds"] == {"drift": 2}
    contract = dict(humanio(chassis).contract())
    contract["lanes"] = {"other": "capture"}
    humanio(chassis).set_contract(contract)
    report = humanio(chassis).lanes()
    assert report[0]["codes"] == ("HUMANIO_LANE_UNREGISTERED",)
    assert report[0]["lane"] == ""
    fresh = dict(json.loads((SCHEMA_DIR / HUMANIO_CONTRACT).read_text(encoding="utf-8")))
    fresh["max_choices"] = 3
    humanio(chassis).set_contract(fresh)
    bounded = humanio(chassis).lanes()
    assert bounded[0]["codes"] == ("HUMANIO_CHOICES_UNBOUNDED",)


def test_an_absent_actor_is_attributed_to_unknown(chassis: Any, vault: Path) -> None:
    case = open_drift_case(chassis)
    humanio(chassis).render(case.case_id)
    path = note_path(vault, case.case_id)
    path.write_text(
        rewrite_section(path.read_text(encoding="utf-8"), "target", "raw/note.md"),
        encoding="utf-8",
    )
    path.write_text(
        rewrite_section(
            path.read_text(encoding="utf-8"), "body", "a human sentence with no name attached"
        ),
        encoding="utf-8",
    )
    result = humanio(chassis).edit(case.case_id, surface="cli")
    assert result.kind == "recorded", result.codes
    assert "HUMANIO_ACTOR_UNKNOWN" in result.codes
    payload = json.loads(
        (vault / "data" / "review" / "edits" / f"{result.edit_id}.json").read_text(encoding="utf-8")
    )
    assert payload["actor"] == "unknown"


def test_a_closed_case_takes_no_input(chassis: Any, vault: Path) -> None:
    case = open_drift_case(chassis)
    humanio(chassis).render(case.case_id)
    review(chassis).decide(case.case_id, action="reject", actor="alex")
    result = humanio(chassis).edit(case.case_id, surface="cli", actor="alex")
    assert result.kind == "refused"
    assert result.codes == ("HUMANIO_CASE_CLOSED",)
    shown = humanio(chassis).show(case.case_id)
    assert shown.kind == "stale"
    assert "HUMANIO_NOTE_STALE" in shown.codes


def test_the_cli_answers_in_published_bands(chassis: Any, vault: Path) -> None:
    case = open_drift_case(chassis)
    assert _human_render_command(request_for(chassis)) == 0
    assert _human_show_command(request_for(chassis, case_id=case.case_id)) == 0
    assert _human_lanes_command(request_for(chassis)) == 0
    assert _human_lock_command(request_for(chassis, case_id=case.case_id, surface="desk")) == 0
    assert _human_locks_command(request_for(chassis)) == 0
    assert (
        _human_edit_command(
            request_for(chassis, case_id=case.case_id, surface="phone", actor="alex")
        )
        == 41
    )
    assert _human_unlock_command(request_for(chassis, case_id=case.case_id, surface="desk")) == 0
    assert _human_edit_command(request_for(chassis, case_id="rc-0000000000000000")) == 20
    assert _human_render_command(request_for(chassis, case_id="rc-0000000000000000")) == 20


def test_the_note_never_becomes_a_second_authority(chassis: Any, vault: Path) -> None:
    case = open_drift_case(chassis)
    humanio(chassis).render(case.case_id)
    path = note_path(vault, case.case_id)
    before = path.read_bytes()
    garbage = b"not a note at all"
    path.write_bytes(garbage)
    shown = humanio(chassis).show(case.case_id)
    assert shown.kind == "unreadable"
    assert shown.codes == ("HUMANIO_NOTE_UNREADABLE",)
    assert _human_show_command(request_for(chassis, case_id=case.case_id)) == 20
    result = humanio(chassis).render(case.case_id)
    assert result.kind == "rendered"
    assert path.read_bytes() != garbage
    assert path.read_bytes() == before
    assert front_matter(path.read_text(encoding="utf-8"))["case_id"] == case.case_id


def test_render_does_not_overwrite_a_pending_human_edit(chassis: Any, vault: Path) -> None:
    """C2-27: text a person wrote in the note survives a re-render until it is captured."""
    case = open_drift_case(chassis)
    humanio(chassis).render(case.case_id)
    path = note_path(vault, case.case_id)
    path.write_text(
        rewrite_section(path.read_text(encoding="utf-8"), "body", "MY HUMAN EDIT"),
        encoding="utf-8",
    )
    result = humanio(chassis).render(case.case_id)
    assert result.kind == "locked", result.codes
    assert "MY HUMAN EDIT" in path.read_text(encoding="utf-8")


def test_a_finished_edit_leaves_no_lock_behind(chassis: Any, vault: Path) -> None:
    """C2-28: after `edit` the default surface can render again."""
    case = open_drift_case(chassis)
    humanio(chassis).render(case.case_id)
    path = note_path(vault, case.case_id)
    path.write_text(
        rewrite_section(path.read_text(encoding="utf-8"), "body", "Scoped."), encoding="utf-8"
    )
    assert humanio(chassis).edit(case.case_id, surface="cli", actor="alex").kind == "recorded"
    assert humanio(chassis).render(case.case_id).kind != "locked"


def test_a_corrupt_lock_file_is_not_a_crash(chassis: Any, vault: Path) -> None:
    """H-03: a lock whose revision is not a number reads as no lock."""
    from assay_wiki.domain.humanio import read_lock

    folder = vault / "var" / "locks"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "rc-0123456789abcdef.json").write_bytes(
        b'{"case_id": "rc-0123456789abcdef", "surface": "cli", "revision": "abc"}'
    )
    assert read_lock(folder, "rc-0123456789abcdef") is None
