"""M12b: automation — host-managed schedules, band-driven triggers, durable run evidence."""

from __future__ import annotations

import contextlib
import hashlib
import json
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

from kdx_core import Chassis, ChassisOptions

from assay_wiki.domain.automation import (
    TriggerSpec,
    automation_rules,
    schedule_folder_for,
    tick_folder_for,
)
from assay_wiki.modules.automation.module import (
    _automation_declare_command,
    _automation_due_command,
    _automation_next_command,
    _automation_report_command,
    _automation_retire_command,
    _automation_schedules_command,
    _automation_status_command,
)
from tests.conftest import REPO_ROOT, module_of, request_for, with_suppressed_errors

NL = chr(10)


@contextlib.contextmanager
def automation_chassis(vault: Path) -> Iterator[Any]:
    """Boot the chassis with the dormant automation layer awake."""
    instance = Chassis.create(
        ChassisOptions(
            home=REPO_ROOT,
            instance_lock=False,
            install_signals=False,
            cli_overrides={
                "core.ipc.enabled": False,
                "core.log.file_enabled": False,
                "core.log.level": "CRITICAL",
                "modules.vault.root": str(vault),
                "modules.automation.enabled": True,
            },
        )
    )
    instance.ensure_initialized()
    try:
        yield instance
    finally:
        with_suppressed_errors(lambda: instance.shutdown())


@contextlib.contextmanager
def automation_runtime(vault: Path) -> Iterator[Any]:
    """Boot and start the chassis, so the chassis clock is available."""
    instance = Chassis.create(
        ChassisOptions(
            home=REPO_ROOT,
            instance_lock=False,
            install_signals=False,
            cli_overrides={
                "core.ipc.enabled": False,
                "core.log.file_enabled": False,
                "core.log.level": "CRITICAL",
                "modules.vault.root": str(vault),
                "modules.automation.enabled": True,
            },
        )
    )
    instance.ensure_initialized()
    instance.start()
    try:
        yield instance
    finally:
        with_suppressed_errors(lambda: instance.shutdown())


def auto(chassis: Any) -> Any:
    return module_of(chassis, "automation")


def note(vault: Path, rel: str, title: str, text: str) -> Path:
    """Write one knowledge note."""
    path = vault / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# " + title + NL + NL + text + NL, encoding="utf-8")
    return path


def schedules(vault: Path) -> list[dict[str, Any]]:
    """The durable schedule ledger."""
    rules = automation_rules(REPO_ROOT / "contracts")
    assert rules is not None
    folder = schedule_folder_for(vault, rules)
    if not folder.is_dir():
        return []
    return [
        json.loads(path.read_text(encoding="utf-8")) for path in sorted(folder.glob("sc-*.json"))
    ]


def ticks(vault: Path) -> list[dict[str, Any]]:
    """The durable run-evidence ledger."""
    rules = automation_rules(REPO_ROOT / "contracts")
    assert rules is not None
    folder = tick_folder_for(vault, rules)
    if not folder.is_dir():
        return []
    return [
        json.loads(path.read_text(encoding="utf-8")) for path in sorted(folder.glob("tk-*.json"))
    ]


def wiki_fingerprint(vault: Path) -> str:
    """The bytes of the knowledge layer, so a scheduled task cannot move them."""
    digest = hashlib.sha256()
    for path in sorted((vault / "wiki").rglob("*.md")):
        digest.update(path.relative_to(vault).as_posix().encode("utf-8"))
        digest.update(path.read_bytes())
    return digest.hexdigest()


def test_declaring_a_schedule_is_durable_and_idempotent(vault: Path) -> None:
    with automation_chassis(vault) as instance:
        first = auto(instance).declare("daily", cadence="interval", interval_seconds=600)
        assert first.kind == "declared"
        assert first.codes == ("AUTO_DECLARED",)
        assert first.schedule_id == schedules(vault)[0]["schedule_id"]
        again = auto(instance).declare("daily", cadence="interval", interval_seconds=600)
        assert again.kind == "replayed"
        assert again.codes == ("AUTO_REPLAYED",)
        assert len(schedules(vault)) == 1
        clash = auto(instance).declare("daily", cadence="interval", interval_seconds=900)
        assert clash.kind == "refused"
        assert clash.codes == ("AUTO_NAME_TAKEN",)
        assert len(schedules(vault)) == 1
        assert (
            _automation_declare_command(
                request_for(instance, name="weekly", cadence="manual", as_json=True)
            )
            == 0
        )
        assert len(schedules(vault)) == 2


