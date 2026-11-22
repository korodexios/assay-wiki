# Spec 0000 — Project bootstrap and the verification loop

## Purpose

Fix the shape every later capability inherits: one plain folder, one chassis identity,
one config layer, one discovery root, one verification bar.

## Requirements

1.  The distribution is `assay-wiki`; the Python package is `src/assay_wiki/`; the chassis
    project identity is `core.project.name: assay-wiki`, `core.project.version`, and
    `core.project.contract_dir: contracts`.
2.  The chassis dependency is pinned to an **exact** version in `pyproject.toml`; that number is
    the single source of truth. `assay_wiki.version.CHASSIS_VERSION` states the same number, and
    every module manifest's `requires_core` gates on it with `==X.Y.Z` — never a range, because a
    range lets a later chassis boot a battery that was never tested against it. A running chassis
    whose version differs is a `VERSION_STAMP_MISMATCH`, not a silent upgrade.
3.  Configuration is read only through `LayeredConfig` / `ScopedConfig`. Precedence is
    CLI > `KDX_*` > `kdx.local.yml` > `kdx.yml` > defaults. No module reads `os.environ`.
4.  Durable state lives under `data/` (`core.paths.durable_dir`); disposable runtime state
    lives under `var/` (`core.paths.state_dir`). The two may not name the same place.
5.  Every domain feature is a module under `src/assay_wiki/modules/` with a
    `kdx_module.toml` (`name`, `description`, `version`, `entrypoint = "module.MODULE"`,
    `priority`, `depends_on`, `requires_core`). `core.modules.extra_paths` points at that root
    and `core.modules.strict_discovery` is on: one broken module refuses the boot.
6.  `src/assay_wiki/cli.py` is a thin client: it finds the project root and hands the tokens
    to the chassis. A capability that exists only in the CLI is a bug.
7.  Every command handler returns a published exit band (spec 0001 and 0003 pin the bands).
    The chassis owns 0–3, 130, and 143; assay-wiki never returns anything else.
8.  Diagnostics go to stderr through the module logger; the CLI owns stdout.
9.  `make check` runs ruff, `mypy --strict` over src/tests/tools, and pytest.
    `make verify` adds `kdx config check`, `kdx contracts check`, `kdx doctor`, and
    `kdx run --once`.

## Invariants

- I-1: exactly one config file is live (`kdx.yml`); `kdx.local.yml` is gitignored.
- I-2: no module imports another module's package; cross-module reach goes through the
  chassis registry (`assay_wiki.domain.services`).
- I-3: no second store of truth exists: `data/` is durable, `var/` is disposable, and
  `var/` is never read for meaning.

## Acceptance scenarios

- A-1: `kdx modules list` reports the battery with `failed=0`.
- A-2: `kdx contracts check` exits 0 and reports every declared file matching.
- A-3: `kdx run --once` exits 0 and leaves no daemon behind.
- A-4: `kdx doctor` reports no error-severity findings on a healthy vault.
- A-5: the installed chassis version equals the pinned version.
- A-6: every module manifest pins that exact version: `requires_core = "==<pinned>"`, read from
  `pyproject.toml`, with no range anywhere in the battery.
