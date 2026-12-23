"""assignment: the system issues the bounded work contract, never the agent.

On work_required the scope is frozen: the sources, the read paths, the allowed actions,
the stop conditions, the numeric limits, and the hashes of the scan, the editorial
contract, and the bundle it was taken on. When any of them move, the contract is stale —
decided by recomputing hashes, never by a clock.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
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

from assay_wiki.contract.exitbands import OUTCOME_CODES, ExitBand
from assay_wiki.contract.validate import load_schema
from assay_wiki.domain.assignment import (
    ASSIGNMENT_SCHEMA,
    EDITORIAL_SCHEMA,
    STATE_FAILED,
    STATE_ISSUED,
    STATE_STALE,
    STATE_SUBMITTED,
    Assignment,
    FrozenSource,
    Limits,
    Submission,
    assignments_dir_for,
    broken_assignments,
    editorial_fingerprint_of,
    editorial_path,
    freeze,
    load_allowlist,
    load_assignments,
    now_iso,
    open_assignment,
    read_editorial,
    save_assignment,
    with_state,
)
from assay_wiki.domain.layout import LAYER_RAW
from assay_wiki.domain.reasons import Outcome, Severity
from assay_wiki.domain.scan import ScanReport
from assay_wiki.domain.services import (
    bundle_report,
    contract_dir_of,
    module_instance,
    one_writer,
    reason_registry,
    scan_report,
    source_records,
    vault_layout,
)
from assay_wiki.domain.sources import identity_for
from assay_wiki.domain.verdict import STATE_BLOCKED, STATE_NO_WORK, Verdict
from assay_wiki.errors import RECORD_ERRORS, AssignmentViolation
from assay_wiki.presentation import detail_or_plain, emit, json_arg

SEVERITY_BY_NAME: dict[str, DiagnosticSeverity] = {
    Severity.INFO.value: DiagnosticSeverity.INFO,
    Severity.SUCCESS.value: DiagnosticSeverity.INFO,
    Severity.WARNING.value: DiagnosticSeverity.WARNING,
    Severity.REVIEW.value: DiagnosticSeverity.WARNING,
    Severity.ERROR.value: DiagnosticSeverity.ERROR,
}


class AssignmentModule(Module):
    """Freezes, stores, and judges the bounded work contracts."""

    name = "assignment"
    description = "The frozen bounded work contract: scope, limits, and staleness by hash."
    version = "0.8.1"

    def __init__(self) -> None:
        super().__init__()
        self._schema: Mapping[str, Any] | None = None
        self._editorial_schema: Mapping[str, Any] | None = None
        self._allow_actions: tuple[Mapping[str, Any], ...] = ()
        self._forbidden: tuple[str, ...] = ()
        self._allowlist_problem: str = ""

    def init(self, context: CoreContext) -> None:
        """Load the pinned schemas and the mutation allowlist this module enforces."""
        super().init(context)
        self._schema = None
        self._editorial_schema = None
        self._allow_actions = ()
        self._forbidden = ()
        self._allowlist_problem = ""
        contract_dir = contract_dir_of(context)
        if contract_dir is None:
            self.logger.warning("assignment has no contract directory to load from")
            return
        try:
            self._schema = load_schema(contract_dir, ASSIGNMENT_SCHEMA)
            self._editorial_schema = load_schema(contract_dir, EDITORIAL_SCHEMA)
        except RECORD_ERRORS as exc:
            self.logger.error("an assignment schema is unusable", error=str(exc))
        try:
            self._allow_actions, self._forbidden = load_allowlist(contract_dir)
        except AssignmentViolation as exc:
            self._allowlist_problem = str(exc)
            self.logger.error("the mutation allowlist is unusable", error=str(exc))

    def config_schema(self) -> ConfigSchema:
        """Declare the numeric limits a frozen contract carries."""
        return ConfigSchema(
            module=self.name,
            fields=(
                ConfigField(
                    "max_sources", ConfigKind.INT, 40, description="sources one contract may assign"
                ),
                ConfigField(
                    "max_pages", ConfigKind.INT, 12, description="pages one proposal may offer"
                ),
                ConfigField(
                    "max_anchors", ConfigKind.INT, 60, description="anchors one proposal may carry"
                ),
                ConfigField(
                    "max_bytes_per_page",
                    ConfigKind.INT,
                    16384,
                    description="body bytes one proposed page may hold",
                ),
            ),
        )

    def limits(self) -> Limits:
        """Return the configured limits as frozen numbers."""
        config = self.config
        return Limits(
            max_sources=config.get_int("max_sources", 40),
            max_pages=config.get_int("max_pages", 12),
            max_anchors=config.get_int("max_anchors", 60),
            max_bytes_per_page=config.get_int("max_bytes_per_page", 16384),
        )

    def allow_actions(self) -> tuple[Mapping[str, Any], ...]:
        """Return the pinned mutation allowlist actions."""
        return self._allow_actions

    def forbidden_prefixes(self) -> tuple[str, ...]:
        """Return the prefixes no operation may write into."""
        return self._forbidden

    def folder(self) -> Path | None:
        """Return the durable folder holding the contracts."""
        layout = vault_layout(self.context)
        if layout is None:
            return None
        return assignments_dir_for(layout.root, layout.durable_dir)

    def schema(self) -> Mapping[str, Any] | None:
        """Return the pinned assignment schema."""
        return self._schema

    def editorial(self) -> tuple[Mapping[str, Any], bool]:
        """Return the editorial contract and whether the built-in defaults were used."""
        layout = vault_layout(self.context)
        if layout is None or self._editorial_schema is None:
            from assay_wiki.domain.assignment import DEFAULT_EDITORIAL

            return DEFAULT_EDITORIAL, True
        return read_editorial(
            editorial_path(layout.root, layout.durable_dir), self._editorial_schema
        )

    def records(self) -> tuple[Assignment, ...]:
        """Return every readable contract record."""
        folder = self.folder()
        if folder is None or self._schema is None:
            return ()
        return load_assignments(folder, self._schema)

    def record(self, assignment_id: str) -> Assignment | None:
        """Return one contract by id."""
        for item in self.records():
            if item.assignment_id == assignment_id:
                return item
        return None

    def open(self) -> Assignment | None:
        """Return the one contract that accepts submissions."""
        return open_assignment(self.records())

    def is_stale(self, assignment: Assignment) -> bool:
        """Decide staleness by recomputing the frozen fingerprints."""
        current = self.fingerprints()
        if current is None:
            return True
        scan, editorial, bundle = current
        return (
            assignment.scan_fingerprint != scan
            or assignment.editorial_fingerprint != editorial
            or assignment.bundle_fingerprint != bundle
        )

    def fingerprints(self, report: ScanReport | None = None) -> tuple[str, str, str] | None:
        """Return the live scan, editorial, and bundle fingerprints.

        Live means a fresh scan unless *report* is one just taken (spec 0047 P-9): a daemon
        runs for days, and the scan it took at start does not know the notes handed in since.
        """
        if report is None:
            report = self._fresh_scan()
        bundle = bundle_report(self.context)
        if report is None or bundle is None or not bundle.ok:
            return None
        try:
            editorial, _ = self.editorial()
        except AssignmentViolation:
            return None
        return report.fingerprint, editorial_fingerprint_of(editorial), bundle.fingerprint

    def _fresh_scan(self) -> ScanReport | None:
        scan = module_instance(self.context, "scan")
        fresh = getattr(scan, "rescan", None)
        return fresh() if callable(fresh) else scan_report(self.context)

    @one_writer
    def issue(self) -> tuple[str, Assignment | None]:
        """Freeze the next contract, or report why there is nothing to freeze."""
        verdict: Verdict | None = _verdict(self.context)
        if verdict is None:
            return "unregistered", None
        if verdict.state == STATE_BLOCKED:
            return "blocked", None
        if verdict.state == STATE_NO_WORK:
            return "no_work", None
        report = scan_report(self.context)  # the one the verdict just took
        live = self.fingerprints(report)
        if report is None or live is None:
            return "blocked", None
        scan, editorial_hash, bundle_hash = live
        open_one = self.open()
        if open_one is not None and not self.is_stale(open_one):
            return "current", open_one
        changed = self._changed_locators(report)
        sources = self._freeze_sources(changed)
        if not sources:
            return "no_work", None
        layout = vault_layout(self.context)
        if layout is None:
            return "unregistered", None
        stop = [
            "stop after the frozen page and anchor limits are reached",
            "stop when an excerpt cannot be copied verbatim from an assigned source",
        ]
        for locator in report.vanished_locators:
            stop.append(f"the registered source {locator} is gone from the capture layer")
        for locator in report.drifted_locators:
            stop.append(
                f"{locator} drifted after capture: cite the registered capture, not the edit"
            )
        assignment = freeze(
            scan_fingerprint=scan,
            editorial_fingerprint=editorial_hash,
            bundle_fingerprint=bundle_hash,
            sources=sources,
            read_paths=[f"{layout.layer_folder(LAYER_RAW)}/{item.locator}" for item in sources]
            + list(layout.creation_roots),
            allowed_actions=[str(item.get("name", "")) for item in self._allow_actions],
            stop_conditions=stop,
            limits=self.limits(),
            revision=(open_one.revision + 1) if open_one is not None else 1,
        )
        folder = self.folder()
        if folder is None or self._schema is None:
            return "unregistered", None
        if not assignment.allowed_actions:
            return "blocked", None
        existing = self.record(assignment.assignment_id)
        if existing is not None:
            if existing.state == STATE_FAILED:
                # The second structural failure closed this contract; it is never reopened.
                return "current", existing
            if existing.state == STATE_SUBMITTED:
                # A further round on the same world keeps the history of the earlier rounds.
                reopened = with_state(existing, STATE_ISSUED)
                save_assignment(folder, reopened, self._schema)
                return "issued", reopened
        if open_one is not None:
            save_assignment(folder, with_state(open_one, STATE_STALE), self._schema)
        save_assignment(folder, assignment, self._schema)
        return "issued", assignment

    def _changed_locators(self, report: ScanReport) -> tuple[str, ...]:
        """Return the locators this contract must cover."""
        return tuple(sorted({*report.new_locators, *report.drifted_locators}))

    def _freeze_sources(self, locators: Sequence[str]) -> tuple[FrozenSource, ...]:
        """Build the frozen source set: registered identity when it exists, computed when not."""
        layout = vault_layout(self.context)
        if layout is None:
            return ()
        layer = layout.layer_path(LAYER_RAW)
        by_locator = {record.locator: record for record in source_records(self.context)}
        frozen: list[FrozenSource] = []
        for locator in locators:
            record = by_locator.get(locator)
            if record is not None:
                frozen.append(
                    FrozenSource(
                        source_id=record.source_id,
                        locator=record.locator,
                        body_hash=record.body_hash,
                    )
                )
                continue
            path = layer / locator
            if not path.is_file():
                continue
            try:
                identity = identity_for(path, locator)
            except RECORD_ERRORS:
                continue
            frozen.append(
                FrozenSource(
                    source_id=identity.source_id,
                    locator=locator,
                    body_hash=identity.body_hash,
                )
            )
        return tuple(frozen)

    @one_writer
    def note_submission(self, assignment_id: str, proposal_id: str, outcome: str) -> None:
        """Record one submission and move the contract to submitted when it stuck."""
        folder = self.folder()
        if folder is None or self._schema is None:
            return
        current = self.record(assignment_id)
        if current is None or current.state != STATE_ISSUED:
            return
        state = STATE_SUBMITTED if outcome in ("accepted", "held") else current.state
        save_assignment(
            folder,
            with_state(
                current,
                state,
                submissions=(*current.submissions, Submission(proposal_id, outcome, now_iso())),
            ),
            self._schema,
        )

    @one_writer
    def note_correction(self, assignment_id: str) -> tuple[int, str]:
        """Count one structural failure; the second one closes the contract."""
        folder = self.folder()
        if folder is None or self._schema is None:
            return 0, ""
        current = self.record(assignment_id)
        if current is None:
            return 0, ""
        used = current.corrections_used + 1
        state = "failed" if used >= 2 else current.state
        save_assignment(folder, with_state(current, state, corrections_used=used), self._schema)
        return used, state

    def diagnostics(self) -> tuple[DiagnosticCheck, ...]:
        """Report the contracts: open, stale, failed, and unreadable records."""
        registry = reason_registry(self.context)
        checks: list[DiagnosticCheck] = []
        if self._allowlist_problem:
            detail = detail_or_plain(registry, "ALLOWLIST_INVALID")
            checks.append(
                DiagnosticCheck(
                    name="allowlist",
                    message=f"{detail.code}: {self._allowlist_problem}",
                    severity=DiagnosticSeverity.ERROR,
                    hint=detail.next_action,
                    module=self.name,
                )
            )
        folder = self.folder()
        if folder is None:
            return (
                DiagnosticCheck(
                    name="assignments",
                    message="assignment has no vault layout to store its contracts in",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Configure modules.vault.root.",
                    module=self.name,
                ),
            )
        if self._schema is not None:
            for name in broken_assignments(folder, self._schema):
                detail = detail_or_plain(registry, "ASSIGNMENT_RECORD_INVALID", (name,))
                checks.append(
                    DiagnosticCheck(
                        name="record-invalid",
                        message=f"{detail.code}: {name}",
                        severity=DiagnosticSeverity.ERROR,
                        hint=detail.next_action,
                        module=self.name,
                    )
                )
        for item in self.records():
            if item.state == STATE_ISSUED and self.is_stale(item):
                detail = detail_or_plain(registry, "ASSIGNMENT_STALE", (item.assignment_id,))
                checks.append(
                    DiagnosticCheck(
                        name="assignment-stale",
                        message=f"{detail.code}: {item.assignment_id} is open on a moved world",
                        severity=DiagnosticSeverity.WARNING,
                        hint=detail.next_action,
                        module=self.name,
                    )
                )
            if item.state == "failed":
                detail = detail_or_plain(registry, "CORRECTION_EXHAUSTED", (item.assignment_id,))
                checks.append(
                    DiagnosticCheck(
                        name="assignment-failed",
                        message=f"{detail.code}: {item.assignment_id} closed after corrections",
                        severity=DiagnosticSeverity.WARNING,
                        hint=detail.next_action,
                        module=self.name,
                    )
                )
        if not checks:
            open_one = self.open()
            detail = detail_or_plain(
                registry, "ASSIGNMENT_ISSUED" if open_one is not None else "ASSIGNMENT_NO_WORK"
            )
            checks.append(
                DiagnosticCheck(
                    name="assignments",
                    message=(
                        f"{detail.code}: {len(self.records())} contracts, "
                        f"open {open_one.assignment_id if open_one else 'none'}"
                    ),
                    severity=DiagnosticSeverity.INFO,
                    module=self.name,
                )
            )
        return tuple(checks)

    def health(self) -> dict[str, Any]:
        """Report the contract set for operators."""
        data = super().health()
        records = self.records()
        open_one = self.open()
        data.update(
            {
                "contracts": len(records),
                "open": open_one.assignment_id if open_one else "",
                "open_stale": bool(open_one and self.is_stale(open_one)),
                "states": sorted({item.state for item in records}),
                "allowlist_actions": [str(item.get("name", "")) for item in self._allow_actions],
            }
        )
        return data

    def register_cli(self, surface: CliSurface) -> None:
        """Contribute 'kdx assign issue|current|show|list'."""
        surface.add_command(
            CliCommand(
                name="assign",
                outcome_codes=OUTCOME_CODES,
                help="The bounded work contract the system issues, not the agent.",
                module_name=self.name,
                # Spec 0047 P-1: an agent (contributor) may freeze the contract and read it;
                # freezing is deterministic and decides nothing.
                role="viewer",
                subcommands=(
                    CliCommand(
                        name="issue",
                        help="Freeze and issue the next work contract.",
                        module_name=self.name,
                        role="contributor",
                        handler=_issue_command,
                        args=json_arg(),
                    ),
                    CliCommand(
                        name="current",
                        help="Report the open contract, or that it is stale.",
                        module_name=self.name,
                        role="viewer",
                        handler=_current_command,
                        args=json_arg(),
                    ),
                    CliCommand(
                        name="show",
                        help="Show one work contract.",
                        module_name=self.name,
                        role="viewer",
                        handler=_show_command,
                        args=(
                            CliArgument(
                                ("assignment_id",),
                                dest="assignment_id",
                                nargs="?",
                                default="",
                                help="The contract id to show.",
                            ),
                            *json_arg(),
                        ),
                    ),
                    CliCommand(
                        name="list",
                        help="List the work contracts.",
                        module_name=self.name,
                        role="viewer",
                        handler=_list_command,
                        args=json_arg(),
                    ),
                ),
            )
        )


def _assignment(request: CliRequest) -> Any:
    """Return the assignment module through the registry, or None."""
    from assay_wiki.domain.services import module_instance

    return module_instance(request.context, "assignment")


def _verdict(context: Any) -> Verdict | None:
    """Return the change gate's answer."""
    from assay_wiki.domain.services import verdict_of

    return verdict_of(context)


