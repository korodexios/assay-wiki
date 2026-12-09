# assay-wiki

A **local-first personal knowledge system** whose job is to turn captured source material
into trusted, connected, durable knowledge **without ever letting automation bypass human
judgment**.

This repository is the **backend**: a deterministic gate with a ledger. It sits between
uncontrolled inputs (captured notes, clippings, agent synthesis, recalled memory) and
durable knowledge. It fingerprints the world, freezes a bounded assignment, accepts only
calibrated evidence-anchored proposals, holds everything ambiguous for typed human
decisions on exact revisions, applies through phase-checkpointed allowlisted transactions,
and proves everything with receipts, hash-bound verification, and compensating undo.

Built on the **korodexios-core** chassis (`korodexios_core`, `kdx`, `kdx.yml`, `KDX_*`),
pinned to the exact tested version. Stdlib plus the chassis: no database, no network, no
editor dependency. The whole system is one plain folder of human-readable text plus hidden
operational state.

**Who it is for.** People who keep notes or documentation (in a folder, or in Obsidian) and let AI
agents read and contribute to them, but want every change to durable knowledge to pass a person's
decision, with a receipt and an undo. Agents get a search API and an MCP server with read and
"hand in" rights only; they can never approve, apply or attest anything.

## Quick start

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/). Linux, Windows and macOS.

```bash
git clone https://github.com/korodexios/assay-wiki.git && cd assay-wiki
uv sync --extra dev                       # also fetches the pinned korodexios-core chassis
uv run kdx vault init                     # creates raw/ (capture), review/ and wiki/ (knowledge)
uv run kdx doctor                         # everything should be green
```

One reviewed change, end to end (an agent hands in a note, a person decides):

```bash
uv run kdx kb submit --agent demo --title "Restart trick" --body "Restart with kdx stop, then kdx run."
uv run kdx proposals robot                # the model-free proposer turns it into a proposal (spec 0047)
uv run kdx review list                    # one open case: note its case id, revision and etag
uv run kdx decide CASE_ID --action approve --revision 1 --etag ETAG --actor YOU   # prints a decision id
uv run kdx apply DECISION_ID              # writes wiki/inbox/demo/restart-trick-….md, with a receipt
uv run kdx kb find restart                # the new note, tier bronze until you attest it
```

Then run it as a service and open the window:

```bash
uv run kdx run                            # the daemon (control plane on 127.0.0.1)
uv run kdx ui --shell                     # Notes, Review and Trust in the browser
uv run kdx users add my-agent --role contributor   # a token for an agent (MCP: POST /api/v1/mcp)
```

Configuration lives in `kdx.yml` (published defaults) and `kdx.local.yml` (yours, not in git).
Agents: see "For agents" and "MCP for agents" below.

## The layer contract

`capture → review → knowledge`. Three fixed top-level folders are the contract every
surface shares:

| folder | layer | meaning |
| --- | --- | --- |
| `raw/` | capture | captured material: input, never knowledge |
| `review/` | review | the human decisions that authorize compiled knowledge |
| `wiki/` | knowledge | compiled knowledge; never re-enters as input without review |

Knowledge flows one way. Moving or merging a fixed root is a **repair decision for a
human**, never an automatic action. Inside `wiki/` the topic hierarchy belongs to the
user; trust, provenance, and review state follow the notes, never the folder placement.

Over the layers sits an explicit **trust tier** — never a folder convention:

- **Bronze** — candidate material that has not passed review.
- **Silver** — review happened, but full certainty is not claimed (a human with
  reservations, or a machine decision model).
- **Gold** — asserted as fully trusted truth; only a human attestation reaches it.

## Layout

```
assay-wiki/
  kdx.yml                 project configuration (CLI and KDX_* win over it)
  Makefile                check = ruff + mypy --strict + pytest; verify adds the kdx gates
  specs/                  numbered capability specs, written before tests, before code
  contracts/              the hash-pinned bundle: kit, exit bands, reason codes, schemas
  src/assay_wiki/
    cli.py                thin client: finds the root, hands tokens to the chassis
    version.py            kit / schema / protocol / policy stamps
    errors.py             fatal failures, each with a band and an operator hint
    presentation.py       one envelope for every command: JSON or tagged lines, same verdict
    contract/             the bundle: pins, verification, exit bands, a stdlib schema validator
    domain/               the vocabulary as data: layers, reasons, sources, scan, verdict, ledger
    modules/              the battery: one decoupled Module per feature + kdx_module.toml
  data/                   DURABLE: ledger, receipts, cases, sources, transactions, projections, activity log
  var/                    DISPOSABLE: logs, locks, staging, backups (gitignored)
  raw/ review/ wiki/      the fixed layer roots — the vault is this folder
```

## The spine and the battery

Every domain feature is a chassis module under `src/assay_wiki/modules/` with a
`kdx_module.toml`. Modules never import each other: they reach one another through the
chassis registry (`assay_wiki.domain.services`). `core.modules.strict_discovery` is on, so
one broken module refuses the boot.

