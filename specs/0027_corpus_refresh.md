# 0027 — Corpus refresh: declared versioned adapters, fail-closed validation, classified diff

Upstream documentation is rarely in capture format. A captured corpus can be refreshed: the
host supplies the new version, the kit classifies the corpus into a documentation **type**, runs
the **declared adapter** for that type, validates the output against the capture contract, and
shows a bounded classified diff — content changes versus formatting-only changes. Nothing is
ingested that the contract cannot vouch for, and the previous capture stays authoritative until
a human applies the refresh.

The kit makes no network call. A refresh is a **recorded capture action**: the source locator
and the capture stamp are recorded, and file mtimes are never trusted as evidence.

## Inputs

- A refreshed corpus folder the host places where the kit can read it.
- 'contracts/adapters.json': the declared documentation types — each with its version, file
  extensions, structural markers, dialect probes, and the transformations it is allowed to
  perform. Adapters are part of the hash-pinned bundle: an implementation that no longer matches
  its declaration is a contract failure, not a bug to work around.
- The durable corpus registrations in 'data/corpora/': which corpus came from where, which type
  and adapter version classified it, and which source ids hold it.
- Optional human choice '--adapter TYPE', the resolution of a held classification.

## Outputs

- A zero-write preview: the classification (type, adapter, version, the signals that decided
  it), and per file 'unchanged | formatting_only | content_changed | new | removed', plus the
  plan id that binds the preview to its apply.
- On apply: new captures through the identity layer (a changed source supersedes its previous
  capture; the old record is never rewritten), one durable refresh record, and an updated corpus
  registration naming the adapter and version that produced every capture.
- On apply of a **content change**: the review that change earns, opened through the ordinary
  spine. Every knowledge note whose recorded sources cite a superseded source id gets exactly one
  Review case (`drift`, reason `CORPUS_REOPENED`), deduplicated by the ordinary issue fingerprint —
  one case per note however many of its sources moved, with the evidence merged. The durable
  refresh record names the case ids it opened in `opened`; it is never a placeholder.
- Review cases when the corpus cannot be classified, when adapter output fails the capture
  contract, or when the corpus exceeds the published bound.

## Official documentation (`corpus apply --official`)

Documentation a human places as a corpus can be declared official. `corpus apply PLAN --official
--actor NAME --actor-kind human` is refused (`TRUST_HUMAN_REQUIRED`, before anything is captured)
unless a named human gives it. The trust layer then writes every Markdown capture into the
knowledge layer as `wiki/corpora/<corpus>/<path>` at Gold, origin `external`, bound to its bytes,
with one durable attestation record naming them all. Those notes read as `attested-corpus`, so no
machine or ordinary patch can revise them. A later refresh without `--official` that moves a source
rewrites the mirror note but keeps its old block, so it reads **stale** until a human applies the
plan again with `--official` (a new attestation; the old record is kept). Gold never describes
bytes the human did not see.

## State transitions

| Observation | Refresh outcome | Capture | Knowledge review |
| --- | --- | --- | --- |
| file bytes identical | 'unchanged' | none | none |
| bytes differ, normalized body identical | 'formatting_only' | none — the previous capture stays authoritative | none |
| normalized body differs | 'content_changed' | a new capture that supersedes the old | one `drift` case per knowledge note citing a superseded source id (`CORPUS_REOPENED`); the note's own tier is untouched until a human decides |
| file not in the previous corpus | 'new' | a new capture | as for any new source |
| file no longer present | 'removed' | recorded, never deleted | a drift signal through the ordinary spine |
| corpus matches no type, or two types equally | held (31) | none | a Review case naming the signals |
| adapter output fails validation | halted (31) | none | a Review case naming the file and the check |

## Reason codes

