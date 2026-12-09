"""importer: an existing corpus arrives as captured material, reconciled by identity.

Nothing in the user's folder is moved or rewritten. A preview classifies every candidate
against the durable source records and returns a plan id; the apply copies bytes into the
capture layer, registers identity, and records the import durably. What the kit cannot decide
— a collision, a corpus beyond the published bound — becomes an ordinary Review case.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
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
from assay_wiki.domain import importer as imp
from assay_wiki.domain.actors import acting_user
from assay_wiki.domain.cases import CaseBase, Evidence, OperationBase
from assay_wiki.domain.fsio import atomic_write_bytes
from assay_wiki.domain.reasons import Outcome
from assay_wiki.domain.services import (
    bundle_report,
    contract_dir_of,
    module_instance,
    reason_registry,
    vault_layout,
)
from assay_wiki.errors import RECORD_ERRORS, SourceViolation
from assay_wiki.presentation import detail_or_plain, emit

DEFAULT_ACTOR: str = ""
DEFAULT_COLLECTION: str = ""

EMITTED_CODES: tuple[str, ...] = imp.EMITTED_CODES

PREVIEW_CODES: Mapping[str, int] = {
    "previewed": 0,
    "empty": 10,
    "held": int(ExitBand.QUEUED),
    "refused": int(ExitBand.VALIDATION_FAILED),
}
APPLY_CODES: Mapping[str, int] = {
    "applied": 0,
    "nothing": 10,
    "held": int(ExitBand.QUEUED),
    "refused": int(ExitBand.VALIDATION_FAILED),
    "stale": int(ExitBand.STALE),
}
LIST_CODES: Mapping[str, int] = {
    "listed": 0,
    "empty": 10,
}


@dataclass(frozen=True, slots=True)
class ImportPlan:
    """A zero-write preview of one import, bound to the hashes it saw."""

    kind: str
    codes: tuple[str, ...]
    plan_id: str = ""
    collection: str = ""
    candidates: tuple[Mapping[str, Any], ...] = ()
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ImportResult:
    """One applied import: the sources it registered and the record that proves it."""

    kind: str
    codes: tuple[str, ...]
    import_id: str = ""
    plan_id: str = ""
    sources: tuple[str, ...] = ()
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ImportList:
    """The durable import ledger."""

    kind: str
    codes: tuple[str, ...]
    records: tuple[Mapping[str, Any], ...] = ()
    data: dict[str, Any] = field(default_factory=dict)


def _readable_text(path: Path) -> bool:
    """Whether one candidate file can be read as UTF-8 text: unreadable bytes never
    reach the capture layer, and a refused import writes nothing at all."""
    try:
        path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    return True


def _importer(request: CliRequest) -> Any:
    """Return the importer module through the registry, or None."""
    return module_instance(request.context, "importer")


def _outcome(
    request: CliRequest, verdict: str, band: int, codes: Sequence[str], data: Mapping[str, Any]
) -> int:
    """Render one import outcome in the shared envelope."""
    registry = reason_registry(request.context)
    details = tuple(detail_or_plain(registry, code) for code in codes)
    return emit(
        Outcome(verdict=verdict, band=band, details=details, data=dict(data)),
        as_json=bool(request.flag("as_json")),
    )


def _missing(request: CliRequest) -> int:
    """Answer when the module is not loaded."""
    return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})


def _import_preview_command(request: CliRequest) -> int:
    """Classify a corpus without writing a byte."""
    module = _importer(request)
    if module is None:
        return _missing(request)
    plan = module.preview(
        str(request.option("source", "")),
        collection=str(request.option("collection", DEFAULT_COLLECTION)),
    )
    return _outcome(request, plan.kind, PREVIEW_CODES[plan.kind], plan.codes, plan.data)


def _import_apply_command(request: CliRequest) -> int:
    """Capture exactly the corpus a preview named."""
    module = _importer(request)
    if module is None:
        return _missing(request)
    result = module.apply(
        str(request.option("plan_id", "")),
        actor=acting_user(request, DEFAULT_ACTOR),
    )
    return _outcome(request, result.kind, APPLY_CODES[result.kind], result.codes, result.data)


def _import_list_command(request: CliRequest) -> int:
    """Read the durable import ledger."""
    module = _importer(request)
    if module is None:
        return _missing(request)
    listing = module.listed()
    return _outcome(request, listing.kind, LIST_CODES[listing.kind], listing.codes, listing.data)


def _preview_args() -> tuple[CliArgument, ...]:
    """The arguments of kdx import preview."""
    return (
        CliArgument(
            flags=("--from",),
            dest="source",
            metavar="PATH",
            help="The folder to import; it is never written to.",
            required=True,
        ),
        CliArgument(
            flags=("--collection",),
            dest="collection",
            metavar="NAME",
            help="The collection this corpus belongs to; names where its captures live.",
        ),
        CliArgument(flags=("--json",), dest="as_json", action="store_true", help="Machine form."),
    )


def _apply_args() -> tuple[CliArgument, ...]:
    """The arguments of kdx import apply."""
    return (
        CliArgument(
            ("plan_id",),
            dest="plan_id",
            metavar="PLAN_ID",
            help="The exact plan id from a preview.",
            nargs="?",
            default="",
        ),
        CliArgument(
            flags=("--actor",),
            dest="actor",
            metavar="NAME",
            help="Who asked for the import; recorded, never inferred.",
        ),
        CliArgument(flags=("--json",), dest="as_json", action="store_true", help="Machine form."),
    )


def _list_args() -> tuple[CliArgument, ...]:
    """The arguments of kdx import list."""
    return (
        CliArgument(flags=("--json",), dest="as_json", action="store_true", help="Machine form."),
    )


class ImporterModule(Module):
    """Import an existing corpus as captured material, reconciled by identity."""

    name = "importer"
    description = (
        "Import an existing vault as captured "
        + "material: identity reconciliation, drift supersession, plan-id consent."
    )
    version = "0.2.1"

    def __init__(self) -> None:
        super().__init__()
        self._context: CoreContext | None = None
        self._rules: imp.ImportRules | None = None
        self._schema: Mapping[str, Any] | None = None

    def init(self, context: CoreContext) -> None:
        self._context = context
        self._rules = None
        self._schema = None
        contract_dir = contract_dir_of(context)
        if contract_dir is not None:
            self._rules = imp.import_rules(contract_dir)
            self._schema = load_schema(contract_dir, "schemas/" + imp.IMPORT_SCHEMA)

    def on_config_reload(self, context: CoreContext) -> None:
        self.init(context)

    def config_schema(self) -> ConfigSchema:
        """The import envelope is the pinned contract; configuration cannot widen it."""
        return ConfigSchema(module=self.name, fields=())

    def rules(self) -> imp.ImportRules | None:
        return self._rules

    def set_rules(self, rules: imp.ImportRules | None) -> None:
        """Replace the working rules: the only way to tighten them is the pinned contract."""
        self._rules = rules

    def schema(self) -> Mapping[str, Any] | None:
        return self._schema

    def _identity(self) -> Any:
        return module_instance(self._context, "identity")

    def _source_records(self) -> tuple[Any, ...]:
        identity = self._identity()
        if identity is None:
            return ()
        return tuple(identity.records())

    def preview(self, source: str, *, collection: str = DEFAULT_COLLECTION) -> ImportPlan:
        """Classify one corpus against the durable source records, writing nothing."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None:
            return ImportPlan("refused", ("CONTRACT_MISSING",), data={})
        named = collection or rules.default_collection
        if not rules.collection_pattern.fullmatch(named):
            return ImportPlan(
                "refused",
                ("IMPORT_RECORD_INVALID",),
                data={
                    "collection": named,
                    "reason": "the collection name breaks the contract pattern",
                },
            )
        folder = Path(source)
        if not source.strip():
            return ImportPlan(
                "refused", ("IMPORT_SOURCE_MISSING",), data={"source": source}
            )
        problem = self._source_problem(folder, layout)
        if problem:
            return ImportPlan("refused", (problem,), data={"source": source})
        candidates, ignored = imp.walk_candidates(folder, rules)
        candidates, oversized = self._split_oversized(candidates, rules)
        if oversized:
            ignored.extend({"path": item, "reason": "too large"} for item in oversized)
        if not candidates:
            return ImportPlan(
                "empty",
                ("IMPORT_SOURCE_EMPTY",),
                data={"source": source, "ignored": ignored},
            )
        classified = self._classify(candidates, rules, named, layout)
        codes = ["IMPORT_PREVIEWED"]
        if any(item["action"] == imp.ACTION_DUPLICATE for item in classified):
            codes.append("IMPORT_DUPLICATE_SKIPPED")
        if any(item["action"] == imp.ACTION_DRIFT for item in classified):
            codes.append("IMPORT_DRIFT_SUPERSEDES")
        if any(item["action"] == imp.ACTION_COLLISION for item in classified):
            codes.append("IMPORT_COLLISION_HELD")
        if ignored:
            codes.append("IMPORT_IGNORED")
        if oversized:
            codes.append("IMPORT_FILE_TOO_LARGE")
        unreadable = [
            str(item["path"])
            for item in classified
            if not _readable_text(folder / str(item["path"]))
        ]
        if unreadable:
            codes.append("IMPORT_FILE_UNREADABLE")
        plan_id = imp.plan_id_for(named, str(folder), classified)
        held = rules.max_files > 0 and len(classified) > rules.max_files
        if held:
            codes.append("IMPORT_SCOPE_EXCEEDED")
        imp.save_plan(
            layout.root,
            rules,
            {
                "plan_id": plan_id,
                "collection": named,
                "source_root": str(folder),
                "candidates": classified,
                "ignored": ignored,
            },
        )
        return ImportPlan(
            "held" if held else "previewed",
            tuple(dict.fromkeys(codes)),
            plan_id=plan_id,
            collection=named,
            candidates=tuple(classified),
            data={
                "plan_id": plan_id,
                "collection": named,
                "source": str(folder),
                "candidates": classified,
                "ignored": ignored,
                "unreadable": unreadable,
                "counts": _action_counts(classified),
            },
        )

    def _source_problem(self, folder: Path, layout: Any) -> str:
        """Say why a source path cannot be imported, in one code."""
        if not folder.exists():
            return "IMPORT_SOURCE_MISSING"
        if not folder.is_dir():
            return "IMPORT_SOURCE_NOT_FOLDER"
        try:
            resolved = folder.resolve()
        except OSError:
            return "IMPORT_SOURCE_MISSING"
        for layer in ("raw", "review", "wiki"):
            try:
                root = layout.layer_path(layer).resolve()
            except RECORD_ERRORS:
                continue
            if resolved == root or root in resolved.parents:
                return "IMPORT_SOURCE_IS_LAYER"
        return ""

    def _split_oversized(
        self, candidates: Sequence[Mapping[str, Any]], rules: imp.ImportRules
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """Hold back files one import may not read, and name them."""
        if rules.max_bytes <= 0:
            return [dict(item) for item in candidates], []
        kept: list[dict[str, Any]] = []
        skipped: list[str] = []
        for item in candidates:
            if int(item["size"]) > rules.max_bytes:
                skipped.append(str(item["path"]))
                continue
            kept.append(dict(item))
        return kept, skipped

    def _classify(
        self,
        candidates: Sequence[Mapping[str, Any]],
        rules: imp.ImportRules,
        collection: str,
        layout: Any,
    ) -> list[dict[str, Any]]:
        """Decide each candidate against the durable records: never by guessing."""
        records = self._source_records()
        by_locator: dict[str, Any] = {}
        for record in records:
            # A locator can carry a whole chain (A, B, A again): only the head counts.
            held = by_locator.get(str(record.locator))
            if held is None or not record.superseded_by or held.superseded_by:
                by_locator[str(record.locator)] = record
        bodies = {str(record.body_hash) for record in records}
        raw_root = layout.layer_path("raw")
        classified: list[dict[str, Any]] = []
        for item in candidates:
            relative = str(item["path"])
            locator = imp.target_locator(rules, collection, relative)
            record = dict(item)
            record["locator"] = locator
            at_locator = by_locator.get(locator)
            if at_locator is not None:
                if str(at_locator.file_hash) == str(item["file_hash"]):
                    record["action"] = imp.ACTION_DUPLICATE
                    record["source_id"] = str(at_locator.source_id)
                else:
                    record["action"] = imp.ACTION_DRIFT
                    record["supersedes"] = str(at_locator.source_id)
            else:
                target = raw_root / locator
                if target.is_file():
                    digest = hashlib.sha256(target.read_bytes()).hexdigest()
                    if digest != str(item["file_hash"]):
                        record["action"] = imp.ACTION_COLLISION
                    else:
                        record["action"] = imp.ACTION_DUPLICATE
                elif str(item["body_hash"]) in bodies:
                    record["action"] = imp.ACTION_DUPLICATE
                else:
                    record["action"] = imp.ACTION_NEW
                    bodies.add(str(item["body_hash"]))
            classified.append(record)
        return classified

    def apply(self, plan_id: str, *, actor: str = DEFAULT_ACTOR) -> ImportResult:
        """Capture exactly what a preview named, and record it durably."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None:
            return ImportResult("refused", ("CONTRACT_MISSING",), data={})
        if not plan_id:
            return ImportResult("refused", ("IMPORT_PLAN_REQUIRED",), data={})
        plan = imp.load_plan(layout.root, rules, plan_id)
        if plan is None:
            return ImportResult(
                "refused",
                ("IMPORT_PLAN_REQUIRED",),
                data={"plan_id": plan_id, "reason": "no preview carries this plan id"},
            )
        records = imp.load_imports(imp.import_folder_for(layout.root, rules), self._schema)
        done = imp.record_for_plan(records, plan_id)
        if done is not None:
            return ImportResult(
                "nothing",
                ("IMPORT_NOTHING_NEW",),
                import_id=str(done.get("import_id", "")),
                plan_id=plan_id,
                sources=tuple(str(item) for item in done.get("sources", [])),
                data={
                    "plan_id": plan_id,
                    "import_id": str(done.get("import_id", "")),
                    "sources": list(done.get("sources", [])),
                },
            )
        collection = str(plan.get("collection", ""))
        source_root = str(plan.get("source_root", ""))
        listed = [dict(item) for item in plan.get("candidates", [])]
        if imp.plan_id_for(collection, source_root, listed) != plan_id:
            return ImportResult(
                "refused",
                ("IMPORT_PLAN_REQUIRED",),
                data={"plan_id": plan_id, "reason": "the preview does not match its plan id"},
            )
        folder = Path(source_root)
        problem = self._source_problem(folder, layout)
        if problem:
            return ImportResult("refused", (problem,), data={"source": source_root})
        candidates, _ignored = imp.walk_candidates(folder, rules)
        candidates, _oversized = self._split_oversized(candidates, rules)
        classified = self._classify(candidates, rules, collection, layout)
        if _fingerprint_of(classified) != _fingerprint_of(
            [dict(item) for item in plan.get("candidates", [])]
        ):
            return ImportResult(
                "stale",
                ("IMPORT_PLAN_STALE",),
                plan_id=plan_id,
                data={"plan_id": plan_id, "now": _fingerprint_of(classified)[:12]},
            )
        if rules.max_files > 0 and len(classified) > rules.max_files:
            self._open_case(
                rules.scope_case,
                source_root,
                "IMPORT_SCOPE_EXCEEDED",
                plan_id,
                {"files": len(classified), "limit": rules.max_files},
            )
            return ImportResult(
                "held",
                ("IMPORT_SCOPE_EXCEEDED",),
                plan_id=plan_id,
                data={"files": len(classified), "limit": rules.max_files},
            )
        collisions = [item for item in classified if item["action"] == imp.ACTION_COLLISION]
        if collisions:
            for item in collisions:
                self._open_case(
                    rules.collision_case,
                    str(item["locator"]),
                    "IMPORT_COLLISION_HELD",
                    plan_id,
                    {"source": str(item["path"]), "file_hash": str(item["file_hash"])[:12]},
                )
            return ImportResult(
                "held",
                ("IMPORT_COLLISION_HELD",),
                plan_id=plan_id,
                data={"collisions": [str(item["locator"]) for item in collisions]},
            )
        writing = [item for item in classified if item["action"] in imp.WRITING_ACTIONS]
        unreadable = [
            str(item["path"])
            for item in writing
            if not _readable_text(folder / str(item["path"]))
        ]
        if unreadable:
            # Validate every byte before writing any: a refused import leaves the
            # capture layer exactly as it found it.
            return ImportResult(
                "refused",
                ("IMPORT_FILE_UNREADABLE",),
                plan_id=plan_id,
                data={"paths": unreadable, "written": 0},
            )
        if not writing:
            return ImportResult(
                "nothing",
                ("IMPORT_NOTHING_NEW",),
                plan_id=plan_id,
                data={"plan_id": plan_id, "duplicates": len(classified)},
            )
        identity = self._identity()
        if identity is None:
            return ImportResult("refused", ("IMPORT_RECORD_INVALID",), data={"plan_id": plan_id})
        raw_root = layout.layer_path("raw")
        written: list[dict[str, Any]] = []
        captured: list[str] = []
        codes = ["IMPORT_APPLIED"]
        for item in writing:
            relative = str(item["path"])
            locator = str(item["locator"])
            target = raw_root / locator
            target.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_bytes(target, (folder / relative).read_bytes())
            try:
                result = identity.capture(
                    target,
                    supersedes=(str(item["supersedes"]),) if item.get("supersedes") else (),
                    origin=rules.origin,
                    supersede_locator=bool(item.get("supersedes")),
                )
            except SourceViolation as error:
                return ImportResult(
                    "refused",
                    (str(error.code),),
                    plan_id=plan_id,
                    data={"path": relative, "reason": str(error)},
                )
            captured.append(str(result.identity.source_id))
            entry = {
                "path": relative,
                "locator": locator,
                "file_hash": str(item["file_hash"]),
                "body_hash": str(item["body_hash"]),
                "action": str(item["action"]),
            }
            if item.get("supersedes"):
                entry["supersedes"] = str(item["supersedes"])
                codes.append("IMPORT_DRIFT_SUPERSEDES")
            written.append(entry)
        record = imp.new_import(
            import_id=imp.import_id_for(plan_id),
            plan_id=plan_id,
            collection=collection,
            source_root=source_root,
            files=written,
            sources=captured,
            actor=actor or "unknown",
            stamps=_stamps(),
        )
        try:
            imp.save_import(imp.import_folder_for(layout.root, rules), record, self._schema)
        except RECORD_ERRORS as error:
            return ImportResult("refused", ("IMPORT_RECORD_INVALID",), data={"reason": str(error)})
        return ImportResult(
            "applied",
            tuple(dict.fromkeys(codes)),
            import_id=str(record["import_id"]),
            plan_id=plan_id,
            sources=tuple(captured),
            data={
                "plan_id": plan_id,
                "import_id": str(record["import_id"]),
                "collection": collection,
                "sources": captured,
                "files": written,
            },
        )

    def _open_case(
        self, kind: str, target: str, reason: str, plan_id: str, detail: Mapping[str, Any]
    ) -> None:
        """Turn what the kit will not decide into an ordinary Review case."""
        review = module_instance(self._context, "review")
        if review is None:
            return
        report = bundle_report(self._context)
        digest = hashlib.sha256((plan_id + target).encode("utf-8")).hexdigest()
        review.open(
            kind,
            target,
            reason,
            (
                Evidence(
                    kind="hash",
                    hash=digest,
                    locator=target,
                    detail="; ".join(f"{key}={value}" for key, value in detail.items()),
                ),
            ),
            CaseBase(
                bundle_fingerprint=report.fingerprint if report else "",
                operations=(OperationBase(target=target, base_hash=digest),),
            ),
        )

    def listed(self) -> ImportList:
        """Read the durable import ledger."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None:
            return ImportList("empty", ("CONTRACT_MISSING",), data={})
        records = imp.load_imports(imp.import_folder_for(layout.root, rules), self._schema)
        if not records:
            return ImportList("empty", ("IMPORT_SOURCE_EMPTY",), data={"imports": []})
        return ImportList(
            "listed",
            ("IMPORT_APPLIED",),
            records=records,
            data={
                "imports": [
                    {
                        "import_id": str(item.get("import_id", "")),
                        "plan_id": str(item.get("plan_id", "")),
                        "collection": str(item.get("collection", "")),
                        "files": len(list(item.get("files", []))),
                        "sources": len(list(item.get("sources", []))),
                    }
                    for item in records
                ]
            },
        )

    def records(self) -> tuple[Mapping[str, Any], ...]:
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None:
            return ()
        return imp.load_imports(imp.import_folder_for(layout.root, rules), self._schema)

    def diagnostics(self) -> tuple[DiagnosticCheck, ...]:
        """Report the import posture honestly."""
        checks: list[DiagnosticCheck] = []
        rules = self._rules
        if rules is None:
            checks.append(
                DiagnosticCheck(
                    name="import_contract",
                    message="the import contract is unreadable, so no corpus can be classified",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Restore contracts/import.json and re-pin the bundle.",
                    module=self.name,
                )
            )
            return tuple(checks)
        checks.append(
            DiagnosticCheck(
                name="import_contract",
                message=(
                    "notes "
                    + ", ".join(rules.note_extensions)
                    + "; one import takes at most "
                    + str(rules.max_files)
                    + " files"
                ),
                severity=DiagnosticSeverity.INFO,
                hint="None.",
                module=self.name,
            )
        )
        layout = vault_layout(self._context)
        if layout is not None:
            broken = imp.broken_imports(imp.import_folder_for(layout.root, rules), self._schema)
            if broken:
                checks.append(
                    DiagnosticCheck(
                        name="import_records",
                        message="import records break their schema: " + ", ".join(broken[:4]),
                        severity=DiagnosticSeverity.ERROR,
                        hint="Report it: the import ledger is a contract failure.",
                        module=self.name,
                    )
                )
        return tuple(checks)

    def health(self) -> dict[str, Any]:
        listing = self.listed()
        return {
            "kind": listing.kind,
            "imports": len(listing.data.get("imports", [])),
            "rules": bool(self._rules),
        }

    def register_cli(self, surface: CliSurface) -> None:
        """Publish kdx import."""
        surface.add_command(
            CliCommand(
                name="import",
                outcome_codes=OUTCOME_CODES,
                help="Import an existing corpus as captured material, reconciled by identity.",
                module_name=self.name,
                subcommands=(
                    CliCommand(
                        name="preview",
                        help="Classify a corpus and return the plan id that binds the apply.",
                        module_name=self.name,
                        handler=_import_preview_command,
                        args=_preview_args(),
                    ),
                    CliCommand(
                        name="apply",
                        help="Capture exactly the corpus a preview named.",
                        module_name=self.name,
                        handler=_import_apply_command,
                        args=_apply_args(),
                    ),
                    CliCommand(
                        name="list",
                        help="Read the durable import ledger.",
                        module_name=self.name,
                        handler=_import_list_command,
                        args=_list_args(),
                    ),
                ),
            )
        )


def _action_counts(candidates: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in candidates:
        action = str(item["action"])
        counts[action] = counts.get(action, 0) + 1
    return counts


def _fingerprint_of(candidates: Sequence[Mapping[str, Any]]) -> str:
    payload = [
        [
            str(item.get("path", "")),
            str(item.get("locator", "")),
            str(item.get("file_hash", "")),
            str(item.get("body_hash", "")),
            str(item.get("action", "")),
        ]
        for item in candidates
    ]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def _stamps() -> dict[str, str]:
    """Every durable record carries the kit, schema, protocol, and policy versions."""
    from assay_wiki.version import stamps

    return dict(stamps())


MODULE = ImporterModule()
