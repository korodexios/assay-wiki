# 0046 — Agents use the knowledge base over MCP, without operator rights

## Purpose

Agents (Claude Code, Cursor, n8n, any MCP client) use the knowledge base as their memory with one
client entry and their own token. Until chassis 0.8.1 the chassis `mcp` module could not do this
safely (every CLI-derived tool needed at least operator; chassis request 17), so
assay-wiki shipped its own stdio/HTTP bridge, `assay_wiki.mcp_bridge`. Since 0.8.1 (2026-11-22) the
chassis server does it, and the bridge is deleted (history: git, commit before its removal).

## Rules

- **A-1 The chassis serves MCP.** `mcp` is enabled with `modules.mcp.role: contributor` (`kdx.yml`).
  Transports: `POST /api/v1/mcp` (Streamable HTTP, the token's role decides) and `kdx mcp serve`
  (stdio, capped at `modules.mcp.role`).
- **A-2 Reads and the notebook only.** The `kb` group and its reads (`find`, `context`, `docs`,
  `health`, `guide`, `read`, `map`, `related`) are `role="viewer"`; `submit`, `note`, `retire`,
  `promote` are `role="contributor"`; `models` and `embed` stay operator. A contributor sees the
  twelve `kb_*` tools and the chassis' read-only `kdx_health`, `kdx_logs`, `kdx_config`,
  `kdx_metrics`, nothing else: no review decision, apply, undo or trust (`tests/test_mcp_roles.py`).
- **A-3 A token writes as its user.** On the rpc/MCP path, as on the HTTP routes, a named user's
  token is its own agent name: `--agent` may be left out, another name is `RETR_AGENT_INVALID`.
- **A-4 One user per agent, no secret in the client entry.** `kdx users add NAME --role
  contributor|viewer`, token in `~/.config/assay-wiki/NAME.token` (0600). The Claude Code entry is
  `{"type": "http", "url": "http://127.0.0.1:8765/api/v1/mcp", "headersHelper":
  "ASSAY_WIKI_TOKEN_FILE=... python -m assay_wiki.kb_client --headers"}`; the helper prints the
  token header at connect time. Never give an agent `core.ipc.token` (the admin `owner`).
- **A-5 A result is not an error.** Every root command declares `outcome_codes` (chassis
  0.10.0): 10 NO_WORK, 11 WORK_REQUIRED, 30 HELD, 31 QUEUED. Over MCP such a code returns
  without `isError` and with `outcome` set to its name; the tool description lists them. 12
  BLOCKED and the bands 20-59 stay errors (`tests/test_mcp_outcomes.py`).

## Helper client (`assay_wiki.kb_client`)

- **K-1 Token from the environment.** `ASSAY_WIKI_TOKEN`, or the file `ASSAY_WIKI_TOKEN_FILE` names.
  The token is never printed except by `--headers`, never part of an error.
- **K-2 Only to the named URL.** `get(route, args, env)` reads `ASSAY_WIKI_URL` (default
  `http://127.0.0.1:8765`) `/api/v1/kb/<route>`: no proxy from the environment, a redirect is an
  error and never followed; a 404 with a verdict ("nothing found") is an answer, not an error.
- **K-3 `--headers`** prints `{"X-Kdx-Token": ...}` for a client's `headersHelper`; exit 1 without
  a token, 2 on other arguments.

## Memory reminder hook

- **H-1 Context before the answer.** `python -m assay_wiki.kb_hook` is a Claude Code `UserPromptSubmit`
  hook (`~/.claude/settings.json`). It reads the prompt, calls `kb_context` and prints at most three
  citable `path:line - text` pieces. Prompts shorter than 20 characters ask nothing.
- **H-2 Lexical search is AND.** One odd word empties a query, so the hook tries the longest words
  together, then one by one (at most three), and stops at the first hit.
- **H-3 Never blocks.** A missing token, an unreachable daemon or bad input prints nothing and exits 0.
  Each call has 1.2 s, so the full query and three fallbacks fit the hook's 6 s timeout.
  Only named errors are caught (`KbError`, `OSError`, `ValueError`; A-06 forbids a blanket except).
- **H-4 Weak matches are dropped.** A hit of the full query is shown; a hit of a single fallback
  word is shown only when that word is in the note's path or heading. Scores do not separate good
  from random hits, so the hook does not use them.
- **H-5 Only full matches (2026-11-22).** Search ranks a note that matches only part of a query,
  so a hit of the full query could be any note with one common word ("core"). A `kb_context` piece
  carries its `matched` terms; the hook shows a piece only when they cover every word of the attempt
  (folded, split like the index: "llama.cpp" is `llama` + `cpp`). A single fallback word must be a whole
  word of the path, heading or title; under `wiki/corpora/` (third-party docs, where nearly every
  word is in some heading) only of the path.
