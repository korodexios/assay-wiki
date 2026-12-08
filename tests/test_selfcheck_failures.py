"""selfcheck when the bundle cannot be read or the kit disagrees: every surface says so."""

from __future__ import annotations

from typing import Any

import pytest

from assay_wiki.contract.exitbands import ExitBand
from assay_wiki.errors import ContractViolation
from assay_wiki.modules.selfcheck import module as sc
from tests.conftest import module_of, request_for


def test_a_stamp_disagreement_fails_the_bundle_everywhere(chassis: Any) -> None:
    selfcheck = module_of(chassis, "selfcheck")
    report = selfcheck.verify(("kit says 9.9, code says 1.0",))
    assert report is not None and not report.ok
    assert selfcheck.stamp_problems() == ("kit says 9.9, code says 1.0",)
    names = {check.name for check in selfcheck.diagnostics()}
    assert {"bundle-drift", "version-stamp"} <= names
    health = selfcheck.health()
    assert health["stamp_violations"] == ["kit says 9.9, code says 1.0"] and health["failure"] == ""
    assert sc._bundle_command(request_for(chassis, as_json=True)) == int(ExitBand.DONE)
    # The command verified again without the extra problem: the real bundle is fine.
    assert selfcheck.stamp_problems() == ()


def test_an_unreadable_bundle_is_named_and_stops_the_gates(
    chassis: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    selfcheck = module_of(chassis, "selfcheck")

    def broken(*_args: Any, **_kwargs: Any) -> Any:
        raise ContractViolation("contracts/kit.json cannot be read")

    monkeypatch.setattr(sc, "verify_bundle", broken)
    assert selfcheck.verify() is None and selfcheck.report() is None
    (check,) = selfcheck.diagnostics()
    assert check.name == "bundle" and "CONTRACT_FILE_MISSING" in check.message
    assert "kit.json cannot be read" in check.message
    assert selfcheck.health()["failure"] == "contracts/kit.json cannot be read"
    assert "bundle" not in selfcheck.health()
    assert sc._bundle_command(request_for(chassis, as_json=True)) == int(ExitBand.CONTRACT_DRIFT)


def test_a_kit_that_cannot_be_read_is_an_invalid_stamp_report(
    chassis: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    selfcheck = module_of(chassis, "selfcheck")
    monkeypatch.setattr(selfcheck, "kit", lambda: None)
    assert sc._stamps_command(request_for(chassis, as_json=True)) == int(ExitBand.CONTRACT_DRIFT)


def test_without_the_module_the_commands_say_so(
    chassis: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sc, "_module", lambda _request: None)
    request = request_for(chassis, as_json=True)
    assert sc._bundle_command(request) == int(ExitBand.ENVIRONMENT)
    assert sc._stamps_command(request) == int(ExitBand.ENVIRONMENT)
