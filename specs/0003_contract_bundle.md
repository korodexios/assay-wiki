# Spec 0003 — The contract bundle and the published exit bands

## Purpose

The system pins what it is: its schemas, its policy, its reason registry, its exit bands,
and its own version stamps. Drift blocks work before anything starts, and every artifact
carries the stamps so a mismatch is a validation failure rather than a guess.

## Inputs

- `contracts/**` — the bundle: `kit.json`, `exit_bands.json`, `reason_codes.json`, and later
  `schemas/`, `policy.json`, `adapters/`.
- `src/assay_wiki/contract/pins.py` — generated pins: `path`, `sha256`, `classification`,
  `merge_policy` per file.

## Outputs

- `BundleReport`: declared, verified, drifted, missing, and a `fingerprint` over the whole
  declared set (the fingerprint a later run is bound to).
- `KitStamps`: kit / schema / protocol / policy / chassis stamps the kit declares.
- CLI `kdx selfcheck bundle [--json]`, `kdx selfcheck stamps [--json]`.
- The `contracts()` hook: the same rows the chassis hashes for `kdx contracts check`.

## Rules

1. The pins are **code**. Editing a contract file without running `make pin` is a drift
   failure; re-pinning is a reviewed change to the build.
2. `verify_bundle` reads and hashes; it never writes, never rewrites, never guesses.
3. A declared file that cannot be read is `missing`; a file whose hash differs is `drift`.
4. An empty pin set is fatal: a system that pins nothing cannot verify itself.
5. `kit.json` must declare `schema_version` this build understands, and its stamps must
   equal the stamps in `assay_wiki.version`.
6. Exit bands are published: every code the system returns is in
   `contracts/exit_bands.json`, the enum in `contract/exitbands.py` has the same names and
   numbers, and the meanings are identical in both places.
7. Chassis-owned codes (1, 2, 3, 130, 143) are never assay-wiki bands.

## Reason codes emitted

| code | severity |
| --- | --- |
| `CONTRACT_BUNDLE_OK` | success |
| `CONTRACT_MISSING` | error |
| `CONTRACT_DRIFT_DETECTED` | error |
| `CONTRACT_FILE_MISSING` | error |
| `CONTRACT_SCHEMA_VERSION_UNSUPPORTED` | error |
| `VERSION_STAMP_MISMATCH` | error |
| `SELF_CHECK_OK` | success |

## Exit bands

| band | when |
| --- | --- |
| `0` | the bundle verifies and the stamps agree |
| `21` | drift or a missing contract file |
| `20` | the stamps disagree |
| `50` | the selfcheck module is not registered |

## Invariants

- I-1: `kdx contracts check` and `kdx selfcheck bundle` agree exactly: same rows, same hashes.
- I-2: the bundle fingerprint changes if and only if a pinned file changes.
- I-3: no code path rewrites a contract file.

## Acceptance scenarios

- A-1: the shipped bundle verifies: every declared file matches.
- A-2: editing a contract file without re-pinning reports `CONTRACT_DRIFT_DETECTED` naming
  the file, and `kdx contracts check` exits 3.
- A-3: deleting a declared file reports `CONTRACT_FILE_MISSING`.
- A-4: `kit.json` with an unknown `schema_version` is fatal.
- A-5: `tools/pin_contracts.py --check` exits 0 on a pinned tree and 1 on a stale one.
- A-6: the exit-band enum, the JSON, and `BAND_MEANINGS` agree name-for-name and
  meaning-for-meaning.
