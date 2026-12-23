"""review: content-addressed cases, typed decisions, and apply-time revalidation.

One active case per issue, identified by its issue fingerprint. Every case carries a
revision and an ETag; a decision must name the exact revision it saw, and approval
re-runs deterministic validation against live state before anything is queued. Nothing
here writes knowledge: the apply belongs to the transaction layer.
"""

from __future__ import annotations

import contextlib
import hashlib
import time
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path, PurePosixPath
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
    IpcRequest,
    IpcRoute,
    Module,
    ScopedConfig,
)

from assay_wiki.contract.exitbands import OUTCOME_CODES, ExitBand, for_a_button
from assay_wiki.contract.validate import load_schema
from assay_wiki.domain.actors import acting_user
from assay_wiki.domain.assignment import proposals_dir_for
from assay_wiki.domain.cases import (
    CASE_SCHEMA,
    STATE_APPLIED,
    STATE_CLOSED,
    STATE_DECIDED,
    STATE_OPEN,
    STATE_STALE,
    Case,
    CaseBase,
    Deferral,
    Evidence,
    OperationBase,
    actions_for,
    broken_cases,
    case_types,
    cases_dir_for,
    find_active,
    issue_fingerprint_for,
    load_case,
    load_cases,
    load_review_actions,
    merge_evidence,
    next_occurrence,
    open_case,
    save_case,
    with_state,
)
from assay_wiki.domain.decisions import (
    APPLY_ACTIONS,
    DECISION_SCHEMA,
    OUTCOME_RECORDED,
    Decision,
    DecisionResult,
    Revalidation,
    RevalidationCheck,
    broken_decisions,
    build_decision,
    decision_id_for,
    decisions_dir_for,
    load_decisions,
    revalidate,
    save_decision,
)
from assay_wiki.domain.fsio import LockHeld
from assay_wiki.domain.ids import id_path
from assay_wiki.domain.layout import LAYER_RAW
from assay_wiki.domain.reasons import Outcome
from assay_wiki.domain.retrieval import split_front_matter
from assay_wiki.domain.services import (
    bundle_report,
    contract_dir_of,
    module_instance,
    one_writer,
    reason_registry,
    record_lock,
    vault_layout,
)
from assay_wiki.domain.sources import ORIGINS, body_hash_of, read_bytes
from assay_wiki.errors import RECORD_ERRORS, AssayError, ReviewViolation
from assay_wiki.presentation import detail_or_plain, emit, json_arg
from assay_wiki.texts import register_texts

from . import console

_HEX64_LEN = 64
SUBMISSIONS_TTL = 30.0
"""Seconds a scan for waiting agent submissions is reused by the console."""


