"""A small, cross-platform chaos batch: hostile input must end in a refusal, never a traceback.

Run `uv run python tools/chaos.py` (or `make chaos`). It builds a scratch vault in a temporary
folder, feeds the capture and scan layers inputs a careless editor or a hostile host might produce,
and reports every case that did not end in a clean answer. Exit code 0 means every case held.
"""

from __future__ import annotations

import json
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

from korodexios_core import Chassis, ChassisOptions

ROOT = Path(__file__).resolve().parent.parent
NL = chr(10)


def boot(vault: Path) -> Chassis:
    instance = Chassis.create(
        ChassisOptions(
            home=ROOT,
            instance_lock=False,
            install_signals=False,
            cli_overrides={
                "core.ipc.enabled": False,
                "core.log.file_enabled": False,
                "core.log.level": "CRITICAL",
                "modules.vault.root": str(vault),
            },
        )
    )
    instance.ensure_initialized()
    return instance


def module(instance: Chassis, name: str):  # type: ignore[no-untyped-def]
    record = instance.registry.get(name)
    assert record is not None, name
    return record.module


def cases(vault: Path) -> dict[str, Callable[[Chassis], None]]:
    raw = vault / "raw"

    def non_utf8(instance: Chassis) -> None:
        (raw / "binary.md").write_bytes(bytes([0xFF, 0xFE, 0x00, 0x80]))
        module(instance, "scan").rescan()

    def huge(instance: Chassis) -> None:
        (raw / "huge.md").write_bytes(b"x" * 3_000_000)
        module(instance, "scan").rescan()

    def empty(instance: Chassis) -> None:
        (raw / "empty.md").write_bytes(b"")
        module(instance, "scan").rescan()

    def crlf_then_lf(instance: Chassis) -> None:
        path = raw / "eol.md"
        path.write_bytes(("# T" + NL + NL + "Body." + NL).encode())
        module(instance, "identity").capture(path)
        path.write_bytes(("# T" + NL + NL + "Body." + NL).replace(NL, "\r\n").encode())
        assert module(instance, "identity").drift() == ()

    def traversal_id(instance: Chassis) -> None:
        from assay_wiki.domain.ids import NEVER_THERE, id_path

        resolved = id_path(vault / "data", "../../etc/passwd")
        assert resolved.name == NEVER_THERE and resolved.parent == vault / "data", resolved

    def deep_json(instance: Chassis) -> None:
        from assay_wiki.domain.jsonio import loads

        try:
            loads("[" * 200_000)
        except ValueError:
            return
        raise AssertionError("deeply nested JSON was accepted")

    def duplicate_body(instance: Chassis) -> None:
        for name in ("a.md", "b.md"):
            (raw / name).write_bytes(("# Same" + NL + NL + "Body." + NL).encode())
        module(instance, "scan").rescan()

    return {
        "non-utf8 capture": non_utf8,
        "huge capture": huge,
        "empty capture": empty,
        "line-ending only change": crlf_then_lf,
        "traversal id": traversal_id,
        "deeply nested json": deep_json,
        "duplicate body": duplicate_body,
    }


def main() -> int:
    failures: list[str] = []
    with tempfile.TemporaryDirectory() as scratch:
        vault = Path(scratch) / "vault"
        for layer in ("raw", "review", "wiki"):
            (vault / layer).mkdir(parents=True)
        instance = boot(vault)
        try:
            for name, case in cases(vault).items():
                try:
                    case(instance)
                except Exception as error:  # a traceback here is exactly what this batch hunts
                    failures.append(f"{name}: {type(error).__name__}: {error}")
        finally:
            instance.shutdown()
    print(json.dumps({"failures": failures, "cases": 7}, indent=2))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
