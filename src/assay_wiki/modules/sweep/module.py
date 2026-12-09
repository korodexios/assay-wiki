"""sweep: the model-free completion sweep.

The sweep finishes what a human already authorized and reports the rest honestly. It
performs no model call and no memory call, and asserts that with the run ledger: a
nonzero count is a determinism violation, not a warning.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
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
from assay_wiki.domain.reasons import Outcome
from assay_wiki.domain.run import CallLedger
from assay_wiki.domain.services import bundle_report, module_instance, reason_registry
from assay_wiki.domain.sweep import (
    KIND_ACTION,
    KIND_APPLIED,
    KIND_BLOCKED,
    KIND_NOTHING,
    KIND_REFUSED,
    KIND_REPLAYED,
    SweepPlan,
    plan,
)
from assay_wiki.presentation import detail_or_plain, emit, json_arg

ZERO_CALLS = "SWEEP_ZERO_CALLS"

BAND_FOR_KIND = {
    KIND_APPLIED: int(ExitBand.DONE),
    KIND_REPLAYED: int(ExitBand.DONE),
    KIND_ACTION: int(ExitBand.QUEUED),
    KIND_NOTHING: int(ExitBand.NO_WORK),
    KIND_BLOCKED: int(ExitBand.BLOCKED),
    KIND_REFUSED: int(ExitBand.VALIDATION_FAILED),
}


class SweepResult:
    """What one sweep pass did, and what it refused to do."""

    def __init__(
        self,
        kind: str,
        codes: Sequence[str],
        *,
        applied: Sequence[str] = (),
        replayed: Sequence[str] = (),
        action_required: int = 0,
        stale: int = 0,
        interrupted: Sequence[str] = (),
        deferred: int = 0,
        model_calls: int = 0,
        memory_calls: int = 0,
        problems: Sequence[str] = (),
    ) -> None:
        """Record the sweep outcome."""
        self.kind = kind
        self.codes = tuple(codes)
        self.applied = list(applied)
        self.replayed = list(replayed)
        self.action_required = action_required
        self.stale = stale
        self.interrupted = list(interrupted)
        self.deferred = deferred
        self.model_calls = model_calls
        self.memory_calls = memory_calls
        self.problems = list(problems)

    def as_dict(self) -> dict[str, Any]:
        """Return the command-facing report."""
        return {
            "kind": self.kind,
            "applied": self.applied,
            "replayed": self.replayed,
            "action_required": self.action_required,
            "stale": self.stale,
            "interrupted": self.interrupted,
            "deferred": self.deferred,
            "model_calls": self.model_calls,
            "memory_calls": self.memory_calls,
            "problems": self.problems,
        }


class SweepModule(Module):
    """The completion sweep: apply what is authorized, report what is owed."""

    name = "sweep"
    description = (
        "Model-free completion sweep: finish "
        + "authorized decisions, report held cases as action required."
    )
    version = "0.2.5"

    def __init__(self) -> None:
        super().__init__()
        self._context: CoreContext | None = None

    def init(self, context: CoreContext) -> None:
        """Bind the context."""
        self._context = context

    def config_schema(self) -> ConfigSchema:
        """The sweep is a rule over durable records: it takes no configuration."""
        return ConfigSchema(module=self.name, fields=())

    def decision_cap(self) -> int:
        """Return how many decisions one pass may apply."""
        policy = module_instance(self._context, "policy")
        if policy is None:
            return 10**6
        return max(0, int(policy.view().limits.get("max_decisions_per_pass", 10**6)))

    def plan(self) -> SweepPlan:
        """Return what the durable records authorize right now."""
        review = module_instance(self._context, "review")
        if review is None:
            return SweepPlan((), (), 0, 0, ())
        cases = tuple(case.as_record() for case in review.cases())
        decisions = tuple(item.as_record() for item in review.decisions())
        return plan(decisions, cases)

    def sweep(self) -> SweepResult:
        """Run one model-free completion pass."""
        ledger = CallLedger()
        ledger.note_scan()
        report = bundle_report(self._context)
        if report is None or not report.ok:
            return SweepResult(
                KIND_BLOCKED,
                ("BLOCKED_CONTRACT_DRIFT", ZERO_CALLS),
                model_calls=ledger.model_calls,
                memory_calls=ledger.memory_calls,
            )
        txn = module_instance(self._context, "txn")
        if txn is None:
            return SweepResult(KIND_BLOCKED, ("BLOCKED_LEDGER_MISSING", ZERO_CALLS))
        stuck = txn.interrupted()
        if stuck:
            return SweepResult(
                KIND_BLOCKED,
                ("BLOCKED_TRANSACTION", ZERO_CALLS),
                interrupted=[item.transaction_id for item in stuck],
                model_calls=ledger.model_calls,
                memory_calls=ledger.memory_calls,
            )
        scheduled = self.plan()
        cap = self.decision_cap()
        # The cap bounds new work only; replays of applied decisions are free.
        owed = list(scheduled.pending)
        deferred = max(0, len(owed) - cap)
        targets = owed[:cap] + [item for item in scheduled.to_apply if item not in owed]
        applied: list[str] = []
        replayed: list[str] = []
        stale = scheduled.stale
        problems: list[str] = []
        refusal_codes: list[str] = []
        for subject in targets:
            decision_id = subject.split(":", 1)[1]
            result = txn.apply_decision(decision_id)
            if result.kind == "applied":
                applied.append(subject)
            elif result.kind == "replay":
                replayed.append(subject)
            elif result.kind == "stale":
                stale += 1
            elif result.kind == "blocked":
                if applied:
                    projections = module_instance(self._context, "projections")
                    if projections is not None:
                        projections.rebuild()
                return SweepResult(
                    KIND_BLOCKED,
                    tuple(result.codes) or ("BLOCKED_TRANSACTION", ZERO_CALLS),
                    applied=applied,
                    replayed=replayed,
                    interrupted=[item.transaction_id for item in txn.interrupted()],
                    model_calls=ledger.model_calls,
                    memory_calls=ledger.memory_calls,
                )
            else:
                # A decision whose apply path is missing (its owning module is off,
                # or its case kind has no file plan) is owed to a human, not a fatal
                # error: the sweep never breaks on one stuck record.
                problems.append(decision_id)
                refusal_codes.extend(str(code) for code in result.codes)
        ledger.assert_deterministic()
        if applied:
            projections = module_instance(self._context, "projections")
            if projections is not None:
                projections.rebuild()
        codes: list[str] = []
        kind = KIND_NOTHING
        if applied:
            kind = KIND_APPLIED
            codes.append("SWEEP_APPLIED")
        elif replayed:
            kind = KIND_REPLAYED
            codes.append("SWEEP_REPLAYED")
        elif scheduled.action_required or problems:
            kind = KIND_ACTION
            codes.append("SWEEP_ACTION_REQUIRED")
        if stale or problems:
            codes.append("SWEEP_STALE")
        if deferred:
            codes.append("POLICY_SCOPE_EXCEEDED")
        if (
            not applied
            and not replayed
            and not scheduled.action_required
            and not deferred
            and not problems
        ):
            codes.append("SWEEP_NOTHING")
        codes.extend(code for code in dict.fromkeys(refusal_codes) if code not in codes)
        codes.append(ZERO_CALLS)
        return SweepResult(
            kind,
            tuple(codes),
            applied=applied,
            replayed=replayed,
            action_required=scheduled.action_required + len(problems),
            stale=stale,
            deferred=deferred,
            problems=problems,
            model_calls=ledger.model_calls,
            memory_calls=ledger.memory_calls,
        )

    def diagnostics(self) -> tuple[DiagnosticCheck, ...]:
        """Report what the sweep would do, without doing it."""
        scheduled = self.plan()
        checks: list[DiagnosticCheck] = []
        if scheduled.action_required:
            checks.append(
                DiagnosticCheck(
                    name="sweep-backlog",
                    message=(
                        f"{scheduled.action_required} case(s) await a human decision; "
                        "the sweep will not decide them"
                    ),
                    severity=DiagnosticSeverity.WARNING,
                    hint="Work the queue with kdx review list.",
                    module=self.name,
                )
            )
        if scheduled.stale:
            checks.append(
                DiagnosticCheck(
                    name="sweep-stale",
                    message=(
                        f"{scheduled.stale} case(s) are stale: their decisions name an old revision"
                    ),
                    severity=DiagnosticSeverity.WARNING,
                    hint="Show the case and decide on the current revision.",
                    module=self.name,
                )
            )
        if scheduled.orphaned:
            checks.append(
                DiagnosticCheck(
                    name="sweep-orphaned",
                    message="decisions without a readable case: " + ", ".join(scheduled.orphaned),
                    severity=DiagnosticSeverity.ERROR,
                    hint="Run kdx review list; a missing case record is a durable-record failure.",
                    module=self.name,
                )
            )
        checks.append(
            DiagnosticCheck(
                name="sweep",
                message=(
                    f"{len(scheduled.to_apply)} authorized decision(s), "
                    f"{scheduled.action_required} awaiting a human, zero model calls"
                ),
                severity=DiagnosticSeverity.INFO,
                module=self.name,
            )
        )
        return tuple(checks)

    def health(self) -> dict[str, Any]:
        """Report the sweep posture for the control plane."""
        scheduled = self.plan()
        return {
            "authorized": list(scheduled.to_apply),
            "pass_cap": self.decision_cap(),
            "action_required": scheduled.action_required,
            "stale": scheduled.stale,
            "orphaned": list(scheduled.orphaned),
            "model_calls": 0,
            "memory_calls": 0,
        }

    def register_cli(self, surface: CliSurface) -> None:
        """Add the sweep command."""
        surface.add_command(
            CliCommand(
                name="sweep",
                outcome_codes=OUTCOME_CODES,
                help="Finish authorized decisions and report what still awaits a human.",
                module_name=self.name,
                handler=_sweep_command,
                args=json_arg(),
            )
        )


def _sweep_command(request: CliRequest) -> int:
    """Run one completion sweep."""
    from assay_wiki.domain.services import module_instance as locate

    module = locate(request.context, "sweep")
    if module is None:
        return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})
    result = module.sweep()
    data = result.as_dict()
    data["codes"] = list(result.codes)
    return _outcome(request, result.kind, BAND_FOR_KIND[result.kind], result.codes, data)


def _outcome(
    request: CliRequest,
    verdict: str,
    band: int,
    codes: Sequence[str],
    data: Mapping[str, Any],
) -> int:
    """Render one sweep outcome."""
    registry = reason_registry(request.context)
    details = tuple(detail_or_plain(registry, code) for code in codes)
    return emit(
        Outcome(verdict=verdict, band=band, details=details, data=dict(data)),
        as_json=bool(request.flag("as_json")),
    )


MODULE = SweepModule()
