"""The deterministic vault scan: one sorted pass, one fingerprint, zero writes.

The scan compares the capture layer against the durable source records and classifies
the difference. Scope exceeded is a hold routed to Review, never an error, and the
fingerprint identifies exactly the inputs the verdict was taken on.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from .fsio import sorted_posix
from .sources import SourceIdentity, body_hash_of, file_hash_of

SKIP_NAMES: Final[frozenset[str]] = frozenset({"__pycache__"})

EMITTED_CODES: Final[tuple[str, ...]] = (
    "SCAN_OK",
    "SCAN_LAYER_MISSING",
    "SCAN_SCOPE_EXCEEDED",
    "SCAN_FILE_IGNORED",
)


@dataclass(frozen=True, slots=True)
class ScanFinding:
    """One thing the scan noticed: a code, the locator it is about, and a short detail."""

    code: str
    locator: str = ""
    detail: str = ""

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-friendly view of the finding."""
        return {"code": self.code, "locator": self.locator, "detail": self.detail}


@dataclass(frozen=True, slots=True)
class ScanReport:
    """What one deterministic pass saw, and the fingerprint of what it looked at."""

    fingerprint: str
    files_scanned: int
    registered: int
    new_locators: tuple[str, ...] = ()
    drifted_locators: tuple[str, ...] = ()
    vanished_locators: tuple[str, ...] = ()
    duplicates: tuple[tuple[str, ...], ...] = ()
    ignored: tuple[tuple[str, str], ...] = ()
    findings: tuple[ScanFinding, ...] = ()

    @property
    def changed(self) -> bool:
        """Return True when the capture layer no longer matches the durable records."""
        return bool(
            self.new_locators
            or self.drifted_locators
            or self.vanished_locators
            or any(finding.code == "SCAN_SCOPE_EXCEEDED" for finding in self.findings)
        )

    def codes(self) -> tuple[str, ...]:
        """Return every finding code, in sorted order."""
        return tuple(sorted({finding.code for finding in self.findings}))

    def as_dict(self) -> dict[str, Any]:
        """Return the machine-readable report."""
        return {
            "fingerprint": self.fingerprint,
            "files_scanned": self.files_scanned,
            "registered": self.registered,
            "new_locators": list(self.new_locators),
            "drifted_locators": list(self.drifted_locators),
            "vanished_locators": list(self.vanished_locators),
            "duplicates": [list(group) for group in self.duplicates],
            "ignored": [{"locator": locator, "code": code} for locator, code in self.ignored],
            "findings": [finding.as_dict() for finding in self.findings],
            "changed": self.changed,
        }


def _walk(layer_root: Path) -> tuple[Path, ...]:
    """Return every file under the layer in sorted order, skipping hidden and cached names."""
    files: list[Path] = []
    root = layer_root.resolve()
    for path in sorted_posix(layer_root.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        if not path.resolve().is_relative_to(root):
            continue
        parts = path.relative_to(layer_root).parts
        if any(part.startswith(".") or part in SKIP_NAMES for part in parts):
            continue
        files.append(path)
    return tuple(files)


def scan_capture_layer(
    *,
    layer_root: Path,
    records: Sequence[SourceIdentity],
    max_files: int,
    max_bytes: int,
    contract_fingerprint: str,
    layout_fingerprint: str,
    stamps: Mapping[str, str],
) -> ScanReport:
    """Scan the capture layer and compare it against the durable records. Nothing is written."""
    findings: list[ScanFinding] = []
    ignored: list[tuple[str, str]] = []
    layer_lines: list[str] = []
    scanned: dict[str, str] = {}
    texts: dict[str, str] = {}
    bodies: dict[str, list[str]] = {}

    if not layer_root.is_dir():
        findings.append(ScanFinding("SCAN_LAYER_MISSING", layer_root.name))
        files: tuple[Path, ...] = ()
    else:
        files = _walk(layer_root)

    if len(files) > max_files:
        findings.append(
            ScanFinding(
                "SCAN_SCOPE_EXCEEDED", "", f"{len(files)} files exceed the bound {max_files}"
            )
        )
        files = files[:max_files]

    for path in files:
        locator = path.relative_to(layer_root).as_posix()
        size = path.stat().st_size
        if size > max_bytes:
            findings.append(
                ScanFinding(
                    "SCAN_SCOPE_EXCEEDED", locator, f"{size} bytes exceed the bound {max_bytes}"
                )
            )
            layer_lines.append(f"{locator}:oversize")
            scanned[locator] = "oversize"
            continue
        data = path.read_bytes()
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            ignored.append((locator, "SCAN_FILE_IGNORED"))
            findings.append(ScanFinding("SCAN_FILE_IGNORED", locator, "not UTF-8 text"))
            layer_lines.append(f"{locator}:ignored")
            scanned[locator] = "ignored"
            continue
        digest = file_hash_of(data)
        layer_lines.append(f"{locator}:{digest}")
        scanned[locator] = digest
        texts[locator] = text
        body = hashlib.sha256(text.encode("utf-8")).hexdigest()
        bodies.setdefault(body, []).append(locator)

    record_lines = [
        f"{record.source_id}:{record.body_hash}:{record.file_hash}:{record.locator}"
        for record in sorted(records, key=lambda item: item.locator)
    ]
    current = [record for record in records if not record.superseded_by]
    by_locator = {record.locator: record for record in current}
    unreadable = ("oversize", "ignored")

    new_locators = tuple(
        sorted(
            loc
            for loc, digest in scanned.items()
            if loc not in by_locator and digest not in unreadable
        )
    )

    def moved(locator: str, digest: str) -> bool:
        record = by_locator[locator]
        if record.file_hash == digest:
            return False
        text = texts.get(locator)
        # Same normalized text, different bytes (line endings) is the same capture.
        return text is None or body_hash_of(text) != record.body_hash

    drifted = tuple(
        sorted(
            locator
            for locator, digest in scanned.items()
            if locator in by_locator and moved(locator, digest)
        )
    )
    vanished = tuple(sorted(record.locator for record in current if record.locator not in scanned))
    duplicates = tuple(sorted(tuple(group) for group in bodies.values() if len(group) > 1))

    for locator in new_locators:
        findings.append(ScanFinding("SOURCE_NEW", locator))
    for locator in drifted:
        findings.append(ScanFinding("SOURCE_DRIFT", locator))
    for locator in vanished:
        findings.append(ScanFinding("SOURCE_MISSING", locator))
    for group in duplicates:
        findings.append(ScanFinding("SOURCE_DUPLICATE", group[0], ", ".join(group)))

    material = "\n".join(
        [
            "\n".join(sorted(layer_lines)),
            "\n".join(sorted(record_lines)),
            f"contract:{contract_fingerprint}",
            f"layout:{layout_fingerprint}",
            f"stamps:{json.dumps(dict(sorted(stamps.items())), sort_keys=True)}",
        ]
    )
    fingerprint = hashlib.sha256(material.encode("utf-8")).hexdigest()

    if not findings:
        findings.append(ScanFinding("SCAN_OK"))

    return ScanReport(
        fingerprint=fingerprint,
        files_scanned=len(files),
        registered=len(records),
        new_locators=new_locators,
        drifted_locators=drifted,
        vanished_locators=vanished,
        duplicates=duplicates,
        ignored=tuple(ignored),
        findings=tuple(findings),
    )
