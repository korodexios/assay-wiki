"""humanio: the human-input contract at the surface.

Review state is projected into a note a human can read and answer in. The machine block is
guarded, the human sections are an allowlist, one surface at a time holds a case, and every
human field reaches the case through the canonical decision path. The note is never a second
authority.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from korodexios_core import (
    CliArgument,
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
from assay_wiki.contract.validate import load_schema
from assay_wiki.domain.actors import acting_user
from assay_wiki.domain.cases import Case
from assay_wiki.domain.fsio import atomic_write_text
from assay_wiki.domain.humanio import (
    EDIT_SCHEMA,
    OPEN_STATE,
    UNKNOWN_ACTOR,
    choices_for,
    clear_lock,
    current_fields,
    edits_dir_for,
    lane_for,
    list_locks,
    load_humanio,
    machine_disagreement,
    machine_fingerprint,
    new_edit,
    note_path_for,
    parse_note,
    read_lock,
    render_note,
    save_edit,
    write_lock,
)
from assay_wiki.domain.humanio import (
    changed_fields as changed_for,
)
from assay_wiki.domain.ids import NEVER_THERE, id_path
from assay_wiki.domain.reasons import Outcome
from assay_wiki.domain.services import (
    bundle_report,
    contract_dir_of,
    module_instance,
    reason_registry,
    vault_layout,
)
from assay_wiki.presentation import detail_or_plain, emit, json_arg

DEFAULT_SURFACE: str = "cli"
DEFAULT_ACTION: str = "modify"

RENDER_CODES = {
    "rendered": int(ExitBand.DONE),
    "current": int(ExitBand.DONE),
    "nothing": int(ExitBand.NO_WORK),
    "locked": int(ExitBand.CONFLICT),
    "refused": int(ExitBand.VALIDATION_FAILED),
    "blocked": int(ExitBand.BLOCKED),
}
SHOW_CODES = {
    "current": int(ExitBand.DONE),
    "absent": int(ExitBand.NO_WORK),
    "stale": int(ExitBand.STALE),
    "tampered": int(ExitBand.VALIDATION_FAILED),
    "unreadable": int(ExitBand.VALIDATION_FAILED),
    "refused": int(ExitBand.VALIDATION_FAILED),
}
EDIT_CODES = {
    "recorded": int(ExitBand.DONE),
    "no_changes": int(ExitBand.NO_WORK),
    "stale": int(ExitBand.STALE),
    "locked": int(ExitBand.CONFLICT),
    "refused": int(ExitBand.VALIDATION_FAILED),
    "blocked": int(ExitBand.BLOCKED),
}
LOCK_CODES = {
    "locked": int(ExitBand.DONE),
    "released": int(ExitBand.DONE),
    "refused": int(ExitBand.VALIDATION_FAILED),
    "conflict": int(ExitBand.CONFLICT),
}


@dataclass(frozen=True, slots=True)
class SurfaceResult:
    """One answer from the human-input surface, in the shape every command renders."""

    kind: str
    codes: tuple[str, ...]
    data: Mapping[str, Any] = field(default_factory=dict)
    edit_id: str = ""
    decision_id: str = ""
    changed_fields: tuple[str, ...] = ()


class HumanioModule(Module):
    """The human-input contract: guarded notes, allowlisted fields, surface locking."""

    name = "humanio"
    description = (
        "Human-input contract: guarded review "
        + "notes, allowlisted human fields, surface locking, structural edit capture."
    )
    version = "0.2.0"

    def __init__(self) -> None:
        super().__init__()
        self._context: CoreContext | None = None
        self._contract: Mapping[str, Any] | None = None
        self._edit_schema: Mapping[str, Any] | None = None
        self._actions: Mapping[str, Any] | None = None

    def init(self, context: CoreContext) -> None:
        """Load the pinned human-input contract and the edit schema."""
        self._context = context
        self._contract = None
        self._edit_schema = None
        self._actions = None
        root = contract_dir_of(context)
        if root is not None:
            self._contract = load_humanio(root)
            self._edit_schema = load_schema(root, EDIT_SCHEMA)
            from assay_wiki.domain.cases import load_review_actions

            self._actions = load_review_actions(root)[0]

    def on_config_reload(self, context: CoreContext) -> None:
        """Re-read the contract after a configuration change."""
        self.init(context)

    def config_schema(self) -> ConfigSchema:
        """The note shape is a pinned contract, not a runtime knob."""
        return ConfigSchema(module=self.name, fields=())

    # ------------------------------------------------------------------ state

    def contract(self) -> Mapping[str, Any]:
        """Return the pinned human-input contract."""
        if self._contract is None:
            root = contract_dir_of(self._context)
            if root is None:
                return {}
            self._contract = load_humanio(root)
        return self._contract

    def set_contract(self, payload: Mapping[str, Any]) -> None:
        """Replace the working contract for this pass; a test and audit hook."""
        self._contract = payload

    def note_path(self, case_id: str) -> Path:
        """Return the note path for one case."""
        layout = vault_layout(self._context)
        folder = str(self.contract().get("note_folder", "review/cases"))
        if layout is None:
            return id_path(Path(folder), case_id, ".md")
        return note_path_for(layout.root, folder, case_id)

    def _lock_folder(self) -> Path | None:
        """Return the disposable lock folder."""
        layout = vault_layout(self._context)
        if layout is None:
            return None
        return layout.root / str(self.contract().get("lock_folder", "var/locks/humanio"))

    def _edit_folder(self) -> Path | None:
        """Return the durable edit folder."""
        layout = vault_layout(self._context)
        if layout is None:
            return None
        return edits_dir_for(
            layout.root, layout.durable_dir, str(self.contract().get("edit_folder", ""))
        )

    def _review(self) -> Any:
        """Return the review module, the only authority over cases."""
        return module_instance(self._context, "review")

    def _case(self, case_id: str) -> Case | None:
        """Look one case up through the review module."""
        review = self._review()
        return review.case(case_id) if review is not None else None

    def _case_is_broken(self, case_id: str) -> bool:
        """Whether the review module holds a case record that fails its schema."""
        review = self._review()
        check = getattr(review, "case_is_broken", None)
        return bool(check(case_id)) if callable(check) else False

    def _note_inputs(self, case: Case) -> tuple[str, tuple[str, ...], tuple[str, ...]]:
        """Return the lane, the bounded choices, and any contract codes for one case."""
        contract = self.contract()
        lane, lane_codes = lane_for(contract, case.kind)
        choices, choice_codes = choices_for(
            self._actions or {}, case.kind, int(contract.get("max_choices", 6))
        )
        return lane, choices, lane_codes + choice_codes

    def _render_text(self, case: Case) -> tuple[str, tuple[str, ...]]:
        """Render the note bytes for one case."""
        lane, choices, codes = self._note_inputs(case)
        return (
            render_note(
                self.contract(),
                case,
                lane=lane,
                choices=choices,
                fields=current_fields(case),
            ),
            codes,
        )

    # ---------------------------------------------------------------- render

    def render(self, case_id: str = "", *, surface: str = "") -> SurfaceResult:
        """Write the note for one case, or for every open case, from the durable record."""
        blocked = self._blocked()
        if blocked is not None:
            return blocked
        if case_id:
            case = self._case(case_id)
            if case is None:
                if self._case_is_broken(case_id):
                    return SurfaceResult(
                        "refused", ("CASE_RECORD_INVALID",), {"case_id": case_id}
                    )
                return SurfaceResult("refused", ("CASE_NOT_FOUND",), {"case_id": case_id})
            cases: tuple[Case, ...] = (case,)
        else:
            review = self._review()
            cases = tuple(
                item
                for item in (review.cases() if review is not None else ())
                if item.state == OPEN_STATE
            )
            if not cases:
                return SurfaceResult("nothing", ("HUMANIO_NOTE_ABSENT",), {"rendered": 0})
        folder = self.note_path("")
        written = 0
        current = 0
        for case in cases:
            lock = read_lock(self._lock_folder() or Path(NEVER_THERE), case.case_id)
            if lock is not None and surface != lock.surface:
                return SurfaceResult(
                    "locked",
                    ("HUMANIO_SURFACE_LOCKED",),
                    {"case_id": case.case_id, "holder": lock.surface},
                )
            path = self.note_path(case.case_id)
            text, codes = self._render_text(case)
            if path.is_file() and path.read_text(encoding="utf-8") == text:
                current += 1
                continue
            if path.is_file() and self._has_pending_edit(path, case):
                return SurfaceResult(
                    "locked",
                    ("HUMANIO_SURFACE_LOCKED",),
                    {"case_id": case.case_id, "holder": "pending-edit"},
                )
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(path, text)
            written += 1
            if codes:
                return SurfaceResult(
                    "refused", codes, {"case_id": case.case_id, "written": written}
                )
        del folder
        kind = "rendered" if written else "current"
        codes = ("HUMANIO_RENDERED",) if written else ("HUMANIO_NOTE_CURRENT",)
        return SurfaceResult(kind, codes, {"rendered": written, "unchanged": current})

    def _has_pending_edit(self, path: Path, case: Case) -> bool:
        """Whether the note carries human text for this revision that no decision has captured."""
        block, human, problems = parse_note(path.read_text(encoding="utf-8"), self.contract())
        if problems or block.get("revision", "") != str(case.revision):
            return False
        return bool(changed_for(human, case))

    def show(self, case_id: str) -> SurfaceResult:
        """Report how the note stands against the durable case, writing nothing."""
        case = self._case(case_id)
        if case is None:
            return SurfaceResult("refused", ("CASE_NOT_FOUND",), {"case_id": case_id})
        path = self.note_path(case_id)
        if not path.is_file():
            return SurfaceResult(
                "absent", ("HUMANIO_NOTE_ABSENT",), {"note": self._note_name(case_id)}
            )
        block, human, problems = parse_note(path.read_text(encoding="utf-8"), self.contract())
        if problems:
            return SurfaceResult(
                "unreadable" if "HUMANIO_NOTE_UNREADABLE" in problems else "tampered",
                problems,
                {"note": self._note_name(case_id)},
            )
        if block.get("fingerprint", "") != machine_fingerprint(block):
            return SurfaceResult(
                "tampered",
                ("HUMANIO_NOTE_TAMPERED",),
                {"note": self._note_name(case_id)},
            )
        lane, choices, _ = self._note_inputs(case)
        codes = machine_disagreement(block, case, lane, choices)
        if codes:
            kind = "stale" if codes == ("HUMANIO_NOTE_STALE",) else "tampered"
            return SurfaceResult(
                kind,
                codes,
                {
                    "note": self._note_name(case_id),
                    "current_revision": str(case.revision),
                    "note_revision": str(block.get("revision", "")),
                },
            )
        return SurfaceResult(
            "current",
            ("HUMANIO_NOTE_CURRENT",),
            {
                "note": self._note_name(case_id),
                "revision": str(case.revision),
                "fields": sorted(human),
            },
        )

    # ------------------------------------------------------------------ edit

    def edit(
        self,
        case_id: str,
        *,
        surface: str = DEFAULT_SURFACE,
        actor: str = "",
        action: str = DEFAULT_ACTION,
    ) -> SurfaceResult:
        """Capture the note's allowlisted fields; a lock this call took is released again."""
        folder = self._lock_folder()
        held_before = folder is not None and read_lock(folder, case_id) is not None
        try:
            return self._edit(case_id, surface=surface, actor=actor, action=action)
        finally:
            if folder is not None and not held_before:
                clear_lock(folder, case_id)

    def _edit(
        self,
        case_id: str,
        *,
        surface: str = DEFAULT_SURFACE,
        actor: str = "",
        action: str = DEFAULT_ACTION,
    ) -> SurfaceResult:
        """Capture the note's allowlisted fields and record them through the spine."""
        blocked = self._blocked()
        if blocked is not None:
            return blocked
        if not case_id:
            return SurfaceResult("refused", ("CASE_NOT_FOUND",), {})
        pattern = str(self.contract().get("surface_pattern", "^[a-z0-9][a-z0-9._-]{0,63}$"))
        who = surface or DEFAULT_SURFACE
        if not re.match(pattern, who):
            return SurfaceResult("refused", ("DECISION_MALFORMED",), {"surface": who})
        case = self._case(case_id)
        if case is None:
            if self._case_is_broken(case_id):
                return SurfaceResult("refused", ("CASE_RECORD_INVALID",), {"case_id": case_id})
            return SurfaceResult("refused", ("CASE_NOT_FOUND",), {"case_id": case_id})
        folder = self._lock_folder()
        if folder is None:
            return SurfaceResult("blocked", ("BLOCKED_TRANSACTION",), {})
        lock = read_lock(folder, case_id)
        if lock is not None and lock.surface != who:
            codes: tuple[str, ...] = (
                ("HUMANIO_LOCK_STALE",)
                if lock.revision != case.revision
                else ("HUMANIO_SURFACE_LOCKED",)
            )
            return SurfaceResult("locked", codes, {"case_id": case_id, "holder": lock.surface})
        if lock is None:
            write_lock(folder, _lock_record(case, who))
        path = self.note_path(case_id)
        if not path.is_file():
            return SurfaceResult(
                "refused", ("HUMANIO_NOTE_ABSENT",), {"note": self._note_name(case_id)}
            )
        before = path.read_bytes()
        block, human, problems = parse_note(before.decode("utf-8"), self.contract())
        if problems:
            return SurfaceResult("refused", problems, {"note": self._note_name(case_id)})
        if block.get("fingerprint", "") != machine_fingerprint(block):
            return SurfaceResult(
                "refused", ("HUMANIO_NOTE_TAMPERED",), {"note": self._note_name(case_id)}
            )
        if case.state != OPEN_STATE:
            return SurfaceResult(
                "refused",
                ("HUMANIO_CASE_CLOSED",),
                {"case_id": case_id, "state": case.state},
            )
        lane, choices, _ = self._note_inputs(case)
        codes = machine_disagreement(block, case, lane, choices)
        if codes:
            kind = "stale" if codes == ("HUMANIO_NOTE_STALE",) else "refused"
            return SurfaceResult(
                kind,
                codes,
                {
                    "case_id": case_id,
                    "current_revision": str(case.revision),
                    "note_revision": str(block.get("revision", "")),
                },
            )
        changed = changed_for(human, case)
        if not changed:
            return SurfaceResult("no_changes", ("HUMANIO_EDIT_NO_CHANGES",), {"case_id": case_id})
        stated = actor or UNKNOWN_ACTOR
        review = self._review()
        if review is None:
            return SurfaceResult("blocked", ("BLOCKED_TRANSACTION",), {})
        decision = review.decide(
            case_id,
            action=action,
            fields={name: human[name] for name in changed},
            actor=stated,
            revision=case.revision,
            etag=case.etag,
        )
        if decision.kind != "recorded":
            return SurfaceResult(
                "refused",
                ("HUMANIO_DECISION_REFUSED", *tuple(decision.codes)),
                {"case_id": case_id},
            )
        text, _ = self._render_text(review.case(case_id) or case)
        atomic_write_text(path, text)
        edit = new_edit(
            {
                "schema_version": "1",
                "case_id": case_id,
                "case_revision": case.revision,
                "case_etag": case.etag,
                "surface": who,
                "actor": stated,
                "changed_fields": list(changed),
                "before_hash": _hash(before),
                "after_hash": _hash(text.encode("utf-8")),
                "note_path": self._note_name(case_id),
                "decision_id": decision.decision.decision_id,
                "stamps": _stamps(self._context),
            }
        )
        edits = self._edit_folder()
        if edits is None or self._edit_schema is None:
            return SurfaceResult("blocked", ("BLOCKED_TRANSACTION",), {})
        save_edit(edits, edit, self._edit_schema)
        emitted = ["HUMANIO_EDIT_RECORDED"]
        if not actor:
            emitted.append("HUMANIO_ACTOR_UNKNOWN")
        return SurfaceResult(
            "recorded",
            tuple(emitted),
            {
                "case_id": case_id,
                "edit_id": edit.edit_id,
                "decision_id": edit.decision_id,
                "changed_fields": list(changed),
                "actor": stated,
            },
            edit_id=edit.edit_id,
            decision_id=edit.decision_id,
            changed_fields=changed,
        )

    # ----------------------------------------------------------------- locks

    def lock(self, case_id: str, surface: str) -> SurfaceResult:
        """Take one case for one surface, bound to the revision it sees."""
        case = self._case(case_id)
        if case is None:
            return SurfaceResult("refused", ("CASE_NOT_FOUND",), {"case_id": case_id})
        folder = self._lock_folder()
        if folder is None:
            return SurfaceResult("blocked", ("BLOCKED_TRANSACTION",), {})
        existing = read_lock(folder, case_id)
        if existing is not None and existing.surface != surface:
            return SurfaceResult(
                "conflict",
                ("HUMANIO_SURFACE_LOCKED",),
                {"case_id": case_id, "holder": existing.surface},
            )
        write_lock(folder, _lock_record(case, surface))
        return SurfaceResult(
            "locked",
            ("HUMANIO_SURFACE_LOCKED",),
            {"case_id": case_id, "holder": surface, "revision": str(case.revision)},
        )

    def unlock(self, case_id: str, surface: str) -> SurfaceResult:
        """Release one surface's hold; a lock is never stolen, only released."""
        folder = self._lock_folder()
        if folder is None:
            return SurfaceResult("blocked", ("BLOCKED_TRANSACTION",), {})
        existing = read_lock(folder, case_id)
        if existing is None:
            return SurfaceResult("refused", ("HUMANIO_LOCK_UNKNOWN",), {"case_id": case_id})
        if existing.surface != surface:
            return SurfaceResult(
                "conflict",
                ("HUMANIO_SURFACE_LOCKED",),
                {"case_id": case_id, "holder": existing.surface},
            )
        clear_lock(folder, case_id)
        return SurfaceResult("released", ("HUMANIO_LOCK_RELEASED",), {"case_id": case_id})

    def locks(self) -> dict[str, Any]:
        """Report every held lock and which of them the case moved under."""
        folder = self._lock_folder()
        held: list[dict[str, Any]] = []
        stale: list[str] = []
        for record in list_locks(folder or Path(NEVER_THERE)):
            case = self._case(record.case_id)
            is_stale = case is None or case.revision != record.revision
            item = record.as_dict()
            item["revision"] = str(record.revision)
            item["stale"] = is_stale
            held.append(item)
            if is_stale:
                stale.append(record.case_id)
        return {"held": held, "stale": stale}

    # ----------------------------------------------------------------- lanes

    def lanes(self) -> list[dict[str, Any]]:
        """Group the open cases into the derived review lanes."""
        review = self._review()
        cases = tuple(
            item
            for item in (review.cases() if review is not None else ())
            if item.state == OPEN_STATE
        )
        contract = self.contract()
        order = [str(item) for item in contract.get("lane_order", ())]
        grouped: dict[str, dict[str, Any]] = {}
        for case in cases:
            lane, codes = lane_for(contract, case.kind)
            _, choice_codes = choices_for(
                self._actions or {}, case.kind, int(contract.get("max_choices", 6))
            )
            entry = grouped.setdefault(
                lane,
                {"lane": lane, "open": 0, "kinds": {}, "codes": ()},
            )
            entry["open"] += 1
            kinds = dict(entry["kinds"])
            kinds[case.kind] = int(kinds.get(case.kind, 0)) + 1
            entry["kinds"] = kinds
            entry["codes"] = tuple(dict.fromkeys(entry["codes"] + codes + choice_codes))
        ranked = sorted(
            grouped.items(),
            key=lambda item: (
                0
                if not item[0]
                else 1 + (order.index(item[0]) if item[0] in order else len(order)),
                item[0],
            ),
        )
        return [value for _, value in ranked]

    # ----------------------------------------------------------- diagnostics

    def _blocked(self) -> SurfaceResult | None:
        """Return a blocked result when the contract bundle is not current."""
        report = bundle_report(self._context)
        if report is None or not report.ok:
            return SurfaceResult("blocked", ("BLOCKED_CONTRACT_DRIFT",), {})
        return None

    def _note_name(self, case_id: str) -> str:
        """Return the vault-relative note path for one case."""
        layout = vault_layout(self._context)
        path = self.note_path(case_id)
        if layout is None:
            return str(path)
        return layout.relative(path)

    def diagnostics(self) -> tuple[DiagnosticCheck, ...]:
        """Report the human-input posture: notes, locks, and contract bounds."""
        contract = self.contract()
        report = self.locks()
        checks: list[DiagnosticCheck] = [
            DiagnosticCheck(
                name="humanio",
                message=(
                    f"note format {contract.get('note_format', '?')}: "
                    f"{len(contract.get('human_fields', ()) or ())} human fields, "
                    f"{len(contract.get('lanes', {}) or {})} lanes, "
                    f"at most {contract.get('max_choices', '?')} choices per case"
                ),
                severity=DiagnosticSeverity.INFO,
                module=self.name,
            ),
            DiagnosticCheck(
                name="humanio-locks",
                message=(
                    f"{len(report['held'])} surface lock(s) held"
                    + (f", {len(report['stale'])} stale" if report["stale"] else "")
                ),
                severity=DiagnosticSeverity.WARNING if report["stale"] else DiagnosticSeverity.INFO,
                module=self.name,
            ),
        ]
        review = self._review()
        cases = tuple(
            item
            for item in (review.cases() if review is not None else ())
            if item.state == OPEN_STATE
        )
        unlaned = [item.case_id for item in cases if lane_for(contract, item.kind)[1]]
        if unlaned:
            checks.append(
                DiagnosticCheck(
                    name="humanio-lanes",
                    message=f"{len(unlaned)} open case(s) have no derived lane",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Add the case type to contracts/human_fields.json and re-pin.",
                    module=self.name,
                )
            )
        return tuple(checks)

    def health(self) -> dict[str, Any]:
        """Report the human-input surface for the control plane."""
        contract = self.contract()
        report = self.locks()
        return {
            "note_format": str(contract.get("note_format", "")),
            "human_fields": list(contract.get("human_fields", ()) or ()),
            "lanes": self.lanes(),
            "locks": report,
        }

    # ------------------------------------------------------------------- cli

    def register_cli(self, surface: CliSurface) -> None:
        """Add the human-input commands."""
        surface.add_command(
            CliCommand(
                name="human",
                outcome_codes=OUTCOME_CODES,
                help="Render review notes, answer them, and see who holds what.",
                module_name=self.name,
                subcommands=(
                    CliCommand(
                        name="render",
                        help="Write the note for one case, or for every open case.",
                        module_name=self.name,
                        handler=_human_render_command,
                        args=_surface_args(),
                    ),
                    CliCommand(
                        name="show",
                        help="Report how a note stands against its case; writes nothing.",
                        module_name=self.name,
                        handler=_human_show_command,
                        args=_case_args(),
                    ),
                    CliCommand(
                        name="edit",
                        help="Capture the note's allowlisted fields through the canonical path.",
                        module_name=self.name,
                        handler=_human_edit_command,
                        args=(
                            *_case_args(),
                            CliArgument(
                                ("--surface",),
                                dest="surface",
                                metavar="WHO",
                                help="the surface speaking; one surface holds a case at a time",
                                default=DEFAULT_SURFACE,
                            ),
                            CliArgument(
                                ("--actor",),
                                dest="actor",
                                metavar="NAME",
                                help="the human who typed it; unknown when not stated",
                                default="",
                            ),
                            CliArgument(
                                ("--action",),
                                dest="action",
                                metavar="ACTION",
                                help="the decision the fields resolve to",
                                default=DEFAULT_ACTION,
                            ),
                        ),
                    ),
                    CliCommand(
                        name="lanes",
                        help="The open cases grouped into the derived review lanes.",
                        module_name=self.name,
                        handler=_human_lanes_command,
                        args=json_arg(),
                    ),
                    CliCommand(
                        name="locks",
                        help="Which surface holds which case, and which locks went stale.",
                        module_name=self.name,
                        handler=_human_locks_command,
                        args=json_arg(),
                    ),
                    CliCommand(
                        name="lock",
                        help="Take one case for one surface.",
                        module_name=self.name,
                        handler=_human_lock_command,
                        args=_surface_args(),
                    ),
                    CliCommand(
                        name="unlock",
                        help="Release one surface's hold on a case.",
                        module_name=self.name,
                        handler=_human_unlock_command,
                        args=_surface_args(),
                    ),
                ),
            )
        )


