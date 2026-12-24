"""The contract bundle: what the system pins about itself, and how it proves the pins hold.

The pins live in generated code (contract/pins.py) so that editing a schema without
re-pinning is a change to the *code*, not a silent change to a data file. The chassis
verifies the same rows through 'kdx contracts check'; kdx-wiki verifies them again
before any work starts and blocks on drift.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from kdx_core.kernel.contracts import ContractRow, verify_contracts

from kdx_wiki.domain.jsonio import loads as json_loads

from ..errors import ContractViolation
from ..version import CHASSIS_VERSION, KIT_VERSION, POLICY_VERSION, PROTOCOL_VERSION, SCHEMA_VERSION

EMITTED_CODES: Final[tuple[str, ...]] = (
    "CONTRACT_MISSING",
    "CONTRACT_BUNDLE_OK",
    "CONTRACT_DRIFT_DETECTED",
    "CONTRACT_FILE_MISSING",
    "CONTRACT_SCHEMA_VERSION_UNSUPPORTED",
    "VERSION_STAMP_MISMATCH",
    "SELF_CHECK_OK",
)

KIT_FILENAME: Final[str] = "kit.json"


@dataclass(frozen=True, slots=True)
class ContractPin:
    """One declared contract file: where it is, what it hashes to, and how it merges."""

    path: str
    sha256: str
    classification: str = "contract"
    merge_policy: str = "pinned"

    def as_row(self) -> ContractRow:
        """Return the chassis ContractRow for this pin."""
        return ContractRow(
            path=self.path,
            sha256=self.sha256,
            classification=self.classification,
            merge_policy=self.merge_policy,
        )


@dataclass(frozen=True, slots=True)
class BundleFinding:
    """One contract file that did not answer to its pin."""

    kind: str
    path: str
    declared: str
    actual: str

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-friendly view of the finding."""
        return {
            "kind": self.kind,
            "path": self.path,
            "declared": self.declared,
            "actual": self.actual,
        }


@dataclass(frozen=True, slots=True)
class BundleReport:
    """What the bundle looked like when it was verified. Nothing was written."""

    declared: int
    verified: tuple[str, ...]
    drifted: tuple[BundleFinding, ...]
    missing: tuple[BundleFinding, ...]
    fingerprint: str

    @property
    def ok(self) -> bool:
        """Return True when every declared file is present and matches its pin."""
        return not self.drifted and not self.missing

    def summary(self) -> str:
        """Return the one-line counts a report prints."""
        parts = [f"{self.declared} declared", f"{len(self.verified)} match"]
        if self.drifted:
            parts.append(f"{len(self.drifted)} drifted")
        if self.missing:
            parts.append(f"{len(self.missing)} missing")
        return ", ".join(parts)

    def as_dict(self) -> dict[str, Any]:
        """Return the full report."""
        return {
            "declared": self.declared,
            "verified": list(self.verified),
            "drifted": [finding.as_dict() for finding in self.drifted],
            "missing": [finding.as_dict() for finding in self.missing],
            "fingerprint": self.fingerprint,
            "ok": self.ok,
        }


