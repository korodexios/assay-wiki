# 0025 — Triage and batch decisions: a thousand notes are cleared in batches, not one by one

A large import produces a large backlog. Nobody clears a backlog by reading every case. The
kit clusters open Review cases deterministically, ranks them by declared risk signals, keeps
the cases that must be read individually out of the batches, and lets a human clear a whole
cluster with one plan-id-confirmed operation. Every item still gets its own decision on its
own revision and its own receipt: batching is ergonomics, never a shortcut around the spine.

**Scope, stated once.** Deterministic clustering is both the default and the ceiling of this
capability: the same open cases, the same contract, and the same code give the same clusters in
the same order, and no model is consulted. Model-assisted clustering is a possible future
extension over the *same* contract — a plan id naming exact case revisions, the same batch
bound, one ordinary decision and receipt per item — and it is **not implemented** here. Nothing
in this spec waits for a model, and no behavior described below depends on one.

## Inputs

- The open Review cases: kind, target, reason code, revision, ETag, evidence, deferrals.
- The derived lane of each case type (`contracts/human_fields.json`), the trust tier of a
  target note (the trust module), and the declared risk weights.
- `contracts/triage.json`: the clustering keys, the risk weights, the batch bound, the queue
  bound, the exception rules, and where batch records live.
- A batch action chosen by the human, which must be legal for every case in the batch.

## Outputs

- A triage plan, writing nothing but its own disposable consent record: clusters (id, kind,
  lane, folder, size, risk, representative case, members with case id + revision + ETag),
  the exception queue, and a plan id over exactly the selected members.
- A batch apply: one decision per case against the exact revision and ETag the plan captured,
  each applied through the transaction spine, each with its own receipt — plus one durable
  batch record naming the plan id, the action, the actor, and every decision and receipt.
- Honest partial results: items that moved while the human were deciding are reported stale,
  the rest stay applied, and the next plan picks up what is left.

## State transitions

| Case state | Batch outcome |
| --- | --- |
| open, revision and ETag unchanged | decided, applied, receipted |
| open, revision or ETag moved | that item is stale; the case is marked stale; the rest continue |
| already closed by an earlier batch | replay: the original decision is named, nothing re-applied |
| an exception (collision, contradiction, a merge, a move, over-deferred, over-evidenced) | never batched; queued for individual attention |
| the batch action is illegal for the case's type | the whole plan is refused before anything is written |

| Command | Outcome |
| --- | --- |
| plan | clusters, exceptions, and a plan id; no case touched |
| apply with that plan id | one decision and one receipt per item |
| apply the same plan id again | `TRIAGE_NOTHING_NEW` (10): the ledger already carries it |
| apply after a case moved | refused as stale (40) when nothing can proceed; partial (31) when some items landed, and the moved case is queued |

## Reason codes

| Code | Severity |
| --- | --- |
| `TRIAGE_PLANNED` | success |
| `TRIAGE_APPLIED` | success |
| `TRIAGE_PARTIAL` | review |
| `TRIAGE_NOTHING_NEW` | info |
| `TRIAGE_REPLAYED` | info |
| `TRIAGE_ITEM_STALE` | warning |
| `TRIAGE_ITEM_REFUSED` | warning |
| `TRIAGE_EXCEPTION_QUEUED` | review |
| `TRIAGE_CLUSTER_EMPTY` | info |
| `TRIAGE_BATCH_TOO_LARGE` | warning |
| `TRIAGE_PLAN_STALE` | warning |
| `TRIAGE_PLAN_REQUIRED` | error |
| `TRIAGE_PLAN_UNKNOWN` | error |
| `TRIAGE_ACTION_NOT_ALLOWED` | error |
| `TRIAGE_NO_CASES` | info |
| `TRIAGE_RECORD_INVALID` | error |

## Exit bands

| Band | Meaning here |
| --- | --- |
| 0 | the plan was built, or every item in the batch landed (or replayed) |
| 10 | no open cases to triage, the cluster is empty, or this plan id is already in the ledger |
| 20 | no such plan id, no action named, an action illegal for the cluster, or a batch record that breaks its schema |
| 31 | the batch landed only partly: some items moved and are back in Review, and the exceptions are queued |
| 40 | the plan no longer describes the open cases: nothing was written |

## Invariants

1. Batching never bypasses the spine: every item is an ordinary decision on an exact revision,
   revalidated at apply time, producing an ordinary receipt. No second decision store exists.
2. A plan id binds the batch to the exact case revisions the human saw. A moved case makes the
   plan stale, or lands as a named stale item — never a silent decision on new bytes.
3. Exceptions are never swept into a batch. A collision, a contradiction, a merge, a move, an
   over-deferred or over-evidenced case is queued for individual attention, bounded by the
   published queue bound.
4. Risk is a declared, deterministic function of case facts — type, deferrals, evidence count,
   whether the target is attested or protected. No model, no clock, no vibes.
5. A batch is resumable: partial completion leaves the rest in Review. Open cases are re-planned;
   a case that moved is queued for individual attention, never decided blind.
   Replaying a consumed plan id is a no-op that names the original batch.
6. The batch action must be legal for every case in the batch, checked before anything is
   written; a batch that would decide one case illegally decides none.
7. The batch record is a ledger entry naming decisions and receipts; it is not authority, and
   derived views rebuild from the durable decisions and receipts underneath it.

## Acceptance scenarios

- **B-1 a cluster is cleared in one operation.** Several open cases of one type and folder are
  planned, and one plan-id-confirmed apply decides and applies every one, each with its own
  receipt, and one batch record names them all.
- **B-2 replay is a no-op.** Applying the same plan id again reports `TRIAGE_NOTHING_NEW` (10)
  and writes no second record.
- **B-3 a moved case lands stale, the rest land applied.** One case is deferred between plan and
  apply: that item is reported stale (31 partial), the others are applied, and the moved case
  is queued for individual attention rather than re-decided blind.
- **B-4 exceptions stay individual.** A collision case never appears in a cluster; it is in the
  bounded exception queue with its reason, and clearing the batch leaves it open.
- **B-5 the batch bound is honoured.** A cluster larger than the published bound is taken in
  bounded slices, each with its own plan id, and the corpus is cleared in that many operations.
- **B-6 an illegal action decides nothing.** An action not legal for the cluster's case type is
  refused (20) and no case moves.
- **B-7 a stale plan writes nothing.** Close a case after the plan; apply refuses (40) and no
  decision or receipt appears.