class ReviewModule(Module):
    """The review lifecycle: cases, decisions, staleness, revalidation."""

    name = "review"
    description = (
        "Content-addressed deduplicated review "
        + "cases, typed decisions on exact revisions, apply-time revalidation."
    )
    version = "0.8.1"

    def __init__(self) -> None:
        super().__init__()
        self._context: CoreContext | None = None
        self._schema: Mapping[str, Any] | None = None
        self._decision_schema: Mapping[str, Any] | None = None
        self._actions: Mapping[str, Any] = {}
        self._human_fields: tuple[str, ...] = ()
        self._max_open = 200
        self._submissions_cache: tuple[float, tuple[str, ...]] | None = None

    def init(self, context: CoreContext) -> None:
        """Load the pinned schemas and the review contract."""
        self._context = context
        register_texts(context)
        root = contract_dir_of(context)
        if root is not None:
            self._schema = load_schema(root, CASE_SCHEMA)
            self._decision_schema = load_schema(root, DECISION_SCHEMA)
            self._actions, self._human_fields = load_review_actions(root)
        self._max_open = self.config.get_int("max_open_cases", 200)

    def on_config_reload(self, config: ScopedConfig) -> None:
        """Re-read the numeric backlog bound on reload."""
        self._max_open = config.get_int("max_open_cases", 200)

    def config_schema(self) -> ConfigSchema:
        """Declare the review configuration."""
        return ConfigSchema(
            module=self.name,
            fields=(
                ConfigField(
                    key="max_open_cases",
                    kind=ConfigKind.INT,
                    default=200,
                    description="How many cases may sit open before the backlog is a warning.",
                ),
            ),
        )

    # ------------------------------------------------------------------ folders

    def folder(self) -> Path | None:
        """Return the durable case folder, or None when the vault is not configured."""
        layout = vault_layout(self._context)
        if layout is None:
            return None
        return cases_dir_for(layout.root, layout.durable_dir)

    def decisions_folder(self) -> Path | None:
        """Return the durable decision folder."""
        layout = vault_layout(self._context)
        if layout is None:
            return None
        return decisions_dir_for(layout.root, layout.durable_dir)

    def schema(self) -> Mapping[str, Any] | None:
        """Return the pinned case schema."""
        return self._schema

    def decision_schema(self) -> Mapping[str, Any] | None:
        """Return the pinned decision schema."""
        return self._decision_schema

    def human_fields(self) -> tuple[str, ...]:
        """Return the fields a human may modify."""
        return self._human_fields

    def types(self) -> tuple[str, ...]:
        """Return the case types the review contract declares."""
        return case_types(self._actions)

    # ------------------------------------------------------------------- reads

    def cases(self) -> tuple[Case, ...]:
        """Return every readable case."""
        folder = self.folder()
        if folder is None or self._schema is None:
            return ()
        return load_cases(folder, self._schema)

    def case(self, case_id: str) -> Case | None:
        """Return one case by id, or None.

        A record that does not answer the pinned schema reads as absent here, exactly
        as it does in cases(): one corrupt file must not cascade a ReviewViolation
        through every module that looks a case up. The show command names the break
        explicitly; diagnostics list it.
        """
        folder = self.folder()
        if folder is None or self._schema is None:
            return None
        path = id_path(folder, case_id)
        if not path.is_file():
            return None
        try:
            return load_case(path, self._schema)
        except ReviewViolation:
            return None

    def case_is_broken(self, case_id: str) -> bool:
        """Whether a case file exists but does not answer the pinned schema."""
        folder = self.folder()
        if folder is None or self._schema is None:
            return False
        path = id_path(folder, case_id)
        if not path.is_file():
            return False
        try:
            load_case(path, self._schema)
        except ReviewViolation:
            return True
        return False

    def decision(self, decision_id: str) -> Decision | None:
        """Return one durable decision, or None."""
        return self._decision(decision_id)

    def decisions(self) -> tuple[Decision, ...]:
        """Return every readable decision."""
        folder = self.decisions_folder()
        if folder is None or self._decision_schema is None:
            return ()
        return load_decisions(folder, self._decision_schema)

    # ------------------------------------------------------------------ opening

    def open(
        self,
        kind: str,
        target: str,
        reason_code: str,
        evidence: Sequence[Evidence],
        base: CaseBase,
        operations: Sequence[Mapping[str, Any] | OperationBase] = (),
    ) -> Case:
        """Open the case for one issue, or merge evidence into the one already open."""
        case, _ = self._open_dedup(kind, target, reason_code, evidence, base, operations)
        return case

    @one_writer
    def _open_dedup(
        self,
        kind: str,
        target: str,
        reason_code: str,
        evidence: Sequence[Evidence],
        base: CaseBase,
        operations: Sequence[Mapping[str, Any] | OperationBase] = (),
    ) -> tuple[Case, str]:
        """Open or merge one case and name what actually happened."""
        from assay_wiki.errors import ReviewViolation

        if kind not in self.types():
            raise ReviewViolation(
                f"{kind!r} is not a case type on the review contract",
                code="CASE_TYPE_UNKNOWN",
                hint="Declare the type in contracts/review_actions.json, or use one that exists.",
            )
        self._check_evidence(evidence)
        normalized = _operations(operations)
        folder = self.folder()
        schema = self._schema
        if folder is None or schema is None:
            raise ReviewViolation(
                "the vault is not configured, so no case can be written",
                code="CASE_RECORD_INVALID",
            )
        report = bundle_report(self._context)
        if report is not None and report.ok:
            base = replace(base, bundle_fingerprint=report.fingerprint)
        fingerprint = issue_fingerprint_for(kind, target, reason_code)
        existing = self.cases()
        active = find_active(existing, fingerprint)
        occurrence = 1 if active is not None else next_occurrence(existing, fingerprint)
        built = open_case(
            kind=kind,
            target=target,
            reason_code=reason_code,
            evidence=evidence,
            base=base,
            operations=normalized,
            occurrence=occurrence,
        )
        problems = built.validate(schema)
        if problems:
            raise ReviewViolation(
                "the case does not answer the pinned schema: " + "; ".join(problems[:4]),
                code="CASE_RECORD_INVALID",
                hint="Fix the code that built it; the schema is never relaxed to fit.",
            )
        if active is not None:
            merged = merge_evidence(active, evidence)
            if merged.revision == active.revision:
                return merged, "CASE_DEDUPLICATED"
            save_case(folder, merged, schema)
            return merged, "CASE_EVIDENCE_MERGED"
        save_case(folder, built, schema)
        return built, "CASE_OPENED"

    @one_writer
    def open_for_proposal(self, proposal_id: str) -> Case | None:
        """Open the one case a held typed proposal earns."""
        proposal = module_instance(self._context, "proposal")
        if proposal is None:
            return None
        typed = proposal.find(proposal_id)
        if typed is None:
            return None
        report = bundle_report(self._context)
        assignment_module = module_instance(self._context, "assignment")
        record = assignment_module.record(typed.assignment_id) if assignment_module else None
        requested = list(_operation_dicts(typed))
        operations = [
            OperationBase(
                target=str(item.get("source") or item.get("target", "")),
                base_hash=item.get("base_hash"),
            )
            for item in requested
        ]
        target = proposal_id
        if requested:
            target = str(requested[0].get("target") or operations[0].target)
        held = str(getattr(typed, "state", "")) == "held"
        declared = str(getattr(typed, "case_kind", ""))
        kind = declared or ("proposal_hold" if held else "proposal_apply")
        reason = next(
            (code for code in typed.reason_codes if code != "TYPED_PROPOSAL_WRITTEN"),
            "PROPOSAL_HELD" if held else "PROPOSAL_ACCEPTED",
        )
        base = CaseBase(
            bundle_fingerprint=report.fingerprint if report else "",
            assignment_id=typed.assignment_id,
            assignment_contract_hash=record.contract_hash if record else "",
            proposal_id=proposal_id,
            operations=tuple(operations),
        )
        evidence = (
            Evidence(
                kind="proposal",
                hash=_record_hash(typed),
                proposal_id=proposal_id,
                detail=f"outcome {typed.outcome}",
            ),
        )
        return self.open(kind, target, reason, evidence, base, operations)

    @one_writer
    def sync(self) -> tuple[int, int, tuple[str, ...]]:
        """Open cases from durable truth; idempotent, and it writes no knowledge."""
        opened = 0
        merged = 0
        codes: list[str] = []
        # Staleness is detected here too (spec 0009): an open case whose base no longer holds
        # (a new contract bundle after an upgrade, a changed contract) is marked stale ...
        for current in self.cases():
            if current.state == STATE_OPEN and self.is_stale(current):
                self._mark_stale(current)
                codes.append("CASE_STALE")
        # ... and a proposal whose cases are all stale is re-detected as a new occurrence, so a
        # person can answer it again (spec 0048 C-8). One live case per proposal, always through
        # the one path that knows its kind and source.
        known = {
            str(item.base.proposal_id)
            for item in self.cases()
            if item.base.proposal_id and item.state != STATE_STALE
        }
        proposal = module_instance(self._context, "proposal")
        for typed in proposal.records() if proposal is not None else ():
            if typed.state not in ("held", "accepted") or typed.proposal_id in known:
                continue
            try:
                case = self.open_for_proposal(typed.proposal_id)
            except (AssayError, OSError, ValueError) as exc:  # a bad issue never stops the sweep
                codes.append(str(getattr(exc, "code", "CASE_RECORD_INVALID")))
                continue
            if case is not None:
                opened += 1
                codes.extend((case.reason_code, "CASE_OPENED"))
        for kind, target, reason, evidence, base, operations in self._issues():
            try:
                case, code = self._open_dedup(kind, target, reason, evidence, base, operations)
            except (AssayError, OSError, ValueError) as exc:  # a bad issue never stops the sweep
                codes.append(str(getattr(exc, "code", "CASE_RECORD_INVALID")))
                continue
            codes.extend((case.reason_code, code))
            if code == "CASE_OPENED":
                opened += 1
            elif code == "CASE_EVIDENCE_MERGED":
                merged += 1
        return opened, merged, tuple(codes)

    def _fingerprint_of(self, kind: str, target: str, reason: str) -> str:
        """Return the issue fingerprint before opening."""
        from assay_wiki.domain.cases import issue_fingerprint_for

        return issue_fingerprint_for(kind, target, reason)

    def _issues(
        self,
    ) -> tuple[
        tuple[str, str, str, tuple[Evidence, ...], CaseBase, tuple[OperationBase, ...]], ...
    ]:
        """Collect the issues durable state reports, in stable order."""
        issues: list[
            tuple[str, str, str, tuple[Evidence, ...], CaseBase, tuple[OperationBase, ...]]
        ] = []
        report = bundle_report(self._context)
        fingerprint = report.fingerprint if report else ""
        scan = module_instance(self._context, "scan")
        record = scan.report() if scan is not None else None
        layout = vault_layout(self._context)
        raw_folder = str(layout.layer_folder("raw")) if layout is not None else "raw"
        if record is not None:
            for item in sorted(record.drifted_locators):
                locator = f"{raw_folder}/{item}"
                issues.append(
                    (
                        "drift",
                        locator,
                        "SOURCE_DRIFT",
                        (
                            Evidence(
                                kind="locator",
                                hash=_scan_locator_hash(layout, locator),
                                locator=locator,
                            ),
                        ),
                        CaseBase(bundle_fingerprint=fingerprint),
                        (),
                    )
                )
            for group in record.duplicates:
                locators = [f"{raw_folder}/{entry}" for entry in sorted(group)]
                if not locators:
                    continue
                issues.append(
                    (
                        "overlap",
                        locators[0],
                        "SOURCE_DUPLICATE",
                        tuple(
                            Evidence(
                                kind="locator",
                                hash=_scan_locator_hash(layout, item),
                                locator=item,
                            )
                            for item in locators
                        ),
                        CaseBase(bundle_fingerprint=fingerprint),
                        (),
                    )
                )
        return tuple(issues)

    def _check_evidence(self, evidence: Sequence[Evidence]) -> None:
        """Refuse evidence that names nothing the durable record set knows."""
        from assay_wiki.errors import ReviewViolation

        if not evidence:
            raise ReviewViolation(
                "a review case needs at least one evidence item",
                code="CASE_EVIDENCE_INVALID",
                hint="Name the source, locator, or proposal the issue is about.",
            )
        layout = vault_layout(self._context)
        layers = {str(item) for item in layout.layer_folders.values()} if layout else set()
        known_sources: set[str] = set()
        identity = module_instance(self._context, "identity")
        if identity is not None:
            known_sources = {item.source_id for item in identity.records()}
        proposals: set[str] = set()
        if layout is not None:
            proposals = {
                path.stem
                for path in proposals_dir_for(layout.root, layout.durable_dir).glob("*.json")
            }
        for item in evidence:
            if len(item.hash) != _HEX64_LEN or any(
                character not in "0123456789abcdef" for character in item.hash
            ):
                raise ReviewViolation(
                    f"evidence hash {item.hash!r} is not a lowercase sha256",
                    code="CASE_EVIDENCE_INVALID",
                )
            if item.kind in ("locator", "note"):
                pure = PurePosixPath(item.locator)
                if pure.is_absolute() or ".." in pure.parts or not pure.parts:
                    raise ReviewViolation(
                        f"evidence locator {item.locator!r} is not a vault-relative path",
                        code="CASE_EVIDENCE_INVALID",
                    )
                if pure.parts[0] not in layers:
                    raise ReviewViolation(
                        f"evidence locator {item.locator!r} is outside the layer roots",
                        code="CASE_EVIDENCE_INVALID",
                        hint="Evidence lives in raw/, review/, or wiki/.",
                    )
            elif item.kind == "source":
                if item.source_id not in known_sources:
                    raise ReviewViolation(
                        f"evidence names source {item.source_id}, which was never captured",
                        code="CASE_EVIDENCE_INVALID",
                        hint="Capture the source first, or point at its locator.",
                    )
            elif item.kind == "proposal":
                if item.proposal_id not in proposals:
                    raise ReviewViolation(
                        f"evidence names proposal {item.proposal_id}, which is not durable",
                        code="CASE_EVIDENCE_INVALID",
                        hint="Submit the proposal first, or point at its evidence.",
                    )
            elif item.kind != "hash":
                raise ReviewViolation(
                    f"evidence kind {item.kind!r} is not one the review contract knows",
                    code="CASE_EVIDENCE_INVALID",
                )

    # ------------------------------------------------------------- staleness

    def is_stale(self, case: Case) -> bool:
        """Recompute whether the world the case was opened on still holds."""
        report = bundle_report(self._context)
        if report is None or not report.ok:
            return True
        if case.base.bundle_fingerprint != report.fingerprint:
            return True
        if case.base.proposal_id:
            proposal = module_instance(self._context, "proposal")
            if proposal is None or proposal.find(case.base.proposal_id) is None:
                return True
        if case.base.assignment_contract_hash:
            assignment = module_instance(self._context, "assignment")
            record = assignment.record(case.base.assignment_id) if assignment else None
            if record is None or record.contract_hash != case.base.assignment_contract_hash:
                return True
        return False

    @one_writer
    def force_state(self, case_id: str, state: str) -> Case | None:
        """Move one case to a state through the canonical path."""
        case = self.case(case_id)
        folder = self.folder()
        if case is None or folder is None or self._schema is None:
            return None
        moved = with_state(case, state)
        save_case(folder, moved, self._schema)
        if state == STATE_APPLIED:
            self._settle_sources(moved)
        return moved

    def _settle_sources(self, case: Case) -> None:
        """Register what a person just settled, so the gate stops offering it as new work.

        A proposal accounts for every source of its work contract. Once its case is applied
        or rejected, each of those sources that still has no record and still holds the bytes
        the contract froze is captured, with the origin its own front matter states (kb submit
        writes `origin: ai`). Changed bytes stay unregistered: they are new work again.
        """
        if not case.base.proposal_id or not case.base.assignment_id:
            return
        assignment = module_instance(self._context, "assignment")
        identity = module_instance(self._context, "identity")
        layout = vault_layout(self._context)
        if assignment is None or identity is None or layout is None:
            return
        record = assignment.record(case.base.assignment_id)
        if record is None:
            return
        layer = layout.layer_path(LAYER_RAW)
        known = {item.locator for item in identity.records()}
        for source in record.sources:
            if source.locator in known:
                continue
            path = layer / source.locator
            try:
                text = read_bytes(path).decode("utf-8")
                if body_hash_of(text) != source.body_hash:
                    continue
                origin = str(split_front_matter(text)[0].get("origin", "unknown"))
                identity.capture(path, origin=origin if origin in ORIGINS else "unknown")
            except RECORD_ERRORS:
                continue

    def authorized_decision(self, case_id: str) -> Decision | None:
        """Return the decision that lets this case be applied, or None.

        A case may be applied only after a human decided it with an action that applies
        (approve, modify, a resolve_* action, demote_silver). A rejected or deferred case
        carries decision ids too, so their mere presence is not consent; the case must be
        in the decided state and its latest decision must be an applying one.
        """
        case = self.case(case_id) if case_id else None
        if case is None or case.state != STATE_DECIDED or not case.decision_ids:
            return None
        try:
            decision = self.decision(str(case.decision_ids[-1]))
        except ReviewViolation:
            return None
        if decision is None or decision.action not in APPLY_ACTIONS:
            return None
        return decision

    def authorizes_apply(self, case_id: str) -> bool:
        """Say whether a human decision currently allows this case to be applied."""
        return self.authorized_decision(case_id) is not None

    # ------------------------------------------------------------- decisions

    def decide(self, case_id: str, **choice: Any) -> DecisionResult:
        """Take one typed decision on one exact revision; decisions are taken one at a time."""
        try:
            with record_lock(self._context):
                return self._decide(case_id, **choice)
        except LockHeld:
            return DecisionResult("refused", ("BLOCKED_TRANSACTION",))

    def _decide(
        self,
        case_id: str,
        *,
        action: str,
        revision: int | None = None,
        etag: str | None = None,
        fields: Mapping[str, str] | None = None,
        actor: str = "",
        note: str = "",
    ) -> DecisionResult:
        """The decision itself, taken while no other record is being written."""
        case = self.case(case_id)
        if case is None:
            return DecisionResult("refused", ("DECISION_UNKNOWN_CASE",))
        if not action or not action.replace("_", "").isalnum():
            return DecisionResult("refused", ("DECISION_MALFORMED",), case=case)
        allowed = actions_for(self._actions, case.kind)
        if action not in allowed:
            return DecisionResult("refused", ("DECISION_ACTION_NOT_ALLOWED",), case=case)
        chosen = dict(fields or {})
        if action == "modify" and not chosen:
            return DecisionResult("refused", ("DECISION_FIELDS_INVALID",), case=case)
        if any(key not in self._human_fields for key in chosen):
            return DecisionResult("refused", ("DECISION_FIELDS_INVALID",), case=case)
        wanted_revision = case.revision if revision is None else int(revision)
        wanted_etag = case.etag if etag is None else str(etag)
        payload = {
            "case_id": case.case_id,
            "action": action,
            "revision": wanted_revision,
            "fields": dict(sorted(chosen.items())),
            "actor": actor or "unknown",
            "note": note,
        }
        identity = decision_id_for(payload)
        stored = self._decision(identity)
        if stored is not None:
            if identity not in case.decision_ids and case.state == STATE_OPEN:
                # The decision reached the disk but the process died before the case followed.
                finished = self._commit_case(case, stored, identity)
                return DecisionResult(
                    "recorded", tuple(stored.reason_codes), decision=stored, case=finished
                )
            return DecisionResult("replay", ("DECISION_REPLAY",), decision=stored, case=case)
        if revision is None and etag is None:
            again = self._same_decision(case, action, chosen, actor, note)
            if again is not None:
                return DecisionResult("replay", ("DECISION_REPLAY",), decision=again, case=case)
        if case.state == STATE_STALE:
            return DecisionResult("stale", ("DECISION_STALE",), case=case)
        if case.state != STATE_OPEN:
            return DecisionResult("refused", ("CASE_NOT_OPEN",), case=case)
        if wanted_revision != case.revision or wanted_etag != case.etag:
            self._mark_stale(case)
            return DecisionResult("stale", ("DECISION_STALE",), case=case)
        checks: list[RevalidationCheck] = []
        if action in APPLY_ACTIONS:
            verdict = self._revalidate(case)
            checks = list(verdict.checks)
            if not verdict.ok:
                base_failures = {
                    "base_hashes",
                    "targets_allowlisted",
                } & set(verdict.failed())
                self._mark_stale(case)
                if base_failures:
                    return DecisionResult(
                        "stale",
                        ("APPLY_BLOCKED", "DECISION_REVALIDATION_FAILED"),
                        case=case,
                    )
                return DecisionResult("stale", ("DECISION_STALE",), case=case)
        if action in APPLY_ACTIONS:
            codes = ("DECISION_RECORDED", "APPLY_READY")
        elif action == "reject":
            codes = ("DECISION_RECORDED", "DECISION_REJECTED")
        else:
            codes = ("DECISION_RECORDED", "DECISION_DEFERRED")
        decision = build_decision(
            case,
            action=action,
            fields=chosen,
            actor=actor,
            note=note,
            outcome=OUTCOME_RECORDED,
            reason_codes=codes,
            revalidation=Revalidation(ok=True, checks=tuple(checks)),
        )
        folder = self.decisions_folder()
        if folder is None or self._decision_schema is None:
            return DecisionResult("refused", ("DECISION_MALFORMED",), case=case)
        save_decision(folder, decision, self._decision_schema)
        updated = self._commit_case(case, decision, identity)
        return DecisionResult("recorded", codes, decision=decision, case=updated)

    def _commit_case(self, case: Case, decision: Decision, identity: str) -> Case:
        """Make the case follow a decision that is already durable."""
        if decision.action in APPLY_ACTIONS:
            state = "decided"
        elif decision.action == "reject":
            state = STATE_CLOSED
        else:
            state = STATE_OPEN
        if state == STATE_OPEN:
            deferrals = (
                *case.deferrals,
                Deferral(at=decision.decided_at, actor=decision.actor, note=decision.note),
            )
            updated = with_state(
                case, STATE_OPEN, decision_ids=(*case.decision_ids, identity), deferrals=deferrals
            )
        else:
            updated = with_state(case, state, decision_ids=(*case.decision_ids, identity))
        case_folder = self.folder()
        if case_folder is not None and self._schema is not None:
            save_case(case_folder, updated, self._schema)
            if state == STATE_CLOSED:
                self._settle_sources(updated)
            # A decision moves the case, and the review queue view is built from cases: the
            # derived views catch up now, not at the next 'kdx index rebuild' (D-13).
            self._rebuild_views()
        return updated

    def _same_decision(
        self,
        case: Case,
        action: str,
        fields: Mapping[str, str],
        actor: str,
        note: str,
    ) -> Decision | None:
        """Return the decision this call would repeat, if it was already taken."""
        for identity in case.decision_ids:
            stored = self._decision(identity)
            if stored is None:
                continue
            if (
                stored.action == action
                and dict(stored.fields) == dict(fields)
                and stored.actor == (actor or "unknown")
                and stored.note == note
            ):
                return stored
        return None

    def _decision(self, decision_id: str) -> Decision | None:
        """Return one durable decision, or None."""
        folder = self.decisions_folder()
        if folder is None or self._decision_schema is None:
            return None
        path = id_path(folder, decision_id)
        if not path.is_file():
            return None
        from assay_wiki.domain.decisions import load_decision

        return load_decision(path, self._decision_schema)

    def _mark_stale(self, case: Case) -> None:
        """Mark a case stale through the canonical path."""
        folder = self.folder()
        if folder is not None and self._schema is not None:
            save_case(folder, with_state(case, STATE_STALE), self._schema)
            self._rebuild_views()

    def _rebuild_views(self) -> None:
        """Ask the projections layer to catch up; review never writes a derived view itself."""
        projections = module_instance(self._context, "projections")
        if projections is not None:
            projections.rebuild()

    def _revalidate(self, case: Case) -> Revalidation:
        """Re-check the frozen base against live state."""
        report = bundle_report(self._context)
        assignment_module = module_instance(self._context, "assignment")
        record = (
            assignment_module.record(case.base.assignment_id)
            if assignment_module and case.base.assignment_id
            else None
        )
        proposal = module_instance(self._context, "proposal")
        present = (
            proposal.find(case.base.proposal_id) is not None
            if proposal is not None and case.base.proposal_id
            else True
        )
        return revalidate(
            case,
            live_hash=self._live_hash,
            bundle_fingerprint=report.fingerprint if report else "",
            assignment_contract_hash=record.contract_hash if record else None,
            proposal_present=present,
            target_allowed=self._target_allowed,
        )

    def _live_hash(self, target: str) -> str | None:
        """Return the hash of live bytes at a vault-relative target, or None."""
        layout = vault_layout(self._context)
        if layout is None:
            return None
        path = layout.root / target
        if not path.is_file():
            return None
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def _target_allowed(self, target: str) -> bool:
        """Say whether a target is still inside a writable knowledge location."""
        layout = vault_layout(self._context)
        if layout is None:
            return False
        pure = PurePosixPath(target)
        if pure.is_absolute() or ".." in pure.parts or not pure.parts:
            return False
        wiki = str(layout.layer_folders.get("wiki", "wiki"))
        if pure.parts[0] != wiki:
            return False
        assignment = module_instance(self._context, "assignment")
        prefixes = assignment.forbidden_prefixes() if assignment is not None else ()
        relative = pure.as_posix()
        return not any(relative.startswith(str(item)) for item in prefixes)

    # ------------------------------------------------------------ diagnostics

    def queue_blocked(self) -> tuple[bool, tuple[str, ...]]:
        """Say whether the contract bundle blocks the review queue from syncing."""
        report = bundle_report(self._context)
        if report is None:
            return True, ("BLOCKED_CONTRACT_DRIFT",)
        if not report.ok:
            return True, ("CONTRACT_DRIFT_DETECTED",)
        return False, ()

    def diagnostics(self) -> tuple[DiagnosticCheck, ...]:
        """Report the state of the review lifecycle."""
        checks: list[DiagnosticCheck] = []
        folder = self.folder()
        if folder is None or self._schema is None or self._decision_schema is None:
            return (
                DiagnosticCheck(
                    name="contract",
                    message="the review contract could not be loaded",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Check contracts/review_actions.json and the case schemas.",
                    module=self.name,
                ),
            )
        broken = broken_cases(folder, self._schema) + broken_decisions(
            self.decisions_folder() or folder, self._decision_schema
        )
        for name in broken:
            checks.append(
                DiagnosticCheck(
                    name="record-invalid",
                    message=f"{name} does not answer the pinned review schema",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Restore it from version control; the system never rewrites history.",
                    module=self.name,
                )
            )
        open_cases = [item for item in self.cases() if item.state == STATE_OPEN]
        for item in open_cases:
            if self.is_stale(item):
                checks.append(
                    DiagnosticCheck(
                        name="case-stale",
                        message=f"{item.case_id} was opened on state that has moved",
                        severity=DiagnosticSeverity.WARNING,
                        hint="Re-detect the issue: a new occurrence opens against live state.",
                        module=self.name,
                    )
                )
        if len(open_cases) > self._max_open:
            checks.append(
                DiagnosticCheck(
                    name="backlog",
                    message=(
                        f"{len(open_cases)} cases are open, above the bound of {self._max_open}"
                    ),
                    severity=DiagnosticSeverity.WARNING,
                    hint="Clear batches of cases; attention is the scarce resource.",
                    module=self.name,
                )
            )
        checks.append(
            DiagnosticCheck(
                name="cases",
                message=(
                    f"{len(open_cases)} open, "
                    f"{len([item for item in self.cases() if item.state == STATE_CLOSED])} closed"
                ),
                severity=DiagnosticSeverity.INFO,
                module=self.name,
            )
        )
        return tuple(checks)

    # ------------------------------------------------------------- console routes

    def ipc_routes(self) -> tuple[IpcRoute, ...]:
        """Views for the console (spec 0045, 0048). Deciding stays a typed command."""
        return (
            IpcRoute(
                path="/api/v1/review/cases",
                handler=self._route_cases,
                module=self.name,
                summary="every case as a row: what, from whom, status, and its revision and ETag",
            ),
            IpcRoute(
                path="/api/v1/review/read",
                handler=self._route_read,
                module=self.name,
                summary="one case in plain words and the proposed text, then its record: ?id=",
            ),
            IpcRoute(
                path="/api/v1/review/counts",
                handler=self._route_counts,
                module=self.name,
                summary="what needs a person, per state: ?of=cases|submissions (default both)",
            ),
            IpcRoute(
                path="/api/v1/review/submissions",
                handler=self._route_submissions,
                module=self.name,
                summary="agent submissions that wait to be filed for Review",
            ),
        )

    def proposals(self) -> dict[str, Any]:
        """The typed proposals by id, read once for one answer."""
        module = module_instance(self._context, "proposal")
        if module is None:
            return {}
        try:
            return console.proposals_by_id(module.records())
        except RECORD_ERRORS:
            return {}

    def _route_cases(self, request: IpcRequest) -> Any:
        cases = console.by_attention(self.cases())
        proposals = self.proposals()
        shown = self.shown_states(cases)
        rows = [
            console.row(item, proposals.get(item.base.proposal_id), shown[item.case_id])
            for item in cases
        ]
        return 200, {"cases": rows, "count": len(rows), "open": console.waiting_count(cases)}

    def shown_states(self, cases: Sequence[Case] | None = None) -> dict[str, str]:
        """The state a person sees: an open case whose base moved already reads as stale.

        Staleness is recomputed (spec 0009), so a case opened before an upgrade shows red with
        "Refresh the list" before anyone presses a button on it.
        """
        cases = self.cases() if cases is None else cases
        gone = console.replaced(cases)
        shown: dict[str, str] = {}
        for item in cases:
            state = console.shown_state(item, gone)
            if state == STATE_OPEN and self.is_stale(item):
                state = STATE_STALE
            shown[item.case_id] = state
        return shown

    def _route_read(self, request: IpcRequest) -> Any:
        found = self.case(str(request.argument("id", "")))
        if found is None:
            return 404, {"error": "This case is gone. Refresh the list."}
        proposal = self.proposals().get(found.base.proposal_id) if found.base.proposal_id else None
        registry = reason_registry(self._context)
        why = detail_or_plain(registry, found.reason_code).message if found.reason_code else ""
        state = self.shown_states().get(found.case_id, found.state)
        view = console.readable(found, proposal, why, state)
        # the record a typed decision quotes follows, folded under "Technical details" (C-3)
        record = found.as_record()
        view.update(
            {key: value for key, value in record.items() if not isinstance(value, dict | list)}
        )
        view["evidence"] = len(found.evidence)
        view["operations"] = len(found.base.operations)
        return 200, {"case": view}

    def _route_counts(self, request: IpcRequest) -> Any:
        """``{state: n}`` for the console's bubbles (core 0.11): cases waiting are ``waiting``,
        an out-of-date case nobody replaced yet is ``error``, unfiled agent notes ``waiting``."""
        of = str(request.argument("of", "") or "")
        counts: dict[str, int] = {"waiting": 0, "error": 0}
        if of in ("", "cases"):
            for state, number in console.counts(self.shown_states()).items():
                counts[state] = counts.get(state, 0) + number
        if of in ("", "submissions"):
            counts["waiting"] += len(self.waiting_submissions())
        return 200, counts

    def _route_submissions(self, request: IpcRequest) -> Any:
        rows = self.waiting_submissions()
        return 200, {"submissions": rows, "count": len(rows)}

    def waiting_submissions(self) -> list[dict[str, str]]:
        """Agent submissions in raw/agents/ that no proposal has filed yet (spec 0048 C-5).

        Only the scan is kept for SUBMISSIONS_TTL seconds (an unchanged vault must not be
        walked on every refresh); which of them a proposal covers is read every time, so a
        note filed for Review leaves this list at once.
        """
        now = time.monotonic()
        cached = self._submissions_cache
        if cached is not None and now - cached[0] < SUBMISSIONS_TTL:
            found = cached[1]
        else:
            found = self._agent_locators()
            self._submissions_cache = (now, found)
        covered = {
            str(item.get("candidate", ""))
            for proposal in self.proposals().values()
            for item in proposal.coverage
            if item.get("disposition") == "page"
        }
        rows: list[dict[str, str]] = []
        for locator in found:
            if locator in covered:
                continue
            parts = PurePosixPath(locator).parts
            rows.append({"agent": parts[1], "file": parts[-1], "path": locator})
        return rows

    def _agent_locators(self) -> tuple[str, ...]:
        """New or changed captures under agents/ by a fresh scan, sorted."""
        scan = module_instance(self._context, "scan")
        report = None
        if scan is not None:
            with contextlib.suppress(*RECORD_ERRORS):
                report = scan.rescan()
        if report is None:
            return ()
        return tuple(
            locator
            for locator in sorted({*report.new_locators, *report.drifted_locators})
            if len(PurePosixPath(locator).parts) >= 3
            and PurePosixPath(locator).parts[0] == "agents"
        )

    def health(self) -> dict[str, Any]:
        """Report the review lifecycle for the control plane."""
        cases = self.cases()
        return {
            "cases": len(cases),
            "open": len([item for item in cases if item.state == STATE_OPEN]),
            "decided": len([item for item in cases if item.state == "decided"]),
            "stale": len([item for item in cases if item.state == STATE_STALE]),
            "decisions": len(self.decisions()),
            "types": len(self.types()),
        }

    # -------------------------------------------------------------------- cli

    def register_cli(self, surface: CliSurface) -> None:
        """Add the review and decide commands."""
        surface.add_command(
            CliCommand(
                name="review",
                outcome_codes=OUTCOME_CODES,
                help="The review lifecycle: cases, staleness, and the queue.",
                module_name=self.name,
                subcommands=(
                    CliCommand(
                        name="sync",
                        help="Open cases from durable truth; idempotent.",
                        module_name=self.name,
                        handler=_sync_command,
                        args=json_arg(),
                    ),
                    CliCommand(
                        name="renew",
                        help="The console's button: sync, and exit 0 when the queue is current.",
                        module_name=self.name,
                        handler=_renew_command,
                        args=json_arg(),
                    ),
                    CliCommand(
                        name="list",
                        help="List the cases.",
                        module_name=self.name,
                        handler=_list_command,
                        args=json_arg(),
                    ),
                    CliCommand(
                        name="show",
                        help="Show one case, its evidence, and its decisions.",
                        module_name=self.name,
                        handler=_show_command,
                        args=(
                            CliArgument(
                                ("case_id",),
                                dest="case_id",
                                nargs="?",
                                default="",
                                help="The case id to show.",
                            ),
                            *json_arg(),
                        ),
                    ),
                    *_settle_commands(),
                ),
            )
        )
        surface.add_command(
            CliCommand(
                name="decide",
                outcome_codes=OUTCOME_CODES,
                help="Take one typed decision on an exact case revision.",
                module_name=self.name,
                handler=_decide_command,
                args=(
                    CliArgument(
                        ("case_id",),
                        dest="case_id",
                        nargs="?",
                        default="",
                        help="The case to decide.",
                    ),
                    CliArgument(
                        ("--action",),
                        dest="action",
                        default="",
                        help="approve | modify | defer | reject | a bounded resolution.",
                    ),
                    CliArgument(
                        ("--revision",),
                        dest="revision",
                        default="",
                        help="The case revision this decision was made against.",
                    ),
                    CliArgument(
                        ("--etag",),
                        dest="etag",
                        default="",
                        help="The ETag this decision was made against.",
                    ),
                    CliArgument(
                        ("--field",),
                        dest="field",
                        action="append",
                        default=[],
                        help="A human-editable field as KEY=VALUE (repeatable).",
                    ),
                    CliArgument(
                        ("--actor",),
                        dest="actor",
                        default="",
                        help="Who took this decision; recorded, never inferred.",
                    ),
                    CliArgument(
                        ("--note",),
                        dest="note",
                        default="",
                        help="Why, in the human's words.",
                    ),
                    *json_arg(),
                ),
            )
        )


