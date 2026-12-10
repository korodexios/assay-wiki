# 010 - The console after a person acts: counts, the inspector and the row at once

Status: proposed     Date: 2026-12-10     Raised in: assay-wiki
Issue: (not sent)

A project does not edit the core. When the core is wrong or missing something, the
agent writes this note and carries on with a workaround that names it:
`WORKAROUND(core-proposal 010)`. Nothing leaves this machine until the owner runs
`kdx proposal send 010`, which shows the exact text first.

## Problem
After a person presses a row button or sends a row form, the console shows the old world for a while: the bubbles keep their count until the next 15-second round (`COUNTS_MS`), and the inspector keeps the row as it was before the action (state "waits for you" after the case was closed).

## Where it showed up
assay-wiki 0.4.0 Review on a demo vault (core 0.11.1, Playwright): Reject with a reason closed the case, the table redrew it as closed at once, but "Review" and "Waiting for your decision" kept the bubble 1 and the inspector still showed `status: waits for you`. web_console/static/shell.js refreshCounts runs on the interval and on visibilitychange only; the inspector is filled on a row click.

## Proposed change
(1) Ask the count routes again right after a command started from the console finishes, and when a `refresh_on` event of a panel with `counts` arrives. (2) When a table reloads, refresh the inspector from the row with the same first-column key (or clear it when the row is gone).

## Why it belongs in the core
Every project with work queues: a person who just answered something reads a stale bubble as "it did not work" and presses again.

## Impact
Renderer behaviour only; no new keys. Backward compatible.

## Workaround until then
None in the code: the counts are right on the server at once (assay-wiki reads which notes are filed on every request), the bubble catches up within 15 seconds.

## Implementation offered
none
