# 009 - MCP instructions name kdx_proposal_draft, which is not a tool

Status: proposed     Date: 2026-12-09     Raised in: assay-wiki
Issue: (not sent)

A project does not edit the core. When the core is wrong or missing something, the
agent writes this note and carries on with a workaround that names it:
`WORKAROUND(core-proposal 009)`. Nothing leaves this machine until the owner runs
`kdx proposal send 009`, which shows the exact text first.

## Problem
The MCP server instructions tell an agent: "When the korodexios core itself lacks something many projects would need, call kdx_proposal_draft", but no MCP tool of that name exists. `kdx proposal` has `new`, `list`, `show`, `export`, `send` and is not offered over MCP.

## Where it showed up
assay-wiki over MCP (Claude Code): the tool list has `propose` (the project's typed proposal, unrelated) but no kdx_proposal_draft. The agent wrote this note with `kdx proposal new` from a shell instead.

## Proposed change
Either offer `kdx proposal new` (and `list`) as an MCP tool for the contributor role, named as the instructions say, or change the instructions to name the shell command.

## Why it belongs in the core
Every project whose agents work over MCP only.

## Impact
One MCP tool or one sentence of the instructions.

## Workaround until then
Agents with a shell use `kdx proposal new`; agents over MCP only cannot raise a core proposal.

## Implementation offered
none
