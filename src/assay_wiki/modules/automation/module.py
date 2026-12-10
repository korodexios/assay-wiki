"""automation: host-managed schedules, band-driven triggers, and durable run evidence.

The vault never runs a command by itself. This layer declares schedules, answers what is
due, states the next action for a published exit band, and records what the host reports it
ran. Recurring in-process work is registered with the chassis scheduler in `start()` and
released in `stop()`; a dormant layer registers nothing and does zero work. A scheduled
task may run the deterministic spine and never mutates knowledge: automation confers no
authority and bypasses no gate.
"""

from __future__ import annotations

import contextlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from korodexios_core import (
    CliArgument,
    CliCommand,
    CliRequest,
    CliSurface,
    ConfigField,
    ConfigKind,
    ConfigSchema,
    CoreContext,
    DiagnosticCheck,
    DiagnosticSeverity,
    Module,
)

from assay_wiki.contract.exitbands import OUTCOME_CODES, ExitBand
from assay_wiki.contract.validate import load_schema
from assay_wiki.domain import automation as au
from assay_wiki.domain.actors import acting_user
from assay_wiki.domain.fsio import LockHeld, exclusive_lock
from assay_wiki.domain.ids import NEVER_THERE
from assay_wiki.domain.reasons import Outcome
from assay_wiki.domain.services import (
    contract_dir_of,
    module_instance,
    reason_registry,
    vault_layout,
)
from assay_wiki.errors import CONFIG_ERRORS, RECORD_ERRORS
from assay_wiki.presentation import detail_or_plain, emit

DEFAULT_ACTOR: str = ""
DEFAULT_TASK: str = "preflight"

EMITTED_CODES: tuple[str, ...] = au.EMITTED_CODES

READ_CODES: Mapping[str, int] = {
    "ok": int(ExitBand.DONE),
    "listed": int(ExitBand.DONE),
    "empty": 10,
    "refused": int(ExitBand.VALIDATION_FAILED),
}
DECLARE_CODES: Mapping[str, int] = {
    "declared": int(ExitBand.DONE),
    "replayed": 10,
    "refused": int(ExitBand.VALIDATION_FAILED),
}
RETIRE_CODES: Mapping[str, int] = {
    "retired": int(ExitBand.DONE),
    "replayed": 10,
    "refused": int(ExitBand.VALIDATION_FAILED),
}
DUE_CODES: Mapping[str, int] = {
    "due": int(ExitBand.DONE),
    "none": 10,
    "empty": 10,
    "held": 31,
    "refused": int(ExitBand.VALIDATION_FAILED),
}
REPORT_CODES: Mapping[str, int] = {
    "recorded": int(ExitBand.DONE),
    "replayed": 10,
    "paused": 31,
    "refused": int(ExitBand.VALIDATION_FAILED),
}
TRIGGER_CODES: Mapping[str, int] = {
    "ok": int(ExitBand.DONE),
    "refused": int(ExitBand.VALIDATION_FAILED),
}


@dataclass(frozen=True, slots=True)
class AutomationResult:
    """What one automation action did, with the codes that explain it."""

    kind: str
    codes: tuple[str, ...]
    schedule_id: str = ""
    data: Mapping[str, Any] = field(default_factory=dict)


