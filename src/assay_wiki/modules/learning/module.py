"""learning: slow guidance rebuilt from reviewed decisions, never self-authorized.

One reviewed decision changes nothing. A candidate needs the pinned minimum of reviewed
decisions, hash-verified replay fixtures, a Review case of its own, and a distinct guarded
activation: a zero-write preview, then the exact plan id from that preview, then explicit
confirmation. Guidance lives only in the editorial contract, cites the change that wrote
it, and may preserve or tighten authority but never widen it. Undo is compensation. The
layer is dormant by default: disabled, it is not loaded.
"""

from __future__ import annotations

import hashlib
import json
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

from assay_wiki.contract.exitbands import OUTCOME_CODES, ExitBand
from assay_wiki.contract.validate import load_schema, validate_payload
from assay_wiki.domain import learning as lr
from assay_wiki.domain.actors import acting_user
from assay_wiki.domain.assignment import editorial_path, read_editorial
from assay_wiki.domain.cases import CaseBase, Evidence
from assay_wiki.domain.fsio import atomic_write_bytes, atomic_write_text
from assay_wiki.domain.ids import NEVER_THERE, id_path
from assay_wiki.domain.jsonio import loads as json_loads
from assay_wiki.domain.reasons import Outcome
from assay_wiki.domain.services import (
    bundle_report,
    contract_dir_of,
    module_instance,
    reason_registry,
    vault_layout,
)
from assay_wiki.errors import CONFIG_ERRORS, RECORD_ERRORS
from assay_wiki.presentation import detail_or_plain, emit

DEFAULT_ACTOR: str = ""
NO_PLAN: str = ""

EMITTED_CODES: tuple[str, ...] = lr.EMITTED_CODES

PROPOSE_CODES: Mapping[str, int] = {
    "queued": 31,
    "nothing": 10,
    "refused": int(ExitBand.VALIDATION_FAILED),
}
ACTIVATE_CODES: Mapping[str, int] = {
    "activated": int(ExitBand.DONE),
    "replay": 10,
    "preview": 31,
    "stale": 40,
    "refused": int(ExitBand.VALIDATION_FAILED),
}
UNDO_CODES: Mapping[str, int] = {
    "restored": int(ExitBand.DONE),
    "nothing": 10,
    "conflict": 41,
    "refused": int(ExitBand.VALIDATION_FAILED),
}
REJECT_CODES: Mapping[str, int] = {
    "rejected": int(ExitBand.DONE),
    "nothing": 10,
    "refused": int(ExitBand.VALIDATION_FAILED),
}
READ_CODES: Mapping[str, int] = {
    "ok": int(ExitBand.DONE),
    "listed": int(ExitBand.DONE),
    "empty": 10,
    "refused": int(ExitBand.VALIDATION_FAILED),
}


@dataclass(frozen=True, slots=True)
class ChangeResult:
    """What proposing or rejecting a learning change did."""

    kind: str
    codes: tuple[str, ...]
    change_id: str = ""
    case_id: str = ""
    data: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ActivateResult:
    """What previewing or activating a learning change did."""

    kind: str
    codes: tuple[str, ...]
    change_id: str = ""
    plan_id: str = ""
    data: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class UndoResult:
    """What undoing an activation did."""

    kind: str
    codes: tuple[str, ...]
    change_id: str = ""
    data: Mapping[str, Any] = field(default_factory=dict)


