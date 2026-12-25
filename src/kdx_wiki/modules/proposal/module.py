"""proposal: semantic answers in, admissible typed proposals out.

Every check is deterministic and runs against the frozen contract: the payload answers a
pinned schema, every anchor is an exact excerpt from an assigned captured source,
coverage accounts for every assigned source, and every operation lands on the pinned
mutation allowlist. Fatal refusals write nothing; holds write a record and wait in
Review; a stale submission writes nothing and says so.
"""

from __future__ import annotations

import contextlib
from collections.abc import Mapping
from datetime import UTC, datetime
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

from kdx_wiki.contract.exitbands import OUTCOME_CODES, ExitBand, for_a_button
from kdx_wiki.contract.validate import load_schema, validate_payload
from kdx_wiki.domain import proposer as pr
from kdx_wiki.domain.assignment import STATE_ISSUED, STATE_SUBMITTED, proposals_dir_for
from kdx_wiki.domain.cases import cases_dir_for, load_cases
from kdx_wiki.domain.jsonio import loads as json_loads
from kdx_wiki.domain.layout import LAYER_RAW
from kdx_wiki.domain.proposal import (
    KIND_ACCEPTED,
    KIND_FATAL,
    KIND_HELD,
    KIND_STALE,
    MUTATION_KIND,
    MUTATION_SCHEMA,
    PROPOSAL_SCHEMA,
    TYPED_PROPOSAL_SCHEMA,
    IntakeResult,
    Operation,
    TypedProposal,
    broken_typed,
    evaluate_semantic,
    list_typed,
    load_semantic,
    now_iso,
    proposal_id_for,
    save_semantic,
    save_typed,
)
from kdx_wiki.domain.reasons import Outcome, Severity
from kdx_wiki.domain.services import (
    contract_dir_of,
    module_instance,
    one_writer,
    reason_registry,
    vault_layout,
)
from kdx_wiki.domain.sources import file_hash_of, read_bytes
from kdx_wiki.errors import CONFIG_ERRORS, RECORD_ERRORS, ProposalViolation, WikiError
from kdx_wiki.presentation import detail_or_plain, emit, json_arg
from kdx_wiki.version import stamps

SEVERITY_BY_NAME: dict[str, DiagnosticSeverity] = {
    Severity.INFO.value: DiagnosticSeverity.INFO,
    Severity.SUCCESS.value: DiagnosticSeverity.INFO,
    Severity.WARNING.value: DiagnosticSeverity.WARNING,
    Severity.REVIEW.value: DiagnosticSeverity.WARNING,
    Severity.ERROR.value: DiagnosticSeverity.ERROR,
}
BAND_FOR_KIND: dict[str, int] = {
    KIND_ACCEPTED: int(ExitBand.DONE),
    KIND_HELD: int(ExitBand.HELD),
    KIND_FATAL: int(ExitBand.VALIDATION_FAILED),
    KIND_STALE: int(ExitBand.STALE),
}


