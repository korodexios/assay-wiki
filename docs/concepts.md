# How assay-wiki works

This repository is the **backend**: a deterministic gate with a ledger. It sits between
uncontrolled inputs (captured notes, clippings, agent synthesis, recalled memory) and
durable knowledge. It fingerprints the world, freezes a bounded assignment, accepts only
calibrated evidence-anchored proposals, holds everything ambiguous for typed human
decisions on exact revisions, applies through phase-checkpointed allowlisted transactions,
and proves everything with receipts, hash-bound verification, and compensating undo.

Built on the **korodexios-core** chassis (`korodexios_core`, `kdx`, `kdx.yml`, `KDX_*`),
pinned to the exact tested version. Stdlib plus the chassis: no database, no network, no
editor dependency. The whole system is one plain folder of human-readable text plus hidden
operational state.

Configuration lives in `kdx.yml` (published defaults) and `kdx.local.yml` (yours, not in git);
see [Configuration](configuration.md).

## The layer contract

`capture → review → knowledge`. Three fixed top-level folders are the contract every
surface shares:

| folder | layer | meaning |
| --- | --- | --- |
| `raw/` | capture | captured material: input, never knowledge |
| `review/` | review | the human decisions that authorize compiled knowledge |
| `wiki/` | knowledge | compiled knowledge; never re-enters as input without review |

Knowledge flows one way. Moving or merging a fixed root is a **repair decision for a
human**, never an automatic action. Inside `wiki/` the topic hierarchy belongs to the
user; trust, provenance, and review state follow the notes, never the folder placement.

Over the layers sits an explicit **trust tier** — never a folder convention:

- **Bronze** — candidate material that has not passed review.
- **Silver** — review happened, but full certainty is not claimed (a human with
  reservations, or a machine decision model).
- **Gold** — asserted as fully trusted truth; only a human attestation reaches it.

## Layout

```
assay-wiki/
  kdx.yml                 project configuration (CLI and KDX_* win over it)
  Makefile                check = ruff + mypy --strict + pytest; verify adds the kdx gates
  specs/                  numbered capability specs, written before tests, before code
  contracts/              the hash-pinned bundle: kit, exit bands, reason codes, schemas
  src/assay_wiki/
    cli.py                thin client: finds the root, hands tokens to the chassis
    version.py            kit / schema / protocol / policy stamps
    errors.py             fatal failures, each with a band and an operator hint
    presentation.py       one envelope for every command: JSON or tagged lines, same verdict
    contract/             the bundle: pins, verification, exit bands, a stdlib schema validator
    domain/               the vocabulary as data: layers, reasons, sources, scan, verdict, ledger
    modules/              the battery: one decoupled Module per feature + kdx_module.toml
  data/                   DURABLE: ledger, receipts, cases, sources, transactions, projections, activity log
  var/                    DISPOSABLE: logs, locks, staging, backups (gitignored)
  raw/ review/ wiki/      the fixed layer roots — the vault is this folder
```

## The spine and the battery

Every domain feature is a chassis module under `src/assay_wiki/modules/` with a
`kdx_module.toml`. Modules never import each other: they reach one another through the
chassis registry (`assay_wiki.domain.services`). `core.modules.strict_discovery` is on, so
one broken module refuses the boot.

