"""interchange: export-only knowledge, provenance, and a redacted support document.

Knowledge leaves the vault through one door that only opens outward. A preview names the
exact plan id; presenting it writes the bundle outside the vault and records the export.
The support document is redacted by construction: counts, states, codes, and fingerprints,
never a note body, a vault path, or a secret. The layer never imports and never mutates the
knowledge layer. It is dormant by default: disabled, it is not loaded.
"""

from __future__ import annotations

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
from assay_wiki.contract.validate import load_schema
from assay_wiki.domain import interchange as ix
from assay_wiki.domain import knowledge as kn
from assay_wiki.domain.actors import acting_user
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

EMITTED_CODES: tuple[str, ...] = ix.EMITTED_CODES

EXPORT_CODES: Mapping[str, int] = {
    "previewed": 31,
    "written": int(ExitBand.DONE),
    "shown": int(ExitBand.DONE),
    "replayed": 10,
    "stale": 40,
    "empty": 10,
    "refused": int(ExitBand.VALIDATION_FAILED),
}
READ_CODES: Mapping[str, int] = {
    "ok": int(ExitBand.DONE),
    "listed": int(ExitBand.DONE),
    "empty": 10,
    "refused": int(ExitBand.VALIDATION_FAILED),
}


@dataclass(frozen=True, slots=True)
class ExportResult:
    """What one export did: previewed, written, replayed, stale, empty, or refused."""

    kind: str
    codes: tuple[str, ...]
    plan_id: str = ""
    data: Mapping[str, Any] = field(default_factory=dict)


