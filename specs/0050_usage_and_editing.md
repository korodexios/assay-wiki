# 0050 — Usage, small edits, one search for everything

Status: implemented in 0.10.0.

## Why

The audit of 2026-12 looked at a vault agents had used every day for seven weeks, and at a first
installation. Notes were rewritten whole for one changed line; `kb context` answered "empty" where
`kb find` found the note; three pages of mirrored documentation were enough to hide an agent's own
note; a model server that was off made a semantic search time out; every release made the open
Review cases stale; nobody could say which questions stay without an answer.

## Rules

- **U-1 Small edits.** `kb edit PATH --old TEXT --new TEXT` changes one passage of the agent's own
  note. The old text must stand in the body exactly once. The result is a new version that
  supersedes the one before (spec 0042 N-11): history, identity and the gate hold.
- **U-2 A retired path names its successor.** `kb read` and `kb edit` of a superseded note answer
  `replaced_by` with the live path, however many versions later.
- **U-3 Usage.** Every `find`, `context` and `read` through the command, HTTP or MCP leaves one line in
  `data/usage/YYYY-MM.jsonl`: when, who, the question, how many answers, the first notes shown. It
  stays on the machine, is out of git, keeps six months, and `modules.retrieval.usage_log: false`
  turns it off. A line that cannot be written is dropped; the answer is never delayed or refused for it.
- **U-4 What it is for.** `kb usage` (operator) and the screen Usage show the questions whose latest
  answer was empty, the notes opened most, the notes nobody met and the notes too large for a small
  model. It proposes nothing and changes nothing.
- **U-5 Lanes.** In a search without filters mirrored documentation gives up places, never the wiki's
  own notes: up to `notebook_fallback_below` of them are always shown when they match, and when there are
  fewer, the notebooks join. A note that answers more of the question's words than the best documentation page
  stands before it (among equals documentation leads, spec 0037); a ranking made by a model keeps its order. `kb context` packs both lanes and labels notebook pieces as `kb find` does.
- **U-6 A model that is off.** The question is embedded first. When that fails, the search answers
  lexically with `RETR_SEMANTIC_UNAVAILABLE` and searches of the next minute do not ask the model.
  `tools/embed.py` and `tools/rerank.py` give up after one second when nothing listens there.
- **U-7 Releases do not make cases stale.** The fingerprint a case is bound to covers every contract
  and the schema, protocol and policy versions, not `kit.json`, which only names the release.
- **U-8 A first run is green.** `vault init` also marks the role folders, and `doctor` counts only
  findings that are wrong.
- **U-9 Links.** In the console a Markdown link or `[[Name]]` opens the note it names: by file, alias or a title
  only one note has. Any other address stays words.
- **U-10 Held is not done.** A button whose command can end with HELD has its own sentence for it.

## Reason codes

`RETR_EDITED` (a passage changed), `RETR_EDIT_INVALID` (not your note, or the old text does not stand
in it exactly once), `RETR_USAGE` (the report of U-4).