@dataclass(frozen=True, slots=True)
class KitStamps:
    """The stamps the kit declares: the versions everything else must agree with."""

    schema_version: str
    project: str
    kit: str
    schema: str
    protocol: str
    policy: str
    chassis: str
    layers: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-friendly view of the stamps."""
        return {
            "schema_version": self.schema_version,
            "project": self.project,
            "kit": self.kit,
            "schema": self.schema,
            "protocol": self.protocol,
            "policy": self.policy,
            "chassis": self.chassis,
            "layers": list(self.layers),
        }


def contract_root(home: Path, configured: str) -> Path:
    """Resolve the contract directory under the project home, as the chassis resolves it."""
    candidate = Path(configured or "contracts")
    return candidate if candidate.is_absolute() else home / candidate


def bundle_fingerprint(pins: Sequence[ContractPin]) -> str:
    """Return one hash over the rules a run is bound to: every contract, and the shape versions.

    kit.json names the release and the chassis, not a rule, so a release that changes no
    contract leaves the fingerprint alone and an open Review case stays answerable.
    """
    lines = [f"{pin.path}:{pin.sha256}" for pin in sorted(pins, key=lambda p: p.path)]
    rules = [line for line in lines if not line.startswith("kit.json:")]
    rules.append(f"versions:{SCHEMA_VERSION}:{PROTOCOL_VERSION}:{POLICY_VERSION}")
    material = "\n".join(rules)
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def verify_bundle(root: Path, pins: Sequence[ContractPin]) -> BundleReport:
    """Hash every pinned file and compare; never write one, never guess a replacement."""
    if not pins:
        raise ContractViolation(
            "no contract files are pinned, so the system cannot verify itself",
            hint="Run 'make pin' to generate contract/pins.py from the files under contracts/.",
        )
    report = verify_contracts([pin.as_row() for pin in pins], root)
    drifted = tuple(
        BundleFinding("drift", item.path, item.declared, item.actual) for item in report.drifted
    )
    missing = tuple(BundleFinding("missing", path, "", "") for path in report.missing)
    return BundleReport(
        declared=len(pins),
        verified=tuple(report.verified),
        drifted=drifted,
        missing=missing,
        fingerprint=bundle_fingerprint(pins),
    )


def read_kit(root: Path) -> KitStamps:
    """Read the kit stamps; a missing or unreadable kit is a contract violation."""
    path = root / KIT_FILENAME
    if not path.is_file():
        raise ContractViolation(
            f"the kit manifest {path} is declared by the bundle and missing",
            hint="Restore contracts/kit.json; the system cannot stamp its artifacts without it.",
        )
    try:
        payload = json_loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ContractViolation(
            f"the kit manifest {path} is not readable JSON: {exc}",
            hint="Fix the manifest; the system never guesses a version.",
        ) from exc
    if not isinstance(payload, dict):
        raise ContractViolation(f"the kit manifest {path} must hold a JSON object")
    schema_version = str(payload.get("schema_version", ""))
    if schema_version != SCHEMA_VERSION:
        raise ContractViolation(
            f"the kit manifest declares schema_version {schema_version!r}; "
            f"this build understands {SCHEMA_VERSION!r}",
            hint="Upgrade the build or the manifest; never guess between versions.",
        )
    layers = payload.get("layers")
    if not isinstance(layers, list) or not all(isinstance(item, str) for item in layers):
        raise ContractViolation(
            f"the kit manifest {path} must declare 'layers' as a list of strings"
        )
    return KitStamps(
        schema_version=schema_version,
        project=str(payload.get("project", "")),
        kit=str(payload.get("kit", "")),
        schema=str(payload.get("schema", "")),
        protocol=str(payload.get("protocol", "")),
        policy=str(payload.get("policy", "")),
        chassis=str(payload.get("chassis", "")),
        layers=tuple(layers),
    )


def stamp_violations(kit: KitStamps) -> tuple[str, ...]:
    """Return one violation per stamp the code and the kit disagree about."""
    expected = {
        "kit": KIT_VERSION,
        "schema": SCHEMA_VERSION,
        "protocol": PROTOCOL_VERSION,
        "policy": POLICY_VERSION,
        "chassis": CHASSIS_VERSION,
    }
    actual = {
        "kit": kit.kit,
        "schema": kit.schema,
        "protocol": kit.protocol,
        "policy": kit.policy,
        "chassis": kit.chassis,
    }
    problems = [
        f"{name}: code says {expected[name]!r}, the kit declares {actual[name]!r}"
        for name in sorted(expected)
        if expected[name] != actual[name]
    ]
    installed = _installed_chassis()
    if installed and installed != CHASSIS_VERSION:
        problems.append(
            f"chassis: code was built for {CHASSIS_VERSION!r}, the installed core is {installed!r}"
        )
    return tuple(problems)


def _installed_chassis() -> str:
    """The version of kdx-core actually installed, or empty when it cannot be read."""
    from importlib import metadata

    try:
        return metadata.version("kdx-core")
    except metadata.PackageNotFoundError:
        return ""