class InterchangeModule(Module):
    """Export-only interchange over the same ledgers, with nothing imported back."""

    name = "interchange"
    description = (
        "Interchange: export-only knowledge and provenance bundles written outside the vault "
        "behind a zero-write preview and its exact plan id, plus a redacted support document."
    )
    version = "0.8.1"

    def __init__(self) -> None:
        super().__init__()
        self._context: CoreContext | None = None
        self._rules: ix.InterchangeRules | None = None
        self._record_schema: Mapping[str, Any] | None = None

    def init(self, context: CoreContext) -> None:
        super().init(context)
        self._context = context
        self._rules = None
        self._record_schema = None
        contract_dir = contract_dir_of(context)
        if contract_dir is not None:
            self._rules = ix.interchange_rules(contract_dir)
            self._record_schema = load_schema(contract_dir, ix.EXPORT_SCHEMA)

    def on_config_reload(self, config: ScopedConfig) -> None:
        self.init(self.require_context())

    def config_schema(self) -> ConfigSchema:
        """The one switch this module reads; every bound lives in the contract."""
        return ConfigSchema(
            module=self.name,
            fields=(
                ConfigField(
                    "max_notes",
                    ConfigKind.INT,
                    0,
                    description="an extra cap on notes per export; 0 defers to the contract bound",
                ),
            ),
        )

    def rules(self) -> ix.InterchangeRules | None:
        """The pinned interchange contract."""
        return self._rules

    def set_rules(self, rules: ix.InterchangeRules | None) -> None:
        """Swap the contract view, so a published bound can be exercised in tests."""
        self._rules = rules

    def folder(self) -> Path:
        """The durable export ledger."""
        layout = vault_layout(self._context)
        rules = self._rules
        if layout is None or rules is None:
            return Path(NEVER_THERE)
        return ix.export_folder_for(layout.root, rules)

    def preview_folder(self) -> Path:
        """The disposable previews, one per plan id."""
        layout = vault_layout(self._context)
        rules = self._rules
        if layout is None or rules is None:
            return Path(NEVER_THERE)
        return layout.root / rules.state_folder / "previews"

    # ------------------------------------------------------------------ reading

    def records(self) -> tuple[Mapping[str, Any], ...]:
        """The durable export records that satisfy their contract."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None or self._record_schema is None:
            return ()
        found, _broken = ix.read_records(
            ix.export_folder_for(layout.root, rules), self._record_schema
        )
        return found

    def broken(self) -> tuple[str, ...]:
        """Export records that broke their pinned schema."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None or self._record_schema is None:
            return ()
        _found, bad = ix.read_records(ix.export_folder_for(layout.root, rules), self._record_schema)
        return bad

    def status(self) -> Mapping[str, Any]:
        """The interchange posture: exports on record, their states, and the bounds."""
        rules = self._rules
        if rules is None:
            return {"kind": "refused", "codes": ("CONTRACT_MISSING",), "data": {}}
        if self.broken():
            return {"kind": "refused", "codes": ("INTX_RECORD_INVALID",), "data": {}}
        rows = [dict(item) for item in self.records()]
        if not rows:
            return {
                "kind": "empty",
                "codes": ("INTX_EMPTY",),
                "data": {
                    "exports": 0,
                    "max_notes": self._cap(),
                    "kinds": list(rules.kinds),
                },
            }
        return {
            "kind": "ok",
            "codes": ("INTX_READY",),
            "data": {
                "exports": len(rows),
                "knowledge": len([item for item in rows if str(item["kind"]) == ix.KIND_KNOWLEDGE]),
                "provenance": len(
                    [item for item in rows if str(item["kind"]) == ix.KIND_PROVENANCE]
                ),
                "support": len([item for item in rows if str(item["kind"]) == ix.KIND_SUPPORT]),
                "written": len([item for item in rows if str(item["state"]) == ix.STATE_WRITTEN]),
                "replayed": len([item for item in rows if str(item["state"]) == ix.STATE_REPLAYED]),
                "notes": max(
                    (int(dict(item["counts"]).get("notes", 0)) for item in rows),
                    default=0,
                ),
                "max_notes": self._cap(),
                "kinds": list(rules.kinds),
            },
        }

    def exports(self) -> Mapping[str, Any]:
        """The durable export ledger, oldest first."""
        if self.broken():
            return {
                "kind": "refused",
                "codes": ("INTX_RECORD_INVALID",),
                "data": {"broken": list(self.broken())},
            }
        rows = [dict(item) for item in self.records()]
        if not rows:
            return {"kind": "empty", "codes": ("INTX_EMPTY",), "data": {"exports": []}}
        return {
            "kind": "listed",
            "codes": ("INTX_READY",),
            "data": {
                "exports": [
                    {
                        "export_id": str(item["export_id"]),
                        "kind": str(item["kind"]),
                        "destination": str(item["destination"]),
                        "state": str(item["state"]),
                        "counts": dict(item["counts"]),
                    }
                    for item in rows
                ],
                "total": len(rows),
            },
        }

    # ------------------------------------------------------------------ actions

    def export(
        self,
        kind: str,
        *,
        dest: str = "",
        plan_id: str = "",
        actor: str = DEFAULT_ACTOR,
    ) -> ExportResult:
        """Preview an export, or write it when the exact plan id is presented."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None or self._record_schema is None:
            return ExportResult("refused", ("CONTRACT_MISSING",), data={"kind": kind})
        if kind not in rules.kinds:
            return ExportResult("refused", ("INTX_KIND_UNKNOWN",), data={"kind": kind})
        if self.broken():
            return ExportResult("refused", ("INTX_RECORD_INVALID",), data={"kind": kind})
        problem = ix.destination_problem(dest, layout.root)
        if problem == ix.DEST_REQUIRED:
            return ExportResult("refused", ("INTX_DESTINATION_REQUIRED",), data={"kind": kind})
        if problem == ix.DEST_INSIDE:
            return ExportResult(
                "refused",
                ("INTX_DESTINATION_INSIDE",),
                data={"kind": kind, "destination": str(dest)},
            )
        notes = self._notes()
        if not notes:
            return ExportResult("empty", ("INTX_EMPTY",), data={"kind": kind, "notes": 0})
        cap = self._cap()
        if len(notes) > cap:
            return ExportResult(
                "refused",
                ("INTX_LIMIT_EXCEEDED",),
                data={"kind": kind, "bound": "notes", "limit": cap, "value": len(notes)},
            )
        counts = self._counts(notes)
        fingerprint = kn.tree_fingerprint(
            [{"path": str(item["path"]), "hash": str(item["hash"])} for item in notes]
        )
        manifest = ix.manifest_for(kind, fingerprint, counts, self._rows(notes), _stamps())
        digest = ix.manifest_fingerprint(manifest)
        export_id = ix.export_id_for(kind, dest, digest)
        named = self._preview(plan_id) if plan_id and plan_id != export_id else None
        if (
            plan_id
            and plan_id != export_id
            and (
                named is None
                or str(named.get("kind", "")) != kind
                or str(named.get("destination", "")) != str(dest)
            )
        ):
            # A plan id names one kind into one destination; it is not a general pass.
            return ExportResult(
                "refused",
                ("INTX_PLAN_UNKNOWN",),
                plan_id=export_id,
                data={"kind": kind, "plan_id": plan_id},
            )
        durable = self._record(export_id)
        if durable is not None and str(durable["state"]) == ix.STATE_WRITTEN:
            return ExportResult(
                "replayed",
                ("INTX_REPLAYED",),
                plan_id=export_id,
                data={
                    "export_id": export_id,
                    "kind": kind,
                    "destination": str(dest),
                    "counts": counts,
                    "state": ix.STATE_REPLAYED,
                },
            )
        if not plan_id:
            preview = self._preview_record(
                kind, dest, export_id, fingerprint, digest, counts, actor
            )
            try:
                self._save_preview(preview)
            except OSError:
                return ExportResult(
                    "refused", ("INTX_DESTINATION_UNWRITABLE",), data={"kind": kind}
                )
            return ExportResult(
                "previewed",
                ("INTX_PREVIEW",),
                plan_id=export_id,
                data={
                    "export_id": export_id,
                    "kind": kind,
                    "destination": str(dest),
                    "manifest": manifest,
                    "manifest_fingerprint": digest,
                    "counts": counts,
                    "notes": len(notes),
                },
            )
        prior = named if named is not None else self._preview(export_id)
        if prior is None:
            return ExportResult(
                "refused",
                ("INTX_PLAN_UNKNOWN",),
                plan_id=export_id,
                data={"kind": kind, "plan_id": plan_id},
            )
        if str(prior["fingerprint"]) != fingerprint:
            stale = dict(prior)
            stale["state"] = ix.STATE_STALE
            self._save_preview(stale)
            return ExportResult(
                "stale",
                ("INTX_STALE",),
                plan_id=export_id,
                data={
                    "plan_id": export_id,
                    "kind": kind,
                    "previewed": str(prior["fingerprint"]),
                    "live": fingerprint,
                },
            )
        document = self._document(kind, notes, fingerprint, counts)
        if document is None:
            return ExportResult(
                "refused", ("INTX_LIMIT_EXCEEDED",), data={"kind": kind, "bound": "document_chars"}
            )
        try:
            self._write_bundle(Path(dest), kind, rules, manifest, notes, document)
        except OSError:
            return ExportResult(
                "refused",
                ("INTX_DESTINATION_UNWRITABLE",),
                data={"kind": kind, "destination": str(dest)},
            )
        record = self._preview_record(kind, dest, export_id, fingerprint, digest, counts, actor)
        record["state"] = ix.STATE_WRITTEN
        try:
            ix.save_record(ix.export_folder_for(layout.root, rules), record, self._record_schema)
        except RECORD_ERRORS:
            return ExportResult(
                "refused", ("INTX_RECORD_INVALID",), data={"kind": kind, "export_id": export_id}
            )
        written = dict(record)
        written["state"] = ix.STATE_WRITTEN
        self._save_preview(written)
        return ExportResult(
            "written",
            ("INTX_EXPORTED",),
            plan_id=export_id,
            data={
                "export_id": export_id,
                "kind": kind,
                "destination": str(dest),
                "counts": counts,
                "manifest_fingerprint": digest,
            },
        )

    def support(self, *, dest: str = "", actor: str = DEFAULT_ACTOR) -> ExportResult:
        """The redacted support document: counts, states, codes, fingerprints."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None or self._record_schema is None:
            return ExportResult("refused", ("CONTRACT_MISSING",), data={})
        if self.broken():
            return ExportResult("refused", ("INTX_RECORD_INVALID",), data={})
        document = self._support_document()
        paths = [str(item["path"]) for item in self._notes()]
        problems = ix.redaction_problems(document, str(layout.root), paths)
        if problems:
            return ExportResult(
                "refused",
                ("INTX_RECORD_INVALID",),
                data={"redaction": list(problems)[:4]},
            )
        digest = ix.manifest_fingerprint(document)
        counts = self._counts(self._notes())
        if not dest:
            return ExportResult(
                "shown",
                ("INTX_REDACTED",),
                plan_id=digest[:16],
                data={"document": document, "document_fingerprint": digest, "counts": counts},
            )
        problem = ix.destination_problem(dest, layout.root)
        if problem == ix.DEST_REQUIRED:
            return ExportResult("refused", ("INTX_DESTINATION_REQUIRED",), data={})
        if problem == ix.DEST_INSIDE:
            return ExportResult("refused", ("INTX_DESTINATION_INSIDE",), data={"destination": dest})
        export_id = ix.export_id_for(ix.KIND_SUPPORT, dest, digest)
        durable = self._record(export_id)
        if durable is not None and str(durable["state"]) == ix.STATE_WRITTEN:
            return ExportResult(
                "replayed",
                ("INTX_REPLAYED", "INTX_REDACTED"),
                plan_id=export_id,
                data={"export_id": export_id, "destination": str(dest), "counts": counts},
            )
        manifest = ix.manifest_for(ix.KIND_SUPPORT, digest, counts, (), _stamps())
        try:
            self._write_bundle(Path(dest), ix.KIND_SUPPORT, rules, manifest, (), document)
        except OSError:
            return ExportResult(
                "refused", ("INTX_DESTINATION_UNWRITABLE",), data={"destination": str(dest)}
            )
        record = self._preview_record(
            ix.KIND_SUPPORT, dest, export_id, digest, digest, counts, actor
        )
        record["state"] = ix.STATE_WRITTEN
        try:
            ix.save_record(ix.export_folder_for(layout.root, rules), record, self._record_schema)
        except RECORD_ERRORS:
            return ExportResult("refused", ("INTX_RECORD_INVALID",), data={"export_id": export_id})
        return ExportResult(
            "written",
            ("INTX_EXPORTED", "INTX_REDACTED"),
            plan_id=export_id,
            data={"export_id": export_id, "destination": str(dest), "counts": counts},
        )

    # ------------------------------------------------------------------ internals

    def _cap(self) -> int:
        """The pinned note bound, tightened by an operator cap if configured."""
        rules = self._rules
        cap = rules.max_notes if rules is not None else 400
        try:
            extra = int(self.config.get_int("max_notes", 0))
        except CONFIG_ERRORS:
            extra = 0
        return min(cap, extra) if extra > 0 else cap

    def _notes(self) -> tuple[dict[str, Any], ...]:
        """The knowledge notes with their bytes, as the layout layer sees them."""
        layout = vault_layout(self._context)
        kmod = module_instance(self._context, "layout")
        if layout is None or kmod is None:
            return ()
        krules = kn.knowledge_rules(kmod.contract())
        rows: list[dict[str, Any]] = []
        for entry in kn.note_entries(layout, krules):
            path = str(entry["path"])
            source = layout.root / path
            if source.is_symlink():
                continue  # a link could point anywhere; only real notes leave the vault
            try:
                data = source.read_bytes()
            except OSError:
                continue
            rows.append({"path": path, "hash": str(entry["hash"]), "data": data})
        return tuple(rows)

    def _rows(self, notes: Sequence[Mapping[str, Any]]) -> tuple[dict[str, str], ...]:
        """The manifest rows: each note's path inside the bundle and its content hash."""
        layer = "wiki"
        return tuple(
            {
                "path": ix.note_relative(str(item["path"]), layer),
                "hash": str(item["hash"]),
            }
            for item in notes
        )

    def _counts(self, notes: Sequence[Mapping[str, Any]]) -> dict[str, int]:
        """The counts every export record carries, read from the layers that own them."""
        tiers = {"gold": 0, "silver": 0, "bronze": 0}
        stale = 0
        review = module_instance(self._context, "review")
        trust = module_instance(self._context, "trust")
        identity = module_instance(self._context, "identity")
        txn = module_instance(self._context, "txn")
        if trust is not None:
            report = trust.report()
            for row in list(report.data.get("notes", [])):
                tier = str(row.get("tier", ""))
                if tier in tiers:
                    tiers[tier] += 1
                if str(row.get("state", "")) == "stale":
                    stale += 1
        cases = len(list(review.cases())) if review is not None else 0
        transactions = len(list(txn.transactions())) if txn is not None else 0
        sources = len(list(identity.records())) if identity is not None else 0
        return {
            "notes": len(notes),
            "gold": tiers["gold"],
            "silver": tiers["silver"],
            "bronze": tiers["bronze"],
            "stale_tiers": stale,
            "sources": sources,
            "cases": cases,
            "transactions": transactions,
        }

    def _document(
        self,
        kind: str,
        notes: Sequence[Mapping[str, Any]],
        fingerprint: str,
        counts: Mapping[str, int],
    ) -> Mapping[str, Any] | None:
        """The per-export document, or nothing when it exceeds the pinned size bound."""
        rules = self._rules
        if rules is None:
            return None
        document: Mapping[str, Any]
        if kind == ix.KIND_PROVENANCE:
            document = self._provenance_document(notes, fingerprint)
        else:
            document = {"schema_version": "1", "kind": kind, "fingerprint": fingerprint}
        if len(json.dumps(dict(document))) > rules.max_document_chars:
            return None
        return document

    def _provenance_document(
        self, notes: Sequence[Mapping[str, Any]], fingerprint: str
    ) -> dict[str, Any]:
        """The four provenance legs per note, stated separately and never inferred."""
        trust = module_instance(self._context, "trust")
        identity = module_instance(self._context, "identity")
        known: dict[str, Mapping[str, Any]] = {}
        if identity is not None:
            for source in identity.records():
                known[str(getattr(source, "source_id", ""))] = {
                    "source_id": str(getattr(source, "source_id", "")),
                    "body_hash": str(getattr(source, "body_hash", "")),
                    "file_hash": str(getattr(source, "file_hash", "")),
                    "locator": str(getattr(source, "locator", "")),
                    "origin": str(getattr(source, "origin", "unknown")),
                }
        rows: list[dict[str, Any]] = []
        report = trust.report() if trust is not None else None
        by_path = {
            str(row.get("path", "")): row
            for row in list((report.data if report else {}).get("notes", []))
        }
        for item in notes:
            path = str(item["path"])
            state = by_path.get(path, {})
            provenance = dict(state.get("provenance", {}))
            source_ids = [str(value) for value in list(provenance.get("sources", ()))]
            rows.append(
                {
                    "path": path,
                    "hash": str(item["hash"]),
                    "tier": str(state.get("tier", "bronze")),
                    "tier_state": str(state.get("state", "defaulted")),
                    "origin": str(provenance.get("origin", "unknown")),
                    "sources": [known.get(value, {"source_id": value}) for value in source_ids],
                    "verification": [
                        dict(entry) for entry in list(provenance.get("verification", ()))
                    ],
                    "ledger": [str(value) for value in list(provenance.get("ledger", ()))],
                }
            )
        return {
            "schema_version": "1",
            "kind": ix.KIND_PROVENANCE,
            "fingerprint": fingerprint,
            "notes": rows,
            "stamps": _stamps(),
        }

    def _support_document(self) -> dict[str, Any]:
        """Counts, states, codes, and fingerprints only. Never bodies, paths, or secrets."""
        review = module_instance(self._context, "review")
        trust = module_instance(self._context, "trust")
        txn = module_instance(self._context, "txn")
        report = trust.report() if trust is not None else None
        by_tier = {"gold": 0, "silver": 0, "bronze": 0, "unknown": 0}
        by_state: dict[str, int] = {}
        for row in list((report.data if report else {}).get("notes", [])):
            tier = str(row.get("tier", "unknown"))
            by_tier[tier] = int(by_tier.get(tier, 0)) + 1
            state = str(row.get("state", "unknown"))
            by_state[state] = int(by_state.get(state, 0)) + 1
        kinds: dict[str, int] = {}
        states: dict[str, int] = {}
        for case in list(review.cases()) if review is not None else ():
            kind = str(getattr(case, "kind", "unknown"))
            kinds[kind] = int(kinds.get(kind, 0)) + 1
            state = str(getattr(case, "state", "unknown"))
            states[state] = int(states.get(state, 0)) + 1
        verdicts: dict[str, int] = {}
        codes: dict[str, int] = {}
        interrupted = 0
        total = 0
        if txn is not None:
            total = len(list(txn.transactions()))
            interrupted = len(list(txn.interrupted()))
            for receipt in list(txn.receipts()):
                verdict = str(getattr(receipt, "verdict", "unknown"))
                verdicts[verdict] = int(verdicts.get(verdict, 0)) + 1
                for code in list(getattr(receipt, "reason_codes", ())):
                    codes[str(code)] = int(codes.get(str(code), 0)) + 1
        report_bundle = bundle_report(self._context)
        return {
            "schema_version": "1",
            "kind": ix.KIND_SUPPORT,
            "stamps": _stamps(),
            "contract_bundle": str(getattr(report_bundle, "fingerprint", "")),
            "notes_by_tier": {key: by_tier[key] for key in sorted(by_tier)},
            "tier_states": {key: by_state[key] for key in sorted(by_state)},
            "cases_by_kind": {key: kinds[key] for key in sorted(kinds)},
            "case_states": {key: states[key] for key in sorted(states)},
            "transactions": {"total": total, "interrupted": interrupted},
            "receipts_by_verdict": {key: verdicts[key] for key in sorted(verdicts)},
            "reason_codes": {key: codes[key] for key in sorted(codes)},
            "modules": {"loaded": len(self._module_names()), "failed": 0},
        }

    def _module_names(self) -> tuple[str, ...]:
        """The loaded module names, for a count only."""
        if self._context is None:
            return ()
        registry = getattr(self._context, "registry", None)
        if registry is None:
            return ()
        return tuple(str(name) for name in registry.names())

    def _preview_record(
        self,
        kind: str,
        dest: str,
        export_id: str,
        fingerprint: str,
        digest: str,
        counts: Mapping[str, int],
        actor: str = DEFAULT_ACTOR,
    ) -> dict[str, Any]:
        """The record shape shared by a disposable preview and a durable export."""
        return {
            "schema_version": "1",
            "export_id": export_id,
            "kind": kind,
            "destination": str(dest),
            "manifest_fingerprint": digest,
            "fingerprint": fingerprint,
            "counts": dict(counts),
            "state": ix.STATE_PREVIEWED,
            "actor": actor_of(actor),
            "stamps": _stamps(),
        }

    def _save_preview(self, record: Mapping[str, Any]) -> None:
        """Write one disposable preview record."""
        folder = self.preview_folder()
        folder.mkdir(parents=True, exist_ok=True)
        path = id_path(folder, str(record["export_id"]))
        atomic_write_text(path, json.dumps(dict(record), indent=2, sort_keys=True))

    def _preview(self, export_id: str) -> Mapping[str, Any] | None:
        """Read one preview record by plan id."""
        path = id_path(self.preview_folder(), export_id)
        if not path.is_file():
            return None
        try:
            payload = json_loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return payload if isinstance(payload, dict) else None

    def _record(self, export_id: str) -> Mapping[str, Any] | None:
        """Read one durable export record by id."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None:
            return None
        return ix.load_record(ix.export_folder_for(layout.root, rules), export_id)

    def _write_bundle(
        self,
        destination: Path,
        kind: str,
        rules: ix.InterchangeRules,
        manifest: Mapping[str, Any],
        notes: Sequence[Mapping[str, Any]],
        document: Mapping[str, Any] | None,
    ) -> None:
        """Write the bundle outside the vault: manifest, notes, and the kind's document."""
        destination.mkdir(parents=True, exist_ok=True)
        atomic_write_text(
            destination / rules.manifest_name,
            json.dumps(dict(manifest), indent=2, sort_keys=True) + chr(10),
        )
        if kind == ix.KIND_KNOWLEDGE:
            layer = "wiki"
            wanted: set[Path] = set()
            for item in notes:
                relative = ix.note_relative(str(item["path"]), layer)
                target = destination / rules.notes_folder / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                atomic_write_bytes(target, bytes(item["data"]))
                wanted.add(target.resolve())
            # The notes folder mirrors the knowledge layer; a deleted note must not linger in it.
            for stale in (destination / rules.notes_folder).rglob("*"):
                if stale.is_file() and stale.resolve() not in wanted:
                    stale.unlink()
        elif kind == ix.KIND_PROVENANCE and document is not None:
            atomic_write_text(
                destination / rules.provenance_name,
                json.dumps(dict(document), indent=2, sort_keys=True) + chr(10),
            )
        elif kind == ix.KIND_SUPPORT and document is not None:
            atomic_write_text(
                destination / rules.support_name,
                json.dumps(dict(document), indent=2, sort_keys=True) + chr(10),
            )

    # ------------------------------------------------------------------ hooks

    def diagnostics(self) -> tuple[DiagnosticCheck, ...]:
        """Report the export posture, stale previews, and broken records."""
        rules = self._rules
        if rules is None:
            return (
                DiagnosticCheck(
                    name="interchange-contract",
                    message="the interchange contract is unreadable",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Restore contracts/interchange.json and re-pin the bundle.",
                    module=self.name,
                ),
            )
        checks: list[DiagnosticCheck] = []
        broken = self.broken()
        if broken:
            checks.append(
                DiagnosticCheck(
                    name="interchange-records",
                    message="export records break their contract: " + ", ".join(broken),
                    severity=DiagnosticSeverity.ERROR,
                    hint="Report it: the export ledger is a contract failure.",
                    module=self.name,
                )
            )
        rows = [dict(item) for item in self.records()]
        stale = [str(item["export_id"]) for item in rows if str(item["state"]) == ix.STATE_STALE]
        if stale:
            checks.append(
                DiagnosticCheck(
                    name="interchange-stale",
                    message=(
                        "export previews went stale against the knowledge layer: "
                        + ", ".join(stale)
                    ),
                    severity=DiagnosticSeverity.WARNING,
                    hint="Preview again; the manifest is recomputed from live notes.",
                    module=self.name,
                )
            )
        checks.append(
            DiagnosticCheck(
                name="interchange-posture",
                message=(
                    str(len(rows))
                    + " export(s) on record; interchange writes only outside the vault"
                ),
                severity=DiagnosticSeverity.INFO,
                hint="Nothing is imported: exported knowledge re-enters through capture.",
                module=self.name,
            )
        )
        return tuple(checks)

    def health(self) -> dict[str, Any]:
        """Extend the lifecycle block with what an operator needs about exports."""
        rows = [dict(item) for item in self.records()]
        return {
            "exports": len(rows),
            "written": len([item for item in rows if str(item["state"]) == ix.STATE_WRITTEN]),
            "stale": len([item for item in rows if str(item["state"]) == ix.STATE_STALE]),
            "broken": len(self.broken()),
        }

    def register_cli(self, surface: CliSurface) -> None:
        """Publish kdx interchange."""
        surface.add_command(
            CliCommand(
                name="interchange",
                outcome_codes=OUTCOME_CODES,
                help=(
                    "Interchange: export-only knowledge and provenance bundles outside the "
                    "vault, behind a zero-write preview and its exact plan id."
                ),
                module_name=self.name,
                subcommands=(
                    CliCommand(
                        name="status",
                        help="Report the export posture and the pinned bounds.",
                        module_name=self.name,
                        handler=_interchange_status_command,
                        args=_json_args(),
                    ),
                    CliCommand(
                        name="knowledge",
                        help="Preview or write the knowledge interchange bundle.",
                        module_name=self.name,
                        handler=_interchange_knowledge_command,
                        args=_export_args(),
                    ),
                    CliCommand(
                        name="provenance",
                        help="Preview or write the provenance export.",
                        module_name=self.name,
                        handler=_interchange_provenance_command,
                        args=_export_args(),
                    ),
                    CliCommand(
                        name="support",
                        help="Answer or write the redacted support document.",
                        module_name=self.name,
                        handler=_interchange_support_command,
                        args=_export_args(),
                    ),
                    CliCommand(
                        name="exports",
                        help="Read the durable export ledger.",
                        module_name=self.name,
                        handler=_interchange_exports_command,
                        args=_json_args(),
                    ),
                ),
            )
        )


