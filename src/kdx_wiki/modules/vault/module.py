"""vault: the layer contract — fixed roots, creation roots, and state roles.

The three layer roots are the contract every surface shares. Their names are
configuration; their identity, their one-way flow, and the split between durable and
disposable state are not. The system creates a missing root when a human asks; it
never moves or merges one.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from kdx_core import (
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

from kdx_wiki.contract.exitbands import OUTCOME_CODES, ExitBand
from kdx_wiki.domain.layout import (
    LAYER_RAW,
    LAYER_REVIEW,
    LAYER_WIKI,
    LAYERS,
    LayerFinding,
    VaultLayout,
    normalize_layer_name,
)
from kdx_wiki.domain.reasons import Outcome, ReasonDetail, ReasonRegistry, Severity, detail_for
from kdx_wiki.domain.services import module_instance, reason_registry, vault_layout

SEVERITY_BY_NAME: dict[str, DiagnosticSeverity] = {
    Severity.INFO.value: DiagnosticSeverity.INFO,
    Severity.SUCCESS.value: DiagnosticSeverity.INFO,
    Severity.WARNING.value: DiagnosticSeverity.WARNING,
    Severity.REVIEW.value: DiagnosticSeverity.WARNING,
    Severity.ERROR.value: DiagnosticSeverity.ERROR,
}


def _detail(
    registry: ReasonRegistry | None, code: str, paths: tuple[str, ...] = ()
) -> ReasonDetail:
    """Render a code through the registry, or plainly when the registry is not loaded."""
    if registry is not None and registry.has(code):
        return detail_for(registry, code, paths)
    return ReasonDetail(
        code=code, severity="error", message="unregistered reason code", next_action=""
    )


class VaultModule(Module):
    """Reports and initializes the vault layout; never moves a fixed root."""

    name = "vault"
    description = (
        "Owns the layer contract: the fixed raw/review/wiki roots, creation roots, "
        "and the durable/disposable state roles."
    )
    version = "0.10.0"

    def __init__(self) -> None:
        super().__init__()
        self._layout: VaultLayout | None = None

    def init(self, context: CoreContext) -> None:
        """Read the layout from scoped configuration and report what it implies."""
        super().init(context)
        self._layout = self._read_layout(context)
        findings = self._layout.findings()
        if findings:
            self.logger.warning("vault layout findings", codes=[item.code for item in findings])
        self.logger.debug(
            "vault configured",
            root=str(self._layout.root),
            layers={layer: self._layout.layer_folder(layer) for layer in LAYERS},
        )

    def _read_layout(self, context: CoreContext) -> VaultLayout:
        """Build the layout from this module's scoped keys, anchored under the project home."""
        config = self.config
        configured = Path(config.get_str("root", "."))
        root = configured if configured.is_absolute() else context.paths.root / configured
        return VaultLayout(
            root=root.resolve(),
            layer_folders={
                LAYER_RAW: normalize_layer_name(config.get_str("layer_raw", LAYER_RAW)),
                LAYER_REVIEW: normalize_layer_name(config.get_str("layer_review", LAYER_REVIEW)),
                LAYER_WIKI: normalize_layer_name(config.get_str("layer_wiki", LAYER_WIKI)),
            },
            creation_roots=tuple(config.get_list("creation_roots", ["wiki/inbox"])),
            durable_dir=config.get_str("durable_dir", "data"),
            disposable_dir=config.get_str("disposable_dir", "var"),
            contract_dir=config.get_str("contract_dir", "contracts"),
        )

    def layout(self) -> VaultLayout | None:
        """Return the layout this module owns, for other modules through the registry."""
        return self._layout

    def config_schema(self) -> ConfigSchema:
        """Declare every key this module reads, so 'kdx config check' can judge it."""
        return ConfigSchema(
            module=self.name,
            fields=(
                ConfigField(
                    "root", ConfigKind.STR, ".", description="the vault root: one plain folder"
                ),
                ConfigField(
                    "layer_raw", ConfigKind.STR, LAYER_RAW, description="the capture layer root"
                ),
                ConfigField(
                    "layer_review",
                    ConfigKind.STR,
                    LAYER_REVIEW,
                    description="the review layer root",
                ),
                ConfigField(
                    "layer_wiki", ConfigKind.STR, LAYER_WIKI, description="the knowledge layer root"
                ),
                ConfigField(
                    "creation_roots",
                    ConfigKind.LIST,
                    ["wiki/inbox"],
                    description="configured places inside the knowledge layer where new notes land",
                ),
                ConfigField(
                    "durable_dir", ConfigKind.STR, "data", description="durable state role"
                ),
                ConfigField(
                    "disposable_dir", ConfigKind.STR, "var", description="disposable runtime role"
                ),
                ConfigField(
                    "contract_dir", ConfigKind.STR, "contracts", description="contract bundle role"
                ),
            ),
        )

    def diagnostics(self) -> tuple[DiagnosticCheck, ...]:
        """Report how the layout answers the layer contract."""
        layout = self._layout
        if layout is None:
            return (
                DiagnosticCheck(
                    name="layout",
                    message="the vault layout was never configured",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Check modules.vault.root and the project home.",
                    module=self.name,
                ),
            )
        registry = reason_registry(self.context)
        checks: list[DiagnosticCheck] = []
        for finding in layout.findings():
            checks.append(self._check_for(registry, finding))
        for layer in layout.missing_layers():
            detail = _detail(registry, "LAYER_ROOT_MISSING", (layout.layer_folder(layer),))
            checks.append(
                DiagnosticCheck(
                    name="layer-missing",
                    message=f"{detail.code}: layer {layer!r} has no root folder yet",
                    severity=DiagnosticSeverity.WARNING,
                    hint=detail.next_action,
                    module=self.name,
                )
            )
        if not checks:
            detail = _detail(registry, "VAULT_OK")
            checks.append(
                DiagnosticCheck(
                    name="layout",
                    message=f"{detail.code}: the three fixed layer roots exist and are distinct",
                    severity=DiagnosticSeverity.INFO,
                    module=self.name,
                )
            )
        return tuple(checks)

    def _check_for(self, registry: ReasonRegistry | None, finding: LayerFinding) -> DiagnosticCheck:
        """Turn one layout finding into a doctor row."""
        detail = _detail(registry, finding.code, finding.paths)
        where = f" [{', '.join(finding.paths)}]" if finding.paths else ""
        return DiagnosticCheck(
            name=finding.code.lower().replace("_", "-"),
            message=f"{detail.code}: {detail.message}{where}",
            severity=SEVERITY_BY_NAME.get(detail.severity, DiagnosticSeverity.ERROR),
            hint=detail.next_action,
            module=self.name,
        )

    def health(self) -> dict[str, Any]:
        """Extend the lifecycle block with what an operator needs about the vault."""
        data = super().health()
        layout = self._layout
        if layout is not None:
            data.update(
                {
                    "root": str(layout.root),
                    "layers": {layer: layout.layer_folder(layer) for layer in LAYERS},
                    "missing_layers": list(layout.missing_layers()),
                    "finding_codes": [item.code for item in layout.findings()],
                }
            )
        return data

    def register_cli(self, surface: CliSurface) -> None:
        """Contribute 'kdx vault status' and 'kdx vault init'."""
        surface.add_command(
            CliCommand(
                name="vault",
                outcome_codes=OUTCOME_CODES,
                help="Vault layout: the fixed capture, review, and knowledge layers.",
                module_name=self.name,
                subcommands=(
                    CliCommand(
                        name="status",
                        help="Report the layer contract, the state roles, and what is missing.",
                        module_name=self.name,
                        handler=_status_command,
                        args=_json_arg(),
                    ),
                    CliCommand(
                        name="init",
                        help="Create the missing fixed layer roots. Never moves or merges one.",
                        module_name=self.name,
                        handler=_init_command,
                        args=_json_arg(),
                    ),
                ),
            )
        )


