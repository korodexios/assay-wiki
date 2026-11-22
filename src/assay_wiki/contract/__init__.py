"""The contract bundle: hash-pinned schemas, policy, and manifests the system verifies itself.

The exit bands are imported eagerly; the bundle helpers are loaded on attribute access
so that `assay_wiki.errors` (which needs the bands) and `assay_wiki.contract.bundle`
(which needs the errors) never form an import cycle.
"""

from __future__ import annotations

from typing import Any

from .exitbands import (
    BAND_MEANINGS,
    BAND_RANGES,
    ExitBand,
    band_meaning,
    band_range_name,
    is_published_band,
)

_LAZY = {
    "BundleFinding": "bundle",
    "BundleReport": "bundle",
    "ContractPin": "bundle",
    "KitStamps": "bundle",
    "bundle_fingerprint": "bundle",
    "contract_root": "bundle",
    "read_kit": "bundle",
    "stamp_violations": "bundle",
    "verify_bundle": "bundle",
}

__all__ = [
    "BAND_MEANINGS",
    "BAND_RANGES",
    "BundleFinding",
    "BundleReport",
    "ContractPin",
    "ExitBand",
    "KitStamps",
    "band_meaning",
    "band_range_name",
    "bundle_fingerprint",
    "contract_root",
    "is_published_band",
    "read_kit",
    "stamp_violations",
    "verify_bundle",
]


def __getattr__(name: str) -> Any:
    """Load a bundle helper the first time it is reached for."""
    module_name = _LAZY.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from importlib import import_module

    value = getattr(import_module(f".{module_name}", __name__), name)
    globals()[name] = value
    return value
