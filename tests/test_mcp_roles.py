"""Chassis 0.8.1 (proposal 17): over MCP a kb tool needs the command's own role, as on rpc."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from korodexios_core import Caller
from korodexios_core.kernel.cli_contract import CliCommand, CliRequest
from korodexios_core.kernel.mcp import ToolResult, command_tools
from korodexios_core.kernel.users import role_allows

from assay_wiki.domain.actors import NAMED_USER
from assay_wiki.modules.retrieval.module import _note_command
from tests.conftest import module_of

READS = {"find", "context", "docs", "health", "guide", "read", "map", "related"}
WRITES = {"submit", "note", "retire", "promote"}


def kb_command(chassis: Any) -> CliCommand:
    captured: list[CliCommand] = []
    surface = SimpleNamespace(add_command=captured.append)
    module_of(chassis, "retrieval").register_cli(surface)
    (kb,) = captured
    return kb


def kb_tools(chassis: Any) -> dict[str, str]:
    def run(path: str, argv: list[str]) -> ToolResult:  # never called: only the list is built
        raise AssertionError(path)

    return {tool.name: tool.role for tool in command_tools([kb_command(chassis)], run)}


def test_kb_reads_are_viewer_tools_and_the_notebook_is_contributor(chassis: Any) -> None:
    roles = kb_tools(chassis)
    assert {name: roles[f"kb_{name}"] for name in READS} == dict.fromkeys(READS, "viewer")
    assert {name: roles[f"kb_{name}"] for name in WRITES} == dict.fromkeys(WRITES, "contributor")
    # Unmarked commands stay operator under the viewer group: probing the embedder or writing
    # vectors runs configured commands, which is no agent's business.
    assert roles["kb_models"] == roles["kb_embed"] == "operator"


def test_a_contributor_agent_sees_no_human_decision(chassis: Any) -> None:
    """The kit's decisions (decide, apply, undo, trust attest) never reach a contributor."""
    commands = list(chassis.context.registry.commands())
    assert any(command.name == "trust" for command in commands)

    def run(path: str, argv: list[str]) -> ToolResult:
        raise AssertionError(path)

    visible = {
        tool.name for tool in command_tools(commands, run) if role_allows("contributor", tool.role)
    }
    proposing = {"assign_issue", "assign_current", "assign_show", "assign_list", "propose"}
    proposing |= {"proposals_show", "proposals_list", "proposals_proposer"}
    assert visible == {f"kb_{name}" for name in READS | WRITES} | proposing  # spec 0047 P-1


def test_a_named_token_writes_only_as_itself_over_rpc(chassis: Any, vault: Path) -> None:
    def call(agent: str) -> int:
        options = {
            "agent": agent,
            "title": "Restart",
            "body": "kdx stop, then kdx run.",
            "file": "",
            "kind": "note",
            "as_json": True,
        }
        request = CliRequest(
            context=chassis.context,
            command="kb note",
            namespace=SimpleNamespace(**options),
            options=options,
            caller=Caller(name="scout-1", role="contributor", source=NAMED_USER),
        )
        return _note_command(request)

    assert call("someone-else") != 0
    assert not (vault / "raw" / "notebook").exists()
    assert call("") == 0  # the token names the agent; --agent may be left out
    assert [p.parent.name for p in (vault / "raw" / "notebook").rglob("*.md")] == ["scout-1"]
    assert module_of(chassis, "retrieval").note("", "t", "b").kind == "refused"
