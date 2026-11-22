# 0011 — Transactions: phase-checkpointed, allowlisted mutation

## Purpose

Every durable write to the knowledge layer goes through one transaction: a plan frozen from
an approved decision, a journal that records each phase **before** the phase runs, scoped
backups, and a side-effect record. Nothing writes into `wiki/` any other way.

## Inputs

- `txn.apply_decision(decision_id)` — the reviewed path: the decision names the case, the
  case names the proposal, the proposal carries the operations.
- `txn.apply_proposal(proposal_id, mode="automatic")` — the bounded automatic promotion
  path, only when `modules.txn.promotion_mode: automatic`; it is always undoable.
- `contracts/allowlist.json` — the mutation allowlist (action → layer, base-hash rule) and
  the forbidden prefixes. `contracts/transaction_phases.json` — the phase order and the
  legal transitions.

## Plan and identity

- One operation: `{action, target, before_hash, after_hash}`. `before_hash` is the live
  hash the plan was frozen against (`null` for a create); `after_hash` is the hash of the
  bytes the transaction will write (`null` for a delete).
- `txn_id = "tx-" + sha256(canonical plan)[:16]`; the plan embeds the subject
  (`decision:<id>` or `proposal:<id>`), the mode, and the version stamps.

## Phases (published contract)

```
prepared ──▶ files_applied ──▶ backup_recorded ──▶ committed ──▶ finalized
   │                                                    │
   └──────────── aborted ◀── recovery ──▶ recovered ◀────┘
```

| phase | what is true afterwards |
| --- | --- |
| `prepared` | the journal exists; pre- and post-bytes are staged under `var/staging/<txn_id>/` |
| `files_applied` | the knowledge layer holds the post-bytes |
| `backup_recorded` | `var/backups/<txn_id>/manifest.json` lists every target and its before-hash |
| `committed` | the journal says the mutation is durable |
| `finalized` | the terminal receipt exists and the case is `applied` |

Each transition is written to the journal **before** the phase's side effects run, so a
crash always leaves a journal that names the last completed phase.

## Durability split

- Durable: `data/transactions/<txn_id>.json`, `data/receipts/<receipt_id>.json`.
- Disposable: `var/staging/<txn_id>/`, `var/backups/<txn_id>/` — runtime state, never the
  user's history.

## Reason codes

| code | severity |
| --- | --- |
| `TXN_PREPARED` | info |
| `TXN_FILES_APPLIED` | info |
| `TXN_BACKUP_RECORDED` | info |
| `TXN_COMMITTED` | success |
| `TXN_FINALIZED` | success |
| `TXN_INTERRUPTED` | warning |
| `TXN_PHASE_INVALID` | error |
| `TXN_PLAN_INVALID` | error |
| `TXN_TARGET_NOT_ALLOWLISTED` | error |
| `TXN_BASE_HASH_STALE` | error |
| `TXN_SCOPE_EXCEEDED` | review |
| `TXN_ALREADY_APPLIED` | info |
| `TXN_RECORD_INVALID` | error |
| `TXN_NOT_FOUND` | error |
| `TXN_MODE_NOT_ALLOWED` | error |
| `BLOCKED_TRANSACTION` | warning |

## Exit band

- `kdx apply DECISION_ID [--json]`: `0 DONE` applied (or replayed), `20 VALIDATION_FAILED`
  for an undecidable subject or an off-allowlist target, `40 STALE` when a base hash no
  longer matches live state, `12 BLOCKED` when an interrupted transaction is unresolved.
- `kdx journal show TXN_ID` / `kdx journal list`: `0`, `20` for an unknown id.
- `kdx journal health`: `0`; it names interrupted journals and touches nothing.
- `kdx promote PROPOSAL_ID`: `0` applied, `20` with `TXN_MODE_NOT_ALLOWED` while
  `modules.txn.promotion_mode` is `reviewed` — the automatic path is a switch, never a default.

## Invariants

1. A target is written only if its action is on the allowlist, its layer matches, and it is
   not under a forbidden prefix. Fail-closed: an unknown action is refused.
2. `revise_note` and `add_link` require a base hash that still matches live bytes.
3. The journal never skips a phase and never moves backwards, except into
   `aborted`/`recovered` through recovery.
4. A transaction never touches `raw/`, `data/`, `var/`, `contracts/`, `specs/`, `tests/`.
5. The number of operations is bounded by `modules.txn.max_operations`; exceeding it is
   `TXN_SCOPE_EXCEEDED` → the apply holds for Review, it does not error.
6. Applying never invents content: the bytes written are the approved operation bodies,
   normalized to a single trailing newline.

## Acceptance scenarios

- T-1: apply an approved decision → journal walks all five phases, the note exists, exit 0.
- T-2: a target outside the allowlist (e.g. `raw/x.md`) → `TXN_TARGET_NOT_ALLOWLISTED`, 20,
  nothing written.
- T-3: a `revise_note` whose live bytes changed after the decision → `TXN_BASE_HASH_STALE`,
  40, the note is untouched.
- T-4: more operations than `max_operations` → `TXN_SCOPE_EXCEEDED`, the apply holds, exit 30.
- T-5: the same decision applied twice → the second is `TXN_ALREADY_APPLIED` and returns the
  original receipt; no second write, no second receipt.
- T-6: an unknown action name → refused fail-closed.
- T-7: `kdx preflight` reports `blocked` (12) while a transaction journal is non-terminal.

