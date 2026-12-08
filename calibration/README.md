# Calibration data

Files for `tools/calibrate.py`, which measures which retrieval settings (embedder, vector length, pieces
per note, reranker) work best on your own models. Spec: `specs/0043_embeddings_rerank.md` and
`specs/0044_calibration.md`.

```bash
export ASSAY_EMBED_URL=http://HOST:PORT/v1/embeddings ASSAY_RERANK_URL=http://HOST:PORT/v1/rerank
export ASSAY_EMBED_MODEL=your-embedding-model ASSAY_RERANK_MODEL=your-reranker
uv run python tools/calibrate.py --language en          # the default set
uv run python tools/calibrate.py --language sk --matrix quick
```

Nothing in your vault or configuration is touched. The tool builds a throwaway vault, prints a table and a
suggested `kdx.local.yml` snippet; you copy it if you agree.

## What is here

- `corpus/` 14 short original notes about a home lab (networks, backups, ZFS, power, a GPU server, an
  incident). They are written for this project and free to use. Some answers sit deep inside longer notes, so
  cutting notes into pieces can be tested.
- `golden/en.json` the default set: 36 questions, each with the note that answers it and a kind
  (`keyword`: words of the note appear in the question; `paraphrase`: they do not; `deep`: the answer is in
  the second half of a longer note).
- `golden/sk.json` the same 36 targets asked in Slovak, over the same English notes. Asking in one language
  over documents in another is a common real situation, and plain keyword search finds nothing in it
  (measured: 0.0), so it shows clearly whether an embedder is needed. It is marked `"in_score": false`, so
  the one score of `tools/search_eval.py` leaves it out.
- `golden/sk-native.json` Slovak questions over the Slovak notes in `corpus-sk/`.
- `golden/agent-en.json`, `golden/agent-sk.json` questions as an agent asks them ("where is…", "how do I
  run…"), paraphrases and bare keywords (kind `agent`, `paraphrase`, `keyword`).
- `golden/none.json` questions the notes cannot answer (Slovak and English); the right answer is nothing.
- Every answerable question also names its `answer`: a phrase of its note. `tools/search_eval.py --context`
  checks that `kb context` hands that phrase over.

## Using another language

The questions are the only part that depends on language; the notes can stay English (cross-language
retrieval is then tested) or be translated too.

1. Copy `golden/en.json` to `golden/<code>.json` and change `"language"`.
2. Translate each `"q"`. Keep `"id"`, `"path"` and `"kind"` unchanged. A language model does this well in
   one pass; read the result, because a question that gives away the answer's exact words turns a
   `paraphrase` into a `keyword`.
3. Run `uv run python tools/calibrate.py --language <code>`.

Translations for more languages may be added to this folder later; contributions are welcome.

## Your own data

- `--corpus DIR` calibrates on your own notes. With `--golden FILE` the questions are yours (same JSON shape).
  Without one, `--self-questions 40` makes questions from sentences inside your notes: weak (the words are in
  the note) but free, and good enough to compare settings.
- `--degrade light|heavy` makes the notes worse on purpose (lowercase, no markup, typos, missing words, web
  page leftovers) to see how much a model forgives. On the bundled set, with the model used in development,
  heavy damage lowered keyword search from 0.83 to 0.69 MRR while the embedder stayed at 0.97.
