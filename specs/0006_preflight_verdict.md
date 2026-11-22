# Spec 0006 — The change gate: the deterministic preflight verdict

## Purpose

Every run begins here. The answer is one of `no_work | work_required | blocked`,
identified by the content fingerprint of its inputs, and it is the spine: **blocked
always beats proceed**, and `no_work` stops successfully with zero model calls, zero
memory calls, and no state written.

## Inputs

- the `ScanReport` from the scan capability,
- the contract-bundle report from selfcheck,
- the vault layout findings,
- any blocker source another module registered (interrupted transaction, stale human
  input, …),
- the run's `CallLedger`: the count of model calls, memory calls, and paths consulted.

## Outputs

- `Verdict`: `state`, `band`, `fingerprint`, `changes`, `blockers`, `ledger`, and the
  embedded reason details.
- CLI `kdx preflight [--json]`.

## Decision order (fixed)

1. Evaluate every blocker source. Any blocker → **blocked** (band 12). Nothing else is
   considered; nothing new starts.
2. Otherwise, if the scan reports any change — a new locator, drift, a vanished source,
   or a scope-exceeded finding → **work_required** (band 11), naming exactly what changed.
3. Otherwise → **no_work** (band 10).

## Determinism assertion

A preflight that ends with a non-zero model-call or memory-call count is a contract
violation: `DETERMINISM_ASSERT_FAILED`, band 50. A recall recorded before the scan
completed is `RECALL_BEFORE_SCAN`, band 50. The scan always precedes any recall.

## Nothing is written

Preflight writes no run record, no cache, and no fingerprint. The verdict is recomputed
from durable truth, which is what makes `no_work` free and repeatable.

## Reason codes emitted

| code | severity |
| --- | --- |
| `NO_WORK` | success |
| `WORK_REQUIRED` | info |
| `BLOCKED_CONTRACT_DRIFT` | error |
| `BLOCKED_LAYOUT` | error |
| `BLOCKED_INTERRUPTED_TRANSACTION` | error |
| `BLOCKED_STALE_HUMAN_INPUT` | error |
| `DETERMINISM_ASSERT_FAILED` | error |

## Exit bands

- `0` is never returned by preflight: every verdict has its own band.
- `10` no_work, `11` work_required, `12` blocked, `50` a determinism assertion failure or
  an unregistered module.

## Invariants

- I-1: a blocker always wins over work_required.
- I-2: the verdict fingerprint is the scan fingerprint; two identical worlds give the same
  verdict and the same fingerprint.
- I-3: preflight performs zero writes.
- I-4: a verdict always names its reason codes and, for work_required, exactly what changed.

## Acceptance scenarios

- A-1: an unchanged vault → `no_work`, band 10, zero model calls, zero memory calls, and
  no new file anywhere under `data/`.
- A-2: one new captured file → `work_required`, band 11, naming the locator.
- A-3: drift on a registered source → `work_required` naming the drifted locator.
- A-4: contract drift → `blocked`, band 12, even when there is also new work.
- A-5: a registered blocker source (an interrupted transaction) → `blocked`, band 12.
- A-6: a model call recorded during preflight → `DETERMINISM_ASSERT_FAILED`, band 50.
- A-7: a recall recorded before the scan completed → `RECALL_BEFORE_SCAN`, band 50.
