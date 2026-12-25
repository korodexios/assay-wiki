# Changelog

All notable changes to kdx-wiki (assay-wiki until 0.8.1). The numbered specs in `specs/` are the detailed record;
`VERIFICATION.md` maps each acceptance scenario to its tests.

## [0.11.0] - 2026-12-25

Runs on kdx-core 0.24.0.

### Security

- One request with a very long address could keep the service busy for about half a minute, without signing in. Update
  when other machines can reach your wiki.

### Added

- Settings has **Statistics and feedback**. The statistics are off until you turn them on, stay on your machine, and
  hold no names, paths, typed text or error messages. kdx-wiki sets no address they could be sent to.
- **Write an idea or a problem** opens a prefilled GitHub issue for kdx-wiki; nothing is sent before you confirm it
  there.

### Upgrading

- `uv sync`, then restart the service. Nothing to change in your settings.

## [0.10.1] - 2026-12-25

### Fixed

- The names of settings that 0.10.0 announced were on no screen. Search and the way notes reach Review now have
  their settings in the console, by name; an administrator changes them there.

## [0.10.0] - 2026-12-25

The result of an audit: seven weeks of daily use by agents, and a first installation from the README.

### Added

- **`kdx kb edit`** (MCP `kb_edit`, `POST /api/v1/kb/edit`): change one passage of an agent's own note
  without sending the whole note again. The version before it is kept as a tombstone.
- **Usage.** `kdx kb usage` and a screen in the console show which questions found nothing, what is read
  most, what nobody opens and which notes are too large. The log stays in the vault (`data/usage/`, six
  months); `modules.retrieval.usage_log: false` turns it off.
- Reading or editing a replaced note names the live one (`replaced_by`).
- A link in a note opens the other note in the console, `[[Title]]` too.
- Settings have names, and their names and descriptions are in the reader's language.

### Changed

- Built on kdx-core 0.23.0 (0.22.0 before).
- An approval that a rule holds back says so. It is never announced as written.
- `kb context` also holds the agents' notes, labelled as in `kb find`; it used to answer "empty" for them.
- Mirrored documentation no longer crowds the wiki's own notes and the agents' notes out of a search. A note
  that answers more of the question than the best documentation page stands before it.
- A semantic search with the model server off answers at once from the words, and does not ask the server
  again for a minute.
- A new release alone no longer makes open Review cases stale. This update still does, once.
- `kdx vault init` finishes the vault, so the first `kdx doctor` has no warning.

### Removed (breaking)

- The older console: the module `gui`, the command `kdx gui` and the page `/wiki`. The console at `/ui/`
  has everything it had. Migration: delete `modules.gui` and `gui` in `core.modules.disabled` from
  `kdx.local.yml` if they are there.

After the update: `kdx review renew`, then `kdx index rebuild`.

## [0.9.0] - 2026-12-24

assay-wiki is now **kdx-wiki**. The rename is complete and keeps no old names; notes, users, tokens,
records and settings stay as they are.

### Changed (breaking)

- The package `assay_wiki` is `kdx_wiki`, the distribution and its command `assay-wiki` are `kdx-wiki`, the
  repository is `korodexios/kdx-wiki`, and the log is `var/log/kdx-wiki.log`.
- The vault markers are `.kdx-wiki.json` (they were `.assay-wiki.json`), and `kit_identity` is `kdx-wiki`.
- The trust block in a note's front matter is `kdx-wiki:` (it was `assay:`).
- The helpers read `KB_URL`, `KB_TOKEN` and `KB_TOKEN_FILE` (they were `ASSAY_WIKI_*`), and the tools read
  `KB_EMBED_*` and `KB_RERANK_*` (they were `ASSAY_EMBED_*` and `ASSAY_RERANK_*`). The prefix is not `KDX_`,
  because the core reads every `KDX_*` variable as configuration.
- The older console, off by default, answers at `/wiki` (it was `/assay`).

### For an existing vault

1. Stop the service and copy the whole folder. With the old version, `kdx service uninstall`.
2. Update the code. Git renames `data/.assay-wiki.json` and updates `data/state.json`; for a vault outside the
   repository do both by hand. In `var/`, delete `.assay-wiki.json`; `kdx layout repair` writes the new marker.
3. If any note carries an `assay:` block (`grep -rl '^assay:' wiki`), rename the key to `kdx-wiki:`.
4. If the folder is renamed, make `.venv` again and correct the absolute paths and `core.ipc.allowed_hosts` in
   `kdx.local.yml`. With a `kdx.local.vault`, run `kdx secrets rekey`.
