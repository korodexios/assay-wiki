# 0020 — Layout check and repair: infrastructure only, plan id before any write

The vault is one plain folder. Checking it writes nothing. Repairing it is allowed only for
**kit infrastructure that is uniquely identified**, and only after a zero-write preview hands
the human an exact plan id that the apply must repeat. The knowledge layers are never
repaired automatically: moving or merging a fixed layer root is a human decision.

## Inputs

- The vault layout from `modules.vault.*` (spec 0001): the three fixed layer roots, the
  durable role folder, the disposable role folder, the contract folder.
- `contracts/layout.json` — the marker file name, the marker identity each role folder must
  carry, which findings are repairable automatically, the cap on plan actions, and the
  statement that knowledge layers are manual. Part of the pinned bundle.
- The markers themselves: `<role>/.assay-wiki.json` in the durable and disposable folders.
- For an apply: the exact plan id from a preview.

## Outputs

- A check report: every finding with its code, path, and whether the kit may act on it.
- A plan: ordered actions (`create_folder`, `create_marker`, `adopt_candidate`,
  `rebuild_projections`, `manual`), each naming its path, plus a **plan id** that is the
  fingerprint of the plan and the layout it was computed against. A preview writes nothing.
- A durable repair record at `data/layout/repairs/<repair_id>.json`: the plan id, the actions
  that ran, the paths touched, the before/after layout fingerprints, the actor, and the
  version stamps. Validated against the pinned schema before it is written.

## What may be repaired automatically

| Finding | Kit action |
| --- | --- |
| a role folder exists but carries no marker | write the marker |
| a role folder is missing and no candidate exists | create the folder, then the marker |
| a role folder is missing and exactly one uniquely identified candidate exists | adopt the candidate into the role path |
| the derived projections folder is absent | rebuild the projections, never restore them |
| a fixed layer root is missing | **manual**: the plan names it and says the kit will not move or merge a layer |
| a marker names another kit or role | **stop**: a foreign marker is never overwritten |

## State transitions

| From | To | Trigger |
| --- | --- | --- |
| intact | intact | a check finds nothing |
| intact | findings | a role, marker, or layer is missing or foreign |
| findings | previewed | a zero-write preview names the actions and a plan id |
| previewed | applied | the apply repeats the preview and the plan id matches |
| previewed | stale | the layout moved under the preview: the plan id no longer matches |
| applied | intact | the next check finds nothing |

## Reason codes

| Code | Severity |
| --- | --- |
| `LAYOUT_INTACT` | success |
| `LAYOUT_FINDINGS` | warning |
| `LAYOUT_LAYER_MISSING` | warning |
| `LAYOUT_ROLE_MISSING` | warning |
| `LAYOUT_MARKER_MISSING` | warning |
| `LAYOUT_MARKER_FOREIGN` | error |
| `LAYOUT_MARKER_OK` | info |
| `LAYOUT_PROJECTIONS_ABSENT` | info |
| `LAYOUT_CONTRACTS_OK` | info |
| `LAYOUT_KNOWLEDGE_MANUAL` | info |
| `LAYOUT_PLAN_PREVIEWED` | success |
| `LAYOUT_PLAN_REQUIRED` | error |
| `LAYOUT_PLAN_STALE` | warning |
| `LAYOUT_PLAN_TOO_LARGE` | error |
| `LAYOUT_NOTHING_TO_REPAIR` | info |
| `LAYOUT_REPAIRED` | success |
| `LAYOUT_AMBIGUOUS_SOURCE` | error |
| `LAYOUT_RECORD_INVALID` | error |

## Exit bands

| Band | Meaning here |
| --- | --- |
| 0 | intact, a plan was previewed, or a repair was applied |
| 10 | nothing to repair |
| 11 | findings the human should see, including a manual knowledge-layer action |
| 12 | blocked: two candidates claim one role, so the kit will not guess |
| 20 | the layout configuration is unusable, a marker belongs to another kit, no plan id was given, or a plan is too large |
| 40 | the plan id no longer matches the live layout: preview again |

## Invariants

1. A check and a preview write nothing at all: no folder, no marker, no record.
2. Repair touches only infrastructure. It never creates, moves, or merges a fixed layer root,
   and never touches a note.
3. A candidate is adoptable only when it is **uniquely** identified by its own marker; two
   candidates stop the plan instead of picking one.
4. A foreign marker is never overwritten: the kit refuses rather than adopting a folder that
   says it belongs to something else.
5. The plan id binds the apply to the preview: it is a hash over the actions and the layout
   fingerprint they were computed against. A moved layout makes the id stale (40), never
   silently re-planned.
6. Every applied repair is recorded durably, schema-validated, and append-only.
7. Derived views are rebuilt, never restored: an absent projections folder is a rebuild, not
   a rescue.
8. Repair is idempotent: applying the same plan twice records one repair; the second pass
   finds nothing to do.

## Acceptance scenarios

- **P-1 intact vault.** A healthy vault checks `intact` (0) with zero writes.
- **P-2 missing marker.** A role folder without its marker checks with `LAYOUT_MARKER_MISSING`
  (11); the preview names one `create_marker` action and writes nothing; the apply writes the
  marker, records the repair, and the next check is intact.
- **P-3 missing role folder.** A missing disposable folder previews `create_folder` plus
  `create_marker`; the apply creates both; a second apply returns `LAYOUT_NOTHING_TO_REPAIR`
  (10).
- **P-4 a uniquely identified candidate is adopted.** A moved role folder carrying the right
  marker is the only candidate: the plan names `adopt_candidate`, and the apply moves it into
  the role path.
- **P-5 two candidates stop the kit.** With two marked candidates the check reports
  `LAYOUT_AMBIGUOUS_SOURCE` (12) and no plan is offered.
- **P-6 a foreign marker is refused.** A marker naming another kit refuses with
  `LAYOUT_MARKER_FOREIGN` (20) and is left untouched.
- **P-7 knowledge layers stay manual.** A missing fixed layer root appears in the plan as
  `manual` with the kit refusing to act; the check exits 11.
- **P-8 the plan id is consent.** Applying with a stale or absent plan id refuses
  (`LAYOUT_PLAN_STALE` 40, `LAYOUT_PLAN_REQUIRED` 20) and writes nothing.

