"""Intent-scoped access over registered collections, failing closed.

Access answers before any content is opened. Nothing registered, nothing owned, or two
owners means no. An explanation names the rule and grants nothing.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from ..errors import ContractViolation
from .jsonio import loads as json_loads

ACCESS_CONTRACT: Final[str] = "access.json"

INTENTS: Final[tuple[str, ...]] = (
    "read",
    "index",
    "model",
    "advise",
    "propose",
    "apply",
    "create",
)
MODES: Final[tuple[str, ...]] = ("managed", "human", "read_only")
PROTECTIONS: Final[tuple[str, ...]] = ("no_read", "protected_tags", "human_synthesis")
WRITE_INTENTS: Final[tuple[str, ...]] = ("propose", "apply", "create")
READ_INTENTS: Final[tuple[str, ...]] = ("read", "index", "model", "advise")

ACTOR_AUTOMATION: Final[str] = "automation"
ACTOR_HUMAN: Final[str] = "human"

ALLOWED: Final[str] = "allowed"
REFUSED: Final[str] = "refused"
HELD: Final[str] = "held"

EMITTED_CODES: Final[tuple[str, ...]] = (
    "ACCESS_ALLOWED",
    "ACCESS_DENIED",
    "ACCESS_UNREGISTERED",
    "ACCESS_AMBIGUOUS_OWNERSHIP",
    "ACCESS_NO_READ",
    "ACCESS_PROTECTED_TAG",
    "ACCESS_EXPLAIN_ONLY",
)


@dataclass(frozen=True, slots=True)
class Collection:
    """One registered area of the vault."""

    name: str
    prefix: str
    mode: str
    intents: tuple[str, ...]
    protections: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AccessContract:
    """The registered access model."""

    intents: tuple[str, ...]
    modes: tuple[str, ...]
    protections: tuple[str, ...]
    write_intents: tuple[str, ...]
    read_intents: tuple[str, ...]
    protected_tags: tuple[str, ...]
    human_synthesis_tags: tuple[str, ...]
    collections: tuple[Collection, ...]

    def as_dict(self) -> dict[str, Any]:
        """Return the command-facing view of the registration."""
        return {
            "intents": list(self.intents),
            "modes": list(self.modes),
            "protections": list(self.protections),
            "write_intents": list(self.write_intents),
            "read_intents": list(self.read_intents),
            "protected_tags": list(self.protected_tags),
            "human_synthesis_tags": list(self.human_synthesis_tags),
            "collections": [
                {
                    "name": item.name,
                    "prefix": item.prefix,
                    "mode": item.mode,
                    "intents": list(item.intents),
                    "protections": list(item.protections),
                }
                for item in self.collections
            ],
        }


@dataclass(frozen=True, slots=True)
class AccessDecision:
    """What access said, and the rule that answered."""

    kind: str
    codes: tuple[str, ...]
    collection: str
    mode: str
    protections: tuple[str, ...]
    rule: str

    @property
    def allowed(self) -> bool:
        """True only when the intent is allowed."""
        return self.kind == ALLOWED

    def as_dict(self) -> dict[str, Any]:
        """Return the command-facing decision."""
        return {
            "allowed": self.allowed,
            "kind": self.kind,
            "collection": self.collection,
            "mode": self.mode,
            "protections": list(self.protections),
            "rule": self.rule,
            "codes": list(self.codes),
        }


def normalise(path: str) -> str:
    """Return a vault-relative path with forward slashes and no leading ./."""
    cleaned = str(path).replace("\\", "/").strip().lstrip("/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned


def load_access(contract_dir: Path) -> AccessContract:
    """Read the registered access model, refusing a file that cannot be read."""
    path = contract_dir / ACCESS_CONTRACT
    try:
        payload = json_loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ContractViolation(
            f"the access contract at {path.name} cannot be read",
            hint="Restore contracts/access.json and re-pin the bundle.",
        ) from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("collections"), list):
        raise ContractViolation(
            f"the access contract at {path.name} declares no collections",
            hint="Restore contracts/access.json and re-pin the bundle.",
        )
    collections: list[Collection] = []
    for row in payload["collections"]:
        if not isinstance(row, dict):
            continue
        collections.append(
            Collection(
                name=str(row.get("name", "")),
                prefix=normalise(str(row.get("prefix", ""))),
                mode=str(row.get("mode", "")),
                intents=tuple(str(item) for item in row.get("intents", ())),
                protections=tuple(str(item) for item in row.get("protections", ())),
            )
        )
    return AccessContract(
        intents=tuple(str(item) for item in payload.get("intents", INTENTS)),
        modes=tuple(str(item) for item in payload.get("modes", MODES)),
        protections=tuple(str(item) for item in payload.get("protections", PROTECTIONS)),
        write_intents=tuple(str(item) for item in payload.get("write_intents", WRITE_INTENTS)),
        read_intents=tuple(str(item) for item in payload.get("read_intents", READ_INTENTS)),
        protected_tags=tuple(str(item) for item in payload.get("protected_tags", ())),
        human_synthesis_tags=tuple(str(item) for item in payload.get("human_synthesis_tags", ())),
        collections=tuple(collections),
    )


def ambiguous_prefixes(contract: AccessContract) -> tuple[str, ...]:
    """Return the prefixes two or more collections claim."""
    seen: dict[str, int] = {}
    for item in contract.collections:
        seen[item.prefix] = seen.get(item.prefix, 0) + 1
    return tuple(sorted(prefix for prefix, count in seen.items() if count > 1))


def owner(contract: AccessContract, path: str) -> tuple[Collection | None, str]:
    """Return the longest-prefix owner of a path, and the code that explains a stop."""
    cleaned = normalise(path)
    matches = [item for item in contract.collections if cleaned.startswith(item.prefix)]
    if not matches:
        return None, "ACCESS_UNREGISTERED"
    longest = max(len(item.prefix) for item in matches)
    claimed = [item for item in matches if len(item.prefix) == longest]
    if len(claimed) > 1:
        return None, "ACCESS_AMBIGUOUS_OWNERSHIP"
    return claimed[0], ""


def evaluate(
    contract: AccessContract,
    intent: str,
    path: str,
    *,
    tags: Sequence[str] = (),
    actor: str = ACTOR_AUTOMATION,
) -> AccessDecision:
    """Answer one intent over one path under the registered collections."""
    if intent not in contract.intents:
        return AccessDecision(
            kind=REFUSED,
            codes=("ACCESS_UNREGISTERED",),
            collection="",
            mode="",
            protections=(),
            rule=f"intent {intent} is not registered",
        )
    claimed, stop = owner(contract, path)
    if claimed is None:
        return AccessDecision(
            kind=REFUSED,
            codes=(stop,),
            collection="",
            mode="",
            protections=(),
            rule=f"no single collection owns {normalise(path)}",
        )
    if intent not in claimed.intents:
        return AccessDecision(
            kind=REFUSED,
            codes=("ACCESS_DENIED",),
            collection=claimed.name,
            mode=claimed.mode,
            protections=claimed.protections,
            rule=f"{claimed.name} does not register the {intent} intent",
        )
    if "no_read" in claimed.protections and intent in contract.read_intents:
        return AccessDecision(
            kind=REFUSED,
            codes=("ACCESS_NO_READ",),
            collection=claimed.name,
            mode=claimed.mode,
            protections=claimed.protections,
            rule=f"{claimed.name} is protected no-read; the content was never opened",
        )
    if intent in contract.write_intents:
        if claimed.mode == "read_only":
            return AccessDecision(
                kind=REFUSED,
                codes=("ACCESS_DENIED",),
                collection=claimed.name,
                mode=claimed.mode,
                protections=claimed.protections,
                rule=f"{claimed.name} is read-only: nothing may write it",
            )
        if claimed.mode == "human" and actor != ACTOR_HUMAN:
            return AccessDecision(
                kind=REFUSED,
                codes=("ACCESS_DENIED",),
                collection=claimed.name,
                mode=claimed.mode,
                protections=claimed.protections,
                rule=f"{claimed.name} changes only through a human decision",
            )
    claimed_tags = {str(tag) for tag in tags}
    if "protected_tags" in claimed.protections and claimed_tags & set(contract.protected_tags):
        return AccessDecision(
            kind=HELD,
            codes=("ACCESS_PROTECTED_TAG",),
            collection=claimed.name,
            mode=claimed.mode,
            protections=claimed.protections,
            rule="a protected classification tag cannot be moved by an ordinary patch",
        )
    if (
        "human_synthesis" in claimed.protections
        and claimed_tags & set(contract.human_synthesis_tags)
        and intent in ("propose", "apply")
        and actor != ACTOR_HUMAN
    ):
        return AccessDecision(
            kind=REFUSED,
            codes=("ACCESS_DENIED",),
            collection=claimed.name,
            mode=claimed.mode,
            protections=claimed.protections,
            rule="human-authored synthesis cannot be authored or revised by a proposal",
        )
    return AccessDecision(
        kind=ALLOWED,
        codes=("ACCESS_ALLOWED",),
        collection=claimed.name,
        mode=claimed.mode,
        protections=claimed.protections,
        rule=f"{claimed.name} registers {intent} under mode {claimed.mode}",
    )


__all__ = [
    "ACCESS_CONTRACT",
    "ACTOR_AUTOMATION",
    "ACTOR_HUMAN",
    "ALLOWED",
    "EMITTED_CODES",
    "HELD",
    "INTENTS",
    "MODES",
    "PROTECTIONS",
    "READ_INTENTS",
    "REFUSED",
    "WRITE_INTENTS",
    "AccessContract",
    "AccessDecision",
    "Collection",
    "ambiguous_prefixes",
    "evaluate",
    "load_access",
    "normalise",
    "owner",
]