def _review(request: CliRequest) -> Any:
    """Return the review module through the registry, or None."""
    return module_instance(request.context, "review")


def _operations(
    operations: Sequence[Mapping[str, Any] | OperationBase],
) -> tuple[OperationBase, ...]:
    """Normalize operation bases from records or objects."""
    built: list[OperationBase] = []
    for item in operations:
        if isinstance(item, OperationBase):
            built.append(item)
        else:
            built.append(
                OperationBase(target=str(item.get("target", "")), base_hash=item.get("base_hash"))
            )
    return tuple(built)


def _operation_dicts(typed: Any) -> tuple[Mapping[str, Any], ...]:
    """Return the operations of a typed proposal as dictionaries."""
    built: list[Mapping[str, Any]] = []
    for item in getattr(typed, "operations", ()):
        if isinstance(item, Mapping):
            built.append(item)
        else:
            built.append(
                {
                    "target": str(getattr(item, "target", "")),
                    "base_hash": getattr(item, "base_hash", None),
                    "source": str(getattr(item, "source", "")),
                }
            )
    return tuple(built)


def _record_hash(typed: Any) -> str:
    """Return the hash of one typed proposal record."""
    import json

    return hashlib.sha256(json.dumps(typed.as_record(), sort_keys=True).encode("utf-8")).hexdigest()


