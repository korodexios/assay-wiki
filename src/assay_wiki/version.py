"""Version stamps: every assay-wiki artifact carries kit, schema, protocol, and policy."""

from __future__ import annotations

from typing import Final

PROJECT_NAME: Final[str] = "assay-wiki"
__version__: Final[str] = "0.4.0"

KIT_VERSION: Final[str] = __version__
"""The build of the contract bundle this code understands."""

SCHEMA_VERSION: Final[str] = "1"
"""The shape version of every contract document this code reads."""

PROTOCOL_VERSION: Final[str] = "1"
"""The proposal/decision/receipt protocol version spoken with hosts and agents."""

POLICY_VERSION: Final[str] = "1"
"""The version of the policy vocabulary (limits, retention classes, promotion modes)."""

CHASSIS_VERSION: Final[str] = "0.11.1"
"""The chassis release this project was built and tested against."""


def stamps() -> dict[str, str]:
    """Return the four stamps every durable artifact must carry."""
    return {
        "kit": KIT_VERSION,
        "schema": SCHEMA_VERSION,
        "protocol": PROTOCOL_VERSION,
        "policy": POLICY_VERSION,
    }
