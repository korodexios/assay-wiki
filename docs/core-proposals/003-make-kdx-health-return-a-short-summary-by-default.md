# 003 - Make kdx_health return a short summary by default

Status: done     Date: 2026-12-09     Raised in: assay-wiki
Issue: https://github.com/korodexios/korodexios-core/issues/5

A project does not edit the core. When the core is wrong or missing something, the
agent writes this note and carries on with a workaround that names it:
`WORKAROUND(core-proposal 003)`. Nothing leaves this machine until the owner runs
`kdx proposal send 003`, which shows the exact text first.

## Problem
The MCP tool kdx_health returns the whole health report: every module and every diagnostic with its details. In assay-wiki (29 modules) that is about 81 000 characters, more than an agent can read in one tool result. The server's own instructions tell agents to call it first.

## Where it showed up
modules/mcp_server/module.py: the kdx_health tool calls `_json_result(health())` with no input. Seen from Claude Code over MCP: the result was too large to show in one tool result.

## Proposed change
By default return a summary of a few hundred characters: core and app version, module counts by state, daemon on or off, and only the diagnostics that are not ok (name, level, one-line message). Add `detail: true`, or a `module` filter, for the full report.

## Why it belongs in the core
Every project with more than a handful of modules hits this, and the instructions in the core send every agent to this tool first.

## Impact
The default output of one MCP tool changes; the full report stays available behind a flag. `kdx doctor` and /api/v1/status do not change.

## Workaround until then
Agents use kb_health (the project's own short report) and kdx_health only when needed.

## Done
korodexios-core 0.10.0; assay-wiki 0.2.0 uses it.

## Implementation offered
none
