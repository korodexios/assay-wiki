"""automation: host-managed schedules, band-driven triggers, and durable run evidence.

The vault never runs a command by itself. This layer declares schedules, answers what is
due, states the next action for a published exit band, and records what the host reports it
ran. It owns the declarations, the ids, the deterministic due-ness computation, and the
durable run ledger. It never spawns a process and never mutates knowledge: a scheduled run
goes through the same gate as any other.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from assay_wiki.contract.validate import validate_payload
from assay_wiki.errors import ContractViolation

from .fsio import atomic_write_text
from .ids import id_path
from .jsonio import loads as json_loads

NL = chr(10)

AUTOMATION_CONTRACT: str = "automation.json"
SCHEDULE_SCHEMA: str = "schemas/schedule.schema.json"
TICK_SCHEMA: str = "schemas/tick.schema.json"
EXIT_BANDS_CONTRACT: str = "exit_bands.json"

STATE_ACTIVE: str = "active"
STATE_PAUSED: str = "paused"
STATE_RETIRED: str = "retired"

CADENCE_INTERVAL: str = "interval"
CADENCE_ON_CHANGE: str = "on_change"
CADENCE_MANUAL: str = "manual"

SOURCE_HOST: str = "host"
SOURCE_CHASSIS: str = "chassis"

VERDICT_WORK_REQUIRED: str = "work_required"
VERDICT_BLOCKED: str = "blocked"

NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")

EMITTED_CODES: tuple[str, ...] = (
    "AUTO_READY",
    "AUTO_EMPTY",
    "AUTO_DECLARED",
    "AUTO_REPLAYED",
    "AUTO_RETIRED",
    "AUTO_RECORDED",
    "AUTO_DUE",
    "AUTO_NOT_DUE",
    "AUTO_HELD",
    "AUTO_BLOCKED_HOLD",
    "AUTO_LIMIT_EXCEEDED",
    "AUTO_PAUSED",
    "AUTO_NAME_TAKEN",
    "AUTO_NAME_INVALID",
    "AUTO_CADENCE_INVALID",
    "AUTO_INTERVAL_REQUIRED",
    "AUTO_TASK_UNDECLARED",
    "AUTO_BAND_UNKNOWN",
    "AUTO_SCHEDULE_UNKNOWN",
    "AUTO_RECORD_INVALID",
    "AUTO_STALE",
)


@dataclass(frozen=True, slots=True)
class TaskSpec:
    """One in-process task a schedule may name, and the ladder it implies for the host."""

    name: str
    commands: tuple[str, ...]
    mutates: bool


@dataclass(frozen=True, slots=True)
class TriggerSpec:
    """What a host should do next when a run ends with a published exit band."""

    exit_code: int
    band: str
    next_action: str
    commands: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AutomationRules:
    """The pinned automation contract."""

    schedule_folder: str
    tick_folder: str
    state_folder: str
    schedule_prefix: str
    tick_prefix: str
    task_prefix: str
    cadences: tuple[str, ...]
    sources: tuple[str, ...]
    tasks: tuple[TaskSpec, ...]
    triggers: tuple[TriggerSpec, ...]
    default_max_runs_per_day: int
    stale_multiple: int


def automation_rules(contract_dir: Path) -> AutomationRules | None:
    """Read the pinned automation contract."""
    try:
        payload = json_loads((contract_dir / AUTOMATION_CONTRACT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    tasks: list[TaskSpec] = []
    for row in list(payload.get("tasks", ())):
        if not isinstance(row, dict):
            continue
        tasks.append(
            TaskSpec(
                name=str(row.get("name", "")),
                commands=tuple(str(item) for item in list(row.get("commands", ()))),
                mutates=bool(row.get("mutates", False)),
            )
        )
    triggers: list[TriggerSpec] = []
    for row in list(payload.get("triggers", ())):
        if not isinstance(row, dict):
            continue
        triggers.append(
            TriggerSpec(
                exit_code=int(row.get("exit_code", -1)),
                band=str(row.get("band", "")),
                next_action=str(row.get("next_action", "")),
                commands=tuple(str(item) for item in list(row.get("commands", ()))),
            )
        )
    return AutomationRules(
        schedule_folder=str(payload.get("schedule_folder", "data/automation/schedules")),
        tick_folder=str(payload.get("tick_folder", "data/automation/ticks")),
        state_folder=str(payload.get("state_folder", "var/automation")),
        schedule_prefix=str(payload.get("schedule_prefix", "sc-")),
        tick_prefix=str(payload.get("tick_prefix", "tk-")),
        task_prefix=str(payload.get("task_prefix", "automation_")),
        cadences=tuple(str(item) for item in list(payload.get("cadences", ()))),
        sources=tuple(str(item) for item in list(payload.get("sources", ()))),
        tasks=tuple(tasks),
        triggers=tuple(triggers),
        default_max_runs_per_day=int(payload.get("default_max_runs_per_day", 24)),
        stale_multiple=int(payload.get("stale_multiple", 3)),
    )


def band_names(contract_dir: Path) -> dict[int, str]:
    """The published exit bands: code to name."""
    try:
        payload = json_loads((contract_dir / EXIT_BANDS_CONTRACT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(payload, dict):
        return {}
    bands: dict[int, str] = {}
    for row in list(payload.get("bands", ())):
        if isinstance(row, dict):
            bands[int(row.get("code", -1))] = str(row.get("name", ""))
    return bands


def trigger_problems(rules: AutomationRules, bands: Mapping[int, str]) -> tuple[str, ...]:
    """Name every trigger row that does not point at a published band."""
    problems: list[str] = []
    seen: set[int] = set()
    for row in rules.triggers:
        if row.exit_code not in bands:
            problems.append(str(row.exit_code) + " is not a published exit band")
        if row.exit_code in seen:
            problems.append(str(row.exit_code) + " is declared by more than one trigger row")
        seen.add(row.exit_code)
        if not row.next_action:
            problems.append(str(row.exit_code) + " names no next action")
    return tuple(problems)


def trigger_for(rules: AutomationRules, exit_code: int) -> TriggerSpec | None:
    """The trigger row for one published band."""
    for row in rules.triggers:
        if row.exit_code == exit_code:
            return row
    return None


def task_for(rules: AutomationRules, name: str) -> TaskSpec | None:
    """The declared task with that name."""
    for row in rules.tasks:
        if row.name == name:
            return row
    return None


def name_problem(name: str) -> str:
    """Why a schedule name is refused, or empty when it is well-formed."""
    if not NAME_PATTERN.fullmatch(name):
        return "the schedule name must be 1-32 characters of letters, digits, _ or -"
    return ""


def schedule_id_for(name: str, rules: AutomationRules) -> str:
    """Identify one schedule by its name, so re-declaring the same name is a replay."""
    digest = hashlib.sha256((rules.schedule_prefix + NL + name).encode("utf-8")).hexdigest()
    return rules.schedule_prefix + digest[:16]


def tick_id_for(schedule_id: str, run_id: str, rules: AutomationRules) -> str:
    """Identify one run by the schedule and the host's idempotency key."""
    digest = hashlib.sha256(
        (schedule_id + NL + run_id).encode("utf-8")
    ).hexdigest()
    return rules.tick_prefix + digest[:16]


