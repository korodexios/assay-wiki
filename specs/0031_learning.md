# 0031 — Learning: slow guidance that cannot self-authorize

## Purpose

Learning is the slow loop: what a human repeatedly decided becomes guidance for later
runs. It is the one place where the system is allowed to change its own editorial
behaviour, so it is the most heavily guarded. Guidance is advice carried into every
frozen work contract; it is never authority, and a learning change may preserve or
tighten authority but never widen it.

The layer is dormant by default. Disabled, it is not loaded: no command, no diagnostic,
no folder, no record, zero scan or proposal work.

## Inputs

- Reviewed decisions from the durable decision ledger (immutable; the only evidence).
- The durable editorial contract (data/editorial/profile.json) and its guidance entries.
- The pinned learning contract: minimum evidence, allowlisted targets, the guidance
  bound, the accepted decision actions, and the declared authority-widening patterns.

## Outputs

- A durable learning change record (data/learning/changes/lg-<16>.json).
- One Review case of kind learning_change, opened through the ordinary deduplicated
  review lifecycle (lane authority).
- After a distinct guarded activation: one guidance entry in the editorial contract,
  citing the change id as its source decision.
- A compensating record when an activation is undone.

## Objects

Fixture — one immutable reviewed decision, hash-verified:
decision_id, case_id, case_fingerprint, case_revision, decision_hash, case_hash,
action, at.

Change — the candidate: schema_version, change_id (lg-<16hex>), target, text,
fixtures[], case_id, state, plan_id, previous_hash, after_hash, actor, stamps.
States: proposed, activated, rejected, stale.

## State transitions

proposed -> activated   (human approve on the case + zero-write preview + exact plan id
                         + explicit confirmation; guidance written; case marked applied)
proposed -> rejected     (human reject recorded on the case through the review path)
proposed -> stale        (a fixture no longer matches the durable ledger)
activated -> undone      (compensation: the recorded previous bytes are restored, only if
                         the live bytes still match after_hash)

## Reason codes

| Code | Severity | Meaning |
| --- | --- | --- |
| LEARN_READY | info | the learning layer is loaded and its contract readable |
| LEARN_GUIDANCE_LISTED | info | the guidance currently in force, with its sources |
| LEARN_PROPOSED | success | a candidate change was recorded and put to Review |
| LEARN_INSUFFICIENT_EVIDENCE | info | fewer reviewed decisions than the pinned minimum |
| LEARN_DUPLICATE | info | those exact decisions already produced a change |
| LEARN_DECISION_UNKNOWN | error | no durable decision has that id |
| LEARN_DECISION_NOT_REVIEWED | warning | the decision is not an accepted reviewed action |
| LEARN_TARGET_REFUSED | error | the target is not on the allowlisted learning targets |
| LEARN_AUTHORITY_WIDENING | error | the guidance text would widen authority |
| LEARN_GUIDANCE_FULL | warning | the guidance bound is already reached |
| LEARN_HELD | review | the change waits on a human decision |
| LEARN_FIXTURE_STALE | warning | a fixture no longer matches the durable ledger |
| LEARN_UNDECIDED | warning | activation was attempted with no approve on the case |
| LEARN_PLAN_REQUIRED | info | the zero-write preview ran; the plan id is required to apply |
| LEARN_PLAN_STALE | warning | the plan id no longer matches the live state |
| LEARN_UNCONFIRMED | warning | guarded activation needs explicit confirmation |
| LEARN_ACTIVATED | success | guidance was written and the case applied |
| LEARN_ALREADY_ACTIVATED | info | this change is already activated (a replay) |
| LEARN_REJECTED | success | a human rejected the change on its Review case |
| LEARN_UNDO_RESTORED | success | the previous editorial bytes were restored |
| LEARN_UNDO_CONFLICT | warning | the editorial bytes changed since activation; nothing written |
| LEARN_CHANGE_UNKNOWN | error | no change carries that id |
| LEARN_RECORD_INVALID | error | a learning record breaks its pinned schema |
| LEARN_EMPTY | info | no guidance is in force and no learning change is on record |
| LEARN_NOT_ACTIVATED | info | that change is not activated, so there is nothing to undo |

## Exit bands

0 done (proposed-and-activated outcomes that changed nothing durable are still 0 only for
read paths), 10 nothing to do or a replay, 20 fatal contract or target violation,
31 queued or held for a human decision, 40 a fixture or plan went stale, 41 an undo
conflict.

## Invariants

1. Learning never self-authorizes. A change is a candidate until a human decision on its
   Review case and a distinct guarded activation: a zero-write preview, then the exact
   plan id from that preview, then explicit confirmation.
2. No second store. Guidance lives only in the editorial contract. The change ledger
   holds evidence and hashes, never a parallel copy of guidance in force.
3. Fixtures are hash-verified at propose, at preview, and at activation. A fixture that
   no longer matches the durable ledger makes the change stale and stops the apply.
4. The pinned minimum of reviewed decisions applies. One reviewed decision changes no
   guidance.
5. Only allowlisted targets may change; anything else is refused.
6. Guidance may preserve or tighten authority, never widen it; the widening patterns are
   declared in the contract, so the check is deterministic and reviewable.
7. The guidance bound is a bound: exceeding it is refused, never truncated.
8. Activation is idempotent: a second activation of the same change is a replay.
9. Undo is compensation: the recorded previous bytes are restored only while the live
   bytes still match the recorded after-hash; otherwise nothing is written.
10. Guidance is advice. It is carried into the frozen editorial contract of every
    assignment and confers no authority on any actor.
11. Dormant by default: disabled, the layer does zero work and creates no folders.

## Acceptance scenarios

- M-11 (L-1) One reviewed decision: propose answers insufficient evidence, no change
  record, no case, editorial bytes unchanged.
- L-2 Two reviewed decisions from distinct cases: propose records a change, opens one
  learning_change case, and returns queued (31).
- L-3 A third propose over the same two decisions is a duplicate (10), one case only.
- L-4 Activation without a human approve is refused (20) and writes nothing.
- L-5 Activation without a plan id runs the zero-write preview, prints the plan id, and
  writes nothing (31).
- L-6 Activation with the exact plan id and confirmation writes one guidance entry citing
  the change id, marks the case applied, and returns 0.
- L-7 Repeating that activation is a replay (10) and leaves the bytes identical.
- L-8 Editing the durable decision record of a fixture makes the change stale: preview
  and activation both answer 40 and write nothing.
- L-9 Guidance text that widens authority is refused (20) before any record is written.
- L-10 Undo restores the previous bytes (0); after a later human edit, undo refuses with
  an undo conflict (41) and preserves the newer bytes.
- L-11 A disabled learning layer is not loaded, answers no command, and creates no
  folder.
- L-12 A broken change record is a contract failure (20) and a doctor error.