class AutomationModule(Module):
    """Schedules, triggers, and run evidence for a host that drives the vault."""

    name = "automation"
    description = (
        "Automation: host-managed schedules, exit-band triggers, and durable run evidence. "
        "The vault never runs a command by itself; a scheduled task runs the deterministic "
        "spine and mutates no knowledge."
    )
    version = "0.4.0"

    def __init__(self) -> None:
        super().__init__()
        self._context: CoreContext | None = None
        self._rules: au.AutomationRules | None = None
        self._schedule_schema: Mapping[str, Any] | None = None
        self._tick_schema: Mapping[str, Any] | None = None
        self._bands: Mapping[int, str] = {}
        self._running = False
        self._tasks: list[str] = []

    def init(self, context: CoreContext) -> None:
        super().init(context)
        self._context = context
        self._rules = None
        self._schedule_schema = None
        self._tick_schema = None
        self._bands = {}
        self._running = False
        self._tasks = []
        contract_dir = contract_dir_of(context)
        if contract_dir is not None:
            self._rules = au.automation_rules(contract_dir)
            self._bands = au.band_names(contract_dir)
            self._schedule_schema = load_schema(contract_dir, au.SCHEDULE_SCHEMA)
            self._tick_schema = load_schema(contract_dir, au.TICK_SCHEMA)

    def on_config_reload(self, context: CoreContext) -> None:
        self.init(context)

    def config_schema(self) -> ConfigSchema:
        """The one switch this module reads; every bound lives in the contract."""
        return ConfigSchema(
            module=self.name,
            fields=(
                ConfigField(
                    "max_runs_per_day",
                    ConfigKind.INT,
                    0,
                    description="an extra cap on reported runs per day; 0 defers to the contract",
                ),
            ),
        )

    # ------------------------------------------------------------------ lifecycle

    def start(self) -> None:
        """Register one chassis task per active interval schedule."""
        super().start()
        self._running = True
        for schedule in self._schedules():
            if str(schedule["state"]) != au.STATE_ACTIVE:
                continue
            if str(schedule["cadence"]) != au.CADENCE_INTERVAL:
                continue
            self._register(str(schedule["name"]), int(schedule["interval_seconds"]))

    def stop(self) -> None:
        """Release every task this module registered."""
        rules = self._rules
        if rules is not None:
            for name in list(self._tasks):
                with contextlib.suppress(*RECORD_ERRORS):
                    self.scheduler.unschedule(name)
        self._tasks = []
        self._running = False
        super().stop()

    def _register(self, schedule_name: str, interval_seconds: int) -> None:
        """Ask the chassis clock for one recurring in-process task."""
        rules = self._rules
        if rules is None or interval_seconds <= 0:
            return
        task = rules.task_prefix + schedule_name
        if task in self._tasks:
            return
        try:
            self.scheduler.schedule(
                float(interval_seconds),
                lambda: self._tick(schedule_name),
                name=task,
                module=self.name,
            )
        except RECORD_ERRORS:
            return
        self._tasks.append(task)

    def _tick(self, schedule_name: str) -> None:
        """Run the declared task in-process and record the run as chassis evidence."""
        if not self._may_run(schedule_name):
            return
        outcome = self._run_task(schedule_name)
        if outcome is None:
            return
        exit_code, verdict, codes = outcome
        self.report(
            schedule_name,
            run_id="chassis-" + str(int(au.clock() * 1000)),
            exit_code=exit_code,
            verdict=verdict,
            changed=False,
            source=au.SOURCE_CHASSIS,
            reason_codes=codes,
        )

    def _may_run(self, schedule_name: str) -> bool:
        """A paused or spent schedule does not run its task at all."""
        schedule = self._schedule(schedule_name)
        if schedule is None or str(schedule.get("state", "")) != au.STATE_ACTIVE:
            return False
        day = au.utc_day(au.clock())
        runs = au.runs_on_day(str(schedule["schedule_id"]), list(self._ticks()), day)
        return runs < int(schedule["max_runs_per_day"])

    def _run_task(self, schedule_name: str) -> tuple[int, str, tuple[str, ...]] | None:
        """Run the spine task a schedule names; nothing here mutates knowledge."""
        schedule = self._schedule(schedule_name)
        if schedule is None:
            return None
        task = str(schedule["task"])
        if task == "preflight":
            preflight = module_instance(self._context, "preflight")
            if preflight is None:
                return int(ExitBand.ENVIRONMENT), "", ("AUTO_HELD",)
            verdict = preflight.verdict()
            return int(verdict.band), str(verdict.state), ("AUTO_RECORDED",)
        if task == "sweep":
            sweep = module_instance(self._context, "sweep")
            if sweep is None:
                return int(ExitBand.ENVIRONMENT), "", ("AUTO_HELD",)
            result = sweep.sweep()
            band = int(getattr(result, "band", int(ExitBand.DONE)))
            return band, "swept", ("AUTO_RECORDED",)
        projections = module_instance(self._context, "projections")
        if projections is None:
            return int(ExitBand.ENVIRONMENT), "", ("AUTO_HELD",)
        projections.rebuild()
        return int(ExitBand.DONE), "rebuilt", ("AUTO_RECORDED",)

    # ------------------------------------------------------------------ reading

    def rules(self) -> au.AutomationRules | None:
        """The pinned automation contract."""
        return self._rules

    def set_rules(self, rules: au.AutomationRules | None) -> None:
        """Swap the contract view, so a published bound can be exercised in tests."""
        self._rules = rules

    def folder(self) -> Path:
        """The durable schedule ledger."""
        layout = vault_layout(self._context)
        rules = self._rules
        if layout is None or rules is None:
            return Path(NEVER_THERE)
        return au.schedule_folder_for(layout.root, rules)

    def broken(self) -> tuple[str, ...]:
        """Schedule or run records that broke their pinned schema."""
        if self._rules is None or self._schedule_schema is None or self._tick_schema is None:
            return ()
        layout = vault_layout(self._context)
        if layout is None:
            return ()
        _found, bad = au.read_schedules(
            au.schedule_folder_for(layout.root, self._rules), self._schedule_schema
        )
        _runs, bad_runs = au.read_ticks(
            au.tick_folder_for(layout.root, self._rules), self._tick_schema
        )
        return bad + bad_runs

    def status(self) -> Mapping[str, Any]:
        """The automation posture: schedules, runs today, and what is due."""
        rules = self._rules
        if rules is None:
            return {"kind": "refused", "codes": ("CONTRACT_MISSING",), "data": {}}
        if self.broken():
            return {"kind": "refused", "codes": ("AUTO_RECORD_INVALID",), "data": {}}
        schedules = list(self._schedules())
        live = [item for item in schedules if str(item["state"]) != au.STATE_RETIRED]
        if not live:
            return {
                "kind": "empty",
                "codes": ("AUTO_EMPTY",),
                "data": {
                    "schedules": 0,
                    "tasks": sorted(task.name for task in rules.tasks),
                    "triggers": len(rules.triggers),
                },
            }
        runs = list(self._ticks())
        day = au.utc_day(au.clock())
        due = self._due_rows(live, runs)
        return {
            "kind": "ok",
            "codes": ("AUTO_READY",),
            "data": {
                "schedules": len(live),
                "retired": len(schedules) - len(live),
                "active": len([item for item in live if str(item["state"]) == au.STATE_ACTIVE]),
                "paused": len([item for item in live if str(item["state"]) == au.STATE_PAUSED]),
                "runs": len(runs),
                "runs_today": len(
                    [item for item in runs if au.utc_day(float(item["recorded_at"])) == day]
                ),
                "due_now": len(due),
                "tasks": sorted(task.name for task in rules.tasks),
                "cadences": list(rules.cadences),
                "triggers": len(rules.triggers),
            },
        }

    def schedules(self) -> Mapping[str, Any]:
        """The durable schedule ledger."""
        if self.broken():
            return {
                "kind": "refused",
                "codes": ("AUTO_RECORD_INVALID",),
                "data": {"broken": list(self.broken())},
            }
        rows = [dict(item) for item in self._schedules()]
        if not rows:
            return {"kind": "empty", "codes": ("AUTO_EMPTY",), "data": {"schedules": []}}
        return {
            "kind": "listed",
            "codes": ("AUTO_READY",),
            "data": {
                "schedules": [
                    {
                        "schedule_id": str(item["schedule_id"]),
                        "name": str(item["name"]),
                        "cadence": str(item["cadence"]),
                        "interval_seconds": int(item["interval_seconds"]),
                        "task": str(item["task"]),
                        "state": str(item["state"]),
                        "max_runs_per_day": int(item["max_runs_per_day"]),
                        "commands": list(item["commands"]),
                    }
                    for item in rows
                ],
                "total": len(rows),
            },
        }

    def ticks(self, limit: int = 20) -> Mapping[str, Any]:
        """The most recent recorded runs, newest first."""
        if self.broken():
            return {
                "kind": "refused",
                "codes": ("AUTO_RECORD_INVALID",),
                "data": {"broken": list(self.broken())},
            }
        runs = sorted(self._ticks(), key=lambda item: -int(item["recorded_at"]))[: max(1, limit)]
        if not runs:
            return {"kind": "empty", "codes": ("AUTO_EMPTY",), "data": {"runs": []}}
        return {
            "kind": "listed",
            "codes": ("AUTO_READY",),
            "data": {
                "runs": [
                    {
                        "tick_id": str(item["tick_id"]),
                        "schedule_id": str(item["schedule_id"]),
                        "run_id": str(item["run_id"]),
                        "source": str(item["source"]),
                        "exit_code": int(item["exit_code"]),
                        "verdict": str(item["verdict"]),
                        "changed": bool(item["changed"]),
                        "recorded_at": int(item["recorded_at"]),
                    }
                    for item in runs
                ],
                "total": len(runs),
            },
        }

    # ------------------------------------------------------------------ actions

    def declare(
        self,
        name: str,
        *,
        cadence: str,
        interval_seconds: int = 0,
        task: str = DEFAULT_TASK,
        max_runs_per_day: int = 0,
        stop_on: Sequence[int] = (),
        commands: Sequence[str] | None = None,
        actor: str = DEFAULT_ACTOR,
    ) -> AutomationResult:
        """Declare one schedule, idempotently; a different shape is a refusal."""
        rules = self._rules
        if rules is None or self._schedule_schema is None:
            return AutomationResult("refused", ("CONTRACT_MISSING",), data={"name": name})
        if self.broken():
            return AutomationResult("refused", ("AUTO_RECORD_INVALID",), data={"name": name})
        problem = au.name_problem(name)
        if problem:
            return AutomationResult("refused", ("AUTO_NAME_INVALID",), data={"detail": problem})
        if cadence not in rules.cadences:
            return AutomationResult(
                "refused",
                ("AUTO_CADENCE_INVALID",),
                data={"cadence": cadence, "cadences": list(rules.cadences)},
            )
        if cadence == au.CADENCE_INTERVAL and interval_seconds <= 0:
            return AutomationResult(
                "refused", ("AUTO_INTERVAL_REQUIRED",), data={"cadence": cadence}
            )
        spec = au.task_for(rules, task)
        if spec is None:
            return AutomationResult(
                "refused",
                ("AUTO_TASK_UNDECLARED",),
                data={"task": task, "tasks": sorted(item.name for item in rules.tasks)},
            )
        bands = self._bands
        for code in stop_on:
            if int(code) not in bands:
                return AutomationResult(
                    "refused", ("AUTO_BAND_UNKNOWN",), data={"exit_code": int(code)}
                )
        ladder = list(commands) if commands is not None else list(spec.commands)
        schedule_id = au.schedule_id_for(name, rules)
        existing = self._schedule(name)
        shape = (cadence, int(interval_seconds), task, list(ladder), [int(c) for c in stop_on])
        if existing is not None and str(existing["state"]) != au.STATE_RETIRED:
            same = (
                str(existing["cadence"]),
                int(existing["interval_seconds"]),
                str(existing["task"]),
                list(existing["commands"]),
                [int(code) for code in list(existing["stop_on"])],
            )
            if same == shape and str(existing["state"]) == au.STATE_PAUSED and max_runs_per_day > 0:
                day = au.utc_day(au.clock())
                used = au.runs_on_day(schedule_id, list(self._ticks()), day)
                wanted = min(max_runs_per_day, self._cap())
                if wanted > used:
                    resumed = dict(existing)
                    resumed["state"] = au.STATE_ACTIVE
                    resumed["max_runs_per_day"] = int(wanted)
                    try:
                        au.save_schedule(self.folder(), resumed, self._schedule_schema)
                    except OSError:
                        return AutomationResult(
                            "refused", ("AUTO_RECORD_INVALID",), data={"name": name}
                        )
                    return AutomationResult(
                        "declared",
                        ("AUTO_DECLARED",),
                        schedule_id=schedule_id,
                        data={"name": name, "state": au.STATE_ACTIVE, "max_runs_per_day": wanted},
                    )
            if same == shape:
                return AutomationResult(
                    "replayed",
                    ("AUTO_REPLAYED",),
                    schedule_id=schedule_id,
                    data={"name": name, "state": str(existing["state"])},
                )
            return AutomationResult(
                "refused",
                ("AUTO_NAME_TAKEN",),
                schedule_id=schedule_id,
                data={"name": name, "detail": "retire it first, or choose another name"},
            )
        bound = max_runs_per_day if max_runs_per_day > 0 else rules.default_max_runs_per_day
        with contextlib.suppress(*RECORD_ERRORS):
            bound = min(bound, self._cap())
        record = {
            "schema_version": "1",
            "schedule_id": schedule_id,
            "name": name,
            "cadence": cadence,
            "interval_seconds": int(interval_seconds),
            "task": task,
            "commands": ladder,
            "max_runs_per_day": int(bound),
            "stop_on": [int(code) for code in stop_on],
            "state": au.STATE_ACTIVE,
            "actor": actor_of(actor),
            "declared_at": int(au.clock()),
            "stamps": _stamps(),
        }
        try:
            au.save_schedule(self.folder(), record, self._schedule_schema)
        except RECORD_ERRORS:
            return AutomationResult("refused", ("AUTO_RECORD_INVALID",), data={"name": name})
        if cadence == au.CADENCE_INTERVAL and self._running:
            self._register(name, int(interval_seconds))
        return AutomationResult(
            "declared",
            ("AUTO_DECLARED",),
            schedule_id=schedule_id,
            data={
                "name": name,
                "cadence": cadence,
                "task": task,
                "commands": ladder,
                "max_runs_per_day": int(bound),
                "state": au.STATE_ACTIVE,
            },
        )

    def retire(self, name: str, *, actor: str = DEFAULT_ACTOR) -> AutomationResult:
        """Retire one schedule; the record stays on disk forever."""
        rules = self._rules
        if rules is None or self._schedule_schema is None:
            return AutomationResult("refused", ("CONTRACT_MISSING",), data={"name": name})
        if self.broken():
            return AutomationResult("refused", ("AUTO_RECORD_INVALID",), data={"name": name})
        schedule = self._schedule(name)
        if schedule is None:
            return AutomationResult("refused", ("AUTO_SCHEDULE_UNKNOWN",), data={"name": name})
        if str(schedule["state"]) == au.STATE_RETIRED:
            return AutomationResult(
                "replayed",
                ("AUTO_REPLAYED",),
                schedule_id=str(schedule["schedule_id"]),
                data={"name": str(schedule["name"])},
            )
        retired = dict(schedule)
        retired["state"] = au.STATE_RETIRED
        retired["actor"] = actor_of(actor)
        try:
            au.save_schedule(self.folder(), retired, self._schedule_schema)
        except RECORD_ERRORS:
            return AutomationResult("refused", ("AUTO_RECORD_INVALID",), data={"name": name})
        task = rules.task_prefix + str(schedule["name"])
        if task in self._tasks:
            with contextlib.suppress(*RECORD_ERRORS):
                self.scheduler.unschedule(task)
            self._tasks = [item for item in self._tasks if item != task]
        return AutomationResult(
            "retired",
            ("AUTO_RETIRED",),
            schedule_id=str(schedule["schedule_id"]),
            data={"name": str(schedule["name"]), "state": au.STATE_RETIRED},
        )

    def due(self, *, verdict: str = "", now: float | None = None) -> AutomationResult:
        """Which schedules are due now, given the current verdict and recorded runs."""
        rules = self._rules
        if rules is None or self._schedule_schema is None:
            return AutomationResult("refused", ("CONTRACT_MISSING",), data={})
        if self.broken():
            return AutomationResult("refused", ("AUTO_RECORD_INVALID",), data={})
        state = verdict or self._verdict()
        if state == au.VERDICT_BLOCKED:
            return AutomationResult(
                "held",
                ("AUTO_BLOCKED_HOLD",),
                data={"verdict": state, "due": [], "detail": "blocked beats proceed"},
            )
        live = [
            item
            for item in self._schedules()
            if str(item["state"]) != au.STATE_RETIRED
        ]
        if not live:
            return AutomationResult("empty", ("AUTO_EMPTY",), data={"verdict": state, "due": []})
        moment = au.clock() if now is None else float(now)
        runs = list(self._ticks())
        rows = self._due_rows(live, runs, moment=moment, verdict=state)
        if not rows:
            return AutomationResult(
                "none",
                ("AUTO_NOT_DUE",),
                data={"verdict": state, "due": [], "watching": len(live)},
            )
        return AutomationResult(
            "due",
            ("AUTO_DUE",),
            data={"verdict": state, "due": list(rows), "watching": len(live)},
        )

    def report(
        self,
        name: str,
        *,
        run_id: str,
        exit_code: int,
        verdict: str = "",
        changed: bool = False,
        source: str = au.SOURCE_HOST,
        reason_codes: Sequence[str] = (),
    ) -> AutomationResult:
        """Record one run the host reports, idempotently, bounded by the schedule."""
        layout = vault_layout(self._context)
        if layout is None:
            return AutomationResult("refused", ("CONTRACT_MISSING",), data={"name": name})
        lock = layout.root / layout.disposable_dir / "locks" / "automation.lock"
        try:
            with exclusive_lock(lock):
                return self._report(
                    name,
                    run_id=run_id,
                    exit_code=exit_code,
                    verdict=verdict,
                    changed=changed,
                    source=source,
                    reason_codes=reason_codes,
                )
        except LockHeld:
            return AutomationResult(
                "refused", ("AUTO_RECORD_INVALID",), data={"name": name, "detail": "busy"}
            )

    def _report(
        self,
        name: str,
        *,
        run_id: str,
        exit_code: int,
        verdict: str,
        changed: bool,
        source: str,
        reason_codes: Sequence[str],
    ) -> AutomationResult:
        """The locked body of :meth:`report`."""
        rules = self._rules
        if rules is None or self._tick_schema is None or self._schedule_schema is None:
            return AutomationResult("refused", ("CONTRACT_MISSING",), data={"name": name})
        if self.broken():
            return AutomationResult("refused", ("AUTO_RECORD_INVALID",), data={"name": name})
        schedule = self._schedule(name)
        if schedule is None or str(schedule["state"]) == au.STATE_RETIRED:
            return AutomationResult("refused", ("AUTO_SCHEDULE_UNKNOWN",), data={"name": name})
        if str(schedule["state"]) == au.STATE_PAUSED:
            return AutomationResult(
                "refused",
                ("AUTO_PAUSED",),
                schedule_id=str(schedule["schedule_id"]),
                data={"name": str(schedule["name"])},
            )
        if int(exit_code) not in self._bands:
            return AutomationResult(
                "refused", ("AUTO_BAND_UNKNOWN",), data={"exit_code": int(exit_code)}
            )
        if source not in rules.sources:
            return AutomationResult(
                "refused", ("AUTO_RECORD_INVALID",), data={"source": source}
            )
        if not run_id:
            return AutomationResult("refused", ("AUTO_RECORD_INVALID",), data={"detail": "run_id"})
        schedule_id = str(schedule["schedule_id"])
        tick_id = au.tick_id_for(schedule_id, run_id, rules)
        runs = list(self._ticks())
        if any(str(item["tick_id"]) == tick_id for item in runs):
            return AutomationResult(
                "replayed",
                ("AUTO_REPLAYED",),
                schedule_id=schedule_id,
                data={"name": str(schedule["name"]), "run_id": run_id},
            )
        day = au.utc_day(au.clock())
        bound = int(schedule["max_runs_per_day"])
        if au.runs_on_day(schedule_id, runs, day) >= bound:
            paused = dict(schedule)
            paused["state"] = au.STATE_PAUSED
            try:
                au.save_schedule(self.folder(), paused, self._schedule_schema)
            except RECORD_ERRORS:
                return AutomationResult("refused", ("AUTO_RECORD_INVALID",), data={"name": name})
            return AutomationResult(
                "paused",
                ("AUTO_LIMIT_EXCEEDED",),
                schedule_id=schedule_id,
                data={
                    "name": str(schedule["name"]),
                    "bound": "runs_per_day",
                    "limit": bound,
                    "day": day,
                },
            )
        record = {
            "schema_version": "1",
            "tick_id": tick_id,
            "schedule_id": schedule_id,
            "run_id": run_id,
            "source": source,
            "exit_code": int(exit_code),
            "verdict": verdict,
            "changed": bool(changed),
            "reason_codes": [str(item) for item in reason_codes],
            "recorded_at": int(au.clock()),
            "sequence": len(runs),
            "stamps": _stamps(),
        }
        try:
            au.save_tick(au.tick_folder_for(self._root(), rules), record, self._tick_schema)
        except RECORD_ERRORS:
            return AutomationResult("refused", ("AUTO_RECORD_INVALID",), data={"name": name})
        return AutomationResult(
            "recorded",
            ("AUTO_RECORDED",),
            schedule_id=schedule_id,
            data={
                "name": str(schedule["name"]),
                "tick_id": tick_id,
                "run_id": run_id,
                "exit_code": int(exit_code),
                "band": self._bands.get(int(exit_code), ""),
                "changed": bool(changed),
                "source": source,
            },
        )

    def next_action(self, exit_code: int) -> AutomationResult:
        """What a host should do next when a run ends with a published band."""
        rules = self._rules
        if rules is None:
            return AutomationResult("refused", ("CONTRACT_MISSING",), data={})
        problems = au.trigger_problems(rules, self._bands)
        if problems:
            return AutomationResult(
                "refused", ("AUTO_BAND_UNKNOWN",), data={"problems": list(problems)[:4]}
            )
        row = au.trigger_for(rules, int(exit_code))
        if row is None:
            return AutomationResult(
                "refused", ("AUTO_BAND_UNKNOWN",), data={"exit_code": int(exit_code)}
            )
        return AutomationResult(
            "ok",
            ("AUTO_READY",),
            data={
                "exit_code": row.exit_code,
                "band": row.band,
                "next_action": row.next_action,
                "commands": list(row.commands),
            },
        )

    # ------------------------------------------------------------------ internals

    def _cap(self) -> int:
        """The operator cap on reported runs per day, when one is configured."""
        try:
            extra = int(self.config.get_int("max_runs_per_day", 0))
        except CONFIG_ERRORS:
            extra = 0
        return extra if extra > 0 else 10_000

    def _root(self) -> Path:
        """The vault root."""
        layout = vault_layout(self._context)
        return layout.root if layout is not None else Path(NEVER_THERE)

    def _schedules(self) -> tuple[dict[str, Any], ...]:
        """The schedules that satisfy their contract."""
        rules = self._rules
        if rules is None or self._schedule_schema is None:
            return ()
        found, _broken = au.read_schedules(
            au.schedule_folder_for(self._root(), rules), self._schedule_schema
        )
        return found

    def _ticks(self) -> tuple[dict[str, Any], ...]:
        """The recorded runs that satisfy their contract."""
        rules = self._rules
        if rules is None or self._tick_schema is None:
            return ()
        found, _broken = au.read_ticks(au.tick_folder_for(self._root(), rules), self._tick_schema)
        return found

    def _schedule(self, name: str) -> Mapping[str, Any] | None:
        """One schedule by name or id."""
        for item in self._schedules():
            if str(item["name"]) == name or str(item["schedule_id"]) == name:
                return item
        return None

    def _verdict(self) -> str:
        """The last preflight verdict this process saw, if any."""
        preflight = module_instance(self._context, "preflight")
        if preflight is None:
            return ""
        last = preflight.last_verdict()
        return "" if last is None else str(last.state)

    def _due_rows(
        self,
        live: Sequence[Mapping[str, Any]],
        runs: Sequence[Mapping[str, Any]],
        *,
        moment: float | None = None,
        verdict: str = "",
    ) -> tuple[dict[str, Any], ...]:
        """The schedules due now, with the ladder a host should run."""
        rules = self._rules
        if rules is None:
            return ()
        now = au.clock() if moment is None else float(moment)
        state = verdict or self._verdict()
        rows: list[dict[str, Any]] = []
        for schedule in live:
            last = au.latest_tick(str(schedule["schedule_id"]), runs)
            due, _code = au.due_state(schedule, last, now, rules, state)
            if not due:
                continue
            rows.append(
                {
                    "schedule_id": str(schedule["schedule_id"]),
                    "name": str(schedule["name"]),
                    "cadence": str(schedule["cadence"]),
                    "task": str(schedule["task"]),
                    "commands": list(schedule["commands"]),
                    "stop_on": [int(code) for code in list(schedule["stop_on"])],
                }
            )
        return tuple(rows)

    # ------------------------------------------------------------------ hooks

    def diagnostics(self) -> tuple[DiagnosticCheck, ...]:
        """Report broken records, a bad trigger table, pauses, and overdue schedules."""
        rules = self._rules
        if rules is None:
            return (
                DiagnosticCheck(
                    name="automation-contract",
                    message="the automation contract is unreadable",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Restore contracts/automation.json and re-pin the bundle.",
                    module=self.name,
                ),
            )
        checks: list[DiagnosticCheck] = []
        broken = self.broken()
        if broken:
            checks.append(
                DiagnosticCheck(
                    name="automation-records",
                    message="automation records break their contract: " + ", ".join(broken),
                    severity=DiagnosticSeverity.ERROR,
                    hint="Report it: the automation ledger is a contract failure.",
                    module=self.name,
                )
            )
        problems = au.trigger_problems(rules, self._bands)
        if problems:
            checks.append(
                DiagnosticCheck(
                    name="automation-triggers",
                    message="automation triggers name unpublished bands: "
                    + "; ".join(problems[:4]),
                    severity=DiagnosticSeverity.ERROR,
                    hint="Every trigger row must name a code in contracts/exit_bands.json.",
                    module=self.name,
                )
            )
        schedules = list(self._schedules())
        paused = [
            str(item["name"]) for item in schedules if str(item["state"]) == au.STATE_PAUSED
        ]
        if paused:
            checks.append(
                DiagnosticCheck(
                    name="automation-paused",
                    message="automation schedules paused on their run bound: "
                    + ", ".join(paused),
                    severity=DiagnosticSeverity.WARNING,
                    hint="Re-declare with a deliberate bound, or retire the schedule.",
                    module=self.name,
                )
            )
        overdue = au.overdue_ticks(schedules, list(self._ticks()), au.clock(), rules)
        if overdue:
            checks.append(
                DiagnosticCheck(
                    name="automation-overdue",
                    message="schedules ran nothing for several intervals: " + ", ".join(overdue),
                    severity=DiagnosticSeverity.WARNING,
                    hint="The host runs the ladder; the vault never runs it itself.",
                    module=self.name,
                )
            )
        checks.append(
            DiagnosticCheck(
                name="automation-posture",
                message=(
                    str(len([item for item in schedules if str(item["state"]) != au.STATE_RETIRED]))
                    + " schedule(s) declared; the vault never runs a command by itself"
                ),
                severity=DiagnosticSeverity.INFO,
                hint="Automation confers no authority: a scheduled run goes through Review.",
                module=self.name,
            )
        )
        return tuple(checks)

    def health(self) -> dict[str, Any]:
        """Extend the lifecycle block with what an operator needs about automation."""
        schedules = list(self._schedules())
        return {
            "schedules": len(schedules),
            "paused": len([item for item in schedules if str(item["state"]) == au.STATE_PAUSED]),
            "runs": len(self._ticks()),
            "tasks": len(self._tasks),
            "broken": len(self.broken()),
        }

    def register_cli(self, surface: CliSurface) -> None:
        """Publish kdx automation."""
        surface.add_command(
            CliCommand(
                name="automation",
                outcome_codes=OUTCOME_CODES,
                help=(
                    "Automation: host-managed schedules, exit-band triggers, and durable run "
                    "evidence. The vault never runs a command by itself."
                ),
                module_name=self.name,
                subcommands=(
                    CliCommand(
                        name="status",
                        help="Report the automation posture: schedules, runs today, what is due.",
                        module_name=self.name,
                        handler=_automation_status_command,
                        args=_json_args(),
                    ),
                    CliCommand(
                        name="schedules",
                        help="Read the durable schedule ledger.",
                        module_name=self.name,
                        handler=_automation_schedules_command,
                        args=_json_args(),
                    ),
                    CliCommand(
                        name="declare",
                        help="Declare one schedule, idempotently.",
                        module_name=self.name,
                        handler=_automation_declare_command,
                        args=_declare_args(),
                    ),
                    CliCommand(
                        name="retire",
                        help="Retire one schedule; nothing is deleted.",
                        module_name=self.name,
                        handler=_automation_retire_command,
                        args=_name_args(),
                    ),
                    CliCommand(
                        name="due",
                        help="Answer which schedules are due now.",
                        module_name=self.name,
                        handler=_automation_due_command,
                        args=_due_args(),
                    ),
                    CliCommand(
                        name="report",
                        help="Record one run the host reports it ran.",
                        module_name=self.name,
                        handler=_automation_report_command,
                        args=_report_args(),
                    ),
                    CliCommand(
                        name="next",
                        help="State the next action for a published exit band.",
                        module_name=self.name,
                        handler=_automation_next_command,
                        args=_next_args(),
                    ),
                    CliCommand(
                        name="ticks",
                        help="Read the recorded runs, newest first.",
                        module_name=self.name,
                        handler=_automation_ticks_command,
                        args=_json_args(),
                    ),
                ),
            )
        )