def actor_of(actor: str) -> str:
    """An actor is recorded, and unknown when it cannot be proved."""
    return actor or "unknown"


def _stamps() -> dict[str, str]:
    """Every durable record carries the kit, schema, protocol, and policy versions."""
    from assay_wiki.version import stamps

    return dict(stamps())


def _module(request: CliRequest) -> Any:
    """Return the interchange module through the registry, or None."""
    return module_instance(request.context, "interchange")


def _outcome(
    request: CliRequest, verdict: str, band: int, codes: tuple[str, ...], data: Mapping[str, Any]
) -> int:
    """Render one interchange outcome in the shared envelope."""
    registry = reason_registry(request.context)
    details = tuple(detail_or_plain(registry, code) for code in codes)
    return emit(
        Outcome(verdict=verdict, band=band, details=details, data=dict(data)),
        as_json=bool(request.flag("as_json")),
    )


def _missing(request: CliRequest) -> int:
    """Answer when the module is not loaded."""
    return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})


def _interchange_status_command(request: CliRequest) -> int:
    """Report the export posture."""
    module = _module(request)
    if module is None:
        return _missing(request)
    status = module.status()
    kind = str(status["kind"])
    return _outcome(request, kind, READ_CODES[kind], tuple(status["codes"]), dict(status["data"]))


