# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

assay-wiki is the **backend of a local-first knowledge system**: a deterministic gate with a ledger between uncontrolled inputs (captured notes, agent synthesis, recalled memory) and durable knowledge. Automation may never bypass human judgment; everything ambiguous is held as a Review case for a typed human decision on an exact revision. It is built on the **korodexios-core** chassis (`korodexios_core`, the `kdx` CLI, `kdx.yml`, `KDX_*` env), pinned to exactly `0.8.1` and resolved from https://github.com/korodexios/korodexios-core.git (see `[tool.uv.sources]` in `pyproject.toml`). Stdlib plus the chassis only: no DB, no network.

## Commands

The Makefile uses `uv run` when uv exists, else `.venv/bin/`.

- `make check` — the CI bar: `ruff check src tests tools` + `mypy` (strict, over src/tests/tools) + `pytest -q`
- `make verify` — check + `kdx config check` + `kdx contracts check` + `kdx doctor` + `kdx run --once`
- Single test: `uv run pytest tests/test_triage.py::test_name -q` (pytest `pythonpath = ["src", "."]`)
- `make pin` — regenerate contract pins (`tools/pin_contracts.py`) after editing anything in `contracts/`
- Operate the system through the chassis CLI: `kdx preflight`, `kdx scan`, `kdx doctor`, `kdx index rebuild`, `kdx receipt list`, etc. (`assay-wiki` is a thin client in `cli.py`).

## Architecture

**Layer contract** — three fixed top-level folders: `raw/` (capture, input only) → `review/` (human decisions) → `wiki/` (compiled knowledge). Knowledge flows one way; moving a fixed root is a human repair decision. Trust (bronze/silver/gold) is an explicit tier tracked by the system, never a folder convention; only a human attestation reaches gold.

**Spine and battery** — every feature is a chassis module in `src/assay_wiki/modules/<name>/` (`module.py` + `kdx_module.toml` with `priority`, `depends_on`, and `requires_core = "==0.8.1"`). Modules **never import each other**; they talk through the chassis registry via `assay_wiki.domain.services`. `core.modules.strict_discovery` is on, so one broken module refuses the whole boot. Pure logic lives in `src/assay_wiki/domain/` (vocabulary as data: scan, verdict, proposal, decisions, transactions, trust, triage, ...); `modules/` wires it to the chassis. Module order (priority) follows the pipeline: vault → reasons → selfcheck → policy → access → identity → scan → preflight → assignment → proposal → review → txn → receipts → recovery → projections, then optional layers (trust, importer, triage, machinereview, corpus, retirement, bundle, gui (the older console at `/assay`, `kdx gui`; spec 0041), and the window itself: the chassis shell at `/ui/shell.html` (`kdx ui --shell`) draws the `[ui]` tables of retrieval, review and trust (spec 0045), and disabled-by-default research/gardening/interchange/automation/learning/memory/language).

**Pipeline** — fingerprint the vault (`scan`) → change gate verdict `no_work / work_required / blocked` with an exit band (`preflight`) → frozen, hash-identified assignment → proposal intake (pinned schemas, verbatim anchors, coverage accounting, allowlist, idempotence) → deduplicated Review cases with revision + ETag → typed decisions with apply-time revalidation (stale degrades to refused) → phase-checkpointed allowlisted transactions → terminal receipts; `recovery` finishes or compensates interrupted journals; undo is a compensating receipt, refused if result hashes moved. An unchanged vault must do zero work and write no state.

**Contract bundle** — `contracts/` (kit, exit bands, reason codes, schemas, policy, trust, etc.) is hash-pinned. Editing any file there without re-running `make pin` is detected as drift and **blocks the run** (`selfcheck`). Reason codes are a fixed severity-stamped registry (`contracts/reason_codes.json`); tests (`test_reason_coverage.py`, `test_exit_bands.py`) enforce that every code is published and lands in a band. Every `kdx_module.toml` must pin the exact chassis version.

**State** — `data/` is DURABLE (ledger, receipts, cases, sources, proposals, transactions, activity); `data/projections/` and `data/activity/` are derived and rebuilt by `kdx index rebuild` (gitignored, never a second authority). `var/` is DISPOSABLE (logs, locks, staging, backups). Config precedence: CLI > `KDX_*` env > `kdx.local.yml` > `kdx.yml`; config can tighten but never widen the published policy limits (0 = published number stands).

**Determinism/safety rules** — verdicts are deterministic (zero model/memory calls); disabled optional subsystems must do zero work; text in sources/proposals that asks for authority is recorded, never obeyed; every command emits one envelope (`presentation.py`) with the same verdict in JSON or tagged-line form.

## Workflow docs

- `specs/NNNN_*.md` — numbered capability specs, written before tests and code; update the relevant spec when changing behavior.
- `VERIFICATION.md` — maps each acceptance scenario to the tests (`file::test_name`) and live evidence; keep it in sync.
- `PLAN.md`, `UPSTREAM_PROPOSALS.md` (RFCs for the chassis).
