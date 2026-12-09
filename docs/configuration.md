# Configuration

Precedence is sacred: **CLI args > `KDX_*` > `kdx.local.yml` > `kdx.yml` > built-in
defaults**. Configuration is read only through the chassis `LayeredConfig` /
`ScopedConfig`; no module touches `os.environ`.

Key project settings in `kdx.yml`:

- `core.project.name/version/contract_dir` — the one identity the chassis reports.
- `core.modules.extra_paths: [src/assay_wiki/modules]`, `strict_discovery: true`.
- `core.paths.state_dir: var` (disposable), `core.paths.durable_dir: data` (durable).
- `modules.vault.*` — the vault root, the three layer folders, creation roots, role folders.
- `modules.reasons.registry` — the reason-code file inside the contract directory.
- `modules.identity.*`, `modules.scan.max_files/max_bytes` — capture and scan bounds.
- `modules.assignment.max_sources/max_pages/max_anchors/max_bytes_per_page` — the numeric
  bounds frozen into every work contract; a proposal past them holds for Review instead of
  silently widening its own scope.
- `modules.proposal.max_payload_bytes` — the largest semantic payload one submission carries.
- `modules.review.max_open_cases` — how many cases may sit open before the backlog is a warning.
- `modules.txn.max_operations` — how many operations one transaction may carry; past that
  bound an apply holds for Review instead of silently widening its own scope.
- `modules.txn.promotion_mode` — `reviewed` (the default) or `automatic`. The switch is
  explicit, and everything the automatic path writes is compensable by `kdx undo`.
- `modules.policy.<limit>` — each published limit in `contracts/policy.json` may be
  tightened here (`0` means the published number stands). Configuration can only tighten:
  the effective limit is the smaller of the two, and `promotion_mode` is `automatic` only
  when the policy contract and the calling module both say so.
- `modules.access.*` — none. The registration is the pinned `contracts/access.json`,
  never a runtime knob, so two machines with the same checkout answer identically.
- `modules.humanio.*` — none. The note shape, the guarded machine fields, the human
  allowlist, the lane mapping, and the bound on resolution choices are the pinned
  `contracts/human_fields.json`.
- `modules.layout.*` — none. What the kit may repair, the marker identity each role
  folder must carry, the bound on plan actions, and the knowledge path rules are the pinned
  `contracts/layout.json`. Creation roots are vault configuration
  (`modules.vault.creation_roots`).
- The editorial contract lives at `data/editorial/profile.json`; when it is absent the
  built-in defaults are frozen into the work contract and reported with
  `EDITORIAL_DEFAULTS_USED`.
  The migration section of the same contract declares the vault state record, the only
  version edges the kit may traverse, the file classes with their merge policies, and
  the snapshot folder.
- `modules.trust.*` — none. The tiers, their order, the machine ceiling, the
  guarded block fields, and the attestation folder are the pinned `contracts/trust.json`;
  configuration cannot widen who may grant what.

- `modules.importer.*` — none. Which files are notes, what is ignored,
  how large one import may be, where captures land under the raw layer, and the
  attested origin of imported material are the pinned `contracts/import.json`; configuration cannot widen what one import may read.

- `modules.machinereview.reviewer_enabled` — the one switch: off, the reviewer
  reads no case, writes no record, and spends no model budget. The Silver ceiling, the
  case types only a human may decide, and the per-run verdict bound are the pinned
  `contracts/machine.json`, and the same `max_model_calls` policy
  limit that bounds every other model use.

- `modules.triage.*` — none. The batch bound, the queue bound, which case
  types must be read individually, and the risk weights are the pinned
  `contracts/triage.json`; configuration cannot widen a batch or soften a risk.

- `modules.corpus.sources` — per corpus, the operator's own fetch commands (spec 0027). Which documentation types exist, which transformations each
  adapter may perform, how large one refresh may be, and where registrations live are the
  pinned `contracts/adapters.json`; configuration cannot add an adapter or widen a refresh.

- `modules.retirement.*` — none. Where tombstones live, which retention class holds a
  retired payload, how many notes one plan may touch, and that deletion needs confirmation
  are the pinned `contracts/retirement.json`; configuration cannot soften a deletion.

- `modules.language.enabled` — false by default. A dormant language layer is not loaded at
  all: no command, no diagnostic, no folder, no record, zero scan and proposal work.
- `modules.language.canonical` — the canonical language of authored knowledge (default `en`).
  It must be one of the languages the pinned `contracts/language.json` allows; a value outside
  that set is a diagnostic error, and the kit never edits configuration for you.

- `modules.memory.enabled` — false by default. A dormant memory layer is not loaded at all:
  no command, no diagnostic, no folder, no record, zero scan and proposal work.
- `modules.memory.provider` — the declared provider `name`. The kit holds no credential,
  makes no provider call, and reports that plainly; the numeric bounds on recall are the pinned
  `contracts/memory.json`, not a knob.

- `modules.learning.enabled` — false by default. A dormant learning layer is not loaded at all:
  no command, no diagnostic, no folder, no record, zero scan and proposal work.
- `modules.learning.target` — the single thing learning may change, and it must appear in the
  allowlisted `targets` of `contracts/learning.json`. The minimum evidence, the guidance bound,
  the accepted decision actions, and the authority-widening patterns are pinned there too.

- `modules.research.enabled` — false by default. A dormant research layer is not loaded at all:
  no command, no diagnostic, no folder, no record, zero scan and proposal work.
- `modules.research.capture_folder` — where a generated report body is captured as material
  (default `raw/research`). The bounds on sources, claims, excerpts, and body size are the
  pinned `contracts/research.json`, not a knob.
- `modules.gardening.enabled` — false by default. A dormant gardening layer is not loaded at
  all: no command, no diagnostic, no folder, no plan, zero scan and proposal work.
- `modules.gardening.max_ops` — an operator cap on operations per plan (0 defers to the pinned
  bound). The case kind, the per-plan and per-vault bounds, the candidate overlap rule, the
  synthesis heading, and the protected synthesis value are pinned `contracts/gardening.json`.
- `modules.interchange.enabled` — false by default. A dormant interchange layer is not loaded
  at all: no command, no diagnostic, no folder, no record, zero scan and export work.
- `modules.interchange.max_notes` — an operator cap on notes per export (0 defers to the pinned
  bound). The export kinds, the document names, and the size bounds are pinned
  `contracts/interchange.json`. Destinations must live outside the vault.
- `modules.automation.enabled` — false by default. A dormant automation layer is not loaded
  at all: no command, no diagnostic, no chassis task, no `data/automation` folder, zero work.
- `modules.automation.max_runs_per_day` — an operator cap on reported runs per day (0 defers to
  the pinned default). Cadences, spine tasks, the run-evidence bounds, and the whole exit-band
  trigger table are pinned `contracts/automation.json`; every trigger row must name a published
  band, and an unpublished one is a contract failure.

[Back to the README](../README.md)