class LearningModule(Module):
    """The slow learning loop: evidence, a candidate, Review, and a guarded activation."""

    name = "learning"
    description = (
        "Slow learning: guidance rebuilt from immutable reviewed decisions with hash-"
        "verified replay fixtures, held in Review, and activated only through a distinct "
        "guarded step that can never widen authority."
    )
    version = "0.8.1"

    def __init__(self) -> None:
        super().__init__()
        self._context: CoreContext | None = None
        self._rules: lr.LearningRules | None = None
        self._change_schema: Mapping[str, Any] | None = None
        self._editorial_schema: Mapping[str, Any] | None = None

    def init(self, context: CoreContext) -> None:
        super().init(context)
        self._context = context
        self._rules = None
        self._change_schema = None
        self._editorial_schema = None
        contract_dir = contract_dir_of(context)
        if contract_dir is not None:
            self._rules = lr.learning_rules(contract_dir)
            self._change_schema = load_schema(contract_dir, lr.CHANGE_SCHEMA)
            self._editorial_schema = load_schema(contract_dir, "schemas/editorial.schema.json")

    def on_config_reload(self, config: ScopedConfig) -> None:
        self.init(self.require_context())

    def config_schema(self) -> ConfigSchema:
        """The one switch this module reads; every bound lives in the contract."""
        return ConfigSchema(
            module=self.name,
            fields=(
                ConfigField(
                    "target",
                    ConfigKind.STR,
                    lr.TARGET_GUIDANCE,
                    description=(
                        "the learning target this module may change; it must be allowlisted"
                    ),
                ),
            ),
        )

    def rules(self) -> lr.LearningRules | None:
        """The pinned learning contract."""
        return self._rules

    def set_rules(self, rules: lr.LearningRules | None) -> None:
        """Swap the contract view, so a published bound can be exercised in tests."""
        self._rules = rules

    def target(self) -> str:
        """The configured learning target."""
        try:
            return str(self.config.get("target", lr.TARGET_GUIDANCE))
        except CONFIG_ERRORS:
            return lr.TARGET_GUIDANCE

    def folder(self) -> Path:
        """The durable learning change ledger."""
        layout = vault_layout(self._context)
        rules = self._rules
        if layout is None or rules is None:
            return Path(NEVER_THERE)
        return lr.change_folder_for(layout.root, rules)

    # ------------------------------------------------------------------ reading

    def changes(self) -> tuple[Mapping[str, Any], ...]:
        """The durable change records that satisfy their contract."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None or self._change_schema is None:
            return ()
        found, _broken = lr.read_changes(
            lr.change_folder_for(layout.root, rules), self._change_schema
        )
        return found

    def broken(self) -> tuple[str, ...]:
        """Change files that broke their pinned schema."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None or self._change_schema is None:
            return ()
        _found, bad = lr.read_changes(lr.change_folder_for(layout.root, rules), self._change_schema)
        return bad

    def guidance(self) -> Mapping[str, Any]:
        """The guidance in force, each entry citing the change that wrote it."""
        editorial = self._editorial()
        if editorial is None:
            return {"kind": "refused", "codes": ("LEARN_RECORD_INVALID",), "data": {}}
        payload, _fresh = editorial
        rows = [dict(row) for row in lr.guidance_of(payload)]
        kind = "listed" if rows else "empty"
        codes = ("LEARN_GUIDANCE_LISTED",) if rows else ("LEARN_EMPTY",)
        return {"kind": kind, "codes": codes, "data": {"entries": rows, "total": len(rows)}}

    def status(self) -> Mapping[str, Any]:
        """The learning posture: guidance in force, candidates, and the pinned minimum."""
        rules = self._rules
        if rules is None:
            return {"kind": "refused", "codes": ("CONTRACT_MISSING",), "data": {}}
        if self.broken():
            return {"kind": "refused", "codes": ("LEARN_RECORD_INVALID",), "data": {}}
        editorial = self._editorial()
        if editorial is None:
            return {"kind": "refused", "codes": ("LEARN_RECORD_INVALID",), "data": {}}
        payload, _fresh = editorial
        rows = [dict(row) for row in lr.guidance_of(payload)]
        changes = [dict(item) for item in self.changes()]
        data = {
            "guidance": len(rows),
            "changes": len(changes),
            "candidates": len(
                [item for item in changes if str(item["state"]) == lr.STATE_PROPOSED]
            ),
            "stale": len([item for item in changes if str(item["state"]) == lr.STATE_STALE]),
            "min_reviewed_decisions": rules.min_reviewed_decisions,
            "max_guidance_entries": rules.max_guidance_entries,
            "targets": list(rules.targets),
        }
        if not rows and not changes:
            return {"kind": "empty", "codes": ("LEARN_EMPTY",), "data": data}
        return {"kind": "ok", "codes": ("LEARN_READY", "LEARN_GUIDANCE_LISTED"), "data": data}

    # ------------------------------------------------------------------ actions

    def propose(
        self, text: str, decision_ids: Sequence[str], *, actor: str = DEFAULT_ACTOR
    ) -> ChangeResult:
        """Turn reviewed decisions into one candidate change, and put it to Review."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None or self._change_schema is None:
            return ChangeResult("refused", ("CONTRACT_MISSING",), data={})
        clean = " ".join(text.split())
        if not clean or len(clean) > rules.max_text_chars:
            return ChangeResult(
                "refused",
                ("LEARN_RECORD_INVALID",),
                data={"limit": rules.max_text_chars, "chars": len(clean)},
            )
        target = self.target()
        if target not in rules.targets:
            return ChangeResult("refused", ("LEARN_TARGET_REFUSED",), data={"target": target})
        if lr.widening(rules, clean):
            return ChangeResult(
                "refused", ("LEARN_AUTHORITY_WIDENING",), data={"target": target, "text": clean}
            )
        wanted = [str(item) for item in decision_ids]
        if len(set(wanted)) != len(wanted):
            return ChangeResult(
                "refused", ("LEARN_DECISION_NOT_REVIEWED",), data={"decisions": wanted}
            )
        resolved = self._resolve(wanted)
        if isinstance(resolved, ChangeResult):
            return resolved
        fixtures = list(resolved)
        cases = {str(row["case_id"]) for row in fixtures}
        if (
            len(fixtures) < rules.min_reviewed_decisions
            or len(cases) < rules.min_reviewed_decisions
        ):
            return ChangeResult(
                "nothing",
                ("LEARN_INSUFFICIENT_EVIDENCE",),
                data={
                    "decisions": len(fixtures),
                    "cases": len(cases),
                    "minimum": rules.min_reviewed_decisions,
                },
            )
        for item in self.changes():
            if str(item["state"]) in (lr.STATE_REJECTED, lr.STATE_STALE):
                continue  # a finished attempt is history, not a reason to refuse a new one
            if sorted(str(row["decision_id"]) for row in item["fixtures"]) == sorted(wanted):
                return ChangeResult(
                    "nothing",
                    ("LEARN_DUPLICATE",),
                    change_id=str(item["change_id"]),
                    case_id=str(item["case_id"]),
                    data={"change_id": str(item["change_id"]), "case_id": str(item["case_id"])},
                )
        change_id = lr.change_id_for(target, clean, wanted)
        case_id = self._open_case(rules, target, change_id, clean, wanted)
        if not case_id:
            return ChangeResult("refused", ("LEARN_HELD",), data={"change_id": change_id})
        change = {
            "schema_version": "1",
            "change_id": change_id,
            "target": target,
            "text": clean,
            "fixtures": fixtures,
            "case_id": case_id,
            "state": lr.STATE_PROPOSED,
            "plan_id": "",
            "previous_hash": "",
            "after_hash": "",
            "previous_text": "",
            "actor": actor or "unknown",
            "stamps": _stamps(),
        }
        try:
            lr.save_change(lr.change_folder_for(layout.root, rules), change, self._change_schema)
        except RECORD_ERRORS:
            return ChangeResult("refused", ("LEARN_RECORD_INVALID",), data={"change_id": change_id})
        return ChangeResult(
            "queued",
            ("LEARN_PROPOSED", "LEARN_HELD"),
            change_id=change_id,
            case_id=case_id,
            data={
                "change_id": change_id,
                "case_id": case_id,
                "decisions": wanted,
                "text": clean,
                "target": target,
            },
        )

    def activate(
        self,
        change_id: str,
        *,
        plan: str = NO_PLAN,
        confirmed: bool = False,
        actor: str = DEFAULT_ACTOR,
    ) -> ActivateResult:
        """Preview a guarded activation, or carry it out against the exact plan id."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None or self._change_schema is None:
            return ActivateResult("refused", ("CONTRACT_MISSING",), data={"change_id": change_id})
        change = self._change(change_id)
        if change is None:
            return ActivateResult(
                "refused", ("LEARN_CHANGE_UNKNOWN",), data={"change_id": change_id}
            )
        state = str(change["state"])
        expected = lr.change_id_for(
            str(change["target"]),
            str(change["text"]),
            [str(row["decision_id"]) for row in change["fixtures"]],
        )
        if state != lr.STATE_ACTIVATED and expected != change_id:
            # The record no longer says what was proposed and reviewed.
            return ActivateResult(
                "refused", ("LEARN_RECORD_INVALID",), data={"change_id": change_id}
            )
        if state == lr.STATE_PROPOSED and lr.widening(rules, str(change["text"])):
            return ActivateResult(
                "refused", ("LEARN_AUTHORITY_WIDENING",), data={"change_id": change_id}
            )
        if state == lr.STATE_ACTIVATED:
            return ActivateResult(
                "replay",
                ("LEARN_ALREADY_ACTIVATED",),
                change_id=change_id,
                plan_id=str(change["plan_id"]),
                data={"change_id": change_id, "guidance": str(change["text"])},
            )
        if state == lr.STATE_REJECTED:
            return ActivateResult(
                "refused", ("LEARN_REJECTED",), data={"change_id": change_id, "state": state}
            )
        if not self._fixtures_current(change):
            self._mark_stale(layout, rules, change)
            return ActivateResult(
                "stale",
                ("LEARN_FIXTURE_STALE",),
                change_id=change_id,
                data={"change_id": change_id, "fixtures": len(list(change["fixtures"]))},
            )
        editorial = self._editorial()
        if editorial is None:
            return ActivateResult(
                "refused", ("LEARN_RECORD_INVALID",), data={"change_id": change_id}
            )
        payload, _fresh = editorial
        current = self._editorial_hash()
        count = len(list(lr.guidance_of(payload)))
        if count >= rules.max_guidance_entries:
            return ActivateResult(
                "refused",
                ("LEARN_GUIDANCE_FULL",),
                change_id=change_id,
                data={"limit": rules.max_guidance_entries, "guidance": count},
            )
        if not self._case_approved(str(change["case_id"])):
            return ActivateResult(
                "refused",
                ("LEARN_UNDECIDED",),
                change_id=change_id,
                data={"change_id": change_id, "case_id": str(change["case_id"])},
            )
        plan_id = lr.plan_id_for(change_id, current, count)
        if not plan:
            self._save_plan(layout, rules, plan_id, change_id, current, count)
            return ActivateResult(
                "preview",
                ("LEARN_PLAN_REQUIRED",),
                change_id=change_id,
                plan_id=plan_id,
                data={
                    "change_id": change_id,
                    "plan_id": plan_id,
                    "editorial_hash": current,
                    "guidance": count,
                    "writes": 1,
                },
            )
        stored = self._load_plan(layout, rules, plan)
        if (
            stored is None
            or str(stored.get("change_id", "")) != change_id
            or str(stored.get("editorial_hash", "")) != current
            or int(stored.get("guidance", -1)) != count
        ):
            return ActivateResult(
                "stale",
                ("LEARN_PLAN_STALE",),
                change_id=change_id,
                plan_id=plan,
                data={"change_id": change_id, "plan_id": plan, "editorial_hash": current},
            )
        if not confirmed:
            return ActivateResult(
                "refused",
                ("LEARN_UNCONFIRMED",),
                change_id=change_id,
                plan_id=plan,
                data={"change_id": change_id, "plan_id": plan},
            )
        path = self._editorial_file()
        if path is None:
            return ActivateResult(
                "refused", ("LEARN_RECORD_INVALID",), data={"change_id": change_id}
            )
        previous = path.read_bytes().decode("utf-8") if path.is_file() else ""
        merged = lr.with_guidance(
            payload, {"text": str(change["text"]), "source_decision": change_id}
        )
        if self._editorial_schema is not None and validate_payload(merged, self._editorial_schema):
            return ActivateResult(
                "refused", ("LEARN_RECORD_INVALID",), data={"change_id": change_id}
            )
        rendered = json.dumps(merged, indent=2, sort_keys=True) + chr(10)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(path, rendered)
        except OSError:
            return ActivateResult(
                "refused", ("LEARN_RECORD_INVALID",), data={"change_id": change_id}
            )
        review = module_instance(self._context, "review")
        if review is not None:
            review.force_state(str(change["case_id"]), "applied")
        updated = dict(change)
        updated["state"] = lr.STATE_ACTIVATED
        updated["plan_id"] = plan
        updated["previous_hash"] = (
            hashlib.sha256(previous.encode("utf-8")).hexdigest() if previous else ""
        )
        updated["after_hash"] = hashlib.sha256(rendered.encode("utf-8")).hexdigest()
        updated["previous_text"] = previous
        try:
            lr.save_change(lr.change_folder_for(layout.root, rules), updated, self._change_schema)
        except RECORD_ERRORS:
            return ActivateResult(
                "refused", ("LEARN_RECORD_INVALID",), data={"change_id": change_id}
            )
        self._prune_plans(layout, rules, plan)
        return ActivateResult(
            "activated",
            ("LEARN_ACTIVATED",),
            change_id=change_id,
            plan_id=plan,
            data={
                "change_id": change_id,
                "plan_id": plan,
                "path": str(path.relative_to(layout.root)),
                "guidance": count + 1,
                "actor": actor or "unknown",
            },
        )

    def reject(self, change_id: str, *, actor: str = DEFAULT_ACTOR) -> ChangeResult:
        """Reject a candidate on its own Review case."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None or self._change_schema is None:
            return ChangeResult("refused", ("CONTRACT_MISSING",), data={"change_id": change_id})
        change = self._change(change_id)
        if change is None:
            return ChangeResult("refused", ("LEARN_CHANGE_UNKNOWN",), data={"change_id": change_id})
        if str(change["state"]) == lr.STATE_REJECTED:
            return ChangeResult(
                "nothing",
                ("LEARN_REJECTED",),
                change_id=change_id,
                case_id=str(change["case_id"]),
                data={"change_id": change_id},
            )
        review = module_instance(self._context, "review")
        if review is None:
            return ChangeResult("refused", ("LEARN_HELD",), data={"change_id": change_id})
        taken = review.decide(
            str(change["case_id"]),
            action="reject",
            actor=actor,
            note="learning change " + change_id + " rejected",
        )
        if str(getattr(taken, "kind", "")) not in ("recorded", "replay"):
            return ChangeResult(
                "refused",
                ("LEARN_HELD",),
                change_id=change_id,
                data={"change_id": change_id, "codes": list(getattr(taken, "codes", ()))},
            )
        review.force_state(str(change["case_id"]), "closed")
        updated = dict(change)
        updated["state"] = lr.STATE_REJECTED
        try:
            lr.save_change(lr.change_folder_for(layout.root, rules), updated, self._change_schema)
        except RECORD_ERRORS:
            return ChangeResult("refused", ("LEARN_RECORD_INVALID",), data={"change_id": change_id})
        return ChangeResult(
            "rejected",
            ("LEARN_REJECTED",),
            change_id=change_id,
            case_id=str(change["case_id"]),
            data={"change_id": change_id, "case_id": str(change["case_id"])},
        )

    def undo(self, change_id: str, *, actor: str = DEFAULT_ACTOR) -> UndoResult:
        """Compensate an activation: restore the recorded previous bytes, or refuse."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None or self._change_schema is None:
            return UndoResult("refused", ("CONTRACT_MISSING",), data={"change_id": change_id})
        change = self._change(change_id)
        if change is None:
            return UndoResult("refused", ("LEARN_CHANGE_UNKNOWN",), data={"change_id": change_id})
        if str(change["state"]) != lr.STATE_ACTIVATED:
            return UndoResult(
                "nothing",
                ("LEARN_NOT_ACTIVATED",),
                change_id=change_id,
                data={"change_id": change_id, "state": str(change["state"])},
            )
        path = self._editorial_file()
        if path is None or not path.is_file():
            return UndoResult(
                "conflict",
                ("LEARN_UNDO_CONFLICT",),
                change_id=change_id,
                data={"change_id": change_id, "reason": "the editorial contract is gone"},
            )
        live = hashlib.sha256(path.read_bytes()).hexdigest()
        if live != str(change["after_hash"]):
            return UndoResult(
                "conflict",
                ("LEARN_UNDO_CONFLICT",),
                change_id=change_id,
                data={
                    "change_id": change_id,
                    "live_hash": live,
                    "expected_hash": str(change["after_hash"]),
                },
            )
        previous = str(change["previous_text"])
        try:
            if previous:
                atomic_write_bytes(path, previous.encode("utf-8"))
            else:
                path.unlink()
        except OSError:
            return UndoResult(
                "conflict",
                ("LEARN_UNDO_CONFLICT",),
                change_id=change_id,
                data={
                    "change_id": change_id,
                    "reason": "the editorial bytes could not be restored",
                },
            )
        updated = dict(change)
        updated["state"] = lr.STATE_PROPOSED
        updated["plan_id"] = ""
        updated["previous_hash"] = ""
        updated["after_hash"] = ""
        updated["previous_text"] = ""
        try:
            lr.save_change(lr.change_folder_for(layout.root, rules), updated, self._change_schema)
        except RECORD_ERRORS:
            return UndoResult(
                "conflict",
                ("LEARN_UNDO_CONFLICT",),
                change_id=change_id,
                data={"change_id": change_id},
            )
        review = module_instance(self._context, "review")
        if review is not None:
            review.force_state(str(change["case_id"]), "decided")
        return UndoResult(
            "restored",
            ("LEARN_UNDO_RESTORED",),
            change_id=change_id,
            data={
                "change_id": change_id,
                "path": str(path.relative_to(layout.root)),
                "actor": actor or "unknown",
            },
        )

    # ------------------------------------------------------------------ internals

    def _resolve(self, decision_ids: Sequence[str]) -> tuple[dict[str, Any], ...] | ChangeResult:
        """Freeze each named decision as a hash-verified fixture."""
        review = module_instance(self._context, "review")
        decisions_folder = review.decisions_folder() if review is not None else None
        cases_folder = review.folder() if review is not None else None
        if decisions_folder is None or cases_folder is None:
            return ChangeResult("refused", ("CONTRACT_MISSING",), data={})
        rules = self._rules
        by_id = {str(item.decision_id): item for item in review.decisions()}
        rows: list[dict[str, Any]] = []
        for decision_id in decision_ids:
            found = by_id.get(decision_id)
            if found is None:
                return ChangeResult(
                    "refused", ("LEARN_DECISION_UNKNOWN",), data={"decision_id": decision_id}
                )
            if rules is not None and str(found.action) not in rules.accepted_actions:
                return ChangeResult(
                    "refused",
                    ("LEARN_DECISION_NOT_REVIEWED",),
                    data={"decision_id": decision_id, "action": str(found.action)},
                )
            case = review.case(str(found.case_id))
            if case is None:
                return ChangeResult(
                    "refused",
                    ("LEARN_DECISION_UNKNOWN",),
                    data={"decision_id": decision_id, "case_id": str(found.case_id)},
                )
            rows.append(
                lr.fixture_for(
                    decision_id,
                    id_path(decisions_folder, decision_id),
                    str(found.case_id),
                    id_path(cases_folder, str(found.case_id)),
                    str(case.issue_fingerprint),
                    int(case.revision),
                    str(found.action),
                    str(found.decided_at),
                )
            )
        return tuple(rows)

    def _change(self, change_id: str) -> Mapping[str, Any] | None:
        """One durable change record by id."""
        for item in self.changes():
            if str(item["change_id"]) == change_id:
                return item
        return None

    def _fixtures_current(self, change: Mapping[str, Any]) -> bool:
        """Whether every fixture still matches the durable ledger, byte for byte."""
        review = module_instance(self._context, "review")
        decisions_folder = review.decisions_folder() if review is not None else None
        cases_folder = review.folder() if review is not None else None
        if decisions_folder is None or cases_folder is None:
            return False
        for row in change["fixtures"]:
            item = dict(row)
            if not lr.fixture_matches(
                item,
                id_path(decisions_folder, str(item["decision_id"])),
                id_path(cases_folder, str(item["case_id"])),
            ):
                return False
        return True

    def _case_approved(self, case_id: str) -> bool:
        """Whether a human has approved this change on its own case."""
        rules = self._rules
        review = module_instance(self._context, "review")
        if review is None or rules is None:
            return False
        for item in review.decisions():
            if str(item.case_id) != case_id:
                continue
            if str(item.action) in rules.accepted_actions:
                return True
        return False

    def _mark_stale(self, layout: Any, rules: lr.LearningRules, change: Mapping[str, Any]) -> None:
        """Record that the evidence behind a candidate no longer stands."""
        if self._change_schema is None:
            return
        updated = dict(change)
        updated["state"] = lr.STATE_STALE
        try:
            lr.save_change(lr.change_folder_for(layout.root, rules), updated, self._change_schema)
        except RECORD_ERRORS:
            return

    def _editorial(self) -> tuple[Mapping[str, Any], bool] | None:
        """The editorial contract, or the built-in defaults."""
        layout = vault_layout(self._context)
        if layout is None or self._editorial_schema is None:
            return None
        try:
            return read_editorial(
                editorial_path(layout.root, layout.durable_dir), self._editorial_schema
            )
        except RECORD_ERRORS:
            return None

    def _editorial_file(self) -> Path | None:
        """The durable editorial contract file."""
        layout = vault_layout(self._context)
        if layout is None:
            return None
        return editorial_path(layout.root, layout.durable_dir)

    def _editorial_hash(self) -> str:
        """Hash the editorial contract exactly as it stands, defaults included."""
        path = self._editorial_file()
        if path is None:
            return ""
        if path.is_file():
            return hashlib.sha256(path.read_bytes()).hexdigest()
        editorial = self._editorial()
        payload = editorial[0] if editorial is not None else {}
        return hashlib.sha256(json.dumps(dict(payload), sort_keys=True).encode("utf-8")).hexdigest()

    def _save_plan(
        self,
        layout: Any,
        rules: lr.LearningRules,
        plan_id: str,
        change_id: str,
        current: str,
        count: int,
    ) -> None:
        """Write the disposable preview plan that binds a preview to its apply."""
        folder = lr.plan_folder_for(layout.root, rules)
        folder.mkdir(parents=True, exist_ok=True)
        payload = {
            "plan_id": plan_id,
            "change_id": change_id,
            "editorial_hash": current,
            "guidance": count,
            "stamps": _stamps(),
        }
        atomic_write_text(
            id_path(folder, plan_id),
            json.dumps(payload, indent=2, sort_keys=True) + chr(10),
        )

    def _load_plan(
        self, layout: Any, rules: lr.LearningRules, plan_id: str
    ) -> Mapping[str, Any] | None:
        """Read one disposable preview plan."""
        path = id_path(lr.plan_folder_for(layout.root, rules), plan_id)
        if not path.is_file():
            return None
        try:
            payload = json_loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return payload if isinstance(payload, dict) else None

    def _prune_plans(self, layout: Any, rules: lr.LearningRules, plan_id: str) -> None:
        """A consumed plan stops being previewable."""
        path = id_path(lr.plan_folder_for(layout.root, rules), plan_id)
        if path.is_file():
            path.unlink()

    def _open_case(
        self,
        rules: lr.LearningRules,
        target: str,
        change_id: str,
        text: str,
        decision_ids: Sequence[str],
    ) -> str:
        """Put the candidate to Review through the ordinary deduplicated lifecycle."""
        review = module_instance(self._context, "review")
        if review is None:
            return ""
        detail = {"change": change_id, "text": text, "decisions": ",".join(decision_ids)}
        digest = hashlib.sha256(json.dumps(detail, sort_keys=True).encode("utf-8")).hexdigest()
        report = bundle_report(self._context)
        opened = review.open(
            rules.case_kind,
            f"{target}#{change_id}",
            "LEARN_HELD",
            (
                Evidence(
                    kind="hash",
                    hash=digest,
                    locator=target,
                    detail="; ".join(f"{key}={value}" for key, value in detail.items()),
                ),
            ),
            CaseBase(bundle_fingerprint=report.fingerprint if report else ""),
        )
        return str(opened.case_id)

    # ------------------------------------------------------------------ hooks

    def diagnostics(self) -> tuple[DiagnosticCheck, ...]:
        """Report the learning posture, any stale candidate, and any broken record."""
        rules = self._rules
        if rules is None:
            return (
                DiagnosticCheck(
                    name="learning-contract",
                    message="the learning contract is unreadable",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Restore contracts/learning.json and re-pin the bundle.",
                    module=self.name,
                ),
            )
        checks: list[DiagnosticCheck] = []
        broken = self.broken()
        if broken:
            checks.append(
                DiagnosticCheck(
                    name="learning-records",
                    message="learning records break their contract: " + ", ".join(broken),
                    severity=DiagnosticSeverity.ERROR,
                    hint="Report it: the learning ledger is a contract failure.",
                    module=self.name,
                )
            )
        changes = [dict(item) for item in self.changes()]
        stale = [str(item["change_id"]) for item in changes if str(item["state"]) == lr.STATE_STALE]
        if stale:
            checks.append(
                DiagnosticCheck(
                    name="learning-stale",
                    message="learning fixtures no longer match the ledger: " + ", ".join(stale),
                    severity=DiagnosticSeverity.WARNING,
                    hint="Re-propose from current reviewed decisions.",
                    module=self.name,
                )
            )
        editorial = self._editorial()
        guidance = len(list(lr.guidance_of(editorial[0]))) if editorial is not None else 0
        checks.append(
            DiagnosticCheck(
                name="learning-posture",
                message=(
                    str(guidance)
                    + " guidance entr(y|ies) in force, "
                    + str(len(changes))
                    + " change(s) recorded, minimum evidence "
                    + str(rules.min_reviewed_decisions)
                ),
                severity=DiagnosticSeverity.INFO,
                hint="Guidance is advice: it never widens authority.",
                module=self.name,
            )
        )
        return tuple(checks)

    def health(self) -> dict[str, Any]:
        """Extend the lifecycle block with what an operator needs about learning."""
        changes = [dict(item) for item in self.changes()]
        editorial = self._editorial()
        return {
            "guidance": len(list(lr.guidance_of(editorial[0]))) if editorial is not None else 0,
            "changes": len(changes),
            "stale": len([item for item in changes if str(item["state"]) == lr.STATE_STALE]),
            "broken": len(self.broken()),
            "target": self.target(),
        }

    def register_cli(self, surface: CliSurface) -> None:
        """Publish kdx learn."""
        surface.add_command(
            CliCommand(
                name="learn",
                outcome_codes=OUTCOME_CODES,
                help=(
                    "The slow learning loop: guidance rebuilt from reviewed decisions, held "
                    "in Review, and activated only through a distinct guarded step."
                ),
                module_name=self.name,
                subcommands=(
                    CliCommand(
                        name="status",
                        help="Report the guidance in force and the candidates on record.",
                        module_name=self.name,
                        handler=_learning_status_command,
                        args=_json_args(),
                    ),
                    CliCommand(
                        name="guidance",
                        help="List the guidance in force and the change each entry cites.",
                        module_name=self.name,
                        handler=_learning_guidance_command,
                        args=_json_args(),
                    ),
                    CliCommand(
                        name="propose",
                        help="Turn reviewed decisions into one candidate change in Review.",
                        module_name=self.name,
                        handler=_learning_propose_command,
                        args=_propose_args(),
                    ),
                    CliCommand(
                        name="changes",
                        help="Read the durable change ledger with its fixture state.",
                        module_name=self.name,
                        handler=_learning_changes_command,
                        args=_json_args(),
                    ),
                    CliCommand(
                        name="activate",
                        help="Preview a guarded activation, or apply it with the exact plan id.",
                        module_name=self.name,
                        handler=_learning_activate_command,
                        args=_activate_args(),
                    ),
                    CliCommand(
                        name="reject",
                        help="Reject a candidate on its own Review case.",
                        module_name=self.name,
                        handler=_learning_reject_command,
                        args=_change_args(),
                    ),
                    CliCommand(
                        name="undo",
                        help="Compensate an activation by restoring the recorded previous bytes.",
                        module_name=self.name,
                        handler=_learning_undo_command,
                        args=_change_args(),
                    ),
                ),
            )
        )


