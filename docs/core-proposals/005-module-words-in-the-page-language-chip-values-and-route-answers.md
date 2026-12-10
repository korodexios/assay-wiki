# 005 - Module words in the page language: chip values and route answers

Status: proposed     Date: 2026-12-09     Raised in: assay-wiki
Issue: (not sent)

A project does not edit the core. When the core is wrong or missing something, the
agent writes this note and carries on with a workaround that names it:
`WORKAROUND(core-proposal 005)`. Nothing leaves this machine until the owner runs
`kdx proposal send 005`, which shows the exact text first.

## Problem
A module's `[ui]` texts are translated with its domain, but two things a person reads are not: chip values in tables (`t()` looks only in the web catalogue, which knows a few words such as `done`) and the labels and words a module route answers with (a route does not learn the page's language; `page_locale` and `accept_language` are internal to web_console).

## Where it showed up
assay-wiki Review in Slovak: the panel titles, columns and buttons are Slovak, the status chip reads `waits for you` (but `done` becomes `hotovo`), and the Details of a case read `What`, `From`, `Note 1: ...`. web_console/static/shell.js cellNode chip -> t(text); kernel/ipc_wire.py IpcRequest has headers but no locale.

## Proposed change
(1) Chip values (and keyvalue keys) are looked up in the panel module's `i18n` domain first, then the web catalogue. (2) Module routes get the page's language: either `IpcRequest.locale` filled by the chassis the same way the manifest picks it (`?locale=`, the person's setting, `Accept-Language`), or an exported `page_locale(context, request)` and a `translate(message, domain, locale)` for a module to call.

## Why it belongs in the core
Every project with a non-English user and its own routes or states.

## Impact
An optional field on IpcRequest or one exported helper; the shell sends `?locale=` (it already does for the manifest). Backward compatible.

## Workaround until then
assay-wiki answers its routes in plain English and translates only the `[ui]` texts (src/assay_wiki/modules/review/console.py).

## Status after korodexios-core 0.11.1 (2026-12-10)
Still open, and one more place: the form a row action opens (`form = true`) shows each argument's help in English although the module's domain has it in Slovak (assay-wiki Review -> Reject: "Why, in your own words (a rejection needs it)."). The status chip still reads `waits for you`; the inspector and the Details still show English keys (`What`, `From`, `what`, `who`).

## Implementation offered
none
