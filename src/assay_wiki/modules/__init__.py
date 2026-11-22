"""The assay-wiki module battery: one decoupled module per domain feature.

This directory is a discovery root (core.modules.extra_paths), not a package the
kernel imports: the chassis walks it and loads each child through its manifest.
"""

from __future__ import annotations
