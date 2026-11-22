"""Shared fixtures: a real chassis boot against this project, and a throwaway vault."""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from korodexios_core import Chassis, ChassisOptions

REPO_ROOT = Path(__file__).resolve().parents[1]
LAYERS = ("raw", "review", "wiki")


@pytest.fixture(autouse=True)
def _lf_text_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests write fixtures with LF endings on every OS.

    ``Path.write_text`` turns ``\n`` into CRLF on Windows, which changes the bytes that
    are hashed (file hashes, base hashes) and made unrelated tests fail there. Production
    code never relies on this: it writes through ``assay_wiki.domain.fsio``.
    """
    original = Path.write_text

    def write_text(
        self: Path,
        data: str,
        encoding: str | None = None,
        errors: str | None = None,
        newline: str | None = None,
    ) -> int:
        return original(self, data, encoding=encoding, errors=errors, newline=newline or chr(10))

    monkeypatch.setattr(Path, "write_text", write_text)


@pytest.fixture()
def repo_root() -> Path:
    """Return the real project root the tests boot the chassis against."""
    return REPO_ROOT


@pytest.fixture()
def vault(tmp_path: Path) -> Path:
    """Return a throwaway vault with the three fixed layer roots present."""
    root = tmp_path / "vault"
    for layer in LAYERS:
        (root / layer).mkdir(parents=True, exist_ok=True)
    (root / "data").mkdir(parents=True, exist_ok=True)
    (root / "var").mkdir(parents=True, exist_ok=True)
    return root


@pytest.fixture()
def chassis(vault: Path) -> Iterator[Chassis]:
    """Boot the chassis against this project with the vault pointed at a throwaway folder."""
    instance = Chassis.create(
        ChassisOptions(
            home=REPO_ROOT,
            instance_lock=False,
            install_signals=False,
            cli_overrides={
                "core.ipc.enabled": False,
                "core.log.file_enabled": False,
                "core.log.level": "CRITICAL",
                "modules.vault.root": str(vault),
                # A machine-local kdx.local.yml must not switch the embedder on for the tests.
                "modules.retrieval.embedder_command": "",
                "modules.retrieval.embedder_model": "",
                "modules.retrieval.reranker_command": "",
                "modules.retrieval.reranker_model": "",
            },
        )
    )
    instance.ensure_initialized()
    try:
        yield instance
    finally:
        with_suppressed_errors(lambda: instance.shutdown())


def with_suppressed_errors(action: Any) -> None:
    """Run a teardown action, ignoring a stop of a chassis that never started."""
    with contextlib.suppress(Exception):
        action()


def request_for(chassis: Chassis, **options: Any) -> Any:
    """Build a CliRequest the way the chassis would, for a handler-level test."""
    from korodexios_core.kernel.cli_contract import CliRequest

    return CliRequest(
        context=chassis.context,
        command="test",
        namespace=SimpleNamespace(**options),
        options=options,
    )


def module_of(chassis: Chassis, name: str) -> Any:
    """Return the discovered module instance for *name*."""
    registry = chassis.registry
    record = registry.get(name)
    assert record is not None, f"module {name!r} was not discovered"
    return record.module
