# kdx-wiki

**A local-first knowledge base where AI agents may read and suggest, but only a person decides
what becomes knowledge.**

Agents search your notes and hand in what they found. Every change to durable knowledge waits in
Review for a person's decision on the exact revision they saw, and is applied with a receipt and
an undo. Notes stay plain Markdown in one folder, so Obsidian or any editor can open them.

![Reading a note on the desk](docs/images/desk-notes.png)

## Why

- **Agents get a real search API, not write access.** BM25 search, context packs and maps over
  your notes, via the `kdx kb` commands, HTTP or MCP. An agent can keep its own notebook and hand
  in findings; it can never approve, apply or vouch for anything.
- **Nothing reaches your knowledge without you.** A handed-in note becomes a Review case. You
  approve, change or reject it; the change is applied in one transaction, with a receipt that
  says what changed and how to undo it.
- **Trust is visible.** Every note carries a tier: **bronze** (not reviewed), **silver**
  (reviewed, or decided by a machine), **gold** (vouched for by a person). Editing a note after
  it was vouched for makes its tier stale and opens Review again.
- **Plain files, no server farm.** Python standard library plus the
  [kdx-core](https://github.com/korodexios/kdx-core) chassis: no database, and nothing leaves
  your machine unless you connect a model or a documentation source yourself. Copy the folder to
  another machine and it works.
- **You see what is missing.** The screen Usage and `kdx kb usage` show which questions found
  nothing, what gets read and what nobody opens. The log stays in your vault; one setting turns it off.

## How it works

```
 raw/  (capture)            review/  (a person decides)            wiki/  (knowledge)
 ───────────────            ───────────────────────────            ──────────────────
 an agent hands in   ──▶    a Review case on one exact     ──▶     the note, applied with
 a note, or you             revision: approve, modify,             a receipt; tier bronze
 capture a source           reject or defer                        until you vouch for it
```

Material only flows one way. A change the system cannot judge on its own is held for a person
with a named reason, never guessed. More in [How kdx-wiki works](docs/concepts.md).

## Quick start

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/). Runs on Linux, Windows and macOS.

```bash
git clone https://github.com/korodexios/kdx-wiki.git && cd kdx-wiki
uv sync --extra dev          # also fetches the pinned kdx-core chassis
uv run kdx vault init        # creates raw/ (capture), review/ and wiki/ (knowledge)
uv run kdx doctor            # everything should be green
```

One reviewed change, end to end: an agent hands in a note, a person decides.

```bash
uv run kdx kb submit --agent demo --title "Restart trick" --body "Restart with kdx stop, then kdx run."
uv run kdx proposals robot   # the model-free robot turns the submission into a proposal
uv run kdx review list       # one open case: note its case id
uv run kdx review approve CASE_ID --actor YOU   # decides and writes wiki/inbox/demo/restart-trick-….md, with a receipt
uv run kdx kb find restart   # the new note, tier bronze until you vouch for it
```

Run it as a service and open it in the browser:

```bash
uv run kdx run               # the daemon (control plane on 127.0.0.1)
uv run kdx users add YOU --role operator --password   # you sign in with a name and a password
uv run kdx status            # prints the address; open it and sign in
```

Home says when something waits for you. Read the whole proposal, press **Approve** (the notes go
into the wiki) or **Reject** and say why. The console also says when a proposed note is already out of date.

![Review: a proposal with one outdated note, and the buttons to answer it](docs/images/desk-review.png)

The screenshots come from a demo vault with made-up notes.

## Connect an agent

Give every agent its own user and token; never the admin token.

```bash
uv run kdx users add my-agent --role contributor   # read, notebook and hand-in; no decisions
```

The agent reaches the same functions over MCP (`POST /api/v1/mcp`), HTTP (`/api/v1/kb/*`) or the
CLI, and `kdx kb guide` tells it in plain words how to use the base. Setup, the notebook and the
search rules: [For agents](docs/agents.md).

## Documentation

| | |
| --- | --- |
| [How kdx-wiki works](docs/concepts.md) | the three layers, trust tiers, the modules and the flow of one change |
| [For agents](docs/agents.md) | the `kdx kb` API, the agent notebook, HTTP and MCP |
| [Running and maintaining a vault](docs/operations.md) | moving and backing up, bundles, official documentation, servers, the console |
| [Using it with Obsidian](docs/obsidian.md) | which folder to open and what to leave alone |
| [Configuration](docs/configuration.md) | every setting and what it may change |
| [Command reference](docs/cli.md) | every `kdx` command and the published exit codes |
| [Development](docs/development.md) | the spec-first method, checks and the status of every milestone |

The numbered specs in `specs/` are the detailed contract of each capability, and
`VERIFICATION.md` maps every acceptance scenario to its tests. Changes are listed in
`CHANGELOG.md`; how to contribute is in `CONTRIBUTING.md`.

## Security

Report a vulnerability privately (the repository's Security tab, "Report a vulnerability"),
never in a public issue. `SECURITY.md` names what counts and how to run kdx-wiki safely.

## License

MIT, see `LICENSE`. The kdx-core chassis it builds on is a separate project, also MIT.