def _case_args() -> tuple[CliArgument, ...]:
    """The shared case-id argument."""
    return (
        CliArgument(
            ("case_id",),
            dest="case_id",
            metavar="CASE_ID",
            nargs="?",
            default="",
            help="the review case to act on",
        ),
        *json_arg(),
    )


def _surface_args() -> tuple[CliArgument, ...]:
    """The case-id argument plus the surface that is speaking."""
    return (
        *_case_args(),
        CliArgument(
            ("--surface",),
            dest="surface",
            metavar="WHO",
            help="the surface rendering; a locked case refuses another surface",
            default="",
        ),
    )


def _humanio(request: CliRequest) -> Any:
    """Return the humanio module through the registry, or None."""
    return module_instance(request.context, "humanio")


def _outcome(
    request: CliRequest, verdict: str, band: int, codes: Any, data: Mapping[str, Any]
) -> int:
    """Render one human-input outcome."""
    registry = reason_registry(request.context)
    details = tuple(detail_or_plain(registry, code) for code in codes)
    return emit(
        Outcome(verdict=verdict, band=band, details=details, data=dict(data)),
        as_json=bool(request.flag("as_json")),
    )


def _missing(request: CliRequest) -> int:
    """Answer when the module is not loaded."""
    return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})


def _human_render_command(request: CliRequest) -> int:
    """Render one note, or every open note."""
    module = _humanio(request)
    if module is None:
        return _missing(request)
    result = module.render(
        str(request.option("case_id", "")), surface=str(request.option("surface", ""))
    )
    return _outcome(request, result.kind, RENDER_CODES[result.kind], result.codes, result.data)


