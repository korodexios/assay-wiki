"""A swallowed bug is worse than a crash: no module may catch `Exception` wholesale (A-06)."""

from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"


def _is_exception(node: ast.expr | None) -> bool:
    return isinstance(node, ast.Name) and node.id in {"Exception", "BaseException"}


def test_no_blanket_except_in_the_source() -> None:
    offenders: list[str] = []
    for path in sorted(SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler) and (
                node.type is None or _is_exception(node.type)
            ):
                offenders.append(f"{path.name}:{node.lineno}")
            if isinstance(node, ast.Call) and any(_is_exception(arg) for arg in node.args):
                func = node.func
                if isinstance(func, ast.Attribute) and func.attr == "suppress":
                    offenders.append(f"{path.name}:{node.lineno} suppress")
    assert not offenders, offenders
