# Command reference

## Commands

Every command answers with the same envelope — a verdict, its exit band, and the reasons
that explain it — in tagged lines or with `--json`.

| command | what it does |
| --- | --- |
| `kdx vault status [--json]` | report the layer contract, the state roles, and what is missing |
| `kdx vault init [--json]` | create missing fixed layer roots; never moves or merges one |
| `kdx reasons list [--json] [--severity S]` | list the registered reason codes |
| `kdx reasons show CODE` | show one code: severity, message, next action |
| `kdx selfcheck bundle [--json]` | re-hash every pinned contract file and report drift |
| `kdx selfcheck stamps [--json]` | report the kit/schema/protocol/policy stamps and any mismatch |
| `kdx source capture PATH [--supersedes ID] [--origin O] [--language C] [--json]` | register captured material by identity; idempotent, drift refused |
| `kdx source list [--json]`, `kdx source show SOURCE_ID` | read the durable source records |
| `kdx scan [--json]` | one deterministic pass over the capture layer: fingerprint and classified difference, zero writes |
| `kdx preflight [--json]` | the change gate: exits 10 no_work, 11 work_required, 12 blocked |
| `kdx assign issue [--json]` | freeze and issue the next work contract: 11 issued/current, 10 no_work, 12 blocked |
| `kdx assign current [--json]` | report the open contract: 11 current, 10 none, 40 stale |
| `kdx assign show ASSIGNMENT_ID`, `kdx assign list [--json]` | read the durable work contracts |
| `kdx propose FILE\|- [--json]` | submit one semantic proposal: 0 accepted, 30 held, 20 fatal, 40 stale |
| `kdx proposals show PROPOSAL_ID`, `kdx proposals list [--json]` | read the durable typed proposals |
| `kdx review sync [--json]` | open cases from durable truth: 31 queued, 10 nothing to review, 12 blocked |
| `kdx review renew [--json]` | the console's button: `sync`, ending with 0 when the queue is current |
| `kdx proposals collect [--json]` | the console's button: `robot`, ending with 0 when the agents' notes are filed |
| `kdx review list [--json]`, `kdx review show CASE_ID [--json]` | read the cases, their evidence, and whether they are stale |
| `kdx decide CASE_ID --action A [--revision N] [--etag E] [--field K=V] [--actor NAME] [--note TEXT] [--json]` | one typed decision on an exact revision: 0 recorded, 40 stale, 20 refused |
| `kdx apply DECISION_ID [--json]` | apply what a human decided, through a journal: 0 applied or replayed, 40 stale, 30 held, 20 refused, 12 blocked |
| `kdx promote PROPOSAL_ID [--json]` | the bounded automatic promotion path; refused while `promotion_mode` is `reviewed` |
| `kdx undo TRANSACTION_ID [--json]` | compensate an automatic promotion: 0 compensated, 42 refused, 20 no receipt |
| `kdx journal show TRANSACTION_ID`, `kdx journal list`, `kdx journal health [--json]` | read the journals; `health` names interrupted ones without touching them |
| `kdx receipt show RECEIPT_ID`, `kdx receipt list [--json]` | read the terminal proof: verdict, changed flag, and the hash each target ended at |
| `kdx recover [--json]`, `kdx recover show [--json]` | finish or compensate interrupted journals: 0 recovered, 10 nothing, 41 conflict, 20 unreadable journal |
| `kdx index rebuild [--json]` | recompute every derived view from durable records: 0 rebuilt, 10 already current (zero writes), 20 invalid |
| `kdx index status [--json]` | do the views match durable truth? 0 current, 10 stale, 20 invalid; zero writes |
| `kdx lint [--json]` | knowledge-layer integrity: 0 clean, 11 findings, 20 unreadable note; zero writes |
| `kdx sweep [--json]` | finish what a human already authorized: 0 applied or replayed, 31 action required, 10 nothing, 12 blocked; zero model and zero memory calls |
| `kdx policy show [--json]` | the effective envelope: limits, retention classes, promotion mode, the automatic budget left; 0, or 12 when the contract bundle drifted |
| `kdx policy check [--files N] [--notes N] ... [NAME=VALUE ...] [--json]` | does an intended scope fit? 0 within scope, 30 exceeded (a route to Review, naming the limit, the limit, and the attempt), 20 an unregistered limit name |
| `kdx access list [--json]` | the registered collections, their authority modes, intents, and protections |
| `kdx access check INTENT PATH [--tag T] [--actor automation|human] [--json]` | one answer for one intent: 0 allowed, 30 held by a protection, 20 refused, unregistered, or ambiguous |
| `kdx access explain INTENT PATH [--tag T] [--actor ...] [--json]` | the rule that answered, and the plain statement that it grants nothing (0) |
| `kdx human render [CASE_ID] [--surface WHO] [--json]` | project review state into editable notes: 0 rendered or already current, 10 nothing open, 41 another surface holds the case, 20 unknown case |
| `kdx human show CASE_ID [--json]` | how the note stands against the case: 0 current, 10 absent, 40 stale, 20 tampered or unreadable; zero writes |
| `kdx human edit CASE_ID [--surface WHO] [--actor NAME] [--action A] [--json]` | capture the allowlisted fields structurally and record one typed decision through the canonical path: 0 recorded, 10 no changes, 40 stale, 41 locked, 20 tampered, unallowed field, or closed case |
| `kdx human lanes [--json]` | the open cases grouped into the derived lanes with counts and any contract breach (0, or 10 when nothing is open) |
| `kdx human locks [--json]`, `kdx human lock CASE_ID --surface WHO`, `kdx human unlock CASE_ID --surface WHO` | who holds which case, and which locks the case moved under: 0, 41 conflict, 20 unknown hold |
| `kdx layout check [--json]` | look at the vault as one plain folder and report, writing nothing: 0 intact, 11 findings, 12 two folders claim one role, 20 a foreign marker |
| `kdx layout repair --preview [--json]`, `kdx layout repair --apply PLAN_ID [--actor NAME] [--json]` | name the repair actions and their plan id, then run exactly those actions: 0 previewed or repaired, 10 nothing to repair, 20 refused, 40 the plan id no longer matches |
| `kdx layout repairs [--json]` | read the durable repair records (0, or 10 when none exist) |
| `kdx layout notes [--json]` | the knowledge tree from the notes themselves: paths, hashes, creation roots, and the user's topic folders (0, or 10 when empty) |
| `kdx layout reorganize --from PATH --target PATH [--actor NAME] [--json]` | queue one reviewed move of a knowledge note: 31 queued, 10 nothing changes, 20 a path rule refuses |
| `kdx trust report [--json]` | every knowledge note's tier, whether it still matches its bytes, and its four provenance legs; writes nothing: 0, 10 no notes, 20 an unreadable trust contract |
| `kdx trust attest [--path PATH ...] [--all] [--tier TIER] [--actor NAME] [--actor-kind KIND] [--apply PLAN_ID] [--json]` | preview an attestation over exact body hashes, then bind exactly that plan id: 0, 10 nothing named, 20 a machine asking for Gold or a malformed block, 40 a note moved after the preview |
| `kdx trust change --path PATH --tier TIER [--actor NAME] [--actor-kind KIND] [--json]` | raise or lower one note's tier through the transaction spine: 0, 10 already at that tier, 20 the ceiling or a malformed block |
| `kdx trust check [--json]` | re-open Review for every note whose tier no longer matches its bytes: 0 clean, 10 no notes, 31 drift queued, 20 an attestation record that breaks its schema |
| `kdx import preview --from PATH [--collection NAME] [--json]` | classify a corpus against the durable source records without writing a byte: 0 previewed with a plan id, 10 nothing importable, 31 oversized, 20 a missing path or one of the vault’s own layers |
| `kdx import apply PLAN_ID [--actor NAME] [--json]` | capture exactly the corpus that preview named and record it durably: 0 applied, 10 already registered by identity, 31 a collision or an oversized corpus queued, 20 no such plan, 40 a file changed after the preview |
| `kdx import list [--json]` | read the durable import ledger: plan id, collection, files, and sources per import (0, or 10 when nothing was imported) |
| `kdx triage plan [--cluster ID] [--lane LANE] [--kind TYPE] [--limit N] [--json]` | cluster the open cases by type, lane and folder, rank them by declared risk, and name the batch plan id: 0 planned, 10 nothing open or no such cluster, 20 an unreadable triage contract |
| `kdx triage apply PLAN_ID --action ACTION [--actor NAME] [--note TEXT] [--json]` | decide and apply every case in that batch on the exact revision the plan captured: 0 all landed, 10 this plan is already in the ledger, 31 partly landed, 20 an illegal action or no such plan, 40 the plan no longer matches the open cases |
| `kdx triage queue [--json]` | the bounded queue of cases that must be read one at a time, with why (0, 10, 31) |
| `kdx triage batches [--json]` | read the durable batch ledger: plan id, action, actor, and every decision and receipt per batch (0, or 10 when none exist) |
| `kdx machine review --from FILE [--json]` | carry a decision model’s verdict (accept / hold / reject, with model identity, confidence, and rationale) through the ordinary decision and transaction spine: 0 carried, 10 the reviewer is off or this verdict was already recorded, 20 a broken payload or a human-only case type, 31 held, disagreed, or over the model budget, 40 the case moved after the model read it |
| `kdx machine verdicts [--json]` | read the durable verdict ledger: model, verdict, confidence, rationale, and the decision, receipt, and tier each one produced (0, 10) |
| `kdx machine posture [--json]` | state plainly whether the reviewer is on, its ceiling, what it has done, and how many verdicts one run may still take (0) |
| `kdx corpus refresh --from FOLDER [--corpus NAME] [--adapter TYPE] [--json]` | classify a corpus into a declared documentation type, run its adapter, validate the output fail-closed, and show a classified diff: 0 planned with a plan id, 10 nothing real changed, 31 unclassifiable, ambiguous, mangled, or oversized, 20 an adapter that drifts from its declaration |
| `kdx corpus apply PLAN_ID [--actor NAME] [--json]` | capture exactly what that preview named, superseding the old captures by identity and recording the adapter and version: 0 applied, 10 this plan is already in the ledger, 20 no such plan, 40 the corpus moved after the preview |
| `kdx corpus list [--json]` | read the durable corpus registrations: type, adapter, version, the signals that classified it, and the source id per file (0, or 10 when none are registered) |
| `kdx corpus adapters [--json]` | read the declared documentation types and check that each implementation still matches its pinned declaration (0, or 10 when none are declared) |
| `kdx research status [--json]` | the research posture: packages on record, their states, claim counts, and the pinned bounds (0, 10 when none, 20 a record that breaks its schema) |
| `kdx research packages [--json]` | the durable package ledger with the generating model recorded as provenance (0, 10 none, 20 a broken record) |
| `kdx research intake --file FILE [--actor NAME] [--json]` | verify one research package against captured originals and record it as context: every anchor must appear verbatim in the source it cites, and the report body is captured with authorship origin `ai`: 0 recorded, 10 already on record, 20 no sources, an unregistered source, an unverified anchor, or a bound exceeded — nothing is written |
| `kdx research claims PACKAGE_ID [--json]` | each claim with whether its anchors verify; an unsupported claim is named (0, 10 no claims, 20 no such package) |
| `kdx research verify PACKAGE_ID [--json]` | re-check every anchor against the captures as they stand now: 0 verified, 40 a source changed and an anchor no longer verifies (the package is marked stale, nothing else changes), 20 no such package or an unregistered source |
| `kdx garden status [--json]` | the garden posture: plans on record with their states, operation and finding counts, and the pinned bounds (0, 10 when nothing needs gardening, 20 a plan that breaks its schema) |
| `kdx garden plan [--source-note PATH --target-note PATH --source SRC --why TEXT] [--json]` | compute the delta the knowledge layer shows, or take one explicit operation, and record a plan bound to the knowledge fingerprint: 31 planned, 10 nothing to garden, 20 an operation with no source or reason, a target outside the knowledge layer, or a bound exceeded |
| `kdx garden propose PLAN_ID [--json]` | open one Review case per operation, each independently decidable (31 queued, 10 already proposed, 20 no such plan) |
| `kdx garden children PLAN_ID [--json]` | each operation with its child case’s state and decision count (31 while a child is open, 0 when they are all decided, 20 no such plan or a broken record) |
| `kdx garden apply PLAN_ID [--actor NAME] [--json]` | apply each decided child through the transaction spine, each with its own transaction and receipt: 0 applied or partial, 31 a child with no decision, 40 the knowledge layer moved since the plan was computed, 10 a replay, 20 no such plan |
| `kdx garden lineage [--json]` | what the knowledge layer declares as lineage and which declarations do not resolve (0, 10 when nothing is declared) |
| `kdx interchange status [--json]` | the export posture: exports on record with their kinds and states, and the pinned bounds (0, 10 when nothing has been exported, 20 a record that breaks its schema) |
| `kdx interchange knowledge --dest PATH [--plan-id ID] [--json]` | preview the knowledge interchange bundle, or write it when the exact plan id from that preview is presented: 31 previewed with nothing written, 0 written outside the vault and recorded, 10 a replay, 40 the knowledge layer moved since the preview, 20 no destination, a destination inside the vault, an unknown plan id, or a bound exceeded |
| `kdx interchange provenance --dest PATH [--plan-id ID] [--json]` | the same ladder for the provenance export: per note the tier and whether its bytes still earn it, authorship origin, the verification events, and the ledger references — stated separately, never inferred (0, 10, 31, 40, 20) |
| `kdx interchange support [--dest PATH] [--json]` | the redacted support document: tier counts, case kinds and states, transaction and receipt tallies, reason-code tallies, and the contract bundle fingerprint — no note body, no vault path, no secret (0, 10 a replay) |
| `kdx interchange exports [--json]` | read the durable export ledger: kind, destination, state, and counts (0, 10 when nothing is on record, 20 a broken record) |
| `kdx automation status [--json]` | the automation posture: schedules by state, runs today, what is due now, and the pinned bounds (0, 10 when nothing is declared, 20 a record that breaks its schema) |
| `kdx automation schedules [--json]` | read the durable schedule ledger: cadence, task, ladder, bound, state (0, 10, 20) |
| `kdx automation declare --schedule NAME --cadence KIND [--interval SECONDS] [--task TASK] [--max-runs N] [--stop-on CODE] [--json]` | declare one schedule: 0 declared, 10 the identical shape again, 20 a bad name, an unknown cadence, an interval cadence without an interval, an undeclared task, an unpublished stop band, or an active name held by a different shape |
| `kdx automation retire --schedule NAME [--json]` | retire a schedule: 0 retired with the record kept on disk, 10 already retired, 20 unknown |
| `kdx automation due [--verdict V] [--json]` | which schedules are due now and the ladder a host should run: 0 due, 10 nothing due, 31 the preflight verdict is blocked so nothing starts, 20 a broken record |
| `kdx automation report --schedule NAME --run-id ID --exit-code CODE [--verdict V] [--changed] [--reason CODE] [--json]` | record one run the host reports: 0 recorded, 10 the same run id again, 31 the daily bound exceeded so the schedule paused, 20 unknown schedule, paused schedule, unpublished band, or a missing run id |
| `kdx automation next --exit-code CODE [--json]` | the next action and commands a host should take for a published exit band (0, 20 an unpublished band or a trigger table that names one) |
| `kdx automation ticks [--json]` | read the recorded runs, newest first: source, band, verdict, and whether the knowledge base changed (0, 10, 20) |
| `kdx learn status [--json]` | the learning posture: guidance in force, candidates on record, stale fixtures, and the pinned minimum evidence and guidance bound (0, 10 when nothing is in force, 20 a record that breaks its schema) |
| `kdx learn guidance [--json]` | the guidance in force in the editorial contract, each entry citing the change that wrote it (0, 10 none) |
| `kdx learn propose --text TEXT --decision DECISION_ID [--decision ...] [--actor NAME] [--json]` | turn reviewed decisions into one candidate change: the fixtures are hash-verified, the minimum evidence must be met, widening text is refused, and the candidate opens one `learning_change` Review case: 31 queued, 10 insufficient evidence or already proposed, 20 refused |
| `kdx learn changes [--json]` | the durable change ledger with its fixtures and states (0, 10 none, 20 a broken record) |
| `kdx learn activate CHANGE_ID [--plan PLAN_ID] [--confirmed] [--actor NAME] [--json]` | the guarded activation: with no plan id it runs a zero-write preview and prints the plan id bound to the live editorial hash (31); with the exact plan id and `--confirmed` it writes one guidance entry and applies the case (0); a second activation is a replay (10); a fixture or editorial drift makes it stale (40); no approve on the case, or no confirmation, is refused (20) |
| `kdx learn reject CHANGE_ID [--actor NAME] [--json]` | reject a candidate on its own Review case through the ordinary decision path (0, 10 already rejected, 20 the decision was refused) |
| `kdx learn undo CHANGE_ID [--actor NAME] [--json]` | compensation: restore the recorded previous editorial bytes, only while the live bytes still match the recorded after-hash (0 restored, 10 not activated, 41 a human edited the contract since, 20 refused) |
| `kdx memory readiness [--json]` | an honest, sanitized declaration: the provider name, that the kit holds no credential, how many memory calls this process actually made, and the published bound (0, 10 when no provider is declared) |
| `kdx memory recall --file FILE [--invoker NAME] [--json]` | record what the host recalled: each item is classified `used`, `ignored`, or `blocked` (an item that asks for authority is blocked and confers nothing), the excess over the bound is dropped and named: 0 recorded, 10 the provider returned nothing, 20 recall before the deterministic scan |
| `kdx memory episodes [--json]` | every recalled item with its disposition, why, and the recall it came from (0, 10 when none, 20 a record that breaks its schema) |
| `kdx memory ack --episode EPISODE_ID [--action ACTION] [--actor NAME] [--json]` | acknowledge what the host did about one episode; the recall record is never rewritten or deleted: 0 recorded, 0 already recorded (a replay), 20 no recall names that episode |
| `kdx memory import --file FILE [--actor NAME] [--json]` | bring exported memory back in as captured material under `raw/memory/`, registered by source identity with origin `external`: 0 imported, 10 those bytes are already captured, 20 an envelope that breaks its schema |
| `kdx language status [--json]` | the canonical language, the allowed set, the glossary, the renderings and their state, the recorded migrations, and foreign sources (0, 10 when the layer holds nothing, 20 a canonical language the contract does not allow) |
| `kdx language sources [--json]` | captured sources whose language differs from canonical, each with how it routes to synthesis: `direct` or `translate` (0, 10 when none) |
| `kdx language projections [--json]` | the derived renderings with the model that produced each and whether it is `current`, `stale`, `superseded` or `retired` (0, 10 when none, 20 a record that breaks its schema) |
| `kdx language translate --path PATH --into LANG (--text TEXT or --text-file FILE) --model NAME --model-version VERSION [--invoker NAME] [--actor NAME] [--json]` | render one note into another language and record the model: 0 rendered, 10 those bytes are already rendered in that language, 20 no model, a malformed model, an unknown language, no such note, or a glossary term the rendering dropped |
| `kdx language glossary [list|add|remove] [--term TERM] [--lang LANG=TERM] [--actor NAME] [--json]` | keep terminology consistent: list the entries, fix a term (repeat `--lang` per language), or release one (0, 10 nothing to release, 20 a malformed or duplicate entry) |
| `kdx language switch --to LANG [--actor NAME] [--json]` | preview a canonical-language migration and open its Review case, writing no knowledge: 31 queued, 10 already canonical, 20 an unknown language or more notes than one plan may carry |
| `kdx language switch-apply PLAN_ID [--actor NAME] [--json]` | record the migration that plan named and mark what it supersedes: 0 applied, 10 already recorded, 31 no decision yet, 20 no such plan, 40 the notes moved or the configuration diverged after the preview |
| `kdx retire queue --path PATH [--reason TEXT] [--actor NAME] [--json]` | queue one retirement as an ordinary Review case naming the note, its tier, its backlinks, and its retention class: 31 queued, 20 not a live note or a missing reason, 31 over the published bound |
| `kdx retire apply PLAN_ID [--actor NAME] [--json]` | move the note that plan named, through the transaction spine, once a human decided the case: 0 retired, 10 already in the ledger, 31 no decision yet, 20 no such plan, 40 the note moved after the preview |
| `kdx retire restore --path PATH [--actor NAME] [--json]` | compensate one retirement: the exact bytes back at the exact path, tier and attestation intact: 0 restored, 10 not retired, 41 the path is occupied, 42 the payload was purged, 20 a record that breaks its schema |
| `kdx retire purge [--plan PLAN_ID] [--apply] [--confirm-destructive] [--actor NAME] [--json]` | preview the deletion of retired payloads, then delete exactly that plan: 0 planned or purged, 10 nothing retired, 20 deletion not confirmed, 40 the plan no longer matches |
| `kdx retire list [--json]` | read the durable tombstone ledger: path, tombstone, tier, case, transaction, receipt, and state (0, 10 when none exist, 20 a record that breaks its schema) |
| `kdx layout upgrade [--apply PLAN_ID] [--actor NAME] [--json]` | without `--apply`, preview the declared version edge and its plan id; with it, run exactly that plan: 0, 10 already current, 20 no declared edge or too large a plan, 31 collisions left in Review, 40 stale plan id |
| `kdx layout rollback [--upgrade ID] [--apply PLAN_ID] [--actor NAME] [--json]` | preview and apply the hash-checked undo of one upgrade: 0, 10 nothing to roll back, 20 an unreadable record, 41 a file moved since the upgrade wrote it |

