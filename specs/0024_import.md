# 0024 — Import: an existing vault arrives as captured material, reconciled by identity

A personal vault that already exists — Obsidian, a folder of Markdown, an exported wiki —
enters as **input**, not as knowledge. Nothing in the user's folder is moved, renamed, or
rewritten. The kit copies bytes into the capture layer and registers source identity, so a
second import of the same folder reconciles instead of duplicating.

## Inputs

- An external folder: any readable directory that is **not** one of the vault's own layer
  roots. The user's notes stay exactly where they are.
- `contracts/import.json`: the extensions that are notes, what to ignore (dot files, caches,
  attachment folders), the per-import file bound, the per-file byte bound, the capture folder
  naming under the raw layer, and the attested origin of imported material (`external`).
- The durable source records already registered by the identity module.

## Outputs

- A preview, writing nothing: every candidate file, its file hash and body hash, and the
  decision the import would take — `new | duplicate | drift | collision | ignored` — plus a
  plan id over exactly that.
- An apply: copies of the accepted bytes under the capture layer, one source record each
  (body hash, file hash, canonical locator, family chain when the bytes supersede an older
  capture), and one durable import record naming the plan id, the collection, and every
  source id.
- Review cases for what the kit will not decide alone: a name collision inside the corpus, or
  a corpus larger than the published per-import bound.

## State transitions

| Candidate | Decision | Why |
| --- | --- | --- |
| no record with this body hash, no record at this locator | `new` | capture it |
| a record with this body hash already exists | `duplicate` | identity is content: nothing is captured twice |
| a record at this locator has different bytes | `drift` | capture the new bytes as a source that supersedes the old; the old capture is never rewritten |
| two candidate files map to one locator | `collision` | held for a human: the kit never picks a winner |
| ignored by the contract (dot file, cache, non-note) | `ignored` | named in the preview, never silently dropped |

| Command | Outcome |
| --- | --- |
| preview | a plan id; nothing written |
| apply with that plan id | copies, source records, one import record |
| apply with a different or absent id | refused (20) or stale (40) |
| apply again with the same id | `IMPORT_NOTHING_NEW` (10): the ledger already carries it |
| re-import the same folder later | every candidate is `duplicate` → 10, zero writes |

## Reason codes

| Code | Severity |
| --- | --- |
| `IMPORT_PREVIEWED` | success |
| `IMPORT_APPLIED` | success |
| `IMPORT_NOTHING_NEW` | info |
| `IMPORT_DUPLICATE_SKIPPED` | info |
| `IMPORT_DRIFT_SUPERSEDES` | warning |
| `IMPORT_COLLISION_HELD` | review |
| `IMPORT_SCOPE_EXCEEDED` | review |
| `IMPORT_IGNORED` | info |
| `IMPORT_SOURCE_MISSING` | error |
| `IMPORT_SOURCE_NOT_FOLDER` | error |
| `IMPORT_SOURCE_IS_LAYER` | error |
| `IMPORT_SOURCE_EMPTY` | info |
| `IMPORT_FILE_UNREADABLE` | error |
| `IMPORT_FILE_TOO_LARGE` | warning |
| `IMPORT_PLAN_STALE` | warning |
| `IMPORT_PLAN_REQUIRED` | error |
| `IMPORT_RECORD_INVALID` | error |

## Exit bands

| Band | Meaning here |
| --- | --- |
| 0 | the import was previewed, or applied with its plan id |
| 10 | nothing new: every candidate is already registered by identity, or this plan id is already in the ledger |
| 20 | the source path is missing, is a file, is one of the vault's own layers, the plan id is absent, or a durable import record breaks its schema |
| 31 | a collision or an oversized corpus is held in Review; nothing was captured |
| 40 | a file changed after the preview: the plan id no longer describes the corpus |

## Invariants

1. The user's folder is never written to: import copies bytes into the capture layer and
   registers identity; it does not move, rename, or rewrite a single byte outside the vault.
2. Import never implies trust. Imported material is captured input; the knowledge layer is
   untouched, and every note that later reaches it starts at Bronze unless attested or reviewed.
3. Identity is content. Re-importing the same corpus registers nothing new; a re-import is a
   reconciliation report, not a second copy.
4. Drift is a signal, never silent re-acceptance: the new bytes become a new source that
   supersedes the old capture, and the old record is never rewritten.
5. A preview writes nothing, and the plan id binds the apply to exactly the file hashes the
   human saw. One changed file makes the plan stale (40).
6. What the kit cannot decide becomes an ordinary Review case with bounded actions: a collision
   inside the corpus, or a corpus beyond the published bound. Import never guesses.
7. Every apply is recorded durably — plan id, collection, source ids, hashes — so the import is
   auditable and a retry is a no-op.
8. The vault's own layers are not importable material: knowledge does not re-enter as input
   without review.

## Acceptance scenarios

- **I-1 preview writes nothing.** A folder of notes previews as `new` for every file, with a
  plan id, and the vault is byte-for-byte unchanged.
- **I-2 apply captures and records.** Apply copies the bytes under the capture layer, registers
  one source per file with origin `external`, and writes one import record naming the plan id.
- **I-3 re-import reconciles.** The same folder imported again reports every candidate as
  `duplicate` and exits 10 with zero writes; the source count does not move.
- **I-4 drift supersedes.** One file edited between imports is captured as a new source that
  supersedes the old; the old record still exists and is marked superseded.
- **I-5 a collision is held.** Two files that map to one locator open one Review case (31) and
  capture nothing.
- **I-6 an oversized corpus is held.** More candidates than the published bound open a
  `scope_exceeded` case (31) instead of importing thousands of files.
- **I-7 a stale plan id is refused.** Change one file after the preview; apply refuses (40) and
  writes nothing.
- **I-8 the vault is not its own input.** Importing a layer root is refused (20) with
  `IMPORT_SOURCE_IS_LAYER`; a missing path or a plain file is refused (20).

