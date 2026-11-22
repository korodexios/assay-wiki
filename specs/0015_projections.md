# 0015 — Derived projections and the activity log

Projections are rebuildable views of durable truth: an index note, a machine catalog, a
review queue, counts, and a human-readable activity log. They are never a second
authority. Anything that reads a projection must be able to rebuild it from durable
records alone, byte for byte.

## Inputs

- Durable records: `data/sources/*.json`, `data/review/cases/*.json`,
  `data/review/decisions/*.json`, `data/transactions/*.json`, `data/receipts/*.json`.
- The knowledge layer: every `wiki/**.md` note (path, bytes, outgoing markdown links).
- The pinned contract bundle fingerprint from `selfcheck`.

## Outputs

| Path | Kind | Authority |
| --- | --- | --- |
| `data/projections/index.md` | human index note | derived |
| `data/projections/catalog.json` | machine catalog, pinned schema | derived |
| `data/projections/counts.json` | counts by state, pinned schema | derived |
| `data/projections/review.md` | the open review queue | derived |
| `data/activity/activity.log` | append-only human-readable proof | derived |

Every projection names the state it was derived from with a `state_fingerprint`: the
sha256 of a canonical list of `(kind, id, hash)` tuples over every durable record and
every knowledge note, plus the bundle fingerprint. No wall-clock value is written into a
projection, because a wall clock would make the same state produce different bytes.

## Operations

- `kdx index rebuild [--json]` — recompute every projection. Writes only when the
  computed fingerprint differs from the stored one.
- `kdx index status [--json]` — report whether the projections match durable truth,
  without writing.
- `kdx lint [--json]` — the catalog pass with findings: unreadable notes, empty notes, and
  broken links inside the knowledge layer. Writes nothing.

## State transitions

`absent → current` on the first rebuild; `current → current` with zero writes when the
fingerprint matches; `stale → current` on any rebuild; `tampered → current` — a
projection edited on disk is reported as stale and replaced, never merged.

## Reason codes

| Code | Severity |
| --- | --- |
| `PROJECTION_REBUILT` | success |
| `PROJECTION_UNCHANGED` | info |
| `PROJECTION_STALE` | warning |
| `PROJECTION_INVALID` | error |
| `ACTIVITY_REBUILT` | success |
| `LINT_OK` | success |
| `LINT_NOTE_UNREADABLE` | error |
| `LINT_NOTE_EMPTY` | warning |
| `LINT_LINK_BROKEN` | warning |

## Exit band

- `kdx index rebuild`: `0 DONE` rebuilt, `10 NO_WORK` already current (zero writes),
  `20 VALIDATION_FAILED` a projection or record breaks the pinned schema.
- `kdx index status`: `0` current, `10` stale (work available), `20` invalid.
- `kdx lint`: `0` clean, `11 WORK_REQUIRED` findings exist, `20` unreadable note.

## Invariants

1. A projection never contains a wall-clock value: the same durable state always yields
   byte-identical projections.
2. Rebuild writes only inside `data/projections/` and `data/activity/`; it never touches
   `raw/`, `review/`, or `wiki/`.
3. A projection is derived from durable records only — never from another projection.
4. A rebuild that changes nothing writes nothing: no file is opened for writing when the
   fingerprint matches.
5. The activity log is ordered by `(written_at, receipt_id)` over receipts, so a rebuild
   reproduces it exactly; a receipt that breaks the schema is named and skipped.
6. `kdx lint` and `kdx index status` perform zero writes and zero model or memory calls.
7. The paths that change knowledge bytes outside the sweep ask this layer to rebuild before they
   return: the sweep after it applies a decision, the trust layer after an attestation apply or a
   tier change. A vault that has done work therefore carries `data/projections/` and
   `data/activity/`; their absence is a reported fact about a vault that has not, never a claim
   about one that has. Every other durable write — opening a Review case, recording a decision —
   leaves the views stale until the next rebuild, and `kdx index status` and `kdx doctor` say so
   instead of letting a stale view read as current.

## Acceptance scenarios

- P-1: a fresh vault with one applied decision → rebuild writes all five files; the index
  note names the note, the receipt, and the open-case count.
- P-2: rebuild twice → the second run exits 10 and no projection file's mtime or bytes
  change.
- P-3: apply another decision → the fingerprint changes, rebuild exits 0, and the catalog
  gains the new note with its content hash.
- P-4: a projection edited by hand → `kdx index status` exits 10 with
  `PROJECTION_STALE`; a rebuild replaces it and the bytes match the untouched twin.
- P-5: `catalog.json` edited into invalid JSON or a schema-breaking shape → `kdx lint`
  and `kdx doctor` name `PROJECTION_INVALID` with the file.
- P-6: a wiki note with a link to a note that does not exist → `kdx lint` reports
  `LINT_LINK_BROKEN` with both paths and exits 11; a clean vault exits 0 with `LINT_OK`.
- P-7: the activity log rebuilt from receipts is byte-identical to the one written during
  the run, and a tampered receipt record is named and skipped rather than guessed.
- P-8: an operation that writes knowledge outside the sweep — an attestation apply — leaves the
  five derived views present and current; `kdx index status` exits 0 without a manual rebuild.

