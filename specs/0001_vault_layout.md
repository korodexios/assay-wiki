# Spec 0001 — The layer contract (capture → review → knowledge)

## Purpose

The three fixed layer roots are the contract every surface shares. This module reports
the layout, classifies any path against it, and creates a missing root when a human asks.
It never moves, merges, or renames a fixed root.

## Inputs

- `modules.vault.root` (str, default `.`): the vault root — one plain folder.
- `modules.vault.layer_raw` / `layer_review` / `layer_wiki` (str): vault-relative folders.
- `modules.vault.creation_roots` (list[str]): places inside the knowledge layer where new
  notes land.
- `modules.vault.durable_dir` / `disposable_dir` / `contract_dir` (str): state roles.

## Outputs

- `VaultLayout`: root, layer folders, creation roots, role folders.
- `PathClass`: `inside_vault`, `layer`, `role`, `code` for any path.
- `LayerFinding`: a reason code plus the paths it names; messages come from the registry.
- CLI `kdx vault status [--json]` and `kdx vault init [--json]`.

## State transitions

`missing → present` only by `vault init` (an explicit human action).
`present → missing` is a **finding** (`LAYER_ROOT_MISSING`), never an automatic repair.
There is no transition that moves a root: that is a repair decision for a human.

## Reason codes emitted

| code | severity |
| --- | --- |
| `VAULT_OK` | success |
| `VAULT_INITIALIZED` | success |
| `LAYER_ROOT_MISSING` | warning |
| `LAYER_ROOT_IS_FILE` | error |
| `LAYER_NESTED` | error |
| `LAYER_NAME_INVALID` | error |
| `LAYER_UNKNOWN` | error |
| `CREATION_ROOT_OUTSIDE_WIKI` | review |
| `ROLE_DIRS_COLLIDE` | error |
| `PATH_OUTSIDE_VAULT` | warning |
| `PATH_UNCLASSIFIED` | info |

## Exit bands

- `kdx vault status`: `0` when nothing is error-severity, `20` when the layout is broken,
  `50` when the vault module is not registered.
- `kdx vault init`: `0` when it created something, `10` when there was nothing to create,
  `20` when a fatal finding refused it, `50` when unregistered.

## Invariants

- I-1: the three layers are distinct and no layer folder contains another.
- I-2: creation roots are inside the knowledge layer.
- I-3: durable and disposable role folders are disjoint.
- I-4: an unclassified path inside the vault is never written by the system.
- I-5: `ensure_layers()` is idempotent: the second call creates nothing.

## Acceptance scenarios

- A-1: a fresh vault with the three roots classifies a raw file as layer `raw`,
  `data/…` as durable, `var/…` as disposable, `contracts/…` as contract, and a stray
  folder as unclassified with `PATH_UNCLASSIFIED`.
- A-2: a missing root yields `LAYER_ROOT_MISSING` (warning) and `vault init` creates it,
  reporting exactly which layers it made.
- A-3: `vault init` run twice: the second run is `no_work` at band 10.
- A-4: configuring `layer_review: raw/review` yields `LAYER_NESTED` and band 20.
- A-5: a path outside the vault is `PATH_OUTSIDE_VAULT` and carries no layer.
