"""The low-severity findings (D2-21 ... D2-34) that had no test yet."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from tests.test_memory import memory, memory_chassis, scanned

NL = chr(10)


def test_a_null_error_is_not_a_provider_failure(vault: Path) -> None:
    """D2-21: `"error": null` in a payload must not become the text "None"."""
    from assay_wiki.modules.memory.module import _memory_recall_command
    from tests.conftest import request_for

    with memory_chassis(vault) as instance:
        scanned(instance)
        payload = vault / "recall.json"
        payload.write_text(
            json.dumps({"provider": "native", "error": None, "items": [{"summary": "A fact."}]}),
            encoding="utf-8",
        )
        assert _memory_recall_command(request_for(instance, file=str(payload))) == 0
        assert memory(instance).recalls()[0]["outcome"] == "recalled"


def test_malformed_items_never_crash_a_recall(vault: Path) -> None:
    """D2-21: a non-object item or an empty summary is skipped, not a traceback after a call."""
    with memory_chassis(vault) as instance:
        scanned(instance)
        bad: list[Any] = ["just text", 7, None, {"summary": ""}, {"summary": "   "}]
        result = memory(instance).recall(bad)
        assert result.kind == "empty", result.codes
        result = memory(instance).recall([*bad, {"summary": "One real fact."}])
        assert result.kind == "recalled", result.codes
        assert len(result.data["items"]) == 1


def test_an_unbounded_provider_error_is_cut(vault: Path) -> None:
    """D2-21: the stored error text is bounded like a summary."""
    with memory_chassis(vault) as instance:
        scanned(instance)
        memory(instance).recall([], error="x" * 50_000)
        assert len(str(memory(instance).recalls()[0]["error"])) <= 400


def test_a_broken_record_does_not_let_a_recall_id_repeat(vault: Path) -> None:
    """D2-21: the recall id counts files on disk, so a broken record cannot cause an overwrite."""
    with memory_chassis(vault) as instance:
        scanned(instance)
        first = memory(instance).recall([{"summary": "Same fact."}])
        folder = memory(instance).folder()
        (folder / f"{first.recall_id}.json").write_text("{not json", encoding="utf-8")
        second = memory(instance).recall([{"summary": "Same fact."}])
        assert second.recall_id != first.recall_id
        assert (folder / f"{first.recall_id}.json").read_text(encoding="utf-8") == "{not json"


def test_automation_numbers_that_are_not_numbers_refuse_cleanly(vault: Path) -> None:
    """D2-28: `--interval abc` and `--exit-code abc` are refusals, never a traceback."""
    from assay_wiki.modules.automation.module import (
        _automation_declare_command,
        _automation_report_command,
    )
    from tests.conftest import request_for
    from tests.test_automation import automation_chassis

    with automation_chassis(vault) as instance:
        declared = _automation_declare_command(
            request_for(instance, name="daily", cadence="interval", interval="abc", as_json=True)
        )
        assert declared == 20
        assert (
            _automation_report_command(
                request_for(instance, name="daily", run_id="r1", exit_code="abc", as_json=True)
            )
            == 20
        )


def test_an_exit_code_of_zero_is_a_real_exit_code(vault: Path) -> None:
    """D2-28: `exit_code or -1` turned the success band 0 into an unknown band."""
    from assay_wiki.modules.automation.module import (
        _automation_declare_command,
        _automation_report_command,
    )
    from tests.conftest import request_for
    from tests.test_automation import automation_chassis

    with automation_chassis(vault) as instance:
        assert (
            _automation_declare_command(
                request_for(instance, name="daily", cadence="interval", interval=600, as_json=True)
            )
            == 0
        )
        assert (
            _automation_report_command(
                request_for(instance, name="daily", run_id="r0", exit_code=0, as_json=True)
            )
            == 0
        )


def test_an_activation_without_a_prior_file_records_no_invented_hash(vault: Path) -> None:
    """D2-31: `previous_hash` of a file that did not exist is empty, not a hash of the new JSON."""
    from tests.test_learning import activated, editorial, learn, learning_chassis, reviewed

    with learning_chassis(vault) as instance:
        pair = reviewed(instance, 2)
        assert not editorial(vault).is_file()
        activated(instance, vault, pair)
        change = learn(instance).changes()[0]
        assert change["previous_hash"] == ""
        assert change["after_hash"]


def test_a_glossary_term_is_a_whole_word_in_any_script() -> None:
    """D2-30: an accented letter next to the term is still part of the word."""
    from assay_wiki.domain.language import term_present

    assert not term_present("Häuschen. Hausärzte", "Haus")
    assert not term_present("příhodný", "hod")
    assert term_present("Das Haus steht.", "haus")
    assert term_present("Het (Haus), ja.", "Haus")


def test_the_redaction_backstop_sees_windows_paths_and_exact_keys() -> None:
    """D2-24: a Windows root is caught in its escaped form; a key like `context_only` is fine."""
    from assay_wiki.domain.interchange import redaction_problems

    root = "C:" + chr(92) + "Users" + chr(92) + "Alex" + chr(92) + "vault"
    leaking = {"note": "see " + root + chr(92) + "wiki"}
    assert "vault_root" in redaction_problems(leaking, root, ())
    assert "vault_root" in redaction_problems({"p": "c:/users/alex/vault/x"}, root, ())
    assert redaction_problems({"context_only": 3, "counts": {"notes": 2}}, root, ()) == ()
    assert "key:body" in redaction_problems({"nested": [{"body": "x"}]}, root, ())


def test_a_memory_file_that_was_never_captured_is_not_called_a_duplicate(vault: Path) -> None:
    """D2-22: the file is on disk but no source record names it, so the import is real."""
    from assay_wiki.domain.memory import export_slug

    with memory_chassis(vault) as instance:
        body = "# Left over" + NL + NL + "A body that was written but never captured." + NL
        stray = vault / "raw" / "memory" / export_slug(body)
        stray.parent.mkdir(parents=True, exist_ok=True)
        stray.write_bytes(body.encode("utf-8"))
        envelope = {"schema_version": "1", "provider": "native", "body": body, "language": "en"}
        first = memory(instance).import_export(envelope, actor="alex")
        assert first.kind == "applied", first.codes
        assert memory(instance).import_export(envelope, actor="alex").kind == "duplicate"


def test_interchange_records_the_actor_and_names_an_unknown_kind(
    vault: Path, tmp_path: Path
) -> None:
    """D2-23: the actor reaches the record; an unknown kind has its own code."""
    from tests.test_interchange import interchange, interchange_chassis, tiered

    with interchange_chassis(vault) as instance:
        tiered(chassis=instance, vault=vault)
        module = interchange(instance)
        bad = module.export("nonsense", dest=str(tmp_path / "out"))
        assert bad.codes == ("INTX_KIND_UNKNOWN",)
        preview = module.export("knowledge", dest=str(tmp_path / "out"), actor="alex")
        saved = json.loads((module.preview_folder() / f"{preview.plan_id}.json").read_text("utf-8"))
        assert saved["actor"] == "alex"


def test_a_destination_that_contains_the_vault_is_refused(vault: Path) -> None:
    """D2-25: the vault's parent is not "outside"; a manifest would land beside the vault."""
    from assay_wiki.domain.interchange import DEST_INSIDE, destination_problem

    assert destination_problem(str(vault.parent), vault) == DEST_INSIDE
    assert destination_problem(str(vault / "x"), vault) == DEST_INSIDE
    assert destination_problem(str(vault.parent / "elsewhere"), vault) == ""