def _scan_locator_hash(layout: Any, locator: str) -> str:
    """Return the hash of the live bytes at a vault-relative locator."""
    if layout is None:
        return hashlib.sha256(locator.encode("utf-8")).hexdigest()
    path = layout.root / locator
    if path.is_file():
        return hashlib.sha256(path.read_bytes()).hexdigest()
    return hashlib.sha256(locator.encode("utf-8")).hexdigest()


def _locator_hash(locator: str) -> str:
    """Return the hash of the live bytes at a locator, or a hash of its name."""
    path = Path(locator)
    if path.is_file():
        return hashlib.sha256(path.read_bytes()).hexdigest()
    return hashlib.sha256(locator.encode("utf-8")).hexdigest()


def _outcome(
    request: CliRequest, verdict: str, band: int, codes: Sequence[str], data: Mapping[str, Any]
) -> int:
    """Render one review outcome."""
    registry = reason_registry(request.context)
    details = tuple(detail_or_plain(registry, code) for code in codes)
    return emit(
        Outcome(verdict=verdict, band=band, details=details, data=dict(data)),
        as_json=bool(request.flag("as_json")),
    )


def _renew_command(request: CliRequest) -> int:
    """Open outdated cases again, for a person who pressed Renew."""
    return for_a_button(_sync_command(request))


