# 0044 — Calibration: the kit finds out what to set, a person confirms it (stage 3 built)

Extends 0043. Goal: someone who installs assay-wiki against their own model server should not have
to know dimensions, prefixes, batch sizes or whether their server can hold two models. The kit
measures, shows a plan and writes `kdx.local.yml` only when told to. Idea taken from
`local-rag-system` (`rag model setup --probe`, golden set, one variable at a time, plan before apply).

## Rules

- **C-1 A plan first, nothing without a person.** `kdx kb calibrate` measures and prints a plan
  (what it found, what it would set, why). `--apply` writes the configuration through the same path
  as the console settings (`kdx.local.yml`, never widening a published limit). Search never
  calibrates by itself.
- **C-2 Discover, then ask only what cannot be measured.**
  1. The endpoint comes from `--url` / `ASSAY_*_URL` or one question. The model list is read from
     `/v1/models`; a router is recognised by `/props` (`role: router`, `max_instances`).
  2. Models are proposed by name and capability (`--embeddings`/`embedding` in the args, `rerank` in
     the name) and confirmed by the person; `--yes` takes the proposal.
- **C-3 Probe, don't assume.** For each model: it answers; vector dimension; largest input that is not
  silently cut (growing text, compared to the token count the server reports); seconds to first answer
  (cold) and per batch (warm); the best batch size from a short sweep (8, 16, 32, 64) that does not
  slow down; whether the server cuts a shorter vector (`dimensions`) or the kit must (`embedder_dim_use`,
  measured as in 0043 `kb models --probe`); whether an instruction prefix changes the vectors.
  Reranker: relevant above irrelevant, seconds per 20 candidates.
- **C-4 Serial or parallel is a question with a safe default.** If the server is a router with
  `max_instances: 1`, or both models are behind one endpoint, the answer is *serial* and it is not
  asked (parallel would only make the server swap models). If the two models are on different
  endpoints, the person is asked: *serial* (default; one at a time, lowest memory) or *parallel* (the
  embedder and the reranker may run together; the lock is then per endpoint). `modules.retrieval.model_mode`.
- **C-5 GPUs belong to the server.** The kit never picks a GPU. It only reports what the server says
  (`--main-gpu`, `--n-gpu-layers`, `--sleep-idle-seconds` from `/v1/models` args) and warns when the
  server never releases memory. Choosing GPUs is a llama-server setting.
- **C-6 Quality is measured on the person's own notes.** Questions come from, in order: a golden file
  the person gives (`calibration/golden.yml`: question → expected path), or, free and weak but fair,
  notes' own titles and headings as questions with the note as the answer. Metrics: recall@5, MRR,
  seconds per query. Matrix, one variable at a time against a fixed baseline (lexical → +embedder →
  +reranker; dimension full/1024/512; pieces 1/2/4; query prefix on/off). Rule of choice from
  local-rag-system: the cheapest setting within one point of the best recall@5. Settings that change
  the store fingerprint are compared only after `kb embed` rebuilt it (plan shown, costs shown).
- **C-7 The result is a record, not a guess.** `var/models/profile.json` keeps each value with its
  origin (`declared | probed | asked | default`), the date, the server's model list hash and the
  measured numbers. `kb health` warns when the server's models changed since (fingerprint drift) and
  names the command to re-calibrate. The profile is disposable; the configuration it produced is not.
- **C-8 Idle models are the server's job, with an optional nudge.** llama-server routers sleep a model
  after `--sleep-idle-seconds` and free its GPU memory even though the list says `loaded`. The kit
  does not unload anything by default. `modules.retrieval.model_unload_url` (empty by default) may
  name a router endpoint the kit calls once after a model phase (llama.cpp router: `POST /models/unload`
  with `{"model": name}`); a failure there is ignored.
- **C-9 Distribution.** `kdx kb calibrate --auto --url http://HOST:PORT/v1` is the non-interactive path
  for an installer; it never asks and applies nothing unless `--apply`. Output is the usual envelope.

## Stages

1. `kb models --probe` grows into the C-3 probes (batch sweep, input limit, prefix effect) and
   `profile.json`.
2. `kb calibrate` plan: discovery, C-4 decision, C-3 results (no quality yet), `--apply`.
3. Quality: golden file or self-made questions, the matrix of C-6.
4. Optional unload (C-8) after the router API is verified on the real server.

## Status (2026-11-07)

- Verified on llama.cpp b11867: `POST /models/unload` with `{"model": name}` answers `{"success":true}` and the
  router then lists no model as loaded.
- Stage 3 exists as `tools/calibrate.py` with the bundled corpus and golden sets in `calibration/`
  (English default, Slovak second; the same 36 targets). `kdx kb calibrate` (stages 1, 2, 4) is not built.
- Known limit: the bundled corpus has 14 notes, so recall@5 saturates and MRR decides. A larger corpus
  with more look-alike notes is needed before the numbers separate settings well.

## Open questions for the owner
- Parallel mode only makes sense with two endpoints; is that a case you want to support at all?
