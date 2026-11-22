# 0022 — Upgrade and migration: declared edges, plan-id consent, hash-checked rollback

A vault outlives the kit that made it. Upgrading it is a ladder, not a leap: a zero-write
preview names an exact plan id, only **declared** version edges are ever traversed, provably
disjoint edits merge on their own, collisions become ordinary Review cases, and rollback is
checked against hashes before it touches a byte.

## Inputs

- `data/state.json` — the vault's durable state record: the schema, protocol, and policy
  versions it was last written at, and the kit identity that wrote it. Absent means version
  `0`: a vault older than the record.
- `contracts/layout.json` → the `migration` section: the state file, the **declared edges**
  (`from`, `to`, the actions each runs, and the fields each touches), the file classes with
  their merge policies (`keep`, `merge`, `replace`), the snapshot folder, and the bound on plan
  actions. Part of the pinned bundle.
- The last upgrade record, if any: the per-file hashes that were live when the kit last wrote.
- The live vault.

## Outputs

- A preview: the edge it would traverse, and one action per file — `unchanged`, `apply`,
  `adopt`, `keep`, `replace`, `merge`, `collision` — each naming the recorded, live, and target
  hash. A preview writes nothing.
- A plan id: the fingerprint of the actions and the state they were computed against.
- On apply: a pre-mutation snapshot in disposable space, the applied actions, one durable
  upgrade record per apply (`data/upgrades/<upgrade_id>.json`) holding the edge, the plan id, and
  the before/after hash of every file touched, and one Review case per collision.
- A rollback preview and apply: the files the upgrade touched, each restored only if its live
  hash still equals the hash the upgrade wrote.

## The merge decision, per file

| Recorded | Live | Target | Decision |
| --- | --- | --- | --- |
| any | = target | = live | `unchanged` |
| = live | — | ≠ live | `apply` — the kit may write; nobody edited it |
| absent | — | any | `adopt` — new to the kit |
| ≠ live | — | = live | `keep` — the human already has the target form |
| ≠ live | — | ≠ live, class `keep` | `keep` — captured material is never rewritten |
| ≠ live | — | ≠ live, class `replace` | `replace` — disposable or contract state |
| ≠ live, disjoint fields | — | ≠ live, class `merge` | `merge` — provably disjoint, auto-merged |
| ≠ live, overlapping fields | — | ≠ live, class `merge` | `collision` — an ordinary Review case |

Disjointness is computed, not assumed: the recorded and live JSON are compared field by field,
and the edge names the fields it touches. If the two sets do not intersect, the merge is
provably disjoint. Anything that cannot be compared — a malformed record, an edge that names
no fields for a file it rewrites — is a collision, never a silent overwrite.

## State transitions

| From | To | Trigger |
| --- | --- | --- |
| an unrecorded vault | version 1 | the declared edge `0 → 1` is previewed and applied behind its plan id |
| a current vault | current | a preview finds no edge: `UPGRADE_NOTHING_TO_DO` (10) |
| a previewed plan | applied | the apply repeats the preview and the plan id matches |
| a previewed plan | stale | the vault moved under the preview: the plan id no longer matches (40) |
| an applied upgrade | rolled back | a rollback preview, then its apply, with every hash still matching |
| an applied upgrade | refused rollback | a file moved since the upgrade: hash mismatch (41), nothing touched |
| a collision | a Review case | an `upgrade_merge` case with bounded actions, decided like any other |

## Reason codes

| Code | Severity |
| --- | --- |
| `UPGRADE_STATE_REPORTED` | info |
| `UPGRADE_STATE_MISSING` | info |
| `UPGRADE_EDGE_UNDECLARED` | error |
| `UPGRADE_CLASS_UNDECLARED` | warning |
| `UPGRADE_PLAN_PREVIEWED` | success |
| `UPGRADE_PLAN_REQUIRED` | error |
| `UPGRADE_PLAN_TOO_LARGE` | error |
| `UPGRADE_PLAN_STALE` | warning |
| `UPGRADE_NOTHING_TO_DO` | info |
| `UPGRADE_APPLIED` | success |
| `UPGRADE_SNAPSHOT_RECORDED` | info |
| `UPGRADE_MERGE_KEPT` | info |
| `UPGRADE_COLLISION_QUEUED` | review |
| `UPGRADE_ROLLBACK_PREVIEWED` | success |
| `UPGRADE_ROLLBACK_APPLIED` | success |
| `UPGRADE_ROLLBACK_HASH_MISMATCH` | warning |
| `UPGRADE_RECORD_INVALID` | error |