class ProposalModule(Module):
    """Receives semantic proposals, validates them, and writes the typed form durably."""

    name = "proposal"
    description = "Proposal intake: schema, verbatim anchors, coverage, allowlist, idempotence."
    version = "0.11.0"

    def __init__(self) -> None:
        super().__init__()
        self._semantic_schema: Mapping[str, Any] | None = None
        self._typed_schema: Mapping[str, Any] | None = None
        self._mutation_schema: Mapping[str, Any] | None = None

    def init(self, context: CoreContext) -> None:
        """Load the two pinned proposal schemas."""
        super().init(context)
        self._semantic_schema = None
        self._typed_schema = None
        self._mutation_schema = None
        contract_dir = contract_dir_of(context)
        if contract_dir is None:
            self.logger.warning("proposal has no contract directory to load its schemas from")
            return
        try:
            self._semantic_schema = load_schema(contract_dir, PROPOSAL_SCHEMA)
            self._typed_schema = load_schema(contract_dir, TYPED_PROPOSAL_SCHEMA)
            self._mutation_schema = load_schema(contract_dir, MUTATION_SCHEMA)
        except RECORD_ERRORS as exc:
            self.logger.error("a proposal schema is unusable", error=str(exc))

    def config_schema(self) -> ConfigSchema:
        """Declare the one bound this module owns: how big a submission may be."""
        return ConfigSchema(
            module=self.name,
            fields=(
                ConfigField(
                    "max_payload_bytes",
                    ConfigKind.INT,
                    262144,
                    label="The largest proposal (bytes)",
                    description="the largest semantic payload one submission may carry",
                ),
                ConfigField(
                    "proposer",
                    ConfigKind.STR,
                    pr.DEFAULT_MODE,
                    choices=pr.MODES,
                    label="Who writes the proposals",
                    description="who writes proposals (spec 0047): agents (default), "
                    "agents_then_robot, or robot",
                ),
                ConfigField(
                    "robot_wait_hours",
                    ConfigKind.INT,
                    pr.DEFAULT_WAIT_HOURS,
                    label="Hours before the robot files",
                    description="agents_then_robot: hours an agent has to answer a contract "
                    "before the robot files it; 0 = no wait",
                ),
            ),
        )

    def start(self) -> None:
        """P-5: the robot has a clock only when the owner asked for it."""
        super().start()
        if self.proposer_mode() != pr.MODE_AGENTS:
            with contextlib.suppress(*RECORD_ERRORS):
                self.scheduler.schedule(
                    pr.TICK_SECONDS, self._robot_tick, name="proposer-robot", module=self.name
                )

    def stop(self) -> None:
        with contextlib.suppress(*RECORD_ERRORS):
            self.scheduler.unschedule("proposer-robot")
        super().stop()

    def _robot_tick(self) -> None:
        with contextlib.suppress(*RECORD_ERRORS):
            self.robot_pass(trigger="scheduler")

    def proposer_mode(self) -> str:
        """The configured proposer; anything unknown means agents only."""
        try:
            return pr.mode_of(self.config.get("proposer", pr.DEFAULT_MODE))
        except RECORD_ERRORS:
            return pr.DEFAULT_MODE

    def _wait_hours(self) -> int:
        try:
            return max(int(self.config.get_int("robot_wait_hours", pr.DEFAULT_WAIT_HOURS)), 0)
        except CONFIG_ERRORS:
            return pr.DEFAULT_WAIT_HOURS

    def proposer_status(
        self, *, mode: str | None = None, now: datetime | None = None
    ) -> dict[str, Any]:
        """P-6: the mode, the open contract, and whether and when the robot may file it."""
        chosen = mode or self.proposer_mode()
        data: dict[str, Any] = {"mode": chosen, "wait_hours": self._wait_hours()}
        assignment_module = module_instance(self.context, "assignment")
        open_one = assignment_module.open() if assignment_module is not None else None
        if open_one is None or assignment_module.is_stale(open_one):
            data["state"] = pr.STATE_IDLE
            return data
        data.update({"assignment_id": open_one.assignment_id, "issued_at": open_one.issued_at})
        texts, unreadable = self._contract_texts(open_one)
        items, others = pr.submissions(open_one.sources, texts)
        data["submissions"] = [item.locator for item in items]
        if others or unreadable:
            data["state"] = pr.STATE_NOT_ELIGIBLE
            data["not_from_agents"] = sorted({*others, *unreadable})
            return data
        when = pr.timing(chosen, self._wait_hours(), open_one.issued_at, now or datetime.now(UTC))
        data["state"] = when.state
        if when.due_at:
            data["robot_at"] = when.due_at
        return data

    @one_writer
    def robot_pass(
        self, *, trigger: str = "scheduler", now: datetime | None = None
    ) -> tuple[dict[str, Any], IntakeResult | None]:
        """P-5: issue the contract if work waits, then file it when the mode allows.

        ``trigger="manual"`` is a person's explicit request and runs in any mode.
        """
        mode = pr.MODE_ROBOT if trigger == "manual" else self.proposer_mode()
        if mode == pr.MODE_AGENTS:
            return {"mode": mode, "state": pr.STATE_IDLE}, None
        assignment_module = module_instance(self.context, "assignment")
        if assignment_module is None:
            return {"mode": mode, "state": pr.STATE_IDLE}, None
        open_one = assignment_module.open()
        if open_one is None or assignment_module.is_stale(open_one):
            if self._answered(assignment_module):
                # The same change already has an answer waiting in Review (an agent's or
                # an earlier robot pass): issuing again would reopen it and file a duplicate.
                return {"mode": mode, "state": pr.STATE_IDLE, "answered": True}, None
            kind, _issued = assignment_module.issue()
            if kind not in {"issued", "current"}:
                return {"mode": mode, "state": pr.STATE_IDLE}, None
        status = self.proposer_status(mode=mode, now=now)
        if status["state"] != pr.STATE_READY:
            return status, None
        open_one = assignment_module.open()
        if open_one is None:
            return {"mode": mode, "state": pr.STATE_IDLE}, None
        texts, _unreadable = self._contract_texts(open_one)
        items, _others = pr.submissions(open_one.sources, texts)
        layout = vault_layout(self.context)
        if layout is None or not layout.creation_roots:
            return {**status, "state": pr.STATE_NOT_ELIGIBLE}, None
        held = self._waiting_in_review()
        fresh = [item for item in items if item.locator not in held]
        if not fresh:
            # Everything in the contract already waits for a person: filing it again would
            # only merge into the older case (P-8).
            return {**status, "state": pr.STATE_IDLE, "answered": True}, None
        payload = pr.payload(
            open_one.assignment_id,
            fresh,
            str(layout.creation_roots[0]),
            trigger=trigger,
            waiting=[item for item in items if item.locator in held],
        )
        result = self.submit(payload)
        self.logger.info(
            "the robot filed a proposal",
            assignment=open_one.assignment_id,
            outcome=result.kind,
            pages=len(items),
        )
        return {**status, "filed": True}, result

    def _waiting_in_review(self) -> set[str]:
        """Submissions a page of an accepted proposal holds in a case a person has not settled."""
        review = module_instance(self.context, "review")
        if review is None:
            return set()
        live = {
            str(case.base.proposal_id)
            for case in review.cases()
            if case.base.proposal_id and case.state in ("open", "decided")
        }
        return {
            str(item.get("candidate", ""))
            for proposal in self.records()
            if proposal.proposal_id in live
            for item in proposal.coverage
            if item.get("disposition") == "page"
        }

    @staticmethod
    def _answered(assignment_module: Any) -> bool:
        """Whether a submitted contract already covers the world as it is now."""
        live = assignment_module.fingerprints()
        if live is None:
            return False
        return any(
            item.state == STATE_SUBMITTED and item.scan_fingerprint == live[0]
            for item in assignment_module.records()
        )

    def _contract_texts(self, assignment: Any) -> tuple[Mapping[str, str], list[str]]:
        layout = vault_layout(self.context)
        if layout is None:
            return {}, [item.locator for item in assignment.sources]
        sources = {item.source_id: item for item in assignment.sources}
        return self._captured_texts(layout.layer_path(LAYER_RAW), sources)

    def folder(self) -> Path | None:
        """Return the durable folder holding typed proposals."""
        layout = vault_layout(self.context)
        if layout is None:
            return None
        return proposals_dir_for(layout.root, layout.durable_dir)

    def schemas(self) -> tuple[Mapping[str, Any] | None, Mapping[str, Any] | None]:
        """Return the pinned semantic and typed schemas."""
        return self._semantic_schema, self._typed_schema

    def find(self, proposal_id: str) -> TypedProposal | None:
        """Return one typed proposal by id."""
        for item in self.records():
            if item.proposal_id == proposal_id:
                return item
        return None

    def records(self) -> tuple[TypedProposal, ...]:
        """Return every readable typed proposal."""
        folder = self.folder()
        if folder is None or self._typed_schema is None:
            return ()
        return list_typed(folder, self._typed_schema)

    def semantic(self, proposal_id: str) -> Mapping[str, Any] | None:
        """Return the kept semantic payload, so a retry never re-reads the sources."""
        folder = self.folder()
        if folder is None:
            return None
        return load_semantic(folder, proposal_id)

    @one_writer
    def submit(self, payload: Mapping[str, Any]) -> IntakeResult:
        """Judge one submission against the frozen contract and write what it earns."""
        if str(payload.get("kind", "")) == MUTATION_KIND:
            return self.submit_mutation(payload)
        assignment_module = module_instance(self.context, "assignment")
        if assignment_module is None:
            return IntakeResult(kind=KIND_FATAL, codes=("PROPOSAL_UNKNOWN_ASSIGNMENT",))
        proposal_id = proposal_id_for(payload)
        replay = self._replay(assignment_module, proposal_id)
        if replay is not None:
            return replay
        assignment = assignment_module.open()
        if assignment is None:
            return IntakeResult(kind=KIND_FATAL, codes=("PROPOSAL_UNKNOWN_ASSIGNMENT",))
        named = str(payload.get("assignment_id") or "").strip()
        if named and named != assignment.assignment_id:
            known = assignment_module.record(named)
            if known is None:
                return IntakeResult(
                    kind=KIND_FATAL,
                    codes=("PROPOSAL_UNKNOWN_ASSIGNMENT",),
                    problems=(named,),
                )
            return IntakeResult(kind=KIND_STALE, codes=("PROPOSAL_STALE",), problems=(named,))
        if assignment_module.is_stale(assignment):
            return IntakeResult(
                kind=KIND_STALE,
                codes=("PROPOSAL_STALE",),
                problems=(assignment.assignment_id,),
            )
        if self._semantic_schema is None or self._typed_schema is None:
            return IntakeResult(
                kind=KIND_FATAL,
                codes=("PROPOSAL_MALFORMED",),
                problems=("the pinned proposal schemas are not loaded",),
            )
        layout = vault_layout(self.context)
        if layout is None:
            return IntakeResult(kind=KIND_FATAL, codes=("PROPOSAL_UNKNOWN_ASSIGNMENT",))
        sources = {item.source_id: item for item in assignment.sources}
        texts, unreadable = self._captured_texts(layout.layer_path(LAYER_RAW), sources)
        if unreadable:
            return IntakeResult(
                kind=KIND_FATAL, codes=("SOURCE_UNREADABLE",), problems=tuple(unreadable)
            )
        result = evaluate_semantic(
            payload,
            assignment=assignment,
            sources=sources,
            texts=texts,
            allow_actions=assignment_module.allow_actions(),
            forbidden_prefixes=assignment_module.forbidden_prefixes(),
            creation_roots=layout.creation_roots,
            live_hash=lambda target: self._live_hash(layout.root / target),
            schema=self._semantic_schema,
            proposal_id=proposal_id,
        )
        folder = self.folder()
        if folder is None:
            return IntakeResult(kind=KIND_FATAL, codes=("PROPOSAL_UNKNOWN_ASSIGNMENT",))
        if result.written and result.typed is not None:
            save_typed(folder, result.typed, self._typed_schema)
            save_semantic(folder, proposal_id, payload)
            assignment_module.note_submission(assignment.assignment_id, proposal_id, result.kind)
            if result.typed is not None:
                self._note_case(result.typed)
            return result
        used, state = assignment_module.note_correction(assignment.assignment_id)
        codes = tuple(result.codes)
        if state == "failed":
            codes = (*codes, "CORRECTION_EXHAUSTED")
        assignment_module.note_submission(assignment.assignment_id, proposal_id, "fatal")
        return IntakeResult(
            kind=result.kind,
            codes=codes,
            problems=(*result.problems, f"corrections used {used}"),
        )

    def submit_mutation(self, payload: Mapping[str, Any]) -> IntakeResult:
        """Admit one human-initiated mutation: no assignment, no anchors, one operation."""
        if self._mutation_schema is None or self._typed_schema is None:
            return IntakeResult(
                kind=KIND_FATAL,
                codes=("PROPOSAL_MALFORMED",),
                problems=("the pinned mutation schema is not loaded",),
            )
        problems = validate_payload(payload, self._mutation_schema)
        if problems:
            return IntakeResult(
                kind=KIND_FATAL,
                codes=("PROPOSAL_MALFORMED",),
                problems=tuple(problems),
            )
        folder = self.folder()
        if folder is None:
            return IntakeResult(kind=KIND_FATAL, codes=("PROPOSAL_UNKNOWN_ASSIGNMENT",))
        proposal_id = proposal_id_for(payload)
        already = self.find(proposal_id)
        review = module_instance(self.context, "review")
        if already is not None and review is not None:
            live = any(
                case.base.proposal_id == proposal_id and case.state in ("open", "decided")
                for case in review.cases()
            )
            if live:
                # The same mutation while its case is still waiting is a replay: nothing is
                # rewritten. Once the case is finished, repeating it starts a new round.
                return IntakeResult(kind=KIND_HELD, codes=("LAYOUT_MOVE_QUEUED",), typed=already)
        operations = tuple(
            Operation(
                action=str(item["action"]),
                target=str(item["target"]),
                base_hash=str(item["base_hash"]),
                title="",
                body="",
                sources=(),
                anchors=(),
                source=str(item["source"]),
            )
            for item in payload.get("operations", ())
        )
        typed = TypedProposal(
            proposal_id=proposal_id,
            assignment_id="",
            base_fingerprint=str(payload["base_fingerprint"]),
            outcome="supported",
            state="held",
            operations=operations,
            uncertainties=(),
            coverage=(),
            reason_codes=("LAYOUT_MOVE_QUEUED",),
            stamps=dict(stamps()),
            invoker=str(payload.get("actor", "")),
            trigger=str(payload.get("trigger", "")),
            received_at=now_iso(),
            case_kind=str(payload.get("case_kind", "")),
        )
        try:
            save_typed(folder, typed, self._typed_schema)
        except ProposalViolation as exc:
            return IntakeResult(
                kind=KIND_FATAL,
                codes=("PROPOSAL_MALFORMED",),
                problems=(str(exc),),
            )
        self._note_case(typed)
        return IntakeResult(kind=KIND_HELD, codes=("LAYOUT_MOVE_QUEUED",), typed=typed)

    def _note_case(self, typed: Any) -> None:
        """Every durable proposal earns exactly one review case."""
        review = module_instance(self.context, "review")
        if review is None:
            return
        try:
            review.open_for_proposal(typed.proposal_id)
        except (WikiError, OSError, ValueError):  # a review failure never loses a durable proposal
            return

    def _replay(self, assignment_module: Any, proposal_id: str) -> IntakeResult | None:
        """Return the recorded answer for a payload already submitted, if there is one."""
        for record in assignment_module.records():
            for submission in record.submissions:
                if submission.proposal_id == proposal_id:
                    kind = submission.outcome
                    if kind not in (KIND_ACCEPTED, KIND_HELD):
                        kind = KIND_FATAL
                    return IntakeResult(
                        kind=kind,
                        codes=("PROPOSAL_REPLAY",),
                        typed=self.find(proposal_id),
                        problems=(record.assignment_id, submission.outcome),
                    )
        found = self.find(proposal_id)
        if found is not None:
            kind = found.state
            if kind not in (KIND_ACCEPTED, KIND_HELD):
                kind = KIND_FATAL
            return IntakeResult(
                kind=kind,
                codes=("PROPOSAL_REPLAY",),
                typed=found,
                problems=(found.assignment_id, found.state),
            )
        return None

    def _captured_texts(
        self, layer: Path, sources: Mapping[str, Any]
    ) -> tuple[Mapping[str, str], list[str]]:
        """Read the captured text of every assigned source, and name what could not be read."""
        texts: dict[str, str] = {}
        unreadable: list[str] = []
        for source_id, frozen in sources.items():
            path = layer / frozen.locator
            if not path.is_file():
                unreadable.append(frozen.locator)
                continue
            try:
                data = read_bytes(path)
            except RECORD_ERRORS:
                unreadable.append(frozen.locator)
                continue
            texts[source_id] = data.decode("utf-8")
        return texts, unreadable

    def _live_hash(self, path: Path) -> str | None:
        """Return the hash of a live target, or None when it does not exist yet."""
        if not path.is_file():
            return None
        try:
            return file_hash_of(path.read_bytes())
        except OSError:
            return None

    def diagnostics(self) -> tuple[DiagnosticCheck, ...]:
        """Report the proposal set and any record that broke the pinned schema."""
        registry = reason_registry(self.context)
        folder = self.folder()
        if folder is None:
            return (
                DiagnosticCheck(
                    name="proposals",
                    message="proposal has no vault layout to store its records in",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Configure modules.vault.root.",
                    module=self.name,
                ),
            )
        checks: list[DiagnosticCheck] = []
        if self._typed_schema is not None:
            for name in broken_typed(folder, self._typed_schema):
                detail = detail_or_plain(registry, "PROPOSAL_MALFORMED", (name,))
                checks.append(
                    DiagnosticCheck(
                        name="record-invalid",
                        message=f"{detail.code}: {name}",
                        severity=DiagnosticSeverity.ERROR,
                        hint=detail.next_action,
                        module=self.name,
                    )
                )
        held = self._still_held()
        for item in held:
            detail = detail_or_plain(registry, "PROPOSAL_HELD", (item.proposal_id,))
            checks.append(
                DiagnosticCheck(
                    name="proposal-held",
                    message=f"{detail.code}: {item.proposal_id} waits in Review",
                    severity=DiagnosticSeverity.WARNING,
                    hint=detail.next_action,
                    module=self.name,
                )
            )
        if not checks:
            detail = detail_or_plain(registry, "PROPOSAL_ACCEPTED")
            checks.append(
                DiagnosticCheck(
                    name="proposals",
                    message=f"{detail.code}: {len(self.records())} typed proposals recorded",
                    severity=DiagnosticSeverity.INFO,
                    module=self.name,
                )
            )
        return tuple(checks)

    def _still_held(self) -> list[Any]:
        """Report a held proposal only while its case still waits for attention."""
        held = [item for item in self.records() if item.state == KIND_HELD]
        layout = vault_layout(self.context)
        contract_dir = contract_dir_of(self.context)
        if layout is None or contract_dir is None or not held:
            return held
        schema = load_schema(contract_dir, "schemas/case.schema.json")
        if schema is None:
            return held
        folder = cases_dir_for(layout.root, layout.durable_dir)
        states = {
            case.base.proposal_id: case.state
            for case in load_cases(folder, schema)
            if case.base.proposal_id
        }
        awaiting = ("open", "decided", "stale")
        return [
            item
            for item in held
            if item.proposal_id not in states or states[item.proposal_id] in awaiting
        ]

    def health(self) -> dict[str, Any]:
        """Report the proposal set for operators."""
        data = super().health()
        records = self.records()
        data.update(
            {
                "proposals": len(records),
                "accepted": sum(1 for item in records if item.state == KIND_ACCEPTED),
                "held": sum(1 for item in records if item.state == KIND_HELD),
                "schemas_loaded": (
                    self._semantic_schema is not None and self._typed_schema is not None
                ),
            }
        )
        return data

    def register_cli(self, surface: CliSurface) -> None:
        """Contribute 'kdx propose' and 'kdx proposals show|list'.

        The plural is deliberate: the chassis owns the verb 'proposal' since 0.5.3.
        """
        surface.add_command(
            CliCommand(
                name="propose",
                outcome_codes=OUTCOME_CODES,
                help="Submit one semantic proposal against the open work contract.",
                module_name=self.name,
                role="contributor",  # spec 0047 P-1: agents write proposals, people decide
                handler=_propose_command,
                args=(
                    CliArgument(
                        ("path",),
                        dest="path",
                        nargs="?",
                        default="",
                        help="The payload file, or '-' to read it from stdin.",
                    ),
                    CliArgument(
                        ("--payload",),
                        dest="payload",
                        type="str",
                        default="",
                        help="The payload as JSON text (what an agent over MCP sends).",
                    ),
                    *json_arg(),
                ),
            )
        )
        surface.add_command(
            CliCommand(
                name="proposals",
                outcome_codes=OUTCOME_CODES,
                help="Read the durable typed proposals.",
                module_name=self.name,
                role="viewer",
                subcommands=(
                    CliCommand(
                        name="show",
                        help="Show one typed proposal.",
                        module_name=self.name,
                        role="viewer",
                        handler=_show_command,
                        args=(
                            CliArgument(
                                ("proposal_id",),
                                dest="proposal_id",
                                nargs="?",
                                default="",
                                help="The proposal id to show.",
                            ),
                            *json_arg(),
                        ),
                    ),
                    CliCommand(
                        name="list",
                        help="List the typed proposals.",
                        module_name=self.name,
                        role="viewer",
                        handler=_list_command,
                        args=json_arg(),
                    ),
                    CliCommand(
                        name="proposer",
                        help="Who writes proposals, and whether the robot may file the open work.",
                        module_name=self.name,
                        role="viewer",
                        handler=_proposer_command,
                        args=json_arg(),
                    ),
                    CliCommand(
                        name="robot",
                        help="Let the model-free robot file the open agent submissions now.",
                        module_name=self.name,
                        handler=_robot_command,
                        args=json_arg(),
                    ),
                    CliCommand(
                        name="collect",
                        help="The console's button: robot, and exit 0 when the notes are filed.",
                        module_name=self.name,
                        handler=_collect_command,
                        args=json_arg(),
                    ),
                ),
            )
        )