def _sync_command(request: CliRequest) -> int:
    """Open cases from durable truth and exit with the queue band."""
    module = _review(request)
    if module is None:
        return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})
    blocked, codes = module.queue_blocked()
    if blocked:
        return _outcome(request, "blocked", int(ExitBand.BLOCKED), codes, {})

    opened, merged, codes = module.sync()
    if opened == 0 and merged == 0 and "CASE_STALE" not in codes:
        return _outcome(
            request,
            "no_work",
            int(ExitBand.NO_WORK),
            ("CASE_NO_WORK",),
            {"open_cases": len([item for item in module.cases() if item.state == STATE_OPEN])},
        )
    return _outcome(
        request,
        "queued",
        int(ExitBand.QUEUED),
        codes,
        {
            "opened": opened,
            "merged": merged,
            "open_cases": len([item for item in module.cases() if item.state == STATE_OPEN]),
        },
    )


def _list_command(request: CliRequest) -> int:
    """List the cases."""
    module = _review(request)
    if module is None:
        return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})
    cases = module.cases()
    return _outcome(
        request,
        "listed",
        int(ExitBand.DONE),
        ("CASE_OPENED",) if cases else ("CASE_NO_WORK",),
        {
            "cases": [item.as_dict() for item in cases],
            "count": len(cases),
            "open": len([item for item in cases if item.state == STATE_OPEN]),
        },
    )


