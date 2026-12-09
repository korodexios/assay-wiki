"""gardening: explicit, delta-driven care that always goes through Review.

Gardening never runs after ingest and never fixes anything by itself. It computes the delta
the knowledge layer actually shows, proposes ordinary allowlisted link operations, and opens
one Review case per operation so each piece of work is decided on its own. Declared lineage
must resolve; duplicates, cycles, orphans and empty synthesis are reported, not repaired;
human synthesis is protected from machine authorship. The layer is dormant by default:
disabled, it is not loaded.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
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

from assay_wiki.contract.exitbands import OUTCOME_CODES, ExitBand
from assay_wiki.contract.validate import load_schema
from assay_wiki.domain import gardening as gd
from assay_wiki.domain import knowledge as kn
from assay_wiki.domain import projections as pj
from assay_wiki.domain.actors import acting_user
from assay_wiki.domain.cases import CaseBase, Evidence
from assay_wiki.domain.ids import NEVER_THERE
from assay_wiki.domain.reasons import Outcome
from assay_wiki.domain.receipts import pass_receipt_for
from assay_wiki.domain.services import (
    bundle_report,
    contract_dir_of,
    module_instance,
    reason_registry,
    vault_layout,
)
from assay_wiki.errors import CONFIG_ERRORS, RECORD_ERRORS
from assay_wiki.presentation import detail_or_plain, emit

NL: str = chr(10)
DEFAULT_ACTOR: str = ""
NO_SOURCE: str = ""

EMITTED_CODES: tuple[str, ...] = gd.EMITTED_CODES

PLAN_CODES: Mapping[str, int] = {
    "planned": 31,
    "empty": 10,
    "refused": int(ExitBand.VALIDATION_FAILED),
}
PROPOSE_CODES: Mapping[str, int] = {
    "queued": 31,
    "replayed": 10,
    "refused": int(ExitBand.VALIDATION_FAILED),
}
APPLY_CODES: Mapping[str, int] = {
    "applied": int(ExitBand.DONE),
    "partial": int(ExitBand.DONE),
    "replayed": 10,
    "held": 31,
    "stale": 40,
    "refused": int(ExitBand.VALIDATION_FAILED),
}
READ_CODES: Mapping[str, int] = {
    "ok": int(ExitBand.DONE),
    "listed": int(ExitBand.DONE),
    "empty": 10,
    "open": 31,
    "decided": int(ExitBand.DONE),
    "refused": int(ExitBand.VALIDATION_FAILED),
}


@dataclass(frozen=True, slots=True)
class PlanResult:
    """What planning or proposing one garden plan did."""

    kind: str
    codes: tuple[str, ...]
    plan_id: str = ""
    data: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ApplyResult:
    """What applying one garden plan did, child by child."""

    kind: str
    codes: tuple[str, ...]
    plan_id: str = ""
    data: Mapping[str, Any] = field(default_factory=dict)


class GardeningModule(Module):
    """Gardening and the zettelkasten posture, over the ordinary spine."""

    name = "gardening"
    description = (
        "Gardening: explicit delta-driven link work that enters Review as independently "
        "decidable children, with declared lineage, mandatory sources, and protected synthesis."
    )
    version = "0.2.0"

    def __init__(self) -> None:
        super().__init__()
        self._context: CoreContext | None = None
        self._rules: gd.GardeningRules | None = None
        self._plan_schema: Mapping[str, Any] | None = None

    def init(self, context: CoreContext) -> None:
        super().init(context)
        self._context = context
        self._rules = None
        self._plan_schema = None
        contract_dir = contract_dir_of(context)
        if contract_dir is not None:
            self._rules = gd.gardening_rules(contract_dir)
            self._plan_schema = load_schema(contract_dir, gd.PLAN_SCHEMA)

    def on_config_reload(self, context: CoreContext) -> None:
        self.init(context)

    def config_schema(self) -> ConfigSchema:
        """The one switch this module reads; every bound lives in the contract."""
        return ConfigSchema(
            module=self.name,
            fields=(
                ConfigField(
                    "max_ops",
                    ConfigKind.INT,
                    0,
                    description=(
                        "an extra cap on operations per plan; 0 defers to the contract"
                    ),
                ),
            ),
        )

    def rules(self) -> gd.GardeningRules | None:
        """The pinned gardening contract."""
        return self._rules

    def set_rules(self, rules: gd.GardeningRules | None) -> None:
        """Swap the contract view, so a published bound can be exercised in tests."""
        self._rules = rules

    def folder(self) -> Path:
        """The durable garden plan ledger."""
        layout = vault_layout(self._context)
        rules = self._rules
        if layout is None or rules is None:
            return Path(NEVER_THERE)
        return gd.plan_folder_for(layout.root, rules)

    # ------------------------------------------------------------------ reading

    def records(self) -> tuple[Mapping[str, Any], ...]:
        """The durable garden plans that satisfy their contract."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None or self._plan_schema is None:
            return ()
        found, _broken = gd.read_plans(gd.plan_folder_for(layout.root, rules), self._plan_schema)
        return found

    def broken(self) -> tuple[str, ...]:
        """Plan files that broke their pinned schema."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None or self._plan_schema is None:
            return ()
        _found, bad = gd.read_plans(gd.plan_folder_for(layout.root, rules), self._plan_schema)
        return bad

    def status(self) -> Mapping[str, Any]:
        """The garden posture: plans, their states, and the pinned bounds."""
        rules = self._rules
        if rules is None:
            return {"kind": "refused", "codes": ("CONTRACT_MISSING",), "data": {}}
        if self.broken():
            return {"kind": "refused", "codes": ("GARD_RECORD_INVALID",), "data": {}}
        rows = [dict(item) for item in self.records()]
        if not rows:
            return {
                "kind": "empty",
                "codes": ("GARD_EMPTY",),
                "data": {
                    "plans": 0,
                    "max_ops_per_plan": rules.max_ops_per_plan,
                    "max_notes": rules.max_notes,
                    "min_overlap": rules.min_overlap,
                },
            }
        return {
            "kind": "ok",
            "codes": ("GARD_READY", "GARD_PLANNED"),
            "data": {
                "plans": len(rows),
                "planned": len([item for item in rows if str(item["state"]) == gd.STATE_PLANNED]),
                "proposed": len([item for item in rows if str(item["state"]) == gd.STATE_PROPOSED]),
                "applied": len([item for item in rows if str(item["state"]) == gd.STATE_APPLIED]),
                "partial": len([item for item in rows if str(item["state"]) == gd.STATE_PARTIAL]),
                "stale": len([item for item in rows if str(item["state"]) == gd.STATE_STALE]),
                "operations": sum(len(list(item["operations"])) for item in rows),
                "findings": sum(len(list(item["findings"])) for item in rows),
                "max_ops_per_plan": rules.max_ops_per_plan,
                "max_notes": rules.max_notes,
                "min_overlap": rules.min_overlap,
            },
        }

    def children(self, plan_id: str) -> Mapping[str, Any]:
        """Each operation of one plan with the state of its Review child."""
        plan = self._plan(plan_id)
        if plan is None:
            return {
                "kind": "refused",
                "codes": ("GARD_PLAN_UNKNOWN",),
                "data": {"plan_id": plan_id},
            }
        review = module_instance(self._context, "review")
        rows: list[dict[str, Any]] = []
        open_cases = 0
        for op in plan["operations"]:
            case_id = str(op["case_id"])
            case = review.case(case_id) if review is not None and case_id else None
            state = str(getattr(case, "state", "")) if case is not None else "unopened"
            decisions = list(getattr(case, "decision_ids", ())) if case is not None else []
            if state in ("open", "stale", "unopened"):
                open_cases += 1
            rows.append(
                {
                    "op_id": str(op["op_id"]),
                    "source_note": str(op["source_note"]),
                    "target_note": str(op["target_note"]),
                    "source": str(op["source"]),
                    "why": str(op["why"]),
                    "case_id": case_id,
                    "case_state": state,
                    "decisions": len(decisions),
                }
            )
        kind = "open" if open_cases else "decided"
        codes = ("GARD_HELD",) if open_cases else ("GARD_READY",)
        return {
            "kind": kind,
            "codes": codes,
            "data": {"plan_id": plan_id, "children": rows, "total": len(rows), "open": open_cases},
        }

    def lineage(self) -> Mapping[str, Any]:
        """What the knowledge layer declares, and whether it resolves."""
        notes = self._notes_text()
        rules = self._rules
        if rules is None or not notes:
            return {
                "kind": "empty",
                "codes": ("GARD_EMPTY",),
                "data": {"declared": [], "unresolved": []},
            }
        known = {str(item["path"]) for item in notes}
        declared: list[dict[str, Any]] = []
        unresolved: list[dict[str, Any]] = []
        for item in notes:
            for target in gd.lineage_of(item["fields"], rules.lineage_key):
                row = {"path": str(item["path"]), "lineage": target, "resolves": target in known}
                declared.append(row)
                if not row["resolves"]:
                    unresolved.append(row)
        kind = "listed" if declared else "empty"
        codes = ("GARD_LINEAGE_UNRESOLVED",) if unresolved else ("GARD_READY",)
        return {
            "kind": kind,
            "codes": codes,
            "data": {"declared": declared, "unresolved": unresolved, "total": len(declared)},
        }

    # ------------------------------------------------------------------ actions

    def plan(
        self,
        *,
        explicit: Sequence[Mapping[str, Any]] | None = None,
        actor: str = DEFAULT_ACTOR,
    ) -> PlanResult:
        """Compute the delta, or take one explicit operation, and record a plan."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None or self._plan_schema is None:
            return PlanResult("refused", ("CONTRACT_MISSING",), data={})
        notes = self._notes_text()
        if not notes:
            return PlanResult("empty", ("GARD_EMPTY",), data={"notes": 0})
        if len(notes) > rules.max_notes:
            return PlanResult(
                "refused",
                ("GARD_LIMIT_EXCEEDED",),
                data={"bound": "notes", "limit": rules.max_notes, "value": len(notes)},
            )
        known = {str(item["path"]): item for item in notes}
        wiki = str(layout.layer_folders.get("wiki", "wiki"))
        findings: list[dict[str, Any]] = []
        operations: list[dict[str, Any]] = []
        touched: set[str] = set()
        edges = self._edges(notes)
        if explicit is not None:
            for item in explicit:
                source_note = str(item.get("source_note", ""))
                target_note = str(item.get("target_note", ""))
                source = str(item.get("source", NO_SOURCE))
                why = " ".join(str(item.get("why", "")).split())
                if not source or not why:
                    return PlanResult(
                        "refused",
                        ("GARD_SOURCES_REQUIRED",),
                        data={"source_note": source_note, "target_note": target_note},
                    )
                if not gd.knowledge_target_ok(source_note, wiki) or not gd.knowledge_target_ok(
                    target_note, wiki
                ):
                    return PlanResult(
                        "refused",
                        ("GARD_TARGET_REFUSED",),
                        data={"source_note": source_note, "target_note": target_note},
                    )
                if (
                    source_note not in known
                    or target_note not in known
                    or source_note == target_note
                ):
                    return PlanResult(
                        "refused",
                        ("GARD_TARGET_REFUSED",),
                        data={"source_note": source_note, "target_note": target_note},
                    )
                if self._protected(known[source_note]) or gd.closes_cycle(
                    edges, source_note, target_note
                ):
                    return PlanResult(
                        "refused",
                        ("GARD_TARGET_REFUSED",),
                        data={"source_note": source_note, "target_note": target_note},
                    )
                built = self._operation(known, source_note, target_note, source, why, rules)
                if built is None:
                    return PlanResult(
                        "refused",
                        ("GARD_TARGET_REFUSED",),
                        data={"source_note": source_note, "target_note": target_note},
                    )
                operations.append(built)
                touched.add(source_note)
        else:
            for left in notes:
                for right in notes:
                    path = str(left["path"])
                    other = str(right["path"])
                    if path == other or path in touched or other in touched:
                        continue
                    shared = gd.shared_words(
                        gd.title_words(left["title"], rules.min_word_chars),
                        gd.title_words(right["title"], rules.min_word_chars),
                    )
                    if len(shared) < rules.min_overlap:
                        continue
                    if gd.link_present(str(left["text"]), path, other):
                        findings.append(
                            {
                                "code": "GARD_DUPLICATE_LINK",
                                "path": path,
                                "detail": "already links " + other,
                            }
                        )
                        continue
                    if self._protected(left) or self._protected(right):
                        findings.append(
                            {
                                "code": "GARD_SYNTHESIS_PROTECTED",
                                "path": path if self._protected(left) else other,
                                "detail": "human synthesis is never authored by gardening",
                            }
                        )
                        continue
                    if gd.closes_cycle(edges, path, other):
                        findings.append(
                            {
                                "code": "GARD_CYCLE_HELD",
                                "path": path,
                                "detail": "linking " + other + " would close a cycle",
                            }
                        )
                        continue
                    built = self._operation(
                        known,
                        path,
                        other,
                        other,
                        "shared topic words: " + ", ".join(shared),
                        rules,
                    )
                    if built is None:
                        continue
                    operations.append(built)
                    touched.update({path, other})
        findings.extend(self._findings(notes, edges, known, rules))
        cap = rules.max_ops_per_plan
        extra = self._extra_cap()
        if extra > 0:
            cap = min(cap, extra)
        if len(operations) > cap:
            return PlanResult(
                "refused",
                ("GARD_LIMIT_EXCEEDED",),
                data={"bound": "ops_per_plan", "limit": cap, "value": len(operations)},
            )
        if not operations and not findings:
            return PlanResult("empty", ("GARD_EMPTY",), data={"notes": len(notes)})
        fingerprint = kn.tree_fingerprint(
            [{"path": str(item["path"]), "hash": str(item["hash"])} for item in notes]
        )
        plan_id = gd.plan_id_for(operations, fingerprint)
        plan = {
            "schema_version": "1",
            "plan_id": plan_id,
            "fingerprint": fingerprint,
            "notes_scanned": len(notes),
            "operations": operations,
            "findings": findings,
            "state": gd.STATE_PLANNED,
            "actor": actor or "unknown",
            "stamps": _stamps(),
        }
        try:
            gd.save_plan(gd.plan_folder_for(layout.root, rules), plan, self._plan_schema)
        except RECORD_ERRORS:
            return PlanResult("refused", ("GARD_RECORD_INVALID",), data={"plan_id": plan_id})
        codes = ["GARD_PLANNED"]
        if not operations:
            codes.append("GARD_HELD")
        return PlanResult(
            "planned",
            tuple(codes),
            plan_id=plan_id,
            data={
                "plan_id": plan_id,
                "operations": operations,
                "findings": findings,
                "notes": len(notes),
                "fingerprint": fingerprint,
            },
        )

    def propose(self, plan_id: str) -> PlanResult:
        """Open one Review case per operation, each independently decidable."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None or self._plan_schema is None:
            return PlanResult("refused", ("CONTRACT_MISSING",), data={"plan_id": plan_id})
        plan = self._plan(plan_id)
        if plan is None:
            return PlanResult("refused", ("GARD_PLAN_UNKNOWN",), data={"plan_id": plan_id})
        if str(plan["state"]) != gd.STATE_PLANNED:
            return PlanResult(
                "replayed",
                ("GARD_REPLAYED",),
                plan_id=plan_id,
                data={"plan_id": plan_id, "state": str(plan["state"])},
            )
        opened: list[str] = []
        operations: list[dict[str, Any]] = []
        for item in plan["operations"]:
            op = dict(item)
            if not str(op["case_id"]):
                case_id = self._open_case(rules, op)
                op["case_id"] = case_id
                if case_id:
                    opened.append(case_id)
            operations.append(op)
        updated = dict(plan)
        updated["operations"] = operations
        updated["state"] = gd.STATE_PROPOSED
        try:
            gd.save_plan(gd.plan_folder_for(layout.root, rules), updated, self._plan_schema)
        except RECORD_ERRORS:
            return PlanResult("refused", ("GARD_RECORD_INVALID",), data={"plan_id": plan_id})
        if not opened:
            return PlanResult(
                "replayed",
                ("GARD_REPLAYED",),
                plan_id=plan_id,
                data={"plan_id": plan_id, "children": len(operations)},
            )
        return PlanResult(
            "queued",
            ("GARD_QUEUED",),
            plan_id=plan_id,
            data={"plan_id": plan_id, "children": opened, "total": len(operations)},
        )

    def apply(self, plan_id: str, *, actor: str = DEFAULT_ACTOR) -> ApplyResult:
        """Apply each decided child through the transaction spine."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None or self._plan_schema is None:
            return ApplyResult("refused", ("CONTRACT_MISSING",), data={"plan_id": plan_id})
        if self.broken():
            return ApplyResult(
                "refused", ("GARD_RECORD_INVALID",), data={"plan_id": plan_id}
            )
        plan = self._plan(plan_id)
        if plan is None:
            return ApplyResult("refused", ("GARD_PLAN_UNKNOWN",), data={"plan_id": plan_id})
        if str(plan["state"]) == gd.STATE_STALE:
            return ApplyResult(
                "stale",
                ("GARD_STALE",),
                plan_id=plan_id,
                data={"plan_id": plan_id, "state": gd.STATE_STALE},
            )
        if str(plan["state"]) not in (gd.STATE_PLANNED, gd.STATE_PROPOSED, gd.STATE_PARTIAL):
            return ApplyResult(
                "replayed",
                ("GARD_REPLAYED",),
                plan_id=plan_id,
                data={"plan_id": plan_id, "state": str(plan["state"])},
            )
        txn = module_instance(self._context, "txn")
        review = module_instance(self._context, "review")
        if txn is None or review is None:
            return ApplyResult("refused", ("GARD_RECORD_INVALID",), data={"plan_id": plan_id})
        receipts = txn.receipts()
        current = self._notes_text()
        live = {str(item["path"]): str(item["hash"]) for item in current}
        texts = {str(item["path"]): str(item["text"]) for item in current}
        applied: list[dict[str, Any]] = []
        held: list[dict[str, Any]] = []
        replayed: list[dict[str, Any]] = []
        stale: list[dict[str, Any]] = []
        moved = [
            {"op_id": str(row["op_id"]), "path": str(row["source_note"])}
            for row in plan["operations"]
            if pass_receipt_for(receipts, "garden:" + str(row["op_id"])) is None
            and (
                live.get(str(row["source_note"])) != str(row["base_hash"])
                or live.get(str(row["target_note"])) != str(row["target_hash"])
            )
        ]
        if moved:
            # One moved note makes the whole plan stale: nothing is written from it.
            plan_stale = dict(plan)
            plan_stale["state"] = gd.STATE_STALE
            gd.save_plan(gd.plan_folder_for(layout.root, rules), plan_stale, self._plan_schema)
            return ApplyResult(
                "stale",
                ("GARD_STALE",),
                plan_id=plan_id,
                data={"plan_id": plan_id, "stale": [row["path"] for row in moved]},
            )
        for item in plan["operations"]:
            op = dict(item)
            op_id = str(op["op_id"])
            subject = "garden:" + op_id
            receipt = pass_receipt_for(receipts, subject)
            if receipt is not None:
                replayed.append({"op_id": op_id, "receipt_id": str(receipt.receipt_id)})
                continue
            if live.get(str(op["source_note"])) != str(op["base_hash"]) or live.get(
                str(op["target_note"])
            ) != str(op["target_hash"]):
                stale.append({"op_id": op_id, "path": str(op["source_note"])})
                continue
            case_id = str(op["case_id"])
            consent = review.authorized_decision(case_id)
            if consent is None:
                held.append({"op_id": op_id, "case_id": case_id})
                continue
            expected = gd.with_link(
                texts[str(op["source_note"])],
                str(op["source_note"]),
                str(op["target_note"]),
                rules.link_heading,
            )
            if str(op["body"]) != expected:
                # The bytes in the plan file are not the bytes the human was shown.
                stale.append({"op_id": op_id, "path": str(op["source_note"])})
                continue
            result = txn.apply_operations(
                [
                    {
                        "action": gd.ACTION_ADD_LINK,
                        "target": str(op["source_note"]),
                        "base_hash": str(op["base_hash"]),
                        "body": str(op["body"]),
                    }
                ],
                subject=subject,
                mode="reviewed",
                decision_id=str(consent.decision_id),
                case_id=case_id,
                actor=actor or "human",
            )
            if str(result.kind) != "applied":
                held.append({"op_id": op_id, "case_id": case_id, "codes": list(result.codes)})
                continue
            if case_id:
                review.force_state(case_id, "applied")
            applied.append(
                {
                    "op_id": op_id,
                    "case_id": case_id,
                    "transaction_id": str(getattr(result.transaction, "transaction_id", "")),
                    "receipt_id": str(getattr(result.receipt, "receipt_id", "")),
                }
            )
        state = gd.STATE_PARTIAL
        if stale:
            state = gd.STATE_STALE
        elif (applied or replayed) and not held:
            state = gd.STATE_APPLIED
        updated = dict(plan)
        updated["state"] = state
        try:
            gd.save_plan(gd.plan_folder_for(layout.root, rules), updated, self._plan_schema)
        except RECORD_ERRORS:
            return ApplyResult(
                "refused", ("GARD_RECORD_INVALID",), data={"plan_id": plan_id}
            )
        if stale:
            return ApplyResult(
                "stale",
                ("GARD_STALE",),
                plan_id=plan_id,
                data={"plan_id": plan_id, "stale": [str(row["path"]) for row in stale]},
            )
        codes: list[str] = []
        if applied:
            codes.append("GARD_APPLIED")
        if replayed:
            codes.append("GARD_REPLAYED")
        if held:
            codes.append("GARD_HELD")
        if not codes:
            codes.append("GARD_EMPTY")
        kind = "held"
        if applied:
            kind = "partial" if held else "applied"
        elif replayed:
            kind = "partial" if held else "replayed"
        return ApplyResult(
            kind,
            tuple(codes),
            plan_id=plan_id,
            data={
                "plan_id": plan_id,
                "applied": len(applied),
                "replayed": len(replayed),
                "held": len(held),
                "children": applied + replayed + held,
            },
        )

    # ------------------------------------------------------------------ internals

    def _plan(self, plan_id: str) -> Mapping[str, Any] | None:
        """One durable plan by id."""
        for item in self.records():
            if str(item["plan_id"]) == plan_id:
                return item
        return None

    def _extra_cap(self) -> int:
        """An operator cap on operations per plan, if configured."""
        try:
            return int(self.config.get_int("max_ops", 0))
        except CONFIG_ERRORS:
            return 0

    def _notes_text(self) -> tuple[dict[str, Any], ...]:
        """The knowledge notes with their text, title, front matter, and links."""
        layout = vault_layout(self._context)
        kmod = module_instance(self._context, "layout")
        if layout is None or kmod is None:
            return ()
        krules = kn.knowledge_rules(kmod.contract())
        rows: list[dict[str, Any]] = []
        for entry in kn.note_entries(layout, krules):
            path = str(entry["path"])
            try:
                text = (layout.root / path).read_text(encoding="utf-8")
            except OSError:
                continue
            rows.append(
                {
                    "path": path,
                    "hash": str(entry["hash"]),
                    "text": text,
                    "title": _title(text, path),
                    "fields": gd.front_matter(text),
                }
            )
        return tuple(rows)

    def _edges(self, notes: Sequence[Mapping[str, Any]]) -> Mapping[str, tuple[str, ...]]:
        """The link and lineage graph the knowledge layer already declares."""
        rules = self._rules
        layout = vault_layout(self._context)
        known = {str(item["path"]) for item in notes}
        stems = pj.stem_index([pj.NoteEntry(str(i["path"]), "", "", 0, ()) for i in notes])
        edges: dict[str, tuple[str, ...]] = {}
        for item in notes:
            path = str(item["path"])
            out: list[str] = []
            for target in _link_targets(str(item["text"])):
                if layout is None:
                    continue
                resolved = pj.resolve_link(layout, path, target, stems)
                if resolved and resolved in known:
                    out.append(resolved)
            if rules is not None:
                for declared in gd.lineage_of(item["fields"], rules.lineage_key):
                    if declared in known:
                        out.append(declared)
            edges[path] = tuple(out)
        return edges

    def _findings(
        self,
        notes: Sequence[Mapping[str, Any]],
        edges: Mapping[str, Iterable[str]],
        known: Mapping[str, Mapping[str, Any]],
        rules: gd.GardeningRules,
    ) -> tuple[dict[str, Any], ...]:
        """What gardening noticed and deliberately did not touch."""
        rows: list[dict[str, Any]] = []
        inbound: dict[str, int] = {}
        for _source, targets in edges.items():
            for target in targets:
                inbound[target] = int(inbound.get(target, 0)) + 1
        for item in notes:
            path = str(item["path"])
            if gd.is_orphan(path, inbound, edges.get(path, ()), ()):
                rows.append(
                    {"code": "GARD_ORPHAN_FOUND", "path": path, "detail": "no links, no lineage"}
                )
            if gd.synthesis_empty(str(item["text"]), rules.synthesis_heading):
                rows.append(
                    {
                        "code": "GARD_EMPTY_SYNTHESIS",
                        "path": path,
                        "detail": "the synthesis heading has no content",
                    }
                )
            if self._protected(item):
                rows.append(
                    {
                        "code": "GARD_SYNTHESIS_PROTECTED",
                        "path": path,
                        "detail": "human synthesis: the kit never authors or revises it",
                    }
                )
        if rules is not None:
            for item in notes:
                for target in gd.lineage_of(item["fields"], rules.lineage_key):
                    if target not in known:
                        rows.append(
                            {
                                "code": "GARD_LINEAGE_UNRESOLVED",
                                "path": str(item["path"]),
                                "detail": "declared lineage names " + target,
                            }
                        )
        return tuple(rows)

    def _protected(self, item: Mapping[str, Any]) -> bool:
        """Whether a note's synthesis is human-owned and therefore untouchable."""
        rules = self._rules
        if rules is None:
            return False
        return str(item["fields"].get("synthesis", "")) == rules.protected_synthesis

    def _operation(
        self,
        known: Mapping[str, Mapping[str, Any]],
        source_note: str,
        target_note: str,
        source: str,
        why: str,
        rules: gd.GardeningRules,
    ) -> dict[str, Any] | None:
        """One allowlisted add_link operation, with the post-bytes it would write."""
        left = known.get(source_note)
        right = known.get(target_note)
        if left is None or right is None:
            return None
        body = gd.with_link(str(left["text"]), source_note, target_note, rules.link_heading)
        if body == str(left["text"]):
            return None
        return {
            "op_id": gd.op_id_for(source_note, target_note),
            "action": gd.ACTION_ADD_LINK,
            "source_note": source_note,
            "target_note": target_note,
            "source": source,
            "why": why,
            "base_hash": str(left["hash"]),
            "target_hash": str(right["hash"]),
            "body": body,
            "case_id": "",
        }

    def _open_case(self, rules: gd.GardeningRules, op: Mapping[str, Any]) -> str:
        """Put one operation to Review, on its own."""
        review = module_instance(self._context, "review")
        if review is None:
            return ""
        detail = {
            "op": str(op["op_id"]),
            "from": str(op["source_note"]),
            "to": str(op["target_note"]),
            "source": str(op["source"]),
            "why": str(op["why"]),
        }
        digest = hashlib.sha256(json.dumps(detail, sort_keys=True).encode("utf-8")).hexdigest()
        report = bundle_report(self._context)
        opened = review.open(
            rules.case_kind,
            str(op["source_note"]),
            "GARD_HELD",
            (
                Evidence(
                    kind="hash",
                    hash=digest,
                    locator=str(op["source_note"]),
                    detail="; ".join(f"{key}={value}" for key, value in detail.items()),
                ),
            ),
            CaseBase(bundle_fingerprint=report.fingerprint if report else ""),
        )
        return str(opened.case_id)

    # ------------------------------------------------------------------ hooks

    def diagnostics(self) -> tuple[DiagnosticCheck, ...]:
        """Report the garden posture, the findings that need a human, and broken plans."""
        rules = self._rules
        if rules is None:
            return (
                DiagnosticCheck(
                    name="garden-contract",
                    message="the gardening contract is unreadable",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Restore contracts/gardening.json and re-pin the bundle.",
                    module=self.name,
                ),
            )
        checks: list[DiagnosticCheck] = []
        broken = self.broken()
        if broken:
            checks.append(
                DiagnosticCheck(
                    name="garden-records",
                    message="garden plans break their contract: " + ", ".join(broken),
                    severity=DiagnosticSeverity.ERROR,
                    hint="Report it: the garden ledger is a contract failure.",
                    module=self.name,
                )
            )
        rows = [dict(item) for item in self.records()]
        held = [
            str(finding["path"])
            for item in rows
            for finding in item["findings"]
            if str(finding["code"])
            in ("GARD_CYCLE_HELD", "GARD_LINEAGE_UNRESOLVED", "GARD_EMPTY_SYNTHESIS")
        ]
        if held:
            checks.append(
                DiagnosticCheck(
                    name="garden-findings",
                    message=(
                        "gardening is holding work for a human: "
                        + ", ".join(sorted(set(held)))
                    ),
                    severity=DiagnosticSeverity.WARNING,
                    hint="Gardening never repairs a cycle, a lineage, or a synthesis by itself.",
                    module=self.name,
                )
            )
        stale = [str(item["plan_id"]) for item in rows if str(item["state"]) == gd.STATE_STALE]
        if stale:
            checks.append(
                DiagnosticCheck(
                    name="garden-stale",
                    message=(
                        "garden plans went stale against the knowledge layer: "
                        + ", ".join(stale)
                    ),
                    severity=DiagnosticSeverity.WARNING,
                    hint="Plan again; the delta is recomputed from live notes.",
                    module=self.name,
                )
            )
        checks.append(
            DiagnosticCheck(
                name="garden-posture",
                message=(
                    str(len(rows))
                    + " garden plan(s), "
                    + str(sum(len(list(item["operations"])) for item in rows))
                    + " proposed operation(s), "
                    + str(sum(len(list(item["findings"])) for item in rows))
                    + " finding(s)"
                ),
                severity=DiagnosticSeverity.INFO,
                hint="Every garden child is decided and applied on its own.",
                module=self.name,
            )
        )
        return tuple(checks)

    def health(self) -> dict[str, Any]:
        """Extend the lifecycle block with what an operator needs about gardening."""
        rows = [dict(item) for item in self.records()]
        return {
            "plans": len(rows),
            "operations": sum(len(list(item["operations"])) for item in rows),
            "findings": sum(len(list(item["findings"])) for item in rows),
            "stale": len([item for item in rows if str(item["state"]) == gd.STATE_STALE]),
            "broken": len(self.broken()),
        }

    def register_cli(self, surface: CliSurface) -> None:
        """Publish kdx garden."""
        surface.add_command(
            CliCommand(
                name="garden",
                outcome_codes=OUTCOME_CODES,
                help=(
                    "Gardening: explicit delta-driven link work that enters Review as "
                    "independently decidable children."
                ),
                module_name=self.name,
                subcommands=(
                    CliCommand(
                        name="status",
                        help="Report the garden posture and the pinned bounds.",
                        module_name=self.name,
                        handler=_gardening_status_command,
                        args=_json_args(),
                    ),
                    CliCommand(
                        name="plan",
                        help=(
                            "Compute the delta, or take one explicit operation, and record a plan."
                        ),
                        module_name=self.name,
                        handler=_gardening_plan_command,
                        args=_plan_args(),
                    ),
                    CliCommand(
                        name="propose",
                        help="Open one Review case per operation.",
                        module_name=self.name,
                        handler=_gardening_propose_command,
                        args=_plan_args(),
                    ),
                    CliCommand(
                        name="children",
                        help="Read each operation's Review child and its state.",
                        module_name=self.name,
                        handler=_gardening_children_command,
                        args=_plan_id_args(),
                    ),
                    CliCommand(
                        name="apply",
                        help="Apply each decided child through the transaction spine.",
                        module_name=self.name,
                        handler=_gardening_apply_command,
                        args=_plan_id_args(),
                    ),
                    CliCommand(
                        name="lineage",
                        help="Report declared lineage and what does not resolve.",
                        module_name=self.name,
                        handler=_gardening_lineage_command,
                        args=_json_args(),
                    ),
                ),
            )
        )


