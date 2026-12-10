# 007 - Attention where the person looks: counts on side-list entries, card tones by threshold

Status: proposed     Date: 2026-12-09     Raised in: assay-wiki
Issue: (not sent)

A project does not edit the core. When the core is wrong or missing something, the
agent writes this note and carries on with a workaround that names it:
`WORKAROUND(core-proposal 007)`. Nothing leaves this machine until the owner runs
`kdx proposal send 007`, which shows the exact text first.

## Problem
A count that asks for a person can only be shown on an area's ribbon icon (`badge`) and on a Home card. Inside the area, the side-list entry of the panel that holds the work has no count, and a card cannot turn orange for "more than zero": `tones` match exact values only.

## Where it showed up
assay-wiki: the Review icon shows 1, but the entry "Waiting for your decision" in the side list does not, nor does "Agent notes not yet filed". The Home card "Waiting for your decision" can be grey at 0 but not orange at 1, 2, 3 ... (kernel/ui_extras.py _card: tones by exact value). The Home card "Problems: 0 errors, 2 warnings" does not say what or where.

## Proposed change
(1) `badge = "/api/v1/..."` on a panel and on a `[[ui.sections]]` entry, drawn beside its side-list entry. (2) Tones by threshold on cards and chip columns, e.g. `tones = { "0" = "muted", ">0" = "warn" }`. (3) The Problems card opens a list that names each warning's module and links to the area that can fix it.

## Why it belongs in the core
Any project with work queues: a person looks where the count is.

## Impact
Optional keys; backward compatible.

## Workaround until then
assay-wiki shows waiting work as a node with a warn tone at the top of its side-list tree (`/api/v1/review/tree`) and as a Home card without the orange tone.

## Status after korodexios-core 0.11.1 (2026-12-10)
Mostly answered: a panel's `counts` route puts a bubble beside its side-list entry and the area adds them up (assay-wiki 0.4.0 removed its tree workaround and the area `badge`). Still open: a card's `states` match exact values only, so "Waiting for your decision" is grey at 0 but not orange at 1, 2, 3; and the Problems card does not name what or where.

## Implementation offered
none