def _show_command(request: CliRequest) -> int:
    """Show one case."""
    module = _review(request)
    if module is None:
        return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})
    case = module.case(str(request.option("case_id", "")))
    if case is None:
        case_id = str(request.option("case_id", ""))
        if module.case_is_broken(case_id):
            return _outcome(
                request,
                "invalid",
                int(ExitBand.VALIDATION_FAILED),
                ("CASE_RECORD_INVALID",),
                {"case_id": case_id, "reason": "the record does not answer the pinned schema"},
            )
        return _outcome(
            request, "not_found", int(ExitBand.VALIDATION_FAILED), ("CASE_NOT_FOUND",), {}
        )
    return _outcome(
        request,
        "shown",
        int(ExitBand.DONE),
        (case.reason_code,),
        {"case": case.as_dict(), "stale": module.is_stale(case)},
    )


def _decide_command(request: CliRequest) -> int:
    """Take one decision from the command line."""
    module = _review(request)
    if module is None:
        return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})
    raw_fields = request.option("field", []) or []
    fields: dict[str, str] = {}
    for entry in raw_fields:
        text = str(entry)
        if "=" not in text:
            return _outcome(
                request,
                "malformed",
                int(ExitBand.VALIDATION_FAILED),
                ("DECISION_MALFORMED",),
                {"problem": f"--field needs KEY=VALUE, got {text}"},
            )
        key, _, value = text.partition("=")
        fields[key.strip()] = value
    raw_revision = str(request.option("revision", ""))
    revision: int | None = None
    if raw_revision:
        try:
            revision = int(raw_revision)
        except ValueError:
            return _outcome(
                request,
                "malformed",
                int(ExitBand.VALIDATION_FAILED),
                ("DECISION_MALFORMED",),
                {"problem": "--revision must be a number"},
            )
    result = module.decide(
        str(request.option("case_id", "")),
        action=str(request.option("action", "")),
        revision=revision,
        etag=str(request.option("etag", "")) or None,
        fields=fields,
        actor=acting_user(request, ""),
        note=str(request.option("note", "")),
    )
    band = {
        "recorded": int(ExitBand.DONE),
        "replay": int(ExitBand.DONE),
        "stale": int(ExitBand.STALE),
        "refused": int(ExitBand.VALIDATION_FAILED),
    }[result.kind]
    data: dict[str, Any] = {}
    if result.decision is not None:
        data["decision_id"] = result.decision.decision_id
        data["action"] = result.decision.action
    if result.case is not None:
        data["case_id"] = result.case.case_id
        data["case_state"] = result.case.state
        data["revision"] = result.case.revision
        data["etag"] = result.case.etag
    if result.problems:
        data["problems"] = list(result.problems)
    return _outcome(request, result.kind, band, result.codes, data)