| priority | module | owns |
| --- | --- | --- |
| 8 | `vault` | the layer contract: fixed roots, creation roots, durable/disposable roles |
| 10 | `reasons` | the fixed severity-stamped reason-code registry |
| 12 | `selfcheck` | the pinned contract bundle and the version stamps; drift blocks work |
| 15 | `policy` | the published envelope: numeric limits, retention classes, the promotion-mode switch; a scope violation routes to Review |
| 16 | `access` | intent-scoped authority over registered collections: authority modes, protections, fail-closed ownership |
| 20 | `identity` | source identity: body hash, file hash, canonical locator, family chains |
| 30 | `scan` | the deterministic capture-layer scan and its content fingerprint |
| 40 | `preflight` | the change gate: `no_work / work_required / blocked`, and its band |
| 50 | `assignment` | the frozen work contract: assigned sources, read paths, actions, limits, staleness by hash |
| 60 | `proposal` | proposal intake: pinned schemas, verbatim anchors, coverage accounting, allowlist, idempotence |
| 70 | `review` | content-addressed deduplicated cases, revision + ETag, typed decisions, apply-time revalidation, stale semantics |
| 80 | `txn` | phase-checkpointed allowlisted transactions, terminal receipts, compensating undo |
| 90 | `receipts` | the read side of the receipt ledger: what succeeded, and what exactly changed |
| 95 | `recovery` | the crash pass over the journals: finish or compensate, never guess |
| 110 | `projections` | rebuildable derived views — index note, catalog, counts, review queue, activity log — and the knowledge lint |
| 120 | `sweep` | the model-free completion sweep: finish authorized decisions, report held cases as action required |
| 130 | `humanio` | the human-input contract: guarded review notes, allowlisted human fields, surface locking, structural edit capture, derived review lanes |
| 140 | `layout` | layout check and repair behind a plan id; the user-shaped knowledge hierarchy, creation roots, and a move as a reviewed mutation |
| 150 | `trust` | Bronze/Silver/Gold as hash-bound metadata on the note: attestation to Gold, the machine ceiling at Silver, tier staleness on edit, and drift re-opened as Review |
| 160 | `importer` | an existing corpus arrives as captured material: a zero-write preview with a plan id, identity reconciliation on re-import, drift that supersedes the old capture, and collisions or oversized corpora held in Review |
| 170 | `machinereview` | carry a decision model’s typed verdict through the ordinary spine — Silver ceiling, model identity as provenance, human precedence, and a durable verdict ledger |
| 175 | `triage` | cluster and rank the review backlog deterministically by declared risk, hold the cases that need individual attention, and clear a bounded batch behind a plan id — every item still an ordinary decision on its own revision with its own receipt |
| 180 | `corpus` | refresh external documentation through declared versioned adapters: deterministic classification held rather than guessed, fail-closed validation of adapter output, and a classified content-versus-formatting diff behind a plan id |
| 190 | `retirement` | retire a knowledge note as a reviewed mutation into a tombstone: its payload kept under the published retention class, its tier and attestation untouched because both are bound to the bytes, undo by compensation, and hard deletion gated as an explicit destructive act |
| 200 | `language` | canonical-language posture, model-attributed translation projections marked derived, a glossary that keeps terminology consistent, and a language switch as a reviewed migration behind a plan id — dormant until the human wakes it |
| 210 | `memory` | the memory boundary: advice only, an honest readiness declaration, bounded recall recorded item by item as used, ignored, or blocked, retention acknowledgements that never delete, and exported memory re-entering as captured material that goes through ordinary Review |
| 220 | `learning` | the slow learning loop: guidance rebuilt only from immutable reviewed decisions behind hash-verified replay fixtures, held in Review, and written into the editorial contract only by a distinct guarded activation that can never widen authority |
| 230 | `research` | research intake: a generated report is context, never proof — every claim anchor is verified verbatim against captured originals, the package fails closed without them, and the report body itself is captured material that goes through ordinary Review |
| 240 | `gardening` | gardening and the zettelkasten posture: explicit delta-driven link work that enters Review as independently decidable children, declared lineage that must resolve, mandatory sources, duplicates, cycles, orphans and empty synthesis held rather than repaired, and human synthesis protected from machine authorship |
| 250 | `interchange` | interchange is export-only: a knowledge bundle and a provenance export written outside the vault behind a zero-write preview and its exact plan id, and a support document redacted by construction — counts, states, reason codes, and fingerprints, never a body, a path, or a secret |
| 260 | `automation` | automation is host-managed: declared schedules, an exit-band trigger table that names the next action for a published band, and durable run evidence for runs the host reports. The vault never runs a command by itself, and a scheduled task runs only the deterministic spine |


Later milestones add, in order: layout repair and upgrades, trust
tiers, import/triage/machine review/corpus refresh/retirement, and the dormant optional
layers (memory, learning, research, gardening, translation, interchange, automation).

### Data flow of one reviewed change

```
raw/ note ──scan──▶ fingerprint ──preflight──▶ verdict (no_work | work_required | blocked)
                                                  │
                              freeze work contract (hash-identified, bounded)
                                                  │
                    agent submits a semantic proposal (outcome, anchors, coverage)
                                                  │
              validate ── anchors verbatim against assigned sources ──▶ typed proposal
                                                  │
                        hold → Review case  |  decision on an exact revision
                                                  │
        transaction: prepared → files applied → backup recorded → committed → finalized
                                                  │
                    receipt (verdict + reason codes + embedded transaction)
                                                  │
                    wiki/ page + rebuilt projections + activity-log entry
```

Success is not "it generated pages". Success is: given any state of the user's data the
system can say deterministically what changed, refuse what violates the rules with a
machine-readable and human-explainable reason, apply exactly what a human approved on the
exact revision they saw, and afterwards prove what happened — to a machine via receipts and
to a human via the activity log — and how to undo it.

## Configuration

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

## CLI

Every command answers with the same envelope — a verdict, its exit band, and the reasons
that explain it — in tagged lines or with `--json`.