| Code | Severity |
| --- | --- |
| 'CORPUS_CLASSIFIED' | info |
| 'CORPUS_REFRESHED' | success |
| 'CORPUS_APPLIED' | success |
| 'CORPUS_NO_CHANGE' | info |
| 'CORPUS_FORMATTING_ONLY' | info |
| 'CORPUS_PLAN_REPLAYED' | info |
| 'CORPUS_REOPENED' | info |
| 'CORPUS_TYPE_UNKNOWN' | review |
| 'CORPUS_TYPE_AMBIGUOUS' | review |
| 'CORPUS_CONTENT_LOST' | review |
| 'CORPUS_LINK_BROKEN' | review |
| 'CORPUS_HELD' | review |
| 'CORPUS_SCOPE_EXCEEDED' | review |
| 'CORPUS_STALE' | warning |
| 'CORPUS_ADAPTER_MISMATCH' | error |
| 'CORPUS_ADAPTER_UNKNOWN' | error |
| 'CORPUS_NAME_INVALID' | error |
| 'CORPUS_PLAN_UNKNOWN' | error |
| 'CORPUS_RECORD_INVALID' | error |
| 'CORPUS_FETCH_UNDECLARED' | error |
| 'CORPUS_FETCH_FAILED' | error |
| 'CORPUS_FETCH_UNSAFE' | error |
| 'CORPUS_UPSTREAM_SAME' | info |

## Exit bands

| Band | Meaning here |
| --- | --- |
| 0 | the corpus was classified and a plan exists, or the plan was applied |
| 10 | nothing real changed: every file is unchanged or formatting-only, or this plan is already in the ledger |
| 20 | the adapter implementation drifted from its declaration, an unknown adapter was named, or no such plan exists |
| 31 | the corpus is held: unclassifiable, ambiguous, output failed the capture contract, or the corpus exceeds the published bound |
| 40 | the corpus changed after the preview: the plan no longer matches and nothing was written |

## Invariants

1. Adapters are declared, versioned, and pinned. The code registry must match the declaration
   exactly — type, version, and the transformation list — or the refresh refuses to run.
2. Classification is deterministic and stated. The signals that decided it are recorded with the
   capture, so the same corpus replays identically. A tie, or no type above the minimum score, is
   held for a human: the kit never guesses an adapter.
3. Adapter output is validated before acceptance, and validation fails closed:
   **link integrity** — a link means what markdown says it means, relative to the file that
   carries it; a target ending in a slash names a folder and is satisfied by any file inside
   it; a link into a dot-prefixed folder names what the corpus walk never reads, so the
   contract makes no claim about it; a link to a file of another kind (source code, a
   generated page) is not a claim about the corpus either, only links that could name one of its
   own documents are checked, and a link without an extension may name a page (`./guide` for
   `guide.md`) or a folder of pages, as documentation sites write them; a link that already points at nothing in the source is the author's loose end, so it is reported in the plan (`dead_links`) and never blocks, while a link the declared transformation itself broke (a wiki link that resolved by name in the source) holds the refresh — and **content preservation** — the words a file carries
   must be the same set before and after, so a declared transformation may reorder, duplicate,
   or restructure what it was declared to restructure but may never drop a word or invent
   one. Mangled content is never silently ingested.
4. A refresh never rewrites history. A changed source is a new capture that supersedes the old;
   the previous capture stays authoritative until a human applies the plan.
 4a. A refresh never leaves a captured file uncaptured. When the identity layer answers that the
   bytes just normalized are already held at another locator, the refresh registers **that**
   locator and removes the file it wrote in this same apply: the capture layer and the source
   records stay one-to-one, and the scan reports neither `SOURCE_NEW` nor `SOURCE_DUPLICATE`
   for anything a refresh touched.
5. Format-only change is not knowledge change: no capture, no review, no tier movement. Content
   change re-opens review through the ordinary spine — the corpus module opens no second review
   path, and unchanged items in an attested corpus keep their tier and their attestation.
   `CORPUS_REOPENED` is claimed only when a case was actually opened, and the refresh record names
   those case ids. A source moving never re-tiers a note by itself: the case is what a human
   decides, and the note keeps its bytes, its tier, and its attestation until that decision.
6. A plan id binds the zero-write preview to its apply. A replay names the original record; a
   corpus that moved after the preview makes the plan stale (40).
7. The corpus registration names source ids, never copies their content: there is no second
   store.

## Acceptance scenarios

- **D-1 a real change is classified and shown.** A refreshed corpus with one edited file, one new
  file, one reformatting-only file, and one removed file previews as exactly that (0), writing
  nothing but its own plan record.
