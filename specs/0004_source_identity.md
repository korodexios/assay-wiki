# Spec 0004 — Source identity

## Purpose

A **source** is captured material in the capture layer. Its identity is precise and
never inferred: a normalized-body hash, a stored-file hash, a canonicalized locator, and
an explicit family chain. Editing an already-captured source is **drift** — a signal,
never silent re-acceptance.

## Inputs

- a path inside the capture layer (`raw/` by configuration),
- an optional explicit `--supersedes SOURCE_ID`,
- an optional explicit `--origin external|human|ai|mixed` (an attestation, never a guess),
- an optional explicit `--language CODE` (declared, never detected).

## Outputs

- `SourceIdentity`: `source_id`, `body_hash`, `file_hash`, `locator`, `captured_at`,
  `origin`, `language`, `supersedes`, `superseded_by`, `record_hash`.
- one durable record per source at `<durable>/sources/<source_id>.json`, validated against
  `contracts/schemas/source.schema.json`.
- CLI `kdx source capture PATH [--supersedes ID] [--origin O] [--language C] [--json]`,
  `kdx source list [--json]`, `kdx source show SOURCE_ID`.

## Identity rules

1. `body_hash` = SHA-256 over the **normalized** text: CRLF/CR folded to LF, per-line
   trailing whitespace removed, runs of blank lines collapsed to one, trailing blank lines
   removed, Unicode NFC.
2. `file_hash` = SHA-256 over the exact stored bytes. Two files with the same body and
   different bytes share `body_hash` and differ in `file_hash`.
3. `source_id` = `"src-"` + the first 16 hex digits of `body_hash`. Identical bodies are
   the same source; duplicate locators are reported by the scan, never merged silently.
4. `locator` is vault-relative, POSIX, with no `.`, `..`, absolute prefix, or trailing
   separator. A path outside the vault or outside the capture layer is refused.
5. `origin` is `unknown` unless explicitly attested. Nothing in this system infers
   authorship from prose, Git metadata, or timestamps.
6. `captured_at` is recorded at capture time; it is never derived from the filesystem.

## State transitions

```
(unregistered) ──capture──▶ registered
registered ──file bytes changed on disk──▶ drifted      (the record is never rewritten)
registered ──file gone──▶ vanished                      (the record stays: nothing deletes)
registered ──capture --supersedes──▶ superseded_by appended on the older record
```

There is no transition that rewrites a captured source's hashes, and none that deletes a
record.

## Reason codes emitted

| code | severity |
| --- | --- |
| `SOURCE_CAPTURED` | success |
| `SOURCE_ALREADY_REGISTERED` | info |
| `SOURCE_NEW` | info |
| `SOURCE_DRIFT` | review |
| `SOURCE_MISSING` | warning |
| `SOURCE_DUPLICATE` | info |
| `SOURCE_LOCATOR_INVALID` | error |
| `SOURCE_OUTSIDE_LAYER` | error |
| `SOURCE_UNREADABLE` | error |
| `SOURCE_RECORD_INVALID` | error |
| `SOURCE_SUPERSEDES_UNKNOWN` | error |
| `SOURCE_NOT_FOUND` | error |
| `SOURCE_SET_OK` | success | every source record answers the pinned schema and every family chain resolves |

## Exit bands

- `kdx source capture`: `0` registered (or already registered — an idempotent replay),
  `20` a refused locator/origin/chain/record, `50` when the module is not registered.
- `kdx source list`: `0`.
- `kdx source show`: `0` found, `20` unknown id.

## Invariants

- I-1: a record's `body_hash`/`file_hash` never change once written.
- I-2: capture is idempotent: capturing the same bytes twice returns the same record and
  writes nothing new.
- I-3: a family chain names only ids that exist.
- I-4: every record validates against the pinned schema, and every record carries the
  kit/schema/protocol/policy stamps of the build that wrote it.
- I-5: nothing in this capability deletes a file or a record.

## Acceptance scenarios

- A-1: capturing a note writes one record whose hashes match the bytes on disk.
- A-2: capturing the same file again is `SOURCE_ALREADY_REGISTERED` and changes nothing.
- A-3: two files with the same normalized body (different line endings) share a
  `source_id` and are reported as duplicates by the scan.
- A-4: editing a captured file yields `SOURCE_DRIFT` and leaves the record untouched.
- A-5: `--supersedes src-deadbeefdeadbeef` for an unknown id is refused with
  `SOURCE_SUPERSEDES_UNKNOWN` and writes nothing.
- A-6: a path outside the capture layer is refused with `SOURCE_OUTSIDE_LAYER`.
- A-7: a record edited by hand into an invalid shape is reported `SOURCE_RECORD_INVALID`.