def actor_of(actor: str) -> str:
    """An actor is recorded, and unknown when it cannot be proved."""
    return actor or "unknown"


def _stamps() -> dict[str, str]:
    """Every durable record carries the kit, schema, protocol, and policy versions."""
    from assay_wiki.version import stamps

    return dict(stamps())


def _module(request: CliRequest) -> Any:
    """Return the automation module through the registry, or None."""
    return module_instance(request.context, "automation")


def _outcome(
    request: CliRequest, verdict: str, band: int, codes: tuple[str, ...], data: Mapping[str, Any]
) -> int:
    """Render one automation outcome in the shared envelope."""
    registry = reason_registry(request.context)
    details = tuple(detail_or_plain(registry, code) for code in codes)
    return emit(
        Outcome(verdict=verdict, band=band, details=details, data=dict(data)),
        as_json=bool(request.flag("as_json")),
    )


def _missing(request: CliRequest) -> int:
    """Answer when the module is not loaded."""
    return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})


def _automation_status_command(request: CliRequest) -> int:
    """Report the automation posture."""
    module = _module(request)
    if module is None:
        return _missing(request)
    status = module.status()
    kind = str(status["kind"])
    return _outcome(request, kind, READ_CODES[kind], tuple(status["codes"]), dict(status["data"]))