def _human_show_command(request: CliRequest) -> int:
    """Report how a note stands against its case."""
    module = _humanio(request)
    if module is None:
        return _missing(request)
    result = module.show(str(request.option("case_id", "")))
    return _outcome(request, result.kind, SHOW_CODES[result.kind], result.codes, result.data)


def _human_edit_command(request: CliRequest) -> int:
    """Capture the note's allowlisted fields through the canonical path."""
    module = _humanio(request)
    if module is None:
        return _missing(request)
    result = module.edit(
        str(request.option("case_id", "")),
        surface=str(request.option("surface", DEFAULT_SURFACE)),
        actor=acting_user(request, ""),
        action=str(request.option("action", DEFAULT_ACTION)),
    )
    return _outcome(request, result.kind, EDIT_CODES[result.kind], result.codes, result.data)


def _human_lanes_command(request: CliRequest) -> int:
    """Report the derived review lanes."""
    module = _humanio(request)
    if module is None:
        return _missing(request)
    lanes = module.lanes()
    if not lanes:
        return _outcome(
            request, "nothing", int(ExitBand.NO_WORK), ("HUMANIO_NOTE_ABSENT",), {"lanes": []}
        )
    return _outcome(
        request,
        "reported",
        int(ExitBand.DONE),
        tuple(dict.fromkeys(code for item in lanes for code in item["codes"])) or ("CASE_OPENED",),
        {"lanes": lanes},
    )