def _proposal(request: CliRequest) -> Any:
    """Return the proposal module through the registry, or None."""
    return module_instance(request.context, "proposal")


def _read_payload(request: CliRequest, module: Any) -> tuple[Mapping[str, Any] | None, str]:
    """Read the submitted payload from a file or stdin; return the problem name on failure."""
    inline = str(request.option("payload", "") or "")
    target = str(request.option("path") or "").strip()
    caller = getattr(request, "caller", None)
    if inline:
        target = "--payload"
        raw: str | bytes = inline
    elif not target:
        return None, "no payload given: kdx propose FILE|- or --payload JSON"
    elif caller is not None and not caller.allows("operator"):
        # Spec 0047 P-1: a remote agent never makes the daemon read a path on its host.
        return None, "a remote caller below operator sends the payload with --payload JSON"
    else:
        try:
            raw = sys_stdin().read() if target == "-" else Path(target).read_bytes()
        except OSError as exc:
            return None, f"{target} could not be read: {exc.strerror or exc}"
    raw = raw.encode("utf-8") if isinstance(raw, str) else bytes(raw)
    bound = int(module.config.get_int("max_payload_bytes", 262144))
    if len(raw) > bound:
        return None, f"{target} is larger than the {bound}-byte payload bound"
    try:
        payload = json_loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        return None, f"{target} is not readable JSON: {exc}"
    if not isinstance(payload, dict):
        return None, f"{target} must hold one JSON object"
    mutation = str(payload.get("kind", "")) == MUTATION_KIND
    if mutation and caller is not None and not caller.allows("operator"):
        # A human-initiated mutation carries no anchors; an agent always cites its sources.
        return None, "a mutation without anchors is a person's request, not an agent's"
    return payload, ""


