# 0009 — Review cases: content-addressed, deduplicated, revisioned

## Purpose

A review case is the single unit of human attention. Identity comes from the **issue
fingerprint**, never from a counter: the same issue detected twice is one case with more
evidence, not two cases. Every case carries a revision counter and an ETag so a decision
can name the exact state it was made against.

## Inputs

- `kdx review sync [--json]` — open cases from durable truth: held typed proposals
  (`proposal_hold`), drifted capture locators (`drift`), duplicate bodies (`overlap`).
- `review.open_for_proposal(proposal_id)` — called by the proposal module when intake
  holds; a hold always earns exactly one case.
- `review.open(kind, target, reason_code, evidence, base)` — the canonical open path.
- Evidence items: `{kind, locator|source_id|proposal_id, hash}`. Evidence must name a real
  thing: an assigned source, a live locator, or a durable proposal record.

## Identity and deduplication

- `issue_fingerprint = sha256(canonical({type, target, reason_code}))`
- `case_id = "rc-" + sha256(canonical({issue_fingerprint, occurrence}))[:16]`
- One **active** (`open`) case per issue fingerprint. Re-detection merges new evidence into
  it (`CASE_EVIDENCE_MERGED`, revision +1). A terminal case with the same fingerprint is
  history: a new occurrence (`occurrence = n + 1`) opens a new case.

## State machine

```
            evidence merge (revision +1)
                       │
open ──────────────────┘ ──approve/modify──▶ decided ──apply (M4)──▶ applied
  │                                             │
  ├──reject────────────────────────────────────▶ closed
  ├──defer (revision +1, stays open)
  └──base moved / revision mismatch────────────▶ stale ──re-detect──▶ new occurrence
```

## Revision and ETag

- `revision` starts at 1 and increments on every material change: evidence merge, decision,
  deferral, staleness.
- `etag = sha256(case_id + revision + issue_fingerprint + last_change_hash)[:12]`.
- A decision that names a revision other than the live one, or an ETag that does not match,
  is refused and marks the case `stale` (`DECISION_STALE`); the knowledge base is untouched
  and the human is shown the new state.

## Staleness (recomputed, never a clock)

A case is stale when its frozen base no longer holds:

- the bundle fingerprint differs from `base.bundle_fingerprint` → `CASE_STALE`;
- the referenced proposal record is missing or no longer answers its schema → `CASE_STALE`;
- the assignment's contract hash differs from `base.assignment_contract_hash` → `CASE_STALE`;
- an operation's `base_hash` no longer matches live state → `APPLY_BLOCKED` at decision time.

## Outputs

- `data/review/cases/<case_id>.json` — the durable case record (pinned schema).
- The command envelope: verdict, band, reason details, the case.

## Reason codes

| code | severity |
| --- | --- |
| `CASE_OPENED` | success |
| `CASE_DEDUPLICATED` | info |
| `CASE_EVIDENCE_MERGED` | info |
| `CASE_EVIDENCE_INVALID` | error |
| `CASE_TYPE_UNKNOWN` | error |
| `CASE_NOT_FOUND` | error |
| `CASE_NOT_OPEN` | warning |
| `CASE_RECORD_INVALID` | error |
| `CASE_STALE` | warning |
| `CASE_CLOSED` | info |
| `APPLY_READY` | success |
| `APPLY_BLOCKED` | warning |
| `CASE_NO_WORK` | info | this sync pass opened no new case |

## Exit band

- `kdx review sync`: `31 QUEUED` when a case was opened or merged, `10 NO_WORK` when nothing
  awaits review, `12 BLOCKED` when the bundle or layout is broken.
- `kdx review list` / `kdx review show`: `0 DONE`, `20 VALIDATION_FAILED` for an unknown id.
- A queued case is a **terminal success** for an agent turn: `31` is not an error.

## Invariants

1. Two detections of the same issue never produce two active cases.
2. A case never changes its `issue_fingerprint`, `type`, `target`, or `base` after opening.
3. Evidence is append-only; merging never removes evidence.
4. `review sync` is idempotent: running it twice writes the same records and merges nothing
   the second time.
5. Cases are durable; projections of them (M5/M7) are never a second authority.
6. Opening a case writes no knowledge: the `wiki/` layer is untouched.

## Acceptance scenarios

- A-1: a held typed proposal opens exactly one `proposal_hold` case; re-running intake for
  the same proposal replays and does not open a second case.
- A-2: two detections of the same drift merge evidence into one open case (revision 2).
- A-3: after a case is closed, the same issue re-detected opens occurrence 2 with a new id.
- A-4: `review sync` twice writes nothing new and exits 10 the second time.
- A-5: evidence naming a non-existent source → `CASE_EVIDENCE_INVALID`, nothing written.
- A-6: an unknown case type → `CASE_TYPE_UNKNOWN` (the type list is a pinned contract).
- A-7: bundle drift makes an open case stale and blocks `review sync` with band 12.
- A-8: a case record tampered on disk is named by diagnostics and skipped by `list`.

