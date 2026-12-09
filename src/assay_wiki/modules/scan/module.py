"""scan: one deterministic pass over the capture layer, and its fingerprint.

The scan compares the capture layer against the durable source records and classifies
the difference. It writes nothing, calls no model, and recalls no memory. Scope exceeded
is a hold routed to Review, never an error.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from korodexios_core import (
    CliCommand,
    CliRequest,
    CliSurface,
    ConfigField,
    ConfigKind,
    ConfigSchema,
    CoreContext,
    DiagnosticCheck,
    DiagnosticSeverity,
    Module,
)

from assay_wiki.contract.exitbands import OUTCOME_CODES, ExitBand
from assay_wiki.domain.layout import LAYER_RAW, VaultLayout
from assay_wiki.domain.reasons import Outcome, Severity
from assay_wiki.domain.scan import ScanReport, scan_capture_layer
from assay_wiki.domain.services import (
    bundle_report,
    module_instance,
    reason_registry,
    source_records,
    vault_layout,
)
from assay_wiki.presentation import detail_or_plain, emit, json_arg
from assay_wiki.version import stamps

SEVERITY_BY_NAME: dict[str, DiagnosticSeverity] = {
    Severity.INFO.value: DiagnosticSeverity.INFO,
    Severity.SUCCESS.value: DiagnosticSeverity.INFO,
    Severity.WARNING.value: DiagnosticSeverity.WARNING,
    Severity.REVIEW.value: DiagnosticSeverity.WARNING,
    Severity.ERROR.value: DiagnosticSeverity.ERROR,
}


def layout_fingerprint(layout: VaultLayout | None) -> str:
    """Return a hash of the layout the scan was taken on."""
    material = json.dumps(layout.as_dict() if layout else {}, sort_keys=True)
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


class ScanModule(Module):
    """Runs the deterministic scan and reports what it saw."""

    name = "scan"
    description = "Deterministic capture-layer scan: fingerprint, changes, and scope bounds."
    version = "0.2.0"

    def __init__(self) -> None:
        super().__init__()
        self._report: ScanReport | None = None

    def init(self, context: CoreContext) -> None:
        """Take one scan at boot, so diagnostics and doctor speak from the same pass."""
        super().init(context)
        self._report = self._scan()
        if self._report is not None:
            self.logger.debug(
                "scan complete",
                files=self._report.files_scanned,
                registered=self._report.registered,
                codes=list(self._report.codes()),
            )

    def config_schema(self) -> ConfigSchema:
        """Declare the bounds a scan will open."""
        return ConfigSchema(
            module=self.name,
            fields=(
                ConfigField(
                    "max_files",
                    ConfigKind.INT,
                    5000,
                    description="how many files one scan will open before it holds for Review",
                ),
                ConfigField(
                    "max_bytes",
                    ConfigKind.INT,
                    2097152,
                    description="how large a file may be before the scan holds it for Review",
                ),
            ),
        )

    def _scan(self) -> ScanReport | None:
        """Run one pass against the current state; nothing is cached and nothing is written."""
        layout = vault_layout(self.context)
        if layout is None:
            return None
        bundle = bundle_report(self.context)
        return scan_capture_layer(
            layer_root=layout.layer_path(LAYER_RAW),
            records=self._live_records(),
            max_files=self.effective_max_files(),
            max_bytes=int(self.config.get_int("max_bytes", 2097152)),
            contract_fingerprint=bundle.fingerprint if bundle is not None else "unverified",
            layout_fingerprint=layout_fingerprint(layout),
            stamps=stamps(),
        )

    def _live_records(self) -> tuple[Any, ...]:
        """The records the capture layer should hold: a retired source is not expected."""
        identity = module_instance(self.context, "identity")
        live = getattr(identity, "live_records", None)
        if callable(live):
            return tuple(live())
        return source_records(self.context)

    def effective_max_files(self) -> int:
        """The configured file bound, never wider than the published policy limit."""
        configured = int(self.config.get_int("max_files", 0))
        policy = module_instance(self.context, "policy")
        published = int(policy.view().limits.get("max_files", 0)) if policy is not None else 0
        if published <= 0:
            return configured if configured > 0 else 5000
        return min(configured, published) if configured > 0 else published

    def report(self) -> ScanReport | None:
        """Return the scan this module last took."""
        return self._report

    def rescan(self) -> ScanReport | None:
        """Take a fresh scan and remember it."""
        self._report = self._scan()
        return self._report

    def diagnostics(self) -> tuple[DiagnosticCheck, ...]:
        """Report the scan findings at the severities the registry assigns them."""
        registry = reason_registry(self.context)
        report = self._report
        if report is None:
            return (
                DiagnosticCheck(
                    name="scan",
                    message="the scan never ran: there is no vault layout to scan",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Configure modules.vault.root.",
                    module=self.name,
                ),
            )
        checks: list[DiagnosticCheck] = []
        for finding in report.findings:
            if finding.code == "SCAN_OK":
                continue
            detail = detail_or_plain(
                registry, finding.code, (finding.locator,) if finding.locator else ()
            )
            where = f" [{finding.locator}]" if finding.locator else ""
            extra = f": {finding.detail}" if finding.detail else ""
            checks.append(
                DiagnosticCheck(
                    name=finding.code.lower().replace("_", "-"),
                    message=f"{detail.code}: {detail.message}{where}{extra}",
                    severity=SEVERITY_BY_NAME.get(detail.severity, DiagnosticSeverity.ERROR),
                    hint=detail.next_action,
                    module=self.name,
                )
            )
        if not checks:
            detail = detail_or_plain(registry, "SCAN_OK")
            checks.append(
                DiagnosticCheck(
                    name="scan",
                    message=(
                        f"{detail.code}: {report.files_scanned} files, "
                        f"{report.registered} records, fingerprint {report.fingerprint[:12]}"
                    ),
                    severity=DiagnosticSeverity.INFO,
                    module=self.name,
                )
            )
        return tuple(checks)

    def health(self) -> dict[str, Any]:
        """Report the last scan's shape for operators."""
        data = super().health()
        report = self._report
        if report is not None:
            data.update(
                {
                    "files_scanned": report.files_scanned,
                    "registered": report.registered,
                    "changed": report.changed,
                    "fingerprint": report.fingerprint[:16],
                    "codes": list(report.codes()),
                }
            )
        return data

    def register_cli(self, surface: CliSurface) -> None:
        """Contribute 'kdx scan'."""
        surface.add_command(
            CliCommand(
                name="scan",
                outcome_codes=OUTCOME_CODES,
                help="Scan the capture layer deterministically and report the difference.",
                module_name=self.name,
                handler=_scan_command,
                args=json_arg(),
            )
        )


def _scan_command(request: CliRequest) -> int:
    """Take a fresh scan and report it; the scan itself never writes."""
    context = request.context
    as_json = bool(request.flag("as_json"))
    registry = reason_registry(context)
    module = module_instance(context, "scan")
    if module is None:
        return emit(
            Outcome(verdict="unregistered", band=int(ExitBand.ENVIRONMENT)), as_json=as_json
        )
    report = module.rescan()
    if report is None:
        return emit(
            Outcome(
                verdict="unconfigured",
                band=int(ExitBand.ENVIRONMENT),
                details=(detail_or_plain(registry, "SCAN_LAYER_MISSING"),),
            ),
            as_json=as_json,
        )
    missing_layer = any(finding.code == "SCAN_LAYER_MISSING" for finding in report.findings)
    band = int(ExitBand.BLOCKED) if missing_layer else int(ExitBand.DONE)
    return emit(
        Outcome(
            verdict="changed" if report.changed else "unchanged",
            band=band,
            details=tuple(
                detail_or_plain(
                    registry, finding.code, (finding.locator,) if finding.locator else ()
                )
                for finding in report.findings
            ),
            data=report.as_dict(),
        ),
        as_json=as_json,
    )


MODULE = ScanModule()
