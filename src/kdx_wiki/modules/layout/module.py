"""layout: check the vault as one plain folder, and repair only what is uniquely ours.

A check writes nothing. A repair runs only the actions of a zero-write preview, behind that
preview's exact plan id, and only on kit infrastructure: role folders and their markers. A
fixed knowledge layer is never moved, merged, or created by the kit.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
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
from kdx_wiki.contract.validate import load_schema
from kdx_wiki.domain import splitting as sp
from kdx_wiki.domain import upgrade as up
from kdx_wiki.domain.actors import acting_user
from kdx_wiki.domain.cases import CaseBase, Evidence, OperationBase
from kdx_wiki.domain.fsio import atomic_write_bytes
from kdx_wiki.domain.knowledge import (
    CODE_PLACEMENT,
    CODE_UNCHANGED,
    knowledge_rules,
    move_problem,
    note_entries,
    topic_folders,
    tree_fingerprint,
)
from kdx_wiki.domain.layout import VaultLayout
from kdx_wiki.domain.reasons import Outcome
from kdx_wiki.domain.repair import (
    ACTION_ADOPT,
    ACTION_CREATE_FOLDER,
    ACTION_CREATE_MARKER,
    ACTION_MANUAL,
    ACTION_REBUILD,
    REPAIR_SCHEMA,
    ROLE_DISPOSABLE,
    ROLE_DURABLE,
    UNKNOWN_ACTOR,
    expected_marker,
    findings_fingerprint,
    load_layout,
    load_repairs,
    marker_matches,
    marker_name,
    new_repair,
    plan_id_for,
    read_marker,
    repair_folder_for,
    save_repair,
    scan_candidates,
    write_marker,
)
from kdx_wiki.domain.services import (
    bundle_report,
    contract_dir_of,
    module_instance,
    vault_layout,
)
from kdx_wiki.errors import RECORD_ERRORS
from kdx_wiki.presentation import detail_or_plain, emit
from kdx_wiki.version import stamps

DEFAULT_ACTOR: str = ""

CHECK_CODES: Mapping[str, int] = {
    "intact": int(ExitBand.DONE),
    "findings": int(ExitBand.WORK_REQUIRED),
    "blocked": int(ExitBand.BLOCKED),
    "invalid": int(ExitBand.VALIDATION_FAILED),
}
PLAN_CODES: Mapping[str, int] = {
    "previewed": int(ExitBand.DONE),
    "nothing": int(ExitBand.NO_WORK),
    "blocked": int(ExitBand.BLOCKED),
    "refused": int(ExitBand.VALIDATION_FAILED),
}
REPAIR_CODES: Mapping[str, int] = {
    "repaired": int(ExitBand.DONE),
    "nothing": int(ExitBand.NO_WORK),
    "stale": int(ExitBand.STALE),
    "refused": int(ExitBand.VALIDATION_FAILED),
    "blocked": int(ExitBand.BLOCKED),
}

UPGRADE_CODES: Mapping[str, int] = {
    "previewed": int(ExitBand.DONE),
    "applied": int(ExitBand.DONE),
    "nothing": int(ExitBand.NO_WORK),
    "refused": int(ExitBand.VALIDATION_FAILED),
    "collisions": int(ExitBand.QUEUED),
    "stale": int(ExitBand.STALE),
}
ROLLBACK_CODES: Mapping[str, int] = {
    "previewed": int(ExitBand.DONE),
    "applied": int(ExitBand.DONE),
    "nothing": int(ExitBand.NO_WORK),
    "refused": int(ExitBand.VALIDATION_FAILED),
    "mismatch": int(ExitBand.CONFLICT),
    "stale": int(ExitBand.STALE),
}

NOTES_CODES: Mapping[str, int] = {
    "reported": int(ExitBand.DONE),
    "empty": int(ExitBand.NO_WORK),
}
MOVE_CODES: Mapping[str, int] = {
    "queued": int(ExitBand.QUEUED),
    "nothing": int(ExitBand.NO_WORK),
    "refused": int(ExitBand.VALIDATION_FAILED),
}

SPLIT_CODES: Mapping[str, int] = {
    "previewed": 0,
    "applied": 0,
    "nothing": int(ExitBand.NO_WORK),
    "attention": int(ExitBand.HELD),
    "refused": int(ExitBand.VALIDATION_FAILED),
    "stale": int(ExitBand.STALE),
}
SPLIT_MODES: tuple[str, ...] = ("manual", "auto")
#: Only a note nobody has vouched for is split by the system on its own.
AUTO_TIERS: tuple[str, ...] = ("bronze",)
AUTO_ACTOR = "automation"
AUTO_INTERVAL_SECONDS = 900.0

WARNING_CODES: tuple[str, ...] = (
    "LAYOUT_LAYER_MISSING",
    "LAYOUT_ROLE_MISSING",
    "LAYOUT_MARKER_MISSING",
)
PROBLEM_CODES: tuple[str, ...] = (
    *WARNING_CODES,
    "LAYOUT_AMBIGUOUS_SOURCE",
    "LAYOUT_MARKER_FOREIGN",
)


@dataclass(frozen=True, slots=True)
class CheckResult:
    """What a zero-write look at the vault found."""

    kind: str
    codes: tuple[str, ...]
    findings: tuple[dict[str, Any], ...] = ()
    fingerprint: str = ""
    data: dict[str, Any] = field(default_factory=dict)


def _wrong(check: CheckResult) -> int:
    """How many findings are something wrong; the rest only say what was looked at."""
    return sum(1 for item in check.findings if str(item["code"]) in PROBLEM_CODES)


@dataclass(frozen=True, slots=True)
class PlanResult:
    """The zero-write preview: the actions the kit would run, and the id that binds them."""

    kind: str
    codes: tuple[str, ...]
    plan_id: str = ""
    actions: tuple[str, ...] = ()
    paths: tuple[str, ...] = ()
    manual: tuple[str, ...] = ()
    fingerprint: str = ""
    steps: tuple[dict[str, Any], ...] = ()
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class UpgradePlan:
    """What one declared edge would do, named before any byte changes."""

    kind: str
    codes: tuple[str, ...]
    plan_id: str = ""
    edge: str = ""
    actions: tuple[str, ...] = ()
    files: tuple[dict[str, Any], ...] = ()
    collisions: tuple[str, ...] = ()
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class UpgradeResult:
    """What an apply wrote, per file, with the hashes it moved between."""

    kind: str
    codes: tuple[str, ...]
    upgrade_id: str = ""
    plan_id: str = ""
    files: dict[str, dict[str, str]] = field(default_factory=dict)
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class RollbackPlan:
    """The files one upgrade touched, and whether each still answers its recorded hash."""

    kind: str
    codes: tuple[str, ...]
    plan_id: str = ""
    upgrade_id: str = ""
    files: tuple[dict[str, Any], ...] = ()
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class NotesResult:
    """Where the knowledge notes actually are, reported from the notes themselves."""

    kind: str
    codes: tuple[str, ...]
    notes: tuple[dict[str, Any], ...] = ()
    folders: tuple[str, ...] = ()
    creation_roots: tuple[str, ...] = ()
    fingerprint: str = ""
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class MoveResult:
    """What a requested move earned: a queued case, a refusal, or nothing to do."""

    kind: str
    codes: tuple[str, ...]
    proposal_id: str = ""
    case_id: str = ""
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class RepairResult:
    """What an apply did, or why it refused."""

    kind: str
    codes: tuple[str, ...]
    repair_id: str = ""
    actions: tuple[str, ...] = ()
    paths: tuple[str, ...] = ()
    data: dict[str, Any] = field(default_factory=dict)


def _layout(request: CliRequest) -> Any:
    """Return the layout module through the registry, or None."""
    return module_instance(request.context, "layout")


def _outcome(
    request: CliRequest, verdict: str, band: int, codes: Any, data: Mapping[str, Any]
) -> int:
    """Render one layout outcome."""
    from kdx_wiki.domain.services import reason_registry

    registry = reason_registry(request.context)
    details = tuple(detail_or_plain(registry, code) for code in codes)
    return emit(
        Outcome(verdict=verdict, band=band, details=details, data=dict(data)),
        as_json=bool(request.flag("as_json")),
    )


def _missing(request: CliRequest) -> int:
    """Answer when the module is not loaded."""
    return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})


def _layout_check_command(request: CliRequest) -> int:
    """Report the vault layout without writing anything."""
    module = _layout(request)
    if module is None:
        return _missing(request)
    result = module.check()
    return _outcome(request, result.kind, CHECK_CODES[result.kind], result.codes, result.data)


def _layout_repair_command(request: CliRequest) -> int:
    """Preview a repair, or apply the plan whose id was given."""
    module = _layout(request)
    if module is None:
        return _missing(request)
    apply_plan = str(request.option("apply_plan", "") or "")
    if not apply_plan:
        plan = module.preview()
        return _outcome(request, plan.kind, PLAN_CODES[plan.kind], plan.codes, plan.data)
    result = module.apply(apply_plan, actor=acting_user(request, DEFAULT_ACTOR))
    return _outcome(request, result.kind, REPAIR_CODES[result.kind], result.codes, result.data)


def _layout_upgrade_command(request: CliRequest) -> int:
    """Preview a declared edge, or apply it behind its plan id."""
    module = _layout(request)
    if module is None:
        return _missing(request)
    plan_id = str(request.option("apply_plan", ""))
    if plan_id:
        result: Any = module.apply_upgrade(plan_id, actor=acting_user(request, ""))
    else:
        result = module.upgrade()
    return _outcome(request, result.kind, UPGRADE_CODES[result.kind], result.codes, result.data)


def _layout_rollback_command(request: CliRequest) -> int:
    """Preview a rollback, or apply it behind its plan id."""
    module = _layout(request)
    if module is None:
        return _missing(request)
    upgrade_id = str(request.option("upgrade", ""))
    plan_id = str(request.option("apply_plan", ""))
    if plan_id:
        result: Any = module.apply_rollback(
            plan_id,
            upgrade_id=upgrade_id,
            actor=acting_user(request, ""),
        )
    else:
        result = module.rollback(upgrade_id=upgrade_id)
    return _outcome(request, result.kind, ROLLBACK_CODES[result.kind], result.codes, result.data)


def _layout_notes_command(request: CliRequest) -> int:
    """Report the knowledge tree without writing anything."""
    module = _layout(request)
    if module is None:
        return _missing(request)
    result = module.notes()
    return _outcome(request, result.kind, NOTES_CODES[result.kind], result.codes, result.data)


def _layout_reorganize_command(request: CliRequest) -> int:
    """Queue one reviewed move of a knowledge note."""
    module = _layout(request)
    if module is None:
        return _missing(request)
    result = module.reorganize(
        str(request.option("source", "")),
        str(request.option("target", "")),
        actor=acting_user(request, ""),
    )
    return _outcome(request, result.kind, MOVE_CODES[result.kind], result.codes, result.data)


def _layout_split_command(request: CliRequest) -> int:
    """Preview, or apply by plan id, the split of one oversized note along its headings."""
    module = _layout(request)
    if module is None:
        return _missing(request)
    if bool(request.flag("scan")):
        scanned = module.split_scan(
            apply=bool(request.flag("apply")), actor=acting_user(request, "")
        )
        return _outcome(
            request, scanned.kind, SPLIT_CODES[scanned.kind], scanned.codes, scanned.data
        )
    result = module.split(
        str(request.option("path", "")),
        max_bytes=int(str(request.option("max_bytes", "") or "0")),
        apply_plan=str(request.option("apply_plan", "") or ""),
        actor=acting_user(request, ""),
    )
    return _outcome(request, result.kind, SPLIT_CODES[result.kind], result.codes, result.data)


def _layout_repairs_command(request: CliRequest) -> int:
    """Read the durable repair records."""
    module = _layout(request)
    if module is None:
        return _missing(request)
    records = module.repairs()
    if not records:
        return _outcome(
            request,
            "nothing",
            int(ExitBand.NO_WORK),
            ("LAYOUT_NOTHING_TO_REPAIR",),
            {"repairs": []},
        )
    return _outcome(
        request, "reported", int(ExitBand.DONE), ("LAYOUT_REPAIRED",), {"repairs": list(records)}
    )


def _check_args() -> tuple[CliArgument, ...]:
    """The arguments of kdx layout check."""
    return (
        CliArgument(flags=("--json",), dest="as_json", action="store_true", help="Machine form."),
    )


def _repair_args() -> tuple[CliArgument, ...]:
    """The arguments of kdx layout repair."""
    return (
        CliArgument(
            flags=("--preview",),
            dest="preview",
            action="store_true",
            help="Name the actions and their plan id; write nothing.",
        ),
        CliArgument(
            flags=("--apply",),
            dest="apply_plan",
            metavar="PLAN_ID",
            help="Apply exactly the previewed plan named by this id.",
        ),
        CliArgument(
            flags=("--actor",),
            dest="actor",
            metavar="NAME",
            help="Who asked for the repair; recorded as unknown when unstated.",
        ),
        CliArgument(flags=("--json",), dest="as_json", action="store_true", help="Machine form."),
    )


def _upgrade_args() -> tuple[CliArgument, ...]:
    """The arguments of kdx layout upgrade."""
    return (
        CliArgument(
            flags=("--apply",),
            dest="apply_plan",
            metavar="PLAN_ID",
            help="Apply exactly the plan this id previews.",
        ),
        CliArgument(
            flags=("--actor",),
            dest="actor",
            metavar="NAME",
            help="Who consented; recorded as unknown when unstated.",
        ),
        CliArgument(flags=("--json",), dest="as_json", action="store_true", help="Machine form."),
    )


def _rollback_args() -> tuple[CliArgument, ...]:
    """The arguments of kdx layout rollback."""
    return (
        CliArgument(
            flags=("--upgrade",),
            dest="upgrade",
            metavar="ID",
            help="The upgrade to roll back; the newest when unstated.",
        ),
        CliArgument(
            flags=("--apply",),
            dest="apply_plan",
            metavar="PLAN_ID",
            help="Apply exactly the rollback this id previews.",
        ),
        CliArgument(
            flags=("--actor",),
            dest="actor",
            metavar="NAME",
            help="Who consented; recorded as unknown when unstated.",
        ),
        CliArgument(flags=("--json",), dest="as_json", action="store_true", help="Machine form."),
    )


def _notes_args() -> tuple[CliArgument, ...]:
    """The arguments of kdx layout notes."""
    return (
        CliArgument(flags=("--json",), dest="as_json", action="store_true", help="Machine form."),
    )


def _reorganize_args() -> tuple[CliArgument, ...]:
    """The arguments of kdx layout reorganize."""
    return (
        CliArgument(
            flags=("--from",),
            dest="source",
            metavar="PATH",
            help="The note to move, vault-relative.",
            required=True,
        ),
        CliArgument(
            flags=("--target",),
            dest="target",
            metavar="PATH",
            help="Where the note should live, vault-relative.",
            required=True,
        ),
        CliArgument(
            flags=("--actor",),
            dest="actor",
            metavar="NAME",
            help="Who asked for the move; recorded as unknown when unstated.",
        ),
        CliArgument(flags=("--json",), dest="as_json", action="store_true", help="Machine form."),
    )


def _split_args() -> tuple[CliArgument, ...]:
    """The arguments of kdx layout split."""
    return (
        CliArgument(
            flags=("--path",),
            dest="path",
            metavar="PATH",
            help="The note to split, vault-relative (not needed with --scan).",
        ),
        CliArgument(
            flags=("--scan",),
            dest="scan",
            action="store_true",
            help="Find every note over the size limit; split the ones the mode allows.",
        ),
        CliArgument(
            flags=("--apply",),
            dest="apply",
            action="store_true",
            help="With --scan and --actor: split all of them, vouched notes included.",
        ),
        CliArgument(
            flags=("--max-bytes",),
            dest="max_bytes",
            metavar="N",
            type="str",
            default="",
            help="Largest size of one part; the default keeps parts easy for Obsidian.",
        ),
        CliArgument(
            flags=("--apply-plan",),
            dest="apply_plan",
            metavar="PLAN_ID",
            help="Write exactly the plan a preview printed; without it nothing is written.",
        ),
        CliArgument(
            flags=("--actor",),
            dest="actor",
            metavar="NAME",
            help="The human who approves the split; required to apply.",
        ),
        CliArgument(flags=("--json",), dest="as_json", action="store_true", help="Machine form."),
    )


def _repairs_args() -> tuple[CliArgument, ...]:
    """The arguments of kdx layout repairs."""
    return (
        CliArgument(flags=("--json",), dest="as_json", action="store_true", help="Machine form."),
    )


class LayoutModule(Module):
    """The vault as one plain folder: check it, and repair only kit infrastructure."""

    name = "layout"
    description = (
        "Layout check and repair behind a plan id: "
        + "role folders, markers, adoption, manual knowledge layers."
    )
    version = "0.10.1"

    def __init__(self) -> None:
        super().__init__()
        self._context: CoreContext | None = None
        self._contract: Mapping[str, Any] | None = None
        self._schema: Mapping[str, Any] | None = None

    def init(self, context: CoreContext) -> None:
        """Load the pinned layout contract and the repair-record schema."""
        self._context = context
        self._contract = None
        self._schema = None
        root = contract_dir_of(context)
        if root is not None:
            self._contract = load_layout(root)
            self._schema = load_schema(root, REPAIR_SCHEMA)

    def on_config_reload(self, config: ScopedConfig) -> None:
        """Re-read the contract after a configuration change."""
        self.init(self.require_context())

    def config_schema(self) -> ConfigSchema:
        """The repair scope is a pinned contract; only how big notes are handled is a knob."""
        return ConfigSchema(
            module=self.name,
            fields=(
                ConfigField(
                    "split_mode",
                    ConfigKind.STR,
                    "manual",
                    label="Splitting of long notes",
                    description=(
                        "manual (default): big notes wait for a human; auto: the system splits "
                        "big notes nobody has vouched for (never Silver or Gold ones)"
                    ),
                ),
                ConfigField(
                    "split_bytes",
                    ConfigKind.INT,
                    0,
                    label="A note is long from (bytes)",
                    description="a note over this many bytes is too big; 0 or more than the "
                    "published limit means the published limit",
                ),
            ),
        )

    def start(self) -> None:
        """In auto mode the daemon looks for big notes on its own clock."""
        super().start()
        if self.split_mode() == "auto":
            with contextlib.suppress(*RECORD_ERRORS):
                self.scheduler.schedule(
                    AUTO_INTERVAL_SECONDS, self._auto_tick, name="layout-split", module=self.name
                )

    def stop(self) -> None:
        with contextlib.suppress(*RECORD_ERRORS):
            self.scheduler.unschedule("layout-split")
        super().stop()

    def _auto_tick(self) -> None:
        with contextlib.suppress(*RECORD_ERRORS):
            self.split_scan()

    def split_mode(self) -> str:
        """The configured way of handling big notes; anything unknown means manual."""
        try:
            mode = str(self.config.get("split_mode", "manual")).strip().lower()
        except RECORD_ERRORS:
            return "manual"
        return mode if mode in SPLIT_MODES else "manual"

    def split_part_bytes(self) -> int:
        """How big one part may be: well under the limit, so a split brings notes below it."""
        return min(sp.DEFAULT_PART_BYTES, self.split_limit() // 2)

    def split_limit(self) -> int:
        """Bytes above which a note is too big: the published limit, tightened by config."""
        published = 524_288
        root = contract_dir_of(self._context)
        if root is not None:
            try:
                payload = json.loads((root / "retrieval.json").read_text(encoding="utf-8"))
                published = int(payload.get("large_note_bytes", published)) or published
            except (OSError, ValueError, TypeError):
                pass
        try:
            wanted = int(self.config.get("split_bytes", 0) or 0)
        except (OSError, ValueError, TypeError):
            wanted = 0
        return min(published, wanted) if wanted > 0 else published

    # ------------------------------------------------------------------ state

    def contract(self) -> Mapping[str, Any]:
        """Return the pinned layout contract, or an empty one when it is unavailable."""
        if self._contract is None:
            root = contract_dir_of(self._context)
            if root is None:
                return {}
            self._contract = load_layout(root)
        return self._contract

    def _schema_of(self) -> Mapping[str, Any]:
        """Return the pinned repair schema."""
        if self._schema is None:
            root = contract_dir_of(self._context)
            if root is None:
                return {}
            self._schema = load_schema(root, REPAIR_SCHEMA)
        return self._schema

    def _vault(self) -> VaultLayout | None:
        """Return the vault layout, or None when it is unusable."""
        try:
            return vault_layout(self._context)
        except RECORD_ERRORS:
            return None

    def _roles(self, layout: VaultLayout) -> tuple[tuple[str, str], ...]:
        """Return the role folders this vault declares."""
        return ((ROLE_DURABLE, layout.durable_dir), (ROLE_DISPOSABLE, layout.disposable_dir))

    def _repair_folder(self, layout: VaultLayout) -> Path:
        """Return the durable folder holding the repair records."""
        return repair_folder_for(
            layout.root, str(self.contract().get("repair_folder", "data/layout/repairs"))
        )

    # ------------------------------------------------------------------ check

    def stamp(self) -> tuple[str, ...]:
        """Mark the role folders that exist and carry no marker yet: part of `kdx vault init`."""
        layout, contract = self._vault(), self.contract()
        if layout is None or not contract:
            return ()
        name = marker_name(contract)
        stamped = []
        for item in self.check().findings:
            if item["code"] == "LAYOUT_MARKER_MISSING":
                folder, role = str(item["path"]), str(item["role"])
                write_marker(layout.root / folder, name, expected_marker(contract, role))
                stamped.append(folder)
        return tuple(stamped)

    def check(self) -> CheckResult:
        """Look at the vault and report, writing nothing."""
        layout = self._vault()
        if layout is None:
            return CheckResult(
                "invalid",
                ("LAYOUT_RECORD_INVALID",),
                data={
                    "findings": [
                        {
                            "code": "LAYOUT_RECORD_INVALID",
                            "path": "",
                            "detail": "the vault layout is unusable",
                        }
                    ]
                },
            )
        contract = self.contract()
        if not contract:
            return CheckResult("invalid", ("LAYOUT_RECORD_INVALID",), data={})
        name = marker_name(contract)
        findings: list[dict[str, Any]] = []
        for folder in sorted(layout.layer_folders.values()):
            if not (layout.root / folder).is_dir():
                findings.append(
                    {
                        "code": "LAYOUT_LAYER_MISSING",
                        "path": folder,
                        "detail": "manual: the kit never moves or merges a fixed layer",
                        "automatic": False,
                    }
                )
        roles = dict(self._roles(layout))
        layer_paths = (
            set(roles.values()) | set(layout.layer_folders.values()) | {layout.contract_dir}
        )
        for role, folder in self._roles(layout):
            path = layout.root / folder
            if not path.is_dir():
                candidates = scan_candidates(
                    layout.root,
                    name,
                    exclude=sorted(layer_paths),
                    depth=int(contract.get("candidate_scan_depth", 2)),
                    max_entries=int(contract.get("candidate_scan_max_entries", 400)),
                )
                claimed = tuple(
                    item
                    for item in candidates
                    if marker_matches(contract, role, read_marker(layout.root / item, name) or {})
                )
                if len(claimed) > 1:
                    findings.append(
                        {
                            "code": "LAYOUT_AMBIGUOUS_SOURCE",
                            "path": folder,
                            "detail": ", ".join(claimed),
                            "automatic": False,
                        }
                    )
                elif len(claimed) == 1:
                    findings.append(
                        {
                            "code": "LAYOUT_ROLE_MISSING",
                            "path": folder,
                            "detail": claimed[0],
                            "adopt": claimed[0],
                            "role": role,
                            "automatic": True,
                        }
                    )
                else:
                    findings.append(
                        {
                            "code": "LAYOUT_ROLE_MISSING",
                            "path": folder,
                            "detail": "",
                            "role": role,
                            "automatic": True,
                        }
                    )
                continue
            marker = read_marker(path, name)
            if marker is None:
                findings.append(
                    {
                        "code": "LAYOUT_MARKER_MISSING",
                        "path": folder,
                        "detail": "",
                        "role": role,
                        "automatic": True,
                    }
                )
            elif not marker_matches(contract, role, marker):
                findings.append(
                    {
                        "code": "LAYOUT_MARKER_FOREIGN",
                        "path": folder,
                        "detail": "claims role "
                        + repr(str(marker.get("role", "")))
                        + " of kit "
                        + repr(str(marker.get("kit_identity", ""))),
                        "automatic": False,
                    }
                )
            else:
                findings.append(
                    {"code": "LAYOUT_MARKER_OK", "path": folder, "detail": role, "automatic": False}
                )
        projections = layout.root / str(contract.get("projections_folder", "data/projections"))
        if not projections.is_dir():
            findings.append(
                {
                    "code": "LAYOUT_PROJECTIONS_ABSENT",
                    "path": str(contract.get("projections_folder", "data/projections")),
                    "detail": "rebuild with kdx index rebuild; projections are never restored",
                    "automatic": False,
                }
            )
        if (layout.root / layout.contract_dir).is_dir():
            findings.append(
                {
                    "code": "LAYOUT_CONTRACTS_OK",
                    "path": layout.contract_dir,
                    "detail": "",
                    "automatic": False,
                }
            )

        codes = tuple(
            dict.fromkeys(
                str(item["code"])
                for item in findings
                if str(item["code"]) in WARNING_CODES
                or str(item["code"]) == "LAYOUT_AMBIGUOUS_SOURCE"
            )
        )
        if "LAYOUT_MARKER_FOREIGN" in {str(item["code"]) for item in findings}:
            kind = "invalid"
            codes = ("LAYOUT_MARKER_FOREIGN",)
        elif "LAYOUT_AMBIGUOUS_SOURCE" in {str(item["code"]) for item in findings}:
            kind = "blocked"
            codes = ("LAYOUT_AMBIGUOUS_SOURCE",)
        elif codes:
            kind = "findings"
        else:
            kind = "intact"
            codes = ("LAYOUT_INTACT",)
        fingerprint = findings_fingerprint(findings)
        return CheckResult(
            kind,
            codes,
            findings=tuple(findings),
            fingerprint=fingerprint,
            data={
                "root": str(layout.root),
                "fingerprint": fingerprint,
                "findings": [dict(item) for item in findings],
            },
        )

    # ------------------------------------------------------------------ plan

    def preview(self) -> PlanResult:
        """Name the actions the kit would run, and the id that binds an apply to them."""
        check = self.check()
        if check.kind == "invalid":
            return PlanResult("refused", check.codes, data=check.data)
        if check.kind == "blocked":
            return PlanResult("blocked", check.codes, data=check.data)
        contract = self.contract()
        steps: list[dict[str, Any]] = []
        manual: list[str] = []
        for item in check.findings:
            code = str(item["code"])
            path = str(item.get("path", ""))
            if code == "LAYOUT_ROLE_MISSING":
                adopt = str(item.get("adopt", ""))
                if adopt:
                    steps.append(
                        {
                            "action": ACTION_ADOPT,
                            "path": adopt,
                            "into": path,
                            "role": str(item.get("role", "")),
                        }
                    )
                else:
                    steps.append(
                        {
                            "action": ACTION_CREATE_FOLDER,
                            "path": path,
                            "role": str(item.get("role", "")),
                        }
                    )
                    steps.append(
                        {
                            "action": ACTION_CREATE_MARKER,
                            "path": path,
                            "role": str(item.get("role", "")),
                        }
                    )
            elif code == "LAYOUT_MARKER_MISSING":
                steps.append(
                    {
                        "action": ACTION_CREATE_MARKER,
                        "path": path,
                        "role": str(item.get("role", "")),
                    }
                )
            elif code == "LAYOUT_LAYER_MISSING":
                manual.append(ACTION_MANUAL)
            elif code == "LAYOUT_PROJECTIONS_ABSENT":
                manual.append(ACTION_REBUILD)
        actions = tuple(str(item["action"]) for item in steps)
        paths = tuple(str(item["path"]) for item in steps)
        if len(actions) > int(contract.get("max_plan_actions", 12)):
            return PlanResult(
                "refused", ("LAYOUT_PLAN_TOO_LARGE",), data={"actions": list(actions)}
            )
        plan_id = plan_id_for(actions, paths, check.fingerprint)
        kind = "previewed" if actions else "nothing"
        codes = ("LAYOUT_PLAN_PREVIEWED",) if actions else ("LAYOUT_NOTHING_TO_REPAIR",)
        return PlanResult(
            kind,
            codes,
            plan_id=plan_id,
            actions=actions,
            paths=paths,
            manual=tuple(manual),
            fingerprint=check.fingerprint,
            steps=tuple(steps),
            data={
                "plan_id": plan_id,
                "actions": [dict(item) for item in steps],
                "manual": list(manual),
                "fingerprint": check.fingerprint,
            },
        )

    # ------------------------------------------------------------------ apply

    def apply(self, plan_id: str, *, actor: str = DEFAULT_ACTOR) -> RepairResult:
        """Run exactly the previewed actions named by *plan_id*, then record the repair."""
        if not plan_id:
            return RepairResult("refused", ("LAYOUT_PLAN_REQUIRED",), data={})
        plan = self.preview()
        if plan.kind in ("refused", "blocked"):
            return RepairResult(plan.kind, plan.codes, data=plan.data)
        if plan.plan_id != plan_id:
            return RepairResult(
                "stale",
                ("LAYOUT_PLAN_STALE",),
                data={
                    "expected": plan.plan_id,
                    "given": plan_id,
                    "actions": plan.data.get("actions", []),
                },
            )
        if plan.kind == "nothing":
            return RepairResult("nothing", ("LAYOUT_NOTHING_TO_REPAIR",), data={"plan_id": plan_id})
        layout = self._vault()
        if layout is None:
            return RepairResult("refused", ("LAYOUT_RECORD_INVALID",), data={})
        contract = self.contract()
        name = marker_name(contract)
        touched: list[str] = []
        for step in plan.steps:
            action = str(step["action"])
            path = str(step["path"])
            role = str(step.get("role", ""))
            if action == ACTION_CREATE_FOLDER:
                (layout.root / path).mkdir(parents=True, exist_ok=True)
            elif action == ACTION_CREATE_MARKER:
                write_marker(layout.root / path, name, expected_marker(contract, role))
            elif action == ACTION_ADOPT:
                into = str(step.get("into", ""))
                source = layout.root / path
                target = layout.root / into
                if target.exists():
                    return RepairResult(
                        "refused", ("LAYOUT_AMBIGUOUS_SOURCE",), data={"path": into}
                    )
                source.rename(target)
            touched.append(path)
        after = self.check()
        record = new_repair(
            {
                "schema_version": "1",
                "plan_id": plan.plan_id,
                "layout_fingerprint": plan.fingerprint,
                "actions": list(plan.actions),
                "paths": touched,
                "before_fingerprint": plan.fingerprint,
                "after_fingerprint": after.fingerprint,
                "actor": actor or UNKNOWN_ACTOR,
                "stamps": dict(stamps()),
            }
        )
        try:
            save_repair(self._repair_folder(layout), record, self._schema_of())
        except RECORD_ERRORS as exc:  # a broken capture is a contract failure, not a silent pass
            return RepairResult(
                "refused",
                ("LAYOUT_RECORD_INVALID",),
                data={"detail": str(exc), "paths": touched},
            )
        return RepairResult(
            "repaired",
            ("LAYOUT_REPAIRED",),
            repair_id=record.repair_id,
            actions=plan.actions,
            paths=tuple(touched),
            data={
                "repair_id": record.repair_id,
                "plan_id": plan.plan_id,
                "actions": list(plan.actions),
                "paths": touched,
                "after": after.kind,
            },
        )

    def repairs(self) -> tuple[dict[str, Any], ...]:
        """Read the durable repair records."""
        layout = self._vault()
        if layout is None:
            return ()
        return tuple(
            item.as_record()
            for item in load_repairs(self._repair_folder(layout), self._schema_of())
        )

    def upgrade(self) -> UpgradePlan:
        """Preview the declared edge the vault needs; nothing is written."""
        layout = self._vault()
        if layout is None:
            return UpgradePlan("refused", ("LAYOUT_RECORD_INVALID",), data={})
        rules = self._migration()
        contract_dir = contract_dir_of(self._context)
        if contract_dir is None:
            return UpgradePlan("refused", ("CONTRACT_MISSING",), data={})
        version, problem, present = up.read_state(
            layout.root, rules, up.load_state_schema(contract_dir)
        )
        if problem:
            return UpgradePlan(
                "refused",
                ("UPGRADE_RECORD_INVALID",),
                data={"problem": problem, "path": str(up.state_path(layout.root, rules))},
            )
        records, broken = up.load_upgrades(
            up.upgrade_folder(layout.root, rules), up.load_upgrade_schema(contract_dir)
        )
        if broken:
            return UpgradePlan(
                "refused",
                ("UPGRADE_RECORD_INVALID",),
                data={"records": list(broken)},
            )
        codes: list[str] = ["UPGRADE_STATE_REPORTED"]
        if not present:
            codes.append("UPGRADE_STATE_MISSING")
        kit = str(rules["kit_vault_version"])
        pending = self._pending_collisions()
        if version == kit:
            if pending:
                codes.append("UPGRADE_COLLISION_QUEUED")
                return UpgradePlan(
                    "collisions",
                    tuple(codes),
                    collisions=pending,
                    data={"version": version, "collisions": list(pending)},
                )
            codes.append("UPGRADE_NOTHING_TO_DO")
            return UpgradePlan(
                "nothing",
                tuple(codes),
                data={"version": version},
            )
        edge = up.edge_for(rules, version)
        if edge is None:
            codes.append("UPGRADE_EDGE_UNDECLARED")
            return UpgradePlan(
                "refused",
                tuple(codes),
                data={"version": version, "current": kit},
            )
        files, actions, collisions, undeclared = self._upgrade_plan(layout, rules, edge, records)
        limit = int(rules["max_plan_actions"])
        writing = sum(1 for item in files if str(item["action"]) in up.WRITING_ACTIONS)
        if writing > limit:
            codes.append("UPGRADE_PLAN_TOO_LARGE")
            return UpgradePlan(
                "refused",
                tuple(codes),
                data={"writing": writing, "limit": limit},
            )
        if collisions:
            codes.append("UPGRADE_COLLISION_QUEUED")
        if undeclared:
            codes.append("UPGRADE_CLASS_UNDECLARED")
        codes.append("UPGRADE_PLAN_PREVIEWED")
        edge_name = up.edge_id(edge)
        return UpgradePlan(
            "collisions" if collisions else "previewed",
            tuple(codes),
            up.plan_id_for(edge_name, actions, files),
            edge_name,
            tuple(actions),
            tuple(files),
            tuple(collisions),
            data={
                "plan_id": up.plan_id_for(edge_name, actions, files),
                "version": version,
                "current": kit,
                "edge": edge_name,
                "actions": list(actions),
                "files": [dict(item) for item in files],
                "collisions": list(collisions),
            },
        )

    def _migration(self) -> dict[str, Any]:
        """The pinned migration rules."""
        return up.migration_rules(self.contract())

    def _pending_collisions(self) -> tuple[str, ...]:
        """The upgrade collisions still open in Review."""
        review = module_instance(self._context, "review")
        if review is None:
            return ()
        found: set[str] = set()
        for item in review.cases():
            state = str(getattr(item, "state", "") or getattr(item.base, "state", ""))
            if str(item.kind) == "upgrade_merge" and state == "open":
                found.add(str(item.target))
        return tuple(sorted(found))

    def _upgrade_plan(
        self,
        layout: VaultLayout,
        rules: Mapping[str, Any],
        edge: Mapping[str, Any],
        records: Sequence[Mapping[str, Any]],
    ) -> tuple[list[dict[str, Any]], list[str], list[str], bool]:
        """Decide every vault file the edge could touch, without writing anything."""
        classes = list(rules["classes"])
        baseline = up.baseline_index(records)
        files: list[dict[str, Any]] = []
        collisions: list[str] = []
        undeclared = False
        roots = [layout.layer_path(name) for name in layout.layer_folders.values()]
        roots.append(layout.root / layout.durable_dir)
        for folder in roots:
            if not folder.is_dir():
                continue
            for path in sorted(folder.rglob("*")):
                if not path.is_file() or path.name.startswith("."):
                    continue
                relative = layout.relative(path)
                if up.excluded(relative, rules):
                    continue
                rule = up.class_for(relative, classes)
                if rule is None:
                    undeclared = True
                    continue
                try:
                    data = path.read_bytes()
                except OSError:
                    continue
                live_hash = hashlib.sha256(data).hexdigest()
                target, problem = up.target_bytes(relative, edge, data)
                target_hash = hashlib.sha256(target).hexdigest() if target is not None else ""
                policy = str(rule["merge_policy"])
                if problem:
                    action = up.ACTION_COLLISION
                elif target is not None and target == data:
                    action = up.ACTION_UNCHANGED
                elif policy == up.KEEP_POLICY:
                    action = up.ACTION_KEEP
                elif policy == up.REPLACE_POLICY:
                    action = up.ACTION_REPLACE
                elif target is None:
                    action = up.ACTION_KEEP
                else:
                    action = self._merge_action(
                        relative, data, live_hash, baseline, layout.root, rules, edge
                    )
                if action == up.ACTION_COLLISION:
                    collisions.append(relative)
                if action == up.ACTION_UNCHANGED:
                    continue
                files.append(
                    {
                        "path": relative,
                        "action": action,
                        "class": str(rule["class"]),
                        "live_hash": live_hash,
                        "target_hash": target_hash,
                    }
                )
        actions = [up.ACTION_WRITE_STATE]
        name = marker_name(self.contract())
        if any(not (layout.root / folder / name).is_file() for _, folder in self._roles(layout)):
            actions.append(up.ACTION_ADD_MARKERS)
        return files, actions, collisions, undeclared

    def _merge_action(
        self,
        relative: str,
        data: bytes,
        live_hash: str,
        baseline: Mapping[str, tuple[str, str]],
        root: Path,
        rules: Mapping[str, Any],
        edge: Mapping[str, Any],
    ) -> str:
        """Compare the human edit with what the kit last wrote, field by field."""
        entry = baseline.get(relative)
        if entry is None:
            return up.ACTION_ADOPT
        recorded_hash, upgrade_id = entry
        if recorded_hash == live_hash:
            return up.ACTION_APPLY
        stored = up.snapshot_bytes(root, rules, upgrade_id, relative, "post")
        if stored is None:
            return up.ACTION_ADOPT
        fields = up.changed_fields(stored, data)
        if fields is None:
            return up.ACTION_COLLISION
        touched = set(up.touched_fields(relative, edge))
        return up.ACTION_MERGE if not (set(fields) & touched) else up.ACTION_COLLISION

    def apply_upgrade(self, plan_id: str, *, actor: str = "") -> UpgradeResult:
        """Run exactly the plan a preview named, snapshotting every file first."""
        layout = self._vault()
        if layout is None:
            return UpgradeResult("refused", ("LAYOUT_RECORD_INVALID",), data={})
        if not plan_id:
            return UpgradeResult("refused", ("UPGRADE_PLAN_REQUIRED",), data={})
        rules = self._migration()
        contract_dir = contract_dir_of(self._context)
        if contract_dir is None:
            return UpgradeResult("refused", ("CONTRACT_MISSING",), data={})
        schema = up.load_upgrade_schema(contract_dir)
        records, _ = up.load_upgrades(up.upgrade_folder(layout.root, rules), schema)
        if any(
            str(item.get("plan_id", "")) == plan_id and not bool(item.get("rolled_back", False))
            for item in records
        ):
            return UpgradeResult(
                "nothing",
                ("UPGRADE_NOTHING_TO_DO",),
                plan_id=plan_id,
                data={"already_applied": True},
            )
        plan = self.upgrade()
        if plan_id != plan.plan_id:
            return UpgradeResult(
                "stale",
                ("UPGRADE_PLAN_STALE",),
                plan_id=plan_id,
                data={"expected": plan.plan_id},
            )
        if plan.kind == "nothing":
            return UpgradeResult(
                "nothing",
                ("UPGRADE_NOTHING_TO_DO",),
                plan_id=plan_id,
                data={},
            )
        if plan.kind == "refused":
            return UpgradeResult("refused", plan.codes, plan_id=plan_id, data=dict(plan.data))
        version, _, _ = up.read_state(layout.root, rules, up.load_state_schema(contract_dir))
        edge = up.edge_for(rules, version) or {}
        # Nothing is written until every file is read, checked against the plan, and snapshotted.
        staged: list[tuple[Mapping[str, Any], Path, bytes, bytes]] = []
        for item in plan.files:
            if str(item["action"]) not in up.WRITING_ACTIONS:
                continue
            path = layout.root / str(item["path"])
            if not path.is_file():
                continue
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() != str(item["live_hash"]):
                return UpgradeResult(
                    "stale",
                    ("UPGRADE_PLAN_STALE",),
                    plan_id=plan_id,
                    data={"moved": str(item["path"])},
                )
            target, _problem = up.target_bytes(str(item["path"]), edge, data)
            if target is None:
                continue
            staged.append((item, path, data, target))
        entries = [
            {
                "path": str(item["path"]),
                "action": str(item["action"]),
                "before_hash": str(item["live_hash"]),
                "after_hash": hashlib.sha256(target).hexdigest(),
            }
            for item, _path, _data, target in staged
        ]
        made = up.new_upgrade(
            plan_id=plan_id,
            edge=plan.edge,
            actions=plan.actions,
            files=entries,
            collisions=plan.collisions,
            actor=actor,
        )
        upgrade_id = str(made["upgrade_id"])
        state = up.state_path(layout.root, rules)
        state_relative = layout.relative(state)
        state_before = "0" * 64
        new_state_bytes = (
            json.dumps(
                up.new_state(str(edge.get("to", version)), "kdx-wiki"), indent=2, sort_keys=True
            )
            + chr(10)
        ).encode("utf-8")
        up.snapshot_root(layout.root, rules).joinpath(upgrade_id).mkdir(parents=True, exist_ok=True)
        if state.is_file():
            state_bytes = state.read_bytes()
            state_before = hashlib.sha256(state_bytes).hexdigest()
            up.write_snapshot(layout.root, rules, upgrade_id, state_relative, "pre", state_bytes)
        for planned, _path, data, _target in staged:
            up.write_snapshot(layout.root, rules, upgrade_id, str(planned["path"]), "pre", data)
        if up.ACTION_WRITE_STATE in plan.actions:
            entries.append(
                {
                    "path": state_relative,
                    "action": up.ACTION_APPLY,
                    "before_hash": state_before,
                    "after_hash": hashlib.sha256(new_state_bytes).hexdigest(),
                }
            )
        made["files"] = entries
        # The record comes first: a death from here on is a recorded, rollbackable upgrade.
        up.save_upgrade(up.upgrade_folder(layout.root, rules), made, schema)
        written: dict[str, dict[str, str]] = {}
        codes: list[str] = ["UPGRADE_SNAPSHOT_RECORDED"]
        merged = False
        for planned, path, _data, target in staged:
            atomic_write_bytes(path, target)
            up.write_snapshot(layout.root, rules, upgrade_id, str(planned["path"]), "post", target)
            written[str(planned["path"])] = {
                "before_hash": str(planned["live_hash"]),
                "after_hash": hashlib.sha256(target).hexdigest(),
            }
            if str(planned["action"]) == up.ACTION_MERGE:
                merged = True
        if up.ACTION_ADD_MARKERS in plan.actions:
            self._write_role_markers(layout)
        up.save_state(
            layout.root,
            rules,
            up.new_state(str(edge.get("to", version)), "kdx-wiki"),
        )
        if up.ACTION_WRITE_STATE in plan.actions:
            state_after = state.read_bytes()
            up.write_snapshot(layout.root, rules, upgrade_id, state_relative, "post", state_after)
            written[state_relative] = {
                "before_hash": state_before,
                "after_hash": hashlib.sha256(state_after).hexdigest(),
            }
        if merged:
            codes.append("UPGRADE_MERGE_KEPT")
        if plan.collisions:
            self._open_collision_cases(layout, plan.collisions)
            codes.append("UPGRADE_COLLISION_QUEUED")
        codes.append("UPGRADE_APPLIED")
        return UpgradeResult(
            "collisions" if plan.collisions else "applied",
            tuple(codes),
            upgrade_id=upgrade_id,
            plan_id=plan_id,
            files=written,
            data={
                "upgrade_id": upgrade_id,
                "plan_id": plan_id,
                "edge": plan.edge,
                "files": written,
                "collisions": list(plan.collisions),
            },
        )

    def _write_role_markers(self, layout: VaultLayout) -> None:
        """Give every role folder the marker this kit expects."""
        contract = self.contract()
        name = marker_name(contract)
        for role, folder in self._roles(layout):
            write_marker(layout.root / folder, name, expected_marker(contract, role))

    def _open_collision_cases(self, layout: VaultLayout, collisions: Sequence[str]) -> None:
        """Turn every collision into an ordinary Review case with bounded actions."""
        review = module_instance(self._context, "review")
        if review is None:
            return
        report = bundle_report(self._context)
        for relative in collisions:
            path = layout.root / relative
            digest = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else "0" * 64
            review.open(
                "upgrade_merge",
                relative,
                "UPGRADE_COLLISION_QUEUED",
                (Evidence(kind="hash", hash=digest, locator=relative),),
                CaseBase(
                    bundle_fingerprint=report.fingerprint if report else "",
                    operations=(OperationBase(target=relative, base_hash=digest),),
                ),
            )

    def rollback(self, *, upgrade_id: str = "") -> RollbackPlan:
        """Name the files one upgrade touched, and whether each still answers its hash."""
        layout = self._vault()
        if layout is None:
            return RollbackPlan("refused", ("LAYOUT_RECORD_INVALID",), data={})
        rules = self._migration()
        contract_dir = contract_dir_of(self._context)
        if contract_dir is None:
            return RollbackPlan("refused", ("CONTRACT_MISSING",), data={})
        records, broken = up.load_upgrades(
            up.upgrade_folder(layout.root, rules),
            up.load_upgrade_schema(contract_dir),
        )
        if broken:
            return RollbackPlan(
                "refused",
                ("UPGRADE_RECORD_INVALID",),
                data={"records": list(broken)},
            )
        if not records:
            return RollbackPlan(
                "nothing",
                ("UPGRADE_NOTHING_TO_DO",),
                data={"reason": "no upgrade has been applied"},
            )
        chosen: Mapping[str, Any] | None = None
        if upgrade_id:
            chosen = next(
                (item for item in records if str(item.get("upgrade_id")) == upgrade_id),
                None,
            )
            if chosen is None:
                return RollbackPlan(
                    "refused",
                    ("UPGRADE_RECORD_INVALID",),
                    data={"upgrade_id": upgrade_id, "reason": "no such upgrade record"},
                )
        else:
            live_records = [item for item in records if not bool(item.get("rolled_back", False))]
            if not live_records:
                return RollbackPlan(
                    "nothing",
                    ("UPGRADE_NOTHING_TO_DO",),
                    data={"reason": "every upgrade was rolled back"},
                )
            chosen = live_records[-1]
        made = str(chosen["upgrade_id"])
        rows: list[dict[str, Any]] = []
        mismatched: list[str] = []
        for item in chosen.get("files", ()):
            if str(item["action"]) not in up.WRITING_ACTIONS:
                continue
            relative = str(item["path"])
            path = layout.root / relative
            live = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""
            before = str(item["before_hash"])
            untouched = live == before or (not live and set(before) == {"0"})
            rows.append(
                {
                    "path": relative,
                    "before_hash": str(item["before_hash"]),
                    "after_hash": str(item["after_hash"]),
                    "live_hash": live,
                    "restorable": untouched or live == str(item["after_hash"]),
                }
            )
            if not untouched and live != str(item["after_hash"]):
                mismatched.append(relative)
        if not rows:
            return RollbackPlan(
                "nothing",
                ("UPGRADE_NOTHING_TO_DO",),
                upgrade_id=made,
                data={"reason": "that upgrade wrote no files"},
            )
        if mismatched:
            return RollbackPlan(
                "mismatch",
                ("UPGRADE_ROLLBACK_HASH_MISMATCH",),
                upgrade_id=made,
                files=tuple(rows),
                data={"mismatched": mismatched},
            )
        return RollbackPlan(
            "previewed",
            ("UPGRADE_ROLLBACK_PREVIEWED",),
            up.rollback_plan_id(made, [dict(item) for item in chosen.get("files", ())]),
            made,
            tuple(rows),
            data={
                "plan_id": up.rollback_plan_id(
                    made, [dict(item) for item in chosen.get("files", ())]
                ),
                "upgrade_id": made,
                "files": [dict(item) for item in rows],
            },
        )

    def apply_rollback(
        self, plan_id: str, *, upgrade_id: str = "", actor: str = ""
    ) -> UpgradeResult:
        """Restore every file the upgrade wrote, only if each still answers its hash."""
        if not plan_id:
            return UpgradeResult("refused", ("UPGRADE_PLAN_REQUIRED",), data={})
        plan = self.rollback(upgrade_id=upgrade_id)
        if plan.kind in ("refused", "nothing"):
            return UpgradeResult(plan.kind, plan.codes, plan_id=plan_id, data=dict(plan.data))
        if plan_id != plan.plan_id:
            return UpgradeResult(
                "stale",
                ("UPGRADE_PLAN_STALE",),
                plan_id=plan_id,
                data={"expected": plan.plan_id},
            )
        if plan.kind == "mismatch":
            return UpgradeResult(
                "mismatch",
                plan.codes,
                upgrade_id=plan.upgrade_id,
                plan_id=plan_id,
                data=dict(plan.data),
            )
        layout = self._vault()
        if layout is None:
            return UpgradeResult(
                "refused",
                ("LAYOUT_RECORD_INVALID",),
                plan_id=plan_id,
                data={},
            )
        rules = self._migration()
        state = up.state_path(layout.root, rules)
        state_relative = layout.relative(state)
        written: dict[str, dict[str, str]] = {}
        snapshots: dict[str, bytes] = {}
        for item in plan.files:
            relative = str(item["path"])
            if relative == state_relative or str(item["live_hash"]) == str(item["before_hash"]):
                continue
            stored = up.snapshot_bytes(layout.root, rules, plan.upgrade_id, relative, "pre")
            if stored is None:
                return UpgradeResult(
                    "refused",
                    ("UPGRADE_RECORD_INVALID",),
                    plan_id=plan_id,
                    data={"missing_snapshot": relative},
                )
            snapshots[relative] = stored
        for item in plan.files:
            relative = str(item["path"])
            if relative not in snapshots:
                continue
            stored = snapshots[relative]
            target = layout.root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_bytes(target, stored)
            written[relative] = {
                "before_hash": str(item["live_hash"]),
                "after_hash": hashlib.sha256(stored).hexdigest(),
            }
        restored = up.snapshot_bytes(layout.root, rules, plan.upgrade_id, state_relative, "pre")
        if restored is None:
            state.unlink(missing_ok=True)
        else:
            atomic_write_bytes(state, restored)
        up.mark_rolled_back(up.upgrade_folder(layout.root, rules), plan.upgrade_id)
        return UpgradeResult(
            "applied",
            ("UPGRADE_ROLLBACK_APPLIED",),
            upgrade_id=plan.upgrade_id,
            plan_id=plan_id,
            files=written,
            data={"upgrade_id": plan.upgrade_id, "files": written},
        )

    def notes(self) -> NotesResult:
        """Report the knowledge tree from the notes themselves; nothing is written."""
        layout = self._vault()
        if layout is None:
            return NotesResult("empty", ("LAYOUT_NOTES_EMPTY",), data={})
        rules = knowledge_rules(self.contract())
        entries = note_entries(layout, rules)
        folders = topic_folders(entries, str(rules.get("layer", "wiki")))
        roots = tuple(layout.creation_roots)
        fingerprint = tree_fingerprint(entries)
        codes: list[str] = []
        kind = "empty"
        if not entries:
            codes.append("LAYOUT_NOTES_EMPTY")
        else:
            kind = "reported"
            codes.append("LAYOUT_NOTES_REPORTED")
            if any(not bool(item["at_creation_root"]) for item in entries):
                codes.append(CODE_PLACEMENT)
        data = {
            "notes": [dict(item) for item in entries],
            "folders": list(folders),
            "creation_roots": list(roots),
            "fingerprint": fingerprint,
        }
        return NotesResult(kind, tuple(codes), entries, folders, roots, fingerprint, data)

    def reorganize(self, source: str, target: str, *, actor: str = "") -> MoveResult:
        """Queue one reviewed move; nothing moves until a decision is applied."""
        layout = self._vault()
        if layout is None:
            return MoveResult("refused", ("LAYOUT_RECORD_INVALID",), data={})
        rules = knowledge_rules(self.contract())
        entries = note_entries(layout, rules)
        code, path = move_problem(source, target, layout, rules, entries)
        if code == CODE_UNCHANGED:
            return MoveResult("nothing", ("LAYOUT_MOVE_UNCHANGED",), data={"path": path})
        if code:
            return MoveResult("refused", (code,), data={"path": path})
        known = {str(item["path"]): str(item["hash"]) for item in entries}
        payload = {
            "kind": "mutation",
            "actor": actor or "unknown",
            "trigger": "reorganize",
            "case_kind": "reorganization",
            "base_fingerprint": tree_fingerprint(entries),
            "operations": [
                {
                    "action": "move_note",
                    "source": source,
                    "target": target,
                    "base_hash": known[source],
                }
            ],
        }
        proposal = module_instance(self._context, "proposal")
        if proposal is None:
            return MoveResult("refused", ("LAYOUT_MOVE_NOT_REVIEWED",), data={})
        result = proposal.submit(payload)
        if result.typed is None or str(result.kind) not in ("accepted", "held"):
            return MoveResult(
                "refused",
                tuple(result.codes) or ("LAYOUT_MOVE_NOT_REVIEWED",),
                data={"problems": list(result.problems)},
            )
        proposal_id = str(result.typed.proposal_id)
        case_id = self._case_for_proposal(proposal_id)
        return MoveResult(
            "queued",
            ("LAYOUT_MOVE_QUEUED",),
            proposal_id=proposal_id,
            case_id=case_id,
            data={
                "proposal_id": proposal_id,
                "case_id": case_id,
                "source": source,
                "target": target,
                "base_hash": known[source],
            },
        )

    def split(
        self,
        path: str,
        *,
        max_bytes: int = 0,
        apply_plan: str = "",
        actor: str = "",
        mode: str = "reviewed",
    ) -> MoveResult:
        """Cut one oversized note into parts at its headings, as a plan a human applies.

        The preview writes nothing and prints a plan id bound to the note's exact bytes. Applying
        recomputes the plan from the live note: a note that changed since reads as stale. Parts
        are plain new notes (Bronze); the original becomes an index that links to them, so a
        Gold label on it reads as stale until a human attests the new bytes.
        """
        layout = self._vault()
        if layout is None:
            return MoveResult("refused", ("LAYOUT_RECORD_INVALID",), data={})
        rules = knowledge_rules(self.contract())
        base = str(rules.get("layer", "wiki")) + "/"
        target = layout.root / path
        parts_of = path.split("/")
        usable = (
            path.startswith(base)
            and path.endswith(".md")
            and not any(part.startswith(".") or part == ".." for part in parts_of)
            and target.is_file()
        )
        if not usable:
            return MoveResult("refused", ("LAYOUT_MOVE_SOURCE_ABSENT",), data={"path": path})
        try:
            raw = target.read_bytes()
            text = raw.decode("utf-8")
        except (OSError, UnicodeDecodeError):
            return MoveResult("refused", ("LAYOUT_RECORD_INVALID",), data={"path": path})
        known = {path: hashlib.sha256(raw).hexdigest()}
        title = target.stem.replace("-", " ").replace("_", " ")
        plan = sp.plan_split(path, text, known[path], title, max_bytes)
        if plan is None:
            return MoveResult("nothing", ("LAYOUT_NOTHING_TO_REPAIR",), data={"path": path})
        if not sp.lossless(plan, text):
            return MoveResult("refused", ("LAYOUT_RECORD_INVALID",), data={"path": path})
        clashes = [part.path for part in plan.parts if (layout.root / part.path).exists()]
        data = plan.summary()
        if not apply_plan:
            data["clashes"] = clashes
            return MoveResult("previewed", ("LAYOUT_PLAN_PREVIEWED",), data=data)
        if apply_plan != plan.plan_id:
            return MoveResult("stale", ("LAYOUT_PLAN_STALE",), data=data)
        if not actor:
            return MoveResult("refused", ("LAYOUT_MOVE_NOT_REVIEWED",), data=data)
        txn = module_instance(self._context, "txn")
        if txn is None:
            return MoveResult("refused", ("LAYOUT_MOVE_NOT_REVIEWED",), data=data)
        from kdx_wiki.domain.transactions import hash_of

        creates: list[dict[str, Any]] = []
        for part in plan.parts:
            existing = layout.root / part.path
            if existing.exists():
                try:
                    same = existing.read_bytes() == part.text.encode("utf-8")
                except OSError:
                    same = False
                if not same:
                    return MoveResult(
                        "refused", ("LAYOUT_MOVE_TARGET_EXISTS",), data={**data, "path": part.path}
                    )
                continue
            creates.append({"action": "create_note", "target": part.path, "body": part.text})
        batch = max(1, int(txn.max_operations()))
        steps = [creates[index : index + batch] for index in range(0, len(creates), batch)]
        # The index replaces exactly the bytes the plan was cut from: a note saved while the
        # parts were being written reads as stale instead of being overwritten.
        steps.append(
            [
                {
                    "action": "revise_note",
                    "target": path,
                    "base_hash": hash_of(raw),
                    "body": plan.index_text,
                }
            ]
        )
        written: list[Any] = []
        for number, operations in enumerate(steps):
            result = txn.apply_operations(
                operations,
                subject="split:" + plan.plan_id[:24] + "_" + str(number),
                mode=mode,
                actor=actor,
            )
            if result.kind == "applied" and result.transaction is not None:
                written.append(result.transaction)
            if result.kind not in ("applied", "replay"):
                undone, kept = self._remove_split_parts(txn, written)
                return MoveResult(
                    "stale" if result.kind == "stale" else "refused",
                    tuple(result.codes) or ("LAYOUT_MOVE_NOT_REVIEWED",),
                    data={
                        **data,
                        "txn": result.kind,
                        "step": number,
                        "rolled_back": undone,
                        "left_behind": kept,
                    },
                )
        return MoveResult("applied", ("LAYOUT_REPAIRED",), data=data)

    def _remove_split_parts(self, txn: Any, written: list[Any]) -> tuple[list[str], list[str]]:
        """Take back the parts a split that could not finish already wrote.

        Without this a failed last step leaves the parts and the untouched original side by
        side, the same text twice. Each part is deleted only while it still holds the bytes the
        split wrote; a part someone already edited stays and is named.
        """
        undone: list[str] = []
        kept: list[str] = []
        for transaction in reversed(written):
            inverse = [
                {
                    "action": "delete_note",
                    "target": item.target,
                    "base_hash": item.after_hash,
                    "body": "",
                }
                for item in transaction.operations
                if item.action == "create_note"
            ]
            if not inverse:
                continue
            result = txn.apply_operations(
                inverse,
                subject=f"undo:{transaction.transaction_id}",
                mode="compensation",
                compensates=transaction.transaction_id,
            )
            targets = [str(item["target"]) for item in inverse]
            (undone if result.kind == "applied" else kept).extend(targets)
        return undone, kept

    def big_notes(self) -> list[tuple[str, int]]:
        """The knowledge notes over the size limit, biggest first (sizes only, nothing read)."""
        layout = self._vault()
        if layout is None:
            return []
        limit = self.split_limit()
        folder = layout.layer_path("wiki")
        base = layout.layer_folder("wiki") + "/"
        found: list[tuple[str, int]] = []
        pending = [("", str(folder))]
        while pending:
            prefix, here = pending.pop()
            try:
                with os.scandir(here) as entries:
                    for entry in entries:
                        if entry.name.startswith(".") or entry.is_symlink():
                            continue
                        if entry.is_dir():
                            pending.append((prefix + entry.name + "/", entry.path))
                        elif entry.name.endswith(".md") and entry.stat().st_size > limit:
                            found.append((base + prefix + entry.name, entry.stat().st_size))
            except OSError:
                continue
        return sorted(found, key=lambda item: (-item[1], item[0]))

    def split_scan(self, *, apply: bool = False, actor: str = "") -> MoveResult:
        """Find every note over the size limit and deal with it the way the mode says.

        manual (default): nothing is written; each note is listed with its plan id and the
        command, and the answer is "a human must decide". auto: notes nobody has vouched for
        (Bronze) are split by the system; Silver and Gold notes, and every official document,
        are only listed. With ``apply`` and a named ``actor`` a person splits all of them.
        """
        found = self.big_notes()
        part = self.split_part_bytes()
        if not found:
            return MoveResult(
                "nothing", ("LAYOUT_NOTHING_TO_REPAIR",), data={"limit": self.split_limit()}
            )
        trust = module_instance(self._context, "trust")
        mode = self.split_mode()
        human = bool(apply and actor)
        done: list[dict[str, Any]] = []
        waiting: list[dict[str, Any]] = []
        for path, size in found:
            tier = str(trust.tier_of(path)) if trust is not None else ""
            preview = self.split(path, max_bytes=part)
            row: dict[str, Any] = {
                "path": path,
                "bytes": size,
                "tier": tier or "unknown",
                "plan_id": str(preview.data.get("plan_id", "")),
            }
            if preview.kind != "previewed":
                row["problem"] = list(preview.codes)
                waiting.append(row)
                continue
            allowed = human or (mode == "auto" and tier in AUTO_TIERS)
            if not allowed:
                row["do"] = (
                    f"kdx layout split --path {path} (preview), then --apply-plan "
                    f"{row['plan_id']} --actor YOU"
                )
                waiting.append(row)
                continue
            # A split nobody decided is recorded as automatic, never as reviewed, so the
            # receipt tells the truth and `kdx undo` can take it back.
            result = self.split(
                path,
                max_bytes=part,
                apply_plan=row["plan_id"],
                actor=actor or AUTO_ACTOR,
                mode="reviewed" if human else "automatic",
            )
            row["result"] = result.kind
            (done if result.kind == "applied" else waiting).append(row)
        data = {"mode": mode, "limit": self.split_limit(), "split": done, "waiting": waiting}
        if waiting:
            return MoveResult("attention", ("LAYOUT_PLAN_REQUIRED",), data=data)
        return MoveResult("applied", ("LAYOUT_REPAIRED",), data=data)

    def _case_for_proposal(self, proposal_id: str) -> str:
        """Return the review case one proposal earned, if there is one."""
        review = module_instance(self._context, "review")
        if review is None:
            return ""
        for item in review.cases():
            if str(getattr(item.base, "proposal_id", "")) == proposal_id:
                return str(item.case_id)
        return ""

    # ------------------------------------------------------------------ hooks

    def diagnostics(self) -> tuple[DiagnosticCheck, ...]:
        """Report the layout posture and the repair history."""
        check = self.check()
        severity = {
            "intact": DiagnosticSeverity.INFO,
            "findings": DiagnosticSeverity.WARNING,
            "blocked": DiagnosticSeverity.ERROR,
            "invalid": DiagnosticSeverity.ERROR,
        }[check.kind]
        checks: list[DiagnosticCheck] = [
            DiagnosticCheck(
                name="layout",
                message=f"layout {check.kind}: {_wrong(check)} finding(s)",
                severity=severity,
                hint="" if check.kind == "intact" else "Preview the repair plan.",
                module=self.name,
            )
        ]
        records = self.repairs()
        if records:
            checks.append(
                DiagnosticCheck(
                    name="layout-repairs",
                    message=f"{len(records)} recorded repair(s), latest {records[-1]['repair_id']}",
                    severity=DiagnosticSeverity.INFO,
                    module=self.name,
                )
            )
        return tuple(checks)

    def health(self) -> dict[str, Any]:
        """Report the layout posture for the status surface."""
        check = self.check()
        return {
            "module": self.name,
            "kind": check.kind,
            "findings": len(check.findings),
            "repairs": len(self.repairs()),
            "codes": list(check.codes),
        }

    def register_cli(self, surface: CliSurface) -> None:
        """Expose the layout surface: check, repair behind a plan id, and the history."""
        surface.add_command(
            CliCommand(
                name="layout",
                outcome_codes=OUTCOME_CODES,
                help="Check the vault layout and repair only kit infrastructure.",
                module_name=self.name,
                subcommands=(
                    CliCommand(
                        name="check",
                        help="Report the layout without writing anything.",
                        module_name=self.name,
                        handler=_layout_check_command,
                        args=_check_args(),
                    ),
                    CliCommand(
                        name="repair",
                        help="Preview a repair plan, or apply it by its exact plan id.",
                        module_name=self.name,
                        handler=_layout_repair_command,
                        args=_repair_args(),
                    ),
                    CliCommand(
                        name="repairs",
                        help="Read the durable repair records.",
                        module_name=self.name,
                        handler=_layout_repairs_command,
                        args=_repairs_args(),
                    ),
                    CliCommand(
                        name="upgrade",
                        help="Preview a declared edge, or apply it behind its plan id.",
                        module_name=self.name,
                        handler=_layout_upgrade_command,
                        args=_upgrade_args(),
                    ),
                    CliCommand(
                        name="rollback",
                        help="Preview a rollback, or apply it behind its plan id.",
                        module_name=self.name,
                        handler=_layout_rollback_command,
                        args=_rollback_args(),
                    ),
                    CliCommand(
                        name="notes",
                        help="Report the knowledge tree without writing anything.",
                        module_name=self.name,
                        handler=_layout_notes_command,
                        args=_notes_args(),
                    ),
                    CliCommand(
                        name="split",
                        help="Cut an oversized note into parts at its headings (plan, then apply).",
                        module_name=self.name,
                        handler=_layout_split_command,
                        args=_split_args(),
                    ),
                    CliCommand(
                        name="reorganize",
                        help="Queue one reviewed move of a knowledge note.",
                        module_name=self.name,
                        handler=_layout_reorganize_command,
                        args=_reorganize_args(),
                    ),
                ),
            )
        )


MODULE = LayoutModule()