def test_bad_inputs_refuse_with_their_own_code(vault: Path) -> None:
    with automation_chassis(vault) as instance:
        assert auto(instance).declare(
            "Bad Name", cadence="interval", interval_seconds=60
        ).codes == ("AUTO_NAME_INVALID",)
        assert auto(instance).declare("ok", cadence="hourly").codes == ("AUTO_CADENCE_INVALID",)
        assert auto(instance).declare("ok", cadence="interval", interval_seconds=0).codes == (
            "AUTO_INTERVAL_REQUIRED",
        )
        assert auto(instance).declare("ok", cadence="manual", task="forge").codes == (
            "AUTO_TASK_UNDECLARED",
        )
        assert auto(instance).declare("ok", cadence="manual", stop_on=(7,)).codes == (
            "AUTO_BAND_UNKNOWN",
        )
        assert schedules(vault) == []
        assert (
            _automation_declare_command(
                request_for(instance, name="ok", cadence="hourly", as_json=True)
            )
            == 20
        )


def test_the_next_action_is_answered_only_for_published_bands(vault: Path) -> None:
    with automation_chassis(vault) as instance:
        answer = auto(instance).next_action(11)
        assert answer.kind == "ok"
        assert answer.data["band"] == "WORK_REQUIRED"
        assert answer.data["commands"] == ["kdx assign", "kdx propose --file FILE"]
        assert auto(instance).next_action(7).codes == ("AUTO_BAND_UNKNOWN",)
        assert _automation_next_command(request_for(instance, exit_code=12, as_json=True)) == 0
        assert _automation_next_command(request_for(instance, exit_code=7, as_json=True)) == 20


def test_due_is_deterministic_from_the_recorded_runs(vault: Path) -> None:
    with automation_chassis(vault) as instance:
        assert auto(instance).due().kind == "empty"
        auto(instance).declare("daily", cadence="interval", interval_seconds=600)
        auto(instance).declare("byhand", cadence="manual")
        first = auto(instance).due()
        assert first.kind == "due"
        assert [row["name"] for row in first.data["due"]] == ["daily"]
        assert first.data["due"][0]["commands"] == ["kdx preflight"]
        reported = auto(instance).report("daily", run_id="r1", exit_code=10)
        assert reported.kind == "recorded"
        assert auto(instance).due().kind == "none"
        auto(instance).declare("onchange", cadence="on_change")
        assert auto(instance).due(verdict="no_work").data["due"] == []
        due = auto(instance).due(verdict="work_required")
        assert [row["name"] for row in due.data["due"]] == ["onchange"]
        assert _automation_due_command(request_for(instance, as_json=True)) == 10


def test_due_with_no_schedule_is_nothing_due(vault: Path) -> None:
    """An empty schedule ledger answers 10 (nothing due), never a crash."""
    with automation_chassis(vault) as instance:
        assert auto(instance).due().kind == "empty"
        assert _automation_due_command(request_for(instance, as_json=True)) == 10


def test_a_blocked_verdict_holds_everything(vault: Path) -> None:
    with automation_chassis(vault) as instance:
        auto(instance).declare("daily", cadence="interval", interval_seconds=600)
        held = auto(instance).due(verdict="blocked")
        assert held.kind == "held"
        assert held.codes == ("AUTO_BLOCKED_HOLD",)
        assert held.data["due"] == []
        assert _automation_due_command(request_for(instance, verdict="blocked", as_json=True)) == 31


def test_reporting_a_run_is_durable_and_idempotent(vault: Path) -> None:
    with automation_chassis(vault) as instance:
        auto(instance).declare("daily", cadence="interval", interval_seconds=600)
        first = auto(instance).report(
            "daily",
            run_id="r1",
            exit_code=10,
            verdict="NO_WORK",
            reason_codes=("VERDICT_NO_WORK",),
        )
        assert first.kind == "recorded"
        assert first.codes == ("AUTO_RECORDED",)
        assert len(ticks(vault)) == 1
        again = auto(instance).report("daily", run_id="r1", exit_code=10)
        assert again.kind == "replayed"
        assert again.codes == ("AUTO_REPLAYED",)
        assert len(ticks(vault)) == 1
        assert ticks(vault)[0]["source"] == "host"
        assert ticks(vault)[0]["verdict"] == "NO_WORK"
        assert ticks(vault)[0]["reason_codes"] == ["VERDICT_NO_WORK"]
        assert auto(instance).report("ghost", run_id="r9", exit_code=0).codes == (
            "AUTO_SCHEDULE_UNKNOWN",
        )
        assert auto(instance).report("daily", run_id="r2", exit_code=7).codes == (
            "AUTO_BAND_UNKNOWN",
        )


def test_the_daily_bound_pauses_instead_of_continuing(vault: Path) -> None:
    with automation_chassis(vault) as instance:
        auto(instance).declare("daily", cadence="interval", interval_seconds=1, max_runs_per_day=2)
        assert auto(instance).report("daily", run_id="r1", exit_code=10).kind == "recorded"
        assert auto(instance).report("daily", run_id="r2", exit_code=10).kind == "recorded"
        third = auto(instance).report("daily", run_id="r3", exit_code=10)
        assert third.kind == "paused"
        assert third.codes == ("AUTO_LIMIT_EXCEEDED",)
        assert schedules(vault)[0]["state"] == "paused"
        assert len(ticks(vault)) == 2
        fourth = auto(instance).report("daily", run_id="r4", exit_code=10)
        assert fourth.kind == "refused"
        assert fourth.codes == ("AUTO_PAUSED",)
        assert auto(instance).due().kind == "none"
        warnings = [
            check.name
            for check in auto(instance).diagnostics()
            if check.severity.value == "warning"
        ]
        assert warnings == ["automation-paused"]
        assert (
            _automation_report_command(
                request_for(instance, name="daily", run_id="r5", exit_code=10, as_json=True)
            )
            == 20
        )