def _title(text: str, path: str) -> str:
    """The note title: its first heading, or its file stem."""
    for line in str(text).split(NL):
        if line.startswith("# "):
            return line[2:].strip()
    return Path(path).stem


def _link_targets(text: str) -> tuple[str, ...]:
    """The markdown link targets written in a note, in order."""
    rows: list[str] = []
    index = 0
    body = str(text)
    while True:
        open_at = body.find("](", index)
        if open_at < 0:
            break
        close_at = body.find(")", open_at + 2)
        if close_at < 0:
            break
        rows.append(body[open_at + 2 : close_at].strip())
        index = close_at
    return tuple(rows)


def _stamps() -> dict[str, str]:
    """Every durable record carries the kit, schema, protocol, and policy versions."""
    from assay_wiki.version import stamps

    return dict(stamps())


def _module(request: CliRequest) -> Any:
    """Return the gardening module through the registry, or None."""
    return module_instance(request.context, "gardening")


def _outcome(
    request: CliRequest, verdict: str, band: int, codes: tuple[str, ...], data: Mapping[str, Any]
) -> int:
    """Render one gardening outcome in the shared envelope."""
    registry = reason_registry(request.context)
    details = tuple(detail_or_plain(registry, code) for code in codes)
    return emit(
        Outcome(verdict=verdict, band=band, details=details, data=dict(data)),
        as_json=bool(request.flag("as_json")),
    )


