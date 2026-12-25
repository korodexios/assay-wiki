"""identity: precise source identity over the capture layer.

A source is identified by a normalized-body hash, a stored-file hash, and a
canonicalized locator, with an explicit family chain. Editing a captured source is
drift: the record is never rewritten and nothing is deleted. Authorship origin is
attested or 'unknown' — never inferred from prose, Git metadata, or timestamps.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from datetime import UTC, datetime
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
    Module,
)

from kdx_wiki.contract.exitbands import OUTCOME_CODES, ExitBand
from kdx_wiki.contract.validate import load_schema
from kdx_wiki.domain.layout import LAYER_RAW, VaultLayout
from kdx_wiki.domain.reasons import Outcome, Severity
from kdx_wiki.domain.services import (
    contract_dir_of,
    module_instance,
    one_writer,
    reason_registry,
    vault_layout,
)
from kdx_wiki.domain.sources import (
    ORIGINS,
    RETIREMENT_SCHEMA,
    SOURCE_SCHEMA,
    SourceIdentity,
    body_hash_of,
    canonical_locator,
    chain_is_resolvable,
    file_hash_of,
    identity_for,
    load_record,
    load_retirements,
    record_path,
    retired_dir_for,
    sources_dir_for,
    write_record,
    write_retirement,
)
from kdx_wiki.errors import RECORD_ERRORS, SourceViolation
from kdx_wiki.presentation import detail_or_plain, emit, json_arg

SEVERITY_BY_NAME: dict[str, DiagnosticSeverity] = {
    Severity.INFO.value: DiagnosticSeverity.INFO,
    Severity.SUCCESS.value: DiagnosticSeverity.INFO,
    Severity.WARNING.value: DiagnosticSeverity.WARNING,
    Severity.REVIEW.value: DiagnosticSeverity.WARNING,
    Severity.ERROR.value: DiagnosticSeverity.ERROR,
}


#: How the reason of a retirement begins when a newer note took the place.
SUPERSEDED = "superseded by "


class IdentityModule(Module):
    """Registers captured material by identity and reports drift; never rewrites a capture."""

    name = "identity"
    description = (
        "Source identity: normalized-body hash, stored-file hash, canonical locator, "
        "duplicate detection, and family chains."
    )
    version = "0.10.1"

    def __init__(self) -> None:
        super().__init__()
        self._schema: Mapping[str, Any] | None = None
        self._retirement_schema: Mapping[str, Any] | None = None
        #: Parsed records by file, valid while the file's size, mtime and the schema are unchanged.
        self._parsed: dict[str, tuple[tuple[int, int, int], SourceIdentity | None]] = {}

    def init(self, context: CoreContext) -> None:
        """Load the pinned source schema once, so every record is checked against it."""
        super().init(context)
        contract_dir = self._contract_dir(context)
        if contract_dir is None:
            self.logger.warning("identity has no contract directory to load its schema from")
            return
        try:
            self._schema = load_schema(contract_dir, SOURCE_SCHEMA)
        except RECORD_ERRORS as exc:
            self.logger.error("the source schema is unusable", error=str(exc))
            self._schema = None
        try:
            self._retirement_schema = load_schema(contract_dir, RETIREMENT_SCHEMA)
        except RECORD_ERRORS as exc:
            self.logger.error("the retirement schema is unusable", error=str(exc))
            self._retirement_schema = None

    def _contract_dir(self, context: CoreContext) -> Path | None:
        """The bundle belongs to selfcheck; the vault layout's contract role is the fallback."""
        return contract_dir_of(context)

    def layout(self) -> VaultLayout | None:
        """Return the vault layout that anchors the records."""
        return vault_layout(self.context)

    def sources_dir(self) -> Path | None:
        """Return the durable folder holding source records."""
        layout = self.layout()
        if layout is None:
            return None
        return sources_dir_for(layout.root, layout.durable_dir)

    def schema(self) -> Mapping[str, Any] | None:
        """Return the pinned source schema."""
        return self._schema

    def records(self) -> tuple[SourceIdentity, ...]:
        """Return every readable source record, in sorted order."""
        return self._readable()[0]

    def retired_ids(self) -> frozenset[str]:
        """The sources that left the capture layer on purpose, by a recorded retirement."""
        layout = self.layout()
        schema = self._retirement_schema
        if layout is None or schema is None:
            return frozenset()
        folder = retired_dir_for(layout.root, layout.durable_dir)
        return frozenset(str(item["source_id"]) for item in load_retirements(folder, schema))

    def superseded_by(self) -> dict[str, str]:
        """Which note took the place of which, vault-relative, from the retirement records."""
        layout = self.layout()
        schema = self._retirement_schema
        if layout is None or schema is None:
            return {}
        raw = layout.layer_folder(LAYER_RAW)
        return {
            f"{raw}/{item['locator']}": str(item["reason"]).removeprefix(SUPERSEDED)
            for item in load_retirements(retired_dir_for(layout.root, layout.durable_dir), schema)
            if str(item["reason"]).startswith(SUPERSEDED)
        }

    def live_records(self) -> tuple[SourceIdentity, ...]:
        """The records the capture layer is expected to hold: every record but the retired."""
        retired = self.retired_ids()
        return tuple(record for record in self.records() if record.source_id not in retired)

    @one_writer
    def retire(self, locator: str, *, tombstone: Path, actor: str, reason: str) -> dict[str, Any]:
        """Move a registered capture to its tombstone and record why; the record stays.

        The bytes are kept at `tombstone` (a hidden folder the scan and the search skip), the
        source record is never rewritten, and a durable retirement record tells the scan the
        locator is no longer expected. Refused when the bytes moved since they were captured.
        """
        layout = self.layout()
        schema = self._retirement_schema
        if layout is None or schema is None:
            raise SourceViolation("no source ledger", code="SOURCE_RECORD_INVALID")
        record = self._by_locator(locator)
        source = layout.layer_path(LAYER_RAW) / locator
        if record is None or record.superseded_by or not source.is_file():
            raise SourceViolation(f"{locator} is not a live capture", code="SOURCE_MISSING")
        if file_hash_of(source.read_bytes()) != record.file_hash:
            raise SourceViolation(f"{locator} changed after capture", code="SOURCE_DRIFT")
        entry = {
            "source_id": record.source_id,
            "locator": record.locator,
            "file_hash": record.file_hash,
            "tombstone": layout.relative(tombstone),
            "retired_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "actor": actor,
            "reason": " ".join(reason.split())[:400],
        }
        folder = retired_dir_for(layout.root, layout.durable_dir)
        tombstone.parent.mkdir(parents=True, exist_ok=True)
        os.replace(source, tombstone)
        try:
            write_retirement(folder, entry, schema)
        except RECORD_ERRORS:
            os.replace(tombstone, source)
            raise
        return entry

    def _readable(self) -> tuple[tuple[SourceIdentity, ...], tuple[str, ...]]:
        """Split the record folder into what answers to the schema and what does not."""
        folder = self.sources_dir()
        if folder is None or self._schema is None:
            return (), ()
        good: list[SourceIdentity] = []
        broken: list[str] = []
        for path, stat in self._listing(folder):
            record = self._parse(path, stat, self._schema)
            if record is None:
                broken.append(path.name)
            else:
                good.append(record)
        return tuple(good), tuple(broken)

    @staticmethod
    def _listing(folder: Path) -> list[tuple[Path, os.stat_result]]:
        """The record files with their stat data, in name order (one directory read)."""
        if not folder.is_dir():
            return []
        try:
            with os.scandir(folder) as entries:
                found = [
                    (Path(entry.path), entry.stat())
                    for entry in entries
                    if entry.name.endswith(".json") and entry.is_file()
                ]
        except OSError:
            return []
        return sorted(found, key=lambda item: item[0].name)

    def _parse(
        self, path: Path, stat: os.stat_result, schema: Mapping[str, Any]
    ) -> SourceIdentity | None:
        """Read one record, reusing the last parse while the file and schema are unchanged.

        Capturing a corpus asks for every record once per file; without this each question
        re-reads and re-validates the whole ledger, which grows quadratically.
        """
        signature = (stat.st_mtime_ns, stat.st_size, id(schema))
        cached = self._parsed.get(str(path))
        if cached is not None and cached[0] == signature:
            return cached[1]
        try:
            record: SourceIdentity | None = load_record(path, schema)
        except RECORD_ERRORS:
            record = None
        self._parsed[str(path)] = (signature, record)
        return record

    def find(self, source_id: str) -> SourceIdentity | None:
        """Return one record by id, or None when nothing answers to it."""
        for record in self.records():
            if record.source_id == source_id:
                return record
        return None

    @one_writer
    def capture(
        self,
        target: Path,
        *,
        supersedes: tuple[str, ...] = (),
        supersede_locator: bool = False,
        origin: str = "unknown",
        language: str | None = None,
    ) -> Any:
        """Register the bytes at target, idempotently; drift and bad chains are refused."""
        layout = self.layout()
        folder = self.sources_dir()
        if layout is None or folder is None or self._schema is None:
            raise SourceViolation(
                "the identity module has no vault layout or source schema to work with",
                code="SOURCE_RECORD_INVALID",
                hint="Configure modules.vault and restore the contract bundle.",
            )
        layer = layout.layer_path(LAYER_RAW)
        locator = canonical_locator(layout.root, layer, target)
        identity = identity_for(layer / locator, locator, origin=origin, language=language)
        snapshot = self.records()
        existing = self._by_locator(locator, snapshot)
        if existing is not None:
            if existing.file_hash == identity.file_hash:
                return _result(existing, "SOURCE_ALREADY_REGISTERED", None)
            if existing.body_hash == identity.body_hash:
                # Same normalized text, different bytes (line endings): the same capture.
                return _result(existing, "SOURCE_ALREADY_REGISTERED", None)
            if supersede_locator:
                supersedes = tuple(dict.fromkeys((*supersedes, existing.source_id)))
            else:
                raise SourceViolation(
                    f"{locator} changed after it was captured as {existing.source_id}",
                    code="SOURCE_DRIFT",
                    hint=(
                        "Capture the new bytes as a new source with --supersedes "
                        f"{existing.source_id}; the old capture is never rewritten."
                    ),
                )
        same_body = next((r for r in snapshot if r.source_id == identity.source_id), None)
        if same_body is not None:
            if supersede_locator and same_body.locator == locator and same_body.superseded_by:
                # The locator went back to bytes captured earlier: that capture is live again,
                # and the capture that had replaced it is history in its turn.
                return self._revive(same_body, existing)
            return _result(same_body, "SOURCE_DUPLICATE", None)
        known = tuple(record.source_id for record in snapshot)
        for named in supersedes:
            if named not in known:
                raise SourceViolation(
                    f"the family chain names {named}, which is not a registered source",
                    code="SOURCE_SUPERSEDES_UNKNOWN",
                    hint="Name a registered source id, or drop --supersedes.",
                )
        chained = SourceIdentity(
            source_id=identity.source_id,
            body_hash=identity.body_hash,
            file_hash=identity.file_hash,
            locator=identity.locator,
            captured_at=identity.captured_at,
            origin=identity.origin,
            language=identity.language,
            supersedes=tuple(supersedes),
            superseded_by=(),
            stamps=identity.stamps,
        )
        path = write_record(folder, chained, self._schema)
        for named in supersedes:
            self._append_superseded_by(named, chained.source_id)
        return _result(chained, "SOURCE_CAPTURED", path)

    def _revive(self, older: SourceIdentity, current: SourceIdentity | None) -> Any:
        """Make an earlier capture of this locator live again after a return to its bytes."""
        folder = self.sources_dir()
        schema = self._schema
        if folder is None or schema is None:
            raise SourceViolation("no source ledger", code="SOURCE_RECORD_INVALID")
        replaced = older.supersedes
        revived = SourceIdentity(
            source_id=older.source_id,
            body_hash=older.body_hash,
            file_hash=older.file_hash,
            locator=older.locator,
            captured_at=older.captured_at,
            origin=older.origin,
            language=older.language,
            supersedes=replaced,
            superseded_by=(),
            stamps=older.stamps,
        )
        path = write_record(folder, revived, schema)
        if current is not None:
            self._append_superseded_by(current.source_id, older.source_id)
        return _result(revived, "SOURCE_CAPTURED", path)

    def _by_locator(
        self, locator: str, records: tuple[SourceIdentity, ...] | None = None
    ) -> SourceIdentity | None:
        """Return the record that currently owns a locator: a superseded capture is
        history, never the live owner of the bytes on disk."""
        superseded: SourceIdentity | None = None
        for record in self.records() if records is None else records:
            if record.locator != locator:
                continue
            if not record.superseded_by:
                return record
            superseded = superseded or record
        return superseded

    def _append_superseded_by(self, source_id: str, replacement: str) -> None:
        """Append one chain entry to an older record; its hashes never change."""
        folder = self.sources_dir()
        if folder is None or self._schema is None:
            return
        older = load_record(record_path(folder, source_id), self._schema)
        if replacement in older.superseded_by:
            return
        write_record(folder, _with_chain(older, (*older.superseded_by, replacement)), self._schema)

    def drift(self) -> tuple[str, ...]:
        """Return the locators whose bytes no longer match their record.

        A superseded capture is history: its bytes are expected to be gone, so it
        never owns a locator for drift purposes.
        """
        layout = self.layout()
        if layout is None:
            return ()
        layer = layout.layer_path(LAYER_RAW)
        problems: list[str] = []
        for record in self.records():
            if record.superseded_by:
                continue
            path = layer / record.locator
            if not path.is_file():
                continue
            data = path.read_bytes()
            if file_hash_of(data) == record.file_hash:
                continue
            try:
                same_text = body_hash_of(data.decode("utf-8")) == record.body_hash
            except UnicodeDecodeError:
                same_text = False
            if not same_text:
                problems.append(record.locator)
        return tuple(sorted(problems))

    def config_schema(self) -> ConfigSchema:
        """Identity reads no keys of its own: it works from the vault layout and the bundle."""
        return ConfigSchema(module=self.name, fields=())

    def diagnostics(self) -> tuple[DiagnosticCheck, ...]:
        """Report the record set: unreadable records, unresolvable chains, and drift."""
        registry = reason_registry(self.context)
        folder = self.sources_dir()
        if folder is None:
            return (
                DiagnosticCheck(
                    name="sources",
                    message="identity has no vault layout to anchor its records",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Configure modules.vault.root.",
                    module=self.name,
                ),
            )
        checks: list[DiagnosticCheck] = []
        readable, broken = self._readable()
        records: list[SourceIdentity] = list(readable)
        for name in broken:
            detail = detail_or_plain(registry, "SOURCE_RECORD_INVALID", (name,))
            checks.append(
                DiagnosticCheck(
                    name="record-invalid",
                    message=f"{detail.code}: {name} does not answer to the pinned schema",
                    severity=DiagnosticSeverity.ERROR,
                    hint=detail.next_action,
                    module=self.name,
                )
            )
        known = tuple(record.source_id for record in records)
        for record in records:
            missing = chain_is_resolvable(record, known)
            if missing:
                detail = detail_or_plain(registry, "SOURCE_SUPERSEDES_UNKNOWN", (missing,))
                checks.append(
                    DiagnosticCheck(
                        name="chain-unresolved",
                        message=(
                            f"{detail.code}: {record.source_id} names {missing}, "
                            "which is not registered"
                        ),
                        severity=DiagnosticSeverity.ERROR,
                        hint=detail.next_action,
                        module=self.name,
                    )
                )
        for locator in self.drift():
            detail = detail_or_plain(registry, "SOURCE_DRIFT", (locator,))
            checks.append(
                DiagnosticCheck(
                    name="source-drift",
                    message=f"{detail.code}: {locator} changed after capture",
                    severity=DiagnosticSeverity.WARNING,
                    hint=detail.next_action,
                    module=self.name,
                )
            )
        if not checks:
            detail = detail_or_plain(registry, "SOURCE_SET_OK")
            checks.append(
                DiagnosticCheck(
                    name="sources",
                    message=(
                        f"{detail.code}: {len(records)} source records, all answering the schema"
                    ),
                    severity=DiagnosticSeverity.INFO,
                    module=self.name,
                )
            )
        return tuple(checks)

    def health(self) -> dict[str, Any]:
        """Report the record count and drift for operators."""
        data = super().health()
        data.update(
            {
                "records": len(self.records()),
                "drifted": list(self.drift()),
                "schema_loaded": self._schema is not None,
            }
        )
        return data

    def register_cli(self, surface: CliSurface) -> None:
        """Contribute 'kdx source capture|list|show'."""
        surface.add_command(
            CliCommand(
                name="source",
                outcome_codes=OUTCOME_CODES,
                help="Source identity: capture material and inspect how it is known.",
                module_name=self.name,
                subcommands=(
                    CliCommand(
                        name="capture",
                        help="Register a file in the capture layer by identity.",
                        module_name=self.name,
                        handler=_capture_command,
                        args=(
                            CliArgument(
                                ("path",),
                                dest="path",
                                nargs="?",
                                default="",
                                help="The file to capture, inside the capture layer.",
                            ),
                            CliArgument(
                                ("--supersedes",),
                                dest="supersedes",
                                action="append",
                                default=[],
                                help="A source id this capture replaces (repeatable).",
                            ),
                            CliArgument(
                                ("--origin",),
                                dest="origin",
                                default="unknown",
                                choices=tuple(ORIGINS),
                                help="Attested authorship origin; never inferred.",
                            ),
                            CliArgument(
                                ("--language",),
                                dest="language",
                                default="",
                                help="Declared language of the material, if known.",
                            ),
                            *json_arg(),
                        ),
                    ),
                    CliCommand(
                        name="list",
                        help="List the registered sources.",
                        module_name=self.name,
                        handler=_list_command,
                        args=json_arg(),
                    ),
                    CliCommand(
                        name="show",
                        help="Show one source record.",
                        module_name=self.name,
                        handler=_show_command,
                        args=(
                            CliArgument(
                                ("source_id",),
                                dest="source_id",
                                nargs="?",
                                default="",
                                help="The source id to show.",
                            ),
                            *json_arg(),
                        ),
                    ),
                ),
            )
        )


