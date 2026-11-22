# Upstream proposals

**Status (2026-11-01):** proposals 8 (atomic writes), 10, 11, 12, 13 and 14 are implemented in the
chassis (`fsio`, `paths.id_path`, `jsonio`, `text`, `kernel.txn`, `kdx reset`, unreleased on `main`).
assay-wiki uses `fsio`, `id_path`, `jsonio` and the OS-level lock primitives from the core now;
its own transaction journal (13) stays because it carries assay-specific allowlists and codes.

**GUI (2026-11-01):** the console (`modules/gui`, spec 0041) needed no core change: `static_dirs`,
`ipc_routes` with a `role`, `/api/v1/rpc` and the catalog route already exist in 0.4.1. Optional,
not required: a stable, documented way for a module to read and write `kdx.local.yml` (today the gui
module reads `AppPaths.local_config_file` and merges YAML itself).

Capabilities assay-wiki needs that the korodexios-core chassis does not provide. Each one
was worked around locally, never by editing the core.

## 1. Module commands cannot declare `--yes`

**Problem.** The chassis CLI installs a global `--yes` on its parent parser. A module that
declares `--yes` on one of its own commands gets
`ArgumentError: argument --yes: conflicting option string: --yes`, and the registry logs
"module contributed no commands" — the module silently loses its whole command tree.

**Generic value.** Every destructive or confirmable module command needs a local
`--yes`; today each project must rediscover the collision and pick a different spelling.

**Proposed core API.** Reserve the global flags in `CliArgument.__post_init__` (or in
`CliSurface.add_command`) and raise a `CliError` naming the reserved set at declaration
time, or expose `CliArgument(global_passthrough=True)` so a module can reuse the chassis
flag instead of colliding with it.

**Local workaround.** assay-wiki declares only `--json` on its commands and relies on the
chassis' global `--yes` plus automatic non-TTY detection.

## 2. No published exit-band registry

**Problem.** The chassis passes a handler's return value through for 4–125, which is the
right primitive, but nothing in the core lets a project *declare* its bands: no registry,
no `kdx` command that lists them, and no check that a handler returns a declared one.

**Generic value.** Any project that wants hosts to automate against its verdicts needs the
same published contract, and `kdx doctor --json` could then carry it.

**Proposed core API.** `ChassisOptions.exit_bands: Sequence[ExitBand]` plus
`kdx exit-bands [--json]`, and a boot-time check that a handler's return code is either a
chassis code or a declared band.

**Local workaround.** `contracts/exit_bands.json` plus the `ExitBand` enum in
`assay_wiki/contract/exitbands.py`, kept identical by tests, and `assay_wiki.presentation.emit`
which renders the band and returns it.

## 3. Contract verification happens only on demand

**Problem.** `kdx contracts check` verifies the declared file set, but a normal
`kdx run` never re-verifies it. A project whose schema drifted keeps running against a
bundle it can no longer describe.

**Generic value.** "Drift blocks work before anything starts" is a chassis-level property,
not a per-project one.

**Proposed core API.** `core.contracts.verify_on_start: true` (default false), which makes
`Chassis.start()` call `contract_report()` and refuse the boot with exit 3 on drift, and
publishes the fingerprint on `/api/v1/status`.

**Local workaround.** the `selfcheck` module verifies the bundle in `init()`, reports it
through `diagnostics()`, and every durable command re-verifies before it writes.

## 4. No stdlib JSON-Schema validation in the core

**Problem.** Projects that pin JSON Schemas must validate against them. `jsonschema` is a
runtime dependency, and the chassis' stdlib-first rule makes that a paragraph to argue every
time.

**Generic value.** Contract validation is universal: config, IPC payloads, and project
schemas all need it.

**Proposed core API.** `korodexios_core.validate.validate_schema(payload, schema)` covering
the practical subset: `type`, `required`, `properties`, `additionalProperties`, `enum`,
`const`, `pattern`, `minLength`/`maxLength`, `minimum`/`maximum`, `items`,
`minItems`/`maxItems`, `oneOf`/`anyOf`, and `\$ref` into `\$defs`.

**Local workaround.** `assay_wiki/contract/validate.py` (arriving with the proposal intake
milestone) implements that subset with no dependency, and its tests pin the behaviour.

