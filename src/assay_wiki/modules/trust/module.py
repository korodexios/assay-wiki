"""trust: the tier a knowledge note carries, bound to the bytes that earned it.

A tier is metadata on the note, never a folder. Bronze is the default a note gets by existing;
Silver is what a review — human or machine — grants; Gold is granted only by a recorded human
attestation. Every tier change goes through the transaction spine and ends in a receipt, and a
note whose bytes moved is reported stale instead of being quietly re-tiered.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from fnmatch import fnmatch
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
    IpcRequest,
    IpcRoute,
    Module,
    ScopedConfig,
)

from assay_wiki.contract.exitbands import OUTCOME_CODES, ExitBand
from assay_wiki.contract.validate import load_schema
from assay_wiki.domain import trust as tr
from assay_wiki.domain.actors import acting_user
from assay_wiki.domain.cases import CaseBase, Evidence, OperationBase
from assay_wiki.domain.fsio import atomic_write_text
from assay_wiki.domain.ids import id_path
from assay_wiki.domain.jsonio import loads as json_loads
from assay_wiki.domain.reasons import Outcome
from assay_wiki.domain.services import (
    bundle_report,
    contract_dir_of,
    module_instance,
    reason_registry,
    vault_layout,
)
from assay_wiki.domain.transactions import hash_of
from assay_wiki.errors import RECORD_ERRORS
from assay_wiki.presentation import detail_or_plain, emit
from assay_wiki.texts import register_texts

DEFAULT_ACTOR: str = ""
MODE_REVIEWED: str = "reviewed"
PLAN_FOLDER = "var/trust/plans"
#: Up to this many paths, tiers_of looks each note up instead of walking the whole layer.
DIRECT_LOOKUP_PATHS = 256

EMITTED_CODES: tuple[str, ...] = tr.EMITTED_CODES

REPORT_CODES: Mapping[str, int] = {
    "reported": 0,
    "empty": 10,
    "refused": int(ExitBand.VALIDATION_FAILED),
}
ATTEST_CODES: Mapping[str, int] = {
    "previewed": 0,
    "recorded": 0,
    "nothing": 10,
    "refused": int(ExitBand.VALIDATION_FAILED),
    "stale": int(ExitBand.STALE),
}
CHANGE_CODES: Mapping[str, int] = {
    "applied": 0,
    "nothing": 10,
    "refused": int(ExitBand.VALIDATION_FAILED),
    "stale": int(ExitBand.STALE),
}
MIGRATE_CODES: Mapping[str, int] = {
    "previewed": 0,
    "applied": 0,
    "nothing": 10,
    "refused": int(ExitBand.VALIDATION_FAILED),
    "stale": int(ExitBand.STALE),
}
CHECK_CODES: Mapping[str, int] = {
    "clean": 0,
    "drift": int(ExitBand.QUEUED),
    "refused": int(ExitBand.VALIDATION_FAILED),
    "empty": 10,
}


@dataclass(frozen=True, slots=True)
class TrustReport:
    """What every knowledge note's tier actually is, and how it got there."""

    kind: str
    codes: tuple[str, ...]
    notes: tuple[Mapping[str, Any], ...] = ()
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class AttestPlan:
    """A zero-write attestation preview, bound to the body hashes it saw."""

    kind: str
    codes: tuple[str, ...]
    plan_id: str = ""
    tier: str = ""
    notes: tuple[Mapping[str, Any], ...] = ()
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class AttestResult:
    """One durable attestation and the receipts that bind it."""

    kind: str
    codes: tuple[str, ...]
    attestation_id: str = ""
    receipts: tuple[str, ...] = ()
    notes: tuple[Mapping[str, Any], ...] = ()
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ChangeResult:
    """One tier change on one note, or the reason it was refused."""

    kind: str
    codes: tuple[str, ...]
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class DriftResult:
    """The notes whose tier no longer matches their bytes, and the cases opened."""

    kind: str
    codes: tuple[str, ...]
    paths: tuple[str, ...] = ()
    cases: tuple[str, ...] = ()
    data: dict[str, Any] = field(default_factory=dict)


def _trust(request: CliRequest) -> Any:
    """Return the trust module through the registry, or None."""
    return module_instance(request.context, "trust")


def _outcome(
    request: CliRequest, verdict: str, band: int, codes: Sequence[str], data: Mapping[str, Any]
) -> int:
    """Render one trust outcome, in the same envelope as every other command."""
    registry = reason_registry(request.context)
    details = tuple(detail_or_plain(registry, code) for code in codes)
    return emit(
        Outcome(verdict=verdict, band=band, details=details, data=dict(data)),
        as_json=bool(request.flag("as_json")),
    )


def _missing(request: CliRequest) -> int:
    """Answer when the module is not loaded."""
    return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})


def _paths_of(request: CliRequest) -> tuple[str, ...]:
    """Read --path, which may be given once or many times."""
    raw = request.option("path", None)
    if isinstance(raw, str):
        return (raw,) if raw else ()
    if isinstance(raw, Sequence):
        return tuple(str(item) for item in raw if str(item))
    return ()


def _actor_kind_of(request: CliRequest) -> str:
    """Read the declared actor kind; empty when it is missing or not one of the known kinds."""
    kind = str(request.option("actor_kind", "") or "")
    return kind if kind in tr.ACTOR_KINDS else ""


def _actor_kind_missing(request: CliRequest) -> int:
    """Refuse a grant that did not say who is granting it: authority is never assumed."""
    return _outcome(
        request,
        "refused",
        int(ExitBand.VALIDATION_FAILED),
        ("TRUST_HUMAN_REQUIRED",),
        {"reason": "--actor-kind must be one of " + ", ".join(tr.ACTOR_KINDS)},
    )


def _trust_report_command(request: CliRequest) -> int:
    """Report every knowledge note's tier and provenance, writing nothing."""
    module = _trust(request)
    if module is None:
        return _missing(request)
    result = module.report()
    return _outcome(request, result.kind, REPORT_CODES[result.kind], result.codes, result.data)


def _trust_attest_command(request: CliRequest) -> int:
    """Preview an attestation, or apply the plan whose id was given."""
    module = _trust(request)
    if module is None:
        return _missing(request)
    actor_kind = _actor_kind_of(request)
    if not actor_kind:
        return _actor_kind_missing(request)
    plan_id = str(request.option("apply_plan", "") or "")
    if plan_id:
        result: Any = module.apply_attestation(
            plan_id,
            tier=str(request.option("tier", "gold")),
            actor=acting_user(request, DEFAULT_ACTOR),
            actor_kind=actor_kind,
        )
        return _outcome(request, result.kind, ATTEST_CODES[result.kind], result.codes, result.data)
    paths = _paths_of(request)
    if bool(request.flag("all_notes")):
        paths = tuple(relative for relative, _ in module.note_entries())
    plan = module.attest(
        paths,
        tier=str(request.option("tier", "gold")),
        actor=acting_user(request, DEFAULT_ACTOR),
        actor_kind=actor_kind,
    )
    return _outcome(request, plan.kind, ATTEST_CODES[plan.kind], plan.codes, plan.data)


