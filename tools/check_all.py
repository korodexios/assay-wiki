"""Run the whole local bar in one go: the stand-in for CI on any platform (also WSL, Linux, macOS).

Run `uv run python tools/check_all.py` (or `make check-all`). It runs ruff, mypy, pytest, the
chassis `contracts check` (pin drift) and, when node is installed, a syntax check of the console's
JavaScript. Every step runs even when an earlier one fails, and the exit code is non-zero if any
step failed.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable


def steps() -> list[tuple[str, list[str]]]:
    found: list[tuple[str, list[str]]] = [
        ("ruff", [PY, "-m", "ruff", "check", "src", "tests", "tools"]),
        ("mypy", [PY, "-m", "mypy"]),
        ("pytest", [PY, "-m", "pytest", "-q"]),
        ("contracts", [PY, "-m", "korodexios_core", "contracts", "check"]),
    ]
    node = shutil.which("node")
    if node is not None:
        for script in sorted((ROOT / "src").rglob("*.js")):
            label = f"node --check {script.relative_to(ROOT).as_posix()}"
            found.append((label, [node, "--check", str(script)]))
    return found


def main() -> int:
    failed: list[str] = []
    for label, argv in steps():
        print(f"== {label}", flush=True)
        if subprocess.run(argv, cwd=ROOT, check=False).returncode != 0:
            failed.append(label)
    if failed:
        print("FAILED: " + ", ".join(failed))
        return 1
    print("assay-wiki: every check is green")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