def schedule_folder_for(root: Path, rules: AutomationRules) -> Path:
    """The durable schedule ledger."""
    return root / rules.schedule_folder


def tick_folder_for(root: Path, rules: AutomationRules) -> Path:
    """The durable run-evidence ledger."""
    return root / rules.tick_folder


def save_schedule(
    folder: Path, record: Mapping[str, Any], schema: Mapping[str, Any]
) -> Path:
    """Write one durable schedule, refusing to write a broken one."""
    problems = validate_payload(dict(record), schema)
    if problems:
        raise ContractViolation(
            "automation schedule is invalid: " + "; ".join(str(item) for item in problems[:4]),
            hint="Report it: the automation ledger is a contract failure.",
        )
    folder.mkdir(parents=True, exist_ok=True)
    path = id_path(folder, str(record["schedule_id"]))
    atomic_write_text(path, json.dumps(dict(record), indent=2, sort_keys=True) + NL)
    return path


def read_schedules(
    folder: Path, schema: Mapping[str, Any]
) -> tuple[tuple[dict[str, Any], ...], tuple[str, ...]]:
    """Read the schedule ledger and name the records that broke their contract."""
    if not folder.is_dir():
        return (), ()
    good: list[dict[str, Any]] = []
    broken: list[str] = []
    for path in sorted(folder.glob("sc-*.json")):
        try:
            payload = json_loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            broken.append(path.name)
            continue
        if isinstance(payload, dict) and not validate_payload(payload, schema):
            good.append(payload)
        else:
            broken.append(path.name)
    return tuple(good), tuple(broken)


def save_tick(folder: Path, record: Mapping[str, Any], schema: Mapping[str, Any]) -> Path:
    """Write one durable run record, refusing to write a broken one."""
    problems = validate_payload(dict(record), schema)
    if problems:
        raise ContractViolation(
            "automation run record is invalid: " + "; ".join(str(item) for item in problems[:4]),
            hint="Report it: the automation ledger is a contract failure.",
        )
    folder.mkdir(parents=True, exist_ok=True)
    path = id_path(folder, str(record["tick_id"]))
    atomic_write_text(path, json.dumps(dict(record), indent=2, sort_keys=True) + NL)
    return path


