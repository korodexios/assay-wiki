# 0021 — User-shaped knowledge layout: creation roots, and a move is a reviewed mutation

Inside the fixed `wiki/` root the hierarchy belongs to the user. The system creates notes at
configured creation roots, respects the structure the user already made, and treats a move as
an ordinary reviewed mutation over the allowlist. Trust, provenance, and review state follow
the note — which means the bytes and their hash — never the folder it sits in.

## Inputs

- The vault layout: the `wiki/` root and `modules.vault.creation_roots` (spec 0001).
- `contracts/layout.json` → the `knowledge` section: the note glob, the path and folder
  patterns, the depth and length bounds, the reserved paths, and the statement that a move is
  always reviewed.
- `contracts/allowlist.json` — `move_note` is an allowlisted wiki action requiring a base hash.
- For a move: the source path, the destination path, and the actor who asked.
- For a create: the target path a proposal wants to write.

## Outputs

- A knowledge-tree report: every note with its path, content hash, whether it sits under a
  creation root, and the topic folders the user made. Zero writes.
- A durable typed proposal with `assignment_id` empty — a **human-initiated mutation** — holding
  exactly one `move_note` operation with the source, the destination, and the source's live
  content hash. It is opened as a `reorganization` review case, so the human sees the move
  before anything moves.
- On apply: the transaction, the receipt, and the journal entries naming both paths. The bytes
  are moved unchanged, so the content hash every durable record binds is unchanged.

## Rules

1. A note is created only under a configured creation root. A proposal that aims elsewhere is
   **held** (`TARGET_NOT_CREATION_ROOT`, band 30 — the rule is owned by the
   proposal layer, spec 0006) and becomes a Review case: a scope question for the human,
   not an error.
2. A move is never automatic. It enters as a typed proposal, becomes a Review case, and is
   applied only by a decision on the exact revision, through the transaction engine.
3. A move preserves the bytes exactly. The system never rewrites a note while moving it; a
   rewrite would be a revision, which is a different allowlisted action.
4. A move may not leave the knowledge layer, land on an existing path, cross a reserved path,
   or exceed the pinned depth and length bounds.
5. Placement outside a creation root is not a violation: the hierarchy is the user's. It is
   reported so a human can see where the system would and would not write.
6. Identity is the content hash. After a move the ledger, the decision, and the receipt all
   name the same hash, so provenance and review state follow the note to its new folder.

## State transitions

| From | To | Trigger |
| --- | --- | --- |
| a note at a path | a queued move | `kdx layout reorganize` opens the typed proposal and the case (31) |
| a queued move | applied | a decision on the exact revision, then apply through the transaction engine (0) |
| a queued move | refused | the path rules fail (20), and nothing moves |
| an applied move | an applied move | the same apply is retried: the original receipt, no second move |
| an applied move | the original placement | another reviewed move back, never silent compensation |

## Reason codes

| Code | Severity |
| --- | --- |
| `LAYOUT_NOTES_REPORTED` | success |
| `LAYOUT_NOTES_EMPTY` | info |
| `LAYOUT_PLACEMENT_OUTSIDE_ROOT` | info |
| `LAYOUT_MOVE_QUEUED` | success |
| `LAYOUT_MOVE_UNCHANGED` | info |
| `LAYOUT_MOVE_SOURCE_ABSENT` | error |
| `LAYOUT_MOVE_TARGET_EXISTS` | error |
| `LAYOUT_MOVE_OUTSIDE_LAYER` | error |
| `LAYOUT_MOVE_RESERVED_PATH` | error |
| `LAYOUT_PATH_UNSAFE` | error |
| `LAYOUT_MOVE_NOT_REVIEWED` | error |
| `LAYOUT_MOVE_IDENTITY_KEPT` | info |

## Exit bands

| Band | Meaning here |
| --- | --- |
| 0 | the tree was reported, or a move was applied |
| 10 | the knowledge layer holds no notes, or the move changes nothing |
| 20 | the move violates a path rule, or a mutation skipped review |
| 30 | a create aims outside a creation root: held by the proposal layer for a human decision |
| 31 | the move is queued in Review awaiting a decision |
| 42 | undo of a reviewed move is refused: the way back is another reviewed move |

## Invariants

1. Nothing in this capability moves, creates, or rewrites a note without a decision: the report
   writes nothing, and a queued move writes only durable review state.
2. A move is one allowlisted operation over two paths, applied by the transaction engine in its
   checkpointed phases, with scoped backups for both paths.
3. The bytes are identical before and after a move; the content hash is the identity, and every
   durable record around the move names it. Trust follows the same rule: an attestation recorded
   before a move still resolves at the new path, because the move receipt pairs the deleted path
   and the created path over one hash (`LAYOUT_MOVE_IDENTITY_KEPT`). The attestation record is
   never rewritten — the ledger is what says the two paths name one note (spec 0023).
4. A move never crosses a layer boundary: `raw/` and `review/` are not reorganizable here.
5. A creation-root rule is a hold, not a fatal: the human decides where knowledge belongs.
6. A move is never automatic: the engine refuses an automatic move, and undo of a reviewed move
   routes through Review rather than compensation.
7. Retrying the apply returns the original receipt; the note does not move twice.
8. The report is a projection: it is rebuilt from the notes, and no tool writes it as truth.

## Acceptance scenarios

- **K-1 the tree is reported.** A vault with user topic folders reports each note, its hash, and
  whether it sits under a creation root, with zero writes.
- **K-2 a move is queued, not done.** `kdx layout reorganize` opens one typed proposal and one
  `reorganization` case (31); the note has not moved.
- **K-3 a move is applied through the spine.** Approving on the exact revision and applying moves
  the bytes unchanged, writes a receipt naming both paths, and rebuilds the catalog.
- **K-4 path rules refuse.** A move out of `wiki/`, onto an existing path, of an absent source,
  across a reserved path, or over the depth bound refuses (20) and moves nothing.
- **K-5 a create outside a creation root is held.** The report names the creation roots, and a
  proposal aiming outside them is held (30) with `TARGET_NOT_CREATION_ROOT` —
  the proposal layer's rule, shown here because the layout contract is what makes it visible.
- **K-6 identity follows the note.** After a move the decision, the receipt, and the catalog name
  the same content hash at the new path; the ledger event for the original write still names the
  old path as history. A tier granted before the move is still reported current afterwards, and
  the attestation that granted it still resolves at the new path.
- **K-7 undo is honest about authority.** A move applied through a human decision refuses
  compensation with `UNDO_THROUGH_REVIEW` (42): the way back is another reviewed move
  back to the old placement, and the bytes are unchanged either way. An automatic move is
  refused outright (`LAYOUT_MOVE_NOT_REVIEWED`, 20), so no move ever exists that could be
  undone silently.
- **K-8 retry is idempotent.** Applying the same decision twice returns the original receipt.

