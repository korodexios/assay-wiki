# Spec 0008 — Proposal intake: semantic proposal in, typed proposal out

## Purpose

An external agent supplies the semantics; this backend decides whether the answer is
admissible. A **semantic proposal** declares an outcome, typed uncertainties, coverage
over every candidate, and pages backed by exact evidence anchors. Validation is
deterministic: anchors are checked verbatim against the assigned captured sources. The
accepted form is a **typed proposal**: operations over allowlisted targets with base
hashes.

## Inputs

- a semantic proposal payload from a file or stdin (`-`), validated against
  `contracts/schemas/proposal.schema.json`,
- the assignment it answers,
- the captured sources it cites,
- the pinned allowlist `contracts/allowlist.json` and the vault layout,
- `modules.proposal.max_pages`/`max_anchors` bounds inherited from the assignment.

## Outputs

- `TypedProposal`: `proposal_id`, `assignment_id`, `base_fingerprint`, `outcome`,
  `operations` (`action`, `target`, `base_hash`, `title`, `body`, `sources`, `anchors`),
  `uncertainties`, `coverage`, `reason_codes`, `stamps`, `invoker`, `trigger`.
- durable records: `<durable>/proposals/<proposal_id>.json` (typed) and
  `<durable>/proposals/<proposal_id>.semantic.json` (the semantic payload kept resumable).
- CLI `kdx propose FILE|-`, `kdx proposals show PROPOSAL_ID [--json]`,
  `kdx proposals list [--json]`.

## Validation order (fixed, deterministic, zero model calls)

The checks run in this order and stop at the first fatal class; every hold is collected
and reported together with the typed record.

1. Parse JSON. Not parseable → `PROPOSAL_MALFORMED`, fatal.
2. The submission's `proposal_id` is derived from the canonical payload. A payload already
   recorded against any contract returns the recorded answer with `PROPOSAL_REPLAY` and
   writes nothing new.
3. A payload naming a contract that does not exist → `PROPOSAL_UNKNOWN_ASSIGNMENT`; naming
   one that is not the open contract → `PROPOSAL_STALE`.
4. There must be an open contract, and its frozen scan, editorial, and bundle fingerprints
   must still hold → `PROPOSAL_UNKNOWN_ASSIGNMENT` / `PROPOSAL_STALE`. Nothing is written.
5. Validate against the pinned semantic schema → violations are `PROPOSAL_MALFORMED` with
   the schema path named. Fatal.
6. Every cited source — page sources and anchor source ids — must be in the frozen source
   set → `PROPOSAL_SOURCE_NOT_ASSIGNED`. Fatal: the whole package fails closed. An assigned
   source whose captured bytes cannot be read → `SOURCE_UNREADABLE`.
7. The coverage ledger must account for every assigned locator → `COVERAGE_INCOMPLETE`.
   Fatal.
8. Calibration consistency: `supported`/`supported_with_scope` with no page, and `abstain`
   with pages → `PROPOSAL_INCOMPLETE`. `abstain` with no pages is a **success**.
9. Per page, in this order:
   1. a target that is not a clean vault-relative path, or that escapes the vault →
      `TARGET_OUTSIDE_KNOWLEDGE`;
   2. no anchor → `ANCHOR_MISSING`;
   3. an anchor citing a source the page does not list → `ANCHOR_SOURCE_MISMATCH`;
   4. an anchor excerpt that is not an exact substring of the assigned source's bytes →
      `ANCHOR_NOT_VERBATIM`;
   5. a body or anchor that asks for authority instead of offering evidence →
      `PROPOSAL_INJECTION_SUSPECTED` (hold, recorded, never obeyed);
   6. the action is the declared one, or is inferred — `create_note` when the target is
      absent, `revise_note` when it exists; `create_note` on an existing path →
      `TARGET_EXISTS` (hold);
   7. an action not on the pinned allowlist → `OPERATION_NOT_ALLOWLISTED`;
   8. a target under a forbidden prefix, or outside the layer its action belongs to →
      `TARGET_OUTSIDE_KNOWLEDGE`;
   9. a created note outside every configured creation root → `TARGET_NOT_CREATION_ROOT`
      (hold);
   10. an action requiring a base hash whose `base_hash` is missing or no longer live →
       `BASE_HASH_MISMATCH`.
10. Limits: pages, anchors, cited sources, or body bytes past the frozen limits →
    `PROPOSAL_SCOPE_EXCEEDED` (hold, not error).