def sys_stdin() -> Any:
    """Return the standard input stream."""
    import sys

    return sys.stdin


def _propose_command(request: CliRequest) -> int:
    """Submit one proposal and exit with the band its outcome earned."""
    context = request.context
    as_json = bool(request.flag("as_json"))
    registry = reason_registry(context)
    module = _proposal(request)
    if module is None:
        return emit(
            Outcome(verdict="unregistered", band=int(ExitBand.ENVIRONMENT)), as_json=as_json
        )
    payload, problem = _read_payload(request, module)
    if payload is None:
        return emit(
            Outcome(
                verdict="malformed",
                band=int(ExitBand.VALIDATION_FAILED),
                details=(detail_or_plain(registry, "PROPOSAL_MALFORMED"),),
                data={"error": problem},
            ),
            as_json=as_json,
        )
    try:
        result = module.submit(payload)
    except ProposalViolation as exc:
        return emit(
            Outcome(
                verdict="refused",
                band=int(ExitBand.VALIDATION_FAILED),
                details=(detail_or_plain(registry, exc.code),),
                data={"error": str(exc)},
            ),
            as_json=as_json,
        )
    codes = result.codes
    if not codes:
        codes = ("PROPOSAL_ACCEPTED",)
    if result.kind == KIND_ACCEPTED and "PROPOSAL_REPLAY" not in codes:
        abstained = result.typed is not None and result.typed.outcome == "abstain"
        codes = ("PROPOSAL_ABSTAINED",) if abstained else ("PROPOSAL_ACCEPTED", *codes)
    details = tuple(detail_or_plain(registry, code) for code in dict.fromkeys(codes))
    return emit(
        Outcome(
            verdict=result.kind,
            band=BAND_FOR_KIND[result.kind],
            details=details,
            data={
                "problems": list(result.problems),
                "proposal": result.typed.as_dict() if result.typed is not None else {},
            },
        ),
        as_json=as_json,
    )


