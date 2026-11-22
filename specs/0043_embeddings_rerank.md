# 0043 — Embeddings and rerank: optional models, one at a time, vectors in small files

Extends 0037 R-9. Inspired by `local-rag-system` (profile of a model, fingerprint of a collection,
plan before an expensive change, serial use of a router that holds one model). Nothing here is on by
default: with no command configured the system is lexical and does zero model work (rule 36).

## Why

0037 R-9 works but has four limits, found by reading the code and by a live run against a llama-server
router (`Qwen3-Embedding-8B.i1-Q6_K` 4096 dimensions, `Qwen3-Reranker-4B.i1-Q6_K`, one model resident at a time):

1. All vectors sit in one `var/retrieval/vectors.json`, read whole on every semantic find. One 4096-float
   vector is ~80 KB as JSON, so ~2800 notes are ~200 MB, against rule 0 of spec 0040 (no file over 512 KB).
2. Only the first `embedder_chars` (1500) of a note is embedded: a long page is represented by its start.
3. There is no reranker.
4. Nothing orders the two models. A router with `max_instances: 1` unloads one to load the other, so two
   finds at the same time would make it swap back and forth.

## Rules

- **E-1 Models are commands, the kit makes no network call.** As in R-9 the operator names a local command
  (no shell) for each model: `embedder_command` (stdin `{model, texts}` -> stdout `{vectors}`) and the new
  `reranker_command` (stdin `{model, query, documents}` -> stdout `{scores}`, one number per document,
  higher is better). `tools/embed.py` and the new `tools/rerank.py` talk to an OpenAI-style server.
- **E-2 Off unless configured, and a rerank is asked for.** `find --semantic` uses the embedder;
  `find --semantic --rerank` (API `semantic=1&rerank=1`) also reranks. `--rerank` without a configured
  reranker, or a reranker that fails, leaves the previous ranking and adds `RETR_RERANK_UNAVAILABLE`.
  `modules.retrieval.rerank_default: true` makes `--semantic` imply `--rerank`.
- **E-3 Strictly one model at a time.** A find first finishes every embedder call (notes, then the query),
  then calls the reranker. The whole model phase of a request holds a named advisory lock
  (`paths.lock("retrieval-models")`, OS-level, released by a crashed process) so concurrent finds, `kb embed`
  and `kb models` take turns instead of making the router swap. A busy lock waits `model_lock_seconds`
  (contract, default 120) and then gives up with the lexical answer and `RETR_MODEL_BUSY`.
- **E-4 The vector store is a function of the model and the notes, in small files.** Vectors live in
  `var/retrieval/vectors-<layer>/<xx>.json` (`ShardStore`, 256 shards). A vector is stored as base64 of
  little-endian float32 (4096 floats ~ 22 KB, not 80 KB). The store key is the **fingerprint**
  `sha256([model, dim, use_dim, chars, chunks, document prefix])`: another fingerprint reads as an empty
  store, so vectors of two models are never mixed. A shard must stay under 400 KB: with 4096-dimension
  vectors that is ~18 chunks per shard, so the shard name is the first TWO hex digits of the key hash
  when the store is small and grows to three when a shard would pass the limit (`oversized` stays empty;
  a test proves it for 4096-dimension vectors).
- **E-5 Shorter vectors are an explicit, measured choice.** `embedder_dim_use` (0 = full) keeps the first N
  coordinates and normalises (Matryoshka). It is part of the fingerprint. `kdx kb models --probe` measures
  whether the model tolerates it (mean cosine shift of overlapping sentences) and only reports; it never
  switches anything.
