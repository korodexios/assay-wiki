"""The reason-code registry: fixed, severity-stamped, enumerable, and self-explaining.

Every outcome — including the successes 'nothing new' and 'rejected' — embeds its
reason details, so an answer explains itself to a machine and to a human. A code the
registry does not declare is itself a contract failure: the system never invents a
reason at the call site.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

from ..contract.exitbands import band_range_name
from ..errors import ContractViolation
from ..version import SCHEMA_VERSION
from .jsonio import loads as json_loads

CODE_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[A-Z][A-Z0-9_]{2,}$")

EMITTED_CODES: Final[tuple[str, ...]] = (
    "REASON_REGISTRY_OK",
    "REASON_REGISTRY_INVALID",
    "REASON_REGISTRY_MISSING",
    "UNKNOWN_REASON_CODE",
    "REASON_CODE_UNREACHABLE",
)


class Severity(StrEnum):
    """How much attention a reason deserves. Fixed vocabulary, no others."""

    INFO = "info"
    SUCCESS = "success"
    WARNING = "warning"
    REVIEW = "review"
    ERROR = "error"

    @property
    def is_failure(self) -> bool:
        """Return True when this severity means something is not finished."""
        return self in (Severity.WARNING, Severity.REVIEW, Severity.ERROR)


@dataclass(frozen=True, slots=True)
class ReasonCode:
    """One registered reason: its severity, its human message, and the next action."""

    code: str
    severity: Severity
    message: str
    next_action: str = ""

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-friendly view of the registration."""
        return {
            "code": self.code,
            "severity": self.severity.value,
            "message": self.message,
            "next_action": self.next_action,
        }