def _result(identity: SourceIdentity, code: str, path: Path | None) -> Any:
    """Build the capture result the command layer renders."""
    from kdx_wiki.domain.sources import CaptureResult

    return CaptureResult(identity=identity, outcome_code=code, path=path)


def _with_chain(record: SourceIdentity, superseded_by: tuple[str, ...]) -> SourceIdentity:
    """Return the same record with one more chain entry and its hashes untouched."""
    return SourceIdentity(
        source_id=record.source_id,
        body_hash=record.body_hash,
        file_hash=record.file_hash,
        locator=record.locator,
        captured_at=record.captured_at,
        origin=record.origin,
        language=record.language,
        supersedes=record.supersedes,
        superseded_by=superseded_by,
        stamps=record.stamps,
    )


def _identity(request: CliRequest) -> Any:
    """Return the identity module through the registry, or None."""
    return module_instance(request.context, "identity")


def _capture_command(request: CliRequest) -> int:
    """Capture one file and report the outcome with its reason code."""
    context = request.context
    as_json = bool(request.flag("as_json"))
    registry = reason_registry(context)
    module = _identity(request)
    if module is None:
        return emit(
            Outcome(verdict="unregistered", band=int(ExitBand.ENVIRONMENT)), as_json=as_json
        )
    target = str(request.option("path") or "").strip()
    if not target:
        return emit(
            Outcome(
                verdict="usage",
                band=int(ExitBand.VALIDATION_FAILED),
                details=(detail_or_plain(registry, "SOURCE_LOCATOR_INVALID"),),
                data={"next": "kdx source capture PATH"},
            ),
            as_json=as_json,
        )
    supersedes = tuple(str(item) for item in (request.option("supersedes") or []))
    origin = str(request.option("origin") or "unknown")
    language = str(request.option("language") or "") or None
    try:
        result = module.capture(
            Path(target), supersedes=supersedes, origin=origin, language=language
        )
    except SourceViolation as exc:
        return emit(
            Outcome(
                verdict="refused",
                band=int(ExitBand.VALIDATION_FAILED),
                details=(detail_or_plain(registry, exc.code, (target,)),),
                data={"error": str(exc)},
            ),
            as_json=as_json,
        )
    written = result.path is not None
    return emit(
        Outcome(
            verdict="captured" if written else "unchanged",
            band=int(ExitBand.DONE),
            details=(detail_or_plain(registry, result.outcome_code, (result.identity.locator,)),),
            data={"source": result.identity.as_dict(), "written": written},
        ),
        as_json=as_json,
    )


