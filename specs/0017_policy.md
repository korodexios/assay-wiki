# 0017 — Policy as a domain object

Policy is the numeric and retention envelope the system runs inside. It is a pinned
contract, not a scattering of module settings: one published file, one effective view, and
one honest answer to `may this run stay inside its scope?`.

## Inputs

- `contracts/policy.json` — the published defaults, the retention classes, and the legal
  promotion modes. Part of the hash-pinned bundle; drift blocks work before anything runs.
- Module configuration (`modules.policy.*`) — tightens or replaces the published numbers
  through the chassis precedence chain, never the other way round.
- A scope: the counts a caller intends to spend (files, lines, runtime seconds, model
  calls, tokens, notes touched, operations, decisions per pass).

## Outputs

- `PolicyView`: the effective limits, the retention classes, the promotion mode, the
  `policy_version`, and the bundle fingerprint the view was derived from.
- A scope decision: within scope, or which limits were exceeded and by how much.
- A budget answer: how many automatic promotions the receipt ledger already records.

## Limits

| Limit | Meaning | Violation |
| --- | --- | --- |
| `max_files` | files one deterministic pass may open | route to Review |
| `max_lines` | lines one read may take from a file | route to Review |
| `max_runtime_seconds` | wall-clock budget for one command | route to Review |
| `max_model_calls` | model calls one run may make | route to Review |
| `max_tokens` | tokens one run may spend | route to Review |
| `max_notes_touched` | knowledge notes one transaction may change | hold → Review |
| `max_operations` | operations one transaction may plan | hold → Review |
| `max_decisions_per_pass` | decisions the sweep may apply in one pass | the pass stops, the rest wait |
| `max_auto_promotions` | automatic promotions the ledger may hold in total | automatic promotion stops; Review continues |

Retention classes: `payload` (content kept), `metadata` (identity and hashes kept, content
purged), `none` (nothing kept). Every durable record kind names exactly one class.

## Reason codes

| Code | Severity |
| --- | --- |
| `POLICY_WITHIN_SCOPE` | success |
| `POLICY_SCOPE_EXCEEDED` | review |
| `POLICY_UNREGISTERED_LIMIT` | error |
| `POLICY_SCOPE_INVALID` | error |
| `POLICY_RETENTION_CLASS` | info |
| `POLICY_MODE_REVIEWED` | info |
| `POLICY_MODE_AUTOMATIC` | warning |
| `POLICY_STAMP_MISMATCH` | error |

## Exit band

- `kdx policy show [--json]`: `0` always; the view is stamped with the bundle fingerprint.
- `kdx policy check [--files N --lines N --notes N --operations N --model-calls N
  --decisions N --runtime-seconds N]`: `0 DONE` within scope, `30 HELD` a limit is
  exceeded (the work routes to Review, it is not an error), `20 VALIDATION_FAILED` an
  unknown limit or a stamp mismatch.

## Invariants

1. The published policy is part of the contract bundle: editing it without re-pinning
   blocks the run (`BLOCKED_CONTRACT_DRIFT`).
2. A scope violation is never an error: it routes the work to Review, the dominant failure
   mode. Only an unregistered limit name is a validation failure.
3. The effective view carries `policy_version` and the bundle fingerprint; a caller that
   stamps an artifact with a different fingerprint is out of contract.
4. The automatic-promotion budget is derived from the receipt ledger, never from a counter
   of its own: no second store.
5. Promotion mode is an explicit switch with exactly two legal values; `automatic` is
   reported as a warning in diagnostics so a vault never forgets it opted in.

## Acceptance scenarios

- L-1: `kdx policy show` prints the effective limits, retention classes, promotion mode,
  and the bundle fingerprint; the numbers come from the pinned file unless configuration
  tightens them.
- L-2: a scope inside every limit exits 0 with `POLICY_WITHIN_SCOPE`.
- L-3: a scope over `max_notes_touched` exits 30 with `POLICY_SCOPE_EXCEEDED` naming the
  limit, the limit value, and the attempted value.
- L-4: an unknown limit name exits 20 with `POLICY_UNREGISTERED_LIMIT`.
- L-5: `contracts/policy.json` edited without re-pinning → `kdx preflight` blocks (12)
  and `kdx policy show` reports the drift fingerprint.
- L-6: the automatic-promotion budget counts automatic receipts from the ledger; after one
  automatic promotion the budget is one lower, and at zero `kdx promote` refuses.
- L-7: `promotion_mode = automatic` makes `kdx doctor` warn with `POLICY_MODE_AUTOMATIC`.

