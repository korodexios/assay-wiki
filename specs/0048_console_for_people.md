# 0048 — The console for a person: see what waits, read it, answer with a button

## Purpose

The chassis shell (spec 0045) showed assay-wiki to someone who already knew the commands. A person
without a terminal or a manual could not answer Review: the list had no buttons, a case's details
were hashes, and deciding meant filling in `kdx decide` by hand (case id, revision, ETag, actor).

This spec makes the three things a person comes for work from the console alone:

1. **See** where the system needs them: a count everywhere the core allows it.
2. **Read** what the agents propose: the text of the notes, not hashes.
3. **Answer** it: Approve or Reject in at most three clicks from the count.

## What the audit found (2026-12-09)

Every area and panel of the console was walked in a headless browser on an invented demo vault,
as an operator and as an admin. Ordered by how much each problem stopped ordinary use:

| # | Problem | Fixed by |
| --- | --- | --- |
| 1 | Review had no Approve or Reject: deciding was the bare form of `kdx decide` (case_id, --action, --revision, --etag, --field, --actor, --note, --json). | C-1 |
| 2 | Approving did not put the notes in the wiki: a second command (`kdx apply DECISION_ID`, or the sweep) was needed, and the console offered neither. | C-1 |
| 3 | A case's details were technical only (etag, issue_fingerprint, last_change_hash, reason_code); the text of the proposed notes was nowhere in the console, and the list named only the first target path. | C-2, C-3 |
| 4 | Agent submissions waiting for a proposal (the gate's `work_required`) were invisible, with no button to file them. | C-5 |
| 5 | The waiting count showed only on the Review icon; Home had no card for it. | C-4 (rest: core 007) |
| 6 | Notes → Problems and System → Diagnostics told a person to type terminal commands (`kdx review list, then kdx decide CASE_ID --action approve`). | C-6 (link: core 008) |
| 7 | The panel "Case" opened without a selection showed a red "no such case" error. | C-3 |
| 8 | The case list showed internal words: `rc-…` ids, `proposal_apply`, `Rev`, file paths. | C-2 |
| 9 | Texts were English and technical ("a typed decision on an exact revision", "ETag", "attestation", "Case upkeep"); areas had no one-line purpose in Help. | C-7 |
| 10 | Every form shows all flags with their terminal names, including `--json`; Search shows ten. | core 006 |
| 11 | Trust → Attest is a two-step terminal form (preview, then `--apply PLAN`). | moved under "Advanced"; core 006 |
| 12 | A button cannot ask for a reason, and stays on rows where it cannot act. | core 004 |
| 13 | Chip values and route answers stay English in a Slovak page. | core 005 |
| 14 | Clicking a row shows every field in the inspector, ETag included; prose needs the `code` cell. | core 008 |
| 15 | The Home module table and the "0 errors · 2 warnings" card are for administrators. | core 007 |
| 16 | A case that went stale (every release changes the contract bundle) could never be answered again: `review sync` skipped a proposal that had any case. | C-8 |
| 17 | A second agent note filed while the first still waited in Review merged into the first case (same first target) and reached no person. | spec 0047 P-8 |
| 18 | Sign-in needs a token or a one-minute terminal link. | outside this spec (owner's decision pending) |

## Rules

- **C-1 Buttons answer a case.** Every row of "Waiting for your decision" has **Approve**
  (asks to confirm), **Reject** (opens a form under the table with the case filled in; the person
  writes why, and `kdx review reject` refuses an empty reason with exit 20) and **Later**. They run `kdx review approve|reject|defer
  CASE --revision R --etag E` with the revision and ETag of the row, so a person never types them and
  a row that changed meanwhile is refused (`DECISION_STALE`, exit 40), never applied. The acting
  person is recorded from the session. **Approve applies at once**: it records the same typed decision
  as `kdx decide` and then runs the transaction `kdx apply` would run; the answer says what changed or
  why nothing did. `kdx decide` and `kdx apply` stay for terminals and agents.
- **C-2 The list reads as words.** A row carries `what` ("2 notes: Pump, Greenhouse"), `text` (the
  proposed text, each note clipped to 600 characters), `who` (the agents whose submissions it files),
  `status` (waits for you, out of date, approved but not written yet, done, closed) and the time. The
  id, revision, ETag, kind and reason stay in the row for the buttons and for agents, not as columns.
- **C-3 Details first in words.** `GET /api/v1/review/read?id=` answers what the case is, its status,
  who proposed it, every proposed note (number, title, the whole text), what to check before deciding
  and where the notes will go. No hash appears in it. The case's record (ids, ETag, revision, state,
  reason, times) follows in the same answer, and the console folds it under "Technical details"
  (core 0.11 `technical`); the table's inspector folds state, target and reason the same way.
- **C-4 Counts where the person looks.** `GET /api/v1/review/counts?of=cases|submissions` answers
  a count per core state (core 0.11): an open case and an agent note not yet filed are `waiting`
  (orange), an out-of-date case nobody replaced yet is `error` (red). The two panels declare it, so
  their side-list entries carry a bubble and the Review icon adds them up. Home shows two cards,
  "Waiting for your decision" and "Agent notes not yet filed", each opening its panel. The status
  column maps its words to the core states (`status`), so the View menu can colour and sort rows.
- **C-5 Agent notes not yet filed are visible.** `GET /api/v1/review/submissions` lists files under
  `raw/agents/<agent>/` that are new or changed and that no proposal covers yet (the scan is kept at most 30 s;
  which notes a proposal covers is read on every request, so a filed note leaves the list at once). The panel "Tidy up" has **File them for Review** (`kdx proposals robot`, a person's
  explicit request in any proposer mode, spec 0047 P-5) and **Refresh the list** (`kdx review sync`).
- **C-6 Problems point at the console.** The "decision waiting" problem says to open Review and press
  Approve or Reject, the "went stale" problem to press Refresh the list, each with the terminal
  command in brackets.
- **C-7 Texts for a person, in their language.** The `[ui]` tables of Notes, Review and Trust name
  the domain `assay-wiki`; catalogues are `src/assay_wiki/locales/<locale>/assay-wiki.po` (Slovak
  first). Every visible text of those tables must have a Slovak translation (a test fails otherwise).
  Route answers are plain English until the core passes the page's language to a route (core 005).
- **C-8 A stale case can be answered again.** Staleness is recomputed (spec 0009): the list shows an
  open case whose base moved (a new contract bundle after an upgrade, a changed work contract) as
  "out of date" in red. `kdx review sync` (Refresh the list) marks such cases stale and re-detects
  every proposal that has only stale cases as a new occurrence (revision 1, the live bundle). The
  older case stays as history, reads "replaced by a newer case" and is counted nowhere: not in
  Review, the sweep, triage (`kdx triage queue`, doctor `triage_exceptions`) or the problem list
  (`domain/cases.replaced_ids`).

## What stays with the core

The project does not work around the core (AGENTS.md). Each gap is a proposal in
`docs/core-proposals/`: 004 row actions that ask for a reason and show only where they apply, 005 module
words in the page language, 006 forms that hide or label arguments, 007 counts on side-list entries and
card tones by threshold, 008 prose cells, an inspector without technical keys and a cell that opens a
panel, 009 the MCP instructions name a tool a contributor agent does not see, 010 the
console after a person acts (bubbles and inspector catch up late). Core 0.11 answered 007 (side-list
counts) and parts of 004 (a row form asks for the reason) and 008 (technical fields fold); each
proposal says what is still open.

## Verification

`tests/test_console_people.py` (buttons and their arguments, rows and details with the words first and
no hash among them, the bubbles counting per state, a rejection that needs a reason, approve writing the notes, reject keeping the reason and writing nothing, an
old row refused, waiting agent notes until they are filed, a Slovak text for every visible string,
an upgrade that makes the case stale and Refresh opening it again) and
`tests/test_console.py`. In a browser, on an invented demo vault: a person signed in as an operator saw
the count on Review, clicked it (1), read the proposed text in the list, pressed Approve (2) and
confirmed (3); both notes were in `wiki/inbox/`. On core 0.11.1 (assay-wiki 0.4.0) the same person
signed in with a name and a password, saw the bubbles on Review and its two entries, approved one case
in three clicks, filed a waiting note with Tidy up and rejected it with a reason typed into the form
Reject opened; the decision recorded the person and the reason.