5. `kdx service install`, then `kdx review renew`, `kdx index rebuild` and `kdx doctor`.

## [0.8.1] - 2026-12-23

### Fixed

- **A running daemon takes a changed setting again.** `kdx reload`, and `kdx config set` against a running
  daemon, were refused with an `AttributeError` from the module `policy`: 18 modules treated the settings
  the core hands them as the whole context. Until now a restart was the only way.

## [0.8.0] - 2026-12-23

The desk is drawn by the console of kdx-core 0.22.0. The page assay-wiki drew itself is gone; its screens
follow your theme, have addresses that Back understands, and look like the rest of the console.

### Added

- **Library**: the wiki and its documentation as pages under their folders, with the path above the text and
  the previous and next note below it.
- **State of the wiki**, the first thing on Home: whether anything waits, what the wiki holds and how much of it a
  person checked, what happened last.
- **Search** marks the words it found and answers while you type; half a word finds titles.
- **Worth a look**: broken links, empty or unreadable notes and newer documentation, with the command to fix each.
- `kdx review renew` and `kdx proposals collect`, the commands behind the buttons *Renew* and *Move to Review*.
- A long note is shown whole; the page used to stop at 24,000 characters.
- From the core: `kdx users grant NAME logs` lets an agent read the logs and nothing else, `kdx ui pair` signs a
  phone in with a QR code, themes change corners, fonts and buttons too, and `modules.updates.source:
  korodexios/assay-wiki` tells you about a new version (off by default; nothing is asked without it).

### Changed

- kdx-core 0.22.0, now installed from PyPI instead of a git tag.
- In a proposal of several notes every text is shown as a quote below the wiki's own words, so a text cannot pass
  for them or hide the next note.
- **Breaking:** the page `/app/` is gone and `/` leads to the console. Who used `/app/` needs access to the console:
  with `core.ui.console_role: admin` only an admin has it.
- **Breaking:** the routes under `/api/v1/desk/` answer in the shape of the console's screens: `review`,
  `answered`, `case`, `notes`, `library`, `page`, `find`, `problems`, `overview`.

### Migration

