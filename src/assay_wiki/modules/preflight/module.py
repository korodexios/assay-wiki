"""preflight: the change gate every run begins with.

One deterministic answer — no_work, work_required, or blocked — bound to the fingerprint
of the inputs it was taken on. Blocked always beats proceed: an interrupted transaction,
contract drift, or stale human input stops new work from starting. A no_work verdict
costs nothing: zero model calls, zero memory calls, and nothing written.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from korodexios_core import (
    CliCommand,
    CliRequest,
    CliSurface,
    ConfigSchema,
    CoreContext,
    DiagnosticCheck,
    DiagnosticSeverity,
    Module,
)

from assay_wiki.contract.exitbands import OUTCOME_CODES, ExitBand
from assay_wiki.domain.reasons import Outcome, Severity
from assay_wiki.domain.run import CallLedger
from assay_wiki.domain.scan import ScanReport
from assay_wiki.domain.services import (
    bundle_report,
    module_instance,
    reason_registry,
    scan_report,
    vault_layout,
)
from assay_wiki.domain.verdict import (
    STATE_BLOCKED,
    STATE_NO_WORK,
    STATE_WORK_REQUIRED,
    VERDICT_BANDS,
    Blocker,
    Verdict,
)
from assay_wiki.errors import DeterminismViolation
from assay_wiki.presentation import detail_or_plain, emit, json_arg

SEVERITY_BY_NAME: dict[str, DiagnosticSeverity] = {
    Severity.INFO.value: DiagnosticSeverity.INFO,
    Severity.SUCCESS.value: DiagnosticSeverity.INFO,
    Severity.WARNING.value: DiagnosticSeverity.WARNING,
    Severity.REVIEW.value: DiagnosticSeverity.WARNING,
    Severity.ERROR.value: DiagnosticSeverity.ERROR,
}

BlockerSource = Callable[[], Sequence[Blocker]]


class PreflightModule(Module):
    """The change gate: it decides whether a run has anything to do at all."""

    name = "preflight"
    description = "The deterministic verdict: no_work, work_required, or blocked, with its band."
    version = "0.4.0"

    def __init__(self) -> None:
        super().__init__()
        self._sources: dict[str, BlockerSource] = {}
        self._verdict: Verdict | None = None

    def init(self, context: CoreContext) -> None:
        """Take one verdict at boot, so doctor reports the same answer the CLI gives."""
        super().init(context)
        self._sources = {}
        self._verdict = None
        try:
            self._verdict = self.verdict()
        except DeterminismViolation as exc:
            self.logger.error("preflight broke its determinism assertion", error=str(exc))
            self._verdict = None

    def config_schema(self) -> ConfigSchema:
        """The gate reads no keys of its own: it reads what the other modules report."""
        return ConfigSchema(module=self.name, fields=())

    def register_blocker_source(self, name: str, source: BlockerSource) -> None:
        """Let another module declare that something blocks new work (transactions, review)."""
        self._sources[name] = source

    def blocker_sources(self) -> tuple[str, ...]:
        """Return the names of the registered blocker sources."""
        return tuple(sorted(self._sources))

    def blockers(self) -> tuple[Blocker, ...]:
        """Collect every blocker, from the built-in sources and the registered ones."""
        found: list[Blocker] = []
        bundle = bundle_report(self.context)
        if bundle is None:
            found.append(
                Blocker(
                    code="BLOCKED_CONTRACT_DRIFT",
                    message="the contract bundle was never verified",
                    source="selfcheck",
                )
            )
        elif not bundle.ok:
            paths = tuple(
                [item.path for item in bundle.drifted] + [item.path for item in bundle.missing]
            )
            found.append(
                Blocker(
                    code="BLOCKED_CONTRACT_DRIFT",
                    message="the contract bundle no longer matches its pins",
                    paths=paths,
                    source="selfcheck",
                )
            )
        layout = vault_layout(self.context)
        if layout is None:
            found.append(
                Blocker(
                    code="BLOCKED_LAYOUT",
                    message="there is no vault layout to work on",
                    source="vault",
                )
            )
        else:
            registry = reason_registry(self.context)
            fatal = [
                item
                for item in layout.findings()
                if detail_or_plain(registry, item.code, item.paths).severity == Severity.ERROR.value
            ]
            if fatal:
                found.append(
                    Blocker(
                        code="BLOCKED_LAYOUT",
                        message="the vault layout breaks the layer contract",
                        paths=tuple(path for item in fatal for path in item.paths),
                        source="vault",
                    )
                )
        for name, source in sorted(self._sources.items()):
            for blocker in source():
                found.append(
                    Blocker(
                        code=blocker.code,
                        message=blocker.message,
                        paths=blocker.paths,
                        source=blocker.source or name,
                    )
                )
        return tuple(found)

    def verdict(self, ledger: CallLedger | None = None) -> Verdict:
        """Compute the gate's answer on a fresh scan. Nothing is written and nothing is cached.

        A long-running daemon must see a note handed in after it started (spec 0047 P-9), so
        the gate never answers from the scan the daemon took at start.
        """
        calls = ledger if ledger is not None else CallLedger()
        scan = module_instance(self.context, "scan")
        fresh = getattr(scan, "rescan", None)
        report: ScanReport | None = fresh() if callable(fresh) else scan_report(self.context)
        calls.note_scan()
        found = self.blockers()
        if found:
            result = Verdict(
                state=STATE_BLOCKED,
                band=VERDICT_BANDS[STATE_BLOCKED],
                fingerprint=report.fingerprint if report is not None else "unscanned",
                blockers=found,
                ledger=calls,
            )
        elif report is None:
            result = Verdict(
                state=STATE_BLOCKED,
                band=VERDICT_BANDS[STATE_BLOCKED],
                fingerprint="unscanned",
                blockers=(
                    Blocker(
                        code="BLOCKED_LAYOUT",
                        message="the scan never ran: there is no vault layout to scan",
                        source="scan",
                    ),
                ),
                ledger=calls,
            )
        elif report.changed:
            changes = tuple(
                sorted(
                    [
                        *report.new_locators,
                        *report.drifted_locators,
                        *report.vanished_locators,
                    ]
                )
            )
            result = Verdict(
                state=STATE_WORK_REQUIRED,
                band=VERDICT_BANDS[STATE_WORK_REQUIRED],
                fingerprint=report.fingerprint,
                changes=changes,
                ledger=calls,
            )
        else:
            result = Verdict(
                state=STATE_NO_WORK,
                band=VERDICT_BANDS[STATE_NO_WORK],
                fingerprint=report.fingerprint,
                ledger=calls,
            )
        calls.assert_deterministic()
        self._verdict = result
        return result

    def last_verdict(self) -> Verdict | None:
        """Return the verdict this module last took."""
        return self._verdict

    def diagnostics(self) -> tuple[DiagnosticCheck, ...]:
        """Report the gate's answer at the severity the registry assigns it."""
        registry = reason_registry(self.context)
        current = self._verdict
        if current is None:
            return (
                DiagnosticCheck(
                    name="verdict",
                    message="the change gate never produced a verdict",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Run 'kdx preflight' and read the reason codes.",
                    module=self.name,
                ),
            )
        checks: list[DiagnosticCheck] = []
        for blocker in current.blockers:
            detail = detail_or_plain(registry, blocker.code, blocker.paths)
            where = f" [{', '.join(blocker.paths)}]" if blocker.paths else ""
            checks.append(
                DiagnosticCheck(
                    name=blocker.code.lower().replace("_", "-"),
                    message=f"{detail.code}: {blocker.message}{where}",
                    severity=DiagnosticSeverity.ERROR,
                    hint=detail.next_action,
                    module=self.name,
                )
            )
        if not checks:
            code = "NO_WORK" if current.state == STATE_NO_WORK else "WORK_REQUIRED"
            detail = detail_or_plain(registry, code)
            changes = f": {', '.join(current.changes)}" if current.changes else ""
            checks.append(
                DiagnosticCheck(
                    name="verdict",
                    message=f"{detail.code}: {current.state} (band {current.band}){changes}",
                    severity=DiagnosticSeverity.INFO,
                    hint=detail.next_action,
                    module=self.name,
                )
            )
        return tuple(checks)

    def health(self) -> dict[str, Any]:
        """Report the gate's last answer for operators."""
        data = super().health()
        current = self._verdict
        if current is not None:
            data.update(
                {
                    "state": current.state,
                    "band": current.band,
                    "fingerprint": current.fingerprint[:16],
                    "changes": list(current.changes),
                    "blockers": [item.code for item in current.blockers],
                    "blocker_sources": list(self.blocker_sources()),
                }
            )
        return data

    def register_cli(self, surface: CliSurface) -> None:
        """Contribute 'kdx preflight'."""
        surface.add_command(
            CliCommand(
                name="preflight",
                outcome_codes=OUTCOME_CODES,
                help="Run the change gate: no_work, work_required, or blocked.",
                module_name=self.name,
                handler=_preflight_command,
                args=json_arg(),
            )
        )


