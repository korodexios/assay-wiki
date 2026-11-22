"""The chassis must accept every module's commands: a name taken by the core drops them all."""

from __future__ import annotations

import subprocess
import sys

EXPECTED = ("apply", "promote", "undo", "journal", "decide", "import", "triage", "corpus", "trust")


def test_every_module_command_registers() -> None:
    code = "from assay_wiki.cli import main; raise SystemExit(main(['--help']))"
    done = subprocess.run(
        [sys.executable, "-I", "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=120,
        env={**__import__("os").environ, "PYTHONPATH": "src"},
    )
    output = done.stdout + done.stderr
    assert "contributed no commands" not in output, output
    assert done.returncode == 0, output
    for name in EXPECTED:
        assert name in done.stdout, f"{name} is missing from the command list"