## 5. Host-driven automation ergonomics

**Problem.** The chassis scheduler is interval-based. assay-wiki's spine is host-driven:
the vault never runs commands by itself, and a host wants `kdx run --once` to *be* the
scheduled unit, with the verdict band as the answer.

**Generic value.** Any chassis project used from cron, CI, or a desktop scheduler wants a
one-shot run that reports a domain verdict rather than a lifecycle tick.

**Proposed core API.** `kdx run --once --task NAME` that runs one named scheduled task and
exits with its handler's band, and `context.schedule(..., one_shot=True)` for declarations
that exist to be triggered, not to tick.

**Local workaround.** the `automation` module (later milestone) registers a task and a
command that runs it on demand; `kdx run --once` stays the smoke test.

## 6. No declared API for calling another module's services

**Problem.** The Module Law says modules are decoupled, but a module that needs a service
owned by another module has to reach through `context.registry.get(name).module` — an
internal attribute — and a getter that takes the `CoreContext` cannot be called through
the generic `getattr`-and-call path without knowing its arity. assay-wiki had to write
`services.module_instance()` and a bespoke `contract_dir_of()` to do it safely.

**Generic Value.** Any battery of modules has shared vocabulary (a layout, a registry, a
report). Without a declared path, every project invents its own, and the chassis cannot
check that a dependency actually provides what its dependent calls.

**Proposed core API.** `context.services.get(module_name) -> Module` returning the
registered instance, plus an optional declared `provides: Sequence[str]` in
`kdx_module.toml` that the registry validates against `depends_on` at boot.

**Local workaround.** `assay_wiki/domain/services.py`: `module_instance()`,
`module_attribute()`, and typed accessors (`vault_layout`, `reason_registry`,
`bundle_report`, `contract_dir_of`, `source_records`, `scan_report`, `verdict_of`) that
duck-type across the chassis' synthetic import names and return `None` when a module is
absent.

## 7. An external module exists twice in `sys.modules`

**Problem.** Discovery imports a module under the synthetic package
`korodexios_ext_<parentdir>_<name>`. The moment project code — a test, a helper, another
package — imports the same file through its own package path, the source is executed a
second time: two module objects, two sets of module-level globals, and `isinstance` fails
across them. Patching a module-level function "in the module" silently patches the copy
the chassis is not running, and a handler imported from the canonical path closes over the
other copy's globals.

**Generic Value.** Every project that keeps its modules inside its own package (the normal
layout) hits this. It makes tests lie, makes monkeypatching unreliable, and pushes people
to compare by name instead of by type.

**Proposed core API.** `context.registry.module_namespace(name) -> ModuleType` returning the
module object discovery actually loaded, plus `ModuleRecord.import_path` recording the
canonical path so a project can import the same object instead of a second copy — or have
discovery import the canonical path directly when the module directory is inside an
importable package.

**Local workaround.** `assay_wiki/domain/services.py` resolves every cross-module call
through the registry (`module_instance()`) and duck-types instead of `isinstance`; tests
that patch module-level helpers patch
the namespace the chassis runs: `sys.modules["korodexios_ext_modules_<name>.module"]`.
via a `discovered()` helper.

### Refinement found while building the review layer (M3)

The duplication also splits every *service* the module calls. A test that patches a
chassis service (the bundle report, say) on the namespace it imported from the package
changes a copy the running instance never consults; and a command handler imported from
the package runs in a different global namespace than the module instance the chassis
registered. The workaround is a rule, not a trick: **command handlers never call chassis
services directly** — they ask the module instance (`module.queue_blocked()`), so one
namespace owns every side effect, and tests patch
the namespace the chassis runs: `sys.modules["korodexios_ext_modules_<name>.module"]`.
The proposed `context.registry.module_namespace(name)` accessor would turn that patch
point into a declared API instead of a naming convention.

## 8. No durable write primitive, and no "recover before anything writes" hook

**Problem.** The whole crash-recovery story rests on a journal that must survive dying
mid-write. The chassis hands modules plain paths and no write helper, so
`Path.write_text` can leave a truncated file on disk. assay-wiki could make truncation
*detectable* — every record is schema-validated on read and a broken one is named and
blocks work — but not *impossible*. There is also no lifecycle hook that guarantees a
recovery pass runs after every module is initialized and before anything writes: the
recovery module can only do it inside `init()`, ordered by `priority` alone.

