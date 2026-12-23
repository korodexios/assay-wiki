"""policy: the published envelope the system runs inside.

One pinned contract declares the numeric limits, the retention classes, and the legal
promotion modes. Configuration may tighten the envelope, never widen it. A scope violation
is not an error: it routes the work to Review.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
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
    ScopedConfig,
)

from assay_wiki.contract.exitbands import OUTCOME_CODES, ExitBand
from assay_wiki.domain.policy import (
    LIMIT_NAMES,
    MODE_AUTOMATIC,
    PolicyView,
    automatic_promotions,
    check_scope,
    effective,
    load_policy,
    mode_codes,
    promotion_budget,
    retention_class,
)
from assay_wiki.domain.reasons import Outcome
from assay_wiki.domain.services import bundle_report, module_instance, reason_registry
from assay_wiki.errors import ContractViolation
from assay_wiki.presentation import detail_or_plain, emit, json_arg

FLAG_FOR_LIMIT = {
    "max_files": "files",
    "max_lines": "lines",
    "max_runtime_seconds": "runtime-seconds",
    "max_model_calls": "model-calls",
    "max_tokens": "tokens",
    "max_notes_touched": "notes",
    "max_operations": "operations",
    "max_decisions_per_pass": "decisions",
    "max_auto_promotions": "auto-promotions",
}


class PolicyModule(Module):
    """The policy domain object: limits, retention, and the promotion switch."""

    name = "policy"
    description = (
        "Published policy: numeric limits, "
        + "retention classes, promotion-mode switch; scope exceeded routes to Review."
    )
    version = "0.8.1"

    def __init__(self) -> None:
        super().__init__()
        self._context: CoreContext | None = None
        self._payload: Mapping[str, Any] | None = None

    def init(self, context: CoreContext) -> None:
        """Load the published policy."""
        self._context = context
        self._payload = None
        from assay_wiki.domain.services import contract_dir_of

        root = contract_dir_of(context)
        if root is not None:
            self._payload = load_policy(root)

    def on_config_reload(self, config: ScopedConfig) -> None:
        """Re-read the published policy after a configuration change."""
        self.init(self.require_context())

    def config_schema(self) -> ConfigSchema:
        """Every published limit can be tightened through configuration."""
        return ConfigSchema(
            module=self.name,
            fields=tuple(
                ConfigField(
                    key=name,
                    kind=ConfigKind.INT,
                    default=0,
                    description=(
                        "Tighten the published limit; a larger value never widens the "
                        "envelope, and 0 means the published number stands."
                    ),
                )
                for name in LIMIT_NAMES
            ),
        )

    # ------------------------------------------------------------------ view

    def overrides(self) -> dict[str, int]:
        """Return the configured tightenings, ignoring zeros."""
        out: dict[str, int] = {}
        for name in LIMIT_NAMES:
            value = self.config.get_int(name, 0)
            if value:
                out[name] = value
        return out

    def view(self) -> PolicyView:
        """Return the effective policy, stamped with the current bundle fingerprint."""
        payload = self._payload
        if payload is None:
            from assay_wiki.domain.services import contract_dir_of

            root = contract_dir_of(self._context)
            loaded: Mapping[str, Any] = {"limits": {}, "retention": {}}
            if root is not None:
                try:
                    loaded = load_policy(root)
                except ContractViolation:
                    loaded = {"limits": {}, "retention": {}}
            payload = loaded
            self._payload = payload if root is not None else None
        report = bundle_report(self._context)
        return effective(
            payload,
            overrides=self.overrides(),
            bundle_fingerprint=report.fingerprint if report is not None else "",
        )

    def blocked(self) -> bool:
        """True when the contract bundle the policy derives from is not current."""
        report = bundle_report(self._context)
        return report is None or not report.ok

    def limits(self) -> Mapping[str, int]:
        """Return the effective limits."""
        return self.view().limits

    def limit(self, name: str) -> int:
        """Return one effective limit, or zero when the name is not published."""
        return int(self.view().limits.get(name, 0))

    def check(self, scope: Mapping[str, int]) -> tuple[tuple[Mapping[str, Any], ...], bool]:
        """Compare an intended scope with the envelope."""
        return check_scope(self.view(), scope)

    def scope_from(self, pairs: Sequence[str]) -> tuple[tuple[str, ...], dict[str, int]]:
        """Parse NAME=VALUE scope pairs, naming an unregistered limit."""
        scope: dict[str, int] = {}
        problems: list[str] = []
        invalid: list[str] = []
        for pair in pairs:
            text = str(pair)
            if "=" not in text:
                problems.append(text)
                continue
            name, _, value = text.partition("=")
            name = name.strip()
            if name not in LIMIT_NAMES:
                problems.append(name)
                continue
            try:
                number = int(value.strip())
            except ValueError:
                problems.append(name)
                continue
            if number < 0:
                invalid.append(name)
                continue
            scope[name] = number
        if problems:
            return ("POLICY_UNREGISTERED_LIMIT",), scope
        if invalid:
            return ("POLICY_SCOPE_INVALID",), scope
        return (), scope

    def scope_from_request(self, request: CliRequest) -> tuple[tuple[str, ...], dict[str, int]]:
        """Merge the documented flags and the NAME=VALUE positionals into one scope."""
        scope: dict[str, int] = {}
        codes, positional = self.scope_from(
            tuple(str(item) for item in request.option("scope", ()))
        )
        scope.update(positional)
        for name in LIMIT_NAMES:
            raw = request.option(name, "")
            if raw is None or str(raw) == "":
                continue
            try:
                number = int(str(raw))
            except ValueError:
                codes = ("POLICY_UNREGISTERED_LIMIT",)
                continue
            if number < 0:
                codes = ("POLICY_SCOPE_INVALID",)
                continue
            scope[name] = number
        return codes, scope

    def retention(self, kind: str) -> str:
        """Return the retention class for a record kind."""
        return retention_class(self.view(), kind)[0]

    def promotion_mode(self) -> str:
        """Return the effective promotion mode."""
        return self.view().promotion_mode

    def automatic_used(self) -> int:
        """Count the automatic promotions the receipt ledger already records."""
        receipts = module_instance(self._context, "receipts")
        if receipts is None:
            return 0
        return automatic_promotions([item.as_record() for item in receipts.receipts()])

    def budget(self) -> int:
        """Return how many automatic promotions the ledger may still hold."""
        return promotion_budget(self.view(), self.automatic_used())

    # ----------------------------------------------------------- diagnostics

    def diagnostics(self) -> tuple[DiagnosticCheck, ...]:
        """Report the policy posture honestly."""
        view = self.view()
        mode = self.promotion_mode()
        checks: list[DiagnosticCheck] = [
            DiagnosticCheck(
                name="policy",
                message=(
                    f"policy v{view.policy_version}: {len(view.limits)} limits, "
                    f"{len(view.retention)} retention classes, "
                    + (
                        f"{len(view.tightened)} tightened by configuration"
                        if view.tightened
                        else "no tightening"
                    )
                ),
                severity=DiagnosticSeverity.INFO,
                module=self.name,
            ),
            DiagnosticCheck(
                name="policy-mode",
                message=(
                    "promotion mode is automatic: bounded, receipted, and undoable, "
                    "but not review-first"
                    if mode == MODE_AUTOMATIC
                    else (
                        "promotion mode is reviewed: nothing changes knowledge"
                        " without a human decision"
                    )
                ),
                severity=DiagnosticSeverity.WARNING
                if mode == MODE_AUTOMATIC
                else DiagnosticSeverity.INFO,
                module=self.name,
            ),
        ]
        if self._payload is None:
            checks.append(
                DiagnosticCheck(
                    name="policy-unreadable",
                    message="the published policy could not be read, so no limit is in force",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Restore contracts/policy.json and re-pin the bundle.",
                    module=self.name,
                )
            )
        if self.blocked():
            checks.append(
                DiagnosticCheck(
                    name="policy-drift",
                    message="the policy view is derived from a contract bundle that is not current",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Run kdx contracts check, then re-pin with make pin.",
                    module=self.name,
                )
            )
        return tuple(checks)

    def health(self) -> dict[str, Any]:
        """Report the effective policy for the control plane."""
        view = self.view()
        data = view.as_dict()
        data["blocked"] = self.blocked()
        data["automatic_used"] = self.automatic_used()
        data["budget"] = self.budget()
        return data

    # ------------------------------------------------------------------- cli

    def register_cli(self, surface: CliSurface) -> None:
        """Add the policy commands."""
        surface.add_command(
            CliCommand(
                name="policy",
                outcome_codes=OUTCOME_CODES,
                help="Show the published envelope, and ask whether a scope fits inside it.",
                module_name=self.name,
                subcommands=(
                    CliCommand(
                        name="show",
                        help="Print the effective limits, retention classes, and promotion mode.",
                        module_name=self.name,
                        handler=_policy_show_command,
                        args=json_arg(),
                    ),
                    CliCommand(
                        name="check",
                        help="Ask whether an intended scope stays inside the envelope.",
                        module_name=self.name,
                        handler=_policy_check_command,
                        args=(
                            *(
                                CliArgument(
                                    (f"--{FLAG_FOR_LIMIT[name]}",),
                                    dest=name,
                                    metavar="N",
                                    help=f"the intended {name}",
                                    type="int",
                                    default=None,
                                )
                                for name in LIMIT_NAMES
                            ),
                            CliArgument(
                                ("scope",),
                                dest="scope",
                                metavar="NAME=VALUE",
                                nargs="*",
                                default=(),
                                help="an additional scope pair to check",
                            ),
                            *json_arg(),
                        ),
                    ),
                ),
            )
        )


def _policy(request: CliRequest) -> Any:
    """Return the policy module through the registry, or None."""
    return module_instance(request.context, "policy")


def _outcome(
    request: CliRequest,
    verdict: str,
    band: int,
    codes: Sequence[str],
    data: Mapping[str, Any],
) -> int:
    """Render one policy outcome."""
    registry = reason_registry(request.context)
    details = tuple(detail_or_plain(registry, code) for code in codes)
    return emit(
        Outcome(verdict=verdict, band=band, details=details, data=dict(data)),
        as_json=bool(request.flag("as_json")),
    )


def _policy_show_command(request: CliRequest) -> int:
    """Print the effective policy."""
    module = _policy(request)
    if module is None:
        return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})
    view = module.view()
    codes = mode_codes(view)
    band = int(ExitBand.DONE)
    if module.blocked():
        codes = ("POLICY_STAMP_MISMATCH", *codes)
        band = int(ExitBand.BLOCKED)
    data = view.as_dict()
    data["automatic_used"] = module.automatic_used()
    data["budget"] = module.budget()
    return _outcome(request, "shown", band, codes, data)


def _policy_check_command(request: CliRequest) -> int:
    """Answer whether an intended scope stays inside the envelope."""
    module = _policy(request)
    if module is None:
        return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})
    codes, scope = module.scope_from_request(request)
    if codes:
        return _outcome(
            request,
            "invalid",
            int(ExitBand.VALIDATION_FAILED),
            codes,
            {"scope": scope, "limits": list(LIMIT_NAMES)},
        )
    exceeded, within = module.check(scope)
    if within:
        return _outcome(
            request,
            "within_scope",
            int(ExitBand.DONE),
            ("POLICY_WITHIN_SCOPE",),
            {"scope": scope, "exceeded": []},
        )
    return _outcome(
        request,
        "scope_exceeded",
        int(ExitBand.HELD),
        ("POLICY_SCOPE_EXCEEDED",),
        {"scope": scope, "exceeded": [dict(item) for item in exceeded]},
    )


MODULE = PolicyModule()