def _missing(request: CliRequest) -> int:
    """Answer when the module is not loaded."""
    return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})


def _gardening_status_command(request: CliRequest) -> int:
    """Report the garden posture."""
    module = _module(request)
    if module is None:
        return _missing(request)
    status = module.status()
    kind = str(status["kind"])
    return _outcome(
        request, kind, READ_CODES[kind], tuple(status["codes"]), dict(status["data"])
    )


def _gardening_plan_command(request: CliRequest) -> int:
    """Plan the delta, or one explicit operation."""
    module = _module(request)
    if module is None:
        return _missing(request)
    source_note = str(request.option("source_note", ""))
    target_note = str(request.option("target_note", ""))
    explicit: list[Mapping[str, Any]] | None = None
    if source_note or target_note:
        explicit = [
            {
                "source_note": source_note,
                "target_note": target_note,
                "source": str(request.option("source", NO_SOURCE)),
                "why": str(request.option("why", "")),
            }
        ]
    result = module.plan(explicit=explicit, actor=acting_user(request, DEFAULT_ACTOR))
    return _outcome(request, result.kind, PLAN_CODES[result.kind], result.codes, result.data)


def _gardening_propose_command(request: CliRequest) -> int:
    """Open the children."""
    module = _module(request)
    if module is None:
        return _missing(request)
    result = module.propose(str(request.option("plan_id", "")))
    return _outcome(request, result.kind, PROPOSE_CODES[result.kind], result.codes, result.data)


