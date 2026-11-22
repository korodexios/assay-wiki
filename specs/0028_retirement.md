# 0028 — Retirement: a tombstone, not a deletion; hard deletion is destructive

Knowledge stops being current. Deleting it would destroy the ledger's subject: the receipts,
the attestation, and every backlink would point at nothing. So retirement is a **reviewed
mutation** that moves a note to a tombstone folder and records why, who, and on what authority.
Hard deletion is a separate, explicitly destructive act, gated behind confirmation, and undo
past that point is refused rather than faked.

## Inputs

- A knowledge note the human asks to retire, with the reason.
- 'contracts/retirement.json': where tombstones live, where the ledger lives, what one plan may
  touch, and that deletion requires confirmation.
- 'contracts/policy.json' retention: 'retired_notes' is a **payload** class — the retired body is
  kept, not a stub — until a human purges it.
- The derived views: the link graph tells the plan which notes point at the retiring note.

## Outputs

- A Review case of kind 'retirement' — a machine may never decide one — naming the note, its
  tier, its backlinks, and the retention class that will hold its body.
- On apply: the note moved into the tombstone folder, one durable retirement record, a receipt,
  and derived views that no longer treat the note as live.
- On restore: the note back at its exact path with its exact bytes, and the retirement record
  marked restored.
- On purge: the retired payloads deleted, a purge record naming exactly what was lost, and undo
  refused from then on.

## State transitions

| Observation | Outcome |
| --- | --- |
| a human asks to retire a live note | queued (31): a Review case, nothing moved |
| the case is approved and applied | the note moves to the tombstone folder; the record, transaction, and receipt are written |
| a retired note is restored | the bytes return to the exact path; the tier and attestation follow the note, because both are hash-bound |
| a restore names a path now occupied | refused (41): nothing is overwritten |
| a purge runs without confirmation | refused (20): deletion is destructive |
| a purge runs confirmed, behind a plan id | the payload is deleted; a later restore is refused (42) naming what was lost |
| the note moved after the preview | stale (40): nothing written |

## Reason codes

| Code | Severity |
| --- | --- |
| 'RETIRE_QUEUED' | info |
| 'RETIRE_APPLIED' | success |
| 'RETIRE_REPLAYED' | info |
| 'RETIRE_RESTORED' | success |
| 'RETIRE_PURGED' | success |
| 'RETIRE_NOT_RETIRED' | info |
| 'RETIRE_BACKLINKS_FOUND' | info |
| 'RETIRE_PATH_OCCUPIED' | warning |
| 'RETIRE_STALE' | warning |
| 'RETIRE_UNDO_REFUSED' | warning |
| 'RETIRE_SCOPE_EXCEEDED' | review |
| 'RETIRE_HELD' | review |
| 'RETIRE_PLAN_UNKNOWN' | error |
| 'RETIRE_CASE_UNKNOWN' | error |
| 'RETIRE_RECORD_INVALID' | error |
| 'RETIRE_UNCONFIRMED' | error |

## Exit bands

| Band | Meaning here |
| --- | --- |
| 0 | the retirement landed, a tombstone was restored or purged, or the ledger was read |
| 10 | nothing to do: not retired, already restored, already in the ledger, or no tombstones |
| 20 | no such plan or case, a path rule refuses, or a destructive act was not confirmed |
| 31 | the retirement is queued in Review, or the plan exceeds the published bound |
| 40 | the note moved after the preview: the plan no longer matches and nothing was written |
| 41 | the restore path is occupied: nothing is overwritten |
| 42 | undo is refused: the payload was purged, and compensation cannot invent it |

## Invariants

1. Retirement is a reviewed mutation. It opens an ordinary Review case of kind 'retirement',
   which is on the human-only list: the machine reviewer caps out before deciding it.
2. A retired note is not deleted. Its body moves into the tombstone folder and its payload is
   retained under the published 'retired_notes' class until a human purges it.
3. Trust follows the note. Retirement and restore never touch the tier or the attestation: both
   are bound to the body hash, and the bytes do not change.
4. Undo is compensation, not a rewrite. A restore returns the exact bytes to the exact path; the
   retirement record is marked restored. Nothing in the ledger is edited.
5. Hard deletion is destructive and explicit: it needs confirmation and a plan id, it records
   what was lost, and undo after it is refused with a reason, not simulated.
6. Derived views are never edited by hand. Retirement moves the note; the index, catalog, and
   backlinks follow because they are rebuilt. A link into a tombstone is a lint finding, not a
   silent rewrite of the linking note.
7. One plan id binds one retirement, and a plan that no longer matches the note's bytes is stale.

## Acceptance scenarios

- **E-1 retirement is a reviewed mutation.** Asking to retire a live note queues a Review case
  (31) naming its tier, its backlinks, and its retention class, and moves nothing. A human
  approval plus apply moves the note, writes the record, and the rebuilt index no longer lists
  it while the lint reports the dangling links.
- **E-2 trust follows the note.** A Gold-attested note retired and restored is still Gold, with
  the same attestation and the same bound hash.
- **E-3 undo is compensation.** A restore returns the exact bytes to the exact path; a second
  restore is a no-op (10); a restore onto a path that is now occupied is refused (41) and
  overwrites nothing.
- **E-4 the plan id is consent.** Replaying an applied plan is a no-op (10) naming the original;
  editing the note after the preview makes the plan stale (40) and writes nothing.
- **E-5 hard deletion is destructive.** A purge without confirmation refuses (20). Confirmed and
  behind a plan id it deletes the retired payload and records the loss; a later restore refuses
  (42) naming what was lost.
- **E-6 retention is declared, not improvised.** A purge touches only retired payloads; live
  notes and ledger records are never in its scope.
- **E-7 the published bound bounds one plan.** Retiring more notes than the bound allows is held
  (31) rather than split silently.
- **E-8 a broken tombstone record is a contract failure.** A retirement record that breaks its
  pinned schema is named by 'kdx doctor' as an error and by 'kdx retire list' as unreadable.

