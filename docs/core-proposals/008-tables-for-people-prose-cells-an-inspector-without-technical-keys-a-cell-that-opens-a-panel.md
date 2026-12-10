# 008 - Tables for people: prose cells, an inspector without technical keys, a cell that opens a panel

Status: proposed     Date: 2026-12-09     Raised in: assay-wiki
Issue: (not sent)

A project does not edit the core. When the core is wrong or missing something, the
agent writes this note and carries on with a workaround that names it:
`WORKAROUND(core-proposal 008)`. Nothing leaves this machine until the owner runs
`kdx proposal send 008`, which shows the exact text first.

## Problem
Three table behaviours get in a person's way: a text cell collapses line breaks, so prose must use `code` (monospace, boxed); clicking a row puts every field of the row into the inspector, including technical ones a button needs (ETag, revision); and a cell cannot open another panel ("go to Review").

## Where it showed up
assay-wiki Review: the proposed text is shown with kind `code`; clicking a row shows etag and revision in the inspector; Notes -> Problems says "open Review and press Approve" as text instead of a link. web_console/static/shell.js cellNode default, renderTable row onclick -> renderInspector(Object.entries(row)).

## Proposed change
(1) Cell kind `prose`: wrapped text that keeps paragraphs, clipped with "more". (2) `inspect = ["what", "who"]` (or `inspect = false`) on a table: which row keys the inspector shows. (3) Column kind `open` with `opens = "review:cases"`: the cell becomes a link to that area and panel.

## Why it belongs in the core
Any project that lists human-written text or carries ids a button needs but a person should not see.

## Impact
New cell kinds and one optional table key; backward compatible.

## Workaround until then
assay-wiki uses `code` for the proposed text and writes "open Review in the console" in words.

## Status after korodexios-core 0.11.1 (2026-12-10)
Partly answered: `technical` and the built-in patterns fold ids, ETags and revisions under "Technical details" in the Details and the inspector (assay-wiki 0.4.0 shows a case's words first and its record folded, the separate "Technical details" panel is gone). Still open: the inspector names fields by their keys (`what`, `who`, `opened_at`), not by the column labels; a prose cell kind (the proposed text is still a `code` box); a cell that opens another panel.

## Implementation offered
none
