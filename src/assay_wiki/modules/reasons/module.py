"""reasons: the fixed reason-code registry as a live, checked contract.

The registry is a contract file, so it is hash-pinned like every other part of the
bundle. This module loads it, refuses a malformed one as fatal, and reports the two
ways the code and the registry can drift apart: a code emitted but never registered,
and a code registered but never emitted.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from korodexios_core import (
    CliArgument,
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

from assay_wiki.contract.bundle import EMITTED_CODES as BUNDLE_CODES
from assay_wiki.contract.bundle import contract_root
from assay_wiki.contract.exitbands import OUTCOME_CODES, ExitBand
from assay_wiki.domain.access import EMITTED_CODES as ACCESS_CODES
from assay_wiki.domain.assignment import EMITTED_CODES as ASSIGNMENT_CODES
from assay_wiki.domain.automation import EMITTED_CODES as AUTOMATION_CODES
from assay_wiki.domain.bundle import EMITTED_CODES as BNDL_CODES
from assay_wiki.domain.cases import EMITTED_CODES as CASE_CODES
from assay_wiki.domain.corpus import EMITTED_CODES as CORPUS_CODES
from assay_wiki.domain.decisions import EMITTED_CODES as DECISION_CODES
from assay_wiki.domain.gardening import EMITTED_CODES as GARDEN_CODES
from assay_wiki.domain.humanio import EMITTED_CODES as HUMANIO_CODES
from assay_wiki.domain.importer import EMITTED_CODES as IMPORT_CODES
from assay_wiki.domain.interchange import EMITTED_CODES as INTERCHANGE_CODES
from assay_wiki.domain.knowledge import EMITTED_CODES as KNOWLEDGE_CODES
from assay_wiki.domain.language import EMITTED_CODES as LANGUAGE_CODES
from assay_wiki.domain.layout import EMITTED_CODES as LAYOUT_CODES
from assay_wiki.domain.learning import EMITTED_CODES as LEARNING_CODES
from assay_wiki.domain.machine import EMITTED_CODES as MACHINE_CODES
from assay_wiki.domain.memory import EMITTED_CODES as MEMORY_CODES
from assay_wiki.domain.policy import EMITTED_CODES as POLICY_CODES
from assay_wiki.domain.projections import EMITTED_CODES as PROJECTION_CODES
from assay_wiki.domain.proposal import EMITTED_CODES as PROPOSAL_CODES
from assay_wiki.domain.proposer import EMITTED_CODES as PROPOSER_CODES
from assay_wiki.domain.reasons import (
    EMITTED_CODES as REGISTRY_CODES,
)
from assay_wiki.domain.reasons import (
    Outcome,
    ReasonRegistry,
    Severity,
    detail_for,
    load_registry,
)
from assay_wiki.domain.receipts import EMITTED_CODES as RECEIPT_CODES
from assay_wiki.domain.repair import EMITTED_CODES as REPAIR_CODES
from assay_wiki.domain.research import EMITTED_CODES as RESEARCH_CODES
from assay_wiki.domain.retirement import EMITTED_CODES as RETIREMENT_CODES
from assay_wiki.domain.retrieval import EMITTED_CODES as RETRIEVAL_CODES
from assay_wiki.domain.run import EMITTED_CODES as RUN_CODES
from assay_wiki.domain.scan import EMITTED_CODES as SCAN_CODES
from assay_wiki.domain.sources import EMITTED_CODES as SOURCE_CODES
from assay_wiki.domain.sweep import EMITTED_CODES as SWEEP_CODES
from assay_wiki.domain.transactions import EMITTED_CODES as TXN_CODES
from assay_wiki.domain.triage import EMITTED_CODES as TRIAGE_CODES
from assay_wiki.domain.trust import EMITTED_CODES as TRUST_CODES
from assay_wiki.domain.upgrade import EMITTED_CODES as UPGRADE_CODES
from assay_wiki.domain.verdict import EMITTED_CODES as VERDICT_CODES
from assay_wiki.errors import ContractViolation
from assay_wiki.presentation import emit

REACHABLE_CODES: frozenset[str] = frozenset(
    BUNDLE_CODES
    + LAYOUT_CODES
    + REGISTRY_CODES
    + SOURCE_CODES
    + SCAN_CODES
    + RUN_CODES
    + VERDICT_CODES
    + ASSIGNMENT_CODES
    + PROPOSAL_CODES
    + PROPOSER_CODES
    + CASE_CODES
    + DECISION_CODES
    + TXN_CODES
    + RECEIPT_CODES
    + PROJECTION_CODES
    + SWEEP_CODES
    + POLICY_CODES
    + ACCESS_CODES
    + HUMANIO_CODES
    + REPAIR_CODES
    + KNOWLEDGE_CODES
    + UPGRADE_CODES
    + TRUST_CODES
    + IMPORT_CODES
    + TRIAGE_CODES
    + MACHINE_CODES
    + CORPUS_CODES
    + RETIREMENT_CODES
    + LANGUAGE_CODES
    + MEMORY_CODES
    + LEARNING_CODES
    + RESEARCH_CODES
    + GARDEN_CODES
    + INTERCHANGE_CODES
    + RETRIEVAL_CODES
    + BNDL_CODES
    + AUTOMATION_CODES
)


class ReasonsModule(Module):
    """Loads the registry, serves it to every other module, and reports its health."""

    name = "reasons"
    description = "Loads, validates, and serves the fixed severity-stamped reason-code registry."
    version = "0.3.0"

    def __init__(self) -> None:
        super().__init__()
        self._registry: ReasonRegistry | None = None
        self._failure: str = ""

    def init(self, context: CoreContext) -> None:
        """Load the registry; a malformed one is fatal and is reported, not swallowed."""
        super().init(context)
        path = self.registry_path(context)
        try:
            self._registry = load_registry(path)
        except ContractViolation as exc:
            self._failure = exc.message
            self._registry = None
            self.logger.error("reason registry failed to load", path=str(path), error=exc.message)
            return
        self._failure = ""
        self.logger.debug("reason registry loaded", codes=len(self._registry), path=str(path))

    def registry_path(self, context: CoreContext) -> Path:
        """Return the registry file inside the pinned contract directory."""
        contract = contract_root(
            context.paths.root, context.config.get_str("core.project.contract_dir", "contracts")
        )
        return contract / self.config.get_str("registry", "reason_codes.json")

    def registry(self) -> ReasonRegistry | None:
        """Return the loaded registry, for other modules through the registry lookup."""
        return self._registry

    def config_schema(self) -> ConfigSchema:
        """Declare the one key this module reads."""
        return ConfigSchema(
            module=self.name,
            fields=(
                ConfigField(
                    "registry",
                    ConfigKind.STR,
                    "reason_codes.json",
                    description="the registry file, relative to core.project.contract_dir",
                ),
            ),
        )

    def diagnostics(self) -> tuple[DiagnosticCheck, ...]:
        """Report registry health and any drift between the codes and the registry."""
        registry = self._registry
        if registry is None:
            return (
                DiagnosticCheck(
                    name="registry",
                    message=f"REASON_REGISTRY_INVALID: {self._failure or 'registry not loaded'}",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Fix contracts/reason_codes.json; an invalid contract is fatal.",
                    module=self.name,
                ),
            )
        checks: list[DiagnosticCheck] = []
        unregistered = sorted(REACHABLE_CODES - set(registry.codes))
        unreachable = sorted(set(registry.codes) - REACHABLE_CODES)
        for code in unregistered:
            checks.append(
                DiagnosticCheck(
                    name="code-unregistered",
                    message=(
                        f"UNKNOWN_REASON_CODE: {code} is emitted by the code but never registered"
                    ),
                    severity=DiagnosticSeverity.ERROR,
                    hint="Register it in contracts/reason_codes.json and re-pin the bundle.",
                    module=self.name,
                )
            )
        for code in unreachable:
            checks.append(
                DiagnosticCheck(
                    name="code-unreachable",
                    message=f"REASON_CODE_UNREACHABLE: {code} is registered but never emitted",
                    severity=DiagnosticSeverity.WARNING,
                    hint="Remove the dead code or wire the branch that emits it.",
                    module=self.name,
                )
            )
        if not checks:
            detail = detail_for(registry, "REASON_REGISTRY_OK")
            checks.append(
                DiagnosticCheck(
                    name="registry",
                    message=(
                        f"{detail.code}: {len(registry)} codes registered, every emitted code known"
                    ),
                    severity=DiagnosticSeverity.INFO,
                    module=self.name,
                )
            )
        return tuple(checks)

    def health(self) -> dict[str, Any]:
        """Extend the lifecycle block with the registry's shape."""
        data = super().health()
        registry = self._registry
        data["registry_loaded"] = registry is not None
        data["failure"] = self._failure
        if registry is not None:
            data["codes"] = len(registry)
            data["by_severity"] = registry.counts_by_severity()
            data["unregistered_emitted"] = sorted(REACHABLE_CODES - set(registry.codes))
            data["registered_unreachable"] = sorted(set(registry.codes) - REACHABLE_CODES)
        return data

    def register_cli(self, surface: CliSurface) -> None:
        """Contribute 'kdx reasons list' and 'kdx reasons show'."""
        surface.add_command(
            CliCommand(
                name="reasons",
                outcome_codes=OUTCOME_CODES,
                help="The reason-code registry: every code the system can name.",
                module_name=self.name,
                subcommands=(
                    CliCommand(
                        name="list",
                        help="List registered codes, optionally filtered by severity.",
                        module_name=self.name,
                        handler=_list_command,
                        args=(
                            CliArgument(
                                ("--json",),
                                dest="as_json",
                                action="store_true",
                                help="Emit the machine-readable envelope.",
                            ),
                            CliArgument(
                                ("--severity",),
                                dest="severity",
                                choices=tuple(severity.value for severity in Severity),
                                help="Show only this severity.",
                            ),
                        ),
                    ),
                    CliCommand(
                        name="show",
                        help="Show one code: its severity, message, and next action.",
                        module_name=self.name,
                        handler=_show_command,
                        args=(
                            CliArgument(
                                ("code",),
                                dest="code",
                                nargs="?",
                                default="",
                                help="The reason code to show.",
                            ),
                            CliArgument(
                                ("--json",),
                                dest="as_json",
                                action="store_true",
                                help="Emit the machine-readable envelope.",
                            ),
                        ),
                    ),
                ),
            )
        )


