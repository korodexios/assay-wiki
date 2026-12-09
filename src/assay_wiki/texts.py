"""The console texts of assay-wiki in other languages (spec 0048 C-7).

The chassis translates a module's ``[ui]`` texts when the table names a domain
(``i18n = "assay-wiki"``) and the domain is registered. Catalogues live in
``locales/<locale>/assay-wiki.po``; a text with no translation stays English.
"""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Any, Final

DOMAIN: Final[str] = "assay-wiki"
LOCALES: Final[Path] = Path(__file__).resolve().parent / "locales"


def register_texts(context: Any) -> None:
    """Register the catalogue once per process; a chassis without i18n is left alone."""
    service = getattr(context, "i18n", None)
    if service is None:
        return
    with contextlib.suppress(OSError, ValueError, AttributeError):
        if DOMAIN not in service.domains():
            service.register(DOMAIN, LOCALES)