def _automation_schedules_command(request: CliRequest) -> int:
    """Read the schedule ledger."""
    module = _module(request)
    if module is None:
        return _missing(request)
    report = module.schedules()
    kind = str(report["kind"])
    return _outcome(request, kind, READ_CODES[kind], tuple(report["codes"]), dict(report["data"]))


def _automation_ticks_command(request: CliRequest) -> int:
    """Read the recorded runs."""
    module = _module(request)
    if module is None:
        return _missing(request)
    limit = _number(request, "limit", 20)
    if limit is None:
        return _bad_number(request, "limit")
    report = module.ticks(limit=limit or 20)
    kind = str(report["kind"])
    return _outcome(request, kind, READ_CODES[kind], tuple(report["codes"]), dict(report["data"]))


def _number(request: CliRequest, name: str, default: int) -> int | None:
    """Read an integer option; None when the text is not a number (0 is a real value)."""
    raw = request.option(name, default)
    if raw is None or raw == "":
        return default
    try:
        return int(str(raw))
    except ValueError:
        return None


def _bad_number(request: CliRequest, name: str) -> int:
    return _outcome(
        request,
        "refused",
        int(ExitBand.VALIDATION_FAILED),
        ("AUTO_RECORD_INVALID",),
        {"option": name, "reason": "not a whole number"},
    )


