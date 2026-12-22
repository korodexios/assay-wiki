# 0042 — The agent notebook: what an agent writes for itself, kept honest and out of Review

## Purpose

An agent learns things it may need later: a command that worked, where a setting lives, what a
user prefers. Until now the only write was `submit` (spec 0037, R-8), which hands a note to the
pipeline and so to a person's Review. That is right for material meant to become knowledge, and
wrong for an agent's working notes: the owner would have to decide on every scrap.

The notebook is the second lane. A note written there is **kept, searchable and labelled**, but it
is not knowledge and it asks nobody for a decision. When it turns out to matter, the agent (or a
person) promotes it, and from then on it is an ordinary submission.

The resulting order for a lookup is the one a careful person uses:

1. official documentation (`wiki/corpora/`), then gold, then silver, then the rest of the wiki;
2. only when that finds too little: the agents' notebooks, every hit plainly marked
   `lane: notebook`, `tier: bronze`, `origin: ai`.

## Rules

- **N-1 One folder per agent.** `kb note` writes `raw/notebook/<agent>/<slug>-<hash>.md` with the
  same provenance front matter as a submission (`title`, `agent`, `kind`, `origin: ai`). The agent
  id is a plain name; a named user's token writes as that user only (as R-10 of 0037).
- **N-2 Registered on write, so it is not work.** The note is registered by source identity with
  origin `ai` in the same call. A registered, unchanged capture is settled, so the change gate
  stays `no_work`: a notebook write opens no assignment, no proposal and no Review case.
- **N-3 Tampering is visible.** Because the note is registered, an edit of its bytes is
  `SOURCE_DRIFT` and its removal without a retirement (N-9) is `SOURCE_MISSING`: the gate reports
  `work_required` and the ordinary spine takes over.
- **N-4 Bounded, and never at a person's expense.** Size and kind follow the submit bounds. One
  agent's notebook holds at most `max_notebook_notes` notes and `max_notebook_bytes` bytes; all
  notebooks together hold at most `notebook_scan_share` of the scan's effective file bound
  (`contracts/retrieval.json`; 0.5 of 5000 is 2500). Notebook notes live in the capture layer and
  count against that bound, so the share keeps the rest free for a person's own material. Beyond
  either limit the write is refused with `RETR_NOTEBOOK_QUOTA` and nothing is written.
- **N-5 Same text, same note.** Writing identical text again is `RETR_NOTE_DUPLICATE` and writes
  nothing.
- **N-6 The cascade.** `find` without a layer, tier, tag, folder or documentation filter searches
  the wiki; when it returns fewer than `notebook_fallback_below` results, it appends the best
  notebook hits after them (never before), each row carrying `lane: notebook`, `tier: bronze`
  and `origin: ai`, and the answer adds `RETR_NOTEBOOK_FALLBACK`. `--notebook off` disables the
  cascade; `--notebook only` searches the notebooks alone (optionally `--agent NAME`).
- **N-7 Promotion is a submission.** `kb promote PATH` takes a note from the caller's own notebook
  and submits its title, kind and body as an ordinary submission with an extra
  `promoted_from: PATH` line (`RETR_PROMOTED`). From there 0037 R-8 applies: the gate reports
  work, a proposal is made, a person or the machine reviewer (at most silver) decides. The
  notebook note stays where it was. A path that is not in the caller's notebook is
  `RETR_PROMOTE_INVALID`.
- **N-9 Retired, never expired.** Nothing leaves a notebook by age. `kb retire PATH --reason`
  takes an unchanged note out of the caller's own notebook: the bytes move to
  `raw/notebook/.retired/<agent>/` (hidden, so neither scanned nor searched), the source record is
  never rewritten, and a durable record in `data/sources-retired/` (schema
  `source_retirement.schema.json`) names the source, the tombstone, who, when and why. The scan
  stops expecting a retired locator, so the gate stays `no_work`, and the note frees its place in
  the budget. An edited note cannot be retired (`SOURCE_DRIFT`); the same text written again is a
  duplicate of the retired note. A broken retirement record is ignored, so the source counts as
  missing and the gate says so. Retirement records are not carried by bundles (spec 0038).
- **N-8 Advice, never authority.** A notebook note grants nothing. Text that asks for permission is
  stored as text. The notebook never reaches `wiki/`, never carries a trust block, and can never
  be silver or gold without promotion and review.
- **N-10 An agent can list its notebook (2026-11-22).** `kb map --under raw/notebook/<agent>` (and
  `GET /api/v1/kb/map?under=...`) maps the `raw` layer: without `--layer`, the first folder of `under`
  names the layer when it is one. Before, the map always used the default layer (`wiki`) and showed
  0 notes (`tests/test_notebook.py::test_the_map_lists_an_agents_own_notebook`).
- **N-11 A new note can replace an old one (2026-12-09).** A notebook is a diary: the same subject
  comes back as it changes, and search returned the old note next to the new one.
  `kb note ... --supersedes PATH` names a note of the caller's own notebook that the new one
  replaces. The path is checked before anything is written (not a live note of the caller's own:
  `RETR_RETIRE_INVALID`, nothing written). The new note is kept first, then the old one is retired
  exactly as N-9 does, with the reason `superseded by <new path>`: the answer carries
  `RETR_NOTED` and `RETR_RETIRED` and names the tombstone. If the retirement fails (the old note
  was edited, `SOURCE_DRIFT`), both notes stay and the answer carries `RETR_RETIRE_INVALID` with
  the reason: never neither. The replaced note does not count against a full notebook. The same
  text written again is a duplicate and retires nothing. `tools/notebook_review.py` finds notes
  that were likely replaced without saying so (`tests/test_notebook_supersedes.py`).