def _issue_command(request: CliRequest) -> int:
    """Freeze the next contract and exit with the verdict band it answers."""
    context = request.context
    as_json = bool(request.flag("as_json"))
    registry = reason_registry(context)
    module = _assignment(request)
    if module is None:
        return emit(
            Outcome(verdict="unregistered", band=int(ExitBand.ENVIRONMENT)), as_json=as_json
        )
    try:
        kind, assignment = module.issue()
    except AssignmentViolation as exc:
        return emit(
            Outcome(
                verdict="refused",
                band=int(ExitBand.VALIDATION_FAILED),
                details=(detail_or_plain(registry, exc.code),),
                data={"error": str(exc)},
            ),
            as_json=as_json,
        )
    if kind == "blocked":
        return emit(
            Outcome(
                verdict="blocked",
                band=int(ExitBand.BLOCKED),
                details=(detail_or_plain(registry, "ASSIGNMENT_NO_WORK"),),
            ),
            as_json=as_json,
        )
    if kind == "no_work":
        return emit(
            Outcome(
                verdict="no_work",
                band=int(ExitBand.NO_WORK),
                details=(detail_or_plain(registry, "ASSIGNMENT_NO_WORK"),),
            ),
            as_json=as_json,
        )
    if kind == "current" and assignment is not None:
        return emit(
            Outcome(
                verdict="current",
                band=int(ExitBand.WORK_REQUIRED),
                details=(
                    detail_or_plain(registry, "ASSIGNMENT_CURRENT", (assignment.assignment_id,)),
                ),
                data={"assignment": assignment.as_dict()},
            ),
            as_json=as_json,
        )
    if assignment is None:
        return emit(
            Outcome(verdict="unregistered", band=int(ExitBand.ENVIRONMENT)), as_json=as_json
        )
    _, used_defaults = module.editorial()
    details = [detail_or_plain(registry, "ASSIGNMENT_ISSUED", (assignment.assignment_id,))]
    if used_defaults:
        details.append(detail_or_plain(registry, "EDITORIAL_DEFAULTS_USED"))
    return emit(
        Outcome(
            verdict="issued",
            band=int(ExitBand.WORK_REQUIRED),
            details=tuple(details),
            data={"assignment": assignment.as_dict()},
        ),
        as_json=as_json,
    )