**Generic Value.** Every module that keeps durable state — ledgers, journals, queues,
import manifests — needs the same guarantee, and today each project invents its own
tmp-file-plus-rename dance, usually without the `fsync` that makes a rename atomic in
practice. A boot phase that runs recovery before the first write is a chassis concern,
because the chassis owns the lifecycle.

**Proposed core API.** `korodexios_core.kernel.durable.atomic_write_bytes(path, data, *,
fsync=True)` (write `path.tmp`, fsync, `os.replace`, fsync the parent directory) and
`atomic_write_json(path, payload)`; plus a `Module.on_startup(context)` hook the chassis
calls in priority order after all modules initialize and before `start()` or
`run_once()` performs any module work.

**Local workaround.** `domain/transactions.py` and `domain/receipts.py` write with
`write_text` and treat an unreadable or schema-breaking record as a named failure
(`TXN_RECORD_INVALID`, `RECEIPT_RECORD_INVALID`) that refuses recovery instead of
guessing; `modules/recovery/module.py` runs its pass in `init()` and registers a preflight
blocker source (`txn-interrupted`), so no command that could write runs while a journal is
non-terminal.

## 9. Typed CLI arguments reject their own defaults

**Problem.** `CliArgument` declares `type` as a name (`"int"`, `"str"`, `"path"`,
`"flag"`) and forwards it to argparse. argparse applies that converter to *string*
defaults, so an optional typed flag declared with `default=""` aborts the whole parse
with `argument --files: invalid int value: ''` before any handler runs. The same class of
failure hits `action="append"` with `default=()`: argparse calls `.append` on the tuple.
Neither mismatch is reported where it is created — at registration — and both surface as a
usage error (exit 2) that looks like the user typed something wrong.

**Generic value.** Every module that offers an optional numeric or repeatable flag hits
this. A chassis that validates its own CLI surface can turn a runtime surprise into a
startup failure, which is the kind of thing a chassis is for.

**Proposed Core API.** Validate each `CliArgument` when the surface is collected: reject a
string default that the declared converter cannot parse, and reject a mutable-action default
that is not a list. Optionally normalise `default=None` for `action="append"` so handlers
never see a tuple they cannot extend.

**Local Workaround.** assay-wiki declares optional typed flags with `default=None` and
coerces at the handler boundary (`request.option(name, None) or ()`, `int(str(raw))` when
the value is non-empty). `tests/test_policy.py` and `tests/test_access.py` exercise the
real argparse path — including the empty-value case — so a regression in this area fails a
test instead of a live command.


## 10. Diagnostics carry no structured data

**Problem.** A diagnostic check is a name, a severity, and one human sentence. When a module
wants to report counts, bands, or a fingerprint — "layout findings: 2", "187 reason codes, 0
unreachable" — the numbers have to be baked into prose. A host reading `kdx doctor --json`
gets a string it must parse, and two projects describe the same posture in different words.

**Generic Value.** Diagnostics are the chassis's own health surface, consumed by CI, monitors,
and control planes. Structured fields would let any host compare, alert, and chart without
regex, and would let a project assert on its own diagnostics in tests instead of matching
message text. It also makes the severity contract enforceable: a check can carry the reason
codes it is standing on.

**Proposed Core API.**

```python
@dataclass(frozen=True)
class DiagnosticCheck:
    name: str
    message: str
    severity: DiagnosticSeverity
    hint: str = ""
    module: str = ""
    data: Mapping[str, str | int | bool] = field(default_factory=dict)   # new
    codes: tuple[str, ...] = ()                                          # new
```

```json
{"name": "layout", "severity": "warning", "message": "layout findings",
 "data": {"findings": 2, "layers_missing": 0, "markers_missing": 2},
 "codes": ["LAYOUT_MARKER_MISSING"]}
```

**Local Workaround.** Every assay-wiki command answers with a structured envelope on
`--json` — verdict, exit band, reason details, and a `data` object — and each module
implements `health()` returning the same facts as a mapping. The `DiagnosticCheck` message is
kept short and the numbers are repeated in it for the human reader. The cost is that the two
representations must be kept in step by hand, and `kdx doctor` itself stays prose.


