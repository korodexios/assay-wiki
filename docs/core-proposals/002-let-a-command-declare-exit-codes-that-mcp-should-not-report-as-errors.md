# 002 - Let a command declare exit codes that MCP should not report as errors

Status: done     Date: 2026-12-09     Raised in: assay-wiki
Issue: https://github.com/korodexios/korodexios-core/issues/4

A project does not edit the core. When the core is wrong or missing something, the
agent writes this note and carries on with a workaround that names it:
`WORKAROUND(core-proposal 002)`. Nothing leaves this machine until the owner runs
`kdx proposal send 002`, which shows the exact text first.

## Problem
The MCP server marks every non-zero exit code as isError. Some codes are normal results, not failures: assay-wiki's `kb health` returns 30 (HELD) when a decision waits for a person, and 10 (NO_WORK) when there is nothing to do. An agent sees an error, may retry, or may tell the user that something broke.

## Where it showed up
modules/mcp_server/module.py, _rpc_result(): `return (text, structured, exit_code != 0)`. Seen in assay-wiki over MCP: kb_health with HELD came back as isError. assay-wiki publishes its codes in contracts/exit_bands.json: 0 DONE, 10 NO_WORK, 11 WORK_REQUIRED, 12 BLOCKED, 20-21 validation, 30 HELD, 31 QUEUED, 40-42 stale/conflict, 50 ENVIRONMENT.

## Proposed change
Add an optional field to CliCommand, for example `outcome_codes: Mapping[int, str]` (code to name), inherited by subcommands like `role`. _rpc_result reports isError only for codes that are not listed, and puts the name into the structured result (`outcome: "HELD"`). The tool description can list the outcome codes, so an agent knows them before it calls the tool.

## Why it belongs in the core
Check-style commands are common: linters, diff tools and the core's own checks that exit 3 when a template is out of date. Any project that uses exit codes to say "waiting" or "nothing to do" has the same problem. Only the MCP layer in the core can fix it.

## Impact
One new optional CliCommand field, empty by default, so the current behaviour stays. The MCP structured result gains an `outcome` key. Backward compatible.

## Workaround until then
None. An agent has to learn from the project's contracts/exit_bands.json that 30 is not a failure.

## Done
korodexios-core 0.10.0; assay-wiki 0.2.0 uses it.

## Implementation offered
none
