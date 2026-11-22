"""The domain vocabulary, as data: layers, reasons, and the objects every surface shares."""

from __future__ import annotations

from .layout import (
    LAYER_RAW,
    LAYER_REVIEW,
    LAYER_WIKI,
    LAYERS,
    LayerFinding,
    PathClass,
    VaultLayout,
    normalize_layer_name,
)
from .reasons import (
    Outcome,
    ReasonCode,
    ReasonDetail,
    ReasonRegistry,
    Severity,
    detail_for,
    load_registry,
)

__all__ = [
    "LAYERS",
    "LAYER_RAW",
    "LAYER_REVIEW",
    "LAYER_WIKI",
    "LayerFinding",
    "Outcome",
    "PathClass",
    "ReasonCode",
    "ReasonDetail",
    "ReasonRegistry",
    "Severity",
    "VaultLayout",
    "detail_for",
    "load_registry",
    "normalize_layer_name",
]
