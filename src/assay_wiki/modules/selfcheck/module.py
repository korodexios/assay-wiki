"""selfcheck: the system verifies its own contract, and drift blocks work.

This module is the single owner of the pinned bundle: it declares the rows the
chassis hashes ('kdx contracts check') and verifies them again on its own, together
with the kit stamps every artifact must carry. A run that cannot verify its bundle
refuses to start, because a system that guesses its own schema has no contract left.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from korodexios_core import (
    CliArgument,
    CliCommand,
    CliRequest,
    CliSurface,
    ConfigSchema,
    CoreContext,
    DiagnosticCheck,
    DiagnosticSeverity,
    Module,
)
from korodexios_core.kernel.contracts import ContractRow

from assay_wiki.contract.bundle import (
    BundleFinding,
    BundleReport,
    KitStamps,
    contract_root,
    read_kit,
    stamp_violations,
    verify_bundle,
)
from assay_wiki.contract.exitbands import OUTCOME_CODES, ExitBand
from assay_wiki.contract.pins import CONTRACT_PINS
from assay_wiki.domain.reasons import Outcome, ReasonDetail, ReasonRegistry, detail_for
from assay_wiki.domain.services import reason_registry
from assay_wiki.errors import ContractViolation
from assay_wiki.presentation import emit


class SelfCheckModule(Module):
    """Owns the pinned bundle, declares it to the chassis, and verifies it on demand."""

    name = "selfcheck"
    description = "Declares and verifies the hash-pinned contract bundle and the version stamps."
    version = "0.2.5"

    def __init__(self) -> None:
        super().__init__()
        self._report: BundleReport | None = None
        self._kit: KitStamps | None = None
        self._stamp_problems: tuple[str, ...] = ()
        self._failure: str = ""

    def init(self, context: CoreContext) -> None:
        """Verify the bundle once at boot; a violation is recorded, not swallowed."""
        super().init(context)
        self.verify()

    def contract_dir(self, context: CoreContext) -> Any:
        """Return the contract directory the chassis resolves for this project."""
        return contract_root(
            context.paths.root, context.config.get_str("core.project.contract_dir", "contracts")
        )

    def verify(self, extra_stamp_problems: tuple[str, ...] = ()) -> BundleReport | None:
        """Re-hash the bundle and re-read the kit; store and return the report.

        A kit whose stamps disagree with the code is a failed bundle: the report is not ok,
        so every gate that asks for a verified bundle stops.
        """
        context = self.require_context()
        root = self.contract_dir(context)
        self._failure = ""
        try:
            self._report = verify_bundle(root, CONTRACT_PINS)
            self._kit = read_kit(root)
            self._stamp_problems = (*stamp_violations(self._kit), *extra_stamp_problems)
            if self._stamp_problems:
                self._report = replace(
                    self._report,
                    drifted=(
                        *self._report.drifted,
                        BundleFinding("stamp", "kit.json", "; ".join(self._stamp_problems), ""),
                    ),
                )
        except ContractViolation as exc:
            self._report = None
            self._failure = exc.message
            self.logger.error("contract bundle failed", error=exc.message)
            return None
        if not self._report.ok or self._stamp_problems:
            self.logger.warning(
                "contract bundle findings",
                summary=self._report.summary(),
                stamps=list(self._stamp_problems),
            )
        return self._report

    def contracts(self) -> tuple[ContractRow, ...]:
        """Declare the pinned bundle: the chassis hashes these and never rewrites one."""
        return tuple(pin.as_row() for pin in CONTRACT_PINS)

    def report(self) -> BundleReport | None:
        """Return the last bundle report this module produced."""
        return self._report

    def kit(self) -> KitStamps | None:
        """Return the kit stamps the bundle declares."""
        return self._kit

    def stamp_problems(self) -> tuple[str, ...]:
        """Return the stamp disagreements between this build and the pinned kit."""
        return self._stamp_problems

    def config_schema(self) -> ConfigSchema:
        """This module reads no keys of its own; the bundle location is chassis state."""
        return ConfigSchema(module=self.name, fields=())

    def diagnostics(self) -> tuple[DiagnosticCheck, ...]:
        """Report what the bundle verification said."""
        registry = reason_registry(self.context)
        report = self._report
        if report is None:
            message = self._failure or "the bundle was never verified"
            return (
                DiagnosticCheck(
                    name="bundle",
                    message=f"CONTRACT_FILE_MISSING: {message}",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Restore the bundle or re-pin it with 'make pin'.",
                    module=self.name,
                ),
            )
        checks: list[DiagnosticCheck] = []
        for finding in report.drifted:
            checks.append(
                DiagnosticCheck(
                    name="bundle-drift",
                    message=_drift_message(finding),
                    severity=DiagnosticSeverity.ERROR,
                    hint="Re-pin with 'make pin' and review the change, or restore the file.",
                    module=self.name,
                )
            )
        for finding in report.missing:
            checks.append(
                DiagnosticCheck(
                    name="bundle-missing",
                    message=f"CONTRACT_FILE_MISSING: {finding.path} is declared and missing",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Restore the file; the system never invents a contract it cannot read.",
                    module=self.name,
                )
            )
        for problem in self._stamp_problems:
            checks.append(
                DiagnosticCheck(
                    name="version-stamp",
                    message=f"VERSION_STAMP_MISMATCH: {problem}",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Align the versions; the system never guesses between versions.",
                    module=self.name,
                )
            )
        if not checks:
            detail = detail_for(registry, "SELF_CHECK_OK") if registry else None
            message = (
                f"{detail.code}: {report.summary()}"
                if detail is not None
                else f"SELF_CHECK_OK: {report.summary()}"
            )
            checks.append(
                DiagnosticCheck(
                    name="bundle",
                    message=message,
                    severity=DiagnosticSeverity.INFO,
                    module=self.name,
                )
            )
        return tuple(checks)

    def health(self) -> dict[str, Any]:
        """Extend the lifecycle block with the bundle's state."""
        data = super().health()
        report = self._report
        data["failure"] = self._failure
        data["pinned"] = len(CONTRACT_PINS)
        if report is not None:
            data["bundle"] = report.as_dict()
        if self._kit is not None:
            data["stamps"] = self._kit.as_dict()
        data["stamp_violations"] = list(self._stamp_problems)
        return data

    def register_cli(self, surface: CliSurface) -> None:
        """Contribute 'kdx selfcheck bundle' and 'kdx selfcheck stamps'."""
        json_flag = CliArgument(
            ("--json",),
            dest="as_json",
            action="store_true",
            help="Emit the machine-readable envelope.",
        )
        surface.add_command(
            CliCommand(
                name="selfcheck",
                outcome_codes=OUTCOME_CODES,
                help="The system's own contract: the pinned bundle and the version stamps.",
                module_name=self.name,
                subcommands=(
                    CliCommand(
                        name="bundle",
                        help="Re-hash every pinned contract file and report drift.",
                        module_name=self.name,
                        handler=_bundle_command,
                        args=(json_flag,),
                    ),
                    CliCommand(
                        name="stamps",
                        help="Report the kit, schema, protocol, and policy stamps.",
                        module_name=self.name,
                        handler=_stamps_command,
                        args=(json_flag,),
                    ),
                ),
            )
        )