| command | what it does |
| --- | --- |
| `kdx vault status [--json]` | report the layer contract, the state roles, and what is missing |
| `kdx vault init [--json]` | create missing fixed layer roots; never moves or merges one |
| `kdx reasons list [--json] [--severity S]` | list the registered reason codes |
| `kdx reasons show CODE` | show one code: severity, message, next action |
| `kdx selfcheck bundle [--json]` | re-hash every pinned contract file and report drift |
| `kdx selfcheck stamps [--json]` | report the kit/schema/protocol/policy stamps and any mismatch |
| `kdx source capture PATH [--supersedes ID] [--origin O] [--language C] [--json]` | register captured material by identity; idempotent, drift refused |
| `kdx source list [--json]`, `kdx source show SOURCE_ID` | read the durable source records |
| `kdx scan [--json]` | one deterministic pass over the capture layer: fingerprint and classified difference, zero writes |
| `kdx preflight [--json]` | the change gate: exits 10 no_work, 11 work_required, 12 blocked |
| `kdx assign issue [--json]` | freeze and issue the next work contract: 11 issued/current, 10 no_work, 12 blocked |
| `kdx assign current [--json]` | report the open contract: 11 current, 10 none, 40 stale |
| `kdx assign show ASSIGNMENT_ID`, `kdx assign list [--json]` | read the durable work contracts |
| `kdx propose FILE\|- [--json]` | submit one semantic proposal: 0 accepted, 30 held, 20 fatal, 40 stale |
| `kdx proposals show PROPOSAL_ID`, `kdx proposals list [--json]` | read the durable typed proposals |
| `kdx review sync [--json]` | open cases from durable truth: 31 queued, 10 nothing to review, 12 blocked |
| `kdx review list [--json]`, `kdx review show CASE_ID [--json]` | read the cases, their evidence, and whether they are stale |
| `kdx decide CASE_ID --action A [--revision N] [--etag E] [--field K=V] [--actor NAME] [--note TEXT] [--json]` | one typed decision on an exact revision: 0 recorded, 40 stale, 20 refused |
| `kdx apply DECISION_ID [--json]` | apply what a human decided, through a journal: 0 applied or replayed, 40 stale, 30 held, 20 refused, 12 blocked |
| `kdx promote PROPOSAL_ID [--json]` | the bounded automatic promotion path; refused while `promotion_mode` is `reviewed` |
| `kdx undo TRANSACTION_ID [--json]` | compensate an automatic promotion: 0 compensated, 42 refused, 20 no receipt |
| `kdx journal show TRANSACTION_ID`, `kdx journal list`, `kdx journal health [--json]` | read the journals; `health` names interrupted ones without touching them |
| `kdx receipt show RECEIPT_ID`, `kdx receipt list [--json]` | read the terminal proof: verdict, changed flag, and the hash each target ended at |
| `kdx recover [--json]`, `kdx recover show [--json]` | finish or compensate interrupted journals: 0 recovered, 10 nothing, 41 conflict, 20 unreadable journal |
| `kdx index rebuild [--json]` | recompute every derived view from durable records: 0 rebuilt, 10 already current (zero writes), 20 invalid |
| `kdx index status [--json]` | do the views match durable truth? 0 current, 10 stale, 20 invalid; zero writes |
| `kdx lint [--json]` | knowledge-layer integrity: 0 clean, 11 findings, 20 unreadable note; zero writes |
| `kdx sweep [--json]` | finish what a human already authorized: 0 applied or replayed, 31 action required, 10 nothing, 12 blocked; zero model and zero memory calls |
| `kdx policy show [--json]` | the effective envelope: limits, retention classes, promotion mode, the automatic budget left; 0, or 12 when the contract bundle drifted |
| `kdx policy check [--files N] [--notes N] ... [NAME=VALUE ...] [--json]` | does an intended scope fit? 0 within scope, 30 exceeded (a route to Review, naming the limit, the limit, and the attempt), 20 an unregistered limit name |
| `kdx access list [--json]` | the registered collections, their authority modes, intents, and protections |
| `kdx access check INTENT PATH [--tag T] [--actor automation|human] [--json]` | one answer for one intent: 0 allowed, 30 held by a protection, 20 refused, unregistered, or ambiguous |
| `kdx access explain INTENT PATH [--tag T] [--actor ...] [--json]` | the rule that answered, and the plain statement that it grants nothing (0) |
| `kdx human render [CASE_ID] [--surface WHO] [--json]` | project review state into editable notes: 0 rendered or already current, 10 nothing open, 41 another surface holds the case, 20 unknown case |
| `kdx human show CASE_ID [--json]` | how the note stands against the case: 0 current, 10 absent, 40 stale, 20 tampered or unreadable; zero writes |
| `kdx human edit CASE_ID [--surface WHO] [--actor NAME] [--action A] [--json]` | capture the allowlisted fields structurally and record one typed decision through the canonical path: 0 recorded, 10 no changes, 40 stale, 41 locked, 20 tampered, unallowed field, or closed case |
| `kdx human lanes [--json]` | the open cases grouped into the derived lanes with counts and any contract breach (0, or 10 when nothing is open) |
| `kdx human locks [--json]`, `kdx human lock CASE_ID --surface WHO`, `kdx human unlock CASE_ID --surface WHO` | who holds which case, and which locks the case moved under: 0, 41 conflict, 20 unknown hold |
| `kdx layout check [--json]` | look at the vault as one plain folder and report, writing nothing: 0 intact, 11 findings, 12 two folders claim one role, 20 a foreign marker |
| `kdx layout repair --preview [--json]`, `kdx layout repair --apply PLAN_ID [--actor NAME] [--json]` | name the repair actions and their plan id, then run exactly those actions: 0 previewed or repaired, 10 nothing to repair, 20 refused, 40 the plan id no longer matches |
| `kdx layout repairs [--json]` | read the durable repair records (0, or 10 when none exist) |
| `kdx layout notes [--json]` | the knowledge tree from the notes themselves: paths, hashes, creation roots, and the user's topic folders (0, or 10 when empty) |
| `kdx layout reorganize --from PATH --target PATH [--actor NAME] [--json]` | queue one reviewed move of a knowledge note: 31 queued, 10 nothing changes, 20 a path rule refuses |
| `kdx trust report [--json]` | every knowledge note's tier, whether it still matches its bytes, and its four provenance legs; writes nothing: 0, 10 no notes, 20 an unreadable trust contract |
| `kdx trust attest [--path PATH ...] [--all] [--tier TIER] [--actor NAME] [--actor-kind KIND] [--apply PLAN_ID] [--json]` | preview an attestation over exact body hashes, then bind exactly that plan id: 0, 10 nothing named, 20 a machine asking for Gold or a malformed block, 40 a note moved after the preview |
| `kdx trust change --path PATH --tier TIER [--actor NAME] [--actor-kind KIND] [--json]` | raise or lower one note's tier through the transaction spine: 0, 10 already at that tier, 20 the ceiling or a malformed block |
| `kdx trust check [--json]` | re-open Review for every note whose tier no longer matches its bytes: 0 clean, 10 no notes, 31 drift queued, 20 an attestation record that breaks its schema |
| `kdx import preview --from PATH [--collection NAME] [--json]` | classify a corpus against the durable source records without writing a byte: 0 previewed with a plan id, 10 nothing importable, 31 oversized, 20 a missing path or one of the vault’s own layers |
| `kdx import apply PLAN_ID [--actor NAME] [--json]` | capture exactly the corpus that preview named and record it durably: 0 applied, 10 already registered by identity, 31 a collision or an oversized corpus queued, 20 no such plan, 40 a file changed after the preview |
| `kdx import list [--json]` | read the durable import ledger: plan id, collection, files, and sources per import (0, or 10 when nothing was imported) |
| `kdx triage plan [--cluster ID] [--lane LANE] [--kind TYPE] [--limit N] [--json]` | cluster the open cases by type, lane and folder, rank them by declared risk, and name the batch plan id: 0 planned, 10 nothing open or no such cluster, 20 an unreadable triage contract |
| `kdx triage apply PLAN_ID --action ACTION [--actor NAME] [--note TEXT] [--json]` | decide and apply every case in that batch on the exact revision the plan captured: 0 all landed, 10 this plan is already in the ledger, 31 partly landed, 20 an illegal action or no such plan, 40 the plan no longer matches the open cases |
| `kdx triage queue [--json]` | the bounded queue of cases that must be read one at a time, with why (0, 10, 31) |
| `kdx triage batches [--json]` | read the durable batch ledger: plan id, action, actor, and every decision and receipt per batch (0, or 10 when none exist) |
| `kdx machine review --from FILE [--json]` | carry a decision model’s verdict (accept / hold / reject, with model identity, confidence, and rationale) through the ordinary decision and transaction spine: 0 carried, 10 the reviewer is off or this verdict was already recorded, 20 a broken payload or a human-only case type, 31 held, disagreed, or over the model budget, 40 the case moved after the model read it |
| `kdx machine verdicts [--json]` | read the durable verdict ledger: model, verdict, confidence, rationale, and the decision, receipt, and tier each one produced (0, 10) |
| `kdx machine posture [--json]` | state plainly whether the reviewer is on, its ceiling, what it has done, and how many verdicts one run may still take (0) |
| `kdx corpus refresh --from FOLDER [--corpus NAME] [--adapter TYPE] [--json]` | classify a corpus into a declared documentation type, run its adapter, validate the output fail-closed, and show a classified diff: 0 planned with a plan id, 10 nothing real changed, 31 unclassifiable, ambiguous, mangled, or oversized, 20 an adapter that drifts from its declaration |
| `kdx corpus apply PLAN_ID [--actor NAME] [--json]` | capture exactly what that preview named, superseding the old captures by identity and recording the adapter and version: 0 applied, 10 this plan is already in the ledger, 20 no such plan, 40 the corpus moved after the preview |
| `kdx corpus list [--json]` | read the durable corpus registrations: type, adapter, version, the signals that classified it, and the source id per file (0, or 10 when none are registered) |
| `kdx corpus adapters [--json]` | read the declared documentation types and check that each implementation still matches its pinned declaration (0, or 10 when none are declared) |
| `kdx research status [--json]` | the research posture: packages on record, their states, claim counts, and the pinned bounds (0, 10 when none, 20 a record that breaks its schema) |
| `kdx research packages [--json]` | the durable package ledger with the generating model recorded as provenance (0, 10 none, 20 a broken record) |
| `kdx research intake --file FILE [--actor NAME] [--json]` | verify one research package against captured originals and record it as context: every anchor must appear verbatim in the source it cites, and the report body is captured with authorship origin `ai`: 0 recorded, 10 already on record, 20 no sources, an unregistered source, an unverified anchor, or a bound exceeded — nothing is written |
| `kdx research claims PACKAGE_ID [--json]` | each claim with whether its anchors verify; an unsupported claim is named (0, 10 no claims, 20 no such package) |
| `kdx research verify PACKAGE_ID [--json]` | re-check every anchor against the captures as they stand now: 0 verified, 40 a source changed and an anchor no longer verifies (the package is marked stale, nothing else changes), 20 no such package or an unregistered source |
| `kdx garden status [--json]` | the garden posture: plans on record with their states, operation and finding counts, and the pinned bounds (0, 10 when nothing needs gardening, 20 a plan that breaks its schema) |
| `kdx garden plan [--source-note PATH --target-note PATH --source SRC --why TEXT] [--json]` | compute the delta the knowledge layer shows, or take one explicit operation, and record a plan bound to the knowledge fingerprint: 31 planned, 10 nothing to garden, 20 an operation with no source or reason, a target outside the knowledge layer, or a bound exceeded |
| `kdx garden propose PLAN_ID [--json]` | open one Review case per operation, each independently decidable (31 queued, 10 already proposed, 20 no such plan) |
| `kdx garden children PLAN_ID [--json]` | each operation with its child case’s state and decision count (31 while a child is open, 0 when they are all decided, 20 no such plan or a broken record) |
| `kdx garden apply PLAN_ID [--actor NAME] [--json]` | apply each decided child through the transaction spine, each with its own transaction and receipt: 0 applied or partial, 31 a child with no decision, 40 the knowledge layer moved since the plan was computed, 10 a replay, 20 no such plan |
| `kdx garden lineage [--json]` | what the knowledge layer declares as lineage and which declarations do not resolve (0, 10 when nothing is declared) |
| `kdx interchange status [--json]` | the export posture: exports on record with their kinds and states, and the pinned bounds (0, 10 when nothing has been exported, 20 a record that breaks its schema) |
| `kdx interchange knowledge --dest PATH [--plan-id ID] [--json]` | preview the knowledge interchange bundle, or write it when the exact plan id from that preview is presented: 31 previewed with nothing written, 0 written outside the vault and recorded, 10 a replay, 40 the knowledge layer moved since the preview, 20 no destination, a destination inside the vault, an unknown plan id, or a bound exceeded |
| `kdx interchange provenance --dest PATH [--plan-id ID] [--json]` | the same ladder for the provenance export: per note the tier and whether its bytes still earn it, authorship origin, the verification events, and the ledger references — stated separately, never inferred (0, 10, 31, 40, 20) |
| `kdx interchange support [--dest PATH] [--json]` | the redacted support document: tier counts, case kinds and states, transaction and receipt tallies, reason-code tallies, and the contract bundle fingerprint — no note body, no vault path, no secret (0, 10 a replay) |
| `kdx interchange exports [--json]` | read the durable export ledger: kind, destination, state, and counts (0, 10 when nothing is on record, 20 a broken record) |
| `kdx automation status [--json]` | the automation posture: schedules by state, runs today, what is due now, and the pinned bounds (0, 10 when nothing is declared, 20 a record that breaks its schema) |
| `kdx automation schedules [--json]` | read the durable schedule ledger: cadence, task, ladder, bound, state (0, 10, 20) |
| `kdx automation declare --schedule NAME --cadence KIND [--interval SECONDS] [--task TASK] [--max-runs N] [--stop-on CODE] [--json]` | declare one schedule: 0 declared, 10 the identical shape again, 20 a bad name, an unknown cadence, an interval cadence without an interval, an undeclared task, an unpublished stop band, or an active name held by a different shape |
| `kdx automation retire --schedule NAME [--json]` | retire a schedule: 0 retired with the record kept on disk, 10 already retired, 20 unknown |
| `kdx automation due [--verdict V] [--json]` | which schedules are due now and the ladder a host should run: 0 due, 10 nothing due, 31 the preflight verdict is blocked so nothing starts, 20 a broken record |
| `kdx automation report --schedule NAME --run-id ID --exit-code CODE [--verdict V] [--changed] [--reason CODE] [--json]` | record one run the host reports: 0 recorded, 10 the same run id again, 31 the daily bound exceeded so the schedule paused, 20 unknown schedule, paused schedule, unpublished band, or a missing run id |
| `kdx automation next --exit-code CODE [--json]` | the next action and commands a host should take for a published exit band (0, 20 an unpublished band or a trigger table that names one) |
| `kdx automation ticks [--json]` | read the recorded runs, newest first: source, band, verdict, and whether the knowledge base changed (0, 10, 20) |
| `kdx learn status [--json]` | the learning posture: guidance in force, candidates on record, stale fixtures, and the pinned minimum evidence and guidance bound (0, 10 when nothing is in force, 20 a record that breaks its schema) |
| `kdx learn guidance [--json]` | the guidance in force in the editorial contract, each entry citing the change that wrote it (0, 10 none) |
| `kdx learn propose --text TEXT --decision DECISION_ID [--decision ...] [--actor NAME] [--json]` | turn reviewed decisions into one candidate change: the fixtures are hash-verified, the minimum evidence must be met, widening text is refused, and the candidate opens one `learning_change` Review case: 31 queued, 10 insufficient evidence or already proposed, 20 refused |
| `kdx learn changes [--json]` | the durable change ledger with its fixtures and states (0, 10 none, 20 a broken record) |
| `kdx learn activate CHANGE_ID [--plan PLAN_ID] [--confirmed] [--actor NAME] [--json]` | the guarded activation: with no plan id it runs a zero-write preview and prints the plan id bound to the live editorial hash (31); with the exact plan id and `--confirmed` it writes one guidance entry and applies the case (0); a second activation is a replay (10); a fixture or editorial drift makes it stale (40); no approve on the case, or no confirmation, is refused (20) |
| `kdx learn reject CHANGE_ID [--actor NAME] [--json]` | reject a candidate on its own Review case through the ordinary decision path (0, 10 already rejected, 20 the decision was refused) |
| `kdx learn undo CHANGE_ID [--actor NAME] [--json]` | compensation: restore the recorded previous editorial bytes, only while the live bytes still match the recorded after-hash (0 restored, 10 not activated, 41 a human edited the contract since, 20 refused) |
| `kdx memory readiness [--json]` | an honest, sanitized declaration: the provider name, that the kit holds no credential, how many memory calls this process actually made, and the published bound (0, 10 when no provider is declared) |
| `kdx memory recall --file FILE [--invoker NAME] [--json]` | record what the host recalled: each item is classified `used`, `ignored`, or `blocked` (an item that asks for authority is blocked and confers nothing), the excess over the bound is dropped and named: 0 recorded, 10 the provider returned nothing, 20 recall before the deterministic scan |
| `kdx memory episodes [--json]` | every recalled item with its disposition, why, and the recall it came from (0, 10 when none, 20 a record that breaks its schema) |
| `kdx memory ack --episode EPISODE_ID [--action ACTION] [--actor NAME] [--json]` | acknowledge what the host did about one episode; the recall record is never rewritten or deleted: 0 recorded, 0 already recorded (a replay), 20 no recall names that episode |
| `kdx memory import --file FILE [--actor NAME] [--json]` | bring exported memory back in as captured material under `raw/memory/`, registered by source identity with origin `external`: 0 imported, 10 those bytes are already captured, 20 an envelope that breaks its schema |
| `kdx language status [--json]` | the canonical language, the allowed set, the glossary, the renderings and their state, the recorded migrations, and foreign sources (0, 10 when the layer holds nothing, 20 a canonical language the contract does not allow) |
| `kdx language sources [--json]` | captured sources whose language differs from canonical, each with how it routes to synthesis: `direct` or `translate` (0, 10 when none) |
| `kdx language projections [--json]` | the derived renderings with the model that produced each and whether it is `current`, `stale`, `superseded` or `retired` (0, 10 when none, 20 a record that breaks its schema) |
| `kdx language translate --path PATH --into LANG (--text TEXT or --text-file FILE) --model NAME --model-version VERSION [--invoker NAME] [--actor NAME] [--json]` | render one note into another language and record the model: 0 rendered, 10 those bytes are already rendered in that language, 20 no model, a malformed model, an unknown language, no such note, or a glossary term the rendering dropped |
| `kdx language glossary [list|add|remove] [--term TERM] [--lang LANG=TERM] [--actor NAME] [--json]` | keep terminology consistent: list the entries, fix a term (repeat `--lang` per language), or release one (0, 10 nothing to release, 20 a malformed or duplicate entry) |
| `kdx language switch --to LANG [--actor NAME] [--json]` | preview a canonical-language migration and open its Review case, writing no knowledge: 31 queued, 10 already canonical, 20 an unknown language or more notes than one plan may carry |
| `kdx language switch-apply PLAN_ID [--actor NAME] [--json]` | record the migration that plan named and mark what it supersedes: 0 applied, 10 already recorded, 31 no decision yet, 20 no such plan, 40 the notes moved or the configuration diverged after the preview |
| `kdx retire queue --path PATH [--reason TEXT] [--actor NAME] [--json]` | queue one retirement as an ordinary Review case naming the note, its tier, its backlinks, and its retention class: 31 queued, 20 not a live note or a missing reason, 31 over the published bound |
| `kdx retire apply PLAN_ID [--actor NAME] [--json]` | move the note that plan named, through the transaction spine, once a human decided the case: 0 retired, 10 already in the ledger, 31 no decision yet, 20 no such plan, 40 the note moved after the preview |
| `kdx retire restore --path PATH [--actor NAME] [--json]` | compensate one retirement: the exact bytes back at the exact path, tier and attestation intact: 0 restored, 10 not retired, 41 the path is occupied, 42 the payload was purged, 20 a record that breaks its schema |
| `kdx retire purge [--plan PLAN_ID] [--apply] [--confirm-destructive] [--actor NAME] [--json]` | preview the deletion of retired payloads, then delete exactly that plan: 0 planned or purged, 10 nothing retired, 20 deletion not confirmed, 40 the plan no longer matches |
| `kdx retire list [--json]` | read the durable tombstone ledger: path, tombstone, tier, case, transaction, receipt, and state (0, 10 when none exist, 20 a record that breaks its schema) |
| `kdx layout upgrade [--preview] [--apply PLAN_ID] [--actor NAME] [--json]` | preview the declared version edge and its plan id, then run exactly that plan: 0, 10 already current, 20 no declared edge or too large a plan, 31 collisions left in Review, 40 stale plan id |
| `kdx layout rollback [--upgrade ID] [--apply PLAN_ID] [--actor NAME] [--json]` | preview and apply the hash-checked undo of one upgrade: 0, 10 nothing to roll back, 20 an unreadable record, 41 a file moved since the upgrade wrote it |

