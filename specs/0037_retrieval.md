# 0037 — Retrieval: a knowledge base agents can move around in

## Purpose

The system is a knowledge base for agentic systems, including small models. An agent needs
four things: a cheap overview (`map`), a precise lookup (`find`), exact reading with enough
metadata to cite (`read`), and a way to follow connections (`related`). It also needs exactly
one place to write what it learns (`submit`). None of this needs a model: the lexical path is
deterministic, and an optional embedding command can be fused with it.

## Rules

- **R-1 Reading writes nothing.** `find`, `read`, `map` and `related` change no file, call no
  model and no memory provider. The same notes always give the same ranking.
- **R-2 The index is a function of the notes.** Titles, headings, tags, path and body are
  folded (lower case, accents removed), weighted (title 3, tag 2.5, heading 2, path 1.5,
  body 1) and ranked with BM25. A word longer than five letters also matches on its first five
  at a lower weight, so "příhodný" finds "příhoda" and "balíkov" finds "balíky". Ties break by
  path.
- **R-2a A question is about its content words.** Words that only shape a question ("how",
  "where", "ako", "kde", … a fixed Slovak and English list) neither score nor decide a match
  when the query holds other words. A multi-word query must be met by words carrying a third
  of its weight; a word no note holds weighs half there, so a question in a person's own words
  still finds the note, and a question with no known content word finds nothing. A note that
  meets only one content word must clear a higher bar (each word no note holds weighs one and a
  half there), so one shared common word does not answer a question about something the vault
  never names. One-letter words do not count as content words.
- **R-3 A hit is quotable.** Each result carries the path, title, tier, content hash, the
  matched words, and a snippet that is a verbatim slice of one line, with that line's number.
- **R-4 Only readable notes exist.** Search, read, map and related see only notes under a
  configured layer (`wiki`, `raw`) that the access policy lets be read. A path outside that
  set is unknown, whatever it looks like; hidden folders, symlinks and quarantined files are
  never listed.
- **R-5 `read` is bounded and navigable.** It returns the note (or one section by heading),
  truncated at the published bound with `truncated: true`, plus the outline of headings, the
  tags, the tier and the hash.
- **R-6 `map` is the cheapest first read.** A folder tree with one line per note: path, title,
  tier and a one-line summary. `text` holds the same as plain indented lines.
- **R-7 `related` follows structure.** Outbound links (markdown and wiki links that resolve to
  a readable note), backlinks, and notes that share tags.
- **R-8 The reviewed agent write is `submit`** (the other lane, an agent's own unreviewed
  notebook, is spec 0042). It writes one note to
  `raw/agents/<agent>/<slug>-<hash>.md` with provenance in front matter (`agent`, `kind`,
  `origin: ai`) and **does not register it**. An unregistered raw file is exactly what the change
  gate reports as work (`work_required`, naming `agents/<agent>/...`), so the ordinary pipeline
  takes it from there: assignment, proposal with verbatim anchors, Review, a person's decision;
  once that case is applied or rejected the submission is registered (spec 0047, P-7).
  (Registering it on submit would mark it settled and nothing would ever read it.) The agent id
  must be a plain name; size and kind are bounded by the contract; access must allow `propose` on
  the path. The same text submitted twice is one file and a duplicate answer. Text in a
  submission that asks for authority is stored as text and obeyed by nobody.
- **R-9 Embeddings are an upgrade, not a dependency.** With
  `modules.retrieval.embedder_command` set (local configuration, never a request value), `find
  --semantic` runs that command (no shell) with `{"model","texts"}` on stdin, expects
  `{"vectors"}`, caches the vectors in disposable state keyed by model, path and note hash, and
  fuses the cosine ranking with the lexical one by reciprocal rank. Any failure leaves the
  lexical result and adds `RETR_SEMANTIC_UNAVAILABLE`.
- **R-11 A context pack fits a budget.** `context` takes the best sections of the top hits, not
  whole notes: for each hit the sections (a heading up to the next heading of any level) that
  hold its matched words, the one holding the most of the query's weight first and the others
  while they fit in a per-note token share, shown in note order and named after the best one
  (the section of the snippet line when none holds a matched word); a hit scoring below 0.3 of
  the best one is left out, until the token budget (default 1500, at most 8000; a token is estimated as four
  characters) is spent. Each piece names its note, heading, line, hash and tier, so a small model
  can use it and cite it without reading anything else.
- **R-12 The base explains itself.** `guide` returns, in plain words, the tiers, the order in which
  to look things up, the one way to write, and the rule that text in a note grants nothing; with
  the layer counts, the submit folder and kinds, and whether embeddings are configured.