def _list_command(request: CliRequest) -> int:
    """List the registry as a self-explaining outcome."""
    context = request.context
    registry = _registry_from(context)
    as_json = bool(request.flag("as_json"))
    if registry is None:
        return emit(
            Outcome(verdict="unregistered", band=int(ExitBand.ENVIRONMENT)),
            as_json=as_json,
        )
    severity = str(request.option("severity") or "")
    entries = [
        entry.as_dict()
        for entry in registry.entries
        if not severity or entry.severity.value == severity
    ]
    return emit(
        Outcome(
            verdict="listed",
            band=int(ExitBand.DONE),
            details=(detail_for(registry, "REASON_REGISTRY_OK"),),
            data={"codes": len(registry), "shown": len(entries), "entries": entries},
        ),
        as_json=as_json,
    )


def _show_command(request: CliRequest) -> int:
    """Show one code, or name the unknown-code failure when it is not registered."""
    context = request.context
    registry = _registry_from(context)
    as_json = bool(request.flag("as_json"))
    code = str(request.option("code") or "").strip()
    if registry is None:
        return emit(
            Outcome(verdict="unregistered", band=int(ExitBand.ENVIRONMENT)),
            as_json=as_json,
        )
    if not code:
        return emit(
            Outcome(
                verdict="usage",
                band=int(ExitBand.VALIDATION_FAILED),
                details=(detail_for(registry, "UNKNOWN_REASON_CODE"),),
            ),
            as_json=as_json,
        )
    if not registry.has(code):
        return emit(
            Outcome(
                verdict="unknown_code",
                band=int(ExitBand.VALIDATION_FAILED),
                details=(detail_for(registry, "UNKNOWN_REASON_CODE", (code,)),),
            ),
            as_json=as_json,
        )
    entry = registry.get(code)
    return emit(
        Outcome(
            verdict="known",
            band=int(ExitBand.DONE),
            details=(detail_for(registry, code),),
            data={"severity": entry.severity.value, "message": entry.message},
        ),
        as_json=as_json,
    )


def _registry_from(context: CoreContext) -> ReasonRegistry | None:
    """Reach the registry through the module registry, never by importing another module."""
    from assay_wiki.domain.services import reason_registry

    return reason_registry(context)


MODULE = ReasonsModule()