| `kdx contracts check` | the chassis hashes the declared files and exits 3 on drift |
| `kdx config check` / `kdx doctor` / `kdx modules list` | chassis gates over this project |
| `kdx run --once` | boot, one lifecycle tick, clean stop |

## Published exit bands

Hosts automate against these; the chassis passes 4–125 through unchanged and owns 0–3,
130, and 143. The bands are declared in `contracts/exit_bands.json`, mirrored by the
`ExitBand` enum, and pinned by tests.

| band | name | meaning |
| --- | --- | --- |
| 0 | `DONE` | the operation completed; durable work is receipted |
| 10 | `NO_WORK` | nothing changed: zero model calls, zero memory calls, no state written |
| 11 | `WORK_REQUIRED` | a bounded work contract was frozen and issued |
| 12 | `BLOCKED` | interrupted transaction, contract drift, or stale human input |
| 20 | `VALIDATION_FAILED` | fatal validation failure; the knowledge base is unchanged |
| 21 | `CONTRACT_DRIFT` | a pinned contract file changed without re-pinning |
| 30 | `HELD` | valid but gated: routed to Review — the dominant outcome, not an error |
| 31 | `QUEUED` | a review case awaits a human decision: a terminal success for an agent turn |
| 40 | `STALE` | the decision did not name the current revision; nothing was touched |
| 41 | `CONFLICT` | recovery refused to overwrite post-crash human edits |
| 42 | `UNDO_REFUSED` | result hashes no longer match; newer content is preserved |
| 50 | `ENVIRONMENT` | the environment or the ledger is invalid; no domain work attempted |

