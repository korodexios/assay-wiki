# Development

## Method

Spec → tests → code → verify → commit, one capability at a time.

```bash
uv sync --extra dev      # installs the chassis from PyPI as pinned in uv.lock
uv run make check     # ruff, mypy --strict, pytest
uv run make verify    # + kdx config check, kdx contracts check, kdx doctor, kdx run --once
uv run make pin       # re-pin the contract bundle after editing contracts/
```

`specs/` holds the numbered contract for each capability: inputs and outputs, state
transitions, the reason codes it can emit with severities, its exit band, its invariants,
and its acceptance scenarios. `contracts/` holds the machine-readable bundle the running
system verifies against itself; editing a file there without `make pin` blocks work.

## Status

| milestone | state |
| --- | --- |
| M0 bootstrap: identity, discovery, contract bundle, reason registry, layer contract, exit bands | done |
| M1 source identity, vault scan, deterministic preflight verdict | done |
| M2 work contract, semantic/typed proposal intake, schema validation | done |
| M3 review cases, decisions on an exact revision, deduped holds | done |
| M4 phase-checkpointed transactions, receipts, recovery, compensating undo | done |
| M5 derived projections, the activity log, the knowledge lint, and the model-free completion sweep | done |
| M6 published policy limits and retention, contract-bundle self-verification, intent-scoped access | done |
| M7 the human-input contract: guarded notes, allowlisted fields, surface locking, lanes | done |
| M8 layout check and repair behind a plan id, the user-shaped knowledge hierarchy, a move as a reviewed mutation | done |
| M9 trust tiers end to end: hash-bound Bronze/Silver/Gold, receipted promotion and demotion, corpus attestation to Gold, drift re-opened as Review | done |
| M10a import at scale: identity reconciliation, drift supersession, plan-id consent, held collisions and oversized corpora | done |
| M10b triage and batch decisions: declared risk, bounded batches, plan-id consent, cases that need individual attention kept out of the batch | done |
| M10c the machine reviewer: typed verdicts, the Silver ceiling, model identity as provenance, human precedence, and a durable verdict ledger | done |
| M10d corpus refresh: declared versioned adapters, deterministic classification held rather than guessed, fail-closed validation of adapter output, and a classified content-versus-formatting diff behind a plan id | done |
| M10e note retirement: tombstones and declared retention, derived views that follow the move, undo through compensation with trust following the note, and hard deletion gated as an explicit destructive act | done |
| M11a the dormant language layer: canonical-language posture, derived translations with the model recorded, a glossary that keeps terms consistent, and a language switch as a reviewed migration — zero work while dormant | done |
| M11b the dormant memory boundary: advice only, honest readiness, bounded recall recorded item by item, retention acknowledgements that never delete, and exported memory re-entering as captured material through ordinary Review | done |
| M11c the dormant learning loop: guidance rebuilt only from immutable reviewed decisions behind hash-verified replay fixtures, a Review case of its own, and a distinct guarded activation that never widens authority | done |
| M11d the dormant research intake: a generated report is context, never proof; anchors verify verbatim against captured originals, the package fails closed without them, and the report body is captured material that goes through ordinary Review | done |
| M11e the dormant gardening and zettelkasten posture: explicit delta-driven batches that enter Review as independently decidable children, declared lineage, mandatory sources, and protected human synthesis | done |
| M12a the dormant interchange layer: export-only knowledge and provenance bundles outside the vault behind a zero-write preview and its exact plan id, plus a support document redacted by construction | done |
| M12b the dormant automation layer: declared schedules, an exit-band trigger table, durable run evidence, and chassis-clock tasks that run only the deterministic spine | done |
| Definition-of-Done sweep: the whole-contract audit against the acceptance scenarios, in `VERIFICATION.md` | done |
| Retrieval for agents: lexical search with optional embeddings and reranking, context packs, maps, the agent notebook (specs 0037, 0042, 0043) | done |
| Official documentation as corpora: import, refresh, attestation, search first (specs 0027, 0037) | done |
| Bundles, Obsidian compatibility, a persistent index cache, the browser window (specs 0038 to 0041, 0045) | done |
| Agents over MCP with viewer/contributor roles, and who writes proposals: agents or the model-free robot (specs 0046, 0047) | done |
| The console for a person: Review answered with buttons, proposed notes in words, counts where work waits, Slovak texts (spec 0048) | done |
| The desk: read every note, search, and answer Review with the whole text, on the console's own screens (spec 0049) | done |
| The system as a whole: 35 modules, 64 pinned contract files, 544 reason codes, 1068 tests, 50 specs (numbers: `make stats`) | done |

The architecture is described in [concepts.md](concepts.md) and, capability by capability, in `specs/`;
`VERIFICATION.md` maps every acceptance scenario to its tests.

[Back to the README](../README.md)
