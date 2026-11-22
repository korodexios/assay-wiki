"""Reading JSON that arrived from outside without letting its shape crash the command.

``json.loads`` raises ``RecursionError`` (not ``ValueError``) on deeply nested input, so a
200 kB file of ``[[[[...`` slipped past every ``except (OSError, ValueError)`` in the code
base and ended as an unhandled traceback with no JSON envelope. ``loads`` turns that into
the ``ValueError`` every caller already handles.
"""

from __future__ import annotations

from typing import Any, Final

from korodexios_core.jsonio import loads as core_loads

EMITTED_CODES: Final[tuple[str, ...]] = ()


def loads(text: str | bytes) -> Any:
    """Parse JSON; malformed or too deeply nested input is always a ``ValueError``."""
    return core_loads(text)
