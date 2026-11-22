# 0040 — Persistent, disposable caches for search and for the projections

A new process (every `kdx` call is one) used to read, parse and tokenise every note before it could
answer: ~3 to 7 s for ~870 notes, and `kdx run --once` over ~2800 notes took ~36 s because the note
list was rebuilt nine times, hashing each file and resolving every path.

## Rules

0. **No file the system writes passes 512 KB** (400 KB per chunk; the published limit is `large_note_bytes`). A cache or derived file that would grow with the vault
   is split into many small files instead (see 2, 3, 5, 6). A single note can still be bigger than the limit
   when its author made it so; `kb health` reports those and `kdx layout split` cuts them.
1. Both caches are **derived and disposable**. They live under `var/` (never `data/`), are never an
   authority, and deleting them changes no answer, only the time. A cache that cannot be read or
   written is treated as empty; a write failure is swallowed.
2. **Saved search index** (`var/retrieval/index-<layer>/<xx>.json`, 256 shard files chosen by the hash
   of the note path, `domain/shards.py`). Per note: signature (mtime_ns, size, `seen`), content hash,
   the parsed parts (title, tags, headings, summary, aliases) and the word bag. A note whose signature
   matches and was quiet for 2 s (`RACY_NS`) is rebuilt **without reading the file**; its text is read
   lazily when a snippet, a section or a link scan needs it. Otherwise the file is parsed and the bag
   is reused only when the content hash matches. A shard holds a key of the code version and field
   weights; another key means an empty shard. Only shards with a changed note are rewritten.
   `kb find` therefore writes only this disposable folder (like the vector store).
3. **Note facts** (`var/cache/notes/<xx>.json`, same sharding): `{sig, seen, hash, bytes, title,
   links, error}` with the same quiet-file rule. `knowledge_notes` and `unreadable_notes` share one
   `os.scandir` walk (symlinks not followed) and build paths as strings instead of resolving each.
4. Writes are atomic and happen only when something changed.
5. **Corpus plans** (`var/corpora/plans`): a plan whose `rows` pass ~600 KB keeps the small rest in
   `<id>.json` and the rows in `<id>.d/<generation>/NNNNN.json`; `load_plan` puts them back together.
   The same applies to the **durable** corpus registrations (`cp-*.json`, list `files`). One write
   puts its chunks in a fresh generation folder named by the hash of their bytes; the head, which
   names the generation and that hash, is replaced last, and older generations are removed after.
   A crash at any point leaves either the old head with its untouched chunks or the new head with
   complete new ones, never a mix. Chunks that do not hash to the head's value make the record
   broken (not a shorter list): `kdx doctor` (`corpus-records`, `CORPUS_RECORD_INVALID`) and
   `kdx kb health` name it instead of the corpus silently disappearing. Records chunked before
   generations (chunks directly in `<id>.d/`) still read. A bundle carries a chunked record whole
   (spec 0038) and the receiving vault saves it chunked again.
6. **Catalog projection**: `catalog.json` is compact and continues in `catalog.2.json`, `catalog.3.json`
   … once it would pass ~700 KB; each part is a complete catalog under the pinned schema. Obsolete
   parts are removed on rebuild. `index.md` continues in `index.2.md`… the same way.

## Measured (870-note docs vault, 2800-note real vault, this machine)

| What | Before | After |
| --- | --- | --- |
| `kb find` cold (870 notes) | 6.6 s | 3.3 s (parsing and trust tier lookup remain) |
| `kdx run --once` (2800 notes) | 36 s | 5 s |

What is still paid on a cold start: reading and parsing every note (the body is part of the parsed
note), and the trust tier lookup. A lazy body would remove the first; it is a larger change.