def _gardening_children_command(request: CliRequest) -> int:
    """Read the children of one plan."""
    module = _module(request)
    if module is None:
        return _missing(request)
    if module.broken():
        return _outcome(
            request,
            "refused",
            READ_CODES["refused"],
            ("GARD_RECORD_INVALID",),
            {"broken": list(module.broken())},
        )
    report = module.children(str(request.option("plan_id", "")))
    kind = str(report["kind"])
    return _outcome(
        request, kind, READ_CODES[kind], tuple(report["codes"]), dict(report["data"])
    )


def _gardening_apply_command(request: CliRequest) -> int:
    """Apply the decided children."""
    module = _module(request)
    if module is None:
        return _missing(request)
    result = module.apply(
        str(request.option("plan_id", "")), actor=acting_user(request, DEFAULT_ACTOR)
    )
    return _outcome(request, result.kind, APPLY_CODES[result.kind], result.codes, result.data)


def _gardening_lineage_command(request: CliRequest) -> int:
    """Report declared lineage."""
    module = _module(request)
    if module is None:
        return _missing(request)
    report = module.lineage()
    kind = str(report["kind"])
    return _outcome(
        request, kind, READ_CODES[kind], tuple(report["codes"]), dict(report["data"])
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


def _plan_id_args() -> tuple[CliArgument, ...]:
    """The plan one command acts on."""
    return (
        *_json_args(),
        CliArgument(
            ("plan_id",),
            dest="plan_id",
            metavar="PLAN_ID",
            nargs="?",
            default="",
            help="the garden plan to act on",
        ),
        CliArgument(
            ("--actor",),
            dest="actor",
            metavar="NAME",
            help="who is applying it",
            type="str",
            default=DEFAULT_ACTOR,
        ),
    )


def _plan_args() -> tuple[CliArgument, ...]:
    """The delta, or the one explicit operation to plan."""
    return (
        *_plan_id_args(),
        CliArgument(
            ("--source-note",),
            dest="source_note",
            metavar="PATH",
            help="the knowledge note that would gain the link",
            type="str",
            default="",
        ),
        CliArgument(
            ("--target-note",),
            dest="target_note",
            metavar="PATH",
            help="the knowledge note the link points at",
            type="str",
            default="",
        ),
        CliArgument(
            ("--source",),
            dest="source",
            metavar="SOURCE",
            help="the source that justifies the connection; mandatory",
            type="str",
            default=NO_SOURCE,
        ),
        CliArgument(
            ("--why",),
            dest="why",
            metavar="TEXT",
            help="the reason the link should exist; mandatory",
            type="str",
            default="",
        ),
    )


MODULE = GardeningModule()