def _stamps() -> dict[str, str]:
    """Every durable record carries the kit, schema, protocol, and policy versions."""
    from assay_wiki.version import stamps

    return dict(stamps())


def _module(request: CliRequest) -> Any:
    """Return the learning module through the registry, or None."""
    return module_instance(request.context, "learning")


def _outcome(
    request: CliRequest, verdict: str, band: int, codes: tuple[str, ...], data: Mapping[str, Any]
) -> int:
    """Render one learning outcome in the shared envelope."""
    registry = reason_registry(request.context)
    details = tuple(detail_or_plain(registry, code) for code in codes)
    return emit(
        Outcome(verdict=verdict, band=band, details=details, data=dict(data)),
        as_json=bool(request.flag("as_json")),
    )


def _missing(request: CliRequest) -> int:
    """Answer when the module is not loaded."""
    return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})


def _learning_status_command(request: CliRequest) -> int:
    """Report the learning posture."""
    module = _module(request)
    if module is None:
        return _missing(request)
    status = module.status()
    kind = str(status["kind"])
    return _outcome(request, kind, READ_CODES[kind], tuple(status["codes"]), dict(status["data"]))


def _learning_guidance_command(request: CliRequest) -> int:
    """List the guidance in force."""
    module = _module(request)
    if module is None:
        return _missing(request)
    report = module.guidance()
    kind = str(report["kind"])
    return _outcome(request, kind, READ_CODES[kind], tuple(report["codes"]), dict(report["data"]))