def _trust_change_command(request: CliRequest) -> int:
    """Raise or lower one note's tier through the transaction spine."""
    module = _trust(request)
    if module is None:
        return _missing(request)
    actor_kind = _actor_kind_of(request)
    if not actor_kind:
        return _actor_kind_missing(request)
    result = module.change(
        str(request.option("path", "")),
        str(request.option("tier", "")),
        actor=acting_user(request, DEFAULT_ACTOR),
        actor_kind=actor_kind,
    )
    return _outcome(request, result.kind, CHANGE_CODES[result.kind], result.codes, result.data)


def _trust_migrate_command(request: CliRequest) -> int:
    """Fold the tier block of older notes into the author's own front matter."""
    module = _trust(request)
    if module is None:
        return _missing(request)
    result = module.migrate_layout(apply=bool(request.flag("apply")))
    return _outcome(request, result.kind, MIGRATE_CODES[result.kind], result.codes, result.data)


def _trust_check_command(request: CliRequest) -> int:
    """Re-open Review for every note whose tier no longer matches its bytes."""
    module = _trust(request)
    if module is None:
        return _missing(request)
    result = module.check()
    return _outcome(request, result.kind, CHECK_CODES[result.kind], result.codes, result.data)


def _report_args() -> tuple[CliArgument, ...]:
    """The arguments of kdx trust report."""
    return (
        CliArgument(flags=("--json",), dest="as_json", action="store_true", help="Machine form."),
    )


def _attest_args() -> tuple[CliArgument, ...]:
    """The arguments of kdx trust attest."""
    return (
        CliArgument(
            flags=("--path",),
            dest="path",
            metavar="PATH",
            action="append",
            default=None,
            help="A note to attest; repeat for more than one.",
        ),
        CliArgument(
            flags=("--all",),
            dest="all_notes",
            action="store_true",
            help="Attest every knowledge note the layer holds.",
        ),
        CliArgument(
            flags=("--tier",),
            dest="tier",
            metavar="TIER",
            help="The tier to grant: bronze, silver, or gold.",
        ),
        CliArgument(
            flags=("--actor",),
            dest="actor",
            metavar="NAME",
            help="Who grants the tier; Gold needs a named human.",
        ),
        CliArgument(
            flags=("--actor-kind",),
            dest="actor_kind",
            metavar="KIND",
            choices=("human", "machine", "automation"),
            help="What kind of actor grants it; a machine caps at Silver.",
        ),
        CliArgument(
            flags=("--apply",),
            dest="apply_plan",
            metavar="PLAN_ID",
            help="Apply exactly this previewed plan; without it, preview only.",
        ),
        CliArgument(flags=("--json",), dest="as_json", action="store_true", help="Machine form."),
    )


def _change_args() -> tuple[CliArgument, ...]:
    """The arguments of kdx trust change."""
    return (
        CliArgument(
            flags=("--path",),
            dest="path",
            metavar="PATH",
            help="The note whose tier changes, vault-relative.",
            required=True,
        ),
        CliArgument(
            flags=("--tier",),
            dest="tier",
            metavar="TIER",
            help="The tier to move to: bronze, silver, or gold.",
            required=True,
        ),
        CliArgument(
            flags=("--actor",),
            dest="actor",
            metavar="NAME",
            help="Who changed the tier; recorded as unknown when unstated.",
        ),
        CliArgument(
            flags=("--actor-kind",),
            dest="actor_kind",
            metavar="KIND",
            choices=("human", "machine", "automation"),
            help="What kind of actor changed it.",
        ),
        CliArgument(flags=("--json",), dest="as_json", action="store_true", help="Machine form."),
    )


def _migrate_args() -> tuple[CliArgument, ...]:
    """The arguments of kdx trust migrate."""
    return (
        CliArgument(
            flags=("--apply",),
            dest="apply",
            action="store_true",
            help="Rewrite the notes; without it only list them.",
        ),
        CliArgument(flags=("--json",), dest="as_json", action="store_true", help="Machine form."),
    )


def _check_args() -> tuple[CliArgument, ...]:
    """The arguments of kdx trust check."""
    return (
        CliArgument(flags=("--json",), dest="as_json", action="store_true", help="Machine form."),
    )