| priority | module | owns |
| --- | --- | --- |
| 8 | `vault` | the layer contract: fixed roots, creation roots, durable/disposable roles |
| 10 | `reasons` | the fixed severity-stamped reason-code registry |
| 12 | `selfcheck` | the pinned contract bundle and the version stamps; drift blocks work |
| 15 | `policy` | the published envelope: numeric limits, retention classes, the promotion-mode switch; a scope violation routes to Review |
| 16 | `access` | intent-scoped authority over registered collections: authority modes, protections, fail-closed ownership |
| 20 | `identity` | source identity: body hash, file hash, canonical locator, family chains |
| 30 | `scan` | the deterministic capture-layer scan and its content fingerprint |
| 40 | `preflight` | the change gate: `no_work / work_required / blocked`, and its band |
| 50 | `assignment` | the frozen work contract: assigned sources, read paths, actions, limits, staleness by hash |
| 60 | `proposal` | proposal intake: pinned schemas, verbatim anchors, coverage accounting, allowlist, idempotence |
| 70 | `review` | content-addressed deduplicated cases, revision + ETag, typed decisions, apply-time revalidation, stale semantics |
| 80 | `txn` | phase-checkpointed allowlisted transactions, terminal receipts, compensating undo |
| 90 | `receipts` | the read side of the receipt ledger: what succeeded, and what exactly changed |
| 95 | `recovery` | the crash pass over the journals: finish or compensate, never guess |
| 110 | `projections` | rebuildable derived views — index note, catalog, counts, review queue, activity log — and the knowledge lint |
| 120 | `sweep` | the model-free completion sweep: finish authorized decisions, report held cases as action required |
| 130 | `humanio` | the human-input contract: guarded review notes, allowlisted human fields, surface locking, structural edit capture, derived review lanes |
| 140 | `layout` | layout check and repair behind a plan id; the user-shaped knowledge hierarchy, creation roots, and a move as a reviewed mutation |
| 150 | `trust` | Bronze/Silver/Gold as hash-bound metadata on the note: attestation to Gold, the machine ceiling at Silver, tier staleness on edit, and drift re-opened as Review |
| 160 | `importer` | an existing corpus arrives as captured material: a zero-write preview with a plan id, identity reconciliation on re-import, drift that supersedes the old capture, and collisions or oversized corpora held in Review |
| 170 | `machinereview` | carry a decision model’s typed verdict through the ordinary spine — Silver ceiling, model identity as provenance, human precedence, and a durable verdict ledger |
| 175 | `triage` | cluster and rank the review backlog deterministically by declared risk, hold the cases that need individual attention, and clear a bounded batch behind a plan id — every item still an ordinary decision on its own revision with its own receipt |
| 180 | `corpus` | refresh external documentation through declared versioned adapters: deterministic classification held rather than guessed, fail-closed validation of adapter output, and a classified content-versus-formatting diff behind a plan id |
| 190 | `retirement` | retire a knowledge note as a reviewed mutation into a tombstone: its payload kept under the published retention class, its tier and attestation untouched because both are bound to the bytes, undo by compensation, and hard deletion gated as an explicit destructive act |
| 200 | `language` | canonical-language posture, model-attributed translation projections marked derived, a glossary that keeps terminology consistent, and a language switch as a reviewed migration behind a plan id — dormant until the human wakes it |
| 210 | `memory` | the memory boundary: advice only, an honest readiness declaration, bounded recall recorded item by item as used, ignored, or blocked, retention acknowledgements that never delete, and exported memory re-entering as captured material that goes through ordinary Review |
| 220 | `learning` | the slow learning loop: guidance rebuilt only from immutable reviewed decisions behind hash-verified replay fixtures, held in Review, and written into the editorial contract only by a distinct guarded activation that can never widen authority |
| 230 | `research` | research intake: a generated report is context, never proof — every claim anchor is verified verbatim against captured originals, the package fails closed without them, and the report body itself is captured material that goes through ordinary Review |
| 240 | `gardening` | gardening and the zettelkasten posture: explicit delta-driven link work that enters Review as independently decidable children, declared lineage that must resolve, mandatory sources, duplicates, cycles, orphans and empty synthesis held rather than repaired, and human synthesis protected from machine authorship |
| 250 | `interchange` | interchange is export-only: a knowledge bundle and a provenance export written outside the vault behind a zero-write preview and its exact plan id, and a support document redacted by construction — counts, states, reason codes, and fingerprints, never a body, a path, or a secret |
| 260 | `automation` | automation is host-managed: declared schedules, an exit-band trigger table that names the next action for a published band, and durable run evidence for runs the host reports. The vault never runs a command by itself, and a scheduled task runs only the deterministic spine |


Later milestones add, in order: layout repair and upgrades, trust
tiers, import/triage/machine review/corpus refresh/retirement, and the dormant optional
layers (memory, learning, research, gardening, translation, interchange, automation).

## Data flow of one reviewed change

```
raw/ note ──scan──▶ fingerprint ──preflight──▶ verdict (no_work | work_required | blocked)
                                                  │
                              freeze work contract (hash-identified, bounded)
                                                  │
                    agent submits a semantic proposal (outcome, anchors, coverage)
                                                  │
              validate ── anchors verbatim against assigned sources ──▶ typed proposal
                                                  │
                        hold → Review case  |  decision on an exact revision
                                                  │
        transaction: prepared → files applied → backup recorded → committed → finalized
                                                  │
                    receipt (verdict + reason codes + embedded transaction)
                                                  │
                    wiki/ page + rebuilt projections + activity-log entry
```

Success is not "it generated pages". Success is: given any state of the user's data the
system can say deterministically what changed, refuse what violates the rules with a
machine-readable and human-explainable reason, apply exactly what a human approved on the
exact revision they saw, and afterwards prove what happened — to a machine via receipts and
to a human via the activity log — and how to undo it.

[Back to the README](../README.md)