def _automation_declare_command(request: CliRequest) -> int:
    """Declare one schedule."""
    module = _module(request)
    if module is None:
        return _missing(request)
    try:
        stop_on = [int(item) for item in list(request.option("stop_on", []) or [])]
    except ValueError:
        return _bad_number(request, "stop_on")
    interval = _number(request, "interval", 0)
    if interval is None:
        return _bad_number(request, "interval")
    max_runs = _number(request, "max_runs", 0)
    if max_runs is None:
        return _bad_number(request, "max_runs")
    result = module.declare(
        str(request.option("name", "")),
        cadence=str(request.option("cadence", "")),
        interval_seconds=interval,
        task=str(request.option("task", DEFAULT_TASK) or DEFAULT_TASK),
        max_runs_per_day=max_runs,
        stop_on=stop_on,
        actor=acting_user(request, DEFAULT_ACTOR),
    )
    return _outcome(
        request, result.kind, DECLARE_CODES[result.kind], result.codes, result.data
    )


def _automation_retire_command(request: CliRequest) -> int:
    """Retire one schedule."""
    module = _module(request)
    if module is None:
        return _missing(request)
    result = module.retire(
        str(request.option("name", "")), actor=acting_user(request, DEFAULT_ACTOR)
    )
    return _outcome(request, result.kind, RETIRE_CODES[result.kind], result.codes, result.data)