## Method

Spec → tests → code → verify → commit, one capability at a time.

```bash
uv sync --extra dev      # resolves the chassis from GitHub as pinned in uv.lock
uv run make check     # ruff, mypy --strict, pytest
uv run make verify    # + kdx config check, kdx contracts check, kdx doctor, kdx run --once
uv run make pin       # re-pin the contract bundle after editing contracts/
```

`specs/` holds the numbered contract for each capability: inputs and outputs, state
transitions, the reason codes it can emit with severities, its exit band, its invariants,
and its acceptance scenarios. `contracts/` holds the machine-readable bundle the running
system verifies against itself; editing a file there without `make pin` blocks work.

## Status

| milestone | state |
| --- | --- |
| M0 bootstrap: identity, discovery, contract bundle, reason registry, layer contract, exit bands | done |
| M1 source identity, vault scan, deterministic preflight verdict | done |
| M2 work contract, semantic/typed proposal intake, schema validation | done |
| M3 review cases, decisions on an exact revision, deduped holds | done |
| M4 phase-checkpointed transactions, receipts, recovery, compensating undo | done |
| M5 derived projections, the activity log, the knowledge lint, and the model-free completion sweep | done |
| M6 published policy limits and retention, contract-bundle self-verification, intent-scoped access | done |
| M7 the human-input contract: guarded notes, allowlisted fields, surface locking, lanes | done |
| M8 layout check and repair behind a plan id, the user-shaped knowledge hierarchy, a move as a reviewed mutation | done |
| M9 trust tiers end to end: hash-bound Bronze/Silver/Gold, receipted promotion and demotion, corpus attestation to Gold, drift re-opened as Review | done |
| M10a import at scale: identity reconciliation, drift supersession, plan-id consent, held collisions and oversized corpora | done |
| M10b triage and batch decisions: declared risk, bounded batches, plan-id consent, cases that need individual attention kept out of the batch | done |
| M10c the machine reviewer: typed verdicts, the Silver ceiling, model identity as provenance, human precedence, and a durable verdict ledger | done |
| M10d corpus refresh: declared versioned adapters, deterministic classification held rather than guessed, fail-closed validation of adapter output, and a classified content-versus-formatting diff behind a plan id | done |
| M10e note retirement: tombstones and declared retention, derived views that follow the move, undo through compensation with trust following the note, and hard deletion gated as an explicit destructive act | done |
| M11a the dormant language layer: canonical-language posture, derived translations with the model recorded, a glossary that keeps terms consistent, and a language switch as a reviewed migration — zero work while dormant | done |
| M11b the dormant memory boundary: advice only, honest readiness, bounded recall recorded item by item, retention acknowledgements that never delete, and exported memory re-entering as captured material through ordinary Review | done |
| M11c the dormant learning loop: guidance rebuilt only from immutable reviewed decisions behind hash-verified replay fixtures, a Review case of its own, and a distinct guarded activation that never widens authority | done |
| M11d the dormant research intake: a generated report is context, never proof; anchors verify verbatim against captured originals, the package fails closed without them, and the report body is captured material that goes through ordinary Review | done |
| M11e the dormant gardening and zettelkasten posture: explicit delta-driven batches that enter Review as independently decidable children, declared lineage, mandatory sources, and protected human synthesis | done |
| M12a the dormant interchange layer: export-only knowledge and provenance bundles outside the vault behind a zero-write preview and its exact plan id, plus a support document redacted by construction | done |
| M12b the dormant automation layer: declared schedules, an exit-band trigger table, durable run evidence, and chassis-clock tasks that run only the deterministic spine | done |
| Definition-of-Done sweep: the whole-contract audit against the acceptance scenarios, in `VERIFICATION.md` | done |
| Retrieval for agents: lexical search with optional embeddings and reranking, context packs, maps, the agent notebook (specs 0037, 0042, 0043) | done |
| Official documentation as corpora: import, refresh, attestation, search first (specs 0027, 0037) | done |
| Bundles, Obsidian compatibility, a persistent index cache, the browser window (specs 0038 to 0041, 0045) | done |
| Agents over MCP with viewer/contributor roles, and who writes proposals: agents or the model-free robot (specs 0046, 0047) | done |
| The system as a whole: 34 modules, 64 pinned contract files, 544 reason codes, 1005 tests, 48 specs (numbers: `make stats`) | done |

