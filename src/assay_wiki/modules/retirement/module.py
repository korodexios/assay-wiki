"""retirement: a note stops being current without the ledger losing its subject.

Retirement is a reviewed mutation: it opens an ordinary Review case, and nothing moves until a
human decides it. A retired note becomes a tombstone — its body kept under the published
retention class, its tier and attestation untouched because both are bound to the bytes. Undo is
compensation through the same spine. Hard deletion is a separate, explicitly destructive act,
and undo past it is refused with a reason rather than faked.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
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
from assay_wiki.domain import knowledge as kn
from assay_wiki.domain import retirement as rt
from assay_wiki.domain.actors import acting_user
from assay_wiki.domain.cases import CaseBase, Evidence
from assay_wiki.domain.ids import NEVER_THERE
from assay_wiki.domain.projections import resolve_link, stem_index
from assay_wiki.domain.reasons import Outcome
from assay_wiki.domain.services import (
    bundle_report,
    contract_dir_of,
    module_instance,
    reason_registry,
    vault_layout,
)
from assay_wiki.errors import RECORD_ERRORS
from assay_wiki.presentation import detail_or_plain, emit

DEFAULT_ACTOR: str = ""
NO_REASON: str = ""

EMITTED_CODES: tuple[str, ...] = rt.EMITTED_CODES

RETIRE_CODES: Mapping[str, int] = {
    "queued": int(ExitBand.QUEUED),
    "held": int(ExitBand.QUEUED),
    "refused": int(ExitBand.VALIDATION_FAILED),
}
APPLY_CODES: Mapping[str, int] = {
    "applied": int(ExitBand.DONE),
    "replayed": 10,
    "held": int(ExitBand.QUEUED),
    "stale": int(ExitBand.STALE),
    "refused": int(ExitBand.VALIDATION_FAILED),
}
RESTORE_CODES: Mapping[str, int] = {
    "restored": int(ExitBand.DONE),
    "nothing": 10,
    "refused": int(ExitBand.VALIDATION_FAILED),
    "occupied": int(ExitBand.CONFLICT),
    "undo_refused": int(ExitBand.UNDO_REFUSED),
}
PURGE_CODES: Mapping[str, int] = {
    "planned": int(ExitBand.DONE),
    "purged": int(ExitBand.DONE),
    "nothing": 10,
    "stale": int(ExitBand.STALE),
    "refused": int(ExitBand.VALIDATION_FAILED),
}
LIST_CODES: Mapping[str, int] = {
    "listed": int(ExitBand.DONE),
    "empty": 10,
    "refused": int(ExitBand.VALIDATION_FAILED),
}


@dataclass(frozen=True, slots=True)
class RetireResult:
    """What a retirement call did, with the ids that bind it to the ledger."""

    kind: str
    codes: tuple[str, ...]
    plan_id: str = ""
    case_id: str = ""
    retirement_id: str = ""
    data: Mapping[str, Any] = field(default_factory=dict)


class RetirementModule(Module):
    """Tombstones, retention, compensation restore, and gated hard deletion."""

    name = "retirement"
    description = (
        "Retire a knowledge note as a reviewed mutation into a tombstone, keep its "
        "payload under the published retention class, undo by compensation, and gate "
        "hard deletion as an explicit destructive act."
    )
    version = "0.8.1"

    def __init__(self) -> None:
        super().__init__()
        self._context: CoreContext | None = None
        self._rules: rt.RetirementRules | None = None
        self._schema: Mapping[str, Any] | None = None

    def init(self, context: CoreContext) -> None:
        super().init(context)
        self._context = context
        self._rules = None
        self._schema = None
        contract_dir = contract_dir_of(context)
        if contract_dir is not None:
            self._rules = rt.retirement_rules(contract_dir)
            self._schema = load_schema(contract_dir, rt.RETIREMENT_SCHEMA)

    def on_config_reload(self, config: ScopedConfig) -> None:
        self.init(self.require_context())

    def config_schema(self) -> ConfigSchema:
        """The retirement contract is the declaration; configuration cannot widen it."""
        return ConfigSchema(module=self.name, fields=())

    def rules(self) -> rt.RetirementRules:
        """The pinned retirement contract."""
        return self._rules or rt.RetirementRules(
            tombstone_folder="",
            record_folder="",
            plan_folder="",
            record_prefix="ret-",
            case_kind="retirement",
            retention_class="retired_notes",
            max_notes_per_plan=0,
            purge_requires_confirmation=True,
            restore_requires_exact_path=True,
            backlink_action="report",
            reason_bounds=(1, 500),
        )

    def set_rules(self, rules: rt.RetirementRules | None) -> None:
        """Swap the contract view, so a published bound can be exercised in tests."""
        self._rules = rules

    def folder(self) -> Path:
        """The durable tombstone ledger folder."""
        layout = vault_layout(self._context)
        if layout is None:
            return Path(NEVER_THERE)
        return rt.record_folder_for(layout.root, self.rules())

    # ------------------------------------------------------------------ actions

    def retire(
        self, path: str, *, reason: str = NO_REASON, actor: str = DEFAULT_ACTOR
    ) -> RetireResult:
        """Queue one retirement as an ordinary Review case; nothing moves yet."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None:
            return RetireResult("refused", ("CONTRACT_MISSING",), data={"path": path})
        low, high = rules.reason_bounds
        if not low <= len(reason) <= high:
            return RetireResult(
                "refused",
                ("RETIRE_RECORD_INVALID",),
                data={"path": path, "reason_bounds": [low, high]},
            )
        entries, krules = self._notes()
        if not krules:
            return RetireResult("refused", ("CONTRACT_MISSING",), data={"path": path})
        target = rt.tombstone_for(rules, path)
        code, bad = kn.move_problem(path, target, layout, krules, entries, allow_hidden=True)
        if code:
            return RetireResult(
                "refused", ("RETIRE_CASE_UNKNOWN",), data={"path": bad, "rule": code}
            )
        if len([path]) > rules.max_notes_per_plan:
            self._hold_case(
                rules, path, "RETIRE_SCOPE_EXCEEDED", {"limit": rules.max_notes_per_plan}
            )
            return RetireResult(
                "held",
                ("RETIRE_SCOPE_EXCEEDED",),
                data={"path": path, "limit": rules.max_notes_per_plan},
            )
        known = {str(item["path"]): str(item["hash"]) for item in entries}
        backlinks = self._backlinks(path, layout)
        proposal = module_instance(self._context, "proposal")
        if proposal is None:
            return RetireResult("refused", ("RETIRE_CASE_UNKNOWN",), data={"path": path})
        payload = {
            "kind": "mutation",
            "actor": actor or "unknown",
            "trigger": "retirement",
            "case_kind": rules.case_kind,
            "base_fingerprint": kn.tree_fingerprint(entries),
            "operations": [
                {
                    "action": "move_note",
                    "source": path,
                    "target": target,
                    "base_hash": known[path],
                }
            ],
        }
        result = proposal.submit(payload)
        if result.typed is None or str(result.kind) not in ("accepted", "held"):
            return RetireResult(
                "refused",
                tuple(result.codes) or ("RETIRE_CASE_UNKNOWN",),
                data={"path": path, "problems": list(result.problems)},
            )
        proposal_id = str(result.typed.proposal_id)
        case_id = self._case_for_proposal(proposal_id)
        base_hash = known[path]
        plan_id = rt.plan_id_for([path, target, base_hash, case_id])
        rt.save_plan(
            rt.plan_folder_for(layout.root, rules),
            plan_id,
            {
                "plan_id": plan_id,
                "path": path,
                "tombstone": target,
                "base_hash": base_hash,
                "case_id": case_id,
                "proposal_id": proposal_id,
                "reason": reason,
                "actor": actor,
                "tier": self._tier_of(path),
                "backlinks": list(backlinks),
                "retention": rules.retention_class,
            },
        )
        codes = ["RETIRE_QUEUED"]
        if backlinks:
            codes.append("RETIRE_BACKLINKS_FOUND")
        return RetireResult(
            "queued",
            tuple(codes),
            plan_id=plan_id,
            case_id=case_id,
            data={
                "plan_id": plan_id,
                "case_id": case_id,
                "proposal_id": proposal_id,
                "path": path,
                "tombstone": target,
                "base_hash": base_hash,
                "tier": self._tier_of(path),
                "backlinks": list(backlinks),
                "retention": rules.retention_class,
            },
        )

    def apply(self, plan_id: str, *, actor: str = DEFAULT_ACTOR) -> RetireResult:
        """Move the note the plan named, through the transaction spine."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None:
            return RetireResult("refused", ("CONTRACT_MISSING",), data={"plan_id": plan_id})
        plan = rt.load_plan(rt.plan_folder_for(layout.root, rules), plan_id)
        if plan is None:
            return RetireResult("refused", ("RETIRE_PLAN_UNKNOWN",), data={"plan_id": plan_id})
        for record in self.records():
            if str(record.get("plan_id", "")) == plan_id:
                return RetireResult(
                    "replayed",
                    ("RETIRE_REPLAYED",),
                    plan_id=plan_id,
                    retirement_id=str(record["retirement_id"]),
                    data={"plan_id": plan_id, "path": str(record["path"])},
                )
        entries, _krules = self._notes()
        known = {str(item["path"]): str(item["hash"]) for item in entries}
        path = str(plan["path"])
        tomb = layout.root / str(plan["tombstone"])
        already_moved = (
            path not in known and tomb.is_file() and _file_hash(tomb) == str(plan["base_hash"])
        )
        if known.get(path) != str(plan["base_hash"]) and not already_moved:
            return RetireResult(
                "stale", ("RETIRE_STALE",), plan_id=plan_id, data={"plan_id": plan_id, "path": path}
            )
        review = module_instance(self._context, "review")
        case_id = str(plan["case_id"])
        case = review.case(case_id) if review is not None else None
        if case is None:
            return RetireResult(
                "refused", ("RETIRE_CASE_UNKNOWN",), plan_id=plan_id, data={"case_id": case_id}
            )
        decisions = list(getattr(case, "decision_ids", ()))
        if not decisions:
            return RetireResult(
                "held",
                ("RETIRE_HELD",),
                plan_id=plan_id,
                case_id=case_id,
                data={"plan_id": plan_id, "case_id": case_id},
            )
        txn = module_instance(self._context, "txn")
        if txn is None:
            return RetireResult("refused", ("RETIRE_RECORD_INVALID",), plan_id=plan_id, data={})
        applied = txn.apply_decision(str(decisions[-1]))
        if applied.kind not in ("applied", "replay"):
            kind = "held" if applied.kind == "held" else "refused"
            return RetireResult(
                kind,
                tuple(applied.codes) or ("RETIRE_HELD",),
                plan_id=plan_id,
                case_id=case_id,
                data={"plan_id": plan_id, "case_id": case_id},
            )
        transaction = applied.transaction
        receipt = applied.receipt
        record = {
            "schema_version": "1",
            "retirement_id": rt.retirement_id_for(rules, plan_id),
            "plan_id": plan_id,
            "path": path,
            "tombstone": str(plan["tombstone"]),
            "file_hash": str(plan["base_hash"]),
            "body_hash": str(plan["base_hash"]),
            "tier": str(plan.get("tier", "")),
            "retention": str(plan.get("retention", rules.retention_class)),
            "case_id": case_id,
            "transaction_id": str(
                getattr(transaction, "transaction_id", "") or getattr(receipt, "transaction_id", "")
            ),
            "receipt_id": str(getattr(receipt, "receipt_id", "")),
            "backlinks": list(plan.get("backlinks", ())),
            "actor": actor or str(plan.get("actor", "")),
            "reason": str(plan.get("reason", "")),
            "state": rt.STATE_RETIRED,
            "stamps": _stamps(),
        }
        try:
            rt.save_record(rt.record_folder_for(layout.root, rules), record, self._schema or {})
        except RECORD_ERRORS:
            return RetireResult(
                "refused", ("RETIRE_RECORD_INVALID",), plan_id=plan_id, data={"path": path}
            )
        codes = ["RETIRE_APPLIED"]
        if record["backlinks"]:
            codes.append("RETIRE_BACKLINKS_FOUND")
        return RetireResult(
            "applied",
            tuple(codes),
            plan_id=plan_id,
            case_id=case_id,
            retirement_id=str(record["retirement_id"]),
            data={
                "plan_id": plan_id,
                "retirement_id": str(record["retirement_id"]),
                "path": path,
                "tombstone": record["tombstone"],
                "transaction_id": record["transaction_id"],
                "receipt_id": record["receipt_id"],
            },
        )

    def restore(self, path: str, *, actor: str = DEFAULT_ACTOR) -> RetireResult:
        """Compensate one retirement: the exact bytes back at the exact path."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None:
            return RetireResult("refused", ("CONTRACT_MISSING",), data={"path": path})
        record = self._retired_record(path)
        if record is None:
            purged = [
                item
                for item in self.records()
                if str(item.get("path", "")) == path
                and str(item.get("state", "")) == rt.STATE_PURGED
            ]
            if purged:
                return RetireResult(
                    "undo_refused",
                    ("RETIRE_UNDO_REFUSED",),
                    retirement_id=str(purged[-1]["retirement_id"]),
                    data={
                        "path": path,
                        "tombstone": str(purged[-1]["tombstone"]),
                        "lost": str(purged[-1]["tombstone"]),
                    },
                )
            return RetireResult("nothing", ("RETIRE_NOT_RETIRED",), data={"path": path})
        if (layout.root / path).exists():
            return RetireResult(
                "occupied",
                ("RETIRE_PATH_OCCUPIED",),
                retirement_id=str(record["retirement_id"]),
                data={"path": path, "tombstone": str(record["tombstone"])},
            )
        tomb = layout.root / str(record["tombstone"])
        if not tomb.is_file():
            return RetireResult(
                "refused",
                ("RETIRE_RECORD_INVALID",),
                retirement_id=str(record["retirement_id"]),
                data={"path": path, "tombstone": str(record["tombstone"])},
            )
        if _file_hash(tomb) != str(record["file_hash"]):
            # The tombstone is not the bytes that were retired: restoring it would forge them.
            return RetireResult(
                "refused",
                ("RETIRE_RECORD_INVALID",),
                retirement_id=str(record["retirement_id"]),
                data={"path": path, "tombstone": str(record["tombstone"]), "reason": "edited"},
            )
        txn = module_instance(self._context, "txn")
        if txn is None:
            return RetireResult("refused", ("RETIRE_RECORD_INVALID",), data={"path": path})
        result = txn.apply_operations(
            (
                {
                    "action": "move_note",
                    "source": str(record["tombstone"]),
                    "target": path,
                    "base_hash": _file_hash(tomb),
                },
            ),
            subject=f"restore:{record['retirement_id']}",
            mode="compensation",
            compensates=str(record["transaction_id"]),
            case_id=str(record["case_id"]),
            actor=actor or DEFAULT_ACTOR,
        )
        if result.kind != "applied":
            return RetireResult(
                "refused",
                tuple(result.codes) or ("RETIRE_RECORD_INVALID",),
                retirement_id=str(record["retirement_id"]),
                data={"path": path},
            )
        _prune(
            (layout.root / str(record["tombstone"])).parent,
            layout.root / rules.tombstone_folder,
        )
        self._mark(
            record,
            {
                "state": rt.STATE_RESTORED,
                "restored_by": actor or DEFAULT_ACTOR,
            },
        )
        return RetireResult(
            "restored",
            ("RETIRE_RESTORED",),
            retirement_id=str(record["retirement_id"]),
            data={
                "path": path,
                "retirement_id": str(record["retirement_id"]),
                "transaction_id": str(getattr(result.transaction, "transaction_id", "")),
                "receipt_id": str(getattr(result.receipt, "receipt_id", "")),
            },
        )

    def purge(
        self,
        *,
        plan: str = "",
        apply: bool = False,
        confirmed: bool = False,
        actor: str = DEFAULT_ACTOR,
    ) -> RetireResult:
        """Preview or run the destructive deletion of retired payloads."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None:
            return RetireResult("refused", ("CONTRACT_MISSING",), data={})
        retired = [
            item for item in self.records() if str(item.get("state", "")) == rt.STATE_RETIRED
        ]
        if not retired:
            return RetireResult("nothing", ("RETIRE_NOT_RETIRED",), data={"tombstones": []})
        tombstones = sorted(str(item["tombstone"]) for item in retired)
        plan_id = rt.plan_id_for(tombstones)
        if not apply:
            rt.save_plan(
                rt.plan_folder_for(layout.root, rules),
                plan_id,
                {"plan_id": plan_id, "tombstones": tombstones, "retention": rules.retention_class},
            )
            return RetireResult(
                "planned",
                ("RETIRE_QUEUED",),
                plan_id=plan_id,
                data={"plan_id": plan_id, "tombstones": tombstones, "total": len(tombstones)},
            )
        if rules.purge_requires_confirmation and not confirmed:
            return RetireResult(
                "refused",
                ("RETIRE_UNCONFIRMED",),
                plan_id=plan_id,
                data={"plan_id": plan_id, "tombstones": tombstones},
            )
        if plan and plan != plan_id:
            return RetireResult(
                "stale", ("RETIRE_STALE",), plan_id=plan, data={"plan_id": plan, "current": plan_id}
            )
        folder = rt.record_folder_for(layout.root, rules)
        lost: list[str] = []
        for item in retired:
            tomb = layout.root / str(item["tombstone"])
            if tomb.is_file():
                tomb.unlink()
            lost.append(str(item["tombstone"]))
            self._mark(
                item,
                {"state": rt.STATE_PURGED, "purged_by": actor or DEFAULT_ACTOR},
                folder=folder,
            )
        return RetireResult(
            "purged",
            ("RETIRE_PURGED",),
            plan_id=plan_id,
            data={"plan_id": plan_id, "purged": lost, "retention": rules.retention_class},
        )

    # ------------------------------------------------------------------ reading

    def records(self) -> tuple[Mapping[str, Any], ...]:
        """The durable tombstone ledger, readable records only."""
        schema = self._schema
        if schema is None:
            return ()
        found, _broken = rt.read_records(self.folder(), schema)
        return found

    def broken(self) -> tuple[str, ...]:
        """The ledger files that broke their pinned schema."""
        schema = self._schema
        if schema is None:
            return ()
        _found, broken = rt.read_records(self.folder(), schema)
        return broken

    def _retired_record(self, path: str) -> Mapping[str, Any] | None:
        for item in self.records():
            if str(item.get("path", "")) == path and str(item.get("state", "")) == rt.STATE_RETIRED:
                return item
        return None

    def _mark(
        self, record: Mapping[str, Any], changes: Mapping[str, Any], *, folder: Path | None = None
    ) -> None:
        """Write the same record with its state moved, never editing the ledger elsewhere."""
        updated = dict(record)
        updated.update(changes)
        rt.save_record(folder or self.folder(), updated, self._schema or {})

    def _notes(self) -> tuple[tuple[Mapping[str, Any], ...], Mapping[str, Any]]:
        """The live knowledge notes, exactly as the layout layer sees them."""
        layout = vault_layout(self._context)
        kmod = module_instance(self._context, "layout")
        if layout is None or kmod is None:
            return (), {}
        krules = kn.knowledge_rules(kmod.contract())
        return kn.note_entries(layout, krules), krules

    def _backlinks(self, path: str, layout: Any) -> tuple[str, ...]:
        """The live notes that link the retiring note: reported, never rewritten."""
        projections = module_instance(self._context, "projections")
        if projections is None:
            return ()
        found: list[str] = []
        entries = projections.note_entries()
        stems = stem_index(entries)
        for note in entries:
            if str(note.path) == path:
                continue
            for target in note.links:
                if resolve_link(layout, str(note.path), str(target), stems) == path:
                    found.append(str(note.path))
                    break
        return tuple(found)

    def _tier_of(self, path: str) -> str:
        """The tier the note carries, read from the note itself."""
        trust = module_instance(self._context, "trust")
        if trust is None:
            return ""
        for item in trust.report().notes:
            if str(item.get("path", "")) == path:
                return str(item.get("tier", ""))
        return ""

    def _case_for_proposal(self, proposal_id: str) -> str:
        review = module_instance(self._context, "review")
        if review is None:
            return ""
        for item in review.cases():
            if str(getattr(item.base, "proposal_id", "")) == proposal_id:
                return str(item.case_id)
        return ""

    def _hold_case(
        self, rules: rt.RetirementRules, path: str, reason: str, detail: Mapping[str, Any]
    ) -> None:
        """Turn what the kit will not do into an ordinary Review case."""
        review = module_instance(self._context, "review")
        if review is None:
            return
        report = bundle_report(self._context)
        digest = hashlib.sha256((reason + path).encode("utf-8")).hexdigest()
        review.open(
            rules.case_kind,
            path,
            reason,
            (
                Evidence(
                    kind="hash",
                    hash=digest,
                    locator=path,
                    detail="; ".join(f"{key}={value}" for key, value in detail.items()),
                ),
            ),
            CaseBase(bundle_fingerprint=report.fingerprint if report else ""),
        )

    # ------------------------------------------------------------------ hooks

    def diagnostics(self) -> tuple[DiagnosticCheck, ...]:
        """Report the tombstone posture and any ledger record that broke its contract."""
        checks: list[DiagnosticCheck] = []
        if self._rules is None:
            checks.append(
                DiagnosticCheck(
                    name="retirement-contract",
                    message="the retirement contract is unreadable",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Restore contracts/retirement.json and re-pin the bundle.",
                    module=self.name,
                )
            )
            return tuple(checks)
        records = self.records()
        broken = self.broken()
        if broken:
            checks.append(
                DiagnosticCheck(
                    name="retirement-records",
                    message="retirement records break their contract: " + ", ".join(broken),
                    severity=DiagnosticSeverity.ERROR,
                    hint="Report it: the tombstone ledger is a contract failure.",
                    module=self.name,
                )
            )
        checks.append(
            DiagnosticCheck(
                name="retirement-posture",
                message=(
                    f"{len(records)} retirement record(s), "
                    f"{sum(1 for item in records if str(item.get('state')) == rt.STATE_RETIRED)} "
                    "retired, retention class " + self._rules.retention_class
                ),
                severity=DiagnosticSeverity.INFO,
                hint="A purge is destructive: it needs confirmation and a plan id.",
                module=self.name,
            )
        )
        return tuple(checks)

    def health(self) -> dict[str, Any]:
        """Extend the lifecycle block with what an operator needs about tombstones."""
        records = self.records()
        return {
            "records": len(records),
            "retired": sum(1 for item in records if str(item.get("state")) == rt.STATE_RETIRED),
            "broken": len(self.broken()),
        }

    def register_cli(self, surface: CliSurface) -> None:
        """Publish kdx retire."""
        surface.add_command(
            CliCommand(
                name="retire",
                outcome_codes=OUTCOME_CODES,
                help=(
                    "Retire a knowledge note into a tombstone, undo by compensation, "
                    "purge with care."
                ),
                module_name=self.name,
                subcommands=(
                    CliCommand(
                        name="queue",
                        help="Queue one retirement as an ordinary Review case.",
                        module_name=self.name,
                        handler=_retirement_retire_command,
                        args=_retire_args(),
                    ),
                    CliCommand(
                        name="apply",
                        help="Move the note that plan named, through the transaction spine.",
                        module_name=self.name,
                        handler=_retirement_apply_command,
                        args=_apply_args(),
                    ),
                    CliCommand(
                        name="restore",
                        help="Compensate one retirement: the exact bytes back at the exact path.",
                        module_name=self.name,
                        handler=_retirement_restore_command,
                        args=_restore_args(),
                    ),
                    CliCommand(
                        name="purge",
                        help="Preview or run the destructive deletion of retired payloads.",
                        module_name=self.name,
                        handler=_retirement_purge_command,
                        args=_purge_args(),
                    ),
                    CliCommand(
                        name="list",
                        help="Read the durable tombstone ledger.",
                        module_name=self.name,
                        handler=_retirement_list_command,
                        args=_json_args(),
                    ),
                ),
            )
        )


def _prune(start: Path, stop: Path) -> None:
    """Remove the empty folders a restore just left behind, up to the tombstone root."""
    folder = start
    while folder != stop and folder.is_dir():
        try:
            folder.rmdir()
        except OSError:
            return
        folder = folder.parent


def _file_hash(path: Path) -> str:
    """The hash of the live bytes at a path."""
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()


def _stamps() -> dict[str, str]:
    """Every durable record carries the kit, schema, protocol, and policy versions."""
    from assay_wiki.version import stamps

    return dict(stamps())


def _module(request: CliRequest) -> Any:
    """Return the retirement module through the registry, or None."""
    return module_instance(request.context, "retirement")


def _outcome(
    request: CliRequest, verdict: str, band: int, codes: tuple[str, ...], data: Mapping[str, Any]
) -> int:
    """Render one retirement outcome in the shared envelope."""
    registry = reason_registry(request.context)
    details = tuple(detail_or_plain(registry, code) for code in codes)
    return emit(
        Outcome(verdict=verdict, band=band, details=details, data=dict(data)),
        as_json=bool(request.flag("as_json")),
    )


def _missing(request: CliRequest) -> int:
    """Answer when the module is not loaded."""
    return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})


def _retirement_retire_command(request: CliRequest) -> int:
    """Queue one retirement."""
    module = _module(request)
    if module is None:
        return _missing(request)
    result = module.retire(
        str(request.option("path", "")),
        reason=str(request.option("reason", NO_REASON)),
        actor=acting_user(request, DEFAULT_ACTOR),
    )
    return _outcome(request, result.kind, RETIRE_CODES[result.kind], result.codes, result.data)


def _retirement_apply_command(request: CliRequest) -> int:
    """Apply the retirement a plan named."""
    module = _module(request)
    if module is None:
        return _missing(request)
    result = module.apply(
        str(request.option("plan_id", "")), actor=acting_user(request, DEFAULT_ACTOR)
    )
    return _outcome(request, result.kind, APPLY_CODES[result.kind], result.codes, result.data)


def _retirement_restore_command(request: CliRequest) -> int:
    """Compensate one retirement."""
    module = _module(request)
    if module is None:
        return _missing(request)
    result = module.restore(
        str(request.option("path", "")), actor=acting_user(request, DEFAULT_ACTOR)
    )
    band = RESTORE_CODES[result.kind]
    codes = result.codes
    if result.kind == "occupied":
        codes = ("RETIRE_PATH_OCCUPIED",)
    if result.kind == "undo_refused":
        codes = ("RETIRE_UNDO_REFUSED",)
    return _outcome(request, result.kind, band, codes, result.data)


def _retirement_purge_command(request: CliRequest) -> int:
    """Preview or run the destructive purge of retired payloads."""
    module = _module(request)
    if module is None:
        return _missing(request)
    result = module.purge(
        plan=str(request.option("plan_id", "")),
        apply=bool(request.flag("apply")),
        confirmed=bool(request.flag("confirm_destructive")),
        actor=acting_user(request, DEFAULT_ACTOR),
    )
    return _outcome(request, result.kind, PURGE_CODES[result.kind], result.codes, result.data)


def _retirement_list_command(request: CliRequest) -> int:
    """Read the durable tombstone ledger."""
    module = _module(request)
    if module is None:
        return _missing(request)
    broken = module.broken()
    if broken:
        return _outcome(
            request,
            "refused",
            LIST_CODES["refused"],
            ("RETIRE_RECORD_INVALID",),
            {"broken": list(broken)},
        )
    records = [dict(item) for item in module.records()]
    kind = "listed" if records else "empty"
    codes = ("RETIRE_APPLIED",) if records else ("RETIRE_NOT_RETIRED",)
    return _outcome(
        request, kind, LIST_CODES[kind], codes, {"retirements": records, "total": len(records)}
    )


def _json_args() -> tuple[CliArgument, ...]:
    """The machine-readable flag every assay-wiki command answers with."""
    return (
        CliArgument(
            ("--json",),
            dest="as_json",
            action="store_true",
            help="Emit the machine-readable envelope.",
        ),
    )


def _retire_args() -> tuple[CliArgument, ...]:
    """What one retirement names."""
    return (
        *_json_args(),
        CliArgument(
            ("--path",),
            dest="path",
            metavar="PATH",
            help="the knowledge note to retire",
            type="str",
            required=True,
        ),
        CliArgument(
            ("--reason",),
            dest="reason",
            metavar="TEXT",
            help="why this note stops being current",
            type="str",
            default=NO_REASON,
        ),
        CliArgument(
            ("--actor",),
            dest="actor",
            metavar="NAME",
            help="who is retiring it",
            type="str",
            default=DEFAULT_ACTOR,
        ),
    )


def _apply_args() -> tuple[CliArgument, ...]:
    """The plan id a retirement named."""
    return (
        *_json_args(),
        CliArgument(("plan_id",), dest="plan_id", metavar="PLAN_ID", nargs="?", default=""),
        CliArgument(
            ("--actor",),
            dest="actor",
            metavar="NAME",
            help="who is applying it",
            type="str",
            default=DEFAULT_ACTOR,
        ),
    )


def _restore_args() -> tuple[CliArgument, ...]:
    """What one restore names."""
    return (
        *_json_args(),
        CliArgument(
            ("--path",),
            dest="path",
            metavar="PATH",
            help="the retired note to bring back",
            type="str",
            required=True,
        ),
        CliArgument(
            ("--actor",),
            dest="actor",
            metavar="NAME",
            help="who is restoring it",
            type="str",
            default=DEFAULT_ACTOR,
        ),
    )


def _purge_args() -> tuple[CliArgument, ...]:
    """What a purge names, and the confirmation deletion demands."""
    return (
        *_json_args(),
        CliArgument(
            ("--apply",),
            dest="apply",
            action="store_true",
            help="run the purge instead of previewing it",
        ),
        CliArgument(
            ("--confirm-destructive",),
            dest="confirm_destructive",
            action="store_true",
            help="state that the payloads will be gone: undo is refused afterwards",
        ),
        CliArgument(
            ("--plan",),
            dest="plan_id",
            metavar="PLAN_ID",
            help="the purge plan to run",
            type="str",
            default="",
        ),
        CliArgument(
            ("--actor",),
            dest="actor",
            metavar="NAME",
            help="who is deleting",
            type="str",
            default=DEFAULT_ACTOR,
        ),
    )


MODULE = RetirementModule()
