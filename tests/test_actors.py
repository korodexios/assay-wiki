"""The actor of a write is the authenticated user when the control plane knows one."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from korodexios_core import Caller

from assay_wiki.domain.actors import acting_user, bound_user
from tests.conftest import REPO_ROOT


class Fake:
    """Just enough of a CliRequest: options and an optional caller."""

    def __init__(self, caller: Caller | None, **options: Any) -> None:
        self.caller = caller
        self.options = options

    def option(self, name: str, default: Any = None) -> Any:
        return self.options.get(name, default)


def test_a_named_user_is_the_actor_whatever_the_flag_says() -> None:
    request = Fake(Caller("alice", "operator", "user"), actor="mallory")
    assert bound_user(request) == "alice"
    assert acting_user(request, "default") == "alice"


def test_the_owner_token_and_a_terminal_keep_the_typed_actor() -> None:
    owner = Fake(Caller("owner", "admin", "shared"), actor="alex")
    assert bound_user(owner) == "" and acting_user(owner, "default") == "alex"
    terminal = Fake(None)
    assert acting_user(terminal, "default") == "default"
    assert acting_user(SimpleNamespace(option=lambda name, default=None: default), "x") == "x"


def _rpc(base: str, token: str, body: dict[str, Any]) -> tuple[int, Any]:
    request = urllib.request.Request(
        base + "/api/v1/rpc",
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers={"X-Kdx-Token": token, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return int(response.status), json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        return int(error.code), json.loads(error.read().decode("utf-8"))


def test_over_rpc_a_named_operator_cannot_act_as_somebody_else(vault: Path) -> None:
    from korodexios_core import Chassis, ChassisOptions

    note = vault / "wiki" / "inbox" / "one.md"
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text("# One\n\nFirst.\n", encoding="utf-8")
    instance = Chassis.create(
        ChassisOptions(
            home=REPO_ROOT,
            instance_lock=False,
            install_signals=False,
            cli_overrides={
                "core.ipc.enabled": True,
                "core.ipc.host": "127.0.0.1",
                "core.ipc.port": 0,
                "core.ipc.auth": True,
                "core.log.file_enabled": False,
                "core.log.level": "CRITICAL",
                "modules.vault.root": str(vault),
                "core.paths.durable_dir": str(vault / "data"),
                # A live daemon may run from this checkout: its var/chassis.ipc is not ours.
                "core.paths.state_dir": str(vault / "var"),
            },
        )
    )
    instance.initialize()
    assert instance.users is not None
    alice = instance.users.add("alice", "operator")
    instance.start()
    try:
        base = instance.ipc.discovery.base_url()  # type: ignore[union-attr]
        flags = ["--path", "wiki/inbox/one.md", "--actor", "mallory", "--actor-kind", "human"]
        args = {"argv": flags}
        status, answer = _rpc(base, alice, {"command": "trust attest", "args": args})
        assert status == 200, answer
        output = answer["result"]["output"]
        assert "alice" in output and "mallory" not in output, output
    finally:
        instance.shutdown()
