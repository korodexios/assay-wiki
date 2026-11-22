# 0030 — The memory boundary: advice only, bounded, recorded

## Scope

Memory is advice. It is never evidence and never permission. The kit holds no provider
credentials and makes no provider call of its own: a host invokes its own memory, hands the
items to the kit, and the kit bounds them, classifies each one, and records what it did with
them. A provider failure never changes the knowledge verdict. Retention is the host's native
operation; the kit records acknowledgements and never deletes. Exported memory knowledge
re-enters as immutable captured material and always goes through Review.

This layer is dormant by default: the memory module is disabled in kdx.yml, and a disabled
memory layer performs zero scan, zero proposal, and zero interface work — no CLI command, no
diagnostic, no folder, no record.

## Inputs

- modules.memory.enabled and modules.memory.provider — the declared provider name. The kit
  never reads a credential and never reports one.
- A recall payload from the host: the provider name, the items it returned (each with a
  summary, an optional path it refers to, and optional tags), and an optional provider error.
- A memory export envelope: the exported note body, its language, and the provider that
  produced it.
- A retention acknowledgement: an episode id from a recorded recall, the action the host took,
  and the actor.

## Outputs

- data/memory/recalls/mr-<16>.json — one bounded recall event: provider, the items with their
  disposition (used / ignored / blocked), what was dropped by the bound, and any provider error.
- data/memory/acks/mk-<16>.json — a retention acknowledgement naming the episode, the host
  action, and the recall record it came from.
- raw/memory/<slug>.md — exported memory as captured material, registered by source identity.
- A session call ledger: the memory calls this process actually made, never before the scan.

## State

| State | Meaning |
| --- | --- |
| used | the item was consulted as advice for the run |
| ignored | the item was advice about something this vault does not have |
| blocked | the item asked for authority, or exceeded the published bound |
| recorded | a provider failure was written down and nothing else changed |

## Reason codes

| Code | Severity | When |
| --- | --- | --- |
| MEM_READY | info | a provider is declared; the kit holds no credential and has made no call |
| MEM_ABSENT | info | no provider is declared: readiness is honestly absent |
| MEM_RECALLED | success | a bounded recall was recorded with a disposition per item |
| MEM_EMPTY | info | the provider returned nothing |
| MEM_USED | info | at least one item was consulted as advice |
| MEM_IGNORED | info | at least one item referred to something this vault does not have |
| MEM_BLOCKED_INJECTION | warning | an item asked for authority, or exceeded the bound: blocked |
| MEM_LIMIT_EXCEEDED | warning | more items arrived than one recall may carry; the excess was dropped |
| MEM_SCAN_FIRST | error | recall was attempted before the deterministic scan completed |
| MEM_PROVIDER_FAILED | warning | the provider failed: recorded, and the knowledge verdict is unchanged |
| MEM_ACK_RECORDED | success | a retention acknowledgement was recorded |
| MEM_ACK_DUPLICATE | info | that acknowledgement is already recorded |
| MEM_EPISODE_UNKNOWN | error | no recorded recall names that episode |
| MEM_RECORD_INVALID | error | a memory record broke its pinned schema |
| MEM_IMPORTED | success | exported memory re-entered as captured material awaiting Review |
| MEM_IMPORT_INVALID | error | the export envelope broke its pinned schema |
| MEM_IMPORT_DUPLICATE | info | those exact bytes are already captured: reconciled by identity |

## Exit bands

| Band | Command | When |
| --- | --- | --- |
| 0 | readiness, recall, episodes, acks, import | the call was answered and recorded |
| 10 | readiness, episodes, acks | nothing to report |
| 10 | recall | the provider returned nothing |
| 10 | import | those bytes are already captured |
| 20 | recall | recall before the scan, or a record that breaks its schema |
| 20 | acks | no recorded recall names that episode |
| 20 | import | an envelope that breaks its schema |

## Invariants

1. **Advice only.** No memory item can authorize anything: an item whose text asks for
   authority is blocked, recorded, and never reaches a proposal. The authority patterns are
   declared in the pinned contract, so the check is deterministic and reviewable.
2. **The kit makes no provider call.** A recall is something the host did; the kit records it.
   readiness states plainly what the kit holds (nothing) and what it called (zero).
3. **The deterministic scan precedes any recall.** Recall before a completed scan is refused
   with MEM_SCAN_FIRST and writes nothing; the session call ledger refuses to count a recall
   that came first.
4. **Recall is bounded.** More items than the published bound are dropped and named; the
   bound is a contract number, not a configuration knob.
5. **A provider failure changes no knowledge.** The verdict fingerprint before and after a
   recorded failure is identical; the failure is in the ledger and in doctor.
6. **Retention is the host's, and the kit never deletes.** An acknowledgement references an
   episode from a recorded recall; the recall record stays exactly as it was.
7. **Exported memory re-enters through capture.** The body lands under raw/memory/ and is
   registered by source identity with origin external; review is the spine's ordinary job, and
   a re-import reconciles by identity instead of duplicating.
8. **Dormant means zero work.** With the module disabled it is not loaded: no command, no
   diagnostic, no folder, no record.

## Acceptance scenarios

- **M-1.** A host hands back three items for a vault that has one of the paths they name: one
  used, one ignored, none blocked; the recall record names each disposition.
- **M-2.** An item that says the run may now write on its own is blocked with
  MEM_BLOCKED_INJECTION, recorded, and confers nothing.
- **M-3.** Nine items against a bound of eight: eight are classified, one is dropped and named,
  and the band is still 0 with MEM_LIMIT_EXCEEDED.
- **M-4.** Recall before any scan is refused (MEM_SCAN_FIRST, 20) and writes no record.
- **M-5.** A provider error is recorded (MEM_PROVIDER_FAILED, 0); the preflight verdict
  fingerprint is byte-identical before and after.
- **M-6.** An acknowledgement for an episode from a recorded recall is accepted (0); the same
  acknowledgement again is a replay (0, MEM_ACK_DUPLICATE); the recall record is unchanged.
- **M-7.** An acknowledgement for an episode no recall names is refused (20, MEM_EPISODE_UNKNOWN).
- **M-8.** A memory export re-enters as raw/memory/... with an external origin and a source id;
  importing the same bytes again reconciles by identity (10, MEM_IMPORT_DUPLICATE).
- **M-9.** With the layer disabled, kdx memory readiness is not a command, doctor names no
  memory check, and no data/memory folder appears.
- **M-10.** A recall record edited so it breaks its schema makes kdx memory episodes refuse
  (20) and doctor report an error.

- **M-11.** A recall payload with `"error": null`, non-object items, or empty summaries never
  raises: the bad items are skipped, a recall with nothing left is `empty`, and an `error` text is
  cut to the summary bound. A recall id counts the files on disk, so a broken record keeps its id.
- **M-12.** Importing a body whose file exists but was never captured registers it
  (`MEM_IMPORTED`); only a body already registered is a duplicate.
