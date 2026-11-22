# 0035 — Automation: host-managed schedules, band-driven triggers, and durable run evidence

## Purpose

Automation is the layer that lets a host drive the vault on a cadence without the vault
ever running a command by itself. It declares schedules, answers what is due, states the
next action for a published exit band, and records what the host reports it ran. It never
spawns a process, never applies knowledge, and never confers authority: a scheduled run
goes through the same gate — preflight, frozen assignment, Review, receipted apply.

The chassis scheduler is the only clock. Recurring in-process work is registered in
`start()` and released in `stop()`; a dormant automation layer registers nothing and
does zero work.

## Objects

### Schedule — durable, in `data/automation/schedules/sc-<16hex>.json`

| Field | Rule |
| --- | --- |
| `schema_version` | `"1"` |
| `schedule_id` | `sc-` prefix plus 16 hex characters, derived from the name |
| `name` | `^[a-z][a-z0-9_-]{0,31}$`, unique among non-retired schedules |
| `cadence` | `interval` \| `on_change` \| `manual` |
| `interval_seconds` | positive integer when cadence is `interval`, else 0 |
| `task` | one of the tasks declared in the contract |
| `commands` | the host-facing ladder this schedule implies, in order |
| `max_runs_per_day` | positive integer bound on reported runs per UTC day |
| `stop_on` | exit codes that stop this schedule; every code must be a published band |
| `state` | `active` \| `paused` \| `retired` |
| `actor` | who declared it; `unknown` when unprovable |
| `stamps` | kit / schema / protocol / policy versions |

### Tick — durable evidence in `data/automation/ticks/tk-<16hex>.json`

| Field | Rule |
| --- | --- |
| `tick_id` | `tk-` prefix plus 16 hex characters, derived from `(schedule_id, run_id)` |
| `schedule_id` | the schedule this run belongs to |
| `run_id` | the host's idempotency key for the run (1..80) |
| `source` | `host` (reported by the host) or `chassis` (an in-process scheduled task) |
| `exit_code` | the published band the run ended with |
| `verdict` | the band name, or empty when the host reported only a code |
| `changed` | whether the knowledge base changed, as the run proved it |
| `reason_codes` | codes the run emitted, registry-validated |
| `stamps` | version stamps |

### Trigger table — declared in `contracts/automation.json`

One row per published exit band: the band name, its code, the next action in plain words,
and the commands a host should run. Every row's code must exist in
`contracts/exit_bands.json`; an unpublished band is a contract failure, not a typo to
ignore.

## States and transitions

`active → paused` when the daily run bound is exceeded (a hold, never an error).
`active` or `paused → retired` on an explicit retire; the record stays on disk forever.
A retired schedule is never due and refuses reports. A paused schedule refuses reports
until it is re-declared with a higher bound.

## Reason codes

| Code | Severity | Meaning |
| --- | --- | --- |
| `AUTO_READY` | info | the automation posture is readable |
| `AUTO_EMPTY` | info | no schedule is declared |
| `AUTO_DECLARED` | success | a schedule was declared and recorded |
| `AUTO_REPLAYED` | success | the same declaration or the same run id, already on record |
| `AUTO_RETIRED` | success | a schedule was retired; nothing was deleted |
| `AUTO_RECORDED` | success | a host-reported run was recorded |
| `AUTO_DUE` | info | at least one schedule is due now |
| `AUTO_NOT_DUE` | info | nothing is due |
| `AUTO_HELD` | review | the answer needs human attention before automation continues |
| `AUTO_BLOCKED_HOLD` | review | the preflight verdict is blocked, so nothing is due |
| `AUTO_LIMIT_EXCEEDED` | warning | the daily run bound was exceeded; the schedule paused |
| `AUTO_PAUSED` | warning | the schedule is paused and refuses work until re-declared |
| `AUTO_NAME_TAKEN` | error | an active schedule already holds that name with a different shape |
| `AUTO_NAME_INVALID` | error | the schedule name breaks the pattern |
| `AUTO_CADENCE_INVALID` | error | the cadence is not one the contract declares |
| `AUTO_INTERVAL_REQUIRED` | error | an interval cadence without a positive interval |
| `AUTO_TASK_UNDECLARED` | error | the task is not one the contract declares |
| `AUTO_BAND_UNKNOWN` | error | an exit code that is not a published band |
| `AUTO_SCHEDULE_UNKNOWN` | error | no schedule with that name or id |
| `AUTO_RECORD_INVALID` | error | a schedule or tick record breaks its pinned schema |
| `AUTO_STALE` | warning | a schedule's last recorded run is far past its own interval |

