"""Spec 0001/0002/0003 — the modules as chassis citizens: diagnostics and commands."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from korodexios_core import DiagnosticSeverity

from assay_wiki.domain.services import bundle_report, reason_registry, vault_layout
from tests.conftest import LAYERS, module_of, request_for


def test_services_reach_modules_without_importing_them(chassis: Any) -> None:
    assert vault_layout(chassis.context) is not None
    assert reason_registry(chassis.context) is not None
    assert bundle_report(chassis.context) is not None


def test_vault_diagnostics_are_clean_on_a_fresh_vault(chassis: Any) -> None:
    checks = module_of(chassis, "vault").diagnostics()
    assert len(checks) == 1
    assert checks[0].severity is DiagnosticSeverity.INFO
    assert "VAULT_OK" in checks[0].message


def test_vault_diagnostics_name_a_missing_root(chassis: Any, tmp_path: Path) -> None:
    module = module_of(chassis, "vault")
    broken = tmp_path / "broken"
    broken.mkdir()
    for layer in LAYERS[1:]:
        (broken / layer).mkdir()
    from assay_wiki.domain.layout import VaultLayout

    module._layout = VaultLayout(
        root=broken,
        layer_folders={"raw": "raw", "review": "review", "wiki": "wiki"},
        creation_roots=["wiki/inbox"],
        durable_dir="data",
        disposable_dir="var",
        contract_dir="contracts",
    )
    checks = module.diagnostics()
    messages = " ".join(check.message for check in checks)
    assert "LAYER_ROOT_MISSING" in messages
    assert any(check.severity is DiagnosticSeverity.WARNING for check in checks)


def test_vault_status_command_reports_intact(chassis: Any) -> None:
    from assay_wiki.modules.vault.module import _status_command

    assert _status_command(request_for(chassis, as_json=True)) == 0


def test_vault_init_is_idempotent(chassis: Any, tmp_path: Path) -> None:
    from assay_wiki.modules.vault.module import _init_command, _status_command

    module = module_of(chassis, "vault")
    from assay_wiki.domain.layout import VaultLayout

    empty = tmp_path / "fresh"
    empty.mkdir()
    module._layout = VaultLayout(
        root=empty,
        layer_folders={"raw": "raw", "review": "review", "wiki": "wiki"},
        creation_roots=["wiki/inbox"],
        durable_dir="data",
        disposable_dir="var",
        contract_dir="contracts",
    )
    assert _status_command(request_for(chassis, as_json=True)) == 0
    assert _init_command(request_for(chassis, as_json=True)) == 0
    assert all((empty / layer).is_dir() for layer in LAYERS)
    assert _init_command(request_for(chassis, as_json=True)) == 10


def test_vault_init_refuses_a_broken_layout(chassis: Any, tmp_path: Path) -> None:
    from assay_wiki.modules.vault.module import _init_command

    module = module_of(chassis, "vault")
    from assay_wiki.domain.layout import VaultLayout

    root = tmp_path / "nested"
    root.mkdir()
    module._layout = VaultLayout(
        root=root,
        layer_folders={"raw": "raw", "review": "raw/review", "wiki": "wiki"},
        creation_roots=["wiki/inbox"],
        durable_dir="data",
        disposable_dir="var",
        contract_dir="contracts",
    )
    assert _init_command(request_for(chassis, as_json=True)) == 20


def test_reasons_diagnostics_report_a_consistent_registry(chassis: Any) -> None:
    checks = module_of(chassis, "reasons").diagnostics()
    assert len(checks) == 1
    assert "REASON_REGISTRY_OK" in checks[0].message


def test_reasons_diagnostics_name_an_unregistered_code(
    chassis: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = module_of(chassis, "reasons")
    package = __import__("sys").modules[type(module).__module__]
    monkeypatch.setattr(package, "REACHABLE_CODES", frozenset({"NOT_REGISTERED_ANYWHERE"}))
    checks = module.diagnostics()
    assert any("UNKNOWN_REASON_CODE" in check.message for check in checks)
    assert any(check.severity is DiagnosticSeverity.ERROR for check in checks)


def test_selfcheck_diagnostics_report_a_verified_bundle(chassis: Any) -> None:
    checks = module_of(chassis, "selfcheck").diagnostics()
    assert len(checks) == 1
    assert "SELF_CHECK_OK" in checks[0].message


def test_selfcheck_declares_the_bundle_to_the_chassis(chassis: Any) -> None:
    declared = [row.path for _, row in chassis.declared_contracts()]
    assert {"kit.json", "exit_bands.json", "reason_codes.json"} <= set(declared)


def test_selfcheck_stamps_command_agrees(chassis: Any) -> None:
    from assay_wiki.modules.selfcheck.module import _stamps_command

    assert _stamps_command(request_for(chassis, as_json=True)) == 0


def test_doctor_reports_no_errors_on_a_healthy_vault(chassis: Any) -> None:
    problems = [
        check
        for name in ("vault", "reasons", "selfcheck")
        for check in module_of(chassis, name).diagnostics()
        if check.severity is DiagnosticSeverity.ERROR
    ]
    assert problems == []