class TrustModule(Module):
    """The trust tier of every knowledge note, and the attestation ledger behind it."""

    name = "trust"
    description = (
        "Trust tiers as hash-bound metadata: Bronze "
        + "by default, Silver by review, Gold only by attestation."
    )
    version = "0.8.1"

    def __init__(self) -> None:
        super().__init__()
        self._context: CoreContext | None = None
        self._rules: tr.TrustRules | None = None
        self._schema: Mapping[str, Any] | None = None

    def init(self, context: CoreContext) -> None:
        self._context = context
        self._rules = None
        register_texts(context)
        self._schema = None
        contract_dir = contract_dir_of(context)
        if contract_dir is not None:
            self._rules = tr.trust_rules(contract_dir)
            self._schema = load_schema(contract_dir, "schemas/" + tr.ATTESTATION_SCHEMA)

    def on_config_reload(self, config: ScopedConfig) -> None:
        self.init(self.require_context())

    def config_schema(self) -> ConfigSchema:
        """The trust posture is the pinned contract; configuration cannot widen it."""
        return ConfigSchema(module=self.name, fields=())

    def rules(self) -> tr.TrustRules | None:
        return self._rules

    def schema(self) -> Mapping[str, Any] | None:
        return self._schema

    def plan_folder(self) -> Path | None:
        """The disposable folder holding previews: a plan is consent, not authority."""
        layout = vault_layout(self._context)
        if layout is None:
            return None
        return layout.root / PLAN_FOLDER

    def attestation_folder(self) -> Path | None:
        layout = vault_layout(self._context)
        rules = self._rules
        if layout is None or rules is None or not rules.attestation_folder:
            return None
        return layout.root / rules.attestation_folder

    def note_entries(self) -> tuple[tuple[str, Path], ...]:
        """Every knowledge note the layer holds, in path order."""
        layout = vault_layout(self._context)
        rules = self._rules
        if layout is None or rules is None:
            return ()
        try:
            folder = layout.layer_path(rules.layer)
        except RECORD_ERRORS:
            return ()
        if not folder.is_dir():
            return ()
        # One os.walk instead of rglob + relative_to: the same notes in the same order (by path
        # parts), linked folders not entered, linked files kept when they lead to a file.
        found: list[tuple[tuple[str, ...], str, Path]] = []
        prefix = layout.layer_folder(rules.layer)
        for here, folders, names in os.walk(folder):
            folders[:] = [name for name in folders if not name.startswith(".")]
            below = Path(here).relative_to(folder).parts
            for name in names:
                if name.startswith(".") or not fnmatch(name, rules.note_glob):
                    continue
                path = Path(here, name)
                if not path.is_file():
                    continue
                parts = (*below, name)
                found.append((parts, prefix + "/" + "/".join(parts), path))
        found.sort(key=lambda row: row[0])
        return tuple((relative, path) for _parts, relative, path in found)

    def _reader(self) -> Callable[[str, Path], dict[str, Any]]:
        """Read notes so that Gold counts only where a human attestation record backs it."""
        rules = self._rules
        records: tuple[Mapping[str, Any], ...] | None = None
        edges: dict[str, set[str]] | None = None

        def read(relative: str, path: Path) -> dict[str, Any]:
            def backing(fields: Mapping[str, str], live: str) -> bool:
                nonlocal edges, records
                if records is None:
                    records = self.attestations()
                if edges is None:
                    edges = tr.move_edges(self._receipts())
                aliases = tr.path_aliases(edges, relative)
                return tr.gold_backed(records, relative, fields, aliases)

            assert rules is not None
            return tr.read_note(path, rules, backing)

        return read

    def attestations(self) -> tuple[Mapping[str, Any], ...]:
        folder = self.attestation_folder()
        if folder is None:
            return ()
        return tr.load_attestations(folder, self._schema)

    def _receipts(self) -> tuple[Any, ...]:
        receipts = module_instance(self._context, "receipts")
        if receipts is None:
            return ()
        return tuple(receipts.receipts())

    def _provenance(
        self,
        relative: str,
        state: Mapping[str, Any],
        receipts: Sequence[Any],
        attestations: Sequence[Mapping[str, Any]],
        edges: Mapping[str, set[str]],
    ) -> dict[str, Any]:
        """State the four provenance legs separately; unknown when a leg cannot be proved."""
        ledger = [
            str(receipt.receipt_id)
            for receipt in receipts
            if any(str(operation.target) == relative for operation in receipt.operations)
        ]
        verification, current = tr.verification_leg(
            attestations,
            relative,
            str(state.get("body_hash", "")),
            tr.path_aliases(edges, relative),
        )
        block = dict(state.get("block", {}))
        origin = str(block.get("origin", "")) or tr.UNKNOWN
        return {
            "sources": self._sources_for(relative, receipts),
            "origin": origin,
            "verification": [dict(item) for item in verification],
            "ledger": ledger,
            "attestation_current": current,
        }

    def _sources_for(self, relative: str, receipts: Sequence[Any]) -> list[str]:
        """Follow the durable chain: receipt, decision, case, evidence."""
        review = module_instance(self._context, "review")
        if review is None:
            return []
        for receipt in reversed(list(receipts)):
            if not any(str(operation.target) == relative for operation in receipt.operations):
                continue
            decision_id = str(dict(receipt.transaction).get("decision_id", ""))
            if not decision_id:
                continue
            decision = review.decision(decision_id)
            if decision is None:
                continue
            case = review.case(str(decision.case_id))
            if case is None:
                continue
            found = [
                str(item.source_id or item.locator)
                for item in case.evidence
                if str(item.kind) == "source" and (item.source_id or item.locator)
            ]
            if found:
                return list(dict.fromkeys(found))
        return []

    def tier_of(self, path: str) -> str:
        """One note's current tier, read from the note itself; empty when it is not a note."""
        rules = self._rules
        if rules is None:
            return ""
        target = dict(self.note_entries()).get(path)
        if target is None:
            return ""
        tier = str(self._reader()(path, target)["tier"])
        return tier if tier in rules.ranks else ""

    def _entries_of(self, paths: Sequence[str]) -> dict[str, Path]:
        """The notes among *paths* that note_entries would list, looked up one by one.

        A search shows a handful of results; walking the whole layer for them cost far more
        than the search itself. The same rules hold: inside the layer, a matching name, no
        hidden part, a regular file (or a link to one), no linked folder on the way.
        """
        layout = vault_layout(self._context)
        rules = self._rules
        if layout is None or rules is None:
            return {}
        try:
            folder = layout.layer_path(rules.layer)
        except RECORD_ERRORS:
            return {}
        if not folder.is_dir():
            return {}
        prefix = layout.layer_folder(rules.layer) + "/"
        found: dict[str, Path] = {}
        for path in paths:
            if not path.startswith(prefix):
                continue
            parts = path[len(prefix) :].split("/")
            if any(not part or part.startswith(".") for part in parts):
                continue
            if not fnmatch(parts[-1], rules.note_glob):
                continue
            here = folder
            for part in parts[:-1]:
                here = here / part
                if here.is_symlink() or not here.is_dir():
                    break
            else:
                target = here / parts[-1]
                if target.is_file():
                    found[path] = target
        return found

    def tiers_of(self, paths: Sequence[str]) -> dict[str, str]:
        """Tiers for many notes at once: one walk of the layer and one read of the attestations."""
        rules = self._rules
        if rules is None:
            return {}
        entries = (
            self._entries_of(paths)
            if len(paths) <= DIRECT_LOOKUP_PATHS
            else dict(self.note_entries())
        )
        read = self._reader()
        found: dict[str, str] = {}
        for path in paths:
            target = entries.get(path)
            tier = str(read(path, target)["tier"]) if target is not None else ""
            found[path] = tier if tier in rules.ranks else ""
        return found

    def tier_ranks(self) -> Mapping[str, int]:
        """The tier ladder the pinned trust contract names; empty when it cannot be read."""
        rules = self._rules
        return dict(rules.ranks) if rules is not None else {}

    def _rebuild_views(self) -> None:
        """Ask the projections layer to catch up; trust never writes a derived view itself."""
        projections = module_instance(self._context, "projections")
        if projections is None:
            return
        projections.rebuild()

    def notes_citing(self, source_ids: Sequence[str]) -> dict[str, tuple[str, ...]]:
        """Which knowledge notes cite which of these source ids, through the durable chain.

        A note's sources are read the same way the report reads them: the receipt that wrote
        the note, the decision behind that receipt, the case that decision answered, and the
        source evidence that case carried. Nothing is inferred from prose or paths.
        """
        wanted = {str(item) for item in source_ids if str(item)}
        if not wanted:
            return {}
        receipts = self._receipts()
        found: dict[str, tuple[str, ...]] = {}
        for relative, _path in self.note_entries():
            cited = sorted({str(item) for item in self._sources_for(relative, receipts)} & wanted)
            if cited:
                found[relative] = tuple(cited)
        return found

    def report(self) -> TrustReport:
        """Read every note's tier from the note itself; write nothing."""
        rules = self._rules
        if rules is None:
            return TrustReport(
                "refused",
                ("CONTRACT_MISSING",),
                data={"reason": "the trust contract is unreadable"},
            )
        entries = self.note_entries()
        if not entries:
            return TrustReport("empty", ("TRUST_NOTES_EMPTY",), data={"notes": []})
        attestations = self.attestations()
        receipts = self._receipts()
        edges = tr.move_edges(receipts)
        codes: list[str] = []
        notes: list[dict[str, Any]] = []
        stale: list[str] = []
        read = self._reader()
        for relative, path in entries:
            state = read(relative, path)
            provenance = self._provenance(relative, state, receipts, attestations, edges)
            notes.append(
                {
                    "path": relative,
                    "tier": state["tier"],
                    "state": state["state"],
                    "block": dict(state["block"]),
                    "provenance": provenance,
                }
            )
            if state["problem"] == tr.INVALID_BLOCK:
                _add(codes, "TRUST_FRONT_MATTER_INVALID")
                _add(codes, "TRUST_TIER_UNKNOWN")
            elif state["state"] == "stale":
                _add(codes, "TRUST_TIER_STALE")
                stale.append(relative)
            elif state["state"] == "defaulted":
                _add(codes, "TRUST_TIER_DEFAULTED")
            elif state["state"] == "current":
                _add(codes, "TRUST_TIER_CURRENT")
            if not provenance["sources"] or provenance["origin"] == tr.UNKNOWN:
                _add(codes, "TRUST_PROVENANCE_INCOMPLETE")
        _add(codes, "TRUST_REPORTED")
        return TrustReport(
            "reported",
            tuple(codes),
            notes=tuple(notes),
            data={
                "notes": notes,
                "stale": stale,
                "tiers": _tier_counts(notes),
                "attestations": len(attestations),
            },
        )

    def attest(
        self,
        paths: Sequence[str],
        *,
        tier: str = "gold",
        actor: str = DEFAULT_ACTOR,
        actor_kind: str = "human",
    ) -> AttestPlan:
        """Preview one attestation: the exact notes and body hashes it would bind."""
        rules = self._rules
        if rules is None:
            return AttestPlan("refused", ("CONTRACT_MISSING",), data={})
        if tier not in rules.ranks:
            return AttestPlan(
                "refused",
                ("TRUST_ATTESTATION_INVALID",),
                data={"tier": tier, "tiers": list(rules.order)},
            )
        if not paths:
            return AttestPlan("nothing", ("TRUST_ATTESTATION_EMPTY",), data={"tier": tier})
        if not tr.grant_allowed(tier, actor_kind, rules):
            return AttestPlan(
                "refused",
                ("TRUST_CEILING_REACHED",),
                data={"tier": tier, "actor_kind": actor_kind, "ceiling": rules.ceiling},
            )
        if tier == "gold" and not actor:
            return AttestPlan("refused", ("TRUST_HUMAN_REQUIRED",), data={"tier": tier})
        known = dict(self.note_entries())
        missing = [item for item in paths if item not in known]
        if missing:
            return AttestPlan("refused", ("TRUST_NOTE_UNKNOWN",), data={"missing": missing})
        if len(paths) > rules.max_notes:
            return AttestPlan(
                "refused",
                ("TRUST_ATTESTATION_INVALID",),
                data={"notes": len(paths), "limit": rules.max_notes},
            )
        notes: list[dict[str, Any]] = []
        read = self._reader()
        for relative in paths:
            state = read(relative, known[relative])
            if state["problem"] == tr.INVALID_BLOCK:
                return AttestPlan(
                    "refused", ("TRUST_FRONT_MATTER_INVALID",), data={"path": relative}
                )
            notes.append({"path": relative, "body_hash": str(state["body_hash"])})
        plan_id = tr.plan_id_for(tier, notes)
        self._save_plan(plan_id, tier, actor, actor_kind, notes)
        return AttestPlan(
            "previewed",
            ("TRUST_ATTESTATION_PREVIEWED",),
            plan_id=plan_id,
            tier=tier,
            notes=tuple(notes),
            data={
                "plan_id": plan_id,
                "tier": tier,
                "notes": notes,
                "actor": actor or tr.UNKNOWN,
                "actor_kind": actor_kind,
            },
        )

    def _save_plan(
        self,
        plan_id: str,
        tier: str,
        actor: str,
        actor_kind: str,
        notes: Sequence[Mapping[str, Any]],
    ) -> None:
        """Record the preview where apply can find it: disposable, never authority."""
        folder = self.plan_folder()
        if folder is None:
            return
        folder.mkdir(parents=True, exist_ok=True)
        payload = {
            "plan_id": plan_id,
            "tier": tier,
            "actor": actor,
            "actor_kind": actor_kind,
            "notes": [dict(item) for item in notes],
        }
        atomic_write_text(
            id_path(folder, plan_id),
            json.dumps(payload, indent=2, sort_keys=True) + chr(10),
        )

    def _load_plan(self, plan_id: str) -> Mapping[str, Any] | None:
        folder = self.plan_folder()
        if folder is None:
            return None
        path = id_path(folder, plan_id)
        if not path.is_file():
            return None

        try:
            payload = json_loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return payload if isinstance(payload, dict) else None

    def rebind_operation(
        self, path: str, tier: str = ""
    ) -> tuple[dict[str, Any] | None, tuple[str, ...]]:
        """One revise_note operation re-binding a note's tier block to its live bytes.

        Used when a human decides a trust drift case: the tier the note carried is
        re-bound to the bytes as they stand now, or to the tier the decision names.
        """
        rules = self._rules
        if rules is None:
            return None, ("CONTRACT_MISSING",)
        known = dict(self.note_entries())
        if not path or path not in known:
            return None, ("TRUST_NOTES_EMPTY",)
        target = known[path]
        state = self._reader()(path, target)
        carried = str(state.get("tier", ""))
        wanted = (
            tier
            if tier in rules.ranks
            else (carried if carried in rules.ranks else tr.DEFAULT_TIER)
        )
        if wanted not in rules.ranks:
            return None, ("TRUST_FRONT_MATTER_INVALID",)
        if wanted == tr.GOLD and state.get("state") != "current":
            # Gold is granted by a human attestation, never by re-binding changed bytes.
            wanted = "silver" if "silver" in rules.ranks else tr.DEFAULT_TIER
        body = target.read_text(encoding="utf-8")
        _, body_text, problem = tr.split_block(body, rules)
        if problem:
            return None, ("TRUST_FRONT_MATTER_INVALID",)
        carried_block = dict(state.get("block") or {})
        fields = {
            "tier": wanted,
            "attestation": str(carried_block.get("attestation", "")),
            "bound_hash": str(state.get("body_hash", "")),
            "origin": str(carried_block.get("origin", "")) or tr.UNKNOWN,
        }
        return (
            {
                "action": "revise_note",
                "target": path,
                "base_hash": hash_of(target.read_bytes()),
                "body": tr.compose(fields, body_text, rules),
            },
            (),
        )

    def apply_attestation(
        self,
        plan_id: str,
        *,
        tier: str = "gold",
        actor: str = DEFAULT_ACTOR,
        actor_kind: str = "human",
    ) -> AttestResult:
        """Bind exactly the previewed notes, through the transaction spine, and record it."""
        rules = self._rules
        if rules is None:
            return AttestResult("refused", ("CONTRACT_MISSING",), data={})
        plan = self._load_plan(plan_id)
        if plan is None:
            return AttestResult(
                "refused",
                ("TRUST_ATTESTATION_INVALID",),
                data={"plan_id": plan_id, "reason": "no preview carries this plan id"},
            )
        planned_tier = str(plan.get("tier", ""))
        if planned_tier != tier:
            return AttestResult(
                "refused",
                ("TRUST_ATTESTATION_INVALID",),
                data={"plan_id": plan_id, "tier": tier, "previewed": planned_tier},
            )
        grantor_kind = actor_kind
        grantor = actor
        if grantor_kind != str(plan.get("actor_kind", "")) or grantor != str(plan.get("actor", "")):
            return AttestResult(
                "refused",
                ("TRUST_ATTESTATION_INVALID",),
                data={
                    "plan_id": plan_id,
                    "reason": "the actor applying must be the actor who previewed",
                },
            )
        if not tr.grant_allowed(planned_tier, grantor_kind, rules):
            return AttestResult(
                "refused",
                ("TRUST_CEILING_REACHED",),
                data={"tier": planned_tier, "actor_kind": grantor_kind, "ceiling": rules.ceiling},
            )
        if planned_tier == "gold" and not grantor:
            return AttestResult("refused", ("TRUST_HUMAN_REQUIRED",), data={"tier": planned_tier})
        notes = [dict(item) for item in plan.get("notes", [])]
        if not notes:
            return AttestResult("nothing", ("TRUST_ATTESTATION_EMPTY",), data={"plan_id": plan_id})
        if tr.plan_id_for(planned_tier, notes) != plan_id:
            return AttestResult(
                "refused",
                ("TRUST_ATTESTATION_INVALID",),
                data={"plan_id": plan_id, "reason": "the preview does not match its plan id"},
            )
        known = dict(self.note_entries())
        read = self._reader()
        granted = [
            record
            for record in self.attestations()
            if str(record.get("plan_id", "")) == plan_id
            and str(record.get("tier", "")) == planned_tier
        ]
        sequence = len(granted)
        for record in granted:
            if all(
                str(item["path"]) in known
                and _holds(read(str(item["path"]), known[str(item["path"])]), planned_tier)
                for item in notes
            ):
                return AttestResult(
                    "nothing",
                    ("TRUST_TIER_UNCHANGED",),
                    attestation_id=str(record.get("attestation_id", "")),
                    receipts=tuple(str(item) for item in record.get("receipts", [])),
                    notes=tuple(notes),
                    data={
                        "plan_id": plan_id,
                        "attestation_id": str(record.get("attestation_id", "")),
                        "tier": planned_tier,
                    },
                )
        moved = [
            str(item["path"])
            for item in notes
            if str(item["path"]) not in known
            or read(str(item["path"]), known[str(item["path"])])["body_hash"]
            != str(item["body_hash"])
        ]
        if moved:
            return AttestResult(
                "stale", ("TRUST_ATTESTATION_STALE",), data={"plan_id": plan_id, "moved": moved}
            )
        txn = module_instance(self._context, "txn")
        if txn is None:
            return AttestResult("refused", ("TRUST_RECEIPT_MISSING",), data={"plan_id": plan_id})
        batch = max(1, int(txn.max_operations()))
        written: list[dict[str, Any]] = []
        receipts: list[str] = []
        for index in range(0, len(notes), batch):
            chunk = notes[index : index + batch]
            operations: list[dict[str, Any]] = []
            for item in chunk:
                relative = str(item["path"])
                path = known[relative]
                state = read(relative, path)
                fields = {
                    "tier": planned_tier,
                    "attestation": tr.attestation_id_for(plan_id, planned_tier, sequence),
                    "bound_hash": str(item["body_hash"]),
                    "origin": str(dict(state["block"]).get("origin", "")) or tr.UNKNOWN,
                }
                body = str(path.read_text(encoding="utf-8"))
                _, body_text, problem = tr.split_block(body, rules)
                if problem:
                    return AttestResult(
                        "refused", ("TRUST_FRONT_MATTER_INVALID",), data={"path": relative}
                    )
                operations.append(
                    {
                        "action": "revise_note",
                        "target": relative,
                        "base_hash": hash_of(path.read_bytes()),
                        "body": tr.compose(fields, body_text, rules),
                    }
                )
            before_hashes = {
                str(item["path"]): hash_of(known[str(item["path"])].read_bytes()) for item in chunk
            }
            result = txn.apply_operations(
                operations,
                subject=tr.batch_subject(plan_id, index // batch, sequence),
                trust_block=True,
                mode=MODE_REVIEWED,
                actor=grantor or DEFAULT_ACTOR,
            )
            if result.kind not in ("applied", "replay"):
                codes = tuple(result.codes) or ("TRUST_RECEIPT_MISSING",)
                kind = "stale" if result.kind == "stale" else "refused"
                return AttestResult(kind, codes, data={"plan_id": plan_id, "txn": result.kind})
            if result.receipt is None:
                return AttestResult(
                    "refused", ("TRUST_RECEIPT_MISSING",), data={"plan_id": plan_id}
                )
            receipts.append(str(result.receipt.receipt_id))
            for item in chunk:
                relative = str(item["path"])
                written.append(
                    {
                        "path": relative,
                        "body_hash": str(item["body_hash"]),
                        "before_hash": before_hashes[relative],
                        "after_hash": hash_of(known[relative].read_bytes()),
                    }
                )
        attestation_id = tr.attestation_id_for(plan_id, planned_tier, sequence)
        folder = self.attestation_folder()
        if folder is None:
            return AttestResult("refused", ("CONTRACT_MISSING",), data={"plan_id": plan_id})
        record = tr.new_attestation(
            attestation_id=attestation_id,
            plan_id=plan_id,
            tier=planned_tier,
            actor=grantor or tr.UNKNOWN,
            actor_kind=grantor_kind,
            notes=_bind_hashes(written),
            receipts=receipts,
            stamps=_stamps(),
        )
        try:
            tr.save_attestation(folder, record, self._schema)
        except RECORD_ERRORS as error:
            return AttestResult(
                "refused", ("TRUST_ATTESTATION_INVALID",), data={"reason": str(error)}
            )
        self._rebuild_views()
        return AttestResult(
            "recorded",
            ("TRUST_ATTESTATION_RECORDED",),
            attestation_id=attestation_id,
            receipts=tuple(receipts),
            notes=tuple(_bind_hashes(written)),
            data={
                "plan_id": plan_id,
                "attestation_id": attestation_id,
                "tier": planned_tier,
                "receipts": receipts,
                "notes": _bind_hashes(written),
            },
        )

    def mirror_official(
        self,
        notes: Sequence[Mapping[str, str]],
        *,
        plan_id: str,
        actor: str = DEFAULT_ACTOR,
        actor_kind: str = "",
        grant: bool = False,
    ) -> AttestResult:
        """Write official documentation into the knowledge layer (see ``_mirror_chunk``).

        A large corpus is written in attestations of at most the contract's note limit, one
        record each, all under the same plan id; the first refusal stops the rest and is
        returned, and what was already written stays valid and is skipped on the next try.
        """
        rules = self._rules
        size = rules.max_notes if rules is not None and rules.max_notes > 0 else len(notes) or 1
        if len(notes) <= size:
            return self._mirror_chunk(
                notes, plan_id=plan_id, actor=actor, actor_kind=actor_kind, grant=grant
            )
        results = [
            self._mirror_chunk(
                notes[start : start + size],
                plan_id=plan_id,
                actor=actor,
                actor_kind=actor_kind,
                grant=grant,
            )
            for start in range(0, len(notes), size)
        ]
        refused = next((item for item in results if item.kind == "refused"), None)
        if refused is not None:
            return refused
        done = [item for item in results if item.kind in {"recorded", "mirrored"}]
        if not done:
            return results[0]
        return AttestResult(
            done[-1].kind,
            done[-1].codes,
            attestation_id=done[-1].attestation_id,
            receipts=tuple(rid for item in done for rid in item.receipts),
            notes=tuple(note for item in done for note in item.notes),
            data={
                "plan_id": plan_id,
                "attestations": [item.attestation_id for item in done if item.attestation_id],
            },
        )

    def _mirror_chunk(
        self,
        notes: Sequence[Mapping[str, str]],
        *,
        plan_id: str,
        actor: str = DEFAULT_ACTOR,
        actor_kind: str = "",
        grant: bool = False,
    ) -> AttestResult:
        """Write official documentation into the knowledge layer, as Gold when a human grants it.

        ``notes`` are ``{"path", "text"}`` pairs: the wiki target and the captured text.
        With ``grant`` (a named human, explicitly) every note is written as Gold bound to its
        bytes and one durable attestation record names them all. Without it only notes that are
        already official are brought up to the new text, keeping the old block, so they read as
        stale until a human grants them again.
        """
        rules = self._rules
        txn = module_instance(self._context, "txn")
        if rules is None:
            return AttestResult("refused", ("CONTRACT_MISSING",), data={})
        if txn is None:
            return AttestResult("refused", ("TRUST_RECEIPT_MISSING",), data={"plan_id": plan_id})
        if grant and (not actor or not tr.grant_allowed(tr.GOLD, actor_kind, rules)):
            return AttestResult("refused", ("TRUST_HUMAN_REQUIRED",), data={"plan_id": plan_id})
        known = dict(self.note_entries())
        read = self._reader()
        sequence = 0
        attestation_id = ""
        if grant:
            sequence = sum(
                1 for record in self.attestations() if str(record.get("plan_id", "")) == plan_id
            )
            attestation_id = tr.attestation_id_for(plan_id, tr.GOLD, sequence)
        operations: list[dict[str, Any]] = []
        written: list[dict[str, Any]] = []
        for item in notes:
            relative = str(item["path"])
            text = str(item["text"])
            body_hash = tr.body_hash(text)
            path = known.get(relative)
            state = read(relative, path) if path is not None else None
            if state is not None and state["problem"]:
                continue
            if grant:
                if state is not None and _holds(state, tr.GOLD) and state["body_hash"] == body_hash:
                    continue
                fields = {
                    "tier": tr.GOLD,
                    "attestation": attestation_id,
                    "bound_hash": body_hash,
                    "origin": "external",
                }
            else:
                block = dict(state["block"]) if state is not None else {}
                official = block.get("origin") == "external" and block.get("tier") == tr.GOLD
                if not official or state is None or state["body_hash"] == body_hash:
                    continue
                fields = {key: str(block.get(key, "")) for key in rules.fields}
            operation: dict[str, Any] = {
                "action": "revise_note" if path is not None else "create_note",
                "target": relative,
                "body": tr.compose(fields, text, rules),
            }
            before = hash_of(b"")
            if path is not None:
                before = hash_of(path.read_bytes())
                operation["base_hash"] = before
            operations.append(operation)
            written.append({"path": relative, "body_hash": body_hash, "before_hash": before})
        if not operations:
            return AttestResult("nothing", ("TRUST_TIER_UNCHANGED",), data={"plan_id": plan_id})
        layout = vault_layout(self._context)
        batch = max(1, int(txn.max_operations()))
        receipts: list[str] = []
        suffix = "s" + str(sequence) if sequence else ""
        for index in range(0, len(operations), batch):
            result = txn.apply_operations(
                operations[index : index + batch],
                subject=("official:" if grant else "mirror:")
                + plan_id[:24]
                + suffix
                + "_"
                + str(index // batch),
                mode=MODE_REVIEWED,
                actor=actor or DEFAULT_ACTOR,
                trust_block=True,
            )
            if result.kind not in ("applied", "replay") or result.receipt is None:
                codes = tuple(result.codes) or ("TRUST_RECEIPT_MISSING",)
                return AttestResult("refused", codes, data={"plan_id": plan_id, "txn": result.kind})
            receipts.append(str(result.receipt.receipt_id))
        if not grant or layout is None:
            self._rebuild_views()
            return AttestResult(
                "mirrored",
                ("TRUST_TIER_STALE",),
                receipts=tuple(receipts),
                data={"plan_id": plan_id, "receipts": receipts},
            )
        for entry in written:
            entry["after_hash"] = hash_of((layout.root / str(entry["path"])).read_bytes())
        folder = self.attestation_folder()
        if folder is None:
            return AttestResult("refused", ("CONTRACT_MISSING",), data={"plan_id": plan_id})
        record = tr.new_attestation(
            attestation_id=attestation_id,
            plan_id=plan_id,
            tier=tr.GOLD,
            actor=actor,
            actor_kind=actor_kind,
            notes=_bind_hashes(written),
            receipts=receipts,
            stamps=_stamps(),
        )
        try:
            tr.save_attestation(folder, record, self._schema)
        except RECORD_ERRORS as error:
            return AttestResult(
                "refused", ("TRUST_ATTESTATION_INVALID",), data={"reason": str(error)}
            )
        self._rebuild_views()
        return AttestResult(
            "recorded",
            ("TRUST_ATTESTATION_RECORDED",),
            attestation_id=attestation_id,
            receipts=tuple(receipts),
            notes=tuple(_bind_hashes(written)),
            data={"plan_id": plan_id, "attestation_id": attestation_id, "receipts": receipts},
        )

    def change(
        self,
        path: str,
        tier: str,
        *,
        actor: str = DEFAULT_ACTOR,
        actor_kind: str = "human",
    ) -> ChangeResult:
        """Move one note's tier through the transaction spine, bound to its live bytes."""
        rules = self._rules
        if rules is None:
            return ChangeResult("refused", ("CONTRACT_MISSING",), data={})
        known = dict(self.note_entries())
        if path not in known:
            return ChangeResult("refused", ("TRUST_NOTE_UNKNOWN",), data={"path": path})
        if tier not in rules.ranks:
            return ChangeResult(
                "refused", ("TRUST_ATTESTATION_INVALID",), data={"tier": tier, "path": path}
            )
        target = known[path]
        state = self._reader()(path, target)
        if state["problem"] == tr.INVALID_BLOCK:
            return ChangeResult("refused", ("TRUST_FRONT_MATTER_INVALID",), data={"path": path})
        if not tr.grant_allowed(tier, actor_kind, rules):
            return ChangeResult(
                "refused",
                ("TRUST_CEILING_REACHED",),
                data={
                    "path": path,
                    "tier": tier,
                    "actor_kind": actor_kind,
                    "ceiling": rules.ceiling,
                },
            )
        if tier == "gold" and not actor:
            return ChangeResult("refused", ("TRUST_HUMAN_REQUIRED",), data={"path": path})
        block = dict(state["block"])
        if _holds(state, tier):
            return ChangeResult(
                "nothing", ("TRUST_TIER_UNCHANGED",), data={"path": path, "tier": tier}
            )
        if tier == tr.GOLD:
            return ChangeResult(
                "refused",
                ("TRUST_ATTESTATION_INVALID",),
                data={"path": path, "reason": "Gold is granted only by `trust attest`"},
            )
        fields = {
            "tier": tier,
            "attestation": str(block.get("attestation", "")),
            "bound_hash": str(state["body_hash"]),
            "origin": str(block.get("origin", "")) or tr.UNKNOWN,
        }
        _, body_text, problem = tr.split_block(target.read_text(encoding="utf-8"), rules)
        if problem:
            return ChangeResult("refused", ("TRUST_FRONT_MATTER_INVALID",), data={"path": path})
        txn = module_instance(self._context, "txn")
        if txn is None:
            return ChangeResult("refused", ("TRUST_RECEIPT_MISSING",), data={"path": path})
        before = hash_of(target.read_bytes())
        sequence = sum(
            1
            for receipt in self._receipts()
            if any(str(operation.target) == path for operation in receipt.operations)
        )
        result = txn.apply_operations(
            [
                {
                    "action": "revise_note",
                    "target": path,
                    "base_hash": before,
                    "body": tr.compose(fields, body_text, rules),
                }
            ],
            subject=tr.change_subject(path, tier, str(state["body_hash"]), sequence),
            mode=MODE_REVIEWED,
            actor=actor or DEFAULT_ACTOR,
            trust_block=True,
        )
        if result.kind not in ("applied", "replay"):
            kind = "stale" if result.kind == "stale" else "refused"
            return ChangeResult(
                kind,
                tuple(result.codes) or ("TRUST_RECEIPT_MISSING",),
                data={"path": path, "txn": result.kind},
            )
        if result.receipt is None:
            return ChangeResult("refused", ("TRUST_RECEIPT_MISSING",), data={"path": path})
        if result.kind == "replay" and hash_of(target.read_bytes()) == before:
            return ChangeResult(
                "nothing", ("TRUST_TIER_UNCHANGED",), data={"path": path, "tier": tier}
            )
        after = tr.read_note(target, rules)
        self._rebuild_views()
        return ChangeResult(
            "applied",
            ("TRUST_TIER_CURRENT",),
            data={
                "path": path,
                "tier": tier,
                "from": str(state["tier"]),
                "receipt_id": str(result.receipt.receipt_id),
                "before_hash": before,
                "after_hash": hash_of(target.read_bytes()),
                "bound_hash": str(dict(after["block"]).get("bound_hash", "")),
            },
        )

    def migrate_layout(self, *, apply: bool = False) -> ChangeResult:
        """Fold the tier block into the author's front matter on notes an earlier version wrote.

        Earlier versions put the block in a front matter of its own above the author's, which
        Obsidian shows as one odd property and the author's own properties as plain text. The
        rewrite moves only the ``assay:`` key; the bytes the tier is bound to do not change, so
        every tier, state and attestation reads exactly as before.
        """
        rules = self._rules
        if rules is None:
            return ChangeResult("refused", ("CONTRACT_MISSING",), data={})
        pending: list[tuple[str, Path, str]] = []
        for relative, path in self.note_entries():
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if not tr.is_legacy_layout(text, rules):
                continue
            block, rest, _ = tr.split_block(text, rules)
            pending.append((relative, path, tr.attach_block(block, rest, rules)))
        if not pending:
            return ChangeResult("nothing", ("TRUST_TIER_UNCHANGED",), data={"notes": 0})
        names = [relative for relative, _, _ in pending]
        if not apply:
            return ChangeResult(
                "previewed", ("TRUST_REPORTED",), data={"notes": len(names), "paths": names[:200]}
            )
        txn = module_instance(self._context, "txn")
        if txn is None:
            return ChangeResult("refused", ("TRUST_RECEIPT_MISSING",), data={})
        batch = max(1, int(txn.max_operations()))
        plan = hashlib.sha256(
            json.dumps([[name, hash_of(path.read_bytes())] for name, path, _ in pending]).encode(
                "utf-8"
            )
        ).hexdigest()
        for index in range(0, len(pending), batch):
            result = txn.apply_operations(
                [
                    {
                        "action": "revise_note",
                        "target": name,
                        "base_hash": hash_of(path.read_bytes()),
                        "body": body,
                    }
                    for name, path, body in pending[index : index + batch]
                ],
                subject="layout:" + plan[:24] + "_" + str(index // batch),
                mode=MODE_REVIEWED,
                actor=DEFAULT_ACTOR,
                trust_block=True,
            )
            if result.kind not in ("applied", "replay"):
                kind = "stale" if result.kind == "stale" else "refused"
                return ChangeResult(
                    kind,
                    tuple(result.codes) or ("TRUST_RECEIPT_MISSING",),
                    data={"txn": result.kind, "done": index},
                )
        self._rebuild_views()
        return ChangeResult("applied", ("TRUST_TIER_CURRENT",), data={"notes": len(names)})

    def check(self) -> DriftResult:
        """Re-open Review for every note whose tier no longer matches its bytes."""
        rules = self._rules
        if rules is None:
            return DriftResult("refused", ("CONTRACT_MISSING",), data={})
        folder = self.attestation_folder()
        if folder is not None:
            broken = tr.broken_attestations(folder, self._schema)
            if broken:
                return DriftResult(
                    "refused", ("TRUST_ATTESTATION_INVALID",), data={"broken": list(broken)}
                )
        entries = self.note_entries()
        if not entries:
            return DriftResult("empty", ("TRUST_NOTES_EMPTY",), data={})
        stale: list[tuple[str, Path, dict[str, Any]]] = []
        read = self._reader()
        for relative, path in entries:
            state = read(relative, path)
            if state["state"] == "stale":
                stale.append((relative, path, state))
        if not stale:
            return DriftResult(
                "clean",
                ("TRUST_TIER_CURRENT",),
                data={"notes": len(entries), "stale": []},
            )
        review = module_instance(self._context, "review")
        if review is None:
            return DriftResult(
                "refused", ("TRUST_CHANGE_QUEUED",), data={"reason": "no review module"}
            )
        layout = vault_layout(self._context)
        if layout is None:
            return DriftResult("refused", ("CONTRACT_MISSING",), data={})
        report = bundle_report(self._context)
        cases: list[str] = []
        for relative, path, state in stale:
            digest = hash_of(path.read_bytes())
            case = review.open(
                rules.case_type or "trust_change",
                relative,
                "TRUST_CHANGE_QUEUED",
                (
                    Evidence(
                        kind="note",
                        hash=digest,
                        locator=relative,
                        detail="the tier bound "
                        + str(state["body_hash"])[:12]
                        + " no longer matches these bytes",
                    ),
                ),
                CaseBase(
                    bundle_fingerprint=report.fingerprint if report else "",
                    operations=(OperationBase(target=relative, base_hash=digest),),
                ),
            )
            cases.append(str(case.case_id))
        return DriftResult(
            "drift",
            ("TRUST_CHANGE_QUEUED",),
            paths=tuple(relative for relative, _, _ in stale),
            cases=tuple(cases),
            data={"stale": [relative for relative, _, _ in stale], "cases": cases},
        )

    def diagnostics(self) -> tuple[DiagnosticCheck, ...]:
        """Report the trust posture honestly: what is trusted, and what no longer matches."""
        checks: list[DiagnosticCheck] = []
        rules = self._rules
        if rules is None:
            checks.append(
                DiagnosticCheck(
                    name="trust_contract",
                    message="the trust contract is unreadable, so no tier can be interpreted",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Restore contracts/trust.json and re-pin the bundle.",
                    module=self.name,
                )
            )
            return tuple(checks)
        checks.append(
            DiagnosticCheck(
                name="trust_contract",
                message="tiers " + ", ".join(rules.order) + "; a machine caps at " + rules.ceiling,
                severity=DiagnosticSeverity.INFO,
                hint="None.",
                module=self.name,
            )
        )
        report = self.report()
        if report.kind == "reported":
            stale = [str(item["path"]) for item in report.notes if str(item["state"]) == "stale"]
            unknown = [
                str(item["path"]) for item in report.notes if str(item["state"]) == "unknown"
            ]
            if stale:
                checks.append(
                    DiagnosticCheck(
                        name="trust_stale",
                        message=str(len(stale)) + " note(s) hold a tier their bytes no longer earn",
                        severity=DiagnosticSeverity.WARNING,
                        hint="Run kdx trust check to re-open Review for them.",
                        module=self.name,
                    )
                )
            if unknown:
                checks.append(
                    DiagnosticCheck(
                        name="trust_blocks",
                        message=str(len(unknown))
                        + " note(s) carry a trust block that cannot be read",
                        severity=DiagnosticSeverity.WARNING,
                        hint="Rewrite the block through kdx trust change.",
                        module=self.name,
                    )
                )
        folder = self.attestation_folder()
        if folder is not None:
            broken = tr.broken_attestations(folder, self._schema)
            if broken:
                checks.append(
                    DiagnosticCheck(
                        name="trust_attestations",
                        message="attestation records break their schema: " + ", ".join(broken[:4]),
                        severity=DiagnosticSeverity.ERROR,
                        hint="Report it: the trust ledger is a contract failure.",
                        module=self.name,
                    )
                )
        return tuple(checks)

    # ------------------------------------------------------------- console routes

    def ipc_routes(self) -> tuple[IpcRoute, ...]:
        """Read-only views for the console (spec 0045). Attesting stays a typed command."""
        return (
            IpcRoute(
                path="/api/v1/trust/summary",
                handler=self._route_summary,
                module=self.name,
                summary="notes per tier, attestations, stale tiers",
            ),
            IpcRoute(
                path="/api/v1/trust/notes",
                handler=self._route_notes,
                module=self.name,
                summary="notes with tier, state and origin: ?tier=&limit=",
            ),
        )

    def _route_summary(self, request: IpcRequest) -> Any:
        report = self.report()
        data = report.data
        tiers = data.get("tiers", {})
        summary = {tier: int(tiers.get(tier, 0)) for tier in ("gold", "silver", "bronze")}
        summary["attestations"] = int(data.get("attestations", 0))
        summary["stale"] = len(data.get("stale", ()))
        return 200, {"summary": summary, "verdict": report.kind}

    def _route_notes(self, request: IpcRequest) -> Any:
        wanted = str(request.argument("tier", ""))
        try:
            cap = min(max(int(request.argument("limit", 300)), 1), 500)
        except (TypeError, ValueError):
            cap = 300
        order = {"gold": 0, "silver": 1, "bronze": 2}
        every = self.report().data.get("notes", ())
        notes = [n for n in every if not wanted or n["tier"] == wanted]
        notes.sort(key=lambda n: (order.get(str(n["tier"]), 3), str(n["path"])))
        rows = [
            {
                "path": n["path"],
                "tier": n["tier"],
                "state": n["state"],
                "origin": n["provenance"]["origin"],
                "sources": len(n["provenance"]["sources"]),
            }
            for n in notes[:cap]
        ]
        return 200, {"total": len(notes), "notes": rows}

    def health(self) -> dict[str, Any]:
        report = self.report()
        return {
            "kind": report.kind,
            "notes": len(report.notes),
            "tiers": dict(report.data.get("tiers", {})),
            "stale": len([item for item in report.notes if str(item["state"]) == "stale"]),
            "attestations": int(report.data.get("attestations", 0)),
        }

    def register_cli(self, surface: CliSurface) -> None:
        """Publish kdx trust."""
        surface.add_command(
            CliCommand(
                name="trust",
                outcome_codes=OUTCOME_CODES,
                help="Trust tiers: report them, attest a corpus, change one, re-open drift.",
                module_name=self.name,
                subcommands=(
                    CliCommand(
                        name="report",
                        help="Report every knowledge note's tier and provenance.",
                        module_name=self.name,
                        handler=_trust_report_command,
                        args=_report_args(),
                    ),
                    CliCommand(
                        name="attest",
                        help="Preview an attestation, then bind exactly that plan id.",
                        module_name=self.name,
                        handler=_trust_attest_command,
                        args=_attest_args(),
                    ),
                    CliCommand(
                        name="change",
                        help="Raise or lower one note's tier through the transaction spine.",
                        module_name=self.name,
                        handler=_trust_change_command,
                        args=_change_args(),
                    ),
                    CliCommand(
                        name="migrate",
                        help="Fold the tier block of older notes into the note's own front matter.",
                        module_name=self.name,
                        handler=_trust_migrate_command,
                        args=_migrate_args(),
                    ),
                    CliCommand(
                        name="check",
                        help="Re-open Review for every note whose tier went stale.",
                        module_name=self.name,
                        handler=_trust_check_command,
                        args=_check_args(),
                    ),
                ),
            )
        )


def _holds(state: Mapping[str, Any], tier: str) -> bool:
    """Whether a note reads as exactly this tier, bound to its live bytes."""
    return str(state.get("tier", "")) == tier and str(state.get("state", "")) == "current"


def _add(codes: list[str], code: str) -> None:
    if code not in codes:
        codes.append(code)


def _tier_counts(notes: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in notes:
        tier = str(item["tier"])
        counts[tier] = counts.get(tier, 0) + 1
    return counts


def _bind_hashes(written: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "path": str(item["path"]),
            "body_hash": str(item["body_hash"]),
            "before_hash": str(item["before_hash"]),
            "after_hash": str(item["after_hash"]),
        }
        for item in written
    ]


def _stamps() -> dict[str, str]:
    """Every durable record carries the kit, schema, protocol, and policy versions."""
    from assay_wiki.version import stamps

    return dict(stamps())


MODULE = TrustModule()
