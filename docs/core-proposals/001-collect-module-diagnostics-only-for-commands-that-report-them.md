# 001 - Collect module diagnostics only for commands that report them

Status: done     Date: 2026-12-09     Raised in: assay-wiki
Issue: https://github.com/korodexios/korodexios-core/issues/3

A project does not edit the core. When the core is wrong or missing something, the
agent writes this note and carries on with a workaround that names it:
`WORKAROUND(core-proposal 001)`. Nothing leaves this machine until the owner runs
`kdx proposal send 001`, which shows the exact text first.

## Problem
Every CLI call runs every module's diagnostics() while the chassis loads, and runs them twice (58 calls for 29 modules). A command that never shows diagnostics, such as a search, pays for all of them. When a project's checks read its data, this becomes the biggest single cost of starting a command.

## Where it showed up
kernel/registry.py: register() sets `record.checks = collect_diagnostics(...)` for every module at load (line ~463). It runs again at line ~556. Measured in assay-wiki on core 0.9.24, on a copy of a real vault with 882 notes, profiling `kdx --no-ipc kb find "trust tier"`: collect_diagnostics 0.73 s of 2.57 s in total (profiler on). One module's diagnostics take 0.42 s alone, because it checks the trust ledger.

## Proposed change
Keep the diagnostics callable on the record and run it the first time someone reads the checks: health_report(), `kdx doctor`, `kdx status`, the MCP tool kdx_health, or /api/v1/status. Run it at most once per process, or cache it with an explicit refresh for a long-running daemon. A command that never reads the checks never runs them.

## Why it belongs in the core
Any project whose checks read files, a database or the network pays this on every command, and agents call commands often. The chassis owns the moment the checks run. A project can only make its own checks cheaper, not skip them.

## Impact
No API change. diagnostics() keeps its signature. A check that fails at load today would be reported only when someone asks, so `doctor` must still run all of them. Backward compatible.

## Workaround until then
assay-wiki keeps its checks as cheap as it can, and its search goes through the daemon, where the cost is paid once.

## Done
korodexios-core 0.10.0; assay-wiki 0.2.0 uses it.

## Implementation offered
none
