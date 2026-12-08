# Changelog

All notable changes to assay-wiki. The numbered specs in `specs/` are the detailed record;
`VERIFICATION.md` maps each acceptance scenario to its tests.

## [Unreleased]

### Changed

- Built on korodexios-core 0.9.24 (was 0.8.1). The chassis now imports a project module by its real
  name, so `assay_wiki.modules.<name>.module` is the code it runs.

### Fixed

- `modules.corpus.sources` written in `kdx.yml` was never read; it is now (`get_mapping`).

## [0.1.0] - 2026-11-22

First public release. Built on korodexios-core 0.8.1.

### The gate (specs 0000 to 0016)

- Three fixed layers: `raw/` (capture), `review/` (human decisions), `wiki/` (knowledge).
- Deterministic change gate (`no_work`, `work_required`, `blocked`) with published exit bands;
  an unchanged vault does zero work and writes no state.
- Frozen work contracts, semantic proposals checked against verbatim anchors, deduplicated
  Review cases, typed decisions on an exact revision, phase-checkpointed transactions,
  receipts, recovery, and undo as a compensating receipt.
- A hash-pinned contract bundle; drift blocks the run.

### Trust and maintenance (specs 0017 to 0036)

- Policy limits, intent-scoped access, the human-input contract, layout check and repair.
- Trust tiers bronze, silver and gold, bound to the note's hash; only a person reaches gold.
- Import at scale, triage and batch decisions, a machine reviewer capped at silver, corpus
  refresh, note retirement with tombstones.
- Dormant-by-default layers: language, memory, learning, research, gardening, interchange,
  automation. Disabled, they do zero work.

### Agents and everyday use (specs 0037 to 0047)

- Search for agents (`kdx kb`, `/api/v1/kb/*`): lexical, optional embeddings and reranking,
  context packs, maps, related notes, health; official documentation ranks first.
- An agent notebook: kept, searchable, never reviewed; promotion hands a note to Review.
- Bundles to carry parts of a vault, Obsidian compatibility, a persistent index cache, and a
  browser window (Notes, Review, Trust).
- Agents over MCP (`POST /api/v1/mcp`, `kdx mcp serve`) with viewer and contributor roles: reads,
  the notebook and proposals, never decisions.
- Who writes proposals: agents by default, or a model-free robot that files agent submissions
  verbatim (`modules.proposal.proposer`).
- A Claude Code memory hook (`python -m assay_wiki.kb_hook`) that adds citable context to a prompt.
