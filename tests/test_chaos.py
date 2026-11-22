"""The chaos batch is part of the repository, so it runs wherever the tests run."""

from __future__ import annotations

import subprocess
import sys

from tests.conftest import REPO_ROOT


def test_the_chaos_batch_holds() -> None:
    run = subprocess.run(
        [sys.executable, "tools/chaos.py"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 0, run.stdout + run.stderr