_SETTLE_HELP = {
    "approve": "Approve the case and write what it proposes into the wiki at once.",
    "reject": "Reject the case; nothing is written. Say why with --note.",
    "defer": "Put the case off; it comes back later.",
}


def _settle_commands() -> tuple[CliCommand, ...]:
    """The console's buttons as commands (spec 0048 C-1): one per answer a person gives."""
    return tuple(
        CliCommand(
            name=action,
            help=help_text,
            module_name="review",
            handler=_settle_handler(action),
            args=(
                CliArgument(("case_id",), dest="case_id", nargs="?", default="", help="The case."),
                CliArgument(
                    ("--revision",),
                    dest="revision",
                    default="",
                    help="The revision you saw (the console fills it in).",
                ),
                CliArgument(
                    ("--etag",),
                    dest="etag",
                    default="",
                    help="The ETag you saw (the console fills it in).",
                ),
                CliArgument(
                    ("--note",),
                    dest="note",
                    default="",
                    required=action == "reject",
                    help="Why, in your own words (a rejection needs it).",
                ),
                CliArgument(
                    ("--actor",),
                    dest="actor",
                    default="",
                    help="Who answers, in a terminal; the console takes it from your sign-in.",
                ),
                *json_arg(),
            ),
        )
        for action, help_text in _SETTLE_HELP.items()
    )


