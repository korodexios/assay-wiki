"""The two thin entry points: the lazy contract package and the `assay-wiki` command."""

from __future__ import annotations

import importlib
from pathlib import Path
from typing import Any

import pytest

import assay_wiki.contract as contract
from assay_wiki import cli


def test_every_public_contract_name_resolves_and_is_kept() -> None:
    fresh = importlib.reload(contract)
    for name in fresh.__all__:
        value = getattr(fresh, name)
        assert value is not None, name
        assert name in vars(fresh), f"{name} is cached after the first access"
    assert fresh.ContractPin is importlib.import_module("assay_wiki.contract.bundle").ContractPin


def test_a_lazy_name_is_loaded_only_when_reached_for(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delattr(contract, "verify_bundle", raising=False)
    assert "verify_bundle" not in vars(contract)
    helper = contract.verify_bundle
    assert vars(contract)["verify_bundle"] is helper
    assert helper is importlib.import_module("assay_wiki.contract.bundle").verify_bundle


def test_an_unknown_contract_name_is_an_attribute_error() -> None:
    with pytest.raises(AttributeError, match="no attribute 'not_there'"):
        _ = contract.not_there


def test_the_exit_bands_are_there_without_the_bundle() -> None:
    fresh = importlib.reload(contract)
    assert "ExitBand" in vars(fresh) and "band_meaning" in vars(fresh)


def test_the_project_root_is_the_folder_with_kdx_yml() -> None:
    root = cli.project_root()
    assert (root / "kdx.yml").is_file()
    assert (root / "src" / "assay_wiki" / "cli.py").is_file()


def test_without_kdx_yml_the_root_is_the_working_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "__file__", str(tmp_path / "a" / "b" / "c" / "cli.py"))
    assert cli.project_root() == tmp_path
    assert "kdx.yml not found" in capsys.readouterr().err


def test_a_working_folder_with_kdx_yml_is_used_when_the_package_has_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "kdx.yml").write_text("project: {}\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "__file__", str(tmp_path / "x" / "y" / "z" / "cli.py"))
    assert cli.project_root() == tmp_path
    assert capsys.readouterr().err == ""


def _capture(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    calls: list[list[str]] = []

    def fake(args: Any) -> int:
        calls.append(list(args))
        return 7

    monkeypatch.setattr(cli, "chassis_main", fake)
    return calls


def test_the_command_adds_the_project_home(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _capture(monkeypatch)
    assert cli.main(["kb", "find", "x"]) == 7
    assert calls == [["--home", str(cli.project_root()), "kb", "find", "x"]]


def test_a_given_home_is_left_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _capture(monkeypatch)
    assert cli.main(["--home", "/elsewhere", "doctor"]) == 7
    assert calls == [["--home", "/elsewhere", "doctor"]]


def test_without_arguments_the_process_arguments_are_used(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _capture(monkeypatch)
    monkeypatch.setattr("sys.argv", ["assay-wiki", "version"])
    assert cli.main() == 7
    assert calls[0][-1] == "version" and calls[0][0] == "--home"