def test_a_clock_that_stepped_back_does_not_starve_a_schedule() -> None:
    """D2-27: a last run "in the future" means the clock moved; the schedule is due again."""
    from assay_wiki.domain import automation as au

    schedule = {"state": "active", "cadence": "interval", "interval_seconds": 600, "stop_on": []}
    last = {"recorded_at": 10_000_000, "exit_code": 10}
    due, code = au.due_state(schedule, last, 9_000_000.0, None, "")  # type: ignore[arg-type]
    assert due and code == "AUTO_DUE"


def test_run_order_follows_the_recorded_sequence_not_the_second() -> None:
    """D2-27: three runs in one second, ids in random order, still sort by sequence."""
    from assay_wiki.domain import automation as au

    ticks = [
        {"tick_id": "t-c", "schedule_id": "s", "recorded_at": 5, "sequence": 2},
        {"tick_id": "t-a", "schedule_id": "s", "recorded_at": 5, "sequence": 0},
        {"tick_id": "t-b", "schedule_id": "s", "recorded_at": 5, "sequence": 1},
        {"tick_id": "t-old", "schedule_id": "s", "recorded_at": 1},
    ]
    assert [row["tick_id"] for row in au.ticks_for("s", ticks)] == ["t-old", "t-a", "t-b", "t-c"]


