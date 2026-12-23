"""triage: a backlog is cleared in bounded, plan-id-confirmed batches — never one case at a time.

Clusters, risk, and what must stay individual are all declared in the pinned triage contract.
A batch apply decides each case on the exact revision the human saw and applies it through the
ordinary transaction spine, so every item still carries its own decision and its own receipt.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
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
from assay_wiki.contract.validate import load_schema
from assay_wiki.domain import triage as tri
from assay_wiki.domain.actors import acting_user
from assay_wiki.domain.cases import actions_for, replaced_ids
from assay_wiki.domain.reasons import Outcome
from assay_wiki.domain.services import (
    contract_dir_of,
    module_instance,
    reason_registry,
    vault_layout,
)
from assay_wiki.domain.tags import note_tags
from assay_wiki.errors import RECORD_ERRORS
from assay_wiki.presentation import detail_or_plain, emit

DEFAULT_ACTOR: str = ""
DEFAULT_LIMIT: int = 0

EMITTED_CODES: tuple[str, ...] = tri.EMITTED_CODES

PLAN_CODES: Mapping[str, int] = {
    "planned": 0,
    "empty": 10,
    "refused": int(ExitBand.VALIDATION_FAILED),
}
APPLY_CODES: Mapping[str, int] = {
    "applied": 0,
    "partial": int(ExitBand.QUEUED),
    "nothing": 10,
    "refused": int(ExitBand.VALIDATION_FAILED),
    "stale": int(ExitBand.STALE),
}
QUEUE_CODES: Mapping[str, int] = {
    "queued": int(ExitBand.QUEUED),
    "empty": 10,
    "refused": int(ExitBand.VALIDATION_FAILED),
}
BATCH_CODES: Mapping[str, int] = {
    "listed": 0,
    "empty": 10,
}


@dataclass(frozen=True, slots=True)
class TriagePlan:
    """A zero-write view of the backlog, plus the batch a human may clear in one consent."""

    kind: str
    codes: tuple[str, ...]
    plan_id: str = ""
    clusters: tuple[Mapping[str, Any], ...] = ()
    exceptions: tuple[Mapping[str, Any], ...] = ()
    items: tuple[Mapping[str, Any], ...] = ()
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class BatchResult:
    """One applied batch: what landed, what moved, and the record that proves it."""

    kind: str
    codes: tuple[str, ...]
    batch_id: str = ""
    plan_id: str = ""
    items: tuple[Mapping[str, Any], ...] = ()
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class TriageQueue:
    """The bounded queue of cases that must be read individually."""

    kind: str
    codes: tuple[str, ...]
    exceptions: tuple[Mapping[str, Any], ...] = ()
    data: dict[str, Any] = field(default_factory=dict)


def _triage(request: CliRequest) -> Any:
    """Return the triage module through the registry, or None."""
    return module_instance(request.context, "triage")


def _outcome(
    request: CliRequest, verdict: str, band: int, codes: Sequence[str], data: Mapping[str, Any]
) -> int:
    """Render one triage outcome in the shared envelope."""
    registry = reason_registry(request.context)
    details = tuple(detail_or_plain(registry, code) for code in codes)
    return emit(
        Outcome(verdict=verdict, band=band, details=details, data=dict(data)),
        as_json=bool(request.flag("as_json")),
    )


def _missing(request: CliRequest) -> int:
    """Answer when the module is not loaded."""
    return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})


def _triage_plan_command(request: CliRequest) -> int:
    """Cluster and rank the open cases, and name the batch plan id."""
    module = _triage(request)
    if module is None:
        return _missing(request)
    plan = module.plan(
        cluster=str(request.option("cluster", "")),
        lane=str(request.option("lane", "")),
        kind=str(request.option("kind", "")),
        limit=int(request.option("limit", DEFAULT_LIMIT) or 0),
    )
    return _outcome(request, plan.kind, PLAN_CODES[plan.kind], plan.codes, plan.data)


def _triage_apply_command(request: CliRequest) -> int:
    """Decide and apply every case in the batch a plan named."""
    module = _triage(request)
    if module is None:
        return _missing(request)
    result = module.apply(
        str(request.option("plan_id", "")),
        action=str(request.option("action", "")),
        actor=acting_user(request, DEFAULT_ACTOR),
        note=str(request.option("note", "")),
    )
    return _outcome(request, result.kind, APPLY_CODES[result.kind], result.codes, result.data)


def _triage_queue_command(request: CliRequest) -> int:
    """Read the bounded queue of cases that must be handled one at a time."""
    module = _triage(request)
    if module is None:
        return _missing(request)
    queue = module.queue()
    return _outcome(request, queue.kind, QUEUE_CODES[queue.kind], queue.codes, queue.data)


def _triage_batches_command(request: CliRequest) -> int:
    """Read the durable batch ledger."""
    module = _triage(request)
    if module is None:
        return _missing(request)
    records = module.batches()
    kind = "listed" if records else "empty"
    codes = ("TRIAGE_APPLIED",) if records else ("TRIAGE_NO_CASES",)
    return _outcome(
        request,
        kind,
        BATCH_CODES[kind],
        codes,
        {
            "batches": [
                {
                    "batch_id": str(item.get("batch_id", "")),
                    "plan_id": str(item.get("plan_id", "")),
                    "action": str(item.get("action", "")),
                    "items": len(list(item.get("items", []))),
                }
                for item in records
            ]
        },
    )


def _plan_args() -> tuple[CliArgument, ...]:
    """The arguments of kdx triage plan."""
    return (
        CliArgument(
            flags=("--cluster",),
            dest="cluster",
            metavar="ID",
            help="Restrict the batch to one cluster id.",
        ),
        CliArgument(
            flags=("--lane",),
            dest="lane",
            metavar="LANE",
            help="Restrict the batch to one review lane.",
        ),
        CliArgument(
            flags=("--kind",),
            dest="kind",
            metavar="TYPE",
            help="Restrict the batch to one case type.",
        ),
        CliArgument(
            flags=("--limit",),
            dest="limit",
            metavar="N",
            help="Take at most this many cases, never beyond the published bound.",
            type="int",
            default=0,
        ),
        CliArgument(flags=("--json",), dest="as_json", action="store_true", help="Machine form."),
    )


def _apply_args() -> tuple[CliArgument, ...]:
    """The arguments of kdx triage apply."""
    return (
        CliArgument(
            ("plan_id",),
            dest="plan_id",
            metavar="PLAN_ID",
            help="The exact plan id from a triage plan.",
            nargs="?",
            default="",
        ),
        CliArgument(
            flags=("--action",),
            dest="action",
            metavar="ACTION",
            help="The decision to take on every case in the batch.",
            required=True,
        ),
        CliArgument(
            flags=("--actor",),
            dest="actor",
            metavar="NAME",
            help="Who cleared the batch; recorded, never inferred.",
        ),
        CliArgument(
            flags=("--note",),
            dest="note",
            metavar="TEXT",
            help="One note carried into every decision in the batch.",
        ),
        CliArgument(flags=("--json",), dest="as_json", action="store_true", help="Machine form."),
    )


def _queue_args() -> tuple[CliArgument, ...]:
    """The arguments of kdx triage queue."""
    return (
        CliArgument(flags=("--json",), dest="as_json", action="store_true", help="Machine form."),
    )


class TriageModule(Module):
    """Cluster, rank, and clear the review backlog in bounded plan-id-confirmed batches."""

    name = "triage"
    description = (
        "Cluster and rank the review backlog, hold "
        + "exceptions individually, and clear batches behind a plan id."
    )
    version = "0.8.1"

    def __init__(self) -> None:
        super().__init__()
        self._context: CoreContext | None = None
        self._rules: tri.TriageRules | None = None
        self._schema: Mapping[str, Any] | None = None
        self._actions: Mapping[str, Any] | None = None
        self._human_fields: Mapping[str, Any] | None = None

    def init(self, context: CoreContext) -> None:
        self._context = context
        self._rules = None
        self._schema = None
        self._actions = None
        self._human_fields = None
        contract_dir = contract_dir_of(context)
        if contract_dir is not None:
            self._rules = tri.triage_rules(contract_dir)
            self._schema = load_schema(contract_dir, "schemas/" + tri.BATCH_SCHEMA)
            self._actions = tri.load_contract(contract_dir, tri.REVIEW_ACTIONS)
            self._human_fields = tri.load_contract(contract_dir, tri.HUMAN_FIELDS)

    def on_config_reload(self, config: ScopedConfig) -> None:
        self.init(self.require_context())

    def config_schema(self) -> ConfigSchema:
        """The batch envelope is the pinned contract; configuration cannot widen it."""
        return ConfigSchema(module=self.name, fields=())

    def rules(self) -> tri.TriageRules | None:
        return self._rules

    def set_rules(self, rules: tri.TriageRules | None) -> None:
        """Replace the working rules: the only way to change them is the pinned contract."""
        self._rules = rules

    def schema(self) -> Mapping[str, Any] | None:
        return self._schema

    def _review(self) -> Any:
        return module_instance(self._context, "review")

    def _open_cases(self) -> tuple[Any, ...]:
        review = self._review()
        if review is None:
            return ()
        cases = review.cases()
        gone = replaced_ids(cases)  # a replaced stale case is history (spec 0048 C-8)
        return tuple(
            case for case in cases if case.state in ("open", "stale") and case.case_id not in gone
        )

    def _target_flags(self, target: str) -> tuple[bool, bool]:
        """Say whether a target is attested knowledge or protected from automatic revision."""
        layout = vault_layout(self._context)
        if layout is None:
            return False, False
        attested = False
        path = layout.root / target
        if target.startswith("wiki/") and path.is_file():
            trust = module_instance(self._context, "trust")
            if trust is not None:
                attested = str(trust.tier_of(target)) in ("silver", "gold")
        protected = False
        access = module_instance(self._context, "access")
        if access is not None:
            try:
                tags = note_tags(path.read_text(encoding="utf-8")) if path.is_file() else ()
                decision = access.evaluate("apply", target, tags=tags, actor="human")
                protected = bool(decision.protections) or not decision.allowed
            except RECORD_ERRORS:
                protected = False
        return attested, protected

    def _view(self, case: Any, rules: tri.TriageRules) -> dict[str, Any]:
        """One case as triage sees it: keys, risk, and why it may not be batched."""
        attested, protected = self._target_flags(case.target)
        return {
            "case_id": case.case_id,
            "kind": case.kind,
            "lane": tri.lane_of(self._human_fields, case.kind),
            "folder": tri.folder_of(case.target, rules.folder_depth),
            "target": case.target,
            "reason_code": case.reason_code,
            "state": case.state,
            "revision": int(case.revision),
            "etag": case.etag,
            "deferrals": len(case.deferrals),
            "evidence": len(case.evidence),
            "attested": attested,
            "protected": protected,
            "risk": tri.risk_score(
                case.kind, len(case.deferrals), len(case.evidence), attested, protected, rules
            ),
            "exception": tri.is_exception(case.kind, len(case.deferrals), len(case.evidence), rules)
            or ("stale" if case.state == "stale" else ""),
        }

    def plan(
        self,
        *,
        cluster: str = "",
        lane: str = "",
        kind: str = "",
        limit: int = DEFAULT_LIMIT,
    ) -> TriagePlan:
        """Cluster and rank the open cases, and name the batch a human may clear at once."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None:
            return TriagePlan("refused", ("CONTRACT_MISSING",), data={})
        if limit < 0:
            return TriagePlan("refused", ("POLICY_SCOPE_INVALID",), data={"limit": limit})
        cases = self._open_cases()
        if not cases:
            return TriagePlan(
                "empty", ("TRIAGE_NO_CASES",), data={"clusters": [], "exceptions": []}
            )
        views = [self._view(case, rules) for case in cases]
        exceptions = [item for item in views if item["exception"]]
        batchable = [item for item in views if not item["exception"] and item["state"] == "open"]
        if lane:
            batchable = [item for item in batchable if item["lane"] == lane]
        if kind:
            batchable = [item for item in batchable if item["kind"] == kind]
        groups: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
        for item in batchable:
            groups.setdefault(
                (str(item["kind"]), str(item["lane"]), str(item["folder"])), []
            ).append(item)
        clusters: list[dict[str, Any]] = []
        for key, members in groups.items():
            ordered = sorted(members, key=lambda item: (-int(item["risk"]), str(item["case_id"])))
            clusters.append(
                {
                    "cluster_id": tri.cluster_id(
                        key[0], key[1], key[2], [str(m["case_id"]) for m in ordered]
                    ),
                    "kind": key[0],
                    "lane": key[1],
                    "folder": key[2],
                    "size": len(ordered),
                    "risk": max(int(item["risk"]) for item in ordered),
                    "representative": str(ordered[0]["case_id"]),
                    "members": ordered,
                }
            )
        clusters.sort(key=lambda item: (-int(item["risk"]), str(item["cluster_id"])))
        if cluster:
            clusters = [item for item in clusters if item["cluster_id"] == cluster]
        queued = exceptions[: rules.queue_bound] if rules.queue_bound > 0 else exceptions
        rows = _exception_rows(queued)
        if not clusters:
            return TriagePlan(
                "empty",
                ("TRIAGE_CLUSTER_EMPTY",),
                clusters=(),
                exceptions=tuple(rows),
                data={"clusters": [], "exceptions": rows},
            )
        bound = rules.batch_bound
        if limit > 0:
            bound = min(bound, limit) if bound > 0 else limit
        available = [item for cluster_row in clusters for item in list(cluster_row["members"])]
        taken = available[:bound] if bound > 0 else available
        truncated = len(available) > len(taken)
        selected = {str(item["case_id"]) for item in taken}
        for row in clusters:
            row["members"] = [item for item in row["members"] if str(item["case_id"]) in selected]
            row["planned"] = len(row["members"])
        plan_id = tri.plan_id_for(taken)
        codes = ["TRIAGE_PLANNED"]
        if truncated:
            codes.append("TRIAGE_BATCH_TOO_LARGE")
        if exceptions:
            codes.append("TRIAGE_EXCEPTION_QUEUED")
        tri.save_plan(
            layout.root,
            rules,
            {
                "plan_id": plan_id,
                "items": [
                    {
                        "case_id": str(item["case_id"]),
                        "kind": str(item["kind"]),
                        "target": str(item["target"]),
                        "revision": int(item["revision"]),
                        "etag": str(item["etag"]),
                    }
                    for item in taken
                ],
                "clusters": [
                    {key: value for key, value in row.items() if key != "members"}
                    for row in clusters
                ],
            },
        )
        return TriagePlan(
            "planned",
            tuple(dict.fromkeys(codes)),
            plan_id=plan_id,
            clusters=tuple(
                {key: value for key, value in row.items() if key != "members"} for row in clusters
            ),
            exceptions=tuple(rows),
            items=tuple(taken),
            data={
                "plan_id": plan_id,
                "clusters": [
                    {key: value for key, value in row.items() if key != "members"}
                    for row in clusters
                ],
                "items": taken,
                "exceptions": rows,
                "truncated": truncated,
                "open": len(cases),
            },
        )

    def apply(
        self, plan_id: str, *, action: str, actor: str = DEFAULT_ACTOR, note: str = ""
    ) -> BatchResult:
        """Decide and apply every case a plan named, on the exact revision it captured."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None:
            return BatchResult("refused", ("CONTRACT_MISSING",), data={})
        if not plan_id or not action:
            return BatchResult(
                "refused",
                ("TRIAGE_PLAN_REQUIRED",) if not plan_id else ("TRIAGE_ACTION_NOT_ALLOWED",),
                data={"plan_id": plan_id},
            )
        plan = tri.load_plan(layout.root, rules, plan_id)
        if plan is None:
            return BatchResult(
                "refused",
                ("TRIAGE_PLAN_UNKNOWN",),
                data={"plan_id": plan_id, "reason": "no triage plan carries this plan id"},
            )
        records = tri.load_batches(tri.batch_folder_for(layout.root, rules), self._schema)
        done = tri.record_for_plan(records, plan_id)
        if done is not None:
            return BatchResult(
                "nothing",
                ("TRIAGE_NOTHING_NEW",),
                batch_id=str(done.get("batch_id", "")),
                plan_id=plan_id,
                items=tuple(dict(item) for item in done.get("items", [])),
                data={"plan_id": plan_id, "batch_id": str(done.get("batch_id", ""))},
            )
        review = self._review()
        txn = module_instance(self._context, "txn")
        if review is None or txn is None:
            return BatchResult("refused", ("CONTRACT_MISSING",), data={"plan_id": plan_id})
        wanted = [dict(item) for item in plan.get("items", [])]
        if wanted and tri.plan_id_for(wanted) != plan_id:
            return BatchResult(
                "refused",
                ("TRIAGE_PLAN_UNKNOWN",),
                data={"plan_id": plan_id, "reason": "the plan file does not match its plan id"},
            )
        if not wanted:
            return BatchResult("refused", ("TRIAGE_CLUSTER_EMPTY",), data={"plan_id": plan_id})
        if self._actions is not None:
            for item in wanted:
                allowed = actions_for(self._actions, str(item["kind"]))
                if action not in allowed:
                    return BatchResult(
                        "refused",
                        ("TRIAGE_ACTION_NOT_ALLOWED",),
                        plan_id=plan_id,
                        data={
                            "plan_id": plan_id,
                            "kind": str(item["kind"]),
                            "allowed": list(allowed),
                        },
                    )
        live: list[dict[str, Any]] = []
        moved: list[dict[str, Any]] = []
        for item in wanted:
            case = review.case(str(item["case_id"]))
            if (
                case is not None
                and case.state == "open"
                and int(case.revision) == int(item["revision"])
                and case.etag == str(item["etag"])
            ):
                live.append(item)
            else:
                moved.append(item)
        if not live:
            return BatchResult(
                "stale",
                ("TRIAGE_PLAN_STALE",),
                plan_id=plan_id,
                data={"plan_id": plan_id, "moved": [str(item["case_id"]) for item in moved]},
            )
        results: list[dict[str, Any]] = []
        codes: list[str] = []
        for item in moved:
            held = review.case(str(item["case_id"]))
            if held is not None and held.state == "open":
                review.force_state(str(item["case_id"]), "stale")
            results.append(
                {
                    "case_id": str(item["case_id"]),
                    "outcome": tri.OUTCOME_STALE,
                    "revision": int(item["revision"]),
                    "etag": str(item["etag"]),
                    "code": "TRIAGE_PLAN_STALE",
                }
            )
            codes.append("TRIAGE_ITEM_STALE")
        for item in live:
            case_id = str(item["case_id"])
            decision = review.decide(
                case_id,
                action=action,
                revision=int(item["revision"]),
                etag=str(item["etag"]),
                actor=actor,
                note=note,
            )
            entry: dict[str, Any] = {
                "case_id": case_id,
                "outcome": tri.OUTCOME_REFUSED,
                "revision": int(item["revision"]),
                "etag": str(item["etag"]),
            }
            if decision.decision is not None:
                entry["decision_id"] = decision.decision.decision_id
            if decision.kind == "replay":
                entry["outcome"] = tri.OUTCOME_REPLAY
                entry["code"] = "TRIAGE_REPLAYED"
                codes.append("TRIAGE_REPLAYED")
                if decision.decision is not None:
                    txn.apply_decision(decision.decision.decision_id)
            elif decision.kind == "stale":
                entry["outcome"] = tri.OUTCOME_STALE
                entry["code"] = "TRIAGE_ITEM_STALE"
                codes.append("TRIAGE_ITEM_STALE")
            elif decision.kind != "recorded" or decision.decision is None:
                entry["code"] = "TRIAGE_ITEM_REFUSED"
                codes.append("TRIAGE_ITEM_REFUSED")
            else:
                applied = txn.apply_decision(decision.decision.decision_id)
                if applied.kind in ("applied", "replay"):
                    entry["outcome"] = (
                        tri.OUTCOME_APPLIED if applied.kind == "applied" else tri.OUTCOME_REPLAY
                    )
                    if applied.receipt is not None:
                        entry["receipt_id"] = applied.receipt.receipt_id
                else:
                    entry["code"] = str(
                        applied.codes[0] if applied.codes else "TRIAGE_ITEM_REFUSED"
                    )
                    codes.append("TRIAGE_ITEM_REFUSED")
            results.append(entry)
        record = tri.new_batch(
            batch_id=tri.batch_id_for(plan_id),
            plan_id=plan_id,
            action=action,
            actor=actor or "unknown",
            note=note,
            items=results,
            stamps=_stamps(),
        )
        try:
            tri.save_batch(tri.batch_folder_for(layout.root, rules), record, self._schema)
        except RECORD_ERRORS as error:
            return BatchResult(
                "refused", ("TRIAGE_RECORD_INVALID",), plan_id=plan_id, data={"reason": str(error)}
            )
        landed = [
            item for item in results if item["outcome"] in (tri.OUTCOME_APPLIED, tri.OUTCOME_REPLAY)
        ]
        complete = len(landed) == len(results)
        codes.insert(0, "TRIAGE_APPLIED" if complete else "TRIAGE_PARTIAL")
        return BatchResult(
            "applied" if complete else "partial",
            tuple(dict.fromkeys(codes)),
            batch_id=str(record["batch_id"]),
            plan_id=plan_id,
            items=tuple(results),
            data={
                "plan_id": plan_id,
                "batch_id": str(record["batch_id"]),
                "action": action,
                "items": results,
                "applied": len(landed),
                "stale": len([item for item in results if item["outcome"] == tri.OUTCOME_STALE]),
            },
        )

    def queue(self) -> TriageQueue:
        """The bounded queue of cases that must be read one at a time."""
        rules = self._rules
        if rules is None:
            return TriageQueue("refused", ("CONTRACT_MISSING",), data={})
        views = [self._view(case, rules) for case in self._open_cases()]
        exceptions = [item for item in views if item["exception"]]
        if not exceptions:
            return TriageQueue("empty", ("TRIAGE_NO_CASES",), data={"exceptions": []})
        queued = exceptions[: rules.queue_bound] if rules.queue_bound > 0 else exceptions
        rows = [
            {
                "case_id": item["case_id"],
                "kind": item["kind"],
                "target": item["target"],
                "lane": item["lane"],
                "risk": item["risk"],
                "reason": "TRIAGE_EXCEPTION_QUEUED",
                "why": item["exception"],
            }
            for item in sorted(queued, key=lambda item: (-int(item["risk"]), str(item["case_id"])))
        ]
        return TriageQueue(
            "queued",
            ("TRIAGE_EXCEPTION_QUEUED",),
            exceptions=tuple(rows),
            data={"exceptions": rows, "open": len(views), "held": len(exceptions)},
        )

    def batches(self) -> tuple[Mapping[str, Any], ...]:
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None:
            return ()
        return tri.load_batches(tri.batch_folder_for(layout.root, rules), self._schema)

    def diagnostics(self) -> tuple[DiagnosticCheck, ...]:
        """Report the triage posture honestly."""
        checks: list[DiagnosticCheck] = []
        rules = self._rules
        if rules is None:
            checks.append(
                DiagnosticCheck(
                    name="triage_contract",
                    message="the triage contract is unreadable, so no backlog can be bounded",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Restore contracts/triage.json and re-pin the bundle.",
                    module=self.name,
                )
            )
            return tuple(checks)
        checks.append(
            DiagnosticCheck(
                name="triage_contract",
                message=(
                    "one batch takes at most "
                    + str(rules.batch_bound)
                    + " cases; "
                    + str(len(rules.exception_kinds))
                    + " case types stay individual"
                ),
                severity=DiagnosticSeverity.INFO,
                hint="None.",
                module=self.name,
            )
        )
        layout = vault_layout(self._context)
        if layout is not None:
            broken = tri.broken_batches(tri.batch_folder_for(layout.root, rules), self._schema)
            if broken:
                checks.append(
                    DiagnosticCheck(
                        name="triage_batches",
                        message="batch records break their schema: " + ", ".join(broken[:4]),
                        severity=DiagnosticSeverity.ERROR,
                        hint="Report it: the batch ledger is a contract failure.",
                        module=self.name,
                    )
                )
        queue = self.queue()
        if queue.kind == "queued":
            checks.append(
                DiagnosticCheck(
                    name="triage_exceptions",
                    message=str(len(queue.exceptions)) + " case(s) must be read individually",
                    severity=DiagnosticSeverity.WARNING,
                    hint="Clear them one at a time with kdx decide.",
                    module=self.name,
                )
            )
        return tuple(checks)

    def health(self) -> dict[str, Any]:
        queue = self.queue()
        return {
            "kind": queue.kind,
            "exceptions": len(queue.exceptions),
            "batches": len(self.batches()),
            "rules": bool(self._rules),
        }

    def register_cli(self, surface: CliSurface) -> None:
        """Publish kdx triage."""
        surface.add_command(
            CliCommand(
                name="triage",
                outcome_codes=OUTCOME_CODES,
                help="Cluster, rank, and clear the review backlog in bounded batches.",
                module_name=self.name,
                subcommands=(
                    CliCommand(
                        name="plan",
                        help="Cluster the open cases and name the batch plan id.",
                        module_name=self.name,
                        handler=_triage_plan_command,
                        args=_plan_args(),
                    ),
                    CliCommand(
                        name="apply",
                        help="Decide and apply every case in the batch a plan named.",
                        module_name=self.name,
                        handler=_triage_apply_command,
                        args=_apply_args(),
                    ),
                    CliCommand(
                        name="queue",
                        help="Read the bounded queue of cases that need individual attention.",
                        module_name=self.name,
                        handler=_triage_queue_command,
                        args=_queue_args(),
                    ),
                    CliCommand(
                        name="batches",
                        help="Read the durable batch ledger.",
                        module_name=self.name,
                        handler=_triage_batches_command,
                        args=_queue_args(),
                    ),
                ),
            )
        )


def _exception_rows(items: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """One row per case that must be read individually."""
    return [
        {
            "case_id": str(item["case_id"]),
            "kind": str(item["kind"]),
            "target": str(item["target"]),
            "lane": str(item["lane"]),
            "risk": int(item["risk"]),
            "reason": "TRIAGE_EXCEPTION_QUEUED",
            "why": str(item["exception"]),
        }
        for item in items
    ]


def _stamps() -> dict[str, str]:
    """Every durable record carries the kit, schema, protocol, and policy versions."""
    from assay_wiki.version import stamps

    return dict(stamps())


MODULE = TriageModule()