## Exit bands

| Band | Meaning here |
| --- | --- |
| 0 | a plan was previewed, an upgrade applied, or a rollback applied |
| 10 | the vault is already current, or there is nothing to roll back |
| 20 | no declared edge connects the two versions, no plan id was given, or a durable record breaks its schema |
| 31 | the upgrade applied and left collisions in Review awaiting decisions |
| 40 | the plan id no longer matches the live vault: preview again |
| 41 | rollback refused: a file moved since the upgrade wrote it |

## Invariants

1. Only declared edges are traversed. Two versions with no declared edge stop with
   `UPGRADE_EDGE_UNDECLARED`: the kit never guesses a migration.
2. A preview writes nothing at all — no state file, no snapshot, no record.
3. The plan id binds the apply to the preview: it is a hash over the actions and the vault
   state they were computed against. A moved vault makes it stale (40), never silently re-planned.
4. Every apply takes a pre-mutation snapshot of exactly the files it will touch, in disposable
   space, before it touches any of them.
5. Captured material is never rewritten by an upgrade: the `keep` class wins on conflict.
6. A merge happens only when disjointness is **computed** from the recorded and live bytes.
   Anything unprovable becomes a Review case.
7. Every apply is recorded durably with the before/after hash of every file it touched, and the
   record answers a pinned schema.
8. Rollback is hash-checked per file: one moved file refuses the whole rollback (41) and leaves
   every byte alone.
9. Retry is idempotent: a plan id already in the durable ledger is reported as
   `UPGRADE_NOTHING_TO_DO` (10) and writes nothing a second time.
10. A rolled-back record stops being the baseline: it no longer describes what the kit last
    wrote, so the same edge can run again — behind a fresh plan id, because the vault has
    genuinely moved. The old plan id is refused as stale (40), never silently re-planned.10. A collision is an ordinary Review case with bounded actions; the upgrade never resolves one
    by itself.

## Acceptance scenarios

- **U-1 an unrecorded vault adopts version 1.** A vault with no state file previews the declared
  edge `0 → 1` and, behind its plan id, writes the state record and the role markers; the next
  preview reports nothing to do.
- **U-2 no declared edge stops the kit.** A vault recorded at a version with no declared edge to
  the current one refuses with `UPGRADE_EDGE_UNDECLARED` (20) and writes nothing.
- **U-3 an unedited record is applied.** A durable record nobody touched is rewritten by the edge,
  snapshotted first, and named in the upgrade record with its before and after hashes.
- **U-4 a disjoint edit merges.** A human changed field A, the edge touches field B: the merge is
  provably disjoint, applied, and reported with `UPGRADE_MERGE_KEPT`.
- **U-5 an overlapping edit becomes a Review case.** Both touched field B: the file is a
  `collision`, an `upgrade_merge` case is opened (31), and the file is left exactly as the human
  left it.
- **U-6 captured material is never rewritten.** A raw note the human edited keeps the human's
  bytes.
- **U-7 rollback is hash-checked.** Rolling back the upgrade restores every file it touched; if
  one file moved afterwards, the rollback refuses (41) and touches nothing.
- **U-8 retry is idempotent.** Applying the same plan id twice: the second run writes nothing and
  reports `UPGRADE_NOTHING_TO_DO` (10).


## Phase 2 additions (L-01, L-02, B2-07, B2-08)

- An apply reads every file, checks it against the plan's live hash (a moved file makes the plan
  stale), and takes every `pre` snapshot before it writes anything.
- The durable upgrade record, with the final `after_hash` of every file, is saved **before** the
  first file is written. A death mid-apply therefore leaves a record that rollback can use.
- Rollback treats a file that still holds its `before_hash` as untouched, checks that every needed
  snapshot exists before restoring the first file, and refuses without changing anything otherwise.
