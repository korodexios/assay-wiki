"""Phase 6 of REMEDIATION_PLAN.md: the optional layers (AUDIT.md D2-xx)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tests.conftest import module_of
from tests.test_research import captured, envelope, research, research_chassis

NL = chr(10)


def test_an_anchor_is_checked_against_the_captured_bytes_not_the_edited_file(vault: Path) -> None:
    """D2-03: a sentence added to a source after capture is not evidence."""
    with research_chassis(vault) as instance:
        row = captured(vault, instance)
        path = vault / "raw" / row["locator"]
        path.write_text(
            path.read_text(encoding="utf-8") + NL + "A sentence added afterwards." + NL,
            encoding="utf-8",
        )
        forged = envelope(
            row,
            claims=[
                {
                    "text": "Added later.",
                    "anchors": [
                        {"source_id": row["source_id"], "excerpt": "A sentence added afterwards"}
                    ],
                }
            ],
        )
        result = research(instance).intake(forged, actor="alex")
        assert result.kind == "refused", result.codes


def test_a_source_row_must_match_the_ledger(vault: Path) -> None:
    """D2-13: a made-up locator or hash is refused, not recorded."""
    with research_chassis(vault) as instance:
        row = captured(vault, instance)
        lying = dict(row, locator="other.md", hash="0" * 64)
        result = research(instance).intake(envelope(lying), actor="alex")
        assert result.kind == "refused", result.codes


def test_a_generated_report_is_not_an_original(vault: Path) -> None:
    """D2-14: the body of an earlier package (origin ai) cannot anchor a later one."""
    with research_chassis(vault) as instance:
        row = captured(vault, instance)
        first = research(instance).intake(envelope(row), actor="alex")
        assert first.kind == "intaked"
        report = next(
            r for r in instance.registry.get("identity").module.records() if str(r.origin) == "ai"
        )
        cite = {
            "source_id": str(report.source_id),
            "locator": str(report.locator),
            "hash": str(report.file_hash),
        }
        second = envelope(
            cite,
            body="# Second" + NL + NL + "Built on the first report." + NL,
            claims=[
                {
                    "text": "Echo.",
                    "anchors": [
                        {
                            "source_id": str(report.source_id),
                            "excerpt": "The core is read-only and centrally maintained",
                        }
                    ],
                }
            ],
        )
        assert research(instance).intake(second, actor="alex").kind == "refused"


def test_the_capture_folder_cannot_point_into_the_wiki() -> None:
    """D2-20: generated report bodies are captured under raw/, whatever the config says."""
    from assay_wiki.domain.research import safe_capture_folder

    for bad in ("wiki/topics", "/abs/elsewhere", "../escape", "C:/x", "."):
        assert safe_capture_folder(bad) == "raw/research", bad
    assert safe_capture_folder("raw/reports/") == "raw/reports"


def test_an_exhausted_schedule_does_not_run_its_task(vault: Path, monkeypatch: Any) -> None:
    """D2-11: a paused or spent schedule must not run its task and only then refuse to record."""
    from tests.test_automation import auto, automation_chassis

    with automation_chassis(vault) as instance:
        module = auto(instance)
        module.declare("daily", cadence="interval", interval_seconds=60, max_runs_per_day=1)
        module.report("daily", run_id="r1", exit_code=10)
        calls: list[str] = []
        monkeypatch.setattr(module, "_run_task", lambda name: calls.append(name))
        module._tick("daily")
        assert calls == []


def test_stop_on_holds_a_schedule_whose_last_run_hit_it(vault: Path) -> None:
    """D2-12: a run that ended in a band the schedule stops on is not due again."""
    from tests.test_automation import auto, automation_chassis

    with automation_chassis(vault) as instance:
        module = auto(instance)
        module.declare("daily", cadence="interval", interval_seconds=1, stop_on=[12])
        module.report("daily", run_id="r1", exit_code=12)
        import time

        time.sleep(1.1)
        assert module.due().kind != "due"


def test_a_paused_schedule_resumes_when_redeclared_with_a_higher_bound(vault: Path) -> None:
    """D2-10: pausing at the daily bound has a way back that does not erase anything."""
    from tests.test_automation import auto, automation_chassis, schedules, ticks

    with automation_chassis(vault) as instance:
        module = auto(instance)
        module.declare("daily", cadence="interval", interval_seconds=60, max_runs_per_day=1)
        module.report("daily", run_id="r1", exit_code=10)
        assert module.report("daily", run_id="r2", exit_code=10).kind == "paused"
        resumed = module.declare(
            "daily", cadence="interval", interval_seconds=60, max_runs_per_day=5
        )
        assert resumed.kind == "declared", resumed.codes
        assert schedules(vault)[0]["state"] == "active"
        assert schedules(vault)[0]["max_runs_per_day"] == 5
        assert len(ticks(vault)) == 1, "the earlier run stays on record"


def test_each_learning_change_gets_its_own_review_case(vault: Path) -> None:
    """D2-05: approving one candidate must not approve every other candidate."""
    from tests.test_learning import TEXT, learn, learning_chassis, review, reviewed

    with learning_chassis(vault) as instance:
        first = learn(instance).propose(TEXT, reviewed(instance, 2), actor="alex")
        second = learn(instance).propose(
            TEXT + " Also name the page.", reviewed(instance, 2), actor="alex"
        )
        assert first.case_id != second.case_id
        review(instance).decide(first.case_id, action="approve", actor="alex")
        preview = learn(instance).activate(second.change_id)
        result = learn(instance).activate(
            second.change_id, plan=preview.plan_id, confirmed=True, actor="alex"
        )
        assert result.kind != "activated", "the second change was never approved"


def test_a_rejected_learning_change_can_be_proposed_again(vault: Path) -> None:
    """D2-08: the diagnostic says re-propose, so re-proposing must work."""
    from tests.test_learning import TEXT, learn, learning_chassis, reviewed

    with learning_chassis(vault) as instance:
        ids = reviewed(instance, 2)
        first = learn(instance).propose(TEXT, ids, actor="alex")
        learn(instance).reject(first.change_id, actor="alex")
        again = learn(instance).propose(TEXT + " Reworded.", ids, actor="alex")
        assert again.kind == "queued", again.codes


def test_activating_an_interrupted_change_again_does_not_duplicate_guidance() -> None:
    """D2-07: a retry after a half-finished activation leaves one entry, not two."""
    from assay_wiki.domain.learning import guidance_of, with_guidance

    entry = {"text": "Cite the source id.", "source_decision": "lg-0123456789abcdef"}
    once = with_guidance({"guidance": []}, entry)
    twice = with_guidance(once, entry)
    assert len(guidance_of(twice)) == 1


def test_a_stale_garden_plan_applies_nothing(vault: Path) -> None:
    """D2-19: one moved note makes the whole plan stale before any link is written."""
    from tests.test_gardening import garden, gardening_chassis, plans, trio

    with gardening_chassis(vault) as instance:
        trio(vault)
        planned = garden(instance).plan()
        garden(instance).propose(planned.plan_id)
        for row in plans(vault)[0]["operations"]:
            module_of(instance, "review").decide(
                str(row["case_id"]), action="approve", actor="alex"
            )
        target = vault / "wiki/topics/d-core.md"
        target.write_bytes(target.read_bytes() + b"Moved." + bytes([10]))
        before = {p.name: p.read_bytes() for p in (vault / "wiki/topics").glob("*.md")}
        result = garden(instance).apply(planned.plan_id, actor="alex")
        assert result.kind == "stale", result.codes
        after = {p.name: p.read_bytes() for p in (vault / "wiki/topics").glob("*.md")}
        assert after == before


def test_an_explicit_garden_operation_keeps_the_guards(vault: Path) -> None:
    """D2-17: naming the link yourself does not switch off the protected-synthesis check."""
    from tests.test_gardening import garden, gardening_chassis, note, trio

    with gardening_chassis(vault) as instance:
        trio(vault)
        note(
            vault,
            "wiki/topics/a-core.md",
            "A core",
            "Written by a human.",
            front="  synthesis: human" + NL,
        )
        result = garden(instance).plan(
            explicit=[
                {
                    "source_note": "wiki/topics/a-core.md",
                    "target_note": "wiki/topics/b-core.md",
                    "source": "src-0123456789abcdef",
                    "why": "related",
                }
            ]
        )
        assert result.kind == "refused", result.codes


def test_a_refused_memory_import_leaves_no_orphan_file(vault: Path, monkeypatch: Any) -> None:
    """D2-22: the body is written only if the capture takes it."""
    from assay_wiki.errors import SourceViolation
    from tests.test_memory import memory, memory_chassis

    with memory_chassis(vault) as instance:
        identity = module_of(instance, "identity")

        def refuse(*args: Any, **kwargs: Any) -> Any:
            raise SourceViolation("no", code="SOURCE_UNREADABLE")

        monkeypatch.setattr(identity, "capture", refuse)
        envelope = {
            "schema_version": "1",
            "provider": "native",
            "body": "# Recalled" + NL + NL + "A remembered summary." + NL,
            "language": "en",
            "title": "Recalled",
        }
        result = memory(instance).import_export(envelope, actor="alex")
        assert result.kind == "refused", result.codes
        assert (
            not list((vault / "raw" / "memory").glob("*"))
            if (vault / "raw" / "memory").exists()
            else True
        )


def test_a_re_export_removes_notes_that_no_longer_exist(vault: Path, tmp_path: Path) -> None:
    """D2-25: the bundle mirrors the knowledge layer; a deleted note does not linger in it."""
    from tests.test_interchange import interchange, interchange_chassis, tiered

    with interchange_chassis(vault) as instance:
        tiered(chassis=instance, vault=vault)
        dest = tmp_path / "bundle"
        first = interchange(instance).export("knowledge", dest=str(dest))
        assert interchange(instance).export(
            "knowledge", dest=str(dest), plan_id=first.plan_id
        ).kind == ("written")
        exported = sorted(dest.rglob("gamma.md"))
        assert exported
        (vault / "wiki/inbox/gamma.md").unlink()
        second = interchange(instance).export("knowledge", dest=str(dest))
        interchange(instance).export("knowledge", dest=str(dest), plan_id=second.plan_id)
        assert not sorted(dest.rglob("gamma.md"))