def _settle_handler(action: str) -> Any:
    def handler(request: CliRequest) -> int:
        return _settle_command(request, action)

    handler.__doc__ = _SETTLE_HELP[action]
    return handler


def _settle_command(request: CliRequest, action: str) -> int:
    """Decide one case as a person; an approval is applied in the same step.

    The decision is the same typed decision as `kdx decide` (exact revision and ETag, the
    acting user recorded); approving then runs the transaction `kdx apply` would run, so a
    person's "yes" ends with the notes in the wiki or with the reason they are not.
    """
    module = _review(request)
    if module is None:
        return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})
    raw_revision = str(request.option("revision", "") or "")
    try:
        revision = int(raw_revision) if raw_revision else None
    except ValueError:
        return _outcome(
            request,
            "malformed",
            int(ExitBand.VALIDATION_FAILED),
            ("DECISION_MALFORMED",),
            {"problem": "--revision must be a number"},
        )
    note = str(request.option("note", "") or "").strip()
    if action == "reject" and not note:
        # the agent learns from the reason; a bare "no" teaches it nothing (spec 0048 C-1)
        return _outcome(
            request,
            "malformed",
            int(ExitBand.VALIDATION_FAILED),
            ("DECISION_MALFORMED",),
            {"problem": "a rejection needs a reason: write it in --note"},
        )
    result = module.decide(
        str(request.option("case_id", "")),
        action=action,
        revision=revision,
        etag=str(request.option("etag", "") or "") or None,
        actor=acting_user(request, ""),
        note=note,
    )
    data: dict[str, Any] = {"action": action}
    if result.case is not None:
        data["case_id"] = result.case.case_id
    if result.decision is None or result.kind not in ("recorded", "replay"):
        band = int(ExitBand.STALE) if result.kind == "stale" else int(ExitBand.VALIDATION_FAILED)
        if result.problems:
            data["problems"] = list(result.problems)
        return _outcome(request, result.kind, band, result.codes, data)
    data["decision_id"] = result.decision.decision_id
    if action != "approve":
        return _outcome(request, result.kind, int(ExitBand.DONE), result.codes, data)
    txn = module_instance(request.context, "txn")
    if txn is None:
        return _outcome(request, "recorded", int(ExitBand.DONE), result.codes, data)
    applied = txn.apply_decision(result.decision.decision_id)
    if applied.receipt is not None:
        data["changed"] = applied.receipt.changed
    if applied.problems:
        data["problems"] = list(applied.problems)
    band = {
        "applied": int(ExitBand.DONE),
        "replay": int(ExitBand.DONE),
        "held": int(ExitBand.HELD),
        "stale": int(ExitBand.STALE),
        "blocked": int(ExitBand.BLOCKED),
    }.get(applied.kind, int(ExitBand.VALIDATION_FAILED))
    return _outcome(request, applied.kind, band, (*result.codes, *applied.codes), data)


MODULE = ReviewModule()