def _automation_due_command(request: CliRequest) -> int:
    """Answer which schedules are due now."""
    module = _module(request)
    if module is None:
        return _missing(request)
    result = module.due(verdict=str(request.option("verdict", "")))
    return _outcome(request, result.kind, DUE_CODES[result.kind], result.codes, result.data)


def _automation_report_command(request: CliRequest) -> int:
    """Record one run the host reports."""
    module = _module(request)
    if module is None:
        return _missing(request)
    codes = [str(item) for item in list(request.option("reason", []) or [])]
    exit_code = _number(request, "exit_code", -1)
    if exit_code is None:
        return _bad_number(request, "exit_code")
    result = module.report(
        str(request.option("name", "")),
        run_id=str(request.option("run_id", "")),
        exit_code=exit_code,
        verdict=str(request.option("verdict", "")),
        changed=bool(request.flag("changed")),
        reason_codes=codes,
    )
    return _outcome(request, result.kind, REPORT_CODES[result.kind], result.codes, result.data)


def _automation_next_command(request: CliRequest) -> int:
    """State the next action for a published exit band."""
    module = _module(request)
    if module is None:
        return _missing(request)
    exit_code = _number(request, "exit_code", -1)
    if exit_code is None:
        return _bad_number(request, "exit_code")
    result = module.next_action(exit_code)
    return _outcome(request, result.kind, TRIGGER_CODES[result.kind], result.codes, result.data)


