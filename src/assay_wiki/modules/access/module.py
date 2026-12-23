"""access: intent-scoped authority over registered collections, failing closed.

Every read, index, model, advise, propose, apply, or create is answered by the registered
collection that owns the path. Nothing registered, nothing owned, or two owners means no.
An explanation names the rule and grants nothing.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from kdx_core import (
    CliArgument,
    CliCommand,
    CliRequest,
    CliSurface,
    ConfigSchema,
    CoreContext,
    DiagnosticCheck,
    DiagnosticSeverity,
    Module,
    ScopedConfig,
)

from assay_wiki.contract.exitbands import OUTCOME_CODES, ExitBand
from assay_wiki.domain.access import (
    ACTOR_AUTOMATION,
    ACTOR_HUMAN,
    ALLOWED,
    HELD,
    INTENTS,
    MODES,
    PROTECTIONS,
    READ_INTENTS,
    REFUSED,
    WRITE_INTENTS,
    AccessContract,
    AccessDecision,
    ambiguous_prefixes,
    evaluate,
    load_access,
)
from assay_wiki.domain.actors import acting_user
from assay_wiki.domain.reasons import Outcome
from assay_wiki.domain.services import contract_dir_of, module_instance, reason_registry
from assay_wiki.presentation import detail_or_plain, emit, json_arg

ACTORS: tuple[str, ...] = (ACTOR_AUTOMATION, ACTOR_HUMAN)

BAND_FOR_KIND = {
    ALLOWED: int(ExitBand.DONE),
    HELD: int(ExitBand.HELD),
    REFUSED: int(ExitBand.VALIDATION_FAILED),
}


class AccessModule(Module):
    """The access model: collections, intents, authority modes, protections."""

    name = "access"
    description = (
        "Intent-scoped access: registered "
        + "collections, authority modes, protections, fail-closed ownership."
    )
    version = "0.8.1"

    def __init__(self) -> None:
        super().__init__()
        self._context: CoreContext | None = None
        self._contract: AccessContract | None = None

    def init(self, context: CoreContext) -> None:
        """Load the registered access model."""
        self._context = context
        self._contract = None
        root = contract_dir_of(context)
        if root is not None:
            self._contract = load_access(root)

    def on_config_reload(self, config: ScopedConfig) -> None:
        """Re-read the registration after a configuration change."""
        self.init(self.require_context())

    def config_schema(self) -> ConfigSchema:
        """The registration lives in the pinned contract, not in configuration."""
        return ConfigSchema(module=self.name, fields=())

    def contract(self) -> AccessContract:
        """Return the registered access model, or an empty registration."""
        if self._contract is None:
            root = contract_dir_of(self._context)
            if root is not None:
                self._contract = load_access(root)
        if self._contract is None:
            return AccessContract(
                intents=INTENTS,
                modes=MODES,
                protections=PROTECTIONS,
                write_intents=WRITE_INTENTS,
                read_intents=READ_INTENTS,
                protected_tags=(),
                human_synthesis_tags=(),
                collections=(),
            )
        return self._contract

    def evaluate(
        self,
        intent: str,
        path: str,
        *,
        tags: Sequence[str] = (),
        actor: str = ACTOR_AUTOMATION,
    ) -> AccessDecision:
        """Answer one intent over one path under the current registration."""
        return evaluate(self.contract(), intent, path, tags=tuple(tags), actor=actor)

    def explain(
        self,
        intent: str,
        path: str,
        *,
        tags: Sequence[str] = (),
        actor: str = ACTOR_AUTOMATION,
    ) -> dict[str, Any]:
        """Name the rule that answered, and state plainly that it grants nothing."""
        decision = self.evaluate(intent, path, tags=tags, actor=actor)
        data = decision.as_dict()
        data["grants"] = False
        data["intent"] = intent
        data["path"] = str(path)
        data["actor"] = actor
        return data

    def diagnostics(self) -> tuple[DiagnosticCheck, ...]:
        """Report the registration and any ownership stop."""
        contract = self.contract()
        checks: list[DiagnosticCheck] = []
        if self._contract is None:
            checks.append(
                DiagnosticCheck(
                    name="access-unregistered",
                    message="the access contract could not be read, so every intent fails closed",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Restore contracts/access.json and re-pin the bundle.",
                    module=self.name,
                )
            )
        checks.extend(
            [
                DiagnosticCheck(
                    name="access",
                    message=(
                        f"{len(contract.collections)} registered collections, "
                        f"{len(contract.intents)} intents, {len(contract.protections)} protections"
                    ),
                    severity=DiagnosticSeverity.INFO,
                    module=self.name,
                )
            ]
        )
        for prefix in ambiguous_prefixes(contract):
            checks.append(
                DiagnosticCheck(
                    name="access-ambiguous",
                    message=f"two collections claim the prefix {prefix}",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Give the collections distinct prefixes in contracts/access.json.",
                    module=self.name,
                )
            )
        return tuple(checks)

    def health(self) -> dict[str, Any]:
        """Report the registration for the control plane."""
        contract = self.contract()
        data = contract.as_dict()
        data["ambiguous_prefixes"] = list(ambiguous_prefixes(contract))
        return data

    # ------------------------------------------------------------------- cli

    def register_cli(self, surface: CliSurface) -> None:
        """Add the access commands."""
        surface.add_command(
            CliCommand(
                name="access",
                outcome_codes=OUTCOME_CODES,
                help="Ask what the registered collections allow, and why.",
                module_name=self.name,
                subcommands=(
                    CliCommand(
                        name="list",
                        help="Print the registered collections, modes, intents, and protections.",
                        module_name=self.name,
                        handler=_access_list_command,
                        args=json_arg(),
                    ),
                    CliCommand(
                        name="check",
                        help="Answer one intent over one path: allowed, refused, or held.",
                        module_name=self.name,
                        handler=_access_check_command,
                        args=_decision_args(),
                    ),
                    CliCommand(
                        name="explain",
                        help="Name the rule that answered; an explanation grants nothing.",
                        module_name=self.name,
                        handler=_access_explain_command,
                        args=_decision_args(),
                    ),
                ),
            )
        )


def _decision_args() -> tuple[CliArgument, ...]:
    """The shared argument shape for check and explain."""
    return (
        CliArgument(
            ("intent",),
            dest="intent",
            metavar="INTENT",
            help="read, index, model, advise, propose, apply, or create",
        ),
        CliArgument(
            ("path",),
            dest="path",
            metavar="PATH",
            help="the vault-relative path the intent targets",
        ),
        CliArgument(
            ("--tag",),
            dest="tags",
            metavar="TAG",
            help="a classification tag of the object; repeatable",
            action="append",
            default=None,
        ),
        CliArgument(
            ("--actor",),
            dest="actor",
            metavar="WHO",
            help="automation (default) or human",
            choices=ACTORS,
            default=ACTOR_AUTOMATION,
        ),
        *json_arg(),
    )


def _access(request: CliRequest) -> Any:
    """Return the access module through the registry, or None."""
    return module_instance(request.context, "access")


def _outcome(
    request: CliRequest,
    verdict: str,
    band: int,
    codes: Sequence[str],
    data: Mapping[str, Any],
) -> int:
    """Render one access outcome."""
    registry = reason_registry(request.context)
    details = tuple(detail_or_plain(registry, code) for code in codes)
    return emit(
        Outcome(verdict=verdict, band=band, details=details, data=dict(data)),
        as_json=bool(request.flag("as_json")),
    )


def _request_decision(module: Any, request: CliRequest) -> AccessDecision:
    """Evaluate the intent the request names."""
    decision: AccessDecision = module.evaluate(
        str(request.option("intent", "")),
        str(request.option("path", "")),
        tags=tuple(str(item) for item in (request.option("tags", None) or ())),
        actor=acting_user(request, ACTOR_AUTOMATION),
    )
    return decision


def _access_list_command(request: CliRequest) -> int:
    """Print the registration."""
    module = _access(request)
    if module is None:
        return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})
    return _outcome(
        request,
        "listed",
        int(ExitBand.DONE),
        ("ACCESS_ALLOWED",),
        module.contract().as_dict(),
    )


def _access_check_command(request: CliRequest) -> int:
    """Answer one intent over one path."""
    module = _access(request)
    if module is None:
        return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})
    decision = _request_decision(module, request)
    data = decision.as_dict()
    data["intent"] = str(request.option("intent", ""))
    data["path"] = str(request.option("path", ""))
    return _outcome(request, decision.kind, BAND_FOR_KIND[decision.kind], decision.codes, data)


def _access_explain_command(request: CliRequest) -> int:
    """Name the rule, and grant nothing."""
    module = _access(request)
    if module is None:
        return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})
    data = module.explain(
        str(request.option("intent", "")),
        str(request.option("path", "")),
        tags=tuple(str(item) for item in (request.option("tags", None) or ())),
        actor=acting_user(request, ACTOR_AUTOMATION),
    )
    return _outcome(
        request,
        "explained",
        int(ExitBand.DONE),
        ("ACCESS_EXPLAIN_ONLY",),
        data,
    )


MODULE = AccessModule()
