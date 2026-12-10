# 004 - Row actions a person can use: ask for a reason, show only where they apply

Status: proposed     Date: 2026-12-09     Raised in: assay-wiki
Issue: (not sent)

A project does not edit the core. When the core is wrong or missing something, the
agent writes this note and carries on with a workaround that names it:
`WORKAROUND(core-proposal 004)`. Nothing leaves this machine until the owner runs
`kdx proposal send 004`, which shows the exact text first.

## Problem
A table row action can only run a command with arguments taken from the row. It cannot ask the person for a text (the reason for a rejection), and it is drawn on every row, also where it cannot apply (Approve on a case that is already done).

## Where it showed up
assay-wiki Review (spec 0048): the Reject button cannot ask why, so a second panel "Reject with a reason" exists, a form the person must find. Approve and Reject stay on applied and closed cases; pressing them only answers CASE_NOT_OPEN. web_console/static/shell.js renderTable: actions.forEach draws every action on every row and calls runCommand with rowArgs only.

## Proposed change
Two optional keys on a row action:
- `ask = { note = "Why?" }`: before running, the renderer asks for each named argument (one line or a textarea), and an empty answer cancels unless `optional = true`.
- `when = { state = ["open", "stale"] }`: the action is drawn only on rows whose column has one of the values.
The manifest validates both like `args` (argument names and column names).

## Why it belongs in the core
Any project with a queue a person works through (approvals, jobs, tickets, orders) needs "reject with a reason" and buttons only where they act.

## Impact
Two new optional keys in a `[ui]` row action; renderers that do not know them keep today's behaviour. Backward compatible.

## Workaround until then
assay-wiki keeps the Reject button without a reason and adds the form panel "Reject with a reason"; buttons on finished rows answer with a refusal. src/assay_wiki/modules/review/kdx_module.toml, WORKAROUND(core-proposal 004).

## Status after korodexios-core 0.11.1 (2026-12-10)
Half answered. A row action with `form = true` opens the command's form with the row filled in, so Reject now asks why (assay-wiki 0.4.0 uses it; the extra "Reject with a reason" panel is gone, and `kdx review reject` refuses an empty reason). Still open: `when` - Approve, Reject and Later are drawn on applied and closed cases too (verified in a browser on a demo vault); pressing them only answers CASE_NOT_OPEN.

## Implementation offered
none