## 11. Module diagnostics are collected while sibling modules are still uninitialized

**Problem.** The registry stores each module's diagnostic checks on its record
(`record.checks = collect_diagnostics(...)`) during the initialization pass, module by
module in priority order. A diagnostic that consults a *sibling* module therefore sees that
module before its `init()` has run: its caches are empty and it answers as if the vault were
empty. In assay-wiki, the `proposal` module's `proposal-held` check asked the `review`
module (higher priority number, so initialized later) whether a proposal's case was still
open. The review module returned no cases, so an already-applied proposal was reported as
waiting in Review — a wrong warning from a correct-looking check, and it only appeared in
`kdx doctor`, never in tests that call `diagnostics()` after a full `ensure_initialized()`.

**Generic Value.** Cross-module diagnostics are the natural way to answer "is this record
still waiting on something?". Every project with more than a couple of modules will write
them. A deterministic ordering rule — diagnostics may only read durable state, or the
chassis must collect them after every module has initialized — removes a whole class of
order-dependent false positives, and makes `kdx doctor` reproducible regardless of module
priority.

**Proposed Core API.**

- Collect diagnostics once, after the whole initialization pass completes (a single
  `collect_diagnostics` sweep over `ordered()` after the last `init()`), rather than
  per-module during the pass; and
- expose `registry.is_initialized(name)` (or pass a `ready: frozenset[str]` into
  `diagnostics()`) so a module can state plainly that a sibling is not up yet instead of
  silently reading an empty view.

**Local Workaround.** assay-wiki's `proposal` module no longer consults the review module in
its diagnostics. It reads the durable case records directly —
`load_cases(cases_dir_for(layout.root, layout.durable_dir), case_schema)` — which is the
authority anyway, is order-independent, and keeps the "no second store" rule intact. The
check now reports a held proposal only while its case is genuinely `open`, `decided` or
`stale`, and a test asserts that an applied reorganization move is never reported as waiting.


## 12. A module class with an unset `name` silently reads the wrong configuration subtree

**Problem.** `Module.name` defaults to `""`, and `Module.config` resolves through
`context.module_config(self.name)` → `config.child("modules." + self.name)`. When a module class
does not set the class attributes `name`, `description`, and `version` (relying only on its
`kdx_module.toml`), the child prefix becomes `"modules."`, which resolves to the **whole**
`modules` subtree. `config.get_bool("reviewer_enabled", False)` then looks for
`modules.reviewer_enabled` and silently returns the default, so an enabled subsystem behaves as
if it were off — with no error, no diagnostic, and no hint. The chassis validates the manifest
(`spec.validate()`) but never calls `Module.validate()` on the discovered instance, even though
that method exists precisely to catch a missing `name`.

**Generic Value.** Every project writes external modules, and the manifest already carries the
name, so copying it into the class body looks redundant and often is skipped. A silent
mis-scoped configuration view is one of the worst failure modes in a system whose whole contract
is "configuration is explicit and auditable". Catching it at discovery turns a confusing
runtime mystery into a startup error that names the module.

**Proposed Core API.**

- During discovery, call `module.validate()` (or a narrower `check_module_identity(spec,
  module)`) and refuse the module when `module.name` is empty or differs from `spec.name`,
  version included; and
- make `CoreContext.module_config(name)` raise `ConfigurationError` for an empty name instead
  of returning the parent `modules` view.

**Local Workaround.** Every assay-wiki module now declares `name`, `description`, and `version`
as class attributes, matching its manifest, so `self.config`, `self.logger`, and
`DiagnosticCheck(module=self.name)` are all correctly namespaced. A test-level consequence: the
machine reviewer's `reviewer_enabled` switch now reads the value the operator actually wrote.

## 13. A module CLI flag that collides with a global flag silently deletes the module
 command tree

**Problem.** The chassis renders every module command as an argparse subparser that inherits the
global flag parser (`parents=[flags]`), and the global flags include
`--name`,`--config`,`--yes` and about forty others. A module that declares
`--name` on a subcommand gets
`ArgumentError: argument --name: conflicting option string: --name`, which the registry
catches and reports as one stderr line — `module X contributed no commands` — and then
continues. The module is healthy, its diagnostics run, its health reports fine, and its entire
command surface is gone. Nothing names the offending option string, and no project-side test
can see the reserved namespace.

