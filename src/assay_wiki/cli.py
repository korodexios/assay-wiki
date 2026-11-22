"""Command line entry point: a thin client over the chassis CLI.

Every capability lives in a module; this file only finds the project root and hands
the tokens to the chassis. If a capability exists only here, it is a bug.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path

from korodexios_core.cli.entry import main as chassis_main


def project_root() -> Path:
    """Return the repository root that owns kdx.yml."""
    here = Path(__file__).resolve()
    for candidate in (*here.parents[2:3], Path.cwd()):
        if (candidate / "kdx.yml").is_file():
            return candidate
    print(
        f"[i] kdx.yml not found next to the package; using {Path.cwd()}",
        file=sys.stderr,
    )
    return Path.cwd()


def main(argv: Sequence[str] | None = None) -> int:
    """Boot the chassis against this project root and dispatch the CLI."""
    args = list(sys.argv[1:] if argv is None else argv)
    if "--home" not in args:
        args[:0] = ["--home", str(project_root())]
    return chassis_main(args)


if __name__ == "__main__":  # pragma: no cover - manual invocation
    sys.exit(main())
