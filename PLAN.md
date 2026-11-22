# assay-wiki — architecture plan (backend only)

Chassis: `korodexios-core` **0.4.2** (import root `korodexios_core`, `kdx`/`korodexios`,
`kdx.yml`, `KDX_*`). The chassis is read-only and pinned to the exact tested version.

## 0. Shape

```
assay-wiki/
  pyproject.toml            # distribution assay-wiki; korodexios-core==0.4.2 exact pin
  kdx.yml                   # core.project.{name: assay-wiki, version, contract_dir: contracts}
  Makefile                  # check = ruff + mypy --strict + pytest -q (+ contract/CLI gates)
  specs/<capability>.md     # numbered specs, written before tests, before code
  contracts/                # hash-pinned contract bundle, declared via contracts()
    kit.json                # version stamps: kit / schema / protocol / policy
    reason_codes.json       # fixed severity-stamped registry
    exit_bands.json         # published exit bands
    policy.json             # numeric limits, retention classes, promotion mode
    collections.manifest.json  # registered collections + authority modes + protections
    schemas/*.schema.json   # source, work_contract, semantic_proposal, typed_proposal,
                            # review_case, decision, receipt, transaction, attestation,
                            # adapter_manifest, triage_batch
    adapters/<type>.toml    # declared, versioned, deterministic adapters
  src/assay_wiki/
    cli.py                  # thin client: builds the chassis surface, returns its exit code
    contract/               # stdlib JSON-Schema-subset validator, bundle loader, version stamps
    domain/                 # pure dataclasses + hashing + fingerprints (no I/O policy)
    modules/<name>/         # one Module per domain feature + kdx_module.toml
  data/                     # DURABLE: ledger, receipts, cases, sources, transactions,
                            #   attestations, projections/, activity/
  var/                      # DISPOSABLE: log, locks, staging, backups, cache (gitignored)
  raw/ review/ wiki/        # the fixed layer roots (the vault IS this folder)
  tests/
```

The vault is the project root: `raw/` (capture) → `review/` (decision) → `wiki/` (knowledge)
are load-bearing fixed folders; `data/` is durable state, `var/` disposable. Nothing else.

## 1. Module battery (each a `korodexios_core.Module` + `kdx_module.toml`; priority = start order)

| # | module | owns |
| --- | --- | --- |
| 8 | `vault` | layer contract, fixed roots, creation roots, durable/disposable path roles, layout classification |
| 10 | `reasons` | reason-code registry: load, validate, embed; unknown code = contract failure |
| 12 | `selfcheck` | contract-bundle hash verification + version stamps; drift blocks work before anything starts |
| 15 | `policy` | numeric limits, retention classes, promotion-mode switch; scope exceeded routes to Review |
| 16 | `access` | collections, intents (read/index/model/advise/propose/apply/create), authority modes, protections, fail-closed ownership |
| 20 | `identity` | source identity: normalized-body hash + file hash, canonical locators, duplicate detection, family chains, drift |
| 30 | `scan` | deterministic vault scan → content fingerprint of inputs; model-free by construction |
| 40 | `preflight` | the change gate: `no_work / work_required / blocked` + exit band; asserts zero model/memory calls; blocked beats proceed |
| 50 | `assignment` | frozen bounded work contract: sources, read paths, allowed actions, stop conditions, limits, editorial-contract hash; submission re-check |
| 60 | `proposal` | semantic + typed proposal intake, schema validation, anchors verified verbatim against assigned sources, calibration (outcome/uncertainties/coverage), fail-closed |
| 70 | `review` | content-addressed deduplicated cases, revision + ETag, typed decisions, apply-time revalidation, stale semantics, backlog caps, lanes |
| 80 | `txn` | phase-checkpointed allowlisted transactions (prepared → files applied → backup recorded → committed → finalized), scoped backups, side-effect journal |
| 90 | `receipts` | immutable indexed receipts (verdict + reason details + embedded transaction); idempotency keys |
| 95 | `recovery` | health report (never repairs), finish-from-receipt / compensate-from-backup, conflict refusal, receipted; compensating undo with hash-match guard |
| 110 | `projections` | rebuildable derived views: index notes, catalog, counts, review notes, activity log; never a second authority |
| 120 | `sweep` | model-free completion sweep; held cases reported as `action_required`, never done |
| 130 | `humanio` | guarded review projections, allowlisted human fields, surface locking, structural capture of human edits |
| 140 | `layout` | layout check/repair (zero-write preview → plan id), reorganization as reviewed mutation, upgrade/migration edges, hash-checked rollback |
| 150 | `trust` | Bronze/Silver/Gold metadata, receipted promotion/demotion bound to content hash, tier staleness on edit, corpus attestation → Gold, drift re-open |
| 160 | `importer` | vault import by identity (nothing moves or rewrites), reconcile on re-import, deterministic triage clustering (model-assisted clustering is a future optional extension over the same plan-id/batch contract, not built), plan-id batch decisions |
| 170 | `machinereview` | decision-model reviewer: typed verdicts, Silver ceiling, model identity as provenance, disagreement → contradiction case |
| 180 | `corpus` | deterministic corpus classification, declared adapter selection + version record, refresh (fetch → identity compare → classified diff), fail-closed adapter-output validation |
| 190 | `retirement` | retire/tombstone, backlinks + derived views updated, retention purge, undo restore |
| 200 | `language` | canonical-language setting, translation projections (model-attributed, marked derived), glossary, language switch as reviewed migration |
| 210 | `memory` | memory boundary: advice only, honest readiness declaration, bounded recall (used/ignored/blocked), provider failure never changes the verdict, acks |
| 220 | `learning` | slow learning: rebuilt from immutable decisions, ≥2 reviewed decisions + frozen replay fixtures, allowlisted target, Review case, distinct guarded activation, never widens authority |
| 230 | `research` | research-package intake: reports are context, only independently verified excerpts support claims |
| 240 | `gardening` | gardening + zettelkasten posture: explicit delta-driven batches, lineage must resolve, sources mandatory, protected human synthesis |
| 250 | `interchange` | export-only interchange, provenance export, redacted support bundles (counts + reason codes, no bodies/secrets/paths) |
| 260 | `automation` | scheduler/triggers wiring, exit-band ergonomics, the `kdx run --once` spine tick |