**Generic Value.** Every project writes modules that declare flags, and the collision is invisible
until an operator notices a command is missing. In a system whose contract is that the CLI is a
thin client over declared state, a silently missing command is the silent loss of a whole
capability, and `kdx doctor` says nothing is wrong.

**Proposed Core API.**

- Publish the reserved namespace: `korodexios_core.cli.GLOBAL_FLAGS: frozenset[str]`, so a project
  can assert its own declarations against it;
- on a collision, name the option string, the command path, and the parser that owns it, and keep
  the sibling subcommands instead of dropping the whole tree;
- validate the collected command tree headlessly during `initialize()` and contribute a
  `cli-collision` diagnostic, so `kdx doctor` reports a module whose commands never
  reached a parser.

**Local Workaround.** assay-wiki avoids the reserved names (the automation layer declares
`--schedule` for its schedule name) and added a project-level guard:
`tests/test_cli_surface.py` renders every collected command through the real
`ArgparseSurface` with the real `global_flags()` parent, and asserts that each module
declared runnable paths both survive collection and reach the parser. Reverting one option to
`--name` makes that test fail with the collision, which is the earliest point a project
can see it.

## 14. There is no read-only query for the collected command surface

**Problem.** `Chassis.collect_cli(surface)` needs the caller to supply a surface, and the chassis
keeps no queryable record of what was collected. A project therefore cannot ask "which command
paths do I actually publish?" without re-running collection against a throwaway surface and
guessing its shape. During the audit remediation the README claim "all 121 runnable command
paths appear in the command table" could not be checked against any API, so it had to be
downgraded to a hand-counted 114 rows rather than asserted.

**Generic Value.** Every project documents its CLI in prose, prose drifts, and the chassis is the
only component that knows the truth. Without a query, documentation audits are folklore: nobody
can write the test "every published path is documented, and nothing documented is unpublished".

**Proposed Core API.**

- `Chassis.command_surface() -> Sequence[tuple[str, ...]]`: the full path tree, in declaration
  order, after `initialize()` has collected it;
- `kdx commands [--json]`: the same tree, so an operator and a doc build read one answer;
- keep `collect_cli(surface)` as the assembly step, and make the collected result readable
  without re-assembly.

**Local Workaround.** `tests/test_cli_surface.py` proves the collected tree reaches a real parser
and survives flag collisions, which catches a missing command; the README table is counted by
hand, and `VERIFICATION.md` now says so instead of claiming a mechanical audit.

## 15. No invalidation signal for derived state after a durable write

**Problem.** Derived artifacts must be rebuilt by whoever changed the durable state they read,
and the chassis has no notion of "durable state changed". Each writer must remember to call the
rebuild, and a writer that forgets leaves the derived view stale with nothing structural
disagreeing. The audit found exactly this: an attestation apply rewrote knowledge bytes and the
projections and activity log stayed behind. Fixed locally, the class remains — opening a Review
case or recording a decision still leaves the views stale until the next sweep or
`kdx index rebuild`.

**Generic Value.** Any project with derived artifacts meets this bug: correctness depends on an
unwritten rule that every writer knows about every reader. A chassis that owns durable writes can
announce them; a chassis that does not is asking each project to keep the writer/reader matrix
in its head.

**Proposed Core API.**

- a bus event on a completed durable write — `durable.written` carrying kind, id, and content
  hash — that derived-state owners may subscribe to;
- or a `DerivedState` service with `invalidate(kind)` and `is_current(kind) -> bool`, which
  `kdx doctor` reads, so staleness is *declared by the writer* rather than inferred by a scanner
  that has to know every artifact on disk;
- either way, a module that changed durable state should not have to know which sibling owns
  which projection.

**Local Workaround.** `specs/0015_projections.md` invariant 7 states exactly which paths rebuild
(the sweep after it applies; the trust layer after an attestation apply or a tier change) and
which leave the views stale; `kdx index status` and `kdx doctor` report staleness rather than
letting a stale view read as current, and `test_trust::an_attestation_leaves_the_derived_views_honest`
pins the one path that must rebuild on its own.


## 10. An identifier must never be able to become a path