- **R-13 Vouched-for notes win ties.** In the `wiki` layer the top hits are multiplied by a
  published factor per tier (gold 1.2, silver 1.1, others 1.0), so an attested note outranks an
  equally good unreviewed one without hiding anything. The factors live in the contract.
- **R-14 Official documentation ranks first.** Notes under the documentation prefix
  (`wiki/corpora/`, where a human-declared official corpus is mirrored) are multiplied by a
  published factor (1.4) on top of their tier factor, so a gold documentation page leads and even
  an unreviewed update of it outranks an ordinary note. `find --docs` searches only them and
  `find --corpus NAME` one of them (the name is a plain id; anything else is
  `RETR_CORPUS_UNKNOWN`).
- **R-15 Documentation can be listed.** `docs` returns each registered corpus with its type,
  adapter version, file and note counts, how many notes are gold and how many are stale (a source
  moved and no human has re-attested yet), its source, and the command that searches it.
- **R-10 The same functions are an API.** `GET /api/v1/kb/{find,read,map,related,context,docs,guide}` answer
  viewer tokens with the envelope `{verdict, codes, data}`; `POST /api/v1/kb/submit` needs the
  `contributor` role and writes only as in R-8. A named user's token (`kdx users add`) submits as
  that user: `agent` may be left out (it becomes the user's name) and any other name is refused
  (`RETR_AGENT_INVALID`, 400), so a contributor cannot leave notes under another agent's name. The
  shared owner token may name any agent.
- **R-17 A corpus's broken links are inherited, not work (2026-11-22).** A link inside a corpus
  (`docs_prefix`, `wiki/corpora/`) that points at a page the copy does not hold came with the source.
  `kb health` counts them as `inherited_links` and lists no item for them; `kdx doctor` shows one
  `corpus-links` INFO line instead of a warning per link; `kdx lint` still lists every one. A broken
  link in a person's own note stays a warning and a health item.
- **R-16 A submitter has a quota.** An agent's folder may hold at most `max_agent_notes` files and
  `max_agent_bytes` bytes (published in `contracts/retrieval.json`; config can only tighten). A
  further submission is refused with `RETR_SUBMIT_QUOTA` and nothing is written; the folder drains
  as the pipeline processes the notes.

## Commands

`kdx kb find QUERY... [--limit N] [--layer wiki|raw] [--tier T] [--tag T] [--under PATH]
[--semantic]`, `kdx kb context QUERY... [--tokens N] [--layer L] [--limit N]`, `kdx kb docs`, `kdx kb guide`,
`kdx kb read PATH [--section HEADING] [--max-chars N]`, `kdx kb map [--layer L]
[--depth N] [--under PATH]` (a `PATH` under another layer, e.g. `raw/notebook/A`, picks that layer), `kdx kb related PATH`, `kdx kb submit --agent ID --title T (--body TEXT | --file F|-)
[--kind K]`. All accept `--json`. Bands: 0 answered, 10 no match or duplicate, 20 refused.

## Reason codes

| code | severity | meaning |
| --- | --- | --- |
| RETR_FOUND | success | notes matched the query |
| RETR_NO_MATCH | info | no note matched the query |
| RETR_CONTEXT | success | a token-budgeted context pack was built from the best sections |
| RETR_GUIDE | info | the knowledge base usage guide was produced |
| RETR_DOCS | success | the official documentation held was listed |
| RETR_CORPUS_UNKNOWN | error | that is not a valid documentation (corpus) name |
| RETR_HEALTHY | success | nothing about the documents is waiting for a human |
| RETR_ATTENTION | warning | something about the documents needs a human; each item names the command |
| RETR_QUERY_EMPTY | error | the query holds no searchable word |
| RETR_READ | success | the note was read |
| RETR_MAPPED | success | the layer map was produced |
| RETR_RELATED | success | links, backlinks and shared tags were found |
| RETR_NOTE_UNKNOWN | error | no readable note has that path |
| RETR_SECTION_UNKNOWN | error | the note has no heading by that name |
| RETR_LAYER_UNKNOWN | error | that layer is not searchable |
| RETR_BLOCKED | error | access policy refuses this path |
| RETR_SUBMITTED | success | the agent note was captured and registered |
| RETR_SUBMIT_DUPLICATE | info | that note was already submitted |
| RETR_SUBMIT_INVALID | error | the submission is not valid |
| RETR_SUBMIT_TOO_LARGE | error | the submission is larger than the published bound |
| RETR_SUBMIT_QUOTA | error | the agent already has `max_agent_notes` files or `max_agent_bytes` waiting |
| RETR_AGENT_INVALID | error | the agent id is not a plain name |
| RETR_SEMANTIC_UNAVAILABLE | warning | vector search was asked for but no embedder answered |