def _list_command(request: CliRequest) -> int:
    """List the registered sources."""
    context = request.context
    as_json = bool(request.flag("as_json"))
    module = _identity(request)
    if module is None:
        return emit(
            Outcome(verdict="unregistered", band=int(ExitBand.ENVIRONMENT)), as_json=as_json
        )
    records = module.records()
    return emit(
        Outcome(
            verdict="listed",
            band=int(ExitBand.DONE),
            details=(detail_or_plain(reason_registry(context), "SOURCE_CAPTURED"),),
            data={
                "count": len(records),
                "sources": [
                    {
                        "source_id": item.source_id,
                        "locator": item.locator,
                        "origin": item.origin,
                    }
                    for item in records
                ],
            },
        ),
        as_json=as_json,
    )


def _show_command(request: CliRequest) -> int:
    """Show one source record, or refuse an unknown id."""
    context = request.context
    as_json = bool(request.flag("as_json"))
    registry = reason_registry(context)
    module = _identity(request)
    if module is None:
        return emit(
            Outcome(verdict="unregistered", band=int(ExitBand.ENVIRONMENT)), as_json=as_json
        )
    source_id = str(request.option("source_id") or "").strip()
    record = module.find(source_id) if source_id else None
    if record is None:
        return emit(
            Outcome(
                verdict="not_found",
                band=int(ExitBand.VALIDATION_FAILED),
                details=(detail_or_plain(registry, "SOURCE_NOT_FOUND", (source_id,)),),
            ),
            as_json=as_json,
        )
    return emit(
        Outcome(
            verdict="found",
            band=int(ExitBand.DONE),
            details=(detail_or_plain(registry, "SOURCE_CAPTURED", (record.locator,)),),
            data={"source": record.as_dict()},
        ),
        as_json=as_json,
    )


MODULE = IdentityModule()
