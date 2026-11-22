# 0013 — Recovery: explicit, conservative, receipted

## Purpose

Health checks report; recovery repairs, and only when it can prove what it is doing. A
non-terminal journal names the last completed phase; recovery either finishes the
transaction from its durable commit or compensates from the staged pre-state, and refuses
when the world moved underneath it.

## Inputs

- `kdx recover [--json]` — repair every non-terminal transaction.
- `kdx txn health [--json]` — report them without touching anything.
- `kdx recover show` [--json] — the same report from the recovery module itself.

## Decision table

| journal phase | files on disk | action |
| --- | --- | --- |
| `prepared` | untouched | mark `aborted`; receipt verdict `failed`; nothing to undo |
| `files_applied` | post-bytes | restore the staged pre-bytes; mark `recovered`; receipt `pass` |
| `backup_recorded` | post-bytes | same as above, using the backup manifest |
| `committed` | post-bytes | complete: write the missing receipt, mark `finalized`; receipt `pass` |
| any | a live hash that is neither the before nor the after hash | **refuse**: `RECOVERY_CONFLICT`, exit 41 |

## Reason codes

| code | severity |
| --- | --- |
| `RECOVERY_STARTED` | info |
| `RECOVERY_COMPLETED` | success |
| `RECOVERY_FINISHED` | success |
| `RECOVERY_CONFLICT` | error |
| `RECOVERY_NOTHING_TO_DO` | info |
| `RECOVERY_BACKUP_MISSING` | error |
| `TXN_INTERRUPTED` | warning |

## Exit band

- `10 NO_WORK` — nothing interrupted.
- `0 DONE` — every interrupted transaction was finished or compensated, each receipted.
- `41 CONFLICT` — at least one transaction refused because post-crash edits were found;
  nothing was overwritten.
- `20 VALIDATION_FAILED` — a journal record does not answer the pinned schema.

## Invariants

1. Recovery never overwrites bytes a human changed after the crash.
2. Recovery never deletes a receipt or a journal; it appends.
3. Recovery is itself receipted, with the transaction id as its subject.
4. Running recovery twice is a no-op: the second run reports `RECOVERY_NOTHING_TO_DO`.
5. While any journal is non-terminal, preflight is blocked: nothing new starts.

## Acceptance scenarios

- C-1: crash before any file write → the journal is aborted, no file exists, receipt
  `failed`, exit 0.
- C-2: crash after the files were applied → the pre-state is restored, journal
  `recovered`, receipt `pass`.
- C-3: crash after commit but before the receipt → recovery writes the receipt and marks
  the transaction `finalized`; the note stays.
- C-4: after the crash a human edits the note → recovery refuses with
  `RECOVERY_CONFLICT`, exit 41, the human's bytes survive.
- C-5: recovery twice → the second run exits 10 and writes nothing.
- C-6: an interrupted journal makes `kdx preflight` exit 12 until recovery clears it.


## Phase 2 additions (R-01, R-02)

- A journal in `prepared` is aborted only if every target still holds the bytes the transaction
  started from. Files are written before their phase is recorded, so a `prepared` journal over
  touched files is compensated from the staged pre-state like any later phase.
- One unreadable (truncated) journal does not stop recovery of the others: they are recovered, the
  unreadable ones are reported in `problems` with `TXN_RECORD_INVALID`, and each is a preflight
  blocker (`BLOCKED_TRANSACTION`) until a human repairs or removes it.

## Concurrency and backups (R-07, R-08)

- One writer at a time: `apply_operations` holds `var/locks/txn.lock` for the whole transaction. A
  second writer finds it held and is `blocked` (`BLOCKED_TRANSACTION`); a lock older than ten
  minutes belongs to a dead writer and is taken over.
- The staged pre-state and the backups live in `var/`, which is disposable by contract. If `var/`
  is deleted while a journal is interrupted, recovery refuses with `RECOVERY_BACKUP_MISSING` and
  leaves the journal for a human instead of guessing; it never overwrites a file from missing bytes.
