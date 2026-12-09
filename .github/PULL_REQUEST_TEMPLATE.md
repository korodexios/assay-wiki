## What and why

<!-- One or two sentences. Link the issue: "Fixes #123". -->

## Checklist

- [ ] The spec (`specs/NNNN_*.md`) describes the new behaviour, and `VERIFICATION.md` maps it to tests.
- [ ] A fix comes with a test that failed before it.
- [ ] `make check` is green locally (ruff, `mypy --strict`, pytest); `make pin` was run if `contracts/` changed.
- [ ] `CHANGELOG.md` says what changes for a user.
- [ ] Nothing from `var/`, `data/`, `raw/`, `wiki/`, `.env`, `kdx.local.*`, tokens or personal notes is committed.
