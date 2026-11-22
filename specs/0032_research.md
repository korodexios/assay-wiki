# 0032 — Research intake: context with mandatory anchors, never proof

## Purpose

A research package is a generated report: what a model read, what it concluded, and which
captured originals it says it quoted. It is the most seductive input in the system, because
it arrives already organized. The rule that makes it safe is narrow and absolute: a research
package is context, never proof. Only excerpts that verify verbatim against captured
originals may support a claim, and a package that cannot show them is refused whole.

The layer is dormant by default. Disabled, it is not loaded: no command, no diagnostic, no
folder, no record, zero scan and proposal work.

## Inputs

- A research package envelope: title, language, the model that generated it, the invoker,
  the report body, the sources it consulted, and the claims it makes with their anchors.
- The durable source ledger: the captured originals the anchors are checked against.
- The pinned research contract: folders, id prefixes, the bounds on sources, claims,
  excerpts, and body size.

## Outputs

- One durable package record (data/research/packages/rp-<16>.json) carrying its
  verification block and context_only: true.
- The report body captured as material (raw/research/<slug>.md) with authorship origin ai,
  so the report itself is reviewable like anything else.
- A verification report when anchors are re-checked later.

## Objects

Package — schema_version, package_id (rp-<16hex>, a pure function of the model, the body,
the sources, and the claims), title, language, model {name, version}, invoker,
generated_at, body, sources [{source_id, locator, hash}], claims [{claim_id, text,
anchors [{source_id, excerpt}]}], verification {verified_at, anchors [{claim_id,
source_id, offset, verified}], context_only}, state (current, stale), actor, stamps.

Anchor — one short excerpt attributed to one captured source. It supports a claim only if
it appears verbatim, whitespace-normalized, in that source's captured bytes.

## State transitions

intake -> current     (every anchor verified against the captured bytes)
current -> stale      (a captured source changed; an anchor no longer appears)
stale -> current      (re-verified after the source was re-captured)
intake -> refused     (no sources, an unregistered source, or an unverified anchor)

## Reason codes

| Code | Severity | Meaning |
| --- | --- | --- |
| RSRCH_READY | info | the research layer is loaded and its contract readable |
| RSRCH_EMPTY | info | no research package is on record |
| RSRCH_LISTED | info | the packages on record and their states |
| RSRCH_INTAKE | success | a package was verified and recorded as context |
| RSRCH_DUPLICATE | info | that package is already on record (a replay) |
| RSRCH_CONTEXT_ONLY | info | the package is context: it changed no knowledge |
| RSRCH_NO_SOURCES | error | the package names no captured source at all |
| RSRCH_SOURCE_UNKNOWN | error | a named source is not in the durable source ledger |
| RSRCH_ANCHOR_UNVERIFIED | error | an anchor does not appear verbatim in its source |
| RSRCH_NO_CLAIMS | warning | the package makes no claim: context with nothing to support |
| RSRCH_BODY_MISSING | error | the package carries no report body |
| RSRCH_MODEL_UNNAMED | warning | the generating model is not named: provenance is thin |
| RSRCH_PACKAGE_INVALID | error | the package does not answer its pinned schema |
| RSRCH_PACKAGE_UNKNOWN | error | no package has that id |
| RSRCH_VERIFIED | success | every anchor still verifies against the captured bytes |
| RSRCH_ANCHOR_STALE | warning | a source changed and an anchor no longer verifies |
| RSRCH_CLAIM_UNVERIFIED | warning | this claim has no verified anchor |
| RSRCH_LIMIT_EXCEEDED | warning | the package exceeds a pinned bound |
| RSRCH_RECORD_INVALID | error | a research record breaks its pinned schema |

## Exit bands

0 done, 10 nothing or a replay, 20 fatal: an invalid envelope, no sources, an unregistered
source, an unverified anchor, or a broken record, 40 a package went stale against live
captured bytes.

## Invariants

1. A research package never changes knowledge. It grants no authority, raises no trust
   tier, and applies nothing.
2. Anchors are verified against captured originals, never against the report's own prose.
   Verification is verbatim after whitespace normalization, and the offset is recorded.
3. The package fails closed. No sources, an unregistered source, or one unverified anchor
   refuses the whole package and writes nothing.
4. The report body is captured material with authorship origin ai, registered by source
   identity, and goes through ordinary Review like any other capture.
5. Idempotence: the same package re-intaked is a duplicate, one record, no re-capture.
6. Drift is a signal: a changed captured source makes the package stale, never silently
   re-verified.
7. Model and invoker identity are provenance and never authority; an unnamed model is
   recorded as a warning.
8. The bounds are pinned: sources per package, claims per package, excerpt length, and
   body size. Exceeding a bound is refused, never truncated.
9. Dormant by default: disabled, the layer does zero work and creates no folders.

## Acceptance scenarios

- R-1 A package whose anchors all verify: intake records it, captures the body with origin
  ai, and answers queued-free success (0) with context_only.
- R-2 A package with no sources is refused (20); nothing is written.
- R-3 A package naming an unregistered source is refused (20); nothing is written.
- R-4 A package whose anchor is paraphrased rather than quoted is refused (20) with the
  offending claim named; nothing is written.
- R-5 Re-intaking the same package is a duplicate (10), one record, one capture.
- R-6 Editing a captured source so an anchor disappears makes verify answer stale (40) and
  marks the package stale; the report body and the ledger are untouched.
- R-7 Re-capturing the corrected source and verifying again returns the package to current.
- R-8 A package with no claims is accepted as context with a named warning.
- R-9 A package over a pinned bound is refused (20) with the bound named.
- R-10 A disabled research layer is not loaded, answers no command, and creates no folder.
- R-11 A broken package record is a contract failure (20) and a doctor error.
