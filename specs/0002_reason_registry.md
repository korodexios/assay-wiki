# Spec 0002 — The reason-code registry

## Purpose

One fixed registry names every refusal and every confirmation, with a fixed severity and
a human message. Unknown codes are themselves contract failures, so every outcome —
including "nothing new" and "rejected" — explains itself.

## Inputs

`contracts/reason_codes.json`: `schema_version` plus `codes[]` of
`{code, severity, message, next_action}`.

## Outputs

- `ReasonRegistry`: `get`, `has`, `codes`, `entries`, `counts_by_severity`, `duplicates`.
- `ReasonDetail`: a rendered reason with the paths it speaks about.
- `Outcome`: verdict, exit band, embedded details, and data — the envelope every command prints.
- CLI `kdx reasons list [--json] [--severity S]` and `kdx reasons show CODE`.

## Rules

1. A code matches `^[A-Z][A-Z0-9_]{2,}$`; severity is one of
   `info | success | warning | review | error`; `message` is non-empty.
2. A malformed entry, a duplicate code, a missing file, or an unsupported
   `schema_version` is **fatal** (`ContractViolation`), never a hold.
3. `get(code)` for an unregistered code raises with `UNKNOWN_REASON_CODE` in its message.
4. The registry and the code must agree in both directions:
   every code the code emits is registered, and every registered code is emitted somewhere.
   Both directions are reported by `kdx doctor`.

## Reason codes emitted

| code | severity |
| --- | --- |
| `REASON_REGISTRY_OK` | success |
| `REASON_REGISTRY_INVALID` | error |
| `REASON_REGISTRY_MISSING` | error |
| `UNKNOWN_REASON_CODE` | error |
| `REASON_CODE_UNREACHABLE` | warning |

## Exit bands

- `kdx reasons list`: `0`; `50` when the module is not registered.
- `kdx reasons show`: `0` when the code is known, `20` when it is not or none was given,
  `50` when unregistered.

## Invariants

- I-1: one registration per code; a code with two meanings explains nothing.
- I-2: an outcome never carries a code the registry does not declare.
- I-3: the registry is a contract file, so it is hash-pinned by spec 0003.

## Acceptance scenarios

- A-1: loading the shipped registry succeeds and reports no duplicates.
- A-2: a malformed severity, a blank message, a bad code shape, a duplicate, and a missing
  file each raise `ContractViolation`.
- A-3: `get("NOPE")` raises and names `UNKNOWN_REASON_CODE`.
- A-4: every code in the union of the domain `EMITTED_CODES` is registered, and every
  registered code is in that union.
- A-5: `Outcome.as_dict()` carries verdict, exit code, band name, worst severity, and the
  embedded reasons.