**Problem.** Every project that stores one record per id (`<folder>/<id>.json`) takes the id
from a command line, a request body or a file. `folder / f"{id}.json"` with `../../x`
walks out of the folder, and a delete, overwrite or "does it exist" probe then reaches an
unrelated file. The chassis has no join helper, so each module re-derives (or forgets) the
check; assay-wiki found 60 unguarded joins in one audit pass.

**Generic value.** Any module with per-id records (jobs, sessions, uploads, cases) has the
same hole, and the safe behaviour is identical everywhere.

**Proposed core API.** `korodexios_core.paths.id_path(folder, ident, suffix=".json") -> Path`
that returns a path that cannot exist for any id that is not a plain name, so a lookup
finds nothing and a write has nowhere to go; plus `is_safe_id(value)`.

**Local workaround.** `assay_wiki/domain/ids.py` (`id_path`, `is_safe_id`), enforced by tests.

## 11. Untrusted JSON can raise something other than `ValueError`

**Problem.** `json.loads` raises `RecursionError` on deeply nested input. Code written as
`except (OSError, ValueError)` is the idiom everywhere, so a 200 kB file of `[[[[…`
escapes as a traceback with no machine-readable envelope.

**Generic value.** Every module that reads a file it did not write needs this; the fix is
one function.

**Proposed core API.** `korodexios_core.jsonio.loads(text)` that turns depth overflow into
`ValueError`, optionally with a `max_bytes` bound, and a schema-validator
(see 4) that is depth-safe too.

**Local workaround.** `assay_wiki/domain/jsonio.py` (used at 81 call sites) and a depth-safe
`validate_payload`.

## 12. Line endings change the bytes that get hashed

**Problem.** `Path.write_text` translates `\n` to `\r\n` on Windows, so the same logical
record has two hashes depending on the writing platform, and a vault moved between
machines reports drift for files nobody touched. `.gitattributes` fixes the checkout but
not records written at runtime.

**Generic value.** Any project that fingerprints files (backup, sync, contracts) is affected.

**Proposed core API.** `atomic_write_text` from proposal 8 writes LF unconditionally, and a
`korodexios_core.text.normalize_eol(data)` that hash helpers (`sha256_file`) can opt into
for text files, so "only the line endings changed" is a named non-event rather than drift.

**Local workaround.** `domain/fsio.py` (atomic, LF-only, fsync) used for all 43 durable write
sites, and a drift rule that treats line-ending-only change as unchanged (I-01, TX-03).

## 13. A reusable "phase-checkpointed transaction with journal" primitive

**Problem.** Anything that changes several files and must be undoable (installers,
migrations, imports, config rollouts) needs the same machine: prepared → applied →
backup recorded → committed → finalized, a journal that survives a crash, recovery that
either finishes or compensates, and a refusal when the result no longer matches what was
recorded. assay-wiki's `txn` and `recovery` modules implement this with nothing
assay-specific except the allowlist and the reason codes.

**Generic value.** The chassis already ships a `backup_engine`; a transaction journal with
recovery is the natural companion, and every battery module that writes would stop
inventing its own half-version.

**Proposed core API.** `korodexios_core.kernel.txn` with `Transaction(context, ops)`,
pluggable `allowlist` and `reason` callbacks, `recover(context)` run from the
`on_startup` hook of proposal 8, and `undo(receipt)` that is refused when the result
hashes moved.

**Local workaround.** `domain/transactions.py`, `modules/txn`, `modules/recovery`.

## 14. A safe "reset to empty" for development data

**Problem.** Demo and test vaults accumulate durable evidence (ledgers, receipts) that is
deliberately hard to delete. Developers then hand-delete folders and break invariants, or
never clean and test against stale state.

**Generic value.** Every project with a durable/disposable split wants one tool that knows
which side is which, lists before deleting, and refuses to run without confirmation.

**Proposed core API.** `kdx reset [--dry-run|--yes]` driven by the project's declared
durable and disposable roots (already declared in the vault layout), keeping layer roots
and `.gitkeep` markers.

**Local workaround.** `tools/reset_vault.py` (dry run by default, `--yes` to delete).

## 15. A drop-box role for agents that may add material but not operate