def read_ticks(
    folder: Path, schema: Mapping[str, Any]
) -> tuple[tuple[dict[str, Any], ...], tuple[str, ...]]:
    """Read the run ledger and name the records that broke their contract."""
    if not folder.is_dir():
        return (), ()
    good: list[dict[str, Any]] = []
    broken: list[str] = []
    for path in sorted(folder.glob("tk-*.json")):
        try:
            payload = json_loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            broken.append(path.name)
            continue
        if isinstance(payload, dict) and not validate_payload(payload, schema):
            good.append(payload)
        else:
            broken.append(path.name)
    return tuple(good), tuple(broken)


def ticks_for(schedule_id: str, ticks: Sequence[Mapping[str, Any]]) -> tuple[dict[str, Any], ...]:
    """Every recorded run for one schedule, oldest first."""
    rows = [dict(item) for item in ticks if str(item.get("schedule_id", "")) == schedule_id]
    # A recorded sequence is the truth about order (the wall clock can step back or repeat a
    # second); runs recorded before it existed sort first, by their timestamp.
    ordered = sorted(
        rows,
        key=lambda row: (
            "sequence" in row,
            int(row.get("sequence", 0)),
            int(row.get("recorded_at", 0)),
            str(row["tick_id"]),
        ),
    )
    return tuple(ordered)


def latest_tick(
    schedule_id: str, ticks: Sequence[Mapping[str, Any]]
) -> Mapping[str, Any] | None:
    """The most recent recorded run for one schedule."""
    rows = ticks_for(schedule_id, ticks)
    return rows[-1] if rows else None


def runs_on_day(
    schedule_id: str, ticks: Sequence[Mapping[str, Any]], day: str
) -> int:
    """How many runs one schedule reported on one UTC day."""
    return len(
        [
            item
            for item in ticks_for(schedule_id, ticks)
            if utc_day(float(item.get("recorded_at", 0))) == day
        ]
    )


def utc_day(moment: float) -> str:
    """The UTC day an instant falls in, as YYYY-MM-DD."""
    return datetime.fromtimestamp(moment, tz=UTC).strftime("%Y-%m-%d")


def due_state(
    schedule: Mapping[str, Any],
    last: Mapping[str, Any] | None,
    now: float,
    rules: AutomationRules,
    verdict: str,
) -> tuple[bool, str]:
    """Whether a schedule is due now, and the code that says why."""
    state = str(schedule.get("state", STATE_ACTIVE))
    if state == STATE_RETIRED:
        return False, "AUTO_SCHEDULE_UNKNOWN"
    if state == STATE_PAUSED:
        return False, "AUTO_PAUSED"
    stops = [int(item) for item in schedule.get("stop_on", ())]
    if last is not None and stops and int(last.get("exit_code", -1)) in stops:
        return False, "AUTO_HELD"
    cadence = str(schedule.get("cadence", ""))
    if cadence == CADENCE_MANUAL:
        return False, "AUTO_NOT_DUE"
    if cadence == CADENCE_ON_CHANGE:
        if verdict == VERDICT_WORK_REQUIRED:
            return True, "AUTO_DUE"
        return False, "AUTO_NOT_DUE"
    interval = int(schedule.get("interval_seconds", 0))
    if interval <= 0:
        return False, "AUTO_INTERVAL_REQUIRED"
    if last is None:
        return True, "AUTO_DUE"
    elapsed = now - float(last.get("recorded_at", 0))
    # A negative elapsed time means the clock stepped back since the last run: never starve
    # a schedule for the length of the jump.
    if elapsed < 0 or elapsed >= float(interval):
        return True, "AUTO_DUE"
    return False, "AUTO_NOT_DUE"


def overdue_ticks(
    schedules: Sequence[Mapping[str, Any]],
    ticks: Sequence[Mapping[str, Any]],
    now: float,
    rules: AutomationRules,
) -> tuple[str, ...]:
    """Schedules whose last recorded run is far past their own interval."""
    names: list[str] = []
    for schedule in schedules:
        if str(schedule.get("state", "")) != STATE_ACTIVE:
            continue
        if str(schedule.get("cadence", "")) != CADENCE_INTERVAL:
            continue
        interval = int(schedule.get("interval_seconds", 0))
        if interval <= 0:
            continue
        last = latest_tick(str(schedule["schedule_id"]), ticks)
        if last is None:
            continue
        elapsed = now - float(last.get("recorded_at", 0))
        if elapsed >= float(interval * max(1, rules.stale_multiple)):
            names.append(str(schedule["name"]))
    return tuple(names)


def clock() -> float:
    """The one clock this layer reads."""
    return time.time()

