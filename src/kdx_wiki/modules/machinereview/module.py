"""machinereview: a decision model may review, and its ceiling is Silver.

A verdict is read as evidence about a model's judgement, never as authority. It is checked
against the exact case revision the model claims it read, carried through the ordinary
decision, transaction, and receipt spine, and recorded with the model's identity. A machine
never reaches Gold, never overrules a human, and never decides what only a human may decide.
When the reviewer is off, it does zero work: no case is read, nothing is written, no model
budget is spent.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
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
    ScopedConfig,
)

from kdx_wiki.contract.exitbands import OUTCOME_CODES, ExitBand
from kdx_wiki.contract.validate import load_schema, validate_payload
from kdx_wiki.domain import machine as mc
from kdx_wiki.domain.cases import Case
from kdx_wiki.domain.jsonio import loads as json_loads
from kdx_wiki.domain.reasons import Outcome
from kdx_wiki.domain.services import (
    contract_dir_of,
    module_instance,
    reason_registry,
    vault_layout,
)
from kdx_wiki.errors import RECORD_ERRORS
from kdx_wiki.presentation import detail_or_plain, emit

DEFAULT_ACTOR: str = ""
DEFAULT_VERDICT_FILE: str = ""

EMITTED_CODES: tuple[str, ...] = mc.EMITTED_CODES

STATE_DECIDABLE: tuple[str, ...] = ("open", "stale", "decided")
STATE_MOVED: tuple[str, ...] = ("closed", "applied")

VERDICT_BY_ACTION: Mapping[str, str] = {
    "approve": "accept",
    "defer": "hold",
    "reject": "reject",
}

BAND_BY_CODE: Mapping[str, int] = {
    "MACHINE_SCOPE_EXCEEDED": int(ExitBand.QUEUED),
    "MACHINE_DISAGREEMENT_QUEUED": int(ExitBand.QUEUED),
    "MACHINE_CASE_STALE": int(ExitBand.STALE),
    "MACHINE_HUMAN_ONLY": int(ExitBand.VALIDATION_FAILED),
    "MACHINE_VERDICT_INVALID": int(ExitBand.VALIDATION_FAILED),
    "MACHINE_CASE_UNKNOWN": int(ExitBand.VALIDATION_FAILED),
    "MACHINE_REPLAYED": 10,
    "MACHINE_DISABLED": 10,
}

KIND_BANDS: Mapping[str, int] = {
    "applied": int(ExitBand.DONE),
    "held": int(ExitBand.DONE),
    "rejected": int(ExitBand.DONE),
    "replay": 10,
    "disabled": 10,
    "refused": int(ExitBand.VALIDATION_FAILED),
    "stale": int(ExitBand.STALE),
    "disagreed": int(ExitBand.QUEUED),
}


@dataclass(frozen=True, slots=True)
class MachineResult:
    """What one machine submission did, in the shared outcome shape."""

    kind: str
    codes: tuple[str, ...]
    verdict_id: str = ""
    data: Mapping[str, Any] = field(default_factory=dict)


class MachinereviewModule(Module):
    """The machine reviewer: typed verdicts, Silver ceiling, human precedence."""

    name = "machinereview"
    description = "Machine review of Review cases, capped at the Silver ceiling."
    version = "0.10.1"

    def __init__(self) -> None:
        super().__init__()
        self._context: CoreContext | None = None
        self._rules: mc.MachineRules | None = None
        self._schema: Mapping[str, Any] | None = None
        self._record_schema: Mapping[str, Any] | None = None
        self._enabled: bool = False

    def init(self, context: CoreContext) -> None:
        super().init(context)
        self._context = context
        self._rules = None
        self._schema = None
        self._record_schema = None
        contract_dir = contract_dir_of(context)
        if contract_dir is not None:
            self._rules = mc.machine_rules(contract_dir)
            self._schema = load_schema(contract_dir, mc.VERDICT_SCHEMA)
            self._record_schema = load_schema(contract_dir, mc.VERDICT_RECORD_SCHEMA)
        config = self.config
        self._enabled = bool(config.get_bool("reviewer_enabled", False))

    def on_config_reload(self, config: ScopedConfig) -> None:
        self.init(self.require_context())

    def config_schema(self) -> ConfigSchema:
        """Declare the one switch this module reads; the contract carries the rest."""
        return ConfigSchema(
            module=self.name,
            fields=(
                ConfigField(
                    "reviewer_enabled",
                    ConfigKind.BOOL,
                    False,
                    label="A model may answer Review",
                    description="let a host-invoked decision model answer Review cases",
                ),
            ),
        )

    def rules(self) -> mc.MachineRules | None:
        """The pinned machine-review contract."""
        return self._rules

    def set_rules(self, rules: mc.MachineRules | None) -> None:
        """Swap the contract view, so a declared bound can be exercised in tests."""
        self._rules = rules

    def enabled(self) -> bool:
        """Whether the reviewer is switched on at all."""
        return self._enabled

    def set_enabled(self, enabled: bool) -> None:
        """Switch the reviewer, which is the whole of its configuration."""
        self._enabled = bool(enabled)

    def budget(self) -> int:
        """How many verdicts one submission may carry, under the published policy."""
        rules = self._rules
        if rules is None:
            return 0
        limit = rules.max_per_run
        policy = module_instance(self._context, "policy")
        if policy is not None:
            limit = min(limit, int(policy.limit("max_model_calls")))
        return max(0, limit)

    def review(self, source: str) -> MachineResult:
        """Carry one verdict payload through the spine, or refuse it with a named code."""
        rules = self._rules
        schema = self._schema
        record_schema = self._record_schema
        layout = vault_layout(self._context)
        if rules is None or schema is None or record_schema is None or layout is None:
            return MachineResult("refused", ("CONTRACT_MISSING",), data={"source": source})
        if not self._enabled:
            return MachineResult(
                "disabled",
                ("MACHINE_DISABLED",),
                data={"source": source, "enabled": False, "cases_read": 0},
            )
        payload = _read_payload(source)
        if payload is None:
            return MachineResult("refused", ("MACHINE_VERDICT_INVALID",), data={"source": source})
        items = _items_of(payload)
        if not items:
            return MachineResult("refused", ("MACHINE_VERDICT_INVALID",), data={"source": source})
        for item in items:
            if validate_payload(item, schema):
                return MachineResult(
                    "refused",
                    ("MACHINE_VERDICT_INVALID",),
                    data={"source": source, "case_id": str(item.get("case_id", ""))},
                )
        asked = len(items)
        limit = self.budget()
        if asked > limit:
            return MachineResult(
                "held",
                ("MACHINE_SCOPE_EXCEEDED",),
                data={"asked": asked, "budget": limit},
            )
        submission = mc.verdict_ids_for(items)
        folder = mc.verdict_folder_for(layout, rules)
        kinds: list[str] = []
        codes: list[str] = []
        verdict_ids: list[str] = []
        for item in items:
            verdict_id = mc.verdict_id_for(item)
            verdict_ids.append(verdict_id)
            kind, item_codes = self._carry(folder, record_schema, rules, item, submission)
            kinds.append(kind)
            codes.extend(item_codes)
        kind = _aggregate(kinds)
        unique = tuple(dict.fromkeys(codes))
        return MachineResult(
            kind,
            unique,
            verdict_id=verdict_ids[0] if len(verdict_ids) == 1 else "",
            data={
                "source": source,
                "verdicts": len(items),
                "outcomes": kinds,
                "verdict_ids": verdict_ids,
                "budget": limit,
            },
        )

    def _carry(
        self,
        folder: Path,
        record_schema: Mapping[str, Any],
        rules: mc.MachineRules,
        item: Mapping[str, Any],
        submission: str,
    ) -> tuple[str, tuple[str, ...]]:
        """Carry one verdict, and write its ledger record whenever it was acted on."""
        verdict_id = mc.verdict_id_for(item)
        prior = mc.verdict_record_for_plan(folder, verdict_id)
        if prior is not None and str(prior.get("outcome", "")) not in (
            mc.OUTCOME_STALE,
            mc.OUTCOME_REFUSED,
        ):
            return "replay", ("MACHINE_REPLAYED",)
        case_id = str(item.get("case_id", ""))
        review = module_instance(self._context, "review")
        case = review.case(case_id) if review is not None else None
        if case is None:
            return "refused", ("MACHINE_CASE_UNKNOWN",)
        if case.kind in rules.human_only:
            return "refused", ("MACHINE_HUMAN_ONLY",)
        verdict = str(item.get("verdict", ""))
        revision = int(item.get("revision", 0))
        etag = str(item.get("etag", ""))
        model = dict(item.get("model", {}))
        if not str(model.get("name", "")).strip():
            return "refused", ("MACHINE_VERDICT_INVALID",)
        actor = mc.actor_for(rules, model)
        rationale = str(item.get("rationale", ""))
        record = mc.new_verdict(
            verdict_id=verdict_id,
            case_id=case_id,
            submission=submission,
            verdict=verdict,
            model=model,
            invoker=str(item.get("invoker", "")),
            confidence=float(item.get("confidence", 0.0)),
            rationale=rationale,
            revision=revision,
            etag=etag,
            stamps=_stamps(),
        )
        if case.state in STATE_MOVED or case.revision != revision or case.etag != etag:
            saved = mc.write_verdict_fields(record, outcome=mc.OUTCOME_STALE)
            mc.save_verdict(folder, verdict_id, saved, record_schema)
            return "stale", ("MACHINE_CASE_STALE",)
        human = self._human_verdict(case, rules)
        if human and human != verdict:
            opened = self._open_contradiction(review, rules, case)
            saved = mc.write_verdict_fields(
                record,
                outcome=mc.OUTCOME_DISAGREED,
                case_opened=opened.case_id if opened is not None else "",
            )
            mc.save_verdict(folder, verdict_id, saved, record_schema)
            return "disagreed", ("MACHINE_DISAGREEMENT_QUEUED",)
        if case.state not in STATE_DECIDABLE:
            saved = mc.write_verdict_fields(record, outcome=mc.OUTCOME_STALE)
            mc.save_verdict(folder, verdict_id, saved, record_schema)
            return "stale", ("MACHINE_CASE_STALE",)
        tier_before = self._tier_of(case.target)
        if tier_before and _above(tier_before, rules.ceiling, self._tier_ranks()):
            # Read before anything is applied: a tier above the machine ceiling is a human's.
            saved = mc.write_verdict_fields(
                record, outcome=mc.OUTCOME_HELD, tier_before=tier_before, tier_after=tier_before
            )
            mc.save_verdict(folder, verdict_id, saved, record_schema)
            return "held", ("MACHINE_CEILING_KEPT", "MACHINE_HELD")
        action = rules.verdicts.get(verdict, "")
        if not action:
            saved = mc.write_verdict_fields(record, outcome=mc.OUTCOME_REFUSED)
            mc.save_verdict(folder, verdict_id, saved, record_schema)
            return "refused", ("MACHINE_VERDICT_INVALID",)
        decided = review.decide(
            case_id,
            action=action,
            revision=revision,
            etag=etag,
            actor=actor,
            note=rationale,
        )
        decision = decided.decision
        decision_id = decision.decision_id if decision is not None else ""
        if decided.kind == "stale":
            saved = mc.write_verdict_fields(
                record, outcome=mc.OUTCOME_STALE, decision_id=decision_id
            )
            mc.save_verdict(folder, verdict_id, saved, record_schema)
            return "stale", ("MACHINE_CASE_STALE",)
        if decided.kind not in ("recorded", "replay"):
            saved = mc.write_verdict_fields(
                record, outcome=mc.OUTCOME_REFUSED, decision_id=decision_id
            )
            mc.save_verdict(folder, verdict_id, saved, record_schema)
            return "refused", tuple(decided.codes) or ("MACHINE_VERDICT_INVALID",)
        if verdict == "hold":
            saved = mc.write_verdict_fields(
                record, outcome=mc.OUTCOME_HELD, decision_id=decision_id
            )
            mc.save_verdict(folder, verdict_id, saved, record_schema)
            return "held", ("MACHINE_HELD",)
        if verdict == "reject":
            saved = mc.write_verdict_fields(
                record, outcome=mc.OUTCOME_REJECTED, decision_id=decision_id
            )
            mc.save_verdict(folder, verdict_id, saved, record_schema)
            return "rejected", ("MACHINE_REJECTED",)
        applied = self._apply(decision_id)
        receipt_id = str(applied.get("receipt_id", ""))
        applied_ok = str(applied.get("kind", "")) in ("applied", "replay")
        if not tier_before:
            tier_before = self._tier_of(case.target)
        tier_after = tier_before
        tier_actor = ""
        tier_receipt = ""
        tier_codes: tuple[str, ...] = ()
        if tier_before:
            if _at_or_above(tier_before, rules.ceiling, self._tier_ranks()):
                tier_codes = ("MACHINE_CEILING_KEPT",)
            elif applied_ok:
                changed = self._raise_tier(case.target, rules.ceiling, actor)
                if changed.get("kind") == "applied":
                    tier_after = rules.ceiling
                    tier_actor = actor
                    tier_receipt = str(changed.get("receipt_id", ""))
                    tier_codes = ("MACHINE_TIER_APPLIED",)
                elif changed.get("kind") == "nothing":
                    tier_codes = ("MACHINE_CEILING_KEPT",)
                else:
                    tier_codes = ("MACHINE_TIER_REFUSED",)
        if applied_ok:
            outcome = mc.OUTCOME_APPLIED
            codes: tuple[str, ...] = ("MACHINE_APPLIED", *tier_codes)
        else:
            outcome = mc.OUTCOME_REFUSED
            codes = tuple(applied.get("codes", ())) + tier_codes or ("MACHINE_TIER_REFUSED",)
        saved = mc.write_verdict_fields(
            record,
            outcome=outcome,
            decision_id=decision_id,
            receipt_id=receipt_id,
            tier_before=tier_before,
            tier_after=tier_after,
            tier_actor=tier_actor,
            tier_receipt_id=tier_receipt,
        )
        mc.save_verdict(folder, verdict_id, saved, record_schema)
        return ("applied" if applied_ok else "refused"), codes

    def _human_verdict(self, case: Case, rules: mc.MachineRules) -> str:
        """What the humans who already decided this case concluded, if any did."""
        review = module_instance(self._context, "review")
        if review is None:
            return ""
        prefix = rules.actor_prefix + ":"
        answer = ""
        for decision_id in case.decision_ids:
            decision = review.decision(decision_id)
            if decision is None or decision.actor.startswith(prefix):
                continue
            answer = VERDICT_BY_ACTION.get(decision.action, "")
        return answer

    def _open_contradiction(self, review: Any, rules: mc.MachineRules, case: Case) -> Case | None:
        """A machine that disagrees with a human opens an ordinary contradiction case."""
        try:
            opened = review.open(
                rules.disagreement_case,
                case.target,
                "MACHINE_DISAGREEMENT_QUEUED",
                case.evidence,
                case.base,
            )
        except RECORD_ERRORS:
            return None
        return opened if isinstance(opened, Case) else None

    def _apply(self, decision_id: str) -> dict[str, Any]:
        """Apply the machine's decision through the ordinary transaction spine."""
        txn = module_instance(self._context, "txn")
        if txn is None or not decision_id:
            return {"kind": "refused", "codes": ("MACHINE_TIER_REFUSED",)}
        result = txn.apply_decision(decision_id)
        receipt = getattr(result.receipt, "receipt_id", "")
        return {
            "kind": str(result.kind),
            "codes": tuple(result.codes),
            "receipt_id": str(receipt or ""),
        }

    def _tier_of(self, target: str) -> str:
        """The tier a knowledge note currently claims, or empty when it is not one.

        One note, read once: the trust layer answers for the path it was asked about, so a
        verdict does not re-scan the whole knowledge layer.
        """
        trust = module_instance(self._context, "trust")
        if trust is None:
            return ""
        return str(trust.tier_of(target))

    def _tier_ranks(self) -> Mapping[str, int]:
        """The tier ladder from the trust contract; this module never keeps its own copy."""
        trust = module_instance(self._context, "trust")
        if trust is None:
            return {}
        return dict(trust.tier_ranks())

    def _raise_tier(self, target: str, ceiling: str, actor: str) -> dict[str, Any]:
        """Ask the trust layer for the machine ceiling; it holds the real authority."""
        trust = module_instance(self._context, "trust")
        if trust is None:
            return {"kind": "refused"}
        changed = trust.change(target, ceiling, actor=actor, actor_kind="machine")
        return {
            "kind": str(changed.kind),
            "receipt_id": str(changed.data.get("receipt_id", "")),
        }

    def verdicts(self) -> tuple[Mapping[str, Any], ...]:
        """The durable ledger of verdicts the machine has produced."""
        layout = vault_layout(self._context)
        rules = self._rules
        schema = self._record_schema
        if layout is None or rules is None or schema is None:
            return ()
        return mc.load_verdicts(mc.verdict_folder_for(layout, rules), schema)

    def broken(self) -> tuple[str, ...]:
        """Verdict records that no longer satisfy their contract."""
        layout = vault_layout(self._context)
        rules = self._rules
        schema = self._record_schema
        if layout is None or rules is None or schema is None:
            return ()
        return mc.broken_verdicts(mc.verdict_folder_for(layout, rules), schema)

    def posture(self) -> dict[str, Any]:
        """Say plainly what the reviewer is, what it has done, and what it may still do."""
        rules = self._rules
        records = self.verdicts()
        return {
            "enabled": self._enabled,
            "verdicts": len(records),
            "ceiling": rules.ceiling if rules is not None else "",
            "budget": self.budget(),
            "human_only": list(rules.human_only) if rules is not None else [],
            "broken": len(self.broken()),
        }

    def diagnostics(self) -> tuple[DiagnosticCheck, ...]:
        """Report the reviewer's posture and any unreadable verdict record."""
        checks: list[DiagnosticCheck] = []
        posture = self.posture()
        if self._rules is None:
            checks.append(
                DiagnosticCheck(
                    name="machine-contract",
                    message="the machine-review contract is unreadable",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Restore contracts/machine.json and re-pin the bundle.",
                    module=self.name,
                )
            )
        state = "on" if posture["enabled"] else "off"
        checks.append(
            DiagnosticCheck(
                name="machine-posture",
                message=(
                    f"the machine reviewer is {state}; ceiling {posture['ceiling'] or 'none'}, "
                    f"{posture['verdicts']} verdict(s) recorded"
                ),
                severity=DiagnosticSeverity.INFO,
                hint="A machine verdict is provenance; Gold still needs a human attestation.",
                module=self.name,
            )
        )
        broken = self.broken()
        if broken:
            checks.append(
                DiagnosticCheck(
                    name="machine-records",
                    message=f"{len(broken)} machine verdict record(s) break their contract",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Report it: the verdict ledger is part of the contract bundle.",
                    module=self.name,
                )
            )
        return tuple(checks)

    def health(self) -> dict[str, Any]:
        """Extend the lifecycle block with what an operator needs about the reviewer."""
        return dict(self.posture())

    def register_cli(self, surface: CliSurface) -> None:
        """Publish kdx machine."""
        surface.add_command(
            CliCommand(
                name="machine",
                outcome_codes=OUTCOME_CODES,
                help="Machine review: typed verdicts from a decision model, capped at Silver.",
                module_name=self.name,
                subcommands=(
                    CliCommand(
                        name="review",
                        help="Carry a decision model's verdict through the spine.",
                        module_name=self.name,
                        handler=_machine_review_command,
                        args=_review_args(),
                    ),
                    CliCommand(
                        name="verdicts",
                        help="Read the durable verdict ledger.",
                        module_name=self.name,
                        handler=_machine_verdicts_command,
                        args=_json_args(),
                    ),
                    CliCommand(
                        name="posture",
                        help="Report what the reviewer is and what it may still do.",
                        module_name=self.name,
                        handler=_machine_posture_command,
                        args=_json_args(),
                    ),
                ),
            )
        )