- **D-2 apply captures by identity and the spine re-opens review.** Applying the plan captures the
  changed and new files, superseding the old captures, records the adapter and version, and the
  next preflight says 'work_required' naming the drift. Notes built from unchanged captures keep
  their tier and attestation.
- **D-3 formatting-only means no work.** A corpus whose bytes moved but whose normalized bodies did
  not answers 'nothing' (10) and captures nothing.
- **D-4 an unclassifiable corpus is held, and a human choice settles it.** A corpus that matches no
  declared type is held (31) with a Review case naming the signals; the same refresh with
  '--adapter TYPE' proceeds and records the human choice.
- **D-5 an ambiguous corpus is held.** Two types matching equally are held (31) naming both scores.
- **D-6 a drifted adapter declaration is refused.** Changing an adapter's declared version without
  changing the code refuses the refresh (20) with 'CORPUS_ADAPTER_MISMATCH'.
- **D-7 mangled output fails closed.** An unterminated frontmatter block that would swallow the
  body, or a wikilink that resolves to nothing, halts the refresh (31) naming the file and the
  check; the previous capture is still the authoritative one.
- **D-8 the plan id is consent.** Replaying an applied plan is a no-op (10) naming the original
  refresh; a corpus edited after the preview makes the plan stale (40) and writes nothing.
- **D-10 a refresh leaves no uncaptured file.** A corpus whose bytes are already held at another
  locator registers that locator and leaves no stray file in the capture layer: the scan over the
  raw layer afterwards reports neither `SOURCE_NEW` nor `SOURCE_DUPLICATE`.
- **D-9 a content change re-opens review for the notes that cite it.** Two changed files cited by
  one knowledge note open exactly one `drift` case for that note with both sources as evidence,
  `CORPUS_REOPENED` is emitted, and the refresh record names the opened case id. A note citing
  only unchanged captures earns no case.


- **D-10 the registration remembers the external bytes.** Each registered file carries
  `external_hash` (the hash of the bytes the corpus holds) beside `file_hash` (the hash of the
  normalized capture). A file the adapter rewrites is `unchanged` on the next refresh when the
  external bytes did not move; registrations without `external_hash` fall back to `file_hash`.

## Keeping documentation current (`corpus sync`)

The kit still makes no network call. The operator declares, in local configuration, how a corpus
is brought up to date:

```yaml
modules:
  corpus:
    sources:
      chassis-docs:
        check: ["python", "tools/docs_fetch.py", "--manifest", "docs.json", "--check"]
        fetch: ["python", "tools/docs_fetch.py", "--manifest", "docs.json", "--out", "{dest}"]
        commit: ["python", "tools/docs_fetch.py", "--manifest", "docs.json", "--commit"]
        timeout: 300
```

`kdx corpus sync NAME... | --all [--apply] [--force] [--actor X]`:

1. `check` (optional) is a cheap command. Exit 10 means upstream has not moved: nothing is
   downloaded (`CORPUS_UPSTREAM_SAME`, band 10). Exit 0 means it moved; anything else is
   `CORPUS_FETCH_FAILED`. `--force` skips the check.
2. `fetch` runs with `{dest}` replaced by a staging folder. Commands are argument lists, never a
   shell, with a time limit. The staging folder is emptied first and must be inside disposable
   state (default `var/corpora/<name>/incoming`); anything else is `CORPUS_FETCH_UNSAFE`.
3. What came back is an ordinary refresh: classification, declared adapter, validation, a
   classified diff, and a plan id. Only changed files are captured; unchanged files, and files
   that differ only in formatting, are left alone. A content change re-opens Review for the notes
   that cite it.
4. `commit` (optional) runs once the corpus really took that version (applied, or nothing real
   changed). It lets the fetcher remember what it saw, so a fetch that was only previewed, or
   whose apply failed, is not mistaken for "up to date" by the next `check`.
5. Without `--apply` the answer is the preview (band 0 with a plan id, or 10 when nothing real
   changed). With `--apply` the plan is applied immediately, **without** attesting anything: an
   official corpus whose sources moved reads stale until a human applies the plan with
   `--official` (the trust boundary of the section above is unchanged).

Commands are configuration the operator wrote, not request values; no network, shell or path
supplied by a caller is ever used.
