# 0026 — The machine reviewer: a decision model may review, but its ceiling is Silver

An optional decision model, invoked by the host, can read a Review case and answer it. The
kit treats that answer as **evidence about a model's judgement**, never as authority: it is
validated against the exact case revision, applied through the ordinary decision and
transaction spine, and recorded with the model's identity. What it can never do is reach
Gold, override a human, or decide what only a human may decide.

## Inputs

- A verdict payload the host writes: one verdict, or a bounded list of them. Each names the
  case, the **exact revision and ETag** it was produced against, the verdict
  (`accept | hold | reject`), a confidence in `[0, 1]`, a rationale, and the model's
  identity (name and version). Confidence is audit metadata: it never gates anything.
- `contracts/machine.json`: the verdict kinds and the review action each maps to, the trust
  ceiling (`silver`), the case types only a human may decide, the per-run verdict bound, the
  model-identity pattern, and where verdict records live.
- The pinned policy: the same `max_model_calls` bound that governs every other model use.
- Configuration `modules.machinereview.reviewer_enabled`: when it is false the subsystem does
  **zero** work — no case read, no decision, no record, no budget spent.

## Outputs

- A durable verdict record per accepted submission: the verdict as submitted, the model
  identity, the outcome the kit actually produced (`applied | held | rejected | disagreed |
  stale | replay`), and the decision, receipt, and tier change it caused.
- A tier change when — and only when — the machine accepted a case whose target is a
  knowledge note: Silver, receipted, hash-bound, with the model named as grantor.
- An ordinary `contradiction` case when the machine disagrees with a human who already
  decided that case.

## State transitions

| Machine verdict | Case | Knowledge | Tier |
| --- | --- | --- | --- |
| `accept` | decided and applied through the transaction spine | written, receipted | raised to **Silver** at most; Gold is never touched, demoted, or re-affirmed |
| `hold` | stays open, the rationale recorded as a deferral | unchanged | unchanged |
| `reject` | closed | unchanged | unchanged |
| any, against a moved case | untouched, reported stale | unchanged | unchanged |
| any, against a human-only case type | untouched | unchanged | unchanged |
| any, against a case a human already decided differently | untouched; a contradiction case opens | unchanged | unchanged |

## Reason codes

| Code | Severity |
| --- | --- |
| `MACHINE_APPLIED` | success |
| `MACHINE_HELD` | review |
| `MACHINE_REJECTED` | info |
| `MACHINE_REPLAYED` | info |
| `MACHINE_TIER_APPLIED` | info |
| `MACHINE_CEILING_KEPT` | info |
| `MACHINE_DISAGREEMENT_QUEUED` | review |
| `MACHINE_SCOPE_EXCEEDED` | review |
| `MACHINE_DISABLED` | info |
| `MACHINE_CASE_STALE` | warning |
| `MACHINE_TIER_REFUSED` | warning |
| `MACHINE_VERDICT_INVALID` | error |
| `MACHINE_CASE_UNKNOWN` | error |
| `MACHINE_HUMAN_ONLY` | error |
| `MACHINE_RECORD_INVALID` | error |

## Exit bands

| Band | Meaning here |
| --- | --- |
| 0 | the verdict was carried through the spine: applied, held, or rejected |
| 10 | the reviewer is off, or this exact verdict was already recorded |
| 20 | the payload breaks its schema, the case is unknown, or the case type is human-only |
| 31 | the verdict is held, a disagreement is queued for a human, or the run exceeds the model budget |
| 40 | the case moved after the model read it: nothing was decided |

## Invariants

1. No machine path produces Gold. The ceiling is declared, enforced by the trust layer's
   grantor rules, and re-checked here: a machine grant of Gold is refused, and a machine never
   demotes or re-affirms a Gold note. The ladder itself is the trust contract's — this module
   keeps no copy of the tier order and no note-wide scan: it asks the trust layer for the one
   note's tier and for the contract's ranks, so a contract that re-ranks a tier is obeyed and
   not shadowed by a constant here.
2. Model identity is provenance, not authority. Every verdict names the model and version; the
   decision actor is `machine:<name>@<version>`; nothing about the invoker or the model widens
   what may be written.
3. A machine verdict is an ordinary decision on an exact revision, applied through the same
   transaction spine, producing an ordinary receipt. There is no second review path.
4. A human decision outranks a machine verdict. Disagreement does not overwrite: it opens an
   ordinary contradiction case for a human, bounded like every other case.
5. Case types that destroy, move, merge, or re-trust are human-only. A machine verdict on one
   is refused before anything is written.
6. The same payload is idempotent: a replay names the original record and decides nothing twice.
7. Disabled means zero work: no case is read, no case is opened, no record is written, and no
   model budget is consumed.
8. The model's confidence never changes an outcome; it is recorded so a human can see how
   confident the machine claimed to be.

## Acceptance scenarios

- **C-1 Bronze accepted by a machine lands Silver.** A machine accept on an open proposal case
  writes the knowledge note, raises its tier to Silver naming the model, and records the
  decision, the receipt, and the verdict.
- **C-2 no machine path to Gold.** The same model asking for Gold is refused by the trust
  layer; a Gold note keeps its tier untouched by a machine accept.
- **C-3 hold is not silence.** A hold verdict keeps the case open and records the rationale.
- **C-4 reject closes without touching trust.** A reject verdict closes the case and changes no
  tier.
- **C-5 disagreement becomes a contradiction case.** A human deferred the case; the machine
  accepts it: the human decision stands, a contradiction case opens (31), and the verdict is
  recorded as `disagreed`.
- **C-6 a moved case is refused.** The case is deferred after the model read it: the verdict is
  stale (40) and no decision is written.
- **C-7 human-only types are refused.** A machine verdict on a collision case is refused (20)
  and the case is untouched.
- **C-8 replay is a no-op.** The same payload submitted twice produces one record and a
  `MACHINE_REPLAYED` answer (10).
- **C-9 disabled does zero work.** With the reviewer off, the submission answers
  `MACHINE_DISABLED` (10) and the vault, the cases, and the model budget are unmoved.
- **C-10 the model budget is a bound.** A payload with more verdicts than the published bound
  is held (31) and nothing is decided.