def _json_args() -> tuple[CliArgument, ...]:
    """The machine-readable flag every assay-wiki command answers with."""
    return (
        CliArgument(
            ("--json",),
            dest="as_json",
            action="store_true",
            help="Emit the machine-readable envelope.",
        ),
    )


def _name_args() -> tuple[CliArgument, ...]:
    """The schedule to retire."""
    return (
        *_json_args(),
        CliArgument(
            ("--schedule",),
            dest="name",
            metavar="NAME",
            help="the schedule to retire",
            type="str",
            default="",
            required=True,
        ),
        CliArgument(
            ("--actor",),
            dest="actor",
            metavar="NAME",
            help="who is retiring it",
            type="str",
            default=DEFAULT_ACTOR,
        ),
    )


def _declare_args() -> tuple[CliArgument, ...]:
    """The schedule shape a host declares."""
    return (
        *_json_args(),
        CliArgument(
            ("--schedule",),
            dest="name",
            metavar="NAME",
            help="the schedule name",
            type="str",
            default="",
            required=True,
        ),
        CliArgument(
            ("--cadence",),
            dest="cadence",
            metavar="KIND",
            help="interval, on_change, or manual",
            type="str",
            default="",
            required=True,
        ),
        CliArgument(
            ("--interval",),
            dest="interval",
            metavar="SECONDS",
            help="the interval in seconds, for an interval cadence",
            type="str",
            default="0",
        ),
        CliArgument(
            ("--task",),
            dest="task",
            metavar="TASK",
            help="the spine task this schedule names",
            type="str",
            default=DEFAULT_TASK,
        ),
        CliArgument(
            ("--max-runs",),
            dest="max_runs",
            metavar="N",
            help="the bound on reported runs per UTC day",
            type="str",
            default="0",
        ),
        CliArgument(
            ("--stop-on",),
            dest="stop_on",
            metavar="CODE",
            help="a published exit band that stops this schedule (repeatable)",
            action="append",
            type="str",
            default=None,
        ),
        CliArgument(
            ("--actor",),
            dest="actor",
            metavar="NAME",
            help="who is declaring it",
            type="str",
            default=DEFAULT_ACTOR,
        ),
    )