def _current_command(request: CliRequest) -> int:
    """Report the open contract, and say plainly when it is stale."""
    context = request.context
    as_json = bool(request.flag("as_json"))
    registry = reason_registry(context)
    module = _assignment(request)
    if module is None:
        return emit(
            Outcome(verdict="unregistered", band=int(ExitBand.ENVIRONMENT)), as_json=as_json
        )
    current = module.open()
    if current is None:
        return emit(
            Outcome(
                verdict="none",
                band=int(ExitBand.NO_WORK),
                details=(detail_or_plain(registry, "ASSIGNMENT_NO_WORK"),),
            ),
            as_json=as_json,
        )
    if module.is_stale(current):
        return emit(
            Outcome(
                verdict="stale",
                band=int(ExitBand.STALE),
                details=(detail_or_plain(registry, "ASSIGNMENT_STALE", (current.assignment_id,)),),
                data={"assignment": current.as_dict()},
            ),
            as_json=as_json,
        )
    return emit(
        Outcome(
            verdict="current",
            band=int(ExitBand.WORK_REQUIRED),
            details=(detail_or_plain(registry, "ASSIGNMENT_CURRENT", (current.assignment_id,)),),
            data={"assignment": current.as_dict()},
        ),
        as_json=as_json,
    )


def _show_command(request: CliRequest) -> int:
    """Show one contract, or refuse an unknown id."""
    context = request.context
    as_json = bool(request.flag("as_json"))
    registry = reason_registry(context)
    module = _assignment(request)
    if module is None:
        return emit(
            Outcome(verdict="unregistered", band=int(ExitBand.ENVIRONMENT)), as_json=as_json
        )
    assignment_id = str(request.option("assignment_id") or "").strip()
    found = module.record(assignment_id) if assignment_id else None
    if found is None:
        return emit(
            Outcome(
                verdict="not_found",
                band=int(ExitBand.VALIDATION_FAILED),
                details=(detail_or_plain(registry, "ASSIGNMENT_NOT_FOUND", (assignment_id,)),),
            ),
            as_json=as_json,
        )
    return emit(
        Outcome(
            verdict="found",
            band=int(ExitBand.DONE),
            details=(
                detail_or_plain(
                    registry,
                    "ASSIGNMENT_CLOSED" if found.state != STATE_ISSUED else "ASSIGNMENT_CURRENT",
                    (found.assignment_id,),
                ),
            ),
            data={"assignment": found.as_dict()},
        ),
        as_json=as_json,
    )


def _list_command(request: CliRequest) -> int:
    """List the contracts."""
    context = request.context
    as_json = bool(request.flag("as_json"))
    module = _assignment(request)
    if module is None:
        return emit(
            Outcome(verdict="unregistered", band=int(ExitBand.ENVIRONMENT)), as_json=as_json
        )
    records = module.records()
    return emit(
        Outcome(
            verdict="listed",
            band=int(ExitBand.DONE),
            details=(detail_or_plain(reason_registry(context), "ASSIGNMENT_ISSUED"),),
            data={
                "count": len(records),
                "contracts": [
                    {
                        "assignment_id": item.assignment_id,
                        "state": item.state,
                        "sources": len(item.sources),
                        "revision": item.revision,
                    }
                    for item in records
                ],
            },
        ),
        as_json=as_json,
    )


MODULE = AssignmentModule()