| `kdx contracts check` | the chassis hashes the declared files and exits 3 on drift |
| `kdx config check` / `kdx doctor` / `kdx modules list` | chassis gates over this project |
| `kdx run --once` | boot, one lifecycle tick, clean stop |

## Published exit bands

Hosts automate against these; the chassis passes 4–125 through unchanged and owns 0–3,
130, and 143. The bands are declared in `contracts/exit_bands.json`, mirrored by the
`ExitBand` enum, and pinned by tests.

| band | name | meaning |
| --- | --- | --- |
| 0 | `DONE` | the operation completed; durable work is receipted |
| 10 | `NO_WORK` | nothing changed: zero model calls, zero memory calls, no state written |
| 11 | `WORK_REQUIRED` | a bounded work contract was frozen and issued |
| 12 | `BLOCKED` | interrupted transaction, contract drift, or stale human input |
| 20 | `VALIDATION_FAILED` | fatal validation failure; the knowledge base is unchanged |
| 21 | `CONTRACT_DRIFT` | a pinned contract file changed without re-pinning |
| 30 | `HELD` | valid but gated: routed to Review — the dominant outcome, not an error |
| 31 | `QUEUED` | a review case awaits a human decision: a terminal success for an agent turn |
| 40 | `STALE` | the decision did not name the current revision; nothing was touched |
| 41 | `CONFLICT` | recovery refused to overwrite post-crash human edits |
| 42 | `UNDO_REFUSED` | result hashes no longer match; newer content is preserved |
| 50 | `ENVIRONMENT` | the environment or the ledger is invalid; no domain work attempted |

[Back to the README](../README.md)