def _above(tier: str, ceiling: str, ranks: Mapping[str, int]) -> bool:
    """Whether a tier ranks strictly higher than the machine ceiling."""
    return ranks.get(tier, -1) > ranks.get(ceiling, 0)


def _at_or_above(tier: str, ceiling: str, ranks: Mapping[str, int]) -> bool:
    """Whether a note already sits at or above the machine ceiling, by the contract's ranks.

    The ladder is the trust contract's, not a copy kept here: an unknown tier or ceiling is not
    at or above, and the trust layer then refuses the change it was asked to make.
    """
    if tier not in ranks or ceiling not in ranks:
        return False
    return int(ranks[tier]) >= int(ranks[ceiling])


def _aggregate(kinds: Sequence[str]) -> str:
    """One verdict for a whole submission, honest about the worst thing that happened."""
    if not kinds:
        return "refused"
    for kind in ("refused", "stale", "disagreed", "held", "replay"):
        if kind in kinds:
            return kind
    return "applied" if "applied" in kinds else "rejected"


def _read_payload(source: str) -> Any:
    """Read the verdict payload the host wrote, or nothing when it cannot be read."""
    try:
        return json_loads(Path(source).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _items_of(payload: Any) -> list[dict[str, Any]]:
    """One verdict, or the bounded list the host submitted."""
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        nested = payload.get("verdicts")
        if isinstance(nested, list):
            return [item for item in nested if isinstance(item, dict)]
        return [payload]
    return []


def _stamps() -> dict[str, str]:
    """Every durable record carries the kit, schema, protocol, and policy versions."""
    from kdx_wiki.version import stamps

    return dict(stamps())


def _machine(request: CliRequest) -> Any:
    """Return the machine reviewer through the registry, or None."""
    return module_instance(request.context, "machinereview")


def _band_for(kind: str, codes: Sequence[str]) -> int:
    """The published band: a named code can raise it above the kind's default."""
    raised = [BAND_BY_CODE[code] for code in codes if code in BAND_BY_CODE]
    if raised:
        return max(raised)
    return KIND_BANDS.get(kind, int(ExitBand.DONE))


def _outcome(request: CliRequest, result: MachineResult, band: int | None = None) -> int:
    """Render one machine-review outcome in the shared envelope."""
    registry = reason_registry(request.context)
    details = tuple(detail_or_plain(registry, code) for code in result.codes)
    return emit(
        Outcome(
            verdict=result.kind,
            band=_band_for(result.kind, result.codes) if band is None else band,
            details=details,
            data=dict(result.data),
        ),
        as_json=bool(request.flag("as_json")),
    )


def _missing(request: CliRequest) -> int:
    """Answer when the module is not loaded."""
    return emit(
        Outcome(verdict="unregistered", band=int(ExitBand.ENVIRONMENT)),
        as_json=bool(request.flag("as_json")),
    )


def _machine_review_command(request: CliRequest) -> int:
    """Carry a decision model's verdict through the spine."""
    module = _machine(request)
    if module is None:
        return _missing(request)
    result = module.review(str(request.option("verdict_file", DEFAULT_VERDICT_FILE)))
    return _outcome(request, result)


def _machine_verdicts_command(request: CliRequest) -> int:
    """Read the durable verdict ledger."""
    module = _machine(request)
    if module is None:
        return _missing(request)
    records = [dict(item) for item in module.verdicts()]
    kind = "listed" if records else "empty"
    codes = ("MACHINE_APPLIED",) if records else ("MACHINE_DISABLED",)
    return _outcome(
        request,
        MachineResult(kind, codes, data={"verdicts": records, "total": len(records)}),
    )


def _machine_posture_command(request: CliRequest) -> int:
    """Report the reviewer's posture: enabled, ceiling, budget, and what it has done."""
    module = _machine(request)
    if module is None:
        return _missing(request)
    posture = module.posture()
    codes = ("MACHINE_DISABLED",) if not posture["enabled"] else ("MACHINE_APPLIED",)
    return _outcome(
        request,
        MachineResult("posture", codes, data=posture),
        band=int(ExitBand.DONE),
    )


def _json_args() -> tuple[CliArgument, ...]:
    """The machine-readable flag every kdx-wiki command answers with."""
    return (
        CliArgument(
            ("--json",),
            dest="as_json",
            action="store_true",
            help="Emit the machine-readable envelope.",
        ),
    )


def _review_args() -> tuple[CliArgument, ...]:
    """The verdict payload a host hands to the reviewer."""
    return (
        *_json_args(),
        CliArgument(
            ("--from",),
            dest="verdict_file",
            metavar="FILE",
            help="a verdict payload, or a bounded list of them",
            type="path",
            default=DEFAULT_VERDICT_FILE,
        ),
    )


MODULE = MachinereviewModule()