`git pull`, `uv sync --extra dev`, restart the service, `kdx review renew`, `kdx index rebuild`, `kdx doctor`. Open
the daemon's address instead of `/app/`. If people other than an admin use the desk: `kdx config unset
core.ui.console_role`.

## [0.7.0] - 2026-12-23

A new page for people. The console showed Review as a table with whole notes squeezed into one column,
and the notes agents write were not in it at all.

### Added

- The desk at `/app/` (spec 0049), where `/` now leads: an overview of what waits and what is new, every note
  with room to read, one search over the agents' notes, the wiki and the documentation, and Review with the
  whole text of a proposal. For a desktop and a phone, light and dark, English and Slovak.
- A proposal says when one of its notes is out of date: replaced by a newer one of the same author, or
  withdrawn. It is said before you answer, with a link to the newer note.
- *Answered* keeps every decision with who took it and why.
- Read-only routes for the page: `/api/v1/desk/overview`, `notes`, `cases`, `case`.

### Changed

- **Breaking:** the console's Notes and Review areas are gone; the desk replaces them and stands first in the
  console. Saved favourites and menu changes for the old areas no longer apply. Commands and the existing
  `/api/v1/kb/*` and `/api/v1/review/*` routes are the same.

### Migration

`git pull`, `uv sync --extra dev`, restart the service, `kdx review sync`, `kdx index rebuild`, `kdx doctor`.
Then open the daemon's address instead of `/ui/`. To keep `/` as it was: `kdx config set core.ui.home ""`.

## [0.6.1] - 2026-12-22

The result of an audit of assay-wiki's own code: what an agent's token may do, text written by
agents, several requests at once, and speed. Update as soon as you can if agents reach the
daemon with their own tokens. Nothing in the vault changes.

### Security

- An agent's token could read any file the daemon can. `kb note` and `kb submit` over rpc or MCP
  took `--file` and read it on the daemon's machine, tokens and keys included, into a note the
  agent could read back. The file is now refused to every remote caller below admin, and so is
  `kdx language translate --text-file`. Send the text itself (`--body`, `--text`); a terminal
  still reads files. To see whether anybody used it: look for `--file` in `data/audit.jsonl`.
- One note could stop the daemon for everybody. Text such as 64 KB of `[` or `#111...` kept the
  search for links, tags and headings busy for minutes, and nothing else was answered meanwhile.
  They are now found in time that only grows with the length of the text (`domain/markup.py`).

### Fixed

- The lock that lets one writer at a time change the vault could have two holders when several
  waited for it: its file was removed after the lock was released, not before.
- Requests answered at the same time could undo each other's records. A note, a capture, a
  proposal, a Review case and a decision are now written one at a time; a note that waits longer
  than 30 seconds is refused with `BLOCKED_TRANSACTION`. Two agents replacing the same living
  note no longer leave both copies.
- `kb read` of a wiki note no longer works out the backlinks of every note first (about 450 ms
  down to 20 ms with 600 notes); `kb related` does it once until a note changes.
- A negative `max_chars` or `limit` means the default instead of passing the published bound.

### Migration

`git pull`, `uv sync --extra dev`, restart the service, `kdx review sync`, `kdx index rebuild`,
`kdx doctor`. A script that sends `--file` with `kdx --remote` sends `--body "$(cat FILE)"`.

## [0.6.0] - 2026-12-22

Built on kdx-core 0.19.0, whose whole code was reviewed for security, data safety and the console.
Nothing in the vault changes: notes, sources, cases, accounts and sessions stay as they are.

### Changed

- **Breaking:** kdx-core 0.17.0 -> 0.19.0. `kdx service` refuses `--name` (use `--service`),
  `kdx doctor --json` ends with `1` when it finds an error, a refusal with `--json` is JSON on
  stdout, and an option must be written in full.
- Agents over MCP no longer see `kdx_proposal_draft` (`modules.mcp.tools_off` in `kdx.yml`): a
  contributor writes notes and submissions, nothing else.

### Security

- From the core: what a replaced token or password opened (sessions, sockets, event feeds) ends with
  it, signing out leaves nothing in the page, a syntax error in a settings file no longer quotes
  the line in the log, and `cryptography` starts at 50.

### Migration

`git pull`, `uv sync --extra dev`, restart the service, `kdx review sync` (an open case is opened
again as a new one), `kdx index rebuild`, `kdx doctor`. A `core.proposals.dir` set only to block
`kdx_proposal_draft` can go: `kdx config unset core.proposals.dir`.

## [0.5.0] - 2026-12-22

Built on kdx-core 0.17.0, the new name of korodexios-core. Nothing in the vault changes: notes,
sources, cases, accounts, sessions and settings stay as they are.

### Changed

- **Breaking:** the chassis is `kdx-core` (`import kdx_core`, `KdxError`), up from
  korodexios-core 0.11.1. Only the `kdx` command is left, only `kdx.yml`, `kdx.local.*` and
  `KDX_*` are read, and the service is called `kdx-assay-wiki`.
- **Breaking:** the documentation adapter `korodexios-docs` is now `kdx-docs`. Migration: pass
  `--adapter kdx-docs` where a script names it. A registered corpus keeps the recorded name until
  its next refresh that changes something.
- From the core: tables become cards on a phone and a tablet, forms are headed by words, a required
  field left empty is named, and `kdx doctor` warns when accounts below admin can read a console
  the network reaches (`core.ui.console_role`; the default lets them, as before).
- From the core: the MCP tool `kdx_proposal_draft` is offered to contributors and writes outside the
  project. Point `core.proposals.dir` at a folder inside the project to have every draft refused.

### Migration

1. With the old version still installed: `kdx service uninstall`.
2. `git pull`, `uv pip uninstall korodexios-core`, then `uv sync --extra dev`. In the other order the
   uninstall takes the new `kdx` command with it.
3. Rename `KORODEXIOS_*` variables to `KDX_*` and `korodexios.local.*` to `kdx.local.*` if you have
   any; nothing warns about them.
4. `kdx service install`, `kdx review sync` (an open case is opened again as a new one),
   `kdx index rebuild`, `kdx doctor`.

## [0.4.0] - 2026-12-10

Built on korodexios-core 0.11.1. People sign in to the console with a name and a password, and
the Review console uses the core's new status words, bubbles, row forms and folded details.

### Added

- **Reject asks why.** Reject on a case row opens a small form under the list with the case filled
  in; the person writes the reason. `kdx review reject` refuses an empty `--note` (exit 20), so a
  rejection always tells the agent why.
- **Bubbles where the work is.** `GET /api/v1/review/counts?of=cases|submissions` answers a count
  per core state (`waiting`, `error`). The side-list entries "Waiting for your decision" and "Agent
  notes not yet filed" carry a bubble, and the Review icon adds them up. The status column maps its
  words to the core states, so the table's View menu can colour and sort rows by what waits.
- **Details: words first, record folded.** `GET /api/v1/review/read` now also carries the case's
  record (ids, ETag, revision, state, reason, times); the console folds it under "Technical
  details". The inspector folds state, target and reason too.

### Changed

- **Breaking:** korodexios-core 0.10.2 -> 0.11.1. Everyone signed in to the console is signed out
  once (the core signs sessions with new keys). Give people a password with
  `kdx users passwd NAME`; tokens stay for agents.
- **Breaking:** `GET /api/v1/review/count` is replaced by `GET /api/v1/review/counts`, which answers
  `{"waiting": n, "error": n}` instead of `count`, `cases` and `submissions`. Migration: read
  `?of=cases` for cases and `?of=submissions` for agent notes not yet filed.
- **Breaking:** `GET /api/v1/review/tree` and `GET /api/v1/review/case` are gone, with the side-list
  tree of cases and the "Technical details" panel under Advanced; the bubbles and the folded
  details replace them. `GET /api/v1/review/cases` no longer reads `?id=`.
- **Breaking:** the "Reject with a reason" panel is gone; Reject on the row asks for the reason.
- Trust chips use the core states: gold `ok` (green), silver `done` (grey), bronze `warning`.
- Slovak texts of the console speak to the person formally (vy), as the core does since 0.11.

### Fixed

- Triage (`kdx triage queue`, doctor `triage_exceptions`) and the problem list counted a stale case
  that a newer case had already replaced, so `kdx doctor` warned after every upgrade until a person
  decided the case. One rule (`domain/cases.replaced_ids`) now leaves such history out of Review,
  the sweep, triage and the problem list. The "went stale" problem now says to press Refresh the
  list (`kdx review sync`), not Approve or Reject.
- A note an agent handed in to a running daemon (over MCP or `kdx --remote kb submit`) was not
  seen: the gate (`kdx preflight`), **File them for Review**, `kdx assign current` and the intake of
  an agent's proposal judged the world by the scan the daemon took at start, so the note waited
  until someone ran `kdx scan` or restarted the daemon, and while an earlier note waited in Review
  the robot answered "already answered". They now take a fresh scan (spec 0047 P-9).
- A note filed for Review left "Agent notes not yet filed" only after up to 30 s; now at once.

## [0.3.0] - 2026-12-09

### Added

- Review can be answered from the console without a terminal (spec 0048). Each case in the list
  has **Approve**, **Reject** and **Later**; they run the new `kdx review approve|reject|defer CASE
  --revision R --etag E [--note TEXT]` with the row's revision and ETag, so nobody types them and a
  row that changed meanwhile is refused. `review approve` records the same typed decision as
  `kdx decide` and applies it at once, as `kdx apply` would.
- The case list reads as words: what is proposed (note titles), the proposed text, who sent it and a
  status ("waits for you", "out of date", "done" ...). `GET /api/v1/review/read?id=` answers a case
  in plain words with every proposed note in full; Details shows it. The record with hashes moved
  to Advanced → Technical details.
- Waiting work is visible: the Review count includes agent notes not yet filed
  (`GET /api/v1/review/count` now answers `count`, `cases`, `submissions`), Home has the cards
  "Waiting for your decision" and "Agent notes not yet filed", `GET /api/v1/review/submissions`
  lists them, and "Tidy up" has **File them for Review** (`kdx proposals robot`) and **Refresh the
  list** (`kdx review sync`). The side list shows waiting work first, orange; out of date red;
  finished grey.
- The console texts of Notes, Review and Trust are plainer and translated into Slovak
  (`src/assay_wiki/locales/sk/assay-wiki.po`, domain `assay-wiki`); the browser or the person's
  Settings choose the language.

### Changed

- Breaking for scripts reading `GET /api/v1/review/count`: it answers `{"count", "cases",
  "submissions"}`; `count` now also includes agent notes not yet filed. `cases` is the old number.
  The Review panel `decide` (the bare `kdx decide` form) is gone from the console; the command stays.
- Notes → Problems says "open Review in the console and press Approve or Reject" instead of the
  terminal commands.

### Fixed

- A case that went stale could never be answered again: every release changes the contract bundle,
  which makes every open case stale, and `kdx review sync` skipped any proposal that already had a
  case. `review sync` now marks such cases stale and opens each one again as a new occurrence
  (spec 0009 re-detect); the old one reads "replaced by a newer case" and no longer counts. The
  list also shows an open case whose base moved as "out of date" before anyone presses a button.
- A note an agent handed in while an earlier one still waited in Review never reached a person:
  the robot filed both again, and the new proposal merged into the older case because both
  started with the same note. The robot now files only the new notes and marks the waiting one
  as deferred, so each gets its own case (spec 0047 P-8).
- `kdx doctor` (sweep) counted a stale case that a newer one replaced as still waiting.

## [0.2.6] - 2026-12-09

### Fixed

- `kdx automation due` crashed (`KeyError: 'empty'`, exit 1) when no schedule was declared yet.
  It now answers 10, nothing due, as documented.
- The command reference named a `--preview` flag for `kdx layout upgrade` that does not exist;
  running it without `--apply` is the preview.

## [0.2.5] - 2026-12-09

### Fixed

- An agent submission stayed unregistered after a person applied or rejected its case, so the
  gate kept reporting it as new work. The next submission then put every earlier one into the
  same work contract again; the robot refiled them, the proposal failed and the new submission
  never reached Review. A settled submission is now registered with the origin its front matter
  states, so the gate rests and the next one is filed alone (spec 0047, P-7). A submission left
  unregistered by an earlier version is settled by `kdx source capture PATH --origin ai`.

## [0.2.4] - 2026-12-09

### Fixed

- Agents wrote a new notebook note for every step, correction and add-on of the same subject,
  so one notebook grew to 254 notes of stale and contradicting states. `kdx kb guide` (and
  `kb_guide` over MCP) now asks for one living note per topic, rewritten and replaced with
  `supersedes`, notes referred to by title, and no secrets in notes (spec 0042, N-13).

## [0.2.3] - 2026-12-09

### Fixed

- A decision left the derived views (`data/projections/`: catalog, counts, index, review)
  stale until someone ran `kdx index rebuild`, so `kdx doctor` and `kdx_health` warned
  `projection-stale` after every `kdx decide` and every decision in the console. A decision,
  and a decision that marks its case stale, now rebuilds them (spec 0010, D-13).

## [0.2.2] - 2026-12-09

Built on korodexios-core 0.10.2 (was 0.10.0); bug fixes only, no change for MCP clients.

### Fixed

- The daemon no longer shows module diagnostics frozen at their first read: `kdx doctor` and
  `kdx_health` see a module's current checks within 30 seconds, and at once after a lifecycle
  step or a config reload (core 0.10.2).
- A module whose diagnostics break while read no longer breaks `kdx doctor`, `kdx status` or
  `kdx_health`, and a slow check no longer holds a lock that could hang the process (core 0.10.1).
- MCP takes a command's outcome codes from the module that runs it, so a shadowed command of
  the same name cannot turn a failure into a result (core 0.10.1).

## [0.2.1] - 2026-12-09

### Fixed

- A notebook note left the derived views (`data/projections/`: catalog, counts, index, review)
  stale until someone ran `kdx index rebuild`, so `kdx doctor` and `kdx_health` kept warning
  `projection-stale` on any vault agents write to. A registered note now rebuilds them (spec
  0042, N-12).

## [0.2.0] - 2026-12-09

Built on korodexios-core 0.10.0 (was 0.9.24). Raised from this project as core issues #3-#5.

### Changed

- **Breaking for MCP clients:** the chassis tool `kdx_health` now returns a short summary
  (version, modules by state, daemon, only the checks that are not ok). Migration: call it with
  `{"detail": true}` for the whole report, or `{"module": "NAME"}` for one module.
- Over MCP, the exit codes that are results are no longer errors: 10 NO_WORK, 11 WORK_REQUIRED,
  30 HELD and 31 QUEUED come back without `isError` and with `outcome` in the structured result,
  and every tool description lists them. 12 BLOCKED and the failure bands stay errors (spec 0046,
  A-5). Every root command declares them (`OUTCOME_CODES` in `contract/exitbands.py`).
- Commands no longer run every module's diagnostics while the chassis loads; only `doctor`,
  `status`, `kdx_health` and the status route do (core #3).

## [0.1.2] - 2026-12-09

### Added

- `kb note --supersedes PATH` (also `supersedes` in `POST /api/v1/kb/note` and the MCP tool
  `kb_note`): a new notebook note names one of the agent's own notes it replaces, and the old one
  is retired with "superseded by <new path>" as the reason (spec 0042, N-11). Search then returns
  only the current note.

## [0.1.1] - 2026-12-09

Built on korodexios-core 0.9.24.

### Security

- An agent's revision of a note could set the note's trust tier: `carry_block` kept a trust block
  the writer put in the text when the note had none yet (ddb7179), and kept the second one when
  the writer sent two (9db4ad0). Every block a writer brings is now taken off; only the trust
  layer writes one.

### Fixed

- A rewrite whose text began with `--- ` (trailing space) or carried an unclosed header of its own
  dropped the note's tier to unknown; the live block is now kept and the note reads stale.
- A bundle member could be named several ways (`wiki/./a.md`, `wiki//a.md`, `wiki/a.md/`) and so
  bring one file twice; a member name must now be in normal form.
- Search: a question that matches one word of a note only no longer returns it when the rest of
  the question is about something the vault never names; one-letter words are not search terms.
- `kb context` hands over the sections that hold the question, not the section of the first
  match, and leaves out hits under 0.3 of the best score.

### Performance

- `kb find` in the daemon about 4x faster (0.5-0.67 s -> 0.12-0.16 s at 4 000 notes), `kb context`
  likewise; CLI `kb find`, `kb context` and `doctor` 12-14 % faster than before this round. The
  trust tier of a few notes is looked up directly, the layer is walked once per command, the
  saved search index is read without copying it.

### Added

- `tools/search_eval.py` (search and context quality on golden sets with sentence filler, one
  score, a per-question compare), `tools/perf_guard.py` (find and context speed as a ratio to a
  reference operation, with a saved baseline), `tools/notebook_review.py` (similar and outdated
  notes in the agents' notebooks, read-only).
- Golden sets: native Slovak, agent questions (en, sk) and questions the vault cannot answer.
- Random-input tests for paths, trust blocks and notebook headers; behaviour tests for the
  contract package, the command entry point, import rules and selfcheck failures (979 tests).

### Changed

- Built on korodexios-core 0.9.24 (was 0.8.1). The chassis now imports a project module by its real
  name, so `assay_wiki.modules.<name>.module` is the code it runs.

### Fixed

- `modules.corpus.sources` written in `kdx.yml` was never read; it is now (`get_mapping`).

## [0.1.0] - 2026-11-22

First public release. Built on korodexios-core 0.8.1.

### The gate (specs 0000 to 0016)

- Three fixed layers: `raw/` (capture), `review/` (human decisions), `wiki/` (knowledge).
- Deterministic change gate (`no_work`, `work_required`, `blocked`) with published exit bands;
  an unchanged vault does zero work and writes no state.
- Frozen work contracts, semantic proposals checked against verbatim anchors, deduplicated
  Review cases, typed decisions on an exact revision, phase-checkpointed transactions,
  receipts, recovery, and undo as a compensating receipt.
- A hash-pinned contract bundle; drift blocks the run.

### Trust and maintenance (specs 0017 to 0036)

- Policy limits, intent-scoped access, the human-input contract, layout check and repair.
- Trust tiers bronze, silver and gold, bound to the note's hash; only a person reaches gold.
- Import at scale, triage and batch decisions, a machine reviewer capped at silver, corpus
  refresh, note retirement with tombstones.
- Dormant-by-default layers: language, memory, learning, research, gardening, interchange,
  automation. Disabled, they do zero work.

### Agents and everyday use (specs 0037 to 0047)

- Search for agents (`kdx kb`, `/api/v1/kb/*`): lexical, optional embeddings and reranking,
  context packs, maps, related notes, health; official documentation ranks first.
- An agent notebook: kept, searchable, never reviewed; promotion hands a note to Review.
- Bundles to carry parts of a vault, Obsidian compatibility, a persistent index cache, and a
  browser window (Notes, Review, Trust).
- Agents over MCP (`POST /api/v1/mcp`, `kdx mcp serve`) with viewer and contributor roles: reads,
  the notebook and proposals, never decisions.
- Who writes proposals: agents by default, or a model-free robot that files agent submissions
  verbatim (`modules.proposal.proposer`).
- A Claude Code memory hook (`python -m assay_wiki.kb_hook`) that adds citable context to a prompt.