def test_retiring_keeps_the_record_and_stops_the_work(vault: Path) -> None:
    with automation_chassis(vault) as instance:
        auto(instance).declare("daily", cadence="interval", interval_seconds=600)
        retired = auto(instance).retire("daily")
        assert retired.kind == "retired"
        assert retired.codes == ("AUTO_RETIRED",)
        assert len(schedules(vault)) == 1
        assert schedules(vault)[0]["state"] == "retired"
        assert auto(instance).due().kind == "empty"
        assert auto(instance).report("daily", run_id="r1", exit_code=0).codes == (
            "AUTO_SCHEDULE_UNKNOWN",
        )
        assert auto(instance).retire("daily").kind == "replayed"
        assert _automation_retire_command(request_for(instance, name="ghost", as_json=True)) == 20


def test_a_dormant_automation_layer_does_zero_work(chassis: Any, vault: Path) -> None:
    assert chassis.registry.get("automation") is None
    assert "automation" not in chassis.registry.names()
    chassis.start()
    assert chassis.run_once() == 0
    assert not (vault / "data/automation").exists()
    assert "automation:" not in json.dumps(chassis.context.scheduler.stats(), default=str)


def test_an_interval_schedule_registers_a_chassis_task(vault: Path) -> None:
    note(vault, "wiki/topics/alpha.md", "Alpha", "Steady body.")
    before = wiki_fingerprint(vault)
    with automation_runtime(vault) as instance:
        auto(instance).declare("daily", cadence="interval", interval_seconds=600, task="preflight")
        stats = json.dumps(instance.context.scheduler.stats(), default=str)
        assert "automation_daily" in stats
        instance.context.scheduler.run_task("automation_daily")
        rows = ticks(vault)
        assert len(rows) == 1
        assert rows[0]["source"] == "chassis"
        assert rows[0]["schedule_id"] == schedules(vault)[0]["schedule_id"]
        assert rows[0]["exit_code"] in (0, 10, 11, 12)
        assert auto(instance).health()["tasks"] == 1
    assert wiki_fingerprint(vault) == before


def test_a_broken_record_is_a_contract_failure(vault: Path) -> None:
    with automation_chassis(vault) as instance:
        auto(instance).declare("daily", cadence="interval", interval_seconds=600)
        path = next(iter(sorted((vault / "data/automation/schedules").glob("sc-*.json"))))
        payload = json.loads(path.read_text(encoding="utf-8"))
        del payload["cadence"]
        path.write_text(json.dumps(payload), encoding="utf-8")
        assert auto(instance).broken() == (path.name,)
        assert auto(instance).status()["kind"] == "refused"
        assert _automation_schedules_command(request_for(instance, as_json=True)) == 20
        errors = [
            check for check in auto(instance).diagnostics() if check.severity.value == "error"
        ]
        assert [check.name for check in errors] == ["automation-records"]


def test_a_trigger_naming_an_unpublished_band_is_a_contract_failure(vault: Path) -> None:
    with automation_chassis(vault) as instance:
        rules = auto(instance).rules()
        assert rules is not None
        auto(instance).set_rules(
            replace(rules, triggers=(*rules.triggers, TriggerSpec(7, "MYSTERY", "stop", ())))
        )
        assert auto(instance).next_action(11).codes == ("AUTO_BAND_UNKNOWN",)
        errors = [
            check for check in auto(instance).diagnostics() if check.severity.value == "error"
        ]
        assert [check.name for check in errors] == ["automation-triggers"]


def test_status_reports_the_automation_posture(vault: Path) -> None:
    with automation_chassis(vault) as instance:
        empty = auto(instance).status()
        assert empty["kind"] == "empty"
        assert empty["codes"] == ("AUTO_EMPTY",)
        assert _automation_status_command(request_for(instance, as_json=True)) == 10
        auto(instance).declare("daily", cadence="interval", interval_seconds=600)
        auto(instance).report("daily", run_id="r1", exit_code=10)
        status = auto(instance).status()
        assert status["kind"] == "ok"
        assert status["codes"] == ("AUTO_READY",)
        assert status["data"]["schedules"] == 1
        assert status["data"]["runs_today"] == 1
        assert status["data"]["triggers"] == 12
        assert status["data"]["tasks"] == ["index", "preflight", "sweep"]
        assert _automation_status_command(request_for(instance, as_json=True)) == 0
        assert auto(instance).health()["schedules"] == 1
        assert _automation_schedules_command(request_for(instance, as_json=True)) == 0
