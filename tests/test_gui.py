"""Spec 0041 — the console module: static page, settings routes, and the widening refusal."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml  # type: ignore[import-untyped]
from korodexios_core import IpcRequest

from tests.conftest import module_of

STATIC = Path(__file__).resolve().parents[1] / "src" / "assay_wiki" / "modules" / "gui" / "static"


@pytest.fixture()
def chassis(vault: Path) -> Iterator[Any]:
    """The legacy console is off in kdx.yml; its own tests switch it on."""
    from korodexios_core import Chassis, ChassisOptions

    from tests.conftest import REPO_ROOT

    off = ["heartbeat", "system_info", "backup_engine", "job_queue", "webhooks", "realtime"]
    off += ["metrics", "wiki", "mcp"]
    instance = Chassis.create(
        ChassisOptions(
            home=REPO_ROOT,
            instance_lock=False,
            install_signals=False,
            cli_overrides={
                "core.ipc.enabled": False,
                "core.log.file_enabled": False,
                "core.log.level": "CRITICAL",
                "core.modules.disabled": off,
                "modules.vault.root": str(vault),
            },
        )
    )
    instance.ensure_initialized()
    try:
        yield instance
    finally:
        instance.shutdown()


@pytest.fixture()
def gui(chassis: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    module = module_of(chassis, "gui")
    local = tmp_path / "kdx.local.yml"
    monkeypatch.setattr(module, "local_file", lambda: local)
    return module


def post(module: Any, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    routes = {route.path: route for route in module.ipc_routes()}
    result: tuple[int, dict[str, Any]] = routes["/api/v1/gui/settings"].handler(
        IpcRequest(method="POST", path="/api/v1/gui/settings", query={}, payload=payload)
    )
    return result


def test_the_page_is_served_without_a_token_and_the_settings_write_needs_admin(gui: Any) -> None:
    mounts = gui.static_dirs()
    assert [m.prefix for m in mounts] == ["/assay"] and mounts[0].auth is False
    routes = {route.path: route for route in gui.ipc_routes()}
    assert routes["/api/v1/gui/info"].methods == ("GET",)
    assert routes["/api/v1/gui/settings"].methods == ("POST",)
    assert routes["/api/v1/gui/settings"].role == "admin"
    for name in ("index.html", "app.js", "app.css"):
        assert (STATIC / name).is_file()


def test_the_page_never_builds_markup_from_data() -> None:
    script = (STATIC / "app.js").read_text(encoding="utf-8")
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
        assert forbidden not in script


def test_info_reports_published_limits_modules_and_review_actions(gui: Any) -> None:
    info = gui.info()
    assert info["limits"]["max_files"]["published"] == 5000
    assert info["limits"]["max_files"]["local"] == 0
    assert "trust" in info["modules"] and "vault" not in info["modules"]
    kinds = {item["type"] for item in info["review_actions"]}
    assert {"proposal_apply", "injection"} <= kinds


def test_tightening_a_limit_and_switching_a_module_is_written_to_the_local_file(
    gui: Any,
) -> None:
    status, body = post(gui, {"limits": {"max_files": 100}, "modules": {"research": True}})
    assert status == 200 and body["saved"] is True
    saved = yaml.safe_load(gui.local_file().read_text(encoding="utf-8"))
    assert saved["modules"]["policy"]["max_files"] == 100
    assert saved["modules"]["research"]["enabled"] is True
    assert gui.info()["limits"]["max_files"]["local"] == 100


def test_a_limit_above_the_published_one_is_refused_not_clamped(gui: Any) -> None:
    status, body = post(gui, {"limits": {"max_files": 5001}})
    assert status == 422 and "above the published 5000" in body["problems"][0]
    assert not gui.local_file().exists()


def test_the_mandatory_spine_and_unknown_names_cannot_be_switched(gui: Any) -> None:
    status, body = post(gui, {"modules": {"vault": False, "nope": True}, "limits": {"x": 1}})
    assert status == 422 and len(body["problems"]) == 3
    assert not gui.local_file().exists()


def test_a_malformed_body_is_a_400(gui: Any) -> None:
    status, _ = post(gui, {"modules": ["trust"]})
    assert status == 400


@pytest.mark.parametrize(
    "text",
    ["modules: [unclosed", "- just\n- a list\n", "modules: []\n", "modules:\n  research: true\n"],
)
def test_a_local_file_the_page_cannot_merge_into_is_never_replaced(gui: Any, text: str) -> None:
    gui.local_file().write_text(text, encoding="utf-8")
    status, body = post(gui, {"modules": {"research": True}})
    assert status == 409 and "nothing was written" in str(body)
    assert gui.local_file().read_text(encoding="utf-8") == text


def test_info_survives_a_broken_local_file_and_says_so(gui: Any) -> None:
    gui.local_file().write_text("modules: [unclosed", encoding="utf-8")
    info = gui.info()
    assert "cannot be read" in info["local_error"]
    assert info["limits"]["max_files"]["local"] == 0
    gui.local_file().write_text("modules:\n  policy:\n    max_files: abc\n", encoding="utf-8")
    assert gui.info()["limits"]["max_files"]["local"] == 0


def test_a_commented_local_file_is_copied_aside_before_the_rewrite(gui: Any) -> None:
    original = "# my notes\nmodules:\n  research:\n    enabled: false\n"
    gui.local_file().write_text(original, encoding="utf-8")
    status, body = post(gui, {"modules": {"research": True}})
    assert status == 200 and Path(body["backup"]).read_text(encoding="utf-8") == original


def test_a_module_another_enabled_module_needs_cannot_be_switched_off(gui: Any) -> None:
    status, body = post(gui, {"modules": {"retrieval": False}})
    assert status == 422 and any("'gui' needs 'retrieval'" in item for item in body["problems"])
    status, body = post(gui, {"modules": {"trust": False}})
    assert status == 422 and any("needs 'trust'" in item for item in body["problems"])
    assert not gui.local_file().exists()
