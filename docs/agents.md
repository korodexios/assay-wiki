# For agents

## The knowledge base API (`kdx kb`, `/api/v1/kb/*`)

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
kdx kb edit raw/notebook/scout-1/restart-trick-0123456789.md --agent scout-1 --old "port 1" --new "port 2"  # one passage, a new version
kdx kb note --agent scout-1 --title "Restart trick" --body "..." --supersedes raw/notebook/scout-1/restart-trick-0123456789.md  # the old one is retired
```

`--file` works in a terminal on the machine that holds the vault. Over MCP, rpc and
`kdx --remote` an agent sends the text itself with `--body`.

**The notebook (spec 0042).** `kb note` keeps an agent's working note under
`raw/notebook/<agent>/` and registers it with origin `ai` in the same call, so the gate stays
`no_work` and nobody is asked to decide. `kb find` searches the wiki first (official docs, then
gold, then silver); when it holds fewer than `notebook_fallback_below` notes of its own on the question
(mirrored documentation does not count), notebook hits join, those that answer more of the question before
the documentation (spec 0050). `kb context` does the same. Each is each marked `lane: notebook`, `tier: bronze`, `origin: ai`. The notebook is
append-only: an edited or deleted note is drift, and the gate reports it as work. When a note
proves right, `kb promote` hands it in as an ordinary submission with `promoted_from`, and from
there a person (or the machine reviewer, at most silver) decides.

**One living note per topic.** A notebook fills up fast when every step, correction and add-on
becomes its own note, and search then returns old states next to new ones. Keep one note per
topic that says what holds now: find the topic first, rewrite the note that covers it and write
it again with `--supersedes PATH`, retire the notes merged into it, and refer to other notes by
title (`[[Title]]`, a person can click it), because a note's path changes with every replacement (reading an old path names the live one in
`replaced_by`). For a small change `kb edit` sends only the passage that changes. `kdx kb guide` says the same to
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

## What gets used

`kdx kb usage --days 30` (operator), or the screen Usage: the questions whose latest answer was empty, the
notes opened most, the notes nobody met and those too large for a small model. The log is
`data/usage/YYYY-MM.jsonl`, stays on this machine for six months, and holds the questions as they were
asked; `modules.retrieval.usage_log: false` in `kdx.local.yml` keeps none.

## MCP

The chassis MCP server is on (`POST /api/v1/mcp`, or `kdx mcp serve` over stdio). With a `contributor`
token an agent sees the `kb_*` read tools plus `kb_note`, `kb_edit`, `kb_promote`, `kb_retire` and `kb_submit` for its own
notebook, and nothing for review decisions, apply, undo or trust; a `viewer` token gets the reads only.

New agent: `kdx users add NAME --role contributor` (or `viewer`), save the token to
`~/.config/kdx-wiki/NAME.token` (mode 0600), then give the client an HTTP entry whose `headersHelper` runs
`KB_TOKEN_FILE=~/.config/kdx-wiki/NAME.token python -m kdx_wiki.kb_client --headers`, so the entry
holds no secret. Never hand an agent `core.ipc.token`: that is the admin `owner`.

**Who turns a submission into a Review case** (spec 0047, `modules.proposal.proposer` in `kdx.yml`):
`agents` (default) — an agent runs `assign issue` and `propose --payload JSON`; `agents_then_robot` — what
no agent answered within `robot_wait_hours` (24) is filed verbatim by a model-free robot; `robot` — the robot
files agent submissions every 10 minutes. `kdx proposals proposer` shows what will happen,
`kdx proposals robot` lets the robot file the open work now. Either way a person decides in Review.

[Back to the README](../README.md)