def _details_for(registry: Any, verdict: Verdict, report: ScanReport | None) -> tuple[Any, ...]:
    """Build the reason details that make a verdict self-explaining."""
    if verdict.state == STATE_BLOCKED:
        return tuple(detail_or_plain(registry, item.code, item.paths) for item in verdict.blockers)
    if verdict.state == STATE_WORK_REQUIRED:
        codes = [detail_or_plain(registry, "WORK_REQUIRED")]
        if report is not None:
            for locator in verdict.changes:
                code = (
                    "SOURCE_NEW"
                    if locator in report.new_locators
                    else "SOURCE_DRIFT"
                    if locator in report.drifted_locators
                    else "SOURCE_MISSING"
                )
                codes.append(detail_or_plain(registry, code, (locator,)))
        for finding in report.findings if report is not None else ():
            if finding.code in ("SCAN_SCOPE_EXCEEDED", "SCAN_FILE_IGNORED"):
                codes.append(
                    detail_or_plain(
                        registry, finding.code, (finding.locator,) if finding.locator else ()
                    )
                )
        return tuple(codes)
    return (detail_or_plain(registry, "NO_WORK"),)


def _preflight_command(request: CliRequest) -> int:
    """Take the verdict and exit with its published band."""
    context = request.context
    as_json = bool(request.flag("as_json"))
    registry = reason_registry(context)
    module = module_instance(context, "preflight")
    if module is None:
        return emit(
            Outcome(verdict="unregistered", band=int(ExitBand.ENVIRONMENT)), as_json=as_json
        )
    try:
        verdict = module.verdict()
    except DeterminismViolation as exc:
        code = (
            "RECALL_BEFORE_SCAN"
            if "before the deterministic scan" in str(exc)
            else "DETERMINISM_ASSERT_FAILED"
        )
        return emit(
            Outcome(
                verdict="not_deterministic",
                band=int(ExitBand.ENVIRONMENT),
                details=(detail_or_plain(registry, code),),
                data={"error": str(exc)},
            ),
            as_json=as_json,
        )
    return emit(
        Outcome(
            verdict=verdict.state,
            band=verdict.band,
            details=_details_for(registry, verdict, scan_report(context)),
            data=verdict.as_dict(),
        ),
        as_json=as_json,
    )


MODULE = PreflightModule()
