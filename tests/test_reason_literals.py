"""Every reason code the source can return is registered (AUDIT A-01, A-02, A2-17, E2-01).

The older coverage tests compare the registry with hand-kept ``EMITTED_CODES`` tuples, so a
code returned straight from a module never showed up in either. This test reads the code
itself: every code-shaped string literal in ``src/`` that is not in an ``__all__`` list must
be a registered reason code, whichever module returns it and whether or not that module is
switched on.
"""

from __future__ import annotations

import ast
import json
import re

from tests.conftest import REPO_ROOT

SRC = REPO_ROOT / "src" / "assay_wiki"
SHAPE = re.compile(r"[A-Z][A-Z0-9]+(?:_[A-Z0-9]+)+")


def registry() -> set[str]:
    payload = json.loads((REPO_ROOT / "contracts" / "reason_codes.json").read_text("utf-8"))
    return {str(item["code"]) for item in payload["codes"]}


def literals() -> dict[str, set[str]]:
    """Return every code-shaped string literal, with the files that spell it."""
    found: dict[str, set[str]] = {}
    for path in sorted(SRC.rglob("*.py")):
        tree = ast.parse(path.read_text("utf-8"))
        skipped: set[int] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == "__all__" for target in node.targets
            ):
                skipped.update(id(item) for item in ast.walk(node))
            if isinstance(node, ast.keyword) and node.arg in ("metavar", "dest", "help"):
                skipped.update(id(item) for item in ast.walk(node))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and id(node) not in skipped
                and SHAPE.fullmatch(node.value)
            ):
                found.setdefault(node.value, set()).add(str(path.relative_to(SRC)))
    return found


def prefixes(codes: set[str]) -> set[str]:
    return {code.split("_", 1)[0] for code in codes}


def test_every_code_the_source_returns_is_registered() -> None:
    known = registry()
    families = prefixes(known)
    unregistered = {
        code: sorted(files)
        for code, files in literals().items()
        if code.split("_", 1)[0] in families and code not in known
    }
    assert not unregistered, f"returned but not in contracts/reason_codes.json: {unregistered}"