**Problem.** A control-plane token is either read-only (`viewer`) or may run every module command
(`operator`). An agent that should be able to hand in a note, and nothing else, has to be given
the second, which also lets it decide, apply and undo.

**Generic value.** Any chassis project that lets automated clients contribute (notes, readings,
tickets, uploads) wants a role that can call exactly the routes built for contributions.

**Proposed core API.** A `contributor` role between `viewer` and `operator`, and
`IpcRoute(role="contributor")` naming the least role a route accepts (empty keeps the old rule:
viewer reads, operator writes). A contributor runs no command and no job.

**Status.** Implemented in chassis 0.4.1 (`contributor` role and `IpcRoute(role=...)`). assay-wiki
pins 0.4.1 and declares `POST /api/v1/kb/submit` with `role="contributor"`; a test with real
viewer and contributor tokens over HTTP covers it. The chassis is never edited from this project.

### How to implement 15 (for the one agent that owns the core)

The complete brief, with design, exact edits, tests, security review points, compatibility notes
and the token-scopes alternative, is `upstream_patches/0015_contributor_role.md`. A working
reference diff is `upstream_patches/0015_contributor_role.patch` (full core suite passed with it).

## 16. Hand the authenticated caller to route handlers and to commands run over rpc

**Problem.** A module that records *who* decided (assay-wiki: `--actor` on `trust attest`,
`decide`, `bundle unpack`) can only trust a free-text name: anyone with an operator or admin token
can attest Gold "as" any person from the browser console. The core already knows the caller:
`identify` returns a `Caller`, and `_route` runs the whole request inside `acting_as(caller)`, so
`current_caller()` works on the request thread (checked in 0.4.1; this entry first said otherwise).

**What is actually missing.** (a) A background job (`rpc` with `background: true`) runs on a new
thread that does not inherit the context variable, so `current_caller()` is `None` there. (b)
`Caller` and `current_caller` are not exported from the package root, so a consumer imports kernel
internals. (c) Convenience: `IpcRequest.caller` and `CliRequest.caller` fields.

**Generic value.** Every chassis project that keeps an audit trail wants the actor of a write to
be the authenticated identity, not a string the client typed, whether the command runs now or as
a job.

**Local workaround.** `kb submit` binds the agent name to the token's user by calling
`context.chassis.ipc.identify(headers["X-Kdx-Token"])` (assay-wiki, spec 0037 R-10). For rpc
commands the consumer can use `current_caller()` on the synchronous path; the remaining gaps are
the job path and the public export (internal review finding B-2).

**Status.** Implemented in chassis 0.4.2 (`Caller`/`current_caller` exported, `IpcRequest.caller`,
`CliRequest.caller`, the caller carried into background jobs). assay-wiki pins 0.4.2 and binds the
actor of every write to a named user's identity (`domain/actors.py`, `tests/test_actors.py`). The chassis
is never edited from this project. The original brief with
code references, tests and acceptance criteria is `upstream_patches/0016_caller_in_requests.md`.

## 17. Let a command's role lower an MCP tool's role, not only raise it