def test_gardening_text_mutations_respect_headings_links_and_scripts() -> None:
    """D2-29: whole-line headings, encoded links, same-name files elsewhere, Unicode words."""
    from assay_wiki.domain.gardening import link_present, title_words, with_link

    heading = "## Related"
    text = "# A" + NL + NL + "## Related reading" + NL + "- [x](x.md)" + NL
    out = with_link(text, "wiki/topics/a.md", "wiki/topics/b.md", heading)
    assert out.index("## Related reading") < out.index("## Related" + NL)
    assert "## Related reading" + NL in out and "[b](b.md)" in out
    crlf = ("# A" + NL + NL + "Body." + NL).replace(NL, "\r\n")
    assert "\r\n" in with_link(crlf, "wiki/a.md", "wiki/b.md", heading)
    assert "\n" not in with_link(crlf, "wiki/a.md", "wiki/b.md", heading).replace("\r\n", "")
    spaced = with_link("# A" + NL, "wiki/a.md", "wiki/my note.md", heading)
    assert "(my%20note.md)" in spaced
    assert link_present(spaced, "wiki/a.md", "wiki/my note.md")
    other = "[i](index.md)"
    assert not link_present(other, "wiki/topics/a.md", "wiki/other/index.md")
    assert link_present(other, "wiki/other/a.md", "wiki/other/index.md")
    assert {"häuschen", "příhoda"} <= title_words("Häuschen und Příhoda", 3)


def test_an_unapproved_change_does_not_even_get_a_plan(vault: Path) -> None:
    """D2-32 / L-4: no human approve means refused (20) before any plan is stored."""
    from tests.test_learning import TEXT, learn, learning_chassis, reviewed

    with learning_chassis(vault) as instance:
        pair = reviewed(instance, 2)
        proposed = learn(instance).propose(TEXT, pair, actor="alex")
        result = learn(instance).activate(proposed.change_id)
        assert result.kind == "refused" and result.codes == ("LEARN_UNDECIDED",), result.codes
        assert not (learn(instance).folder().parent / "plans").exists() or not list(
            (learn(instance).folder().parent / "plans").glob("*.json")
        )


def test_empty_language_state_and_unknown_learning_change_have_their_own_codes(
    vault: Path,
) -> None:
    """D2-32: nothing-to-show is not "same language"; an unknown change is not an invalid one."""
    from tests.test_language import language, language_chassis
    from tests.test_learning import learn, learning_chassis

    with learning_chassis(vault) as instance:
        unknown = learn(instance).reject("lg-" + "0" * 16)
        assert unknown.codes == ("LEARN_CHANGE_UNKNOWN",)
    with language_chassis(vault) as instance:
        status = language(instance).status()
        assert status["kind"] == "empty"
        assert tuple(status["codes"]) == ("LANG_NOTHING_TO_SHOW",)


def test_a_second_report_waits_for_the_first(vault: Path) -> None:
    """D2-27: two reports at once cannot both pass the daily bound."""
    from assay_wiki.domain.fsio import exclusive_lock
    from tests.conftest import module_of
    from tests.test_automation import auto, automation_chassis

    with automation_chassis(vault) as instance:
        auto(instance).declare("daily", cadence="interval", interval_seconds=600)
        layout = module_of(instance, "vault").layout()
        assert layout is not None
        with exclusive_lock(layout.root / layout.disposable_dir / "locks" / "automation.lock"):
            busy = auto(instance).report("daily", run_id="r1", exit_code=0)
        assert busy.kind == "refused" and busy.data["detail"] == "busy"
        assert auto(instance).report("daily", run_id="r1", exit_code=0).kind == "recorded"