Every optional module defaults **disabled** and does zero scan, proposal, or interface work when off.

## 2. Published exit bands (inside the chassis 4–125 pass-through)

| band | meaning |
| --- | --- |
| `0` | success, knowledge base changed (applied / decided / recovered) |
| `10` | verdict `no_work` — zero model, zero memory, no state written |
| `11` | verdict `work_required` — assignment frozen and issued |
| `12` | verdict `blocked` — interrupted transaction / contract drift / stale human input |
| `20` | fatal validation failure (malformed contract or proposal); state unchanged |
| `21` | contract-bundle drift (re-pin required before anything runs) |
| `30` | held → Review (the dominant outcome, not an error) |
| `31` | queued case = terminal success for an agent turn |
| `40` | stale decision / revision mismatch refusal |
| `41` | recovery conflict refusal (post-crash human edits preserved) |
| `42` | undo refused (result hashes no longer match) |
| `50` | environment / ledger invalid |

Chassis keeps `0–3`, `130`, `143`. Bands are declared in `contracts/exit_bands.json` and pinned by tests.

## 3. Reason codes

`contracts/reason_codes.json` is the single registry: `code`, `severity`
(`info|success|warning|review|error`), `message`, `next_action`. Every outcome — including
`nothing_new`, `rejected`, `abstain` — embeds its reason details. An unknown code is itself a
contract failure (`UNKNOWN_REASON_CODE`). Tests assert (a) every code the code emits is
registered and (b) every registered code is reachable.

## 4. Data model (durable, plain text + JSONL, no second store)

- `data/ledger/ledger.jsonl` — append-only, hash-chained; attestations and verification events
  only; verification goes stale, never lies; authorship `unknown` when unprovable.
- `data/receipts/<id>.json` — terminal proof: verdict `pass|continue|held|failed`, reason
  details, embedded transaction, idempotency key.
- `data/cases/<id>.json` — issue fingerprint = type + target + reason + evidence; revision + ETag.
- `data/sources/<id>.json` — normalized-body hash, file hash, canonical locator, family chain.
- `data/transactions/<id>.json` — phase checkpoints + side-effect journal.
- `data/projections/**` — rebuildable; agents never write them directly.
- `data/activity/activity.log` — human-readable proof.
- `wiki/**` — user-shaped topic hierarchy; frontmatter carries tier, provenance refs,
  verification state, classification tags, language.

## 5. Dependencies

Stdlib + the chassis only. PyYAML arrives transitively with the chassis (config, frontmatter).
JSON-Schema-subset validation is implemented locally in `src/assay_wiki/contract/validate.py`
— no new runtime dependency; logged as an upstream RFC.

## 6. CLI (thin clients, declarative `register_cli`, all under `kdx assay …`)

`status · preflight · assign · submit · cases · decide · apply · undo · recover ·
index · sweep · policy · access · trust · import · triage · batch · machine-review ·
corpus · note · language · memory · learn · research · garden · export · upgrade · repair`
— each with `--json`, `--yes`, non-TTY safety, and a published exit band.

## 7. Milestones (spec → tests → code → verify → commit)

M0 bootstrap (green `make check`, `kdx run --once`, `kdx doctor`, `kdx contracts check`) ·
M1 identity+scan+preflight+exit bands · M2 assignment+proposal+reason registry ·
M3 review cases+decisions+stale · M4 transactions+receipts+recovery+undo+idempotence ·
M5 projections+sweep+lint/doctor · M6 policy+selfcheck+access · M7 human-input contract ·
M8 layout+repair+upgrade/plan-id+rollback · M9 trust tiers+attestation ·
M10 import+triage+batch+machine reviewer+corpus refresh/adapters+retirement ·
M11 dormant optional layers · M12 automation+interchange+support bundle.

Each milestone ends with `uv run make check`, `kdx config check`, `kdx contracts check`,
`kdx doctor`, `kdx run --once` green, and one commit.

## 8. Expected upstream RFCs (`UPSTREAM_PROPOSALS.md`)

1. Exit-band registry + pass-through ergonomics for module commands.
2. Stable machine-readable (`--json`) envelope convention for module CLI handlers.
3. Contract-bundle re-verification at run start (the chassis only checks on demand).
4. Stdlib JSON-Schema-subset validator in the core (contract validation is universal).
5. Scheduler ergonomics for host-driven one-shot automation.
