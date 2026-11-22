"""assay-wiki: a deterministic gate and ledger between captured material and trusted knowledge.

The package root re-exports the version stamps every artifact carries; everything
deeper is importable but internal.
"""

from __future__ import annotations

from .version import (
    KIT_VERSION,
    POLICY_VERSION,
    PROJECT_NAME,
    PROTOCOL_VERSION,
    SCHEMA_VERSION,
    __version__,
    stamps,
)

__all__ = [
    "KIT_VERSION",
    "POLICY_VERSION",
    "PROJECT_NAME",
    "PROTOCOL_VERSION",
    "SCHEMA_VERSION",
    "__version__",
    "stamps",
]
