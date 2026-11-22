# Spec 0005 — The deterministic vault scan

## Purpose

One deterministic pass over the capture layer, compared against the durable source
records, producing a **content fingerprint** of everything it looked at and a classified
set of changes. No model, no memory, no writes.

## Inputs

- the capture layer root from the vault layout,
- the durable source records,
- `modules.scan.max_files` (int, default 5000) and `modules.scan.max_bytes`
  (int, default 2097152): the bounds a scan will open.

## Outputs

- `ScanReport`: `fingerprint`, `files_scanned`, `registered`, `new_locators`,
  `drifted_locators`, `vanished_locators`, `duplicates`, `ignored`, `findings`.
- CLI `kdx scan [--json]` — a report only; it never writes.

## Rules

1. The scan walks the capture layer in sorted order and skips dot-prefixed names,
   `__pycache__`, and files that are not valid UTF-8 text.
2. A file over `max_bytes`, or a layer with more than `max_files` files, is
   **scope exceeded**: it routes to Review (`SCAN_SCOPE_EXCEEDED`, severity `review`),
   it does not error, and the files past the bound are not opened.
3. The fingerprint is SHA-256 over sorted `locator:file_hash` lines of the layer, plus
   sorted `source_id:body_hash:file_hash` lines of the records, plus the contract-bundle
   fingerprint, plus the layout and version stamps. Same inputs, same fingerprint.
4. The scan writes nothing: not a cache, not an index, not a run record.
5. The scan is the first thing a run does; a recall attempted before the scan completes is
   a determinism violation (`RECALL_BEFORE_SCAN`).

## Reason codes emitted

| code | severity |
| --- | --- |
| `SCAN_OK` | success |
| `SCAN_LAYER_MISSING` | warning |
| `SCAN_SCOPE_EXCEEDED` | review |
| `SCAN_FILE_IGNORED` | info |
| `RECALL_BEFORE_SCAN` | error |

## Exit bands

- `kdx scan`: `0` scanned (findings may still be reported), `12` when the capture layer
  root is missing, `50` when the module is not registered.

## Invariants

- I-1: two scans of an unchanged vault produce the same fingerprint and the same findings.
- I-2: any change to a scanned byte changes the fingerprint.
- I-3: the scan performs zero writes and zero model/memory calls.
- I-4: a vanished registered source is reported, never removed.

## Acceptance scenarios

- A-1: an unchanged vault scanned twice reports the identical fingerprint and no changes.
- A-2: adding a file reports it in `new_locators` and changes the fingerprint.
- A-3: editing a registered file reports it in `drifted_locators`.
- A-4: deleting a registered file reports it in `vanished_locators`; the record survives.
- A-5: two files with one normalized body appear in `duplicates`.
- A-6: a layer with more files than `max_files` reports `SCAN_SCOPE_EXCEEDED` at severity
  `review` and exits 0.
- A-7: a non-UTF-8 file is listed under `ignored` with `SCAN_FILE_IGNORED`.
