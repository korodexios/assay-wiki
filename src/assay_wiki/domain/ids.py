"""Identifiers that become file names: an id is a name, never a path.

Case, decision, transaction, receipt, plan and lock ids come from the command line and
are joined onto a folder to find their record. ``folder / f"{id}.json"`` with an id such
as ``../../contracts/kit`` walks out of the folder, so every such join goes through
``id_path``: an id that is not a plain name resolves to a path that cannot exist, so a
lookup simply finds nothing and a delete or overwrite can never reach another file.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

from korodexios_core.paths import id_path as core_id_path
from korodexios_core.paths import is_safe_id as core_is_safe_id

EMITTED_CODES: Final[tuple[str, ...]] = ()

NEVER_THERE: Final[str] = ".invalid-id"


def is_safe_id(value: object) -> bool:
    """Say whether *value* is a plain name (the core rule: one ASCII label, no device names)."""
    return core_is_safe_id(value)


def id_path(folder: Path, ident: object, suffix: str = ".json") -> Path:
    """Return ``folder/<ident><suffix>``, or a path that never exists for an unsafe id."""
    if not core_is_safe_id(ident):
        return folder / NEVER_THERE
    return core_id_path(folder, str(ident), suffix)
