# Spec 0007 — The work contract (the frozen bounded assignment)

## Purpose

On `work_required` the **system**, not the agent, freezes the exact scope an external
agent may read, touch, and submit. The contract is content-addressed, hash-bound, and
stale the moment the world or the editorial contract moves under it.

## Inputs

- the preflight verdict and the scan report it was taken on,
- the durable source records,
- the editorial contract at `<durable>/editorial/profile.json` (profile, templates,
  learned guidance) — read, hashed, never rewritten here,
- `modules.assignment.max_sources` (int, 40), `max_pages` (int, 12),
  `max_anchors` (int, 60), `max_bytes_per_page` (int, 16384),
- the pinned mutation allowlist `contracts/allowlist.json`.

## Outputs

- `Assignment`: `assignment_id`, `state`, `revision`, `scan_fingerprint`,
  `editorial_fingerprint`, `bundle_fingerprint`, `sources` (id, locator, body hash),
  `read_paths`, `allowed_actions`, `stop_conditions`, `limits`, `stamps`,
  `issued_at`, `corrections_used`, `submissions`, `superseded_by`,
  `contract_hash`.
- one durable record per assignment at `<durable>/assignments/<assignment_id>.json`,
  validated against `contracts/schemas/assignment.schema.json`.
- CLI `kdx assign issue [--json]`, `kdx assign current [--json]`,
  `kdx assign show ASSIGNMENT_ID [--json]`, `kdx assign list [--json]`.

## Freezing rules

1. The frozen source set is exactly what the scan reported as changed: new locators and
   drifted locators. Vanished sources are named in `stop_conditions`, never assigned.
2. `read_paths` is bounded: the assigned locators, the configured creation roots, and
   nothing else. An agent that reads outside it is out of scope.
3. `allowed_actions` is the intersection of the pinned allowlist and what this work can
   use. An action outside it is refused at submission time.
4. `assignment_id` = `"as-"` + the first 16 hex digits of the SHA-256 over the frozen
   content (sources, read paths, actions, limits, the three fingerprints, the stamps).
   Same world, same id: issuing twice is idempotent.
5. The editorial contract is hashed into the assignment. Editing it mid-run makes the
   assignment stale — the agent's guidance cannot change under its own feet.
6. Limits are frozen numbers, not hints. Exceeding them at submission is a **hold**, not
   an error.

## State transitions

```
(none) ──issue on work_required──▶ issued
issued ──issue again, same fingerprints──▶ issued (same id, idempotent replay)
issued ──scan or editorial or bundle moved──▶ stale
issued ──a newer contract covers the same work──▶ superseded
issued ──accepted submission──▶ submitted
submitted ──applied (M4)──▶ closed
issued ──corrections exhausted──▶ failed
```

Only `issued` accepts a submission. A stale, superseded, submitted, closed, or failed
contract refuses one.

## Reason codes emitted

| code | severity |
| --- | --- |
| `ASSIGNMENT_ISSUED` | success |
| `ASSIGNMENT_CURRENT` | info |
| `ASSIGNMENT_STALE` | warning |
| `ASSIGNMENT_SUPERSEDED` | info |
| `ASSIGNMENT_CLOSED` | info |
| `ASSIGNMENT_NOT_FOUND` | error |
| `ASSIGNMENT_RECORD_INVALID` | error |
| `ASSIGNMENT_NO_WORK` | info |
| `ASSIGNMENT_LIMITS_INVALID` | error |
| `EDITORIAL_DEFAULTS_USED` | info |
| `EDITORIAL_INVALID` | error |
| `ALLOWLIST_MISSING` | error |
| `ALLOWLIST_INVALID` | error |

## Exit bands

- `kdx assign issue`: `11` a contract was frozen and issued (or the current one was
  re-issued idempotently), `10` nothing to freeze (`no_work`), `12` blocked,
  `20` invalid limits or allowlist, `50` unregistered.
- `kdx assign current`: `11` an open contract exists, `10` none does, `40` the stored
  contract is stale.
- `kdx assign show`: `0` found, `20` unknown id.
- `kdx assign list`: `0`.

## Invariants

- I-1: an assignment never changes its frozen fields once written.
- I-2: at most one assignment is open at a time.
- I-3: the id is a pure function of the frozen content.
- I-4: staleness is decided by recomputing the fingerprints, never by a timestamp.
- I-5: issuing writes exactly one record, and re-issuing writes nothing.

## Acceptance scenarios

- A-1: one new source → `kdx assign issue` exits 11 and names the source, its locator,
  and its body hash.
- A-2: issuing twice returns the same id and writes one record.
- A-3: capturing the source (world moves) → `kdx assign current` exits 40 and the record
  reads `stale`.
- A-4: editing the editorial profile mid-run → the assignment is stale.
- A-5: an unchanged vault → `kdx assign issue` exits 10 and writes nothing.
- A-6: a blocked verdict → `kdx assign issue` exits 12 and writes nothing.
- A-7: a hand-tampered assignment record fails the pinned schema and is reported.