**Problem.** Chassis 0.6.0 added `CliCommand.role` ("the least role a control-plane caller
needs"), but the MCP tool builder (`kernel/mcp.py`, `build_tools` → `visit`) starts every
top-level command with `inherited="operator"` and `required_role` takes the *stronger* of the
inherited and the own role. So `role="viewer"` or `role="contributor"` on a command can never take
effect: every CLI-derived tool needs at least operator. A project that wants to give an agent the
read commands (and a drop box) over MCP must hand it the operator role, and with that every
operator command: in assay-wiki that is `decide`, `apply` and `trust attest`, the human-only
decisions the whole system exists to protect.

**Proposal.** Start `visit` with the command's own role (`command.role or ("admin" if
command.danger else "operator")`) instead of a fixed `"operator"`, keep "a group's role covers its
children; the strongest one wins" for subcommands, and apply the same rule to `POST /api/v1/rpc`
so MCP and rpc agree. Add a test: a group with `role="viewer"` yields viewer tools, a child with
`role="contributor"` yields a contributor tool, and an unmarked command stays operator.

**Generic value.** Any chassis project with a read API for agents (knowledge bases, dashboards,
monitors) wants to expose reads to low-trust agents without exposing operations.

**Delivered in chassis 0.8.1** (2026-11-22, `kernel/mcp.py`: `required_role` and the tool walk start from
`viewer`, as `_required_role` on rpc does). assay-wiki now marks the `kb` group and its reads `role="viewer"`
and the notebook writes (`submit`, `note`, `retire`, `promote`) `role="contributor"`, binds `--agent` to a named
user's token on the rpc/MCP path as the HTTP routes do, and enables `mcp` with `modules.mcp.role: contributor`.
`kdx mcp tools --role contributor` lists `kdx_health`, `kdx_logs`, `kdx_config`, `kdx_metrics` and the twelve
`kb_*` tools, nothing else (`tests/test_mcp_roles.py`). The agents' client entries now point at
`POST /api/v1/mcp` and the bridge of spec 0046 is deleted; the text above stays as the record of what was asked.

## 18. A theme service the consoles read, so one look can cover every UI

**Delivered in chassis 0.6.4** (`kernel/ui_theme.py`, `GET /api/v1/ui/theme`, `kdx ui theme`), together with the shell, layout prefs and the manifest additions this project asked for in spec 0045. The text below stays as the record of what was asked.

**Problem.** The chassis web console (`/ui/`) has its own fixed colours (`app.css`: `--bg --panel --text --muted
--line --accent --ok --warn --bad`, light and dark by the operating system) and a project that ships its own
console (assay-wiki: `/assay/`) cannot make the two look alike. Two windows with two looks is the result, and
a user has to learn both.

**Proposal.** A small theme service: `Module.ui_theme()` or a `[ui.theme]` table of tokens (the names above
plus `--accent-bg` and `--radius`), merged by the chassis (project over built-in) and served as
`GET /api/v1/ui/theme` plus a stylesheet `/ui/theme.css`. The chassis console and any renderer of the UI
manifest read it; per-user choice of a named theme is kept with the other prefs (`/api/v1/ui/prefs`).
Several named themes may be declared (`graphite`, `light`, `contrast`).

**Generic value.** Every chassis project that brands its UI, and any project that wants dark, light and
high-contrast themes without forking the console.

**Local workaround.** The assay-wiki shell (spec 0045) shows the chassis console in a same-origin frame and
writes its own tokens into the frame; when the service exists the shell reads it instead.

## 19. Findings from putting a real project into the 0.6.5 shell

**All five delivered in chassis 0.6.6 (2026-11-07)** and verified here: plain text cells, `{node}` in panels, paged trees (`page_nodes`), long text in details, phone layout. The workaround (`kind = "link"`) is gone. The text below is the record of what was found.

Delivered in chassis 0.6.6; the full text was a working note and is not part of this repository.

Found 2026-11-07 while moving assay-wiki's notes, review and trust into `kdx ui --shell`. The chassis was not
changed; each item says what a project can do until it is fixed.

1. **Plain text cells fail (bug).** `shell.js:721`: `default: return el("td", { plain });` names a variable
   that does not exist, so every table column of kind `text` (the default) shows "plain is not defined".
   One-word fix: `{ plain: text }`. Until then this project declares every column as `kind = "link"`, which
   draws plain text for anything that is not a web address (a test, `tests/test_console.py`, fails if a column
   goes back to `text`, so the workaround is removed deliberately).
2. **A selected tree node is not passed to the panel it opens.** A section node's `opens` names a panel, but the
   panel cannot use the node: the notes table lists everything whatever folder was clicked, and a case node
   cannot open that case. Wanted: a `{node}` placeholder (the node id) in a panel's `source` and `detail.source`,
   e.g. `source = "/api/v1/kb/list?under={node}"`, and in a form's `args`.
3. **Phone layout.** At 375 px the top bar overflows (theme and language selectors are cut off), there is no bottom
   tab bar (spec 0045 asked for one under 700 px), and the page scrolls sideways. The side list covers the screen
   with no way to see which panel is open behind it.
4. **A tree route cannot say "the list is long".** Over 500 nodes is an error; this project cuts at 499 and adds a
   closing node. A node shape with `more = true` would let the shell offer paging.
5. **Detail views show long text as one cell.** `/api/v1/kb/read` answers a whole note; the key/value view prints
   it as a block of JSON-like text. A `text` kind for detail fields (pre-wrapped, scrollable) would read it.