def _show_command(request: CliRequest) -> int:
    """Show one typed proposal, or refuse an unknown id."""
    context = request.context
    as_json = bool(request.flag("as_json"))
    registry = reason_registry(context)
    module = _proposal(request)
    if module is None:
        return emit(
            Outcome(verdict="unregistered", band=int(ExitBand.ENVIRONMENT)), as_json=as_json
        )
    proposal_id = str(request.option("proposal_id") or "").strip()
    found = module.find(proposal_id) if proposal_id else None
    if found is None:
        return emit(
            Outcome(
                verdict="not_found",
                band=int(ExitBand.VALIDATION_FAILED),
                details=(detail_or_plain(registry, "PROPOSAL_UNKNOWN_ASSIGNMENT", (proposal_id,)),),
            ),
            as_json=as_json,
        )
    code = "PROPOSAL_HELD" if found.state == KIND_HELD else "PROPOSAL_ACCEPTED"
    return emit(
        Outcome(
            verdict="found",
            band=int(ExitBand.DONE),
            details=(detail_or_plain(registry, code, (found.proposal_id,)),),
            data={"proposal": found.as_dict(), "assignment_state": STATE_ISSUED},
        ),
        as_json=as_json,
    )


def _list_command(request: CliRequest) -> int:
    """List the typed proposals."""
    context = request.context
    as_json = bool(request.flag("as_json"))
    module = _proposal(request)
    if module is None:
        return emit(
            Outcome(verdict="unregistered", band=int(ExitBand.ENVIRONMENT)), as_json=as_json
        )
    records = module.records()
    return emit(
        Outcome(
            verdict="listed",
            band=int(ExitBand.DONE),
            details=(detail_or_plain(reason_registry(context), "TYPED_PROPOSAL_WRITTEN"),),
            data={
                "count": len(records),
                "proposals": [
                    {
                        "proposal_id": item.proposal_id,
                        "state": item.state,
                        "outcome": item.outcome,
                        "operations": len(item.operations),
                    }
                    for item in records
                ],
            },
        ),
        as_json=as_json,
    )


