# 0039 — Obsidian compatibility: one front matter, inline tags, aliases, splitting big notes

A note in `wiki/` is plain, readable markdown in Obsidian, and editing it there must not break the
system. Obsidian is a human editor like any other: it may rewrite quotes, indentation and key order
in the properties, and it slows down and then fails on very large files.

## Decisions

1. **One front matter (option A).** The tier block is the `kdx-wiki:` key *inside the author's own
   front matter*, last among the properties. Earlier versions wrote a front matter of their own
   above the author's; that layout is still read, and `kdx trust migrate [--apply]` folds it.
2. **The bound hash is unchanged.** It covers the note with only the `kdx-wiki:` key removed (the
   "rest"). For a note labelled by an earlier version the rest is byte-identical, so every tier,
   state and attestation reads exactly as before the migration. Editing the author's properties or
   the body makes the tier stale, as before; reformatting the `kdx-wiki:` key does not.
3. **Reading is tolerant.** Quotes around values, any indentation, any key position, CRLF. A block
   that cannot be trusted (unknown key, bad hash, duplicate) is still named `TRUST_FRONT_MATTER_INVALID`,
   never guessed. A note that only starts with `---` and has no `kdx-wiki:` key has no block.
4. **Inline `#tag`** in the prose count as tags (after whitespace, not in code, headings, URLs,
   entities or pure numbers). **`aliases`** are link targets: `[[Alias]]` resolves to the note that
   declares it, but a file called like the alias always wins, and a tie is left unresolved.
5. **Splitting** (`kdx layout split --path P [--max-bytes N]`): a preview prints a plan id bound to
   the note's exact bytes; `--apply-plan ID --actor NAME` writes it through the transaction spine.
   Cuts are at headings (a level deeper when a section is still too big; at blank lines outside a
   code fence when there are no headings), small neighbours are packed together, and every part is an
   exact slice of the original. Parts are new Bronze notes in a folder named after the note with
   `part_of`; the original becomes an index (title and introduction, `## Parts` with wikilinks), so a
   Gold label on it reads as stale until a human attests the new bytes. Internal `#anchor` links are
   counted in the plan (`internal_links`) but not rewritten.
   The parts go in batches of `max_operations`, the index last. The index replaces exactly the bytes
   the plan was cut from (`base_hash` of the plan, not of the live file at the last step), so a note
   saved while the parts were written reads as stale and is never overwritten. When a step fails, the
   parts already written are deleted by compensating transactions (only while they still hold the
   bytes the split wrote); the result names them in `rolled_back`, and any it could not take back in
   `left_behind`. A file that cannot be read where a part goes is `LAYOUT_MOVE_TARGET_EXISTS`.

## Reason codes

No new codes: the split reuses `LAYOUT_PLAN_PREVIEWED`, `LAYOUT_PLAN_STALE`, `LAYOUT_REPAIRED`,
`LAYOUT_NOTHING_TO_REPAIR`, `LAYOUT_MOVE_TARGET_EXISTS`, `LAYOUT_MOVE_NOT_REVIEWED`; the migration reuses
`TRUST_REPORTED`, `TRUST_TIER_CURRENT`, `TRUST_TIER_UNCHANGED`.

## Not verified here

Obsidian itself was never run. Open: how the Properties panel shows a nested `kdx-wiki` key, and whether
Obsidian rewrites it when another property is edited.

## Big notes: manual by default, automatic on request (added)

- The limit is `large_note_bytes` in `contracts/retrieval.json` (now **512 KB**); config
  `modules.layout.split_bytes` can only tighten it. Parts are at most `min(200 KB, limit / 2)`.
- `modules.layout.split_mode`: **`manual`** (default) or `auto`.
  - `manual`: `kdx layout split --scan` writes nothing, lists every big note with its plan id and the
    exact command and exits 30 (a human must decide); `kdx kb health` shows the same with `plans`.
  - `auto`: the daemon (every 15 minutes) and `kdx layout split --scan` split big notes nobody has
    vouched for (tier Bronze). **Silver and Gold notes and every official document are never changed
    by the system**; they stay listed for a human. A person can split all of them with
    `--scan --apply --actor NAME`. A split the system made on its own runs as transaction mode
    `automatic` (a person's split is `reviewed`), so its receipts never claim a review that did not
    happen and `kdx undo` can take each step back (index first, then the parts).
- Each part carries `title: "Parent: Section"`, `part`, `parts`, `previous`, `next`, `part_of` and a
  first line `> Part 2 of 6 of [[Parent]] · previous: [[…]] · next: [[…]]`, so a reader (or an agent that
  only sees the body) can walk the parts; the parent is an index with a `## Parts` list.
- Derived files the system writes follow the same size rule on their own, without asking: shard
  caches, chunked corpus plans and corpus registrations (`<id>.d/`), `catalog.N.json`, `index.N.md`.
