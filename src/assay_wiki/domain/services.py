"""Decoupled access to another module's services.

A module never imports another module's package: it asks the registry for a named
attribute. That keeps the battery independently discoverable and keeps the chassis'
own lifecycle (which instance is live, and whether it is enabled) the only authority.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from korodexios_core.kernel.context import CoreContext

from ..contract.bundle import BundleReport
from ..errors import AssayError
from .layout import VaultLayout
from .reasons import ReasonRegistry
from .scan import ScanReport
from .sources import SourceIdentity
from .verdict import Verdict


def module_attribute(context: CoreContext | None, name: str, attribute: str) -> Any:
    """Return another module's attribute, calling it when it is a getter; None when absent."""
    if context is None:
        return None
    registry = context.registry
    if registry is None:
        return None
    record = registry.get(name)
    if record is None:
        return None
    value = getattr(record.module, attribute, None)
    if callable(value):
        try:
            return value()
        except (AssayError, OSError, ValueError):
            return None
    return value


def module_instance(context: CoreContext | None, name: str) -> Any:
    """Return a registered module object, duck-typed across discovery, or None."""
    if context is None:
        return None
    registry = context.registry
    if registry is None:
        return None
    record = registry.get(name)
    return getattr(record, "module", None) if record is not None else None


def vault_layout(context: CoreContext | None) -> VaultLayout | None:
    """Return the vault layout the vault module owns, or None when it is not registered."""
    value = module_attribute(context, "vault", "layout")
    return value if isinstance(value, VaultLayout) else None


def reason_registry(context: CoreContext | None) -> ReasonRegistry | None:
    """Return the loaded reason registry, or None when the reasons module is not registered."""
    value = module_attribute(context, "reasons", "registry")
    return value if isinstance(value, ReasonRegistry) else None


def bundle_report(context: CoreContext | None) -> BundleReport | None:
    """Return the last contract-bundle report the selfcheck module produced."""
    value = module_attribute(context, "selfcheck", "report")
    return value if isinstance(value, BundleReport) else None


def contract_dir_of(context: CoreContext | None) -> Path | None:
    """Return the contract directory selfcheck resolves, falling back to the vault role."""
    if context is not None and context.registry is not None:
        record = context.registry.get("selfcheck")
        getter = getattr(getattr(record, "module", None), "contract_dir", None) if record else None
        if callable(getter):
            try:
                value = getter(context)
            except (AssayError, OSError, ValueError):
                value = None
            if isinstance(value, Path):
                return value
    layout = vault_layout(context)
    if layout is None:
        return None
    return layout.root / layout.contract_dir


def source_records(context: CoreContext | None) -> tuple[SourceIdentity, ...]:
    """Return the durable source records the identity module owns."""
    value = module_attribute(context, "identity", "records")
    return tuple(value) if isinstance(value, tuple) else ()


def scan_report(context: CoreContext | None) -> ScanReport | None:
    """Return the last scan the scan module produced, or None."""
    value = module_attribute(context, "scan", "report")
    return value if isinstance(value, ScanReport) else None


def verdict_of(context: CoreContext | None) -> Verdict | None:
    """Return the preflight verdict, or None when the gate is not registered."""
    value = module_attribute(context, "preflight", "verdict")
    return value if isinstance(value, Verdict) else None
