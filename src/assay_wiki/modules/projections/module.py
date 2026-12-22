"""projections: rebuildable derived views, the activity log, and the knowledge lint.

The index note, the catalog, the counts, the review queue, and the activity log are all a
pure function of durable records. They are rebuilt, never edited, and never consulted as
an authority: if a projection disagrees with the records it derives from, the records win.
"""

from __future__ import annotations

import functools
import json
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any, TypeVar

from kdx_core import (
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
from assay_wiki.contract.validate import load_schema, validate_payload
from assay_wiki.domain.cases import cases_dir_for, load_cases, load_review_actions
from assay_wiki.domain.decisions import decisions_dir_for, load_decisions
from assay_wiki.domain.fsio import atomic_write_text
from assay_wiki.domain.jsonio import loads as json_loads
from assay_wiki.domain.projections import (
    ACTIVITY_FILE,
    CATALOG_SCHEMA,
    COUNTS_SCHEMA,
    DEFAULT_DOCS_PREFIX,
    PROJECTION_FILES,
    NoteEntry,
    UnreadableNote,
    activity_dir_for,
    activity_log,
    broken_receipts,
    catalog_parts,
    index_parts,
    is_catalog_part,
    is_extra_part,
    knowledge_scan,
    lint_findings,
    projections_dir_for,
    split_inherited,
    state_fingerprint,
)
from assay_wiki.domain.reasons import Outcome
from assay_wiki.domain.receipts import (
    RECEIPT_SCHEMA,
    load_receipts,
    receipts_dir_for,
)
from assay_wiki.domain.services import (
    bundle_report,
    contract_dir_of,
    one_writer,
    reason_registry,
    vault_layout,
)
from assay_wiki.domain.sources import load_records, sources_dir_for
from assay_wiki.domain.transactions import load_transactions, transactions_dir_for
from assay_wiki.presentation import detail_or_plain, emit, json_arg

RECORD_SCHEMAS = (
    "schemas/case.schema.json",
    "schemas/decision.schema.json",
    "schemas/transaction.schema.json",
    RECEIPT_SCHEMA,
)

REBUILT = "rebuilt"
UNCHANGED = "unchanged"
INVALID = "invalid"

BAND_FOR_KIND = {
    REBUILT: int(ExitBand.DONE),
    UNCHANGED: int(ExitBand.NO_WORK),
    INVALID: int(ExitBand.VALIDATION_FAILED),
}


class ProjectionResult:
    """What one rebuild pass did."""

    def __init__(
        self,
        kind: str,
        codes: Sequence[str],
        written: Sequence[str] = (),
        state_fingerprint: str = "",
        problems: Sequence[str] = (),
    ) -> None:
        """Record the outcome of one pass."""
        self.kind = kind
        self.codes = tuple(codes)
        self.written = tuple(written)
        self.state_fingerprint = state_fingerprint
        self.problems = tuple(problems)


_T = TypeVar("_T")


def _reads_once(method: Callable[..., _T]) -> Callable[..., _T]:
    """Run a method with one reading of the vault: the fingerprint and the note list are
    computed once for the whole call instead of once per view (nothing they cover is written
    while it runs)."""

    @functools.wraps(method)
    def wrapper(self: ProjectionsModule, *args: Any, **kwargs: Any) -> _T:
        with self._one_reading():
            return method(self, *args, **kwargs)

    return wrapper


class ProjectionsModule(Module):
    """The derived-view layer: rebuild, status, and the knowledge lint."""

    name = "projections"
    description = (
        "Rebuildable derived views: index note, "
        + "catalog, counts, review queue, activity log, and the knowledge lint."
    )
    version = "0.6.1"

    def __init__(self) -> None:
        super().__init__()
        self._context: CoreContext | None = None
        self._catalog_schema: Mapping[str, Any] | None = None
        self._counts_schema: Mapping[str, Any] | None = None
        self._record_schemas: dict[str, Mapping[str, Any]] = {}
        self._local = threading.local()

    def init(self, context: CoreContext) -> None:
        """Load the pinned projection schemas."""
        self._context = context
        root = contract_dir_of(context)
        if root is not None:
            self._catalog_schema = load_schema(root, CATALOG_SCHEMA)
            self._counts_schema = load_schema(root, COUNTS_SCHEMA)
            for name in RECORD_SCHEMAS:
                loaded = load_schema(root, name)
                if loaded is not None:
                    self._record_schemas[name] = loaded

    def config_schema(self) -> ConfigSchema:
        """The derived views need no configuration: they are a function of state."""
        return ConfigSchema(module=self.name, fields=())

    # ----------------------------------------------------------------- folders

    def _schema_for(self, name: str) -> Mapping[str, Any]:
        """Return the pinned schema for a durable record kind."""
        return self._record_schemas.get(name, {})

    def folder(self) -> Path | None:
        """Return the derived projection folder."""
        layout = vault_layout(self._context)
        if layout is None:
            return None
        return projections_dir_for(layout.root, layout.durable_dir)

    def activity_folder(self) -> Path | None:
        """Return the derived activity-log folder."""
        layout = vault_layout(self._context)
        if layout is None:
            return None
        return activity_dir_for(layout.root, layout.durable_dir)

    # --------------------------------------------------------------- durable

    def case_records(self) -> tuple[Mapping[str, Any], ...]:
        """Return every readable case as a record."""
        layout = vault_layout(self._context)
        if layout is None:
            return ()
        folder = cases_dir_for(layout.root, layout.durable_dir)
        return tuple(
            item.as_record()
            for item in load_cases(folder, self._schema_for("schemas/case.schema.json"))
        )

    def decision_records(self) -> tuple[Mapping[str, Any], ...]:
        """Return every readable decision as a record."""
        layout = vault_layout(self._context)
        if layout is None:
            return ()
        folder = decisions_dir_for(layout.root, layout.durable_dir)
        return tuple(
            item.as_record()
            for item in load_decisions(folder, self._schema_for("schemas/decision.schema.json"))
        )

    def transaction_records(self) -> tuple[Mapping[str, Any], ...]:
        """Return every readable journal as a record."""
        layout = vault_layout(self._context)
        if layout is None:
            return ()
        folder = transactions_dir_for(layout.root, layout.durable_dir)
        return tuple(
            item.as_record()
            for item in load_transactions(
                folder, self._schema_for("schemas/transaction.schema.json")
            )
        )

    def receipt_records(self) -> tuple[Mapping[str, Any], ...]:
        """Return every readable receipt as a record."""
        layout = vault_layout(self._context)
        if layout is None:
            return ()
        folder = receipts_dir_for(layout.root, layout.durable_dir)
        return tuple(
            item.as_record() for item in load_receipts(folder, self._schema_for(RECEIPT_SCHEMA))
        )

    def source_count(self) -> int:
        """Return how many source records exist."""
        layout = vault_layout(self._context)
        if layout is None:
            return 0
        return len(load_records(sources_dir_for(layout.root, layout.durable_dir), {}))

    def actions_by_type(self) -> Mapping[str, tuple[str, ...]]:
        """Return the allowed actions per case type from the review contract."""
        root = contract_dir_of(self._context)
        if root is None:
            return {}
        payload, _ = load_review_actions(root)
        out: dict[str, tuple[str, ...]] = {}
        for entry in payload.get("types", ()):
            if isinstance(entry, dict) and entry.get("type"):
                out[str(entry["type"])] = tuple(str(item) for item in entry.get("actions", ()))
        return out

    @contextmanager
    def _one_reading(self) -> Iterator[None]:
        """Remember the fingerprint and the notes until the outermost reading ends.

        Kept per thread: the daemon may serve two requests at once, and one must never see
        the other's reading.
        """
        outer = self._reading is None
        if outer:
            self._local.reading = {}
        try:
            yield
        finally:
            if outer:
                self._local.reading = None

    @property
    def _reading(self) -> dict[str, Any] | None:
        reading: dict[str, Any] | None = getattr(self._local, "reading", None)
        return reading

    def note_entries(self) -> tuple[NoteEntry, ...]:
        """Return the readable knowledge notes, in path order."""
        return self._scan()[0]

    def _scan(self) -> tuple[tuple[NoteEntry, ...], tuple[UnreadableNote, ...]]:
        """The readable and the unreadable notes, walked once per reading."""
        reading = self._reading
        if reading is not None and "scan" in reading:
            found: tuple[tuple[NoteEntry, ...], tuple[UnreadableNote, ...]] = reading["scan"]
            return found
        layout = vault_layout(self._context)
        if layout is None:
            return (), ()
        found = knowledge_scan(layout)
        if reading is not None:
            reading["scan"] = found
        return found

    def state_fingerprint(self) -> str:
        """Return the fingerprint of the durable state the views derive from."""
        reading = self._reading
        if reading is not None and "fingerprint" in reading:
            return str(reading["fingerprint"])
        layout = vault_layout(self._context)
        if layout is None:
            return ""
        report = bundle_report(self._context)
        found = state_fingerprint(
            layout, bundle_fingerprint=report.fingerprint if report else "", scan=self._scan()
        )
        if reading is not None:
            reading["fingerprint"] = found
        return found

    # ------------------------------------------------------------- rendering

    def catalog(self) -> dict[str, Any]:
        """Return the catalog projection payload."""
        from assay_wiki.domain.projections import catalog_payload

        layout = vault_layout(self._context)
        if layout is None:
            return {"schema_version": "1", "state_fingerprint": "", "notes": []}
        return catalog_payload(self.note_entries(), self.state_fingerprint())

    def counts(self) -> dict[str, Any]:
        """Return the counts projection payload."""
        from assay_wiki.domain.projections import counts_payload

        layout = vault_layout(self._context)
        if layout is None:
            return {}
        return counts_payload(
            sources=self.source_count(),
            notes=len(self.note_entries()),
            cases=self.case_records(),
            transactions=self.transaction_records(),
            receipts=self.receipt_records(),
            fingerprint=self.state_fingerprint(),
        )

    def index_note(self) -> str:
        """Return the index note."""
        from assay_wiki.domain.projections import index_note as render

        return render(
            fingerprint=self.state_fingerprint(),
            notes=self.note_entries(),
            cases=self.case_records(),
            receipts=self.receipt_records(),
        )

    def review_note(self) -> str:
        """Return the review-queue note."""
        from assay_wiki.domain.projections import review_note as render

        return render(
            fingerprint=self.state_fingerprint(),
            cases=self.case_records(),
            actions=self.actions_by_type(),
        )

    def activity_log(self) -> str:
        """Return the activity log, rebuilt from the receipt ledger."""
        layout = vault_layout(self._context)
        if layout is None:
            return ""
        folder = receipts_dir_for(layout.root, layout.durable_dir)
        receipts = load_receipts(folder, self._schema_for(RECEIPT_SCHEMA))
        broken = broken_receipts(folder, self._schema_for(RECEIPT_SCHEMA))
        return activity_log(receipts, broken)

    @_reads_once
    def views(self) -> Mapping[str, str]:
        """Return every projection file's content, keyed by name."""
        return {
            **catalog_parts(self.catalog()),
            "counts.json": json.dumps(self.counts(), indent=2, sort_keys=True) + chr(10),
            **index_parts(self.index_note()),
            "review.md": self.review_note(),
            ACTIVITY_FILE: self.activity_log(),
        }

    # ------------------------------------------------------------- operations

    def stored(self) -> dict[str, str]:
        """Return the projection files currently on disk."""
        folder = self.folder()
        out: dict[str, str] = {}
        if folder is None:
            return out
        names = list(PROJECTION_FILES)
        names += sorted(
            item.name
            for pattern in ("catalog.*.json", "index.*.md")
            for item in folder.glob(pattern)
            if is_extra_part(item.name) and item.name not in names
        )
        for name in names:
            path = folder / name
            if path.is_file():
                out[name] = path.read_text(encoding="utf-8", errors="replace")
        activity = self.activity_folder()
        if activity is not None and (activity / ACTIVITY_FILE).is_file():
            out[ACTIVITY_FILE] = (activity / ACTIVITY_FILE).read_text(
                encoding="utf-8", errors="replace"
            )
        return out

    def invalid_files(self) -> tuple[str, ...]:
        """Return the projection files that break the pinned schemas."""
        folder = self.folder()
        if folder is None:
            return ()
        broken: list[str] = []
        parts = sorted(
            item.name for item in folder.glob("catalog*.json") if is_catalog_part(item.name)
        )
        for name, schema in (
            *((part, self._catalog_schema) for part in parts),
            ("counts.json", self._counts_schema),
        ):
            path = folder / name
            if not path.is_file() or schema is None:
                continue
            try:
                payload = json_loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                broken.append(name)
                continue
            if validate_payload(payload, schema):
                broken.append(name)
        return tuple(broken)

    @_reads_once
    def status(self) -> tuple[bool, tuple[str, ...], dict[str, Any]]:
        """Say whether the projections match durable truth, writing nothing."""
        broken = self.invalid_files()
        if broken:
            return False, ("PROJECTION_INVALID",), {"files": list(broken)}
        wanted = self.views()
        have = self.stored()
        missing = [name for name in wanted if name not in have]
        differs = [name for name in wanted if name in have and have[name] != wanted[name]]
        differs += [name for name in have if is_extra_part(name) and name not in wanted]
        if missing or differs:
            return (
                False,
                ("PROJECTION_STALE",),
                {
                    "missing": missing,
                    "differs": differs,
                    "state_fingerprint": self.state_fingerprint(),
                },
            )
        return (
            True,
            ("PROJECTION_UNCHANGED",),
            {
                "state_fingerprint": self.state_fingerprint(),
                "files": sorted(wanted),
            },
        )

    @one_writer  # outermost: the reading must start after the writer before this one is done
    @_reads_once
    def rebuild(self) -> ProjectionResult:
        """Recompute every projection, writing only what disagrees with durable truth."""
        if self._catalog_schema is None or self._counts_schema is None:
            return ProjectionResult(INVALID, ("PROJECTION_INVALID",), problems=("schemas",))
        wanted = self.views()
        problems: list[str] = []
        checked = [
            (name, json_loads(text)) for name, text in wanted.items() if is_catalog_part(name)
        ]
        for name, payload in (*checked, ("counts.json", self.counts())):
            issues = validate_payload(
                payload, self._catalog_schema if name.startswith("catalog") else self._counts_schema
            )
            if issues:
                problems.extend(f"{name}: {item}" for item in issues[:3])
        if problems:
            return ProjectionResult(INVALID, ("PROJECTION_INVALID",), problems=problems)
        current, _, _ = self.status()
        if current:
            return ProjectionResult(
                UNCHANGED,
                ("PROJECTION_UNCHANGED",),
                state_fingerprint=self.state_fingerprint(),
            )
        broken_before = self.invalid_files()
        folder = self.folder()
        activity = self.activity_folder()
        if folder is None or activity is None:
            return ProjectionResult(INVALID, ("PROJECTION_INVALID",), problems=("folders",))
        written: list[str] = []
        for name, content in wanted.items():
            target = activity / ACTIVITY_FILE if name == ACTIVITY_FILE else folder / name
            target.parent.mkdir(parents=True, exist_ok=True)
            if (
                not target.is_file()
                or target.read_text(encoding="utf-8", errors="replace") != content
            ):
                atomic_write_text(target, content)
                written.append(name)
        for name in self.stored():
            if is_extra_part(name) and name not in wanted:
                (folder / name).unlink(missing_ok=True)
                written.append(name)
        codes = ["PROJECTION_REBUILT", "ACTIVITY_REBUILT"]
        if broken_before:
            codes.append("PROJECTION_INVALID")
        return ProjectionResult(
            REBUILT, tuple(codes), written=written, state_fingerprint=self.state_fingerprint()
        )

    def docs_prefix(self) -> str:
        """Where documentation corpora live, from the pinned retrieval contract."""
        from assay_wiki.domain.retrieval import retrieval_rules

        contract_dir = contract_dir_of(self._context)
        rules = retrieval_rules(contract_dir) if contract_dir is not None else None
        return rules.docs_prefix if rules is not None else DEFAULT_DOCS_PREFIX

    @_reads_once
    def lint(self) -> tuple[tuple[str, ...], tuple[Mapping[str, Any], ...]]:
        """Report what is wrong inside the knowledge layer, writing nothing."""
        layout = vault_layout(self._context)
        if layout is None:
            return ("LINT_OK",), ()
        notes, unreadable = self._scan()
        findings = lint_findings(layout, notes, unreadable)
        if not findings:
            return ("LINT_OK",), ()
        codes: list[str] = []
        for finding in findings:
            if finding.code not in codes:
                codes.append(finding.code)
        return tuple(codes), tuple(item.as_dict() for item in findings)

    # ----------------------------------------------------------- diagnostics

    @_reads_once
    def diagnostics(self) -> tuple[DiagnosticCheck, ...]:
        """Report the state of the derived views."""
        checks: list[DiagnosticCheck] = []
        for name in self.invalid_files():
            checks.append(
                DiagnosticCheck(
                    name="projection-invalid",
                    message=f"{name} does not answer the pinned projection schema",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Run kdx index rebuild: a projection is never repaired by hand.",
                    module=self.name,
                )
            )
        current, codes, details = self.status()
        if not current and "PROJECTION_STALE" in codes:
            missing = list(details.get("missing", []))
            differs = list(details.get("differs", []))
            absent = not self.stored()
            checks.append(
                DiagnosticCheck(
                    name="projection-stale",
                    message=(
                        "no derived views exist yet"
                        if absent
                        else "the derived views no longer match durable records: "
                        + ", ".join([*missing, *differs])
                    ),
                    severity=DiagnosticSeverity.INFO if absent else DiagnosticSeverity.WARNING,
                    hint="Run kdx index rebuild.",
                    module=self.name,
                )
            )
        codes, findings = self.lint()
        own, inherited = split_inherited(findings, self.docs_prefix())
        if inherited:
            checks.append(
                DiagnosticCheck(
                    name="corpus-links",
                    message=f"{len(inherited)} links in documentation corpora point at pages the "
                    "copy does not hold; they came with the source (kdx lint lists them)",
                    severity=DiagnosticSeverity.INFO,
                    hint="Nothing to do by hand: a corpus is a read-only copy. A refresh picks up "
                    "the source's own fixes.",
                    module=self.name,
                )
            )
        for finding in own:
            checks.append(
                DiagnosticCheck(
                    name="lint",
                    message=f"{finding['path']}: {finding['detail']}",
                    severity=DiagnosticSeverity.ERROR
                    if finding["code"] == "LINT_NOTE_UNREADABLE"
                    else DiagnosticSeverity.WARNING,
                    hint="Fix the note; the lint never rewrites it.",
                    module=self.name,
                )
            )
        checks.append(
            DiagnosticCheck(
                name="projections",
                message=(
                    f"{len(self.stored())} projections, "
                    f"{'current' if current else 'stale'}, "
                    f"{len(findings)} lint findings"
                ),
                severity=DiagnosticSeverity.INFO,
                module=self.name,
            )
        )
        return tuple(checks)

    def health(self) -> dict[str, Any]:
        """Report the derived views for the control plane."""
        current, _, details = self.status()
        codes, findings = self.lint()
        return {
            "current": current,
            "state_fingerprint": self.state_fingerprint(),
            "notes": len(self.note_entries()),
            "lint_codes": list(codes),
            "lint_findings": len(findings),
            "invalid": list(self.invalid_files()),
            "details": details,
        }

    # ------------------------------------------------------------------- cli

    def register_cli(self, surface: CliSurface) -> None:
        """Add the index and lint commands."""
        surface.add_command(
            CliCommand(
                name="index",
                outcome_codes=OUTCOME_CODES,
                help="Rebuild or check the derived views; they are never edited by hand.",
                module_name=self.name,
                subcommands=(
                    CliCommand(
                        name="rebuild",
                        help="Recompute every projection from durable records.",
                        module_name=self.name,
                        handler=_index_command,
                        args=json_arg(),
                    ),
                    CliCommand(
                        name="status",
                        help="Say whether the projections match durable truth, writing nothing.",
                        module_name=self.name,
                        handler=_status_command,
                        args=json_arg(),
                    ),
                ),
            )
        )
        surface.add_command(
            CliCommand(
                name="lint",
                outcome_codes=OUTCOME_CODES,
                help="Check the knowledge layer for unreadable, empty, and broken-link notes.",
                module_name=self.name,
                handler=_lint_command,
                args=json_arg(),
            )
        )


def _projections(request: CliRequest) -> Any:
    """Return the projections module through the registry, or None."""
    from assay_wiki.domain.services import module_instance

    return module_instance(request.context, "projections")


def _outcome(
    request: CliRequest,
    verdict: str,
    band: int,
    codes: Sequence[str],
    data: Mapping[str, Any],
) -> int:
    """Render one projection outcome."""
    registry = reason_registry(request.context)
    details = tuple(detail_or_plain(registry, code) for code in codes)
    return emit(
        Outcome(verdict=verdict, band=band, details=details, data=dict(data)),
        as_json=bool(request.flag("as_json")),
    )


def _index_command(request: CliRequest) -> int:
    """Rebuild the projections."""
    module = _projections(request)
    if module is None:
        return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})
    result = module.rebuild()
    return _outcome(
        request,
        result.kind,
        BAND_FOR_KIND[result.kind],
        result.codes,
        {
            "written": list(result.written),
            "state_fingerprint": result.state_fingerprint,
            "problems": list(result.problems),
        },
    )


def _status_command(request: CliRequest) -> int:
    """Check the projections without writing."""
    module = _projections(request)
    if module is None:
        return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})
    current, codes, details = module.status()
    band = int(ExitBand.DONE) if current else int(ExitBand.NO_WORK)
    if "PROJECTION_INVALID" in codes:
        band = int(ExitBand.VALIDATION_FAILED)
    return _outcome(
        request,
        "current" if current else "stale",
        band,
        codes,
        details,
    )


def _lint_command(request: CliRequest) -> int:
    """Run the knowledge lint."""
    module = _projections(request)
    if module is None:
        return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})
    codes, findings = module.lint()
    unreadable = [item for item in findings if item["code"] == "LINT_NOTE_UNREADABLE"]
    band = int(ExitBand.DONE)
    if findings:
        band = int(ExitBand.VALIDATION_FAILED) if unreadable else int(ExitBand.WORK_REQUIRED)
    return _outcome(
        request,
        "clean" if not findings else "findings",
        band,
        codes,
        {"findings": [dict(item) for item in findings], "count": len(findings)},
    )


MODULE = ProjectionsModule()