The architecture is described above and, capability by capability, in `specs/`;
`VERIFICATION.md` maps every acceptance scenario to its tests.

## Official documentation: keep it current and find it first

Documentation a human declares official is mirrored into `wiki/corpora/<name>/` as gold
(`kdx corpus apply PLAN --official --actor NAME --actor-kind human`), read-only for machines, and
it **ranks first** in `kdx kb find` (and `--docs` / `--corpus NAME` search only it; `kdx kb docs`
lists what is held, its adapter version, how many notes are gold and how many are stale).

The kit makes no network call, so the operator declares a command that produces the current files
(for example your own script that downloads a site and converts it to Markdown) in
`kdx.local.yml`:

```yaml
modules:
  corpus:
    sources:
      chassis-docs:
        check:  ["python", "tools/docs_fetch.py", "--manifest", "docs.json", "--check"]
        fetch:  ["python", "tools/docs_fetch.py", "--manifest", "docs.json", "--out", "{dest}"]
        commit: ["python", "tools/docs_fetch.py", "--manifest", "docs.json", "--commit"]
```

`kdx corpus sync chassis-docs --apply` (or `--all`) asks `check` first (cheap: ETag, Last-Modified,
length; exit 10 means upstream is unchanged and nothing is downloaded), runs `fetch` into a
staging folder under `var/`, and puts the result through the ordinary refresh: classification, the
declared adapter, validation, and a classified diff. Only files whose content changed are captured
(superseding the old capture); unchanged and formatting-only files are left alone, and a content
change re-opens Review for the notes that cite it. Syncing never attests: an official corpus whose
sources moved reads **stale** until a human applies the plan with `--official` again, so gold never
describes bytes nobody saw. `tools/docs_fetch.py` is a working stdlib fetcher (manifest of pages,
HTML to Markdown without timestamps, state remembered only after the corpus took the version); a
script of your own works the same way. Run `kdx corpus sync --all --apply` from cron, a service
or the automation layer.

## For agents: the knowledge base API (`kdx kb`, `/api/v1/kb/*`)

Agents never need a model or an index server to move around the vault. Reading is deterministic,
writes nothing, and goes through the access policy. An agent writes in two lanes: its own
notebook (kept, never reviewed) and a drop-box (handed to Review).