def _human_locks_command(request: CliRequest) -> int:
    """Report the held locks."""
    module = _humanio(request)
    if module is None:
        return _missing(request)
    report = module.locks()
    if not report["held"]:
        return _outcome(
            request, "nothing", int(ExitBand.NO_WORK), ("HUMANIO_LOCK_RELEASED",), report
        )
    codes: tuple[str, ...] = (
        ("HUMANIO_LOCK_STALE",) if report["stale"] else ("HUMANIO_SURFACE_LOCKED",)
    )
    return _outcome(request, "reported", int(ExitBand.DONE), codes, report)


def _human_lock_command(request: CliRequest) -> int:
    """Take a case for a surface."""
    module = _humanio(request)
    if module is None:
        return _missing(request)
    result = module.lock(
        str(request.option("case_id", "")), str(request.option("surface", DEFAULT_SURFACE))
    )
    return _outcome(request, result.kind, LOCK_CODES[result.kind], result.codes, result.data)


def _human_unlock_command(request: CliRequest) -> int:
    """Release a surface's hold."""
    module = _humanio(request)
    if module is None:
        return _missing(request)
    result = module.unlock(
        str(request.option("case_id", "")), str(request.option("surface", DEFAULT_SURFACE))
    )
    return _outcome(request, result.kind, LOCK_CODES[result.kind], result.codes, result.data)


def _lock_record(case: Case, surface: str) -> Any:
    """Build the disposable lock record for one case and surface."""
    from assay_wiki.domain.humanio import LockRecord

    return LockRecord(case_id=case.case_id, surface=surface, revision=case.revision, etag=case.etag)


def _hash(data: bytes) -> str:
    """Return the sha256 of the note bytes."""
    import hashlib

    return hashlib.sha256(data).hexdigest()


def _stamps(context: CoreContext | None) -> dict[str, str]:
    """Return the version stamps the record carries."""
    from assay_wiki.domain.services import bundle_report as _report
    from assay_wiki.version import stamps

    del _report
    return dict(stamps())


MODULE = HumanioModule()
