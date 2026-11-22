"""Who is acting: the authenticated identity when there is one, the typed name otherwise.

The control plane knows the caller of an HTTP or rpc request (chassis 0.4.2 puts it on
`request.caller`). A named user (`kdx users add`) is a real identity: whatever `--actor` says,
the actor recorded in a receipt, decision or attestation is that user. The shared owner token
and a local terminal carry no person, so there the typed name is still the actor.
"""

from __future__ import annotations

from typing import Any, Final

NAMED_USER: Final[str] = "user"


def bound_user(request: Any) -> str:
    """The named user whose token made this request; empty for the owner token or a terminal."""
    caller = getattr(request, "caller", None)
    if caller is None or getattr(caller, "source", "") != NAMED_USER:
        return ""
    return str(getattr(caller, "name", "") or "")


def acting_user(request: Any, default: str = "") -> str:
    """The actor of a write: the token's user if named, else the `--actor` option or *default*."""
    user = bound_user(request)
    if user:
        return user
    return str(request.option("actor", default))
