# 0033 — Gardening and the zettelkasten posture: explicit, delta-driven, always Review

## Purpose

A knowledge base grows tangled: notes that should connect do not, declared lineage points
nowhere, and synthesis sections sit empty. Gardening is the layer that notices — but it
never acts on its own. It is explicit (a human or an agent runs it), delta-driven (it works
from what the current knowledge state actually shows), and every batched piece of work
enters Review as an independently decidable child. Zettelkasten-style linking shares the
same spine, with hard rules: declared lineage must resolve, a link must name its source,
duplicates, cycles, orphans and empty synthesis are held rather than fixed, and human
synthesis is protected from machine authorship.

The layer is dormant by default. Disabled, it is not loaded: no command, no diagnostic, no
folder, no plan, zero scan and proposal work.

## Inputs

- The live knowledge layer as the layout and projections layers see it: note entries, their
  hashes, their links, and their declared lineage.
- The mutation allowlist: a garden operation is an ordinary allowlisted action (add_link)
  with a base hash.
- The pinned gardening contract: folders, id prefixes, the case kind, the per-plan bound,
  the candidate overlap rule, the synthesis heading, and the protected synthesis value.

## Outputs

- One durable garden plan (data/garden/plans/gp-<16>.json): the operations it would perform,
  the findings it refused to perform, and the knowledge fingerprint it was computed against.
- One Review case per operation (kind garden_link), independently decidable.
- Per-child transactions and receipts when a decided child is applied.
- A lineage report: what resolves, what does not, and where a cycle would close.

## Objects

Plan — schema_version, plan_id (gp-<16hex>, a pure function of the operations and the
knowledge fingerprint), fingerprint, notes_scanned, operations [{op_id (go-<12hex>), action,
source_note, target_note, base_hash, source, why, case_id}], findings [{code, path, detail}],
state (planned, proposed, applied, partial, stale), actor, stamps.

Operation — one allowlisted add_link on one note, with the base hash of the note as it was
when planned, the source that justifies the connection, and a non-empty reason.

Finding — something gardening noticed and deliberately did not touch.

## State transitions

planned -> proposed   (one Review case per operation)
proposed -> applied   (every child decided and applied, one transaction and receipt each)
proposed -> partial   (some children applied, others still held)
planned|proposed -> stale (the knowledge fingerprint moved since the plan was computed)

## Reason codes

| Code | Severity | Meaning |
| --- | --- | --- |
| GARD_READY | info | the gardening layer is loaded and its contract readable |
| GARD_EMPTY | info | nothing in the knowledge layer needs gardening |
| GARD_PLANNED | success | a delta-driven plan was computed and recorded |
| GARD_QUEUED | success | the plan's operations were opened as independent Review children |
| GARD_APPLIED | success | a decided child was applied through the transaction spine |
| GARD_REPLAYED | info | that child was already applied (a replay) |
| GARD_HELD | review | a child has no decision yet, so it was not applied |
| GARD_ORPHAN_FOUND | info | a note connects to nothing and declares no lineage |
| GARD_DUPLICATE_LINK | info | that link already exists, so it was not proposed again |
| GARD_CYCLE_HELD | warning | the link would close a cycle, so it is held, not applied |
| GARD_LINEAGE_UNRESOLVED | warning | declared lineage names a note that does not exist |
| GARD_EMPTY_SYNTHESIS | warning | a synthesis section has no content |
| GARD_SYNTHESIS_PROTECTED | warning | human synthesis is never authored or revised by gardening |
| GARD_SOURCES_REQUIRED | error | an operation names no source, or no reason |
| GARD_TARGET_REFUSED | error | an operation targets something outside the knowledge layer |
| GARD_LIMIT_EXCEEDED | warning | the plan exceeds a pinned bound |
| GARD_PLAN_UNKNOWN | error | no plan has that id |
| GARD_STALE | warning | the knowledge layer moved since the plan was computed |
| GARD_RECORD_INVALID | error | a gardening record breaks its pinned schema |

## Exit bands

0 done, 10 nothing to garden or a replay, 20 fatal: an operation without a source or reason,
a target outside the knowledge layer, an unknown plan, or a broken record, 31 planned or
queued for human decision, 40 the plan went stale against the live knowledge fingerprint.

## Invariants

1. Gardening is never automatic. Nothing in the ingest path calls it; a plan exists only
   because someone asked for one.
2. Every operation is an ordinary allowlisted mutation with a base hash, applied through a
   phase-checkpointed transaction and proven by a receipt. Gardening owns no write path.
3. Batched work enters Review as independently decidable children: one case per operation,
   each decided on its own revision, each applied or held on its own.
4. A link must name its source and its reason. An operation that cannot is refused.
5. Declared lineage must resolve; an unresolved declaration is a named finding, never a
   silent repair.
6. Duplicates are not re-proposed; a cycle is held; an orphan is reported; an empty
   synthesis is reported. None of them is quietly fixed.
7. Human synthesis is protected: gardening never authors or revises it, and says so.
8. A plan is bound to the knowledge fingerprint it was computed against. If the layer moved,
   the plan is stale and nothing is applied.
9. Idempotence: proposing an already-proposed plan is a replay, and applying an already
   applied child returns the original receipt.
10. Dormant by default: disabled, the layer does zero work and creates no folders.

## Acceptance scenarios

- G-1 A vault with two topically connected but unlinked notes: plan records one add_link
  operation and the knowledge fingerprint; nothing in the wiki changed.
- G-2 propose opens one Review case per operation, each independently decidable (31).
- G-3 Deciding one child and applying the plan applies that child (receipt) and reports the
  other as held (partial).
- G-4 Applying an already applied child is a replay (10) with the original receipt.
- G-5 Editing a note after planning makes the plan stale (40); nothing is applied.
- G-6 An existing link is never re-proposed (GARD_DUPLICATE_LINK).
- G-7 A link that would close a cycle is a held finding, not an operation.
- G-8 Declared lineage that points nowhere is a named finding; a lineage cycle is held.
- G-9 A note that connects to nothing is reported as an orphan; if a deterministic candidate
  exists, one operation is proposed for it.
- G-10 An empty synthesis section is reported; a note marked human synthesis is never an
  operation target and the protection is named.
- G-11 An operation without a source or without a reason is refused (20); a target outside
  the knowledge layer is refused (20).
- G-12 A disabled gardening layer is not loaded, answers no command, and creates no folder.
- G-13 A broken plan record is a contract failure (20) and a doctor error.
- G-14 A link is added under the heading's own line (never inside a longer heading), keeps the
  note's line endings, percent-encodes spaces, and counts as present only when it points at the
  target (a same-named file in another folder does not). Topic words are Unicode words.