def _due_args() -> tuple[CliArgument, ...]:
    """The verdict due-ness is computed against."""
    return (
        *_json_args(),
        CliArgument(
            ("--verdict",),
            dest="verdict",
            metavar="VERDICT",
            help="the preflight verdict to compute against; empty reads the last one",
            type="str",
            default="",
        ),
    )


def _report_args() -> tuple[CliArgument, ...]:
    """The run the host reports it performed."""
    return (
        *_json_args(),
        CliArgument(
            ("--schedule",),
            dest="name",
            metavar="NAME",
            help="the schedule this run belongs to",
            type="str",
            default="",
            required=True,
        ),
        CliArgument(
            ("--run-id",),
            dest="run_id",
            metavar="ID",
            help="the host's idempotency key for this run",
            type="str",
            default="",
            required=True,
        ),
        CliArgument(
            ("--exit-code",),
            dest="exit_code",
            metavar="CODE",
            help="the published exit band the run ended with",
            type="str",
            default="-1",
            required=True,
        ),
        CliArgument(
            ("--verdict",),
            dest="verdict",
            metavar="NAME",
            help="the verdict name the run answered with, if any",
            type="str",
            default="",
        ),
        CliArgument(
            ("--changed",),
            dest="changed",
            action="store_true",
            help="the run proved that the knowledge base changed",
        ),
        CliArgument(
            ("--reason",),
            dest="reason",
            metavar="CODE",
            help="a reason code the run carried (repeatable)",
            action="append",
            type="str",
            default=None,
        ),
    )


def _next_args() -> tuple[CliArgument, ...]:
    """The exit band a host wants the next action for."""
    return (
        *_json_args(),
        CliArgument(
            ("--exit-code",),
            dest="exit_code",
            metavar="CODE",
            help="the published exit band the run ended with",
            type="str",
            default="-1",
            required=True,
        ),
    )


MODULE = AutomationModule()

