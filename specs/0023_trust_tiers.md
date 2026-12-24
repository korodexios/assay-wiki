# 0023 — Trust tiers: Bronze, Silver, Gold, bound to a hash and honest about how they got there

A tier is not a folder and not a mood. It is metadata carried by the knowledge note itself,
bound to the exact bytes that earned it, and it tells the truth about how far the content
actually got. Gold is reachable only through a recorded human attestation; a machine reviewer
caps at Silver; an edited note goes stale instead of lying.

## Where the tier lives

A knowledge note may carry one machine-written block at the very top, between two `---`
delimiter lines:

```markdown
---
kdx-wiki:
  tier: gold
  attestation: at-1a2b3c4d5e6f7a8b
  bound_hash: <64 lowercase hex of the body below>
  origin: external
---

The body the human reads.
```

- The block is written only by the trust module, and only through the transaction spine.
- `bound_hash` is the hash of the **body** — everything after the closing delimiter — so the
  block never refers to itself.
- A note with no block is Bronze by default, with `origin: unknown`: the kit does not guess.
- A block that is malformed — an unknown tier, a hash that is not 64 hex, a missing key — makes
  the note report tier `unknown` with `TRUST_FRONT_MATTER_INVALID`. A broken block never
  silently degrades to Bronze.

## Inputs

- The knowledge layer: every `*.md` note under the configured wiki root.
- `contracts/trust.json`: the tier names and their order, the block delimiters and key names,
  the machine ceiling (`silver`), the actor kinds that may grant each tier, the attestation
  folder, and the bound on notes one attestation may touch. Part of the pinned bundle.
- The durable receipt ledger and the durable attestation records: the only sources of
  verification and origin. Nothing is inferred from prose, file dates, or Git.

## Outputs

- A report, per note: its tier, whether that tier is **current** or **stale**, and four
  distinct provenance legs — factual sources, authorship origin, verification events, and the
  ledger receipts. A report writes nothing.
- An attestation preview: the exact paths and body hashes it would bind, and a plan id over
  them. An attestation apply: one durable attestation record, one transaction receipt per
  batch, and the front matter of every named note.
- A corpus larger than the transaction engine's per-operation bound is taken in **batches**:
  45 notes under `max_operations: 20` is three receipts and exactly one attestation record
  naming all 45 bindings and all three receipts. Replaying the plan id is a no-op that names
  the original attestation and writes no second record and no second receipt.
- Derived views that stay honest: an attestation apply, and a tier change, end by asking the
  projections layer to rebuild (`0015`). Trust never writes a projection itself.
- A Review case (`trust_change`) for each note whose bound hash no longer matches.

### What an attestation names: the note, not the folder

An attestation binds a **note**, and a note's identity is its bytes and the durable record of
what happened to them — never the folder it happens to sit in. So an attestation is keyed by
note identity, resolved through the ledger:

- The record itself is history. It keeps the path the note had when the human granted the tier,
  and it is never rewritten.
- A reviewed move is one receipt that creates a path and deletes another over the same bytes,
  carrying `LAYOUT_MOVE_IDENTITY_KEPT` (spec 0021). That pair is the durable statement that two
  paths name one note.
- Resolution walks those edges: `attestations_for_path` and the verification leg answer for a
  note at whatever path it now has, because the ledger says which paths have named it. A move
  therefore never silently orphans a grant, and a tier that was current before the move is still
  reported current after it — the bytes, and so the bound hash, did not change.
- Nothing is inferred from prose, file dates, path patterns, or a name that looks similar. If the
  ledger does not say a note moved, the attestation does not follow.

## State transitions

| From | To | Trigger |
| --- | --- | --- |
| no block | Bronze | the note exists; the default is stated, not stored |
| Bronze | Silver | a human decision, or a machine reviewer at its ceiling |
| Silver | Gold | a durable human attestation, applied behind a plan id |
| Gold, hash matches | Gold, current | nothing to do |
| Gold, hash moved | Gold, **stale** | the body changed; a `trust_change` case opens for that note only |
| Gold at path P, current | Gold at path Q, **current** | a reviewed move of the attested note: the move ledger names P and Q as one note, and the verification leg still resolves |
| Gold | Silver | an explicit demotion; the attestation stays on record, nothing is deleted |
| any | refused | a machine actor asks for Gold: `TRUST_CEILING_REACHED` (20) |
| a previewed attestation | stale | a named note moved after the preview: the plan id no longer matches (40) |

## Reason codes

| Code | Severity |
| --- | --- |
| `TRUST_REPORTED` | success |
| `TRUST_NOTES_EMPTY` | info |
| `TRUST_NOTE_UNKNOWN` | error |
| `TRUST_TIER_DEFAULTED` | info |
| `TRUST_TIER_CURRENT` | info |
| `TRUST_TIER_STALE` | warning |
| `TRUST_TIER_UNKNOWN` | warning |
| `TRUST_FRONT_MATTER_INVALID` | error |
| `TRUST_CEILING_REACHED` | error |
| `TRUST_HUMAN_REQUIRED` | error |
| `TRUST_TIER_UNCHANGED` | info |
| `TRUST_ATTESTATION_PREVIEWED` | success |
| `TRUST_ATTESTATION_RECORDED` | success |
| `TRUST_ATTESTATION_EMPTY` | info |
| `TRUST_ATTESTATION_STALE` | warning |
| `TRUST_ATTESTATION_INVALID` | error |
| `TRUST_CHANGE_QUEUED` | review |
| `TRUST_PROVENANCE_INCOMPLETE` | warning |
| `TRUST_RECEIPT_MISSING` | error |

