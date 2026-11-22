# 0029 — Canonical language, translation projections, and the glossary

## Scope

English is the default canonical language of authored knowledge, switchable per vault.
Captured sources keep the language they arrived in. Translation is a **derived projection**:
a model-attributed rendering that helps a human read, never a second truth, never a rewrite
of canonical content, sources, or provenance. Switching the canonical language is a
**reviewed migration behind a plan id**, not a silent rewrite.

This layer is dormant by default: the language module is disabled in kdx.yml, and a disabled
language layer performs zero scan, zero proposal, and zero interface work — no CLI command,
no diagnostic, no folder, no record.

## Inputs

- modules.language.canonical — the configured canonical language, validated against the
  allowed set in contracts/language.json. Configuration is human-owned: the kit never edits
  kdx.yml.
- Live knowledge notes (wiki/**.md) as the layout layer sees them, and source identities with
  their recorded language.
- A translation payload supplied by the host: the rendered text, the model name and version
  that produced it, and the invoker. The kit makes no model call of its own.
- A glossary entry: one canonical term plus the term to use in each language.

## Outputs

- data/translations/<language>/<note path> — the rendered text, marked derived.
- data/translations/records/tr-<16>.json — the projection record: note path, language, the
  note hash it was rendered from, the model, the glossary fingerprint, the invoker, and the
  version stamps.
- data/glossary/gl-<16>.json — glossary entries.
- data/language/ls-<16>.json — recorded language migrations.
- var/language/plans/<64 hex>.json — disposable previews binding a preview to its apply.
- An ordinary Review case of kind language_switch for every migration.

## State

| State | Meaning |
| --- | --- |
| current | a projection whose note hash and glossary fingerprint still match live state |
| stale | the note changed, or the glossary the projection was rendered under changed |
| superseded | a projection of a language that is no longer canonical |
| retired | a note has a tombstone, so its projection is no longer readable knowledge |

## Reason codes

| Code | Severity | When |
| --- | --- | --- |
| LANG_CANONICAL_CURRENT | success | the canonical language already is the requested one |
| LANG_CANONICAL_UNKNOWN | error | the configured canonical language is not in the allowed set |
| LANG_TARGET_UNKNOWN | error | the requested target language is not in the allowed set |
| LANG_NOTHING_TO_SHOW | info | nothing has been rendered, defined, migrated or found foreign yet |
| LANG_SAME_LANGUAGE | info | the note is already in the requested language: nothing to render |
| LANG_NOTE_ABSENT | error | no live knowledge note at that path |
| LANG_TRANSLATED | success | a derived projection was written with its model recorded |
| LANG_TRANSLATION_STALE | warning | a projection no longer matches the note or the glossary |
| LANG_MODEL_REQUIRED | error | a translation arrived with no model identity |
| LANG_MODEL_INVALID | error | the model name or version is malformed |
| LANG_GLOSSARY_CONFLICT | warning | the rendering dropped or contradicted a glossary term |
| LANG_GLOSSARY_DUPLICATE | warning | an entry for that canonical term already exists |
| LANG_GLOSSARY_INVALID | error | a glossary entry broke its pinned schema |
| LANG_GLOSSARY_UNKNOWN | info | no entry names that canonical term |
| LANG_PLAN_UNKNOWN | error | no preview carries that plan id |
| LANG_PLAN_STALE | warning | the notes changed after the preview |
| LANG_SWITCH_QUEUED | success | a migration preview is ready and a case is open |
| LANG_SWITCH_HELD | review | the migration has no human decision yet |
| LANG_SWITCH_APPLIED | success | the migration is recorded and prior projections are marked |
| LANG_SWITCH_REPLAYED | info | that migration is already recorded |
| LANG_SWITCH_CONFIG_DIVERGED | warning | the configured language no longer matches the plan |
| LANG_RECORD_INVALID | error | a durable record broke its pinned schema |
| LANG_SOURCE_FOREIGN | info | a captured source's language differs from canonical |
| LANG_GLOSSARY_CURRENT | success | the glossary entry is in force |
| LANG_SCOPE_EXCEEDED | warning | more notes need a language migration than one plan may carry |

## Exit bands

| Band | Command | When |
| --- | --- | --- |
| 0 | status, glossary list, sources, projections | something to report |
| 0 | glossary add, glossary remove, switch-apply | the durable change happened |
| 0 | translate | a projection was written |
| 10 | status, list, sources, projections | nothing to report |
| 10 | translate | the note is already in that language |
| 10 | glossary remove | no entry names that term |
| 10 | switch-apply | that migration is already recorded |
| 20 | any | a contract, schema, model-identity, glossary, or plan failure |
| 31 | switch | a preview is ready and a Review case is open |
| 31 | switch-apply | the case has no decision yet |
| 40 | switch-apply | the notes changed, or the configuration moved, after the preview |

## Invariants

1. **A translation is a projection, never canonical.** It is written under
   data/translations/<language>/, carries derived: true, and is never placed in the knowledge
   layer. Canonical notes, sources, and provenance are never rewritten by it.
2. **The model is recorded, and it is provenance, not authority.** A projection without a
   model name and version is refused. The invoker is recorded too, and confers nothing.
3. **A projection is bound to what it rendered.** It names the note hash and the glossary
   fingerprint it was rendered under; either moving makes it stale, and a stale projection is
   reported as stale rather than silently refreshed.
4. **The glossary keeps terminology consistent.** Every glossary term present in the source
   body must appear in the rendering as that language's term; a rendering that drops or
   contradicts one is refused and nothing is written. A glossary edit invalidates the
   projections that were rendered under the previous glossary.
5. **A language switch is reviewed and plan-bound.** switch writes nothing but a disposable
   preview and an ordinary Review case; switch-apply needs the decision, the unchanged note
   hashes, and a configuration that still matches the plan target. The kit never edits
   configuration itself.
6. **Sources keep their own language.** A source whose language differs from canonical is
   reported as foreign and routed through the translation layer before synthesis; the kit
   never mixes two languages inside one canonical note.
7. **Dormant means zero work.** With the language module disabled it is not loaded: no CLI
   command, no diagnostic, no folder created, no record written, and the run reports the same
   module set as before.

## Acceptance scenarios

- **L-1.** A vault with one Gold note and canonical en: translate --into de with a model
  writes data/translations/de/..., records the model and the note hash, and leaves the note
  byte-identical.
- **L-2.** The same note is edited: the projection reports stale; nothing is rewritten.
- **L-3.** A translation with no model identity is refused (LANG_MODEL_REQUIRED, 20) and
  writes nothing.
- **L-4.** A glossary entry engine to Maschine is added; a German rendering that says Motor
  is refused with LANG_GLOSSARY_CONFLICT naming the term; the corrected rendering is
  accepted. Editing the entry afterwards marks the accepted projection stale.
- **L-5.** switch --to de writes no knowledge change, opens a language_switch case, and
  returns 31. switch-apply before a decision returns 31; after the human approves and the
  configuration is moved, it records the migration (0), marks the prior canonical projections
  superseded, and leaves every note byte-identical.
- **L-6.** switch-apply when modules.language.canonical no longer matches the plan returns 40
  with LANG_SWITCH_CONFIG_DIVERGED; a second apply of the same plan id returns 10 with
  LANG_SWITCH_REPLAYED.
- **L-7.** A captured source recorded in de against a canonical en vault is reported foreign
  and routed through the translation layer; the canonical note is not rewritten.
- **L-8.** With the layer disabled, kdx language status is not a command, kdx doctor names no
  language check, kdx run --once loads the same modules as before, and no data/translations
  folder appears.
- **L-9.** A projection record edited so it breaks its schema makes kdx language projections
  refuse (20) and kdx doctor report an error.

- **L-10.** A glossary term is a whole word in any script (an accented neighbour letter makes it
  part of a longer word). A failed translation write restores the projection that was valid
  before the attempt instead of deleting it.
