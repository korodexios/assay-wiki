# 0012 — Receipts: the definition of success

## Purpose

Every durable operation ends in one immutable receipt. The receipt is what "it worked"
means: recovery completes *from* a matching terminal receipt, undo is receipt-linked, and
a retry returns the original receipt instead of re-applying.

## Record

- `receipt_id = "rt-" + sha256(canonical body)[:16]` where the body is the subject, the
  transaction id, the verdict, the result hashes, and the stamps.
- Durable at `data/receipts/<receipt_id>.json`, pinned by
  `contracts/schemas/receipt.schema.json`.
- Fields: `subject` (`decision:<id>` / `proposal:<id>` / `transaction:<id>`),
  `transaction_id`, `verdict` (`pass | continue | held | failed`),
  `changed` (did the knowledge base change), `operations` (target + before/after hashes),
  `result_hashes`, `reason_codes`, `compensates`, `mode`, `stamps`, `written_at`, and the
  embedded transaction record.

## Rules

1. A receipt is never edited. A later event is a new receipt.
2. Exactly one terminal `pass` receipt per subject; a second apply of the same subject
   returns it (`RECEIPT_REPLAY`).
3. `held` and `continue` receipts exist so a host can see what stopped, and they never
   claim `changed: true`.
4. Receipts are durable; any index or rollup over them is a rebuildable projection, never a
   second store.
5. Every receipt embeds the reason codes that explain it, so a machine and a human read the
   same answer.

## Reason codes

| code | severity |
| --- | --- |
| `RECEIPT_WRITTEN` | success |
| `RECEIPT_REPLAY` | info |
| `RECEIPT_NOT_FOUND` | error |
| `RECEIPT_RECORD_INVALID` | error |
| `RECEIPT_MISSING` | warning |

## Exit band

- `kdx receipt show RECEIPT_ID` / `kdx receipt list [--json]`: `0`, `20` for an unknown id.
- Receipts never decide a band on their own; the command that writes one does.

## Invariants

1. A receipt whose verdict is `pass` always carries the result hashes of what it wrote.
2. A receipt whose record breaks the pinned schema is named by diagnostics and skipped by
   `list`; the system never rewrites it.
3. `changed` is computed from the operations, never asserted: an apply that wrote nothing
   reports `changed: false`.

## Acceptance scenarios

- R-1: applying a decision writes exactly one receipt with verdict `pass`, `changed: true`,
  and the result hashes of the written note.
- R-2: retrying the apply returns that receipt with `RECEIPT_REPLAY` and writes nothing.
- R-3: a receipt file edited on disk is reported by `kdx doctor` and skipped by `list`.
- R-4: a recovery that refused writes a `failed` receipt with its reason codes.

