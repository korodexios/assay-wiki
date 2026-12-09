"""Spec 0000 — the bootstrap contract: identity, discovery, versions, and the CLI."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import korodexios_core
import pytest
from korodexios_core import check_contract, project_identity

from assay_wiki import cli
from assay_wiki.version import CHASSIS_VERSION, PROJECT_NAME
from tests.conftest import REPO_ROOT, module_of


def test_project_identity_is_assay_wiki(chassis: Any) -> None:
    identity = project_identity(chassis.config, REPO_ROOT)
    assert identity.name == PROJECT_NAME == "assay-wiki"
    assert identity.version == "0.2.1"
    assert identity.contract_dir == str(REPO_ROOT / "contracts")


def test_chassis_version_is_pinned_exactly() -> None:
    assert korodexios_core.__version__ == CHASSIS_VERSION
    pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "korodexios-core==0.10.0" in pyproject
    assert "korodexios-core>=" not in pyproject


def test_every_manifest_pins_the_exact_chassis_version() -> None:
    """A-6: one chassis version, named exactly, in every place the chassis is gated."""
    pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    declared = re.search(r'"korodexios-core==([^"]+)"', pyproject)
    assert declared is not None, "pyproject.toml must pin the chassis exactly"
    pinned = declared.group(1)
    assert pinned == CHASSIS_VERSION == korodexios_core.__version__

    manifests = sorted((REPO_ROOT / "src" / "assay_wiki" / "modules").glob("*/kdx_module.toml"))
    assert len(manifests) >= 30, "the whole battery is checked, not a sample"
    for manifest in manifests:
        gate = re.search(r'requires_core = "([^"]*)"', manifest.read_text(encoding="utf-8"))
        assert gate is not None, f"{manifest.parent.name} names no chassis gate"
        assert gate.group(1) == f"=={pinned}", (
            f"{manifest.parent.name} gates on {gate.group(1)}, not =={pinned}"
        )


def test_battery_is_discovered_without_failures(chassis: Any) -> None:
    names = set(chassis.registry.names())
    assert {"vault", "reasons", "selfcheck"} <= names
    assert chassis.discovery.failures == [] or not chassis.discovery.failures


def test_every_module_satisfies_the_contract(chassis: Any) -> None:
    for name in ("vault", "reasons", "selfcheck"):
        assert check_contract(module_of(chassis, name)) == []


def test_manifests_declare_the_required_fields() -> None:
    modules_dir = REPO_ROOT / "src" / "assay_wiki" / "modules"
    candidates = [
        path for path in modules_dir.iterdir() if path.is_dir() and not path.name.startswith("_")
    ]
    for directory in sorted(candidates):
        manifest = (directory / "kdx_module.toml").read_text(encoding="utf-8")
        for key in (
            "name",
            "description",
            "version",
            "entrypoint",
            "priority",
            "depends_on",
            "requires_core",
        ):
            assert f"{key} =" in manifest, f"{directory.name} manifest lacks {key}"
        assert f'name = "{directory.name}"' in manifest


def test_cli_finds_the_project_root() -> None:
    assert cli.project_root() == REPO_ROOT


def test_run_once_exits_cleanly() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "assay_wiki.cli", "run", "--once", "--no-instance-lock"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert "chassis stopped" in result.stderr + result.stdout


def test_durable_and_disposable_roles_are_separate(chassis: Any) -> None:
    state = Path(chassis.config.get_str("core.paths.state_dir"))
    durable = Path(chassis.config.get_str("core.paths.durable_dir"))
    assert state.resolve() != durable.resolve()
    assert durable.name == "data"


def test_strict_discovery_is_on(chassis: Any) -> None:
    assert chassis.config.get_bool("core.modules.strict_discovery", False) is True


@pytest.mark.parametrize("layer", ["raw", "review", "wiki"])
def test_layer_roots_exist_in_the_repository(layer: str) -> None:
    assert (REPO_ROOT / layer).is_dir()
