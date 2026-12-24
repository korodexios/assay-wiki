"""Spec 0003 — the pinned bundle: verification, drift, missing files, and stamps."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest

from kdx_wiki.contract.bundle import (
    ContractPin,
    contract_root,
    read_kit,
    stamp_violations,
    verify_bundle,
)
from kdx_wiki.contract.pins import CONTRACT_PINS
from kdx_wiki.errors import ContractViolation
from tests.conftest import REPO_ROOT, module_of, request_for


def _copy_contracts(target: Path) -> Path:
    shutil.copytree(REPO_ROOT / "contracts", target / "contracts")
    return target / "contracts"


def test_the_shipped_bundle_verifies() -> None:
    report = verify_bundle(REPO_ROOT / "contracts", CONTRACT_PINS)
    assert report.ok
    assert report.declared == len(CONTRACT_PINS)
    assert len(report.verified) == len(CONTRACT_PINS)


def test_the_chassis_and_our_verifier_agree(chassis: Any) -> None:
    chassis_report = chassis.contract_report()
    ours = verify_bundle(REPO_ROOT / "contracts", CONTRACT_PINS)
    assert chassis_report.ok
    assert sorted(
        chassis_report.as_dict()["rows"]
        and [row["path"] for row in chassis_report.as_dict()["rows"]]
    ) == sorted(pin.path for pin in CONTRACT_PINS)
    assert chassis_report.as_dict()["declared"] == ours.declared


def test_editing_a_contract_without_repinning_is_drift(tmp_path: Path) -> None:
    root = _copy_contracts(tmp_path)
    (root / "kit.json").write_text(
        (root / "kit.json").read_text(encoding="utf-8") + "\n", encoding="utf-8"
    )
    report = verify_bundle(root, CONTRACT_PINS)
    assert not report.ok
    assert [finding.path for finding in report.drifted] == ["kit.json"]
    assert report.drifted[0].kind == "drift"


def test_a_missing_contract_file_is_reported(tmp_path: Path) -> None:
    root = _copy_contracts(tmp_path)
    (root / "reason_codes.json").unlink()
    report = verify_bundle(root, CONTRACT_PINS)
    assert [finding.path for finding in report.missing] == ["reason_codes.json"]


def test_an_empty_pin_set_cannot_verify_itself(tmp_path: Path) -> None:
    with pytest.raises(ContractViolation) as caught:
        verify_bundle(tmp_path, ())
    assert "cannot verify itself" in str(caught.value)


def test_the_kit_stamps_agree_with_the_code() -> None:
    kit = read_kit(REPO_ROOT / "contracts")
    assert stamp_violations(kit) == ()
    assert kit.project == "kdx-wiki"
    assert kit.layers == ("raw", "review", "wiki")


def test_an_unknown_contract_schema_version_is_fatal(tmp_path: Path) -> None:
    root = _copy_contracts(tmp_path)
    (root / "kit.json").write_text('{"schema_version": "99"}', encoding="utf-8")
    with pytest.raises(ContractViolation) as caught:
        read_kit(root)
    assert "schema_version" in str(caught.value)


def test_a_malformed_kit_is_fatal(tmp_path: Path) -> None:
    root = _copy_contracts(tmp_path)
    (root / "kit.json").write_text("{ not json", encoding="utf-8")
    with pytest.raises(ContractViolation):
        read_kit(root)


def test_a_missing_kit_is_fatal(tmp_path: Path) -> None:
    with pytest.raises(ContractViolation):
        read_kit(tmp_path)


def test_the_fingerprint_tracks_the_declared_bytes() -> None:
    first = verify_bundle(REPO_ROOT / "contracts", CONTRACT_PINS).fingerprint
    second = verify_bundle(REPO_ROOT / "contracts", tuple(reversed(CONTRACT_PINS))).fingerprint
    assert first == second
    changed = tuple(
        ContractPin(pin.path, "0" * 64, pin.classification, pin.merge_policy)
        if pin.path == "access.json"  # a rule; kit.json only names the release (spec 0050 U-7)
        else pin
        for pin in CONTRACT_PINS
    )
    assert verify_bundle(REPO_ROOT / "contracts", changed).fingerprint != first


def test_contract_root_resolves_under_the_home() -> None:
    assert contract_root(Path("/srv/app"), "contracts") == Path("/srv/app/contracts")
    assert contract_root(Path("/srv/app"), "/etc/contracts") == Path("/etc/contracts")


def test_selfcheck_command_reports_verified(chassis: Any) -> None:
    from kdx_wiki.modules.selfcheck.module import _bundle_command

    code = _bundle_command(request_for(chassis, as_json=True))
    assert code == 0


def test_selfcheck_reports_drift_by_name(chassis: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    module = module_of(chassis, "selfcheck")
    package = __import__("sys").modules[type(module).__module__]
    monkeypatch.setattr(
        package,
        "CONTRACT_PINS",
        (ContractPin("kit.json", "0" * 64, "kit", "pinned"),),
    )
    from kdx_wiki.modules.selfcheck.module import _bundle_command

    code = _bundle_command(request_for(chassis, as_json=True))
    assert code == 21
    report = module.report()
    assert report is not None and not report.ok


def test_pin_tool_check_agrees_with_the_committed_pins() -> None:
    import tools.pin_contracts as pin_tool

    assert pin_tool.main(["--root", str(REPO_ROOT), "--check"]) == 0


def test_pin_tool_detects_stale_pins(tmp_path: Path) -> None:
    import tools.pin_contracts as pin_tool

    root = tmp_path / "project"
    (root / "contracts").mkdir(parents=True)
    (root / "contracts" / "kit.json").write_text("{}", encoding="utf-8")
    (root / "src" / "kdx_wiki" / "contract").mkdir(parents=True)
    assert pin_tool.main(["--root", str(root), "--check"]) == 1
    assert pin_tool.main(["--root", str(root)]) == 0
    assert pin_tool.main(["--root", str(root), "--check"]) == 0
    (root / "contracts" / "kit.json").write_text('{"a": 1}', encoding="utf-8")
    assert pin_tool.main(["--root", str(root), "--check"]) == 1