MODULE = ProposalModule()


def _proposer_command(request: CliRequest) -> int:
    """P-6: show the proposer mode and what the robot would do with the open work."""
    as_json = bool(request.flag("as_json"))
    module = _proposal(request)
    if module is None:
        return emit(
            Outcome(verdict="unregistered", band=int(ExitBand.ENVIRONMENT)), as_json=as_json
        )
    status = module.proposer_status()
    code = pr.CODE_FOR_STATE[str(status["state"])]
    return emit(
        Outcome(
            verdict=str(status["state"]),
            band=int(ExitBand.DONE),
            details=(detail_or_plain(reason_registry(request.context), code),),
            data=status,
        ),
        as_json=as_json,
    )


def _collect_command(request: CliRequest) -> int:
    """File what agents handed in, for a person who pressed Move to Review."""
    return for_a_button(_robot_command(request))


def _robot_command(request: CliRequest) -> int:
    """P-5: one robot pass now, at a person's request, in any mode."""
    as_json = bool(request.flag("as_json"))
    registry = reason_registry(request.context)
    module = _proposal(request)
    if module is None:
        return emit(
            Outcome(verdict="unregistered", band=int(ExitBand.ENVIRONMENT)), as_json=as_json
        )
    status, result = module.robot_pass(trigger="manual")
    if result is None:
        state = str(status["state"])
        band = ExitBand.HELD if state == pr.STATE_NOT_ELIGIBLE else ExitBand.NO_WORK
        return emit(
            Outcome(
                verdict=state,
                band=int(band),
                details=(detail_or_plain(registry, pr.CODE_FOR_STATE[state]),),
                data=status,
            ),
            as_json=as_json,
        )
    codes = tuple(result.codes)
    if result.kind == KIND_ACCEPTED and "PROPOSAL_REPLAY" not in codes:
        codes = ("PROPOSAL_ACCEPTED", *codes)
    codes = (pr.FILED, *codes)
    return emit(
        Outcome(
            verdict=result.kind,
            band=BAND_FOR_KIND[result.kind],
            details=tuple(detail_or_plain(registry, code) for code in dict.fromkeys(codes)),
            data={
                **status,
                "problems": list(result.problems),
                "proposal": result.typed.as_dict() if result.typed is not None else {},
            },
        ),
        as_json=as_json,
    )