def _learning_propose_command(request: CliRequest) -> int:
    """Propose one candidate change."""
    module = _module(request)
    if module is None:
        return _missing(request)
    decisions = request.option("decision", None)
    wanted = [str(item) for item in decisions] if isinstance(decisions, list) else []
    result = module.propose(
        str(request.option("text", "")), wanted, actor=acting_user(request, DEFAULT_ACTOR)
    )
    return _outcome(request, result.kind, PROPOSE_CODES[result.kind], result.codes, result.data)


def _learning_changes_command(request: CliRequest) -> int:
    """Read the change ledger."""
    module = _module(request)
    if module is None:
        return _missing(request)
    broken = module.broken()
    if broken:
        return _outcome(
            request,
            "refused",
            READ_CODES["refused"],
            ("LEARN_RECORD_INVALID",),
            {"broken": list(broken)},
        )
    rows = [dict(item) for item in module.changes()]
    kind = "listed" if rows else "empty"
    codes = ("LEARN_READY",) if rows else ("LEARN_EMPTY",)
    return _outcome(request, kind, READ_CODES[kind], codes, {"changes": rows, "total": len(rows)})


def _learning_activate_command(request: CliRequest) -> int:
    """Preview or carry out one guarded activation."""
    module = _module(request)
    if module is None:
        return _missing(request)
    result = module.activate(
        str(request.option("change_id", "")),
        plan=str(request.option("plan", NO_PLAN)),
        confirmed=bool(request.flag("confirmed")),
        actor=acting_user(request, DEFAULT_ACTOR),
    )
    return _outcome(request, result.kind, ACTIVATE_CODES[result.kind], result.codes, result.data)


