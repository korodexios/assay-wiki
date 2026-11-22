# Core proposal 17 — let a command's role lower an MCP tool's role, not only raise it

**Delivered in chassis 0.8.1** (2026-11-22). Kept as the record of the request.

For the one agent that owns `korodexios-core`. Checked against the code of chassis 0.8.0 (tag
`v0.8.0`), not against memory. The chassis is never edited from assay-wiki; this is a request.

Requested by: assay-wiki (a consumer). The change is generic and free of anything specific to that
project. Status of the request: UPSTREAM_PROPOSALS.md, proposal 17.

## 1. Problem

`CliCommand.role` (chassis 0.6.0) is "the least role a control-plane caller needs". It works on
`POST /api/v1/rpc`, but not on MCP: the MCP tool builder starts every command at `operator`, so a
`role="viewer"` or `role="contributor"` can never take effect.

- `kernel/mcp.py`, `command_tools` → `visit`: the call is `visit(top, top.name, True, False, "operator")`.
- `kernel/mcp.py`, `required_role(command, inherited="operator")` returns
  `max(inherited, own)`, where `own = command.role or ("admin" if command.danger else "operator")`.
- `kernel/chassis.py`, `_required_role` (rpc path): starts from the command's own role, with no
  operator floor, and takes the maximum along the subcommand path.

So the two paths disagree about the same command. Over MCP, every CLI-derived tool needs at least
operator. A project that wants an agent to read (and to drop notes) must give it the operator role,
and with that every operator command. In assay-wiki that means `decide`, `apply` and
`trust attest`: the human-only decisions the whole system exists to protect.

Observed: `kdx mcp tools --role contributor` lists only `kdx_health`, `kdx_logs`, `kdx_config`
and `kdx_metrics` (the module's own tools, which are marked viewer by hand).

## 2. What to change

1. `required_role`: default `inherited` to `"viewer"` (the lowest role) instead of `"operator"`.
2. `command_tools.visit`: start the walk from `"viewer"` instead of `"operator"`.

The rule is then the one rpc already uses: a command needs its own role (`role`, else `admin` for
`danger`, else `operator`); a group's role is a floor for its children; the strongest one wins.

Consequences to state in the docstring and `modules/mcp_server/README.md`:

- An unmarked command is still `operator`, also under a group marked `viewer`. The group only sets
  a floor. A project marks every command it wants lower, the same as on rpc.
- `danger` still means `admin`, and `allow_danger=False` still drops it.
- Nothing changes for a project that marks no roles.

## 3. Tests

In `tests/test_mcp.py::test_command_tools_respect_remote_danger_role_and_visibility`:

- A top-level command with `role="contributor"` is a contributor tool. (Today the test asserts
  `operator` with the comment "operator floor"; that line is what changes.)
- A group with `role="viewer"` and a child with `role="contributor"`: the child tool is
  contributor.
- An unmarked command, also under a viewer group, stays `operator`.
- `backup run` with `danger=True` stays `admin` and destructive.

Add one test that `required_role` over MCP equals `chassis._required_role` along the same path, so
the two cannot drift apart again.

Size ratchet: `kernel/mcp.py` is at its recorded size (532 lines); keep the docstring change at the
same line count or the ratchet fails.

## 4. What not to do

- Do not add a second role system or a separate MCP allowlist; reuse `CliCommand.role`.
- Do not lower the default for unmarked commands. Operator stays the default for anything a module
  did not classify.
- Do not touch the module's own tools or the `modules.mcp.role` ceiling (`DEFAULT_ROLE = "operator"`):
  it stays the highest role a `kdx mcp serve` agent acts with.

## 5. Done when

- `kdx mcp tools --role contributor` lists the commands marked `viewer` or `contributor`, and none
  of the operator or admin ones.
- Over HTTP, a contributor token sees the same list in `tools/list`, and calling an operator tool
  is refused.
- The core test suite passes.

## 6. What assay-wiki does after it lands

Mark the `kb` read commands `role="viewer"` and the write commands (`note`, `promote`, `retire`)
`role="contributor"`, bind `--agent` to the caller on the rpc path as the HTTP routes do, set
`modules.mcp.role: contributor`, and enable `mcp`. The bridge of spec 0046 can then be retired.