## Exit bands

| Outcome | Band |
| --- | --- |
| `ok`, `declared`, `retired`, `recorded`, `due`, and an answered trigger | 0 |
| `empty`, `none` (nothing due), `replayed` | 10 |
| `held` (blocked preflight, limit exceeded and paused) | 31 |
| `refused` (any validation or contract failure) | 20 |

## Invariants

1. The vault never runs a command: automation never spawns a process. It declares,
   computes due-ness, answers the next action, and records what the host reports.
2. Triggers exist only for published exit bands; an unpublished code is a contract failure.
3. A schedule is durable, bounded, and retireable. Retiring never deletes.
4. Due-ness is deterministic: an `interval` schedule is due when its last recorded tick
   is older than its interval, or when it has no tick at all; an `on_change` schedule is
   due exactly when the preflight verdict is `work_required`; a `manual` schedule is
   never due.
5. Blocked beats proceed: while the preflight verdict is `blocked`, nothing is due.
6. A reported run is durable evidence: band, verdict, whether the knowledge base changed,
   the host's run id, and the reason codes it carried.
7. Idempotence: the same `(schedule, run_id)` is a replay with one tick on record.
8. Bounds pause rather than continue: exceeding `max_runs_per_day` pauses the schedule,
   warns, and refuses further reports until it is re-declared.
9. Recurring in-process work uses the chassis scheduler only, is registered in `start()`,
   released in `stop()`, and does zero work while the module is dormant.
10. Automation confers no authority: a scheduled task may run the deterministic spine
    (preflight, sweep, index rebuild) and nothing that mutates knowledge.

## Acceptance scenarios

1. Declare a schedule → 0, a durable record; declaring the identical shape again → 10
   replayed with one record; a different shape under an active name → 20 `AUTO_NAME_TAKEN`.
2. Bad inputs → 20 with the named code: bad name, unknown cadence, interval cadence with
   no positive interval, undeclared task, an unpublished `stop_on` band.
3. `next --exit-code 11` → 0 with the work_required ladder; `--exit-code 7` → 20
   `AUTO_BAND_UNKNOWN`.
4. Due-ness: an interval schedule with no tick is due (0); after a reported tick it is not
   due (10); a manual schedule is never due; an `on_change` schedule is due only when the
   preflight verdict says work_required.
5. Blocked preflight → due answers 31 `AUTO_BLOCKED_HOLD` and names nothing.
6. Report a run → 0 `AUTO_RECORDED` with a durable tick; the same run id again → 10
   `AUTO_REPLAYED` and still one tick.
7. Exceed the daily bound → 31 `AUTO_LIMIT_EXCEEDED`, the schedule is `paused`, and a
   further report is refused 20 `AUTO_PAUSED`.
8. Retire → 0 `AUTO_RETIRED`; the record stays on disk; a retired schedule is never due
   and refuses reports (20 `AUTO_SCHEDULE_UNKNOWN`).
9. Dormant → the module is not loaded at all: no command, no diagnostic, no
   `data/automation` folder, `kdx run --once` exits 0.
10. Awake with an interval schedule → the chassis scheduler lists `automation_<name>`;
    running that task records a tick with `source: chassis` and mutates no knowledge;
    after shutdown the task is gone.
11. A schedule or tick record edited into invalid shape → reads refuse 20 and
    `kdx doctor` carries the ERROR `automation-records`.
12. A trigger row naming an unpublished band → triggers refuse (20 `AUTO_BAND_UNKNOWN`)
    and `kdx doctor` carries an ERROR.
13. A non-numeric `--interval`, `--max-runs`, `--stop-on`, `--limit` or `--exit-code` is a
    refusal (20, `AUTO_RECORD_INVALID`), never a traceback; `--exit-code 0` is the success band.
14. A run records a `sequence`; run order follows it (older runs without one sort first by
    time). If the clock stepped back since the last run, the schedule is due again.
