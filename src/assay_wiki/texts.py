"""The console texts of assay-wiki in other languages (spec 0048 C-7).

The chassis translates a module's ``[ui]`` texts when the table names a domain
(``i18n = "assay-wiki"``) and the domain is registered. Catalogues live in
``locales/<locale>/assay-wiki.po``; a text with no translation stays English. A route that
answers in sentences asks :func:`words_for` for the reader's language.
"""

from __future__ import annotations

import contextlib
from functools import lru_cache
from pathlib import Path
from typing import Any, Final

from kdx_core import IpcRequest
from kdx_core.kernel import request_locale
from kdx_core.kernel.i18n import N_, I18n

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


class Words:
    """The sentences of one answer in one language; ``kdx locale extract`` reads the calls."""

    def __init__(self, locale: str) -> None:
        self._service = I18n(locale)
        self._service.register(DOMAIN, LOCALES)

    def translate(self, text: str, /, **fields: object) -> str:
        """Return *text* in this language, its ``{fields}`` filled."""
        return self._service.translate(text, domain=DOMAIN, **fields)

    def translate_plural(self, one: str, many: str, count: int, /) -> str:
        """Return the form of a counted sentence that *count* takes in this language."""
        return self._service.translate_plural(one, many, count, domain=DOMAIN)


@lru_cache(maxsize=16)
def words(locale: str) -> Words:
    """Return the sentences in *locale*; a catalogue is read once for each language."""
    return Words(locale)


def words_for(context: Any, request: IpcRequest) -> Words:
    """Return the sentences in the language the page of *request* is shown in."""
    return words(request_locale(context, request, DOMAIN))


__all__ = ["DOMAIN", "LOCALES", "N_", "Words", "register_texts", "words", "words_for"]
