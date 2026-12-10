# 006 - Forms for people: hide or label command arguments

Status: proposed     Date: 2026-12-09     Raised in: assay-wiki
Issue: (not sent)

A project does not edit the core. When the core is wrong or missing something, the
agent writes this note and carries on with a workaround that names it:
`WORKAROUND(core-proposal 006)`. Nothing leaves this machine until the owner runs
`kdx proposal send 006`, which shows the exact text first.

## Problem
A `form` panel shows every argument of its command with the flag as the label (`--revision`, `--etag`, `--json`) and the command's help text. A panel cannot hide an argument the person should not touch or give it a plain label.

## Where it showed up
assay-wiki: "Reject with a reason" shows case_id, --revision, --etag, --note and --json, where only the case and the note matter; Notes -> Search shows ten flags (--semantic, --rerank, --notebook ...); Trust -> Vouch shows --actor, --actor-kind, --apply. web_console/static/shell.js renders command.args, fields only change the widget.

## Proposed change
In `[ui.panels.fields.<argument>]`: `hidden = true` (not drawn, its default or the panel `args` value is sent) and `label = "Why"` (translated with the module domain, the flag stays visible in "Same in a terminal"). Optionally `--json` is hidden by default in forms.

## Why it belongs in the core
Every project whose commands are made for terminals and agents but whose forms are used by people.

## Impact
Two optional field keys; backward compatible.

## Workaround until then
assay-wiki leaves the forms as they are and puts the common answers on row buttons instead (Approve/Reject/Later), so a person rarely needs a form.

## Status after korodexios-core 0.11.1 (2026-12-10)
Still open, and more visible now: the form a row action opens (`form = true`) folds the row's own arguments under "Technical details", which is right, but draws every other argument with its flag as the label: Reject shows `--note`, `--actor` and `--json`. A person needs only "Why". `[ui.panels.fields]` still knows only `kind`, `choices_from` and `rows`, and a row action has no `fields` at all.

## Implementation offered
none