```bash
kdx kb map                                  # folders, titles, one-line summaries: read this first
kdx kb find "retention policy" --limit 5    # ranked, accent-insensitive, quotable snippets
kdx kb read wiki/topics/policy.md --section "Retention"   # one section, with tier, hash, outline
kdx kb related wiki/topics/policy.md        # links, backlinks, shared tags
kdx kb docs                                 # the official documentation held
kdx kb health                               # what needs a person, and the command that starts the fix
kdx kb map --under wiki/corpora/hermes-agent   # a big map shrinks to folders; zoom with --under
kdx kb find "retention" --docs               # search only the official documentation
kdx kb context "retention" --tokens 1200   # best sections inside a token budget, each citable
kdx kb guide                                # the base explains itself in plain words
kdx kb submit --agent scout-1 --title "Finding" --file notes.md   # -> raw/agents/scout-1/, then the gate
kdx kb note --agent scout-1 --title "Restart trick" --body "..."  # -> raw/notebook/scout-1/, no Review
kdx kb promote raw/notebook/scout-1/restart-trick-0123456789.md --agent scout-1   # notebook -> drop-box
kdx kb find "restart" --notebook only        # the notebooks alone (auto: fallback, off: never)
kdx kb retire raw/notebook/scout-1/restart-trick-0123456789.md --agent scout-1 --reason "wrong"  # kept as a tombstone
kdx kb note --agent scout-1 --title "Restart trick" --body "..." --supersedes raw/notebook/scout-1/restart-trick-0123456789.md  # the old one is retired
```

**The notebook (spec 0042).** `kb note` keeps an agent's working note under
`raw/notebook/<agent>/` and registers it with origin `ai` in the same call, so the gate stays
`no_work` and nobody is asked to decide. `kb find` searches the wiki first (official docs, then
gold, then silver); only when that returns fewer than `notebook_fallback_below` results does it
append notebook hits, each marked `lane: notebook`, `tier: bronze`, `origin: ai`. The notebook is
append-only: an edited or deleted note is drift, and the gate reports it as work. When a note
proves right, `kb promote` hands it in as an ordinary submission with `promoted_from`, and from
there a person (or the machine reviewer, at most silver) decides.

**One living note per topic.** A notebook fills up fast when every step, correction and add-on
becomes its own note, and search then returns old states next to new ones. Keep one note per
topic that says what holds now: find the topic first, rewrite the note that covers it and write
it again with `--supersedes PATH`, retire the notes merged into it, and refer to other notes by
title, because a note's path changes with every replacement. `kdx kb guide` says the same to
every agent.

Over HTTP the same functions answer a **viewer** token: `GET /api/v1/kb/find?q=...`,
`/read?path=&section=`, `/map`, `/related?path=`, `/context?q=&tokens=`, `/guide` (header `X-Kdx-Token`). `POST /api/v1/kb/submit`
(and `POST /api/v1/kb/note`, `/api/v1/kb/promote`) needs the `contributor` role (or stronger); submit only leaves a note
under `raw/agents/<agent>/` for the gate to pick up (an unregistered raw file is work); it cannot decide, apply or touch `wiki/`. Create a read-only agent token with
`kdx users add NAME --role viewer`, and a drop-box token (read plus submit, no commands) with
`kdx users add NAME --role contributor`.

Search is BM25 over title, headings, tags, path and body (accents folded, words longer than five
letters also match on a five-letter stem, question words such as "how" or "ako" are ignored when
the query has other words). For a larger base, set `modules.retrieval.embedder_command` (a local
command that reads `{"model","texts"}` and prints `{"vectors"}`) in `kdx.local.yml`, and
`kdx kb find --semantic` fuses cosine ranking with the lexical one; without it nothing changes.
The contract is `contracts/retrieval.json`, the rules are `specs/0037_retrieval.md`.

## Moving the vault, adding to it, and knowing when something is wrong

**Moving it.** The vault is a folder: `raw/`, `review/`, `wiki/` and `data/` (the ledger,
receipts, cases and attestations). Copy that folder to another machine (Windows to Linux, a
server, a USB stick) and it works as it is. Nothing in it depends on the drive letter or the
path it sat at: records name files by vault-relative, forward-slash paths; a corpus is
identified by its name, not by where its source folder was; and the system writes LF-only text,
so a copy keeps every hash, and every document stays Gold. `var/` is disposable (logs, locks,
staging) and `data/projections/` and `data/activity/` are derived (`kdx index rebuild`), so
you may leave all three behind. There is no index file or database to carry: search builds its
index from the notes in memory, and the first query of a process pays for that (a few seconds
at several thousand notes), later queries on a running daemon do not. Only two things are
machine-specific: the control-plane token (`kdx.local.yml`) and a corpus's `source_root`, which
is recorded for information and replaced by the next refresh.

**Adding to it.** Nothing is re-done. A new or changed file under `raw/` is picked up by the
gate (`kdx preflight`, exit `11`); an unchanged vault does nothing and writes nothing. For
official documentation, `kdx corpus refresh SOURCE --corpus NAME` compares every file with what
is held and plans only the new, changed and removed ones; unchanged pages are not captured
again. Search sees a note the moment its file is there.

**When something is wrong.** The system never repairs documents by itself and never hides a
problem; it holds the case for a person. `kdx kb health` (or `GET /api/v1/kb/health`) is the one
place to ask: it lists documentation that changed upstream and is not yet vouched for, broken
links, unreadable or empty notes, sources edited after capture, damaged records and decisions
waiting in Review, each with where it is and the command that starts the fix. It exits `0`
when nothing waits and `30` when something does, so a host scheduler can alert on it.
`kdx doctor` reports parts of this from the chassis side, and an import or refresh that
cannot be accepted is held with a named reason (`CORPUS_LINK_BROKEN`, `CORPUS_CONTENT_LOST`,
...) instead of being half-applied.

## Carrying parts of a vault: `kdx bundle`

