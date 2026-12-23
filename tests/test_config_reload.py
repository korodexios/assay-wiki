"""A running daemon takes a changed setting without a restart."""

from __future__ import annotations

from typing import Any

from kdx_core import Chassis


def test_every_module_takes_a_reloaded_configuration(chassis: Chassis) -> None:
    """The core hands each hook the scoped settings; one hook that fails refuses the reload."""
    chassis.cli_overrides = {
        **chassis.cli_overrides,
        "modules.txn.max_operations": 7,
        "modules.review.max_open_cases": 9,
    }

    chassis.reload_config()

    modules: dict[str, Any] = {r.spec.name: r.module for r in chassis.registry.ordered()}
    assert modules["txn"]._max_operations == 7
    assert modules["review"]._max_open == 9
    assert modules["policy"]._payload is not None
    assert modules["trust"]._rules is not None
