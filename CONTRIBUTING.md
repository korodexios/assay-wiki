# Contributing to assay-wiki

Thank you for looking. assay-wiki is a one-person project in 0.x (beta); small, focused
changes are the easiest to accept.

## Before you start

- **A bug:** open an issue with both versions (the two `version` lines of `kdx doctor`: korodexios-core and assay-wiki), what you ran and what
  happened. A security problem goes through the private report in `SECURITY.md`, never
  an issue.
- **A feature:** open an issue first and describe the problem, so we agree on the shape
  before code is written.
- **A gap in the chassis** (`korodexios_core`): it belongs in
  [korodexios-core](https://github.com/korodexios/korodexios-core). Write it down with
  `kdx proposal new "..."` and see that project's `CONTRIBUTING.md`.

## Making a change

```bash
git clone https://github.com/korodexios/assay-wiki && cd assay-wiki
uv sync --extra dev
make check          # ruff, mypy --strict, pytest: green before and after
```

1. **Spec first.** Behaviour lives in a numbered spec (`specs/NNNN_*.md`). Change the spec,
   then the tests, then the code.
2. **Tests.** A fix comes with a test that failed before it. Map a new acceptance scenario
   to its tests in `VERIFICATION.md`.
3. **Contracts.** After editing anything in `contracts/`, run `make pin`; unpinned drift
   blocks the run.
4. **Changelog.** Describe the change for a user in `CHANGELOG.md`.
5. **Versions.** MAJOR.MINOR.PATCH: PATCH for fixes, MINOR for a new command, flag,
   config key or route, or (while 0.x) anything that breaks a downstream project. The
   maintainer sets the version when releasing.

Examples, fixtures and calibration notes are made up: never a real person's machines,
networks, projects, plans or numbers. `tests/test_no_private_names.py` stops the owner's
host names, private projects, networks and any personal e-mail address from being committed.

Modules never import each other, and verdicts stay deterministic: no model or network
call decides anything. Nothing from `var/`, `data/`, `raw/`, `wiki/`, `.env`,
`kdx.local.*`, tokens or personal notes belongs in a commit.