class ReasonRegistry:
    """The codes the system is allowed to name, loaded from the pinned contract bundle."""

    def __init__(self, codes: Iterable[ReasonCode]) -> None:
        self._entries: tuple[ReasonCode, ...] = tuple(codes)
        by_code: dict[str, ReasonCode] = {}
        duplicates: set[str] = set()
        for entry in self._entries:
            if entry.code in by_code:
                duplicates.add(entry.code)
            else:
                by_code[entry.code] = entry
        self._by_code: dict[str, ReasonCode] = by_code
        self.duplicates: tuple[str, ...] = tuple(sorted(duplicates))

    def __len__(self) -> int:
        """Return how many distinct codes are registered."""
        return len(self._by_code)

    @property
    def entries(self) -> tuple[ReasonCode, ...]:
        """Return every registered code in declaration order."""
        return self._entries

    @property
    def codes(self) -> tuple[str, ...]:
        """Return every registered code name, sorted."""
        return tuple(sorted(self._by_code))

    def has(self, code: str) -> bool:
        """Return True when *code* is registered."""
        return str(code) in self._by_code

    def get(self, code: str) -> ReasonCode:
        """Return the registration for *code*; an unknown code is a contract failure."""
        entry = self._by_code.get(str(code))
        if entry is None:
            raise ContractViolation(
                f"unknown reason code {str(code)!r}: the registry does not declare it",
                hint="Register the code in contracts/reason_codes.json or fix the caller.",
            )
        return entry

    def counts_by_severity(self) -> dict[str, int]:
        """Return how many codes sit at each severity."""
        counts = {severity.value: 0 for severity in Severity}
        for entry in self._by_code.values():
            counts[entry.severity.value] += 1
        return counts

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-friendly view of the registry."""
        return {
            "codes": len(self._by_code),
            "duplicates": list(self.duplicates),
            "by_severity": self.counts_by_severity(),
        }


def load_registry(path: Path) -> ReasonRegistry:
    """Load and validate the registry; a malformed registry is fatal, never a hold."""
    if not path.is_file():
        raise ContractViolation(
            f"the reason-code registry {path} is declared by the bundle and missing",
            hint="Restore contracts/reason_codes.json; every outcome must name a registered code.",
        )
    try:
        payload = json_loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ContractViolation(
            f"the reason-code registry {path} is not readable JSON: {exc}",
            hint="Fix the registry file; an invalid contract is fatal, not a hold.",
        ) from exc
    if not isinstance(payload, dict):
        raise ContractViolation(f"the reason-code registry {path} must hold a JSON object")
    schema_version = str(payload.get("schema_version", ""))
    if schema_version != SCHEMA_VERSION:
        raise ContractViolation(
            f"the reason-code registry declares schema_version {schema_version!r}; "
            f"this build understands {SCHEMA_VERSION!r}",
            hint="Upgrade the build or the registry; never guess between versions.",
        )
    rows = payload.get("codes")
    if not isinstance(rows, list):
        raise ContractViolation(f"the reason-code registry {path} must declare a 'codes' list")
    codes: list[ReasonCode] = []
    problems: list[str] = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            problems.append(f"entry {index} is not an object")
            continue
        code = str(row.get("code", "")).strip()
        severity_text = str(row.get("severity", "")).strip().lower()
        message = str(row.get("message", "")).strip()
        next_action = str(row.get("next_action", "")).strip()
        if not CODE_PATTERN.match(code):
            problems.append(f"entry {index} declares the malformed code {code!r}")
            continue
        if severity_text not in {severity.value for severity in Severity}:
            problems.append(f"{code} declares the unknown severity {severity_text!r}")
            continue
        if not message:
            problems.append(f"{code} declares no human message")
            continue
        codes.append(ReasonCode(code, Severity(severity_text), message, next_action))
    if problems:
        raise ContractViolation(
            "the reason-code registry is malformed: " + "; ".join(problems[:6]),
            hint="Fix the registry; an invalid contract is fatal, not a hold.",
        )
    registry = ReasonRegistry(codes)
    if registry.duplicates:
        raise ContractViolation(
            "the reason-code registry declares duplicate codes: " + ", ".join(registry.duplicates),
            hint="One registration per code; a code with two meanings explains nothing.",
        )
    return registry


@dataclass(frozen=True, slots=True)
class ReasonDetail:
    """One reason, rendered from the registry, with the paths it speaks about."""

    code: str
    severity: str
    message: str
    next_action: str
    paths: tuple[str, ...] = ()

    @property
    def is_failure(self) -> bool:
        """Return True when this reason says something is not finished."""
        return Severity(self.severity).is_failure

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-friendly view of the reason."""
        return {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "next_action": self.next_action,
            "paths": list(self.paths),
        }


def detail_for(
    registry: ReasonRegistry,
    code: str,
    paths: Sequence[str] = (),
) -> ReasonDetail:
    """Render *code* through the registry; an unregistered code fails closed."""
    entry = registry.get(code)
    return ReasonDetail(
        code=entry.code,
        severity=entry.severity.value,
        message=entry.message,
        next_action=entry.next_action,
        paths=tuple(str(item) for item in paths),
    )


@dataclass(frozen=True, slots=True)
class Outcome:
    """A durable answer: a verdict, the band it exits with, and the reasons that explain it."""

    verdict: str
    band: int
    details: tuple[ReasonDetail, ...] = ()
    data: Mapping[str, Any] = field(default_factory=dict)

    @property
    def exit_code(self) -> int:
        """Return the process exit code a host branches on."""
        return int(self.band)

    @property
    def worst_severity(self) -> str:
        """Return the most severe reason carried, or 'info' when there is none."""
        order = ("info", "success", "warning", "review", "error")
        worst = "info"
        for detail in self.details:
            if order.index(detail.severity) > order.index(worst):
                worst = detail.severity
        return worst

    def as_dict(self) -> dict[str, Any]:
        """Return the self-explaining envelope every command prints."""
        return {
            "verdict": self.verdict,
            "exit_code": self.exit_code,
            "band": band_range_name(self.exit_code),
            "worst_severity": self.worst_severity,
            "reasons": [detail.as_dict() for detail in self.details],
            "data": dict(self.data),
        }
