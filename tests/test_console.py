"""Spec 0045 — the chassis shell shows assay-wiki: declarations hold, trees and tables answer."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

from korodexios_core import IpcRequest
from korodexios_core.kernel.ui_manifest import build_manifest

from tests.conftest import module_of

MODULES = Path(__file__).resolve().parents[1] / "src" / "assay_wiki" / "modules"
NL = chr(10)


def declaration(name: str) -> Any:
    toml = tomllib.loads((MODULES / name / "kdx_module.toml").read_text(encoding="utf-8"))
    return toml["ui"]


def get(module: Any, path: str, **query: str) -> tuple[int, Any]:
    routes = {route.path: route for route in module.ipc_routes()}
    result: tuple[int, Any] = routes[path].handler(
        IpcRequest(method="GET", path=path, query={k: [v] for k, v in query.items()})
    )
    return result


def note(vault: Path, rel: str, title: str) -> None:
    path = vault / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"---{NL}title: {title}{NL}---{NL}# {title}{NL}{NL}Body.{NL}", encoding="utf-8")


def test_every_declaration_is_accepted_whole() -> None:
    names = ("retrieval", "review", "trust")
    manifest = build_manifest([(name, declaration(name)) for name in names])
    assert manifest["issues"] == []
    assert [entry["module"] for entry in manifest["modules"]] == list(names)
    entries = {entry["module"]: entry for entry in manifest["modules"]}
    assert entries["review"]["badge"] == "/api/v1/review/count"
    assert [s["id"] for s in entries["retrieval"]["sections"]] == ["folders"]
    assert [s["id"] for s in entries["review"]["sections"]] == ["cases"]
    notes = next(p for p in entries["retrieval"]["panels"] if p["id"] == "notes")
    assert "{node}" in notes["source"]
    assert any(p["id"] == "case" for p in entries["review"]["panels"])


def test_the_folder_tree_opens_one_level_at_a_time(chassis: Any, vault: Path) -> None:
    note(vault, "wiki/topics/one.md", "One")
    note(vault, "wiki/topics/deep/two.md", "Two")
    note(vault, "wiki/top note.md", "Top")
    module = module_of(chassis, "retrieval")
    status, root = get(module, "/api/v1/kb/tree")
    assert status == 200
    by_id = {node["id"]: node for node in root["nodes"]}
    assert by_id["wiki"]["has_children"] is True and by_id["wiki"]["meta"] == "3"
    _, wiki = get(module, "/api/v1/kb/tree", parent="wiki")
    kinds = {node["label"]: node.get("has_children", False) for node in wiki["nodes"]}
    assert kinds["topics"] is True
    # a path the tree format cannot carry (a space) gets a short id that opens the same note
    top = next(node for node in wiki["nodes"] if node["label"] == "Top")
    assert top["id"].startswith("h") and top["opens"] == "notes"
    _, topics = get(module, "/api/v1/kb/tree", parent="wiki/topics")
    assert sorted(node["label"] for node in topics["nodes"]) == ["One", "deep"]


def test_the_note_table_lists_rows_the_console_can_open(chassis: Any, vault: Path) -> None:
    note(vault, "wiki/a.md", "Alpha")
    module = module_of(chassis, "retrieval")
    status, body = get(module, "/api/v1/kb/list")
    assert status == 200
    row = next(r for r in body["data"]["notes"] if r["path"] == "wiki/a.md")
    assert row["title"] == "Alpha" and set(row) == {"path", "title", "tier", "tags"}


def test_review_and_trust_answer_for_an_empty_system(chassis: Any, vault: Path) -> None:
    review = module_of(chassis, "review")
    assert get(review, "/api/v1/review/count") == (
        200,
        {"count": 0, "cases": 0, "submissions": 0},
    )
    assert get(review, "/api/v1/review/cases")[1]["cases"] == []
    assert get(review, "/api/v1/review/tree")[1] == {"nodes": []}
    assert get(review, "/api/v1/review/read", id="nope")[0] == 404
    note(vault, "wiki/a.md", "Alpha")
    trust = module_of(chassis, "trust")
    status, body = get(trust, "/api/v1/trust/summary")
    assert status == 200 and set(body["summary"]) >= {"gold", "silver", "bronze", "stale"}
    assert get(trust, "/api/v1/trust/notes")[1]["total"] >= 1


def test_a_long_folder_pages_instead_of_failing(chassis: Any, vault: Path) -> None:
    for number in range(520):
        note(vault, f"wiki/big/n{number:04d}.md", f"Note {number}")
    module = module_of(chassis, "retrieval")
    _, first = get(module, "/api/v1/kb/tree", parent="wiki/big")
    assert len(first["nodes"]) == 500 and first["nodes"][-1]["more"] is True
    _, rest = get(module, "/api/v1/kb/tree", parent="wiki/big", after=first["nodes"][-1]["next"])
    assert len(rest["nodes"]) == 21 and "more" not in rest["nodes"][-1]
    _, narrowed = get(module, "/api/v1/kb/list", under="wiki/big/n0001.md")
    assert [r["path"] for r in narrowed["data"]["notes"]] == ["wiki/big/n0001.md"]
