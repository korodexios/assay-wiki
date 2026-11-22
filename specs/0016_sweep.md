# 0016 — The model-free completion sweep

The sweep finishes what is already authorized and reports honestly what is not. It calls
no model, no memory provider, and no network: every step is a rule over durable records.

## Inputs

- Durable review records: cases in state `decided` with a recorded decision, and cases in
  state `open` or `stale`.
- The receipt ledger: which decision subjects already hold a terminal pass receipt.
- The transaction journals: any non-terminal journal.

## Outputs

- Applied decisions: a transaction journal plus one terminal receipt each (the canonical
  apply path, never a private write).
- A projection rebuild when anything changed.
- A sweep report: `applied`, `replayed`, `action_required`, `stale`, `interrupted`, and
  the call counts that prove zero model and zero memory calls.

## Decision table

| Durable state | Sweep action |
| --- | --- |
| `decided` case with no pass receipt for `decision:<id>` | apply it through `txn` |
| `decided` case with a pass receipt | replay: count it, write nothing |
| `open` or `stale` case | `action_required`: a human decision is owed |
| non-terminal transaction journal | `interrupted`: recovery owns it, the sweep refuses |
| contract drift | `blocked`: nothing runs |

## Reason codes

| Code | Severity |
| --- | --- |
| `SWEEP_APPLIED` | success |
| `SWEEP_REPLAYED` | info |
| `SWEEP_NOTHING` | info |
| `SWEEP_ACTION_REQUIRED` | review |
| `SWEEP_STALE` | warning |
| `SWEEP_ZERO_CALLS` | info |

## Exit band

- `0 DONE` at least one decision was applied or replayed.
- `10 NO_WORK` nothing authorized to apply and no case awaits a human.
- `31 QUEUED` nothing to apply, but open or stale cases await a human decision.
- `12 BLOCKED` an interrupted journal or contract drift; nothing ran.
- `20 VALIDATION_FAILED` a durable record breaks the pinned schema.

## Invariants

1. The sweep never authors knowledge on its own: it only applies decisions a human
   already recorded, through the canonical transaction path.
2. The sweep asserts zero model and zero memory calls with the run ledger; a nonzero
   count is a `DeterminismViolation` (50), not a warning.
3. Held, open, and stale cases are reported as `action_required` — never as done, and
   never auto-decided.
4. The sweep is idempotent: a second pass applies nothing and reports the same counts.
5. An interrupted journal blocks the sweep; recovery must run first.
6. The sweep rebuilds projections only when it changed durable state.

## Acceptance scenarios

- S-1: a decided case with no receipt → the sweep applies it, exits 0, and the case
  reaches `applied` with one pass receipt.
- S-2: run the sweep again → exits 0 with `SWEEP_REPLAYED` and writes no new journal or
  receipt.
- S-3: only open cases exist → exits 31 with `SWEEP_ACTION_REQUIRED` and `action_required`
  in the report; nothing is written.
- S-4: an empty vault → exits 10 with `SWEEP_NOTHING`.
- S-4a: with no transaction ledger loaded the pass is blocked (exit 12, `BLOCKED_LEDGER_MISSING`).
- S-5: an interrupted journal → exits 12 with `BLOCKED_TRANSACTION`; after `kdx recover`
  the sweep runs.
- S-6: every sweep pass reports `model_calls: 0` and `memory_calls: 0`; a run that
  recorded a model call raises a determinism violation instead of reporting success.