- **E-6 A long note is several chunks.** A note is cut at headings, then at paragraphs, into pieces of at
  most `embedder_chars` characters, at most `embedder_max_chunks` per note (contract, default 4; 1 keeps
  today's behaviour). A note's semantic score is its best chunk. Each chunk is embedded with the title in
  front. The cache key is note path + file hash + chunk number.
- **E-7 Instructions are configuration, not code.** `embedder_query_prefix` and `embedder_document_prefix`
  (default empty) are put in front of the query and of each chunk (Qwen3 wants
  `Instruct: <task>\nQuery: <text>` on the query only). Both are part of the fingerprint.
- **E-8 A find never blocks for minutes.** At most `embedder_new_per_find` (contract, default 64) chunks are
  embedded inside a find. Notes still without vectors are simply not in the semantic ranking; the answer says
  `RETR_SEMANTIC_PARTIAL` with `{covered, total}`. `kdx kb embed` (plan: how many chunks, batches, estimate)
  and `kdx kb embed --apply` fill the store in bounded batches and can be interrupted and resumed.
- **E-9 Reranking sees the best passage.** The top `rerank_candidates` (contract 20, at most 50) of the
  fused ranking are sent as `title + best chunk` (cut to `rerank_chars`, 1500). The final order is the
  reranker's score; the hit keeps its lexical/semantic ranks and gets `rerank_score`. Documents ranked
  below the candidates keep their order after them. Tier and docs boosts (R-13, R-14) are applied
  **before** the candidates are chosen, never after: a model cannot be talked into outranking policy.
- **E-10 The kit says what it is using.** `kdx kb models` shows, without calling a model, whether each
  command is configured, the model names, the fingerprint, the coverage of the store, and the lock state;
  `--probe` calls each model once (embedder: dimension and a sanity pair; reranker: a relevant document must
  score above an irrelevant one) and reports `ok / degraded / unreachable`. `kb guide` and `kb health` name
  the same facts (coverage below 100 % is a warning with the command to fix it, never an error).
- **E-11 Reading writes nothing that matters.** Vectors and the lock file are disposable state under `var/`;
  deleting them changes time, not answers. The model text is never trusted: scores are numbers, anything else
  is a failed call. Text in notes that talks to a model is only embedded, never obeyed (rule 36).

## Contract (contracts/retrieval.json, re-pin)

New keys: `embedder_max_chunks` 4, `embedder_new_per_find` 64, `rerank_candidates` 20, `rerank_max_candidates` 50,
`rerank_chars` 1500, `model_lock_seconds` 120, `rerank_timeout_seconds` 120. Config can tighten, never widen.

## Configuration (kdx.local.yml)

```yaml
modules:
  retrieval:
    embedder_command: "python tools/embed.py"
    embedder_model: "Qwen3-Embedding-8B.i1-Q6_K"
    embedder_dim_use: 0
    embedder_query_prefix: ""
    embedder_document_prefix: ""
    reranker_command: "python tools/rerank.py"
    reranker_model: "Qwen3-Reranker-4B.i1-Q6_K"
    rerank_default: false
```
Environment of the tools: `ASSAY_EMBED_URL`, `ASSAY_RERANK_URL`, `ASSAY_EMBED_KEY` (never printed).

## Reason codes

| code | severity | meaning |
| --- | --- | --- |
| RETR_SEMANTIC_PARTIAL | info | only part of the notes have vectors yet; `kdx kb embed --apply` fills the rest |
| RETR_RERANK_UNAVAILABLE | warning | reranking was asked for but no reranker answered |
| RETR_MODEL_BUSY | warning | another process holds the model lock; the answer is the previous ranking |
| RETR_EMBED_PLAN | info | the plan of an embedding run |
| RETR_EMBED_DONE | success | the vector store was filled (or already complete) |
| RETR_MODELS | info | the state of the embedder and the reranker |

## Commands

`kdx kb find ... [--semantic] [--rerank]`, `kdx kb embed [--layer L] [--apply] [--limit N]`,
`kdx kb models [--probe]`. API: `GET /api/v1/kb/find?...&rerank=1`, `GET /api/v1/kb/models` (viewer).

## Stages (each ends green: ruff, mypy strict, pytest, pin, VERIFICATION.md)

1. Vectors: fingerprint, base64 float32 shards, `embedder_dim_use`, prefixes, partial answer, `kb embed`.
2. Reranker: `tools/rerank.py`, `reranker_command`, the model lock, `--rerank`, `kb models`.
3. Chunks: `embedder_max_chunks`, best-chunk score, chunk text to the reranker.
4. Live evidence against the router; measured numbers go to VERIFICATION.md.