Copying the whole folder works, but to move only some of it (one documentation corpus, a folder
of notes, an agent's findings) you should not have to know which files and which durable records
belong together. `kdx bundle` does that, and you choose both what goes in and what comes out.

```bash
kdx bundle list                                   # what can be packed: corpus:NAME, path:wiki/FOLDER ...
kdx bundle pack ../carry.zip --item corpus:opnsense corpus:hermes-agent path:wiki/topics
kdx bundle contents ../carry.zip --verify         # what is inside; every hash checked

# on the other machine, in its vault:
kdx bundle unpack carry.zip                       # the plan: new / already here / clash, and a plan id
kdx bundle unpack carry.zip --only corpus:opnsense --apply PLAN_ID --actor alex --actor-kind human
```

A bundle holds the files byte for byte and the durable records they rest on (source records,
the corpus registration, the attestations that name the notes, their receipts), so documentation
arrives Gold only because its attestation arrived with it and still matches the bytes. Unpacking
is a plan first; the apply needs that plan id and a named human, checks every hash and every
record's schema before it writes a byte, and only ever adds: a file that exists with other
content is a clash and holds the whole apply (`--skip-clashes` adds just the rest), nothing is
overwritten or deleted, and re-running it changes nothing. The same selection always packs to the
same bytes. A bundle is trusted as far as its origin; the hashes guard against damage, not
against a forger. Foreign knowledge that is not yours still goes through capture and Review.
**Your whole vault** is just a folder: copy `raw/ review/ wiki/ data/` (a zip, `rsync`, a USB
stick) and it works as it is, which is the simplest backup and keeps every review case too.
`kdx bundle pack OUT.zip --everything` is the selective cousin: every note, document and
folder with the records they rest on, but not the open review cases or the journal.

**Sharing with someone else** is a different bundle, because your judgement is not theirs:

```bash
kdx bundle list                                    # also tag:NAME for each tag/category, root:wiki
kdx bundle pack ../for-ana.zip --share --author alex --item tag:network path:wiki/topics
# Ana, in her vault:
kdx bundle unpack for-ana.zip                      # plan; the notes would go to raw/shared/alex/ for Review
kdx bundle unpack for-ana.zip --trust silver --apply PLAN_ID --actor ana --actor-kind human
```

A share carries notes only, with their trust block taken out and none of your sources,
attestations or receipts, so no tier and no judgement leaves with it. The receiver decides what
the notes are to them: `review` (the default) copies them to `raw/shared/<author>/` as new
material for the ordinary gate and Review; `bronze` keeps them in `wiki/shared/<author>/` marked
not yet reviewed; `silver` keeps them there as trusted by the named human who unpacks (each note
written through the transaction spine with a receipt, origin `external`). Gold is never an
option: only an attestation made in the receiver's own vault makes Gold. `tag:NAME` picks every
note whose tags, category, categories, keywords or aliases name it.
Rules and codes: `specs/0038_bundle.md`.

## Platforms and running as a server

assay-wiki runs unchanged on Windows, Linux and macOS (Python 3.11+, stdlib plus the chassis).
Everything platform-specific lives in the chassis: atomic LF-only writes (`korodexios_core.fsio`),
safe record ids that are also valid on Windows (`paths.id_path`), OS-level advisory locks that a
crashed process releases at once, and path handling through `pathlib` only. CI runs on all three.

```bash
uv sync --extra dev
uv run kdx run                 # the daemon: scheduler, control plane on 127.0.0.1, instance lock
uv run kdx service install     # start at logon/boot: Task Scheduler, systemd user unit, or launchd
uv run kdx service status
```

For an unattended server set `core.ipc.host`/`port` in `kdx.local.yml` (never in `kdx.yml`),
give every agent its own user and token (`kdx users add NAME --role contributor`), keep the vault on a local disk, and drive it from a host scheduler with
`kdx run --once` and the exit bands (`10` nothing to do, `11` work required, `12` blocked,
`30`/`31` waiting on a human). Review decisions stay with a person on every platform.

## The console in the browser: `kdx gui`

```bash
uv run kdx gui                 # opens /assay/ on the running daemon (starts one if none runs)
uv run kdx gui --no-browser    # prints the URL instead; the token is in the part after '#'
```

A thin client over the control plane (spec 0041): notes, review, trust, register, sources and
settings. Every action is a `kdx` command and the console shows its envelope and the equivalent
command line. Review offers only the typed actions the contract allows, with the case's exact
revision and ETag. Settings (admin token) can switch optional modules and tighten policy limits in
`kdx.local.yml`, never widen them; a switch that would leave an enabled module without one it
depends on is refused, and a `kdx.local.yml` the console cannot read is never overwritten.

## Using it with Obsidian

Open **`wiki/`** (or one folder in it) as the vault, not the repository: `raw/` holds captured
sources that must not be edited and `data/` is the system's state. `wiki/corpora/` can hold
thousands of notes; add it to *Settings → Files & Links → Excluded files* (or open a subfolder) so
the graph stays readable and Obsidian stays fast.

- A note has one front matter. The system's tier label is the `assay:` key at the end of it; leave
  it alone. If you edit the body or another property, the tier reads as *stale* and comes back to
  you as a Review case, which is the intended behaviour. Notes labelled by an older version are
  folded with `kdx trust migrate` (preview) and `kdx trust migrate --apply`.
- `#tags` in the text and `aliases` in the properties are understood by search and by link
  resolution (`[[Alias]]` finds the note that declares it).
- Notes over 512 KB are too big for Obsidian. `kdx kb health` reports them with a ready plan, and
  `kdx layout split --scan` lists them. By default (`modules.layout.split_mode: manual`) nothing is
  changed until you confirm: `kdx layout split --path wiki/…/big.md --apply-plan ID --actor YOU`, or all at
  once with `kdx layout split --scan --apply --actor YOU`. Set `split_mode: auto` in `kdx.local.yml` and the
  system splits big notes nobody has vouched for by itself; Silver and Gold notes and official
  documents are never touched without you. Parts link to each other (previous, next, parent index).
- Files the system generates itself (caches, plans, catalog, index) are split automatically and stay
  well under 512 KB.

### MCP for agents (spec 0046)

The chassis MCP server is on (`POST /api/v1/mcp`, or `kdx mcp serve` over stdio). With a `contributor`
token an agent sees the `kb_*` read tools plus `kb_note`, `kb_promote`, `kb_retire` and `kb_submit` for its own
notebook, and nothing for review decisions, apply, undo or trust; a `viewer` token gets the reads only.

New agent: `kdx users add NAME --role contributor` (or `viewer`), save the token to
`~/.config/assay-wiki/NAME.token` (mode 0600), then give the client an HTTP entry whose `headersHelper` runs
`ASSAY_WIKI_TOKEN_FILE=~/.config/assay-wiki/NAME.token python -m assay_wiki.kb_client --headers`, so the entry
holds no secret. Never hand an agent `core.ipc.token`: that is the admin `owner`.

**Who turns a submission into a Review case** (spec 0047, `modules.proposal.proposer` in `kdx.yml`):
`agents` (default) — an agent runs `assign issue` and `propose --payload JSON`; `agents_then_robot` — what
no agent answered within `robot_wait_hours` (24) is filed verbatim by a model-free robot; `robot` — the robot
files agent submissions every 10 minutes. `kdx proposals proposer` shows what will happen,
`kdx proposals robot` lets the robot file the open work now. Either way a person decides in Review.

## Security

Report a vulnerability privately (the repository's Security tab, "Report a vulnerability"),
never in a public issue. `SECURITY.md` names what counts and how to run assay-wiki safely;
`CONTRIBUTING.md` says how a change is made.

## License

MIT, see `LICENSE`. The korodexios-core chassis it builds on is a separate project, also MIT.
