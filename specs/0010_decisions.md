# 0010 — Decisions: typed human actions on an exact revision

## Purpose

A decision is a bounded, typed human action on one case revision. Approval is not a stamp:
applying re-runs deterministic validation against live state. Silence is never approval —
an undecided case stays in Review forever.

## Inputs

`kdx decide CASE_ID --action ACTION [--revision N] [--etag ETAG] [--field KEY=VALUE ...]
[--actor NAME] [--note TEXT] [--json]`

- `ACTION` ∈ the actions pinned for the case's type in `contracts/review_actions.json`.
- `--revision` defaults to the live revision; a mismatch is refused.
- `--field` may only set keys on the pinned human-editable allowlist
  (`title`, `body`, `target`); `modify` requires at least one.
- `--actor` is an explicit attestation. An absent actor is recorded `unknown`; the system
  never infers authorship.

## Decision record

- `decision_id = "dc-" + sha256(canonical({case_id, action, revision, fields, actor, note}))[:16]`
- Durable at `data/review/decisions/<decision_id>.json`, pinned schema.
- Idempotent: the same payload again returns the recorded decision with `DECISION_REPLAY`
  and changes nothing.

## State effects

| action | effect on the case |
| --- | --- |
| `approve` | `open → decided`; the apply is queued for the transaction layer (M4) |
| `modify` | `open → decided`; the modified fields are carried into the apply |
| `defer` | stays `open`, revision +1, deferral recorded with its reason |
| `reject` | `open → closed`; nothing is applied, nothing is deleted |
| bounded resolutions (`resolve_*`) | `open → decided`, only where the type allows them |

## Apply-time revalidation (deterministic, zero model calls)

Before a decision is recorded as `decided`, the current state is re-checked:

1. the case is `open` and the named revision/ETag is live → else `DECISION_STALE` (40);
2. the referenced proposal record exists and answers its schema → else `DECISION_STALE`;
3. the assignment's contract hash still matches the case base → else `DECISION_STALE`;
4. the bundle fingerprint still matches → else `DECISION_STALE`;
5. every operation's `base_hash` still matches live state (create → target absent, revise →
   same hash) and the target is still allowlisted → else `APPLY_BLOCKED` and the decision
   **degrades to stale**: the case goes `stale`, no decision is recorded, band 40.

## Reason codes

| code | severity |
| --- | --- |
| `DECISION_RECORDED` | success |
| `DECISION_REPLAY` | info |
| `DECISION_MALFORMED` | error |
| `DECISION_ACTION_NOT_ALLOWED` | error |
| `DECISION_UNKNOWN_CASE` | error |
| `DECISION_STALE` | error |
| `DECISION_REVALIDATION_FAILED` | warning |
| `DECISION_FIELDS_INVALID` | error |
| `DECISION_DEFERRED` | info |
| `DECISION_REJECTED` | success |
| `APPLY_READY` | success |
| `APPLY_BLOCKED` | warning |

## Exit band

- `0 DONE` — the decision was recorded (approve/modify → `decided`, reject → `closed`,
  defer → still `open`).
- `20 VALIDATION_FAILED` — malformed payload, unknown action for the type, unknown case,
  fields off the allowlist.
- `40 STALE` — the revision/ETag was not live, or apply-time revalidation failed; the
  knowledge base is untouched and the case is marked stale.

## Invariants

1. A decision names one exact revision; a mismatch never applies anything.
2. Decisions are immutable and append-only; a changed mind is a new decision on a new
   revision, never an edit of the old one.
3. `defer` and `reject` write no knowledge; `approve`/`modify` queue an apply that M4 must
   still receipt.
4. No decision path can produce Gold trust: trust tiers arrive in M9 through attestation.
5. The decision record embeds the case revision, the ETag it saw, the actor (or
   `unknown`), and the reason codes that explain it.
6. Replaying an identical decision is a diagnostic replay, never a second effect.

## Acceptance scenarios

- D-1: approve on the live revision → recorded, case `decided`, exit 0, `APPLY_READY`.
- D-2: approve naming a stale revision → refused, case `stale`, exit 40, nothing applied.
- D-3: an ETag mismatch → refused the same way.
- D-4: an action the type does not allow → `DECISION_ACTION_NOT_ALLOWED`, exit 20.
- D-5: `modify` with a field off the allowlist → `DECISION_FIELDS_INVALID`, exit 20.
- D-6: `defer` keeps the case open with revision +1 and a deferral record.
- D-7: `reject` closes the case; the wiki layer is untouched; a later detection re-opens
  occurrence 2.
- D-8: the same decision payload twice → the second is `DECISION_REPLAY`, one record.
- D-9: a revise operation whose target changed on disk after the case opened →
  `APPLY_BLOCKED`, decision degrades to stale, exit 40.
- D-10: bundle drift after the case opened → `DECISION_STALE`, exit 40.
- D-11: a decision on a closed case → `CASE_NOT_OPEN`, exit 20, nothing written.
- D-12: an absent actor is recorded as `unknown`; no authorship is inferred.
- D-13: a recorded decision, and a decision that marks its case stale, leave the derived
  views in `data/projections/` current: the review module asks the projections layer to
  rebuild, as trust and the notebook do. Before 2026-12-09 every decision left catalog,
  counts, index and review stale until `kdx index rebuild`. A refused decision writes no
  view (`tests/test_decision_projections.py`).