def _known(
    registry: ReasonRegistry | None,
    code: str,
    paths: tuple[str, ...] = (),
) -> tuple[ReasonDetail, ...]:
    """Render a code through the registry, and say nothing when it is not loaded."""
    if registry is None or not registry.has(code):
        return ()
    return (detail_for(registry, code, paths),)


def _drift_message(finding: BundleFinding) -> str:
    """Render one drift finding the way an operator needs to read it."""
    return (
        f"CONTRACT_DRIFT_DETECTED: {finding.path} declares {finding.declared[:12]}..., "
        f"the file hashes to {finding.actual[:12]}..."
    )


def _module(request: CliRequest) -> Any:
    """Return the registered selfcheck instance.

    Duck-typed on purpose: a discovered module is not importable under its package
    name, so an isinstance check against this file's class would be a lie.
    """
    registry = request.context.registry
    if registry is None:
        return None
    record = registry.get("selfcheck")
    if record is None:
        return None
    module = record.module
    if not all(callable(getattr(module, name, None)) for name in ("verify", "kit", "report")):
        return None
    return module


def _registry(request: CliRequest) -> ReasonRegistry | None:
    """Reach the reason registry through the module registry."""
    return reason_registry(request.context)


def _bundle_command(request: CliRequest) -> int:
    """Verify the bundle now and report it as a self-explaining outcome."""
    module = _module(request)
    as_json = bool(request.flag("as_json"))
    if module is None:
        return emit(
            Outcome(verdict="unregistered", band=int(ExitBand.ENVIRONMENT)), as_json=as_json
        )
    report = module.verify()
    registry = _registry(request)
    if report is None:
        return emit(
            Outcome(
                verdict="invalid",
                band=int(ExitBand.CONTRACT_DRIFT),
                details=_known(registry, "CONTRACT_FILE_MISSING"),
            ),
            as_json=as_json,
        )
    if report.ok and not module.stamp_problems():
        return emit(
            Outcome(
                verdict="verified",
                band=int(ExitBand.DONE),
                details=_known(registry, "CONTRACT_BUNDLE_OK"),
                data={"declared": report.declared, "fingerprint": report.fingerprint},
            ),
            as_json=as_json,
        )
    details: list[ReasonDetail] = []
    for finding in report.drifted:
        details.extend(_known(registry, "CONTRACT_DRIFT_DETECTED", (finding.path,)))
    for finding in report.missing:
        details.extend(_known(registry, "CONTRACT_FILE_MISSING", (finding.path,)))
    problems = module.stamp_problems()
    if problems:
        details.extend(_known(registry, "VERSION_STAMP_MISMATCH", problems))
    return emit(
        Outcome(
            verdict="drift",
            band=int(ExitBand.CONTRACT_DRIFT),
            details=tuple(details),
            data={"summary": report.summary()},
        ),
        as_json=as_json,
    )


def _stamps_command(request: CliRequest) -> int:
    """Report the stamps and whether the code agrees with the kit."""
    module = _module(request)
    as_json = bool(request.flag("as_json"))
    if module is None:
        return emit(
            Outcome(verdict="unregistered", band=int(ExitBand.ENVIRONMENT)), as_json=as_json
        )
    kit = module.kit()
    registry = _registry(request)
    if kit is None:
        return emit(Outcome(verdict="invalid", band=int(ExitBand.CONTRACT_DRIFT)), as_json=as_json)
    problems = stamp_violations(kit)
    details = _known(registry, "VERSION_STAMP_MISMATCH", problems) if problems else ()
    band = int(ExitBand.VALIDATION_FAILED) if problems else int(ExitBand.DONE)
    return emit(
        Outcome(
            verdict="mismatch" if problems else "aligned",
            band=band,
            details=details,
            data={"stamps": kit.as_dict()},
        ),
        as_json=as_json,
    )


MODULE = SelfCheckModule()