## Exit bands

| Band | Meaning here |
| --- | --- |
| 0 | the tier report ran, an attestation was recorded, or a tier change was applied |
| 10 | there are no knowledge notes, or the note already holds the requested tier |
| 20 | a malformed block, an unknown tier, a machine asking for Gold, or a durable record that breaks its schema |
| 31 | drift was found and Review cases were opened for the affected notes |
| 40 | the attestation plan id no longer matches the live bodies: preview again |

## Invariants

1. A tier is metadata carried by the note, never a folder convention; a reviewed move carries
   the tier with the bytes.
2. Gold is reachable only through a durable human attestation. No machine path — reviewer,
   importer, triage, or gardening — can produce it.
3. Every tier change is a transaction through the spine and ends in a receipt naming the
   before and after hash. There is no second write path for trust.
4. A tier is bound to a body hash. A changed body makes the tier **stale**; the kit never
   re-tieres content by itself, and never re-tiers it silently.
5. Drift re-opens Review for the affected note only. The rest of an attested corpus keeps its
   tier and its attestation.
6. Demotion and staleness never delete content and never erase an attestation record.
7. The four provenance legs are reported separately. Origin is read from the receipt that wrote
   the bytes; when the ledger cannot say, it is `unknown`.
8. An attestation apply is bound to a plan id over the exact body hashes it saw. One moved note
   makes the whole apply stale (40) rather than binding a hash the human never saw.
9. Reports are derived: they read notes, receipts, and attestations, and write nothing.
10. An attestation names a note, not a path. A reviewed move carries the grant with the bytes:
    the attestation record is never rewritten, and the durable move ledger is what says which
    paths have named the same note. A move never re-tiers anything and never re-attests anything.
11. Batching is a receipt boundary, not a second authority: one plan id, one attestation record,
    one receipt per batch, each batch inside the published per-operation bound, and the whole
    apply idempotent under replay.
12. An apply that changed knowledge bytes asks the projections layer to rebuild before it returns.
    A vault that has attested is a vault whose `data/projections/` and `data/activity/` exist.
13. A Gold block written in a note is only a claim. A note reads as Gold only when a durable
    attestation record (tier gold, `actor_kind` human) names that note and the exact hash the block
    binds; otherwise it reads as the default tier. `trust change --tier gold` is refused: Gold comes
    only from `trust attest`.
14. `--actor-kind` is never defaulted. A missing or unknown kind is refused (`TRUST_HUMAN_REQUIRED`),
    and an attestation apply must come from the same actor and kind that previewed it.
15. Only the trust layer rewrites a trust block. A `revise_note` from any other writer keeps the
    live block, so changed bytes read as stale instead of dropping a tier or accepting a made-up
    block. Re-binding a drifted Gold note after a human approval lands Silver, never Gold.
16. A machine verdict reads the note's tier before anything is applied; a tier above the machine
    ceiling holds the verdict (`MACHINE_CEILING_KEPT`) and leaves the case to a human.
17. A tier can return to an earlier value: tier changes and re-attestations carry a sequence, so a
    later change on the same bytes is never mistaken for a replay of the first. A replay that
    changed nothing is reported as `TRUST_TIER_UNCHANGED`, not as applied.

## Acceptance scenarios

- **T-1 a fresh note is Bronze.** A note with no block reports Bronze, defaulted, with origin
  unknown, and the report writes nothing.
- **T-2 a machine caps at Silver.** A machine reviewer raises Bronze to Silver with its identity
  recorded; the same actor asking for Gold is refused `TRUST_CEILING_REACHED` (20) and the note
  is untouched.
- **T-3 a human attestation makes Gold.** Preview names the paths and body hashes and returns a
  plan id; apply writes the block, records one attestation, and produces a receipt per batch;
  the report now says Gold, current.
- **T-4 an edited Gold note goes stale.** Editing the body keeps the tier, flags it stale, and
  opens one `trust_change` case (31). Nothing is deleted.
- **T-5 a corpus keeps its tier.** Attest many notes in one plan-id-confirmed operation; edit
  one; the report shows one stale note and every other note still Gold and current.
- **T-6 a stale plan id is refused.** Move a note after the preview; the apply refuses (40) and
  writes nothing.
- **T-7 demotion keeps history.** Gold to Silver is applied through the spine; the attestation
  record still exists and the note's content is byte-identical apart from the block.
- **T-8 a malformed block is named, not guessed.** A block with a bad hash reports tier unknown
  with `TRUST_FRONT_MATTER_INVALID` (20 in the change path), and no tier change is applied to it.
- **T-10 a corpus is attested across the batch boundary.** 45 notes under `max_operations: 20`
  produce at least three receipts, one attestation record binding all 45, every note reporting
  Gold and current, and a replay of the plan id that writes nothing new.
- **T-11 the derived views are honest after an attestation.** After an apply, `data/projections/`
  and `data/activity/activity.log` exist and match durable truth; `kdx index status` says current.
- **T-9 an attestation follows a reviewed move.** Attest a note Gold, move it through the spine,
  and the verification leg still resolves at the new path: the report says Gold and current,
  `attestation_current` is true, and the durable attestation record still names the path the
  grant was made at — history is not edited to match the present.

