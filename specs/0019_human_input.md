# 0019 — The human-input contract: guarded review notes, allowlisted fields, surface locking

A human reads and answers review work in a note, not in a JSON blob. The note is a
**projection with input**: everything the machine owns is guarded, everything the human may
type is an explicit allowlist, and the case record stays the only authority. A note that
contradicts its case stops safely; a note edited on two surfaces at once never races.

## Inputs

- Durable case records at `data/review/cases/<case_id>.json` (spec 0013) — the authority.
- `contracts/review_actions.json` — the case types, their bounded resolution actions, and
  the human-editable field allowlist (`title`, `body`, `target`). Part of the pinned bundle.
- `contracts/human_fields.json` — the note format version, the machine-owned field list, the
  derived review lanes (one per case type), and the bound on resolution choices.
- The note bytes at `review/cases/<case_id>.md`, if a surface already rendered them.
- A request: the case id, the **surface id** (which surface is speaking), an optional actor,
  and either the field values or the note itself.

## The note shape

```markdown
---
kdx-wiki: review-case
note_format: 1
case_id: rc-0f2a...
kind: proposal_apply
state: open
revision: 2
etag: 9c1d...
lane: knowledge
question: Approve creating wiki/inbox/chassis.md?
choices: approve, modify, defer, reject
fingerprint: sha256-of-the-machine-block-above
---

## title
The chassis is read-only and centrally maintained.

## body
Ask: does this belong under inbox or under architecture?

## target
wiki/inbox/chassis.md
```

Everything in the front matter is machine-owned. The `fingerprint` is the hash of the
canonical machine block above it, so a tampered machine field is detected by hash, never by
trusting a timestamp. Below the front matter live exactly the allowlisted human sections.

## Guarded fields

| Field group | Owner | Effect when changed |
| --- | --- | --- |
| `case_id, kind, state, revision, etag, lane, question, choices` | machine | tamper stops the edit; the note is re-rendered, never merged |
| `fingerprint` | machine | a mismatch names the tamper and writes nothing |
| `title, body, target` | human | captured structurally and applied through the canonical decision path |
| any other section | nobody | refused: an unregistered field grants nothing |

## Outputs

- The note, written only when its bytes would differ (a rebuild is idempotent).
- A durable structural edit record at `data/review/edits/<edit_id>.json`: before/after note
  hashes, the changed fields, the case id and revision, the surface, the actor (`unknown`
  when unprovable), and the decision id it produced.
- One typed decision through the review module — the same canonical path `kdx decide` uses,
  with the exact revision and ETag, revalidated at apply time.
- A lanes report: open cases grouped by the derived lane, with counts and the backlog state.
- Lock records at `var/locks/humanio/<case_id>.json` (disposable): the surface holding the
  case, the revision it saw, and its ETag.

## State transitions

| From | To | Trigger |
| --- | --- | --- |
| note absent | rendered | `kdx human render` writes the note from the case |
| rendered | rendered (unchanged) | re-render with identical bytes: zero writes |
| rendered | stale | the case moved: revision or ETag no longer matches |
| rendered | tampered | a machine field or the fingerprint no longer matches |
| unlocked | locked | a surface takes the case for editing |
| locked (other surface) | refused | any second surface tries to render or edit |
| locked (same surface) | allowed | the holder re-edits: re-entrant |
| locked at an old revision | stale lock | the case moved under the lock; never auto-stolen |
| open case with human fields | decided | the edit lands as a typed decision, then the note is re-rendered |

## Reason codes

