"""Policy as a domain object: the published envelope the system runs inside.

One pinned file declares the numeric limits, the retention classes, and the legal promotion
modes. A scope violation is not an error: it routes the work to Review, which is the
system's dominant failure mode. Only an unregistered limit name is a validation failure.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from ..errors import ContractViolation
from .jsonio import loads as json_loads

POLICY_CONTRACT: Final[str] = "policy.json"

LIMIT_NAMES: Final[tuple[str, ...]] = (
    "max_files",
    "max_lines",
    "max_runtime_seconds",
    "max_model_calls",
    "max_tokens",
    "max_notes_touched",
    "max_operations",
    "max_decisions_per_pass",
    "max_auto_promotions",
)

RETENTION_CLASSES: Final[tuple[str, ...]] = ("payload", "metadata", "none")

MODE_REVIEWED: Final[str] = "reviewed"
MODE_AUTOMATIC: Final[str] = "automatic"
PROMOTION_MODES: Final[tuple[str, ...]] = (MODE_REVIEWED, MODE_AUTOMATIC)

EMITTED_CODES: Final[tuple[str, ...]] = (
    "POLICY_WITHIN_SCOPE",
    "POLICY_SCOPE_EXCEEDED",
    "POLICY_UNREGISTERED_LIMIT",
    "POLICY_SCOPE_INVALID",
    "POLICY_RETENTION_CLASS",
    "POLICY_MODE_REVIEWED",
    "POLICY_MODE_AUTOMATIC",
    "POLICY_STAMP_MISMATCH",
)


@dataclass(frozen=True, slots=True)
class PolicyView:
    """The effective policy, stamped with the bundle it came from."""

    limits: Mapping[str, int]
    retention: Mapping[str, str]
    promotion_mode: str
    policy_version: str
    bundle_fingerprint: str
    tightened: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        """Return the command-facing view."""
        return {
            "limits": dict(self.limits),
            "retention": dict(self.retention),
            "promotion_mode": self.promotion_mode,
            "policy_version": self.policy_version,
            "bundle_fingerprint": self.bundle_fingerprint,
            "tightened": list(self.tightened),
        }


def load_policy(contract_dir: Path) -> Mapping[str, Any]:
    """Read the published policy, refusing a file that cannot be read."""
    path = contract_dir / POLICY_CONTRACT
    try:
        payload = json_loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ContractViolation(
            f"the published policy at {path.name} cannot be read",
            hint="Restore the policy contract and re-pin the bundle.",
        ) from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("limits"), dict):
        raise ContractViolation(
            f"the published policy at {path.name} has no limits table",
            hint="Restore the policy contract and re-pin the bundle.",
        )
    return payload


def effective(
    payload: Mapping[str, Any],
    *,
    overrides: Mapping[str, int] | None = None,
    module_promotion_mode: str = "",
    bundle_fingerprint: str = "",
) -> PolicyView:
    """Combine the published policy with configuration.

    Configuration may only tighten: the effective limit is the tighter of the published
    number and the configured one, so no setting can widen the published envelope. The
    promotion mode is automatic only when both the policy and the calling module say so.
    """
    published = {str(key): int(value) for key, value in payload.get("limits", {}).items()}
    limits: dict[str, int] = {}
    tightened: list[str] = []
    for name in LIMIT_NAMES:
        base = published.get(name)
        if base is None:
            base = 0
        configured = (overrides or {}).get(name)
        value = base
        if configured is not None and 0 < configured < base:
            value = configured
            tightened.append(name)
        limits[name] = value
    retention = {
        str(key): str(value)
        for key, value in payload.get("retention", {}).items()
        if str(value) in RETENTION_CLASSES
    }
    mode = str(payload.get("promotion_mode", MODE_REVIEWED))
    if mode not in PROMOTION_MODES:
        mode = MODE_REVIEWED
    if module_promotion_mode and module_promotion_mode != mode:
        mode = MODE_REVIEWED
    return PolicyView(
        limits=limits,
        retention=retention,
        promotion_mode=mode,
        policy_version=str(payload.get("policy_version", "1")),
        bundle_fingerprint=bundle_fingerprint,
        tightened=tuple(tightened),
    )


def unknown_limits(names: Iterable[str]) -> tuple[str, ...]:
    """Return the limit names that are not part of the published policy."""
    return tuple(sorted({name for name in names if name not in LIMIT_NAMES}))


def check_scope(
    view: PolicyView, scope: Mapping[str, int]
) -> tuple[tuple[Mapping[str, Any], ...], bool]:
    """Compare an intended scope with the envelope.

    Returns the exceeded limits and whether the scope fits. An exceeded limit is a route to
    Review, never an error.
    """
    exceeded: list[dict[str, Any]] = []
    for name, attempted in sorted(scope.items()):
        if name not in LIMIT_NAMES:
            continue
        limit = view.limits.get(name, 0)
        if attempted > limit:
            exceeded.append(
                {
                    "limit": name,
                    "limit_value": limit,
                    "attempted": attempted,
                    "over_by": attempted - limit,
                }
            )
    return tuple(exceeded), not exceeded


def retention_class(view: PolicyView, kind: str) -> tuple[str, str]:
    """Return the retention class for a record kind, and the code that explains it."""
    value = view.retention.get(kind)
    if value is None:
        return "metadata", "POLICY_UNREGISTERED_LIMIT"
    return value, "POLICY_RETENTION_CLASS"


def automatic_promotions(receipts: Sequence[Mapping[str, Any]]) -> int:
    """Count the automatic promotions the receipt ledger already records.

    Derived from the ledger itself: there is no counter of its own, and no second store.
    """
    total = 0
    for row in receipts:
        if str(row.get("verdict", "")) != "pass":
            continue
        transaction = row.get("transaction")
        mode = ""
        if isinstance(transaction, Mapping):
            mode = str(transaction.get("mode", ""))
        if not mode:
            mode = str(row.get("mode", ""))
        if mode == MODE_AUTOMATIC:
            total += 1
    return total


def promotion_budget(view: PolicyView, used: int) -> int:
    """Return how many automatic promotions the ledger may still hold."""
    return max(0, int(view.limits.get("max_auto_promotions", 0)) - used)


def mode_codes(view: PolicyView) -> tuple[str, ...]:
    """Return the code that states the promotion posture honestly."""
    if view.promotion_mode == MODE_AUTOMATIC:
        return ("POLICY_MODE_AUTOMATIC",)
    return ("POLICY_MODE_REVIEWED",)


__all__ = [
    "EMITTED_CODES",
    "LIMIT_NAMES",
    "MODE_AUTOMATIC",
    "MODE_REVIEWED",
    "POLICY_CONTRACT",
    "PROMOTION_MODES",
    "RETENTION_CLASSES",
    "PolicyView",
    "automatic_promotions",
    "check_scope",
    "effective",
    "load_policy",
    "mode_codes",
    "promotion_budget",
    "retention_class",
    "unknown_limits",
]
