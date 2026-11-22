# 0034 — Interchange: export-only knowledge, provenance, and a redacted support bundle

## Purpose

Knowledge leaves the vault through one door, and that door only opens outward.
Interchange produces three things for a destination outside the vault: a knowledge
interchange bundle (the canonical notes plus a manifest that binds them to the state they
were read from), a provenance export (the four distinct things the ledger actually proves —
sources, authorship origin, verification, and the durable revision references), and a
redacted support bundle for diagnosis: counts, states, reason codes, and fingerprints, with
no note bodies, no secrets, and no vault paths in it.

Interchange never imports. Anything that comes back re-enters through the ordinary capture
path and ordinary Review. The layer is dormant by default: disabled, it is not loaded, and
it does zero scan, export, or interface work.

## Inputs

- The live knowledge layer as the layout and trust layers see it: notes, their hashes, their
  tiers, and whether those tiers are honest for the bytes on disk.
- The durable ledgers: source identities, attestations, verification events, transactions,
  receipts, and Review cases — read, never rewritten.
- A destination path supplied by the host, which must live outside the vault.
- The pinned interchange contract: folders, id prefix, the export kinds, the bounds, and the
  redaction rules.

## Outputs

- A durable export record per export (data/interchange/exports/ix-<16>.json): the kind, the
  destination, the manifest fingerprint, the counts, the actor, and the kit stamps.
- Outside the vault, at the destination: a manifest, the exported notes, and either the
  provenance document or the redacted support document.
- A preview: the same manifest with nothing written, identified by the plan id that the write
  later requires.

## Objects

Export record — schema_version, export_id (ix-<16hex>, a pure function of the kind, the
destination, and the manifest fingerprint), kind (knowledge, provenance, support),
destination, manifest_fingerprint, fingerprint (the knowledge state it was read from),
counts {notes, gold, silver, bronze, stale_tiers, sources, cases, transactions}, state
(previewed, written, replayed, stale), actor, stamps.

Manifest — the kit, schema, protocol, and policy versions, the export kind, the knowledge
fingerprint, the counts, and the per-note path plus content hash.

Support document — counts and tallies only: notes by tier, tier staleness, cases by kind and
state, transactions and receipts by verdict, reason-code tallies, the contract bundle
fingerprint, and the module health counts. Never a note body, never a path, never a secret.

## State transitions

previewed -> written      (the exact plan id was presented and the destination accepted it)
previewed -> stale        (the knowledge fingerprint moved between preview and write)
written -> replayed       (the same plan id presented again; nothing is rewritten)

## Reason codes

| Code | Severity | Meaning |
| --- | --- | --- |
| INTX_READY | info | the interchange layer is loaded and its contract is readable |
| INTX_EMPTY | info | there is no knowledge to export |
| INTX_PREVIEW | success | a zero-write export preview was computed and identified |
| INTX_EXPORTED | success | the bundle was written outside the vault and recorded |
| INTX_REPLAYED | info | that export was already written; the original record stands |
| INTX_HELD | review | the export is waiting: nothing was written |
| INTX_KIND_UNKNOWN | error | the export kind is not published by the interchange contract |
| INTX_DESTINATION_REQUIRED | error | no destination was named |
| INTX_DESTINATION_INSIDE | error | the destination is inside the vault; interchange writes only outside |
| INTX_DESTINATION_UNWRITABLE | error | the destination could not be written |
| INTX_PLAN_UNKNOWN | error | no preview carries that plan id |
| INTX_STALE | warning | the knowledge layer moved between the preview and the write |
| INTX_LIMIT_EXCEEDED | warning | the export exceeds a pinned bound |
| INTX_RECORD_INVALID | error | an export record breaks its pinned schema |
| INTX_REDACTED | info | the support document carries counts and codes only: no bodies, no paths, no secrets |

## Exit bands

0 done (written, or a support document answered), 10 nothing to export or a replay,
20 fatal: no destination, a destination inside the vault, an unwritable destination, an
unknown plan id, or a broken record, 31 a preview awaiting the exact plan id, 40 the
knowledge layer moved since the preview.

## Invariants

1. Export-only. Interchange never reads a destination, never imports, and never re-enters
   knowledge; anything that comes back goes through capture and Review like everything else.
2. Destinations live outside the vault. A destination inside the vault is refused by name.
3. Interchange never mutates the knowledge layer. Its only durable write is the export
   record, which is a ledger entry, not a second store of knowledge.
4. A manifest binds the exact knowledge fingerprint and the kit versions it was read with.
5. Preview then exact plan id, or nothing is written. If the layer moved, the preview is
   stale and the write refuses.
6. The support document is redacted by construction: counts, states, codes, and
   fingerprints only. No note body, no vault path, no secret appears in it.
7. Provenance export states what the ledger proves and no more: origin stays unknown when it
   cannot be proven, a stale verification is exported as stale, and a tier is exported with
   whether the bytes still earn it.
8. Idempotence: presenting the same plan id again is a replay that returns the original
   record without rewriting the destination.
9. Bounds are pinned: note count and document size bounds come from the contract, and
   exceeding them routes to a named warning rather than a silent truncation.
10. Dormant by default: disabled, the layer is not loaded and creates no folder.

## Acceptance scenarios

- I-1 A vault with notes: a knowledge preview names the plan id, the manifest fingerprint, and
  the counts, and writes nothing anywhere.
- I-2 Presenting the plan id writes the manifest, the notes, and the export record; the
  knowledge layer's bytes are unchanged.
- I-3 A destination inside the vault is refused (20) naming the code; no record is written.
- I-4 No destination is refused (20).
- I-5 Editing a note between preview and write makes the plan stale (40); nothing is written.
- I-6 Presenting the plan id again is a replay (10) with the original record.
- I-7 A provenance export carries, per note: tier, whether the bytes still earn it, origin,
  the attestation or decision that granted it, and the source identities with both hashes.
- I-8 A support document contains no note body, no vault path, and no secret; it carries tier
  counts, case kinds and states, transaction and receipt verdict tallies, reason-code tallies,
  and the contract bundle fingerprint.
- I-9 An empty knowledge layer answers 10 with no destination written.
- I-10 A bound exceeded is a named warning and a refusal to write (20 for the write path).
- I-11 A disabled interchange layer is not loaded, answers no command, and creates no folder.
- I-12 A broken export record is a contract failure (20) and a doctor error.
- I-13 The redaction backstop catches the vault root in native, forward-slash and JSON-escaped
  form, in any letter case, and refuses forbidden keys by exact key name at any depth.
- I-14 An unknown kind is `INTX_KIND_UNKNOWN`; a support document shown without a destination is
  verdict `shown`; the actor is recorded; a destination that contains the vault is refused; a
  symlinked note never leaves the vault.