| Code | Severity |
| --- | --- |
| `HUMANIO_RENDERED` | success |
| `HUMANIO_NOTE_CURRENT` | info |
| `HUMANIO_NOTE_ABSENT` | info |
| `HUMANIO_NOTE_STALE` | warning |
| `HUMANIO_NOTE_TAMPERED` | error |
| `HUMANIO_MACHINE_FIELD_TAMPERED` | error |
| `HUMANIO_NOTE_UNREADABLE` | error |
| `HUMANIO_FIELD_NOT_ALLOWED` | error |
| `HUMANIO_STALE` | warning |
| `HUMANIO_CASE_CLOSED` | warning |
| `HUMANIO_SURFACE_LOCKED` | warning |
| `HUMANIO_LOCK_STALE` | warning |
| `HUMANIO_LOCK_RELEASED` | info |
| `HUMANIO_LOCK_UNKNOWN` | error |
| `HUMANIO_EDIT_RECORDED` | success |
| `HUMANIO_EDIT_NO_CHANGES` | info |
| `HUMANIO_ACTOR_UNKNOWN` | info |
| `HUMANIO_LANE_UNREGISTERED` | error |
| `HUMANIO_CHOICES_UNBOUNDED` | error |
| `HUMANIO_DECISION_REFUSED` | error |

## Exit bands

| Band | Meaning here |
| --- | --- |
| 0 | rendered, current, edit recorded, lanes reported, lock taken or released |
| 10 | nothing to render, no lanes with work, no locks, no changes to capture |
| 12 | blocked: the contract bundle drifted, or an interrupted transaction is open |
| 20 | tampered machine field, unregistered field, unregistered lane, unreadable note, closed case |
| 40 | the note is stale against the live case: re-render, then edit |
| 41 | another surface holds the case, or the lock is stale |

## Invariants

1. The case record is the only authority. A note never changes a case directly; every human
   field reaches the case through a typed decision on an exact revision.
2. A note is a projection: it is rewritten from the case, never merged with, and never
   trusted over, the case.
3. Machine fields are guarded by hash. A tampered machine field writes nothing and names the
   field; the fix is a re-render, not a merge.
4. The human-editable set is exactly the pinned allowlist. An unregistered section grants
   nothing.
5. One surface at a time per case. A lock is held by a surface id, bound to the revision that
   surface saw, and is never stolen automatically.
6. Every captured edit is structural: before/after hashes, changed fields, explicit actor,
   `unknown` when unprovable. No authorship is inferred.
7. One question per case, and the resolution choices are the bounded set the case type
   declares. More choices than the contract allows is a contract failure, not a suggestion.
8. Lanes are derived from the case type through the pinned mapping. An unregistered type
   fails closed; nothing is silently bucketed.
9. Rendering and editing are deterministic: zero model calls, zero memory calls, and the
   sweep's zero-call assertion still holds.
10. Locks are disposable runtime state (`var/`); edit records and decisions are durable
    (`data/`). No second store of case state exists.

## Acceptance scenarios

- **H-1 render is a projection.** An open case renders a note whose machine block carries
  the case id, revision, ETag, lane, one question, and the bounded choices. Re-rendering
  writes nothing.
- **H-2 an allowlisted field goes through the canonical path.** A human changes `body` in the
  note; `kdx human edit` records a structural edit and one `modify` decision on the exact
  revision, then re-renders. The case revision moved; the note agrees with it.
- **H-3 a tampered machine field stops safely.** Editing `revision` (or any machine field) in
  the note refuses with `HUMANIO_MACHINE_FIELD_TAMPERED` (20), writes nothing, and leaves the
  case untouched.
- **H-4 a stale note is refused, not merged.** A decision recorded elsewhere moves the case;
  editing the old note refuses with `HUMANIO_STALE` (40) and shows the new revision.
- **H-5 an unregistered section grants nothing.** Adding `## verdict` to the note refuses with
  `HUMANIO_FIELD_NOT_ALLOWED` (20).
- **H-6 two surfaces never race.** Surface A holds the lock; surface B's render or edit
  refuses with `HUMANIO_SURFACE_LOCKED` (41) naming the holder. A's own re-edit is allowed;
  after A releases, B may take the case.
- **H-7 a lock under a moved case is stale.** If the case moves while a lock is held, the
  lock is reported stale (41) and is never stolen automatically; a human releases it.
- **H-8 lanes and bounds are honest.** Open cases group into the derived lanes with counts;
  a case type with no lane reports `HUMANIO_LANE_UNREGISTERED` (20) instead of being bucketed;
  a case type declaring more choices than the bound reports `HUMANIO_CHOICES_UNBOUNDED` (20).