def _json_arg() -> tuple[CliArgument, ...]:
    """The machine-readable flag every kdx-wiki command answers with."""
    return (
        CliArgument(
            ("--json",),
            dest="as_json",
            action="store_true",
            help="Emit the machine-readable envelope.",
        ),
    )


def _status_command(request: CliRequest) -> int:
    """Report the layout as a self-explaining outcome."""
    from kdx_wiki.presentation import emit

    context = request.context
    layout = vault_layout(context)
    if layout is None:
        return emit(
            Outcome(
                verdict="unregistered",
                band=int(ExitBand.ENVIRONMENT),
                details=(_detail(reason_registry(context), "PATH_OUTSIDE_VAULT"),),
            ),
            as_json=bool(request.flag("as_json")),
        )
    registry = reason_registry(context)
    details = [_detail(registry, item.code, item.paths) for item in layout.findings()]
    details.extend(
        _detail(registry, "LAYER_ROOT_MISSING", (layout.layer_folder(layer),))
        for layer in layout.missing_layers()
    )
    fatal = any(detail.severity == Severity.ERROR.value for detail in details)
    band = int(ExitBand.VALIDATION_FAILED) if fatal else int(ExitBand.DONE)
    verdict = "broken" if fatal else ("needs_init" if layout.missing_layers() else "intact")
    return emit(
        Outcome(
            verdict=verdict,
            band=band,
            details=tuple(details),
            data={
                "root": str(layout.root),
                "layers": {layer: layout.layer_folder(layer) for layer in LAYERS},
            },
        ),
        as_json=bool(request.flag("as_json")),
    )


def _init_command(request: CliRequest) -> int:
    """Create missing fixed layer roots, then report exactly what was created."""
    from kdx_wiki.presentation import emit

    context = request.context
    layout = vault_layout(context)
    registry = reason_registry(context)
    if layout is None:
        return emit(
            Outcome(verdict="unregistered", band=int(ExitBand.ENVIRONMENT)),
            as_json=bool(request.flag("as_json")),
        )
    findings = layout.findings()
    fatal = [
        item
        for item in findings
        if _detail(registry, item.code, item.paths).severity == Severity.ERROR.value
    ]
    if fatal:
        return emit(
            Outcome(
                verdict="refused",
                band=int(ExitBand.VALIDATION_FAILED),
                details=tuple(_detail(registry, item.code, item.paths) for item in fatal),
            ),
            as_json=bool(request.flag("as_json")),
        )
    keeper = module_instance(context, "layout")
    created = (*layout.ensure_layers(), *(keeper.stamp() if keeper is not None else ()))
    if not created:
        return emit(
            Outcome(
                verdict="no_work",
                band=int(ExitBand.NO_WORK),
                details=(_detail(registry, "VAULT_OK"),),
            ),
            as_json=bool(request.flag("as_json")),
        )
    return emit(
        Outcome(
            verdict="initialized",
            band=int(ExitBand.DONE),
            details=(_detail(registry, "VAULT_INITIALIZED", created),),
            data={"created": list(created)},
        ),
        as_json=bool(request.flag("as_json")),
    )


MODULE = VaultModule()