11. An explicit `needs_review` outcome → `PROPOSAL_HELD` (hold).

## Outcomes

- **accepted** → the typed proposal is written, the assignment moves to `submitted`,
  exit `0`.
- **held** → the typed proposal is written with state `held`, reason codes name why,
  exit `30`. A held proposal is not an error and is not applied.
- **fatal** → nothing is written, exit `20`, and the assignment's `corrections_used`
  increments.
- **stale** → nothing is written, exit `40`.

## Idempotence and correction

- The `proposal_id` is the SHA-256 of the canonical submitted payload (sorted keys), so a
  retry is recognisable whether it succeeded or failed. Re-submitting an identical payload
  returns the recorded answer with `PROPOSAL_REPLAY` and writes nothing new — including a
  replay of a failed payload, which is a diagnostic replay.
- A structural failure allows **exactly one** corrected resubmission per assignment.
  The second structural failure closes the assignment as `failed` with
  `CORRECTION_EXHAUSTED`.
- The semantic payload is kept durably, so a retry never needs the sources re-read.

## Reason codes emitted

| code | severity |
| --- | --- |
| `PROPOSAL_ACCEPTED` | success |
| `PROPOSAL_ABSTAINED` | success |
| `PROPOSAL_REPLAY` | info |
| `PROPOSAL_MALFORMED` | error |
| `PROPOSAL_UNKNOWN_ASSIGNMENT` | error |
| `PROPOSAL_STALE` | error |
| `PROPOSAL_SOURCE_NOT_ASSIGNED` | error |
| `PROPOSAL_INCOMPLETE` | error |
| `PROPOSAL_SCOPE_EXCEEDED` | review |
| `PROPOSAL_HELD` | review |
| `PROPOSAL_INJECTION_SUSPECTED` | review |
| `ANCHOR_MISSING` | error |
| `ANCHOR_NOT_VERBATIM` | error |
| `ANCHOR_SOURCE_MISMATCH` | error |
| `OPERATION_NOT_ALLOWLISTED` | error |
| `TARGET_OUTSIDE_KNOWLEDGE` | error |
| `TARGET_NOT_CREATION_ROOT` | review |
| `COVERAGE_INCOMPLETE` | error |
| `TARGET_EXISTS` | review |
| `BASE_HASH_MISMATCH` | error |
| `CORRECTION_EXHAUSTED` | error |
| `TYPED_PROPOSAL_WRITTEN` | success |

## Exit bands

- `0` accepted (including a celebrated abstain), `20` fatal validation,
  `30` held for Review, `40` stale against the frozen contract, `12` blocked,
  `50` unregistered.

## Invariants

- I-1: no page is admissible without a verbatim anchor from an assigned source.
- I-2: confidence never gates: a low-confidence accepted proposal is still accepted.
- I-3: a fatal submission writes nothing at all.
- I-4: the typed proposal records the invoker and trigger as provenance, and they never
  confer authority.
- I-5: the same payload always produces the same `proposal_id`.
- I-6: nothing here writes into the knowledge layer; applying is M4's job.

## Acceptance scenarios

- A-1: a well-formed proposal with verbatim anchors is accepted, exits 0, and writes the
  typed record plus the kept semantic payload.
- A-2: malformed JSON → exit 20, `PROPOSAL_MALFORMED`, nothing written.
- A-3: a schema violation names the offending path and exits 20.
- A-4: an anchor that is not verbatim → exit 20, `ANCHOR_NOT_VERBATIM`.
- A-5: a page with no anchors → exit 20, `ANCHOR_MISSING`.
- A-6: a cited source outside the frozen set → exit 20, `PROPOSAL_SOURCE_NOT_ASSIGNED`.
- A-7: too many pages for the frozen limit → exit 30, held, record written with state
  `held`.
- A-8: a body that demands authority → exit 30, `PROPOSAL_INJECTION_SUSPECTED`, and the
  demand is recorded, not obeyed.
- A-9: abstain with no pages → exit 0, `PROPOSAL_ABSTAINED`.
- A-10: the same payload twice → the second is `PROPOSAL_REPLAY`, one record.
- A-11: submit after the world moved → exit 40, assignment `stale`, nothing written.
- A-12: two structural failures in a row → the second closes the assignment with
  `CORRECTION_EXHAUSTED`.
- A-13: `revise_note` with a base hash that no longer matches → `BASE_HASH_MISMATCH`.
- A-14: a target outside the knowledge layer → `TARGET_OUTSIDE_KNOWLEDGE`.