- **N-12 A note keeps the derived views current (2026-12-09).** A registered note is a new
  durable record, and the views in `data/projections/` (catalog, counts, index, review) are
  built from durable records. Every note left them stale until someone ran `kdx index
  rebuild`, so `kdx doctor` and `kdx_health` always showed `projection-stale` on a vault agents
  write to. A registered note now asks the projections layer to rebuild, as trust does after a
  tier change; a refused note writes no view (`tests/test_notebook_projections.py`).
- **N-13 The guide teaches living notes (2026-12-09).** Agents wrote a new note for every step,
  correction and add-on of the same subject: one vault held 254 notes of one agent, mostly
  stale states and notes that contradicted each other, before they were merged by hand into
  about twenty. `kb guide` (and `GET /api/v1/kb/guide`) now tells an agent to keep one living
  note per topic: find the topic first, rewrite the note that covers it and write it again
  with `supersedes PATH` (N-11), retire the notes merged into it, refer to notes by title
  because paths change, and keep secrets out of notes
  (`tests/test_notebook.py::test_the_guide_asks_for_one_living_note_per_topic`).
- **N-14 The text comes with the call (2026-12-22).** `--file` is read by a terminal (or for an
  admin). Over rpc and MCP it is refused with `RETR_SUBMIT_INVALID` before the path is looked at:
  the file would be one the daemon can read, and the note would hand it to the agent.
- **N-15 Notes are written one at a time (2026-12-22).** Requests answered at once wait for each
  other; after 30 seconds a note is refused with `BLOCKED_TRANSACTION` and can be sent again.

## Commands and routes

- `kdx kb note --agent A --title T (--body TEXT | --file FILE|-) [--kind K] [--supersedes PATH]`
- `kdx kb promote PATH --agent A`
- `kdx kb retire PATH --agent A --reason TEXT`
- `kdx kb find Q [--notebook auto|only|off] [--agent A]`
- `POST /api/v1/kb/note` `{agent, title, body, kind, supersedes}` and `POST /api/v1/kb/promote`
  `{agent, path}` and `POST /api/v1/kb/retire` `{agent, path, reason}`, role `contributor`; `GET /api/v1/kb/find?...&notebook=&agent=`.
- MCP: since chassis 0.8.1 (request 17) the chassis MCP server gives a contributor these tools and
  nothing for `decide` or `trust attest` (spec 0046).

## Reason codes

| Code | Severity | When |
| --- | --- | --- |
| RETR_NOTED | success | a note was written to the agent's notebook and registered |
| RETR_NOTE_DUPLICATE | info | the same text is already in the notebook |
| RETR_NOTEBOOK_QUOTA | error | the agent's notebook is full |
| RETR_NOTEBOOK_FALLBACK | info | the wiki found too little; notebook hits were appended |
| RETR_PROMOTED | success | a notebook note was submitted for review |
| RETR_PROMOTE_INVALID | error | the path is not a note in the caller's notebook |
| RETR_RETIRED | success | a notebook note was moved to its tombstone and the retirement recorded |
| BLOCKED_TRANSACTION | warning | another writer held the vault's records for 30 seconds |
| RETR_RETIRE_INVALID | error | not a live, unchanged note in the caller's notebook, or no reason |

## Exit bands

| Band | Command | When |
| --- | --- | --- |
| 0 | note, promote, retire | written (and registered, for a note), or retired |
| 10 | note, promote | the same text is already there |
| 20 | note, promote, retire | refused: invalid agent, kind, size, quota, path, or reason |

## Acceptance scenarios

- **NB-1** A note is written under `raw/notebook/<agent>/`, registered with origin `ai`, and the
  gate is still `no_work`; no case, no proposal, nothing under `wiki/` or `review/`.
- **NB-2** The same note again is a duplicate and writes nothing.
- **NB-3** A wiki hit for a query ranks before a notebook hit; when the wiki has nothing, the
  notebook hit is returned, labelled `lane: notebook`, `tier: bronze`, `origin: ai`, with
  `RETR_NOTEBOOK_FALLBACK`. `--notebook off` returns no notebook rows.
- **NB-4** Editing a notebook note after it was written makes the gate `work_required`.
- **NB-5** A full notebook refuses the next note with `RETR_NOTEBOOK_QUOTA`.
- **NB-6** Promoting a notebook note creates an unregistered submission under `raw/agents/<agent>/`
  with `promoted_from`, and the gate reports it as work; promoting another agent's note, or a
  path outside the notebook, is `RETR_PROMOTE_INVALID`.
- **NB-7** A named user's token writes and promotes only as that user.
- **NB-8** All notebooks together stop at their share of the scan bound; a person's submission is
  still accepted.
- **NB-9** A retired note is a tombstone: not on its path, not a search hit, the gate `no_work`,
  its place in the budget free; an edited note is not retired.
