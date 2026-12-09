"""Chassis 0.10.0 (core issue #4): exit codes that are results reach an agent as results."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from korodexios_core.kernel.cli_contract import CliCommand
from korodexios_core.kernel.mcp import ToolResult, command_tools

from assay_wiki.contract.exitbands import OUTCOME_CODES, ExitBand

REPO_ROOT = Path(__file__).resolve().parents[1]


def assay_roots(chassis: Any) -> list[CliCommand]:
    captured: list[CliCommand] = []
    surface = SimpleNamespace(add_command=captured.append)
    for record in chassis.registry:
        if type(record.module).__module__.startswith("assay_wiki."):
            record.module.register_cli(surface)
    return captured


def test_the_outcome_codes_are_the_published_non_failures() -> None:
    published = json.loads((REPO_ROOT / "contracts/exit_bands.json").read_text("utf-8"))
    names = {int(row["code"]): row["name"] for row in published["bands"]}
    assert OUTCOME_CODES == {10: "NO_WORK", 11: "WORK_REQUIRED", 30: "HELD", 31: "QUEUED"}
    assert all(names[code] == name for code, name in OUTCOME_CODES.items())
    assert int(ExitBand.BLOCKED) not in OUTCOME_CODES


def test_every_root_command_declares_the_outcome_codes(chassis: Any) -> None:
    roots = assay_roots(chassis)
    assert len(roots) >= 30  # the modules this test chassis loads
    missing = [root.name for root in roots if dict(root.outcome_codes) != OUTCOME_CODES]
    assert missing == []


def test_mcp_reports_held_as_a_result_and_a_failure_as_an_error(chassis: Any) -> None:
    def run(path: str, argv: list[str]) -> ToolResult:
        code = int(ExitBand.HELD) if path == "kb health" else int(ExitBand.VALIDATION_FAILED)
        return ("out", {"command": path, "exit_code": code, "output": "out"}, True)

    tools = {tool.name: tool for tool in command_tools(assay_roots(chassis), run)}
    health = tools["kb_health"]
    assert "30 HELD" in health.description
    _, structured, is_error = health.call({})
    assert (is_error, structured["outcome"]) == (False, "HELD")
    _, structured, is_error = tools["kb_find"].call({"query": "x"})
    assert is_error and "outcome" not in structured


def test_no_module_registers_a_root_command_without_them() -> None:
    sources = sorted((REPO_ROOT / "src/assay_wiki/modules").glob("*/module.py"))
    roots = [source.read_text("utf-8").count("add_command(") for source in sources]
    declared = [
        source.read_text("utf-8").count("outcome_codes=OUTCOME_CODES") for source in sources
    ]
    assert sum(roots) >= 40
    assert roots == declared
