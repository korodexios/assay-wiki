"""Spec 0017 acceptance: policy as a pinned domain object with honest scope answers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from assay_wiki.domain.policy import (
    LIMIT_NAMES,
    automatic_promotions,
    effective,
    load_policy,
    promotion_budget,
    retention_class,
)
from assay_wiki.modules.policy.module import _policy_check_command, _policy_show_command
from assay_wiki.modules.sweep.module import _sweep_command
from tests.conftest import REPO_ROOT, module_of, request_for

SCHEMA_DIR = REPO_ROOT / "contracts"


class SimpleReport:
    """A stand-in bundle report: drift is the only thing the gate reads from it."""

    def __init__(self, *, ok: bool, fingerprint: str) -> None:
        self.ok = ok
        self.fingerprint = fingerprint


def discovered(name: str) -> Any:
    """Return the module namespace the chassis actually imported and runs."""
    import sys

    return sys.modules[f"korodexios_ext_modules_{name}.module"]


def policy(chassis: Any) -> Any:
    """Return the policy module."""
    return module_of(chassis, "policy")


def published() -> dict[str, Any]:
    """Return the published policy contract."""
    return dict(json.loads((SCHEMA_DIR / "policy.json").read_text(encoding="utf-8")))


def test_the_view_is_the_published_policy(chassis: Any) -> None:
    view = policy(chassis).view()
    contract = published()
    assert view.policy_version == contract["policy_version"]
    for name in LIMIT_NAMES:
        assert view.limits[name] == contract["limits"][name]
    assert view.retention["receipts"] == "payload"
    assert view.promotion_mode == "reviewed"
    assert view.bundle_fingerprint
    assert _policy_show_command(request_for(chassis)) == 0


def test_a_scope_inside_every_limit(chassis: Any) -> None:
    exceeded, within = policy(chassis).check({"max_files": 10, "max_notes_touched": 1})
    assert within is True
    assert exceeded == ()
    assert _policy_check_command(request_for(chassis, max_notes_touched="1")) == 0


def test_a_scope_over_a_limit_routes_to_review(chassis: Any) -> None:
    exceeded, within = policy(chassis).check({"max_notes_touched": 999})
    assert within is False
    assert exceeded[0]["limit"] == "max_notes_touched"
    assert exceeded[0]["attempted"] == 999
    assert exceeded[0]["over_by"] == exceeded[0]["attempted"] - exceeded[0]["limit_value"]
    assert _policy_check_command(request_for(chassis, max_notes_touched="999")) == 30


def test_an_unregistered_limit_is_a_validation_failure(chassis: Any) -> None:
    codes, _ = policy(chassis).scope_from(["max_files=1", "bogus=2"])
    assert codes == ("POLICY_UNREGISTERED_LIMIT",)
    assert _policy_check_command(request_for(chassis, scope=["bogus=2"])) == 20


def test_drift_blocks_the_policy_answer(chassis: Any, monkeypatch: Any) -> None:
    monkeypatch.setattr(
        discovered("policy"),
        "bundle_report",
        lambda context: SimpleReport(ok=False, fingerprint="0" * 64),
    )
    view = policy(chassis).view()
    assert view.bundle_fingerprint == "0" * 64
    assert policy(chassis).blocked() is True
    assert _policy_show_command(request_for(chassis)) == 12


def test_the_automatic_budget_comes_from_the_ledger(
    chassis: Any, vault: Path, monkeypatch: Any
) -> None:
    from tests.test_transactions import approved

    chain = approved(chassis, vault)
    txn = module_of(chassis, "txn")
    result = txn.apply_proposal(chain["typed"].proposal_id, mode="automatic")
    assert result.kind == "applied", result.codes
    rows = [item.as_record() for item in module_of(chassis, "receipts").receipts()]
    assert automatic_promotions(rows) == 1
    view = policy(chassis).view()
    assert promotion_budget(view, 1) == view.limits["max_auto_promotions"] - 1
    monkeypatch.setattr(policy(chassis), "budget", lambda: 0)
    refused = txn.apply_proposal("pr-does-not-exist", mode="automatic")
    assert refused.kind == "held"
    assert refused.codes == ("POLICY_SCOPE_EXCEEDED",)


def test_automatic_mode_makes_the_doctor_warn(chassis: Any, monkeypatch: Any) -> None:
    module = policy(chassis)
    monkeypatch.setattr(module, "promotion_mode", lambda: "automatic")
    names = {(check.name, str(check.severity)) for check in module.diagnostics()}
    assert ("policy-mode", "warning") in names
    monkeypatch.setattr(module, "promotion_mode", lambda: "reviewed")
    names = {(check.name, str(check.severity)) for check in module.diagnostics()}
    assert ("policy-mode", "info") in names


def test_retention_classes_are_published(chassis: Any) -> None:
    view = policy(chassis).view()
    assert retention_class(view, "staging") == ("none", "POLICY_RETENTION_CLASS")
    assert retention_class(view, "receipts") == ("payload", "POLICY_RETENTION_CLASS")
    assert retention_class(view, "nope")[1] == "POLICY_UNREGISTERED_LIMIT"
    assert policy(chassis).retention("backups") == "none"


def test_configuration_may_only_tighten() -> None:
    payload = published()
    tighter = effective(payload, overrides={"max_files": 5, "max_notes_touched": 999})
    assert tighter.limits["max_files"] == 5
    assert tighter.limits["max_notes_touched"] == payload["limits"]["max_notes_touched"]
    assert tighter.tightened == ("max_files",)


def test_the_policy_module_loads_the_pinned_file() -> None:
    payload = load_policy(SCHEMA_DIR)
    assert payload["promotion_mode"] == "reviewed"
    assert set(payload["retention"].values()) <= {"payload", "metadata", "none"}


def test_txn_takes_its_caps_from_policy(chassis: Any) -> None:
    txn = module_of(chassis, "txn")
    view = policy(chassis).view()
    assert txn.max_operations() == min(
        view.limits["max_operations"], txn.config.get_int("max_operations", 20)
    )
    assert txn.promotion_mode() == "reviewed"


def test_the_sweep_stops_at_the_policy_pass_cap(
    chassis: Any, vault: Path, monkeypatch: Any
) -> None:
    from tests.test_transactions import approved

    approved(chassis, vault)
    assert module_of(chassis, "sweep").decision_cap() > 0
    monkeypatch.setattr(module_of(chassis, "sweep"), "decision_cap", lambda: 0)
    result = module_of(chassis, "sweep").sweep()
    assert result.applied == []
    assert result.deferred == 1
    assert "POLICY_SCOPE_EXCEEDED" in result.codes
    assert "SWEEP_NOTHING" not in result.codes
    assert not (vault / "wiki/inbox/chassis.md").exists()
    assert _sweep_command(request_for(chassis)) == 10