def _interchange_knowledge_command(request: CliRequest) -> int:
    """Preview or write the knowledge bundle."""
    module = _module(request)
    if module is None:
        return _missing(request)
    result = module.export(
        ix.KIND_KNOWLEDGE,
        dest=str(request.option("dest", "")),
        plan_id=str(request.option("plan_id", "")),
        actor=acting_user(request, DEFAULT_ACTOR),
    )
    return _outcome(request, result.kind, EXPORT_CODES[result.kind], result.codes, result.data)


def _interchange_provenance_command(request: CliRequest) -> int:
    """Preview or write the provenance export."""
    module = _module(request)
    if module is None:
        return _missing(request)
    result = module.export(
        ix.KIND_PROVENANCE,
        dest=str(request.option("dest", "")),
        plan_id=str(request.option("plan_id", "")),
        actor=acting_user(request, DEFAULT_ACTOR),
    )
    return _outcome(request, result.kind, EXPORT_CODES[result.kind], result.codes, result.data)


def _interchange_support_command(request: CliRequest) -> int:
    """Answer or write the redacted support document."""
    module = _module(request)
    if module is None:
        return _missing(request)
    result = module.support(
        dest=str(request.option("dest", "")), actor=acting_user(request, DEFAULT_ACTOR)
    )
    return _outcome(request, result.kind, EXPORT_CODES[result.kind], result.codes, result.data)


def _interchange_exports_command(request: CliRequest) -> int:
    """Read the export ledger."""
    module = _module(request)
    if module is None:
        return _missing(request)
    report = module.exports()
    kind = str(report["kind"])
    return _outcome(request, kind, READ_CODES[kind], tuple(report["codes"]), dict(report["data"]))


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


def _export_args() -> tuple[CliArgument, ...]:
    """The destination, the plan id from its preview, and the actor."""
    return (
        *_json_args(),
        CliArgument(
            ("--dest",),
            dest="dest",
            metavar="PATH",
            help="the destination outside the vault",
            type="str",
            default="",
        ),
        CliArgument(
            ("--plan-id",),
            dest="plan_id",
            metavar="PLAN_ID",
            help="the exact plan id from the preview; without it nothing is written",
            type="str",
            default="",
        ),
        CliArgument(
            ("--actor",),
            dest="actor",
            metavar="NAME",
            help="who is exporting",
            type="str",
            default=DEFAULT_ACTOR,
        ),
    )


MODULE = InterchangeModule()