def _learning_reject_command(request: CliRequest) -> int:
    """Reject one candidate on its own case."""
    module = _module(request)
    if module is None:
        return _missing(request)
    result = module.reject(
        str(request.option("change_id", "")), actor=acting_user(request, DEFAULT_ACTOR)
    )
    return _outcome(request, result.kind, REJECT_CODES[result.kind], result.codes, result.data)


def _learning_undo_command(request: CliRequest) -> int:
    """Compensate one activation."""
    module = _module(request)
    if module is None:
        return _missing(request)
    result = module.undo(
        str(request.option("change_id", "")), actor=acting_user(request, DEFAULT_ACTOR)
    )
    return _outcome(request, result.kind, UNDO_CODES[result.kind], result.codes, result.data)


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


def _change_args() -> tuple[CliArgument, ...]:
    """What one named change and actor a guarded step acts on."""
    return (
        *_json_args(),
        CliArgument(
            ("change_id",),
            dest="change_id",
            metavar="CHANGE_ID",
            nargs="?",
            default="",
            help="the learning change to act on",
        ),
        CliArgument(
            ("--actor",),
            dest="actor",
            metavar="NAME",
            help="who is acting: provenance, never authority",
            type="str",
            default=DEFAULT_ACTOR,
        ),
    )


def _propose_args() -> tuple[CliArgument, ...]:
    """The guidance text and the reviewed decisions behind it."""
    return (
        *_json_args(),
        CliArgument(
            ("--text",),
            dest="text",
            metavar="TEXT",
            help="the guidance to add, as advice for later runs",
            type="str",
            required=True,
        ),
        CliArgument(
            ("--decision",),
            dest="decision",
            metavar="DECISION_ID",
            action="append",
            default=None,
            help="a reviewed decision this guidance stands on; repeat per decision",
            type="str",
        ),
        CliArgument(
            ("--actor",),
            dest="actor",
            metavar="NAME",
            help="who proposed it",
            type="str",
            default=DEFAULT_ACTOR,
        ),
    )


def _activate_args() -> tuple[CliArgument, ...]:
    """The guarded activation switches."""
    return (
        *_change_args(),
        CliArgument(
            ("--plan",),
            dest="plan",
            metavar="PLAN_ID",
            help="the exact plan id printed by the zero-write preview",
            type="str",
            default=NO_PLAN,
        ),
        CliArgument(
            ("--confirmed",),
            dest="confirmed",
            action="store_true",
            help="explicit consent to write guidance into the editorial contract",
        ),
    )


MODULE = LearningModule()
