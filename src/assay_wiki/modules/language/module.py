"""language: the canonical-language posture, derived translations, a reviewed switch.

English is the default canonical language of authored knowledge, switchable per vault; captured
sources keep the language they arrived in. A translation is a projection: model-attributed,
marked derived, bound to the note hash and the glossary fingerprint it was rendered under. A
language switch is a reviewed migration behind a plan id, and the kit never edits configuration
itself. The layer is dormant by default: disabled, it is not loaded and does zero work.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
from collections.abc import Mapping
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
from assay_wiki.domain import knowledge as kn
from assay_wiki.domain import language as lg
from assay_wiki.domain.actors import acting_user, may_read_host_files
from assay_wiki.domain.cases import CaseBase, Evidence
from assay_wiki.domain.fsio import atomic_write_bytes, atomic_write_text
from assay_wiki.domain.ids import NEVER_THERE, id_path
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
NO_TEXT: str = ""
LIST_ACTION: str = "list"

EMITTED_CODES: tuple[str, ...] = lg.EMITTED_CODES

STATUS_CODES: Mapping[str, int] = {
    "ok": int(ExitBand.DONE),
    "empty": 10,
    "refused": int(ExitBand.VALIDATION_FAILED),
}
READ_CODES: Mapping[str, int] = {
    "listed": int(ExitBand.DONE),
    "empty": 10,
    "refused": int(ExitBand.VALIDATION_FAILED),
}
TRANSLATE_CODES: Mapping[str, int] = {
    "translated": int(ExitBand.DONE),
    "nothing": 10,
    "refused": int(ExitBand.VALIDATION_FAILED),
}
GLOSSARY_CODES: Mapping[str, int] = {
    "applied": int(ExitBand.DONE),
    "nothing": 10,
    "refused": int(ExitBand.VALIDATION_FAILED),
}
SWITCH_CODES: Mapping[str, int] = {
    "queued": int(ExitBand.QUEUED),
    "nothing": 10,
    "refused": int(ExitBand.VALIDATION_FAILED),
}
APPLY_CODES: Mapping[str, int] = {
    "applied": int(ExitBand.DONE),
    "replayed": 10,
    "held": int(ExitBand.QUEUED),
    "stale": int(ExitBand.STALE),
    "refused": int(ExitBand.VALIDATION_FAILED),
}


@dataclass(frozen=True, slots=True)
class TranslationResult:
    """What one rendering did, with the projection it wrote."""

    kind: str
    codes: tuple[str, ...]
    translation_id: str = ""
    data: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class GlossaryResult:
    """What one glossary edit did."""

    kind: str
    codes: tuple[str, ...]
    entry_id: str = ""
    data: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class SwitchResult:
    """What a migration preview or apply did, with the ids that bind it."""

    kind: str
    codes: tuple[str, ...]
    plan_id: str = ""
    case_id: str = ""
    migration_id: str = ""
    data: Mapping[str, Any] = field(default_factory=dict)


class LanguageModule(Module):
    """Canonical language, derived renderings, the glossary, and a reviewed switch."""

    name = "language"
    description = (
        "Canonical-language posture, model-attributed translation projections, a glossary that "
        "keeps terminology consistent, and a language switch as a reviewed migration."
    )
    version = "0.8.1"

    def __init__(self) -> None:
        super().__init__()
        self._context: CoreContext | None = None
        self._rules: lg.LanguageRules | None = None
        self._translation_schema: Mapping[str, Any] | None = None
        self._glossary_schema: Mapping[str, Any] | None = None
        self._migration_schema: Mapping[str, Any] | None = None

    def init(self, context: CoreContext) -> None:
        super().init(context)
        self._context = context
        self._rules = None
        self._translation_schema = None
        self._glossary_schema = None
        self._migration_schema = None
        contract_dir = contract_dir_of(context)
        if contract_dir is not None:
            self._rules = lg.language_rules(contract_dir)
            self._translation_schema = load_schema(contract_dir, lg.TRANSLATION_SCHEMA)
            self._glossary_schema = load_schema(contract_dir, lg.GLOSSARY_SCHEMA)
            self._migration_schema = load_schema(contract_dir, lg.MIGRATION_SCHEMA)

    def on_config_reload(self, config: ScopedConfig) -> None:
        self.init(self.require_context())

    def config_schema(self) -> ConfigSchema:
        """The one switch this module reads: the vault canonical language."""
        return ConfigSchema(
            module=self.name,
            fields=(
                ConfigField(
                    "canonical",
                    ConfigKind.STR,
                    "en",
                    description="the canonical language of authored knowledge",
                ),
            ),
        )

    def rules(self) -> lg.LanguageRules | None:
        """The pinned language contract."""
        return self._rules

    def set_rules(self, rules: lg.LanguageRules | None) -> None:
        """Swap the contract view, so a published bound can be exercised in tests."""
        self._rules = rules

    def folder(self) -> Path:
        """The durable projection ledger."""
        layout = vault_layout(self._context)
        rules = self._rules
        if layout is None or rules is None:
            return Path(NEVER_THERE)
        return lg.record_folder_for(layout.root, rules)

    # ------------------------------------------------------------------ posture

    def canonical(self) -> str:
        """The configured canonical language, as configuration states it."""
        rules = self._rules
        default = rules.canonical_default if rules else "en"
        try:
            value = self.config.get("canonical", default)
        except CONFIG_ERRORS:
            return default
        return str(value or default)

    def canonical_allowed(self) -> bool:
        """Whether the configured canonical language is one the contract allows."""
        rules = self._rules
        return bool(rules and self.canonical() in rules.allowed_languages)

    def status(self) -> Mapping[str, Any]:
        """What the language layer currently is, and what it holds."""
        rules = self._rules
        if rules is None:
            return {"kind": "refused", "codes": ("CONTRACT_MISSING",), "data": {}}
        if not self.canonical_allowed():
            return {
                "kind": "refused",
                "codes": ("LANG_CANONICAL_UNKNOWN",),
                "data": {
                    "canonical": self.canonical(),
                    "allowed": list(rules.allowed_languages),
                },
            }
        report = self.report()
        data = dict(report["data"])
        data["canonical"] = self.canonical()
        data["allowed"] = list(rules.allowed_languages)
        data["editorial_language"] = self._editorial_language()
        empty = not (
            data["projections"] or data["glossary"] or data["migrations"] or data["foreign_sources"]
        )
        kind = "empty" if empty else "ok"
        codes = ("LANG_NOTHING_TO_SHOW",) if empty else tuple(report["codes"])
        return {"kind": kind, "codes": codes, "data": data}

    def report(self) -> Mapping[str, Any]:
        """Every projection with its effective state, plus what the glossary and ledger hold."""
        rules = self._rules
        if rules is None:
            return {"codes": ("CONTRACT_MISSING",), "data": {}, "projections": ()}
        live = {str(item["path"]): str(item["hash"]) for item in self._notes()[0]}
        fingerprint = lg.glossary_fingerprint(self._glossary_entries())
        rows: list[dict[str, Any]] = []
        codes: list[str] = []
        for record in self._projection_records():
            state = self._effective_state(record, live, fingerprint, self.canonical())
            row = {
                "translation_id": str(record["translation_id"]),
                "path": str(record["path"]),
                "language": str(record["language"]),
                "base_hash": str(record["base_hash"]),
                "model": dict(record["model"]),
                "state": state,
            }
            rows.append(row)
            if state == lg.STATE_STALE and "LANG_TRANSLATION_STALE" not in codes:
                codes.append("LANG_TRANSLATION_STALE")
        foreign = self.sources()
        if foreign and "LANG_SOURCE_FOREIGN" not in codes:
            codes.append("LANG_SOURCE_FOREIGN")
        if not self.canonical_allowed() and "LANG_CANONICAL_UNKNOWN" not in codes:
            codes.append("LANG_CANONICAL_UNKNOWN")
        return {
            "codes": tuple(codes),
            "data": {
                "projections": rows,
                "glossary": list(self._glossary_entries()),
                "migrations": list(self.migrations()),
                "foreign_sources": list(foreign),
                "total": len(rows),
            },
            "projections": tuple(rows),
        }

    def sources(self) -> tuple[Mapping[str, Any], ...]:
        """Captured sources whose language differs from canonical, and how they route."""
        rules = self._rules
        identity = module_instance(self._context, "identity")
        if rules is None or identity is None:
            return ()
        canonical = self.canonical()
        rows: list[Mapping[str, Any]] = []
        for record in identity.records():
            language = getattr(record, "language", None)
            where = str(getattr(record, "locator", ""))
            if not language:
                continue
            route = lg.route_for(canonical, str(language))
            if route == lg.ROUTE_DIRECT:
                continue
            rows.append(
                {
                    "source_id": str(getattr(record, "source_id", "")),
                    "locator": where,
                    "language": str(language),
                    "route": route,
                }
            )
        return tuple(rows)

    def projections(self) -> tuple[Mapping[str, Any], ...]:
        """The durable projection records that satisfy their contract."""
        return self._projection_records()

    def migrations(self) -> tuple[Mapping[str, Any], ...]:
        """The recorded reviewed language migrations."""
        rules = self._rules
        layout = vault_layout(self._context)
        schema = self._migration_schema
        if rules is None or layout is None or schema is None:
            return ()
        found, _broken = lg.read_records(
            lg.migration_folder_for(layout.root, rules), schema, rules.migration_prefix + "*.json"
        )
        return found

    def glossary(self) -> tuple[Mapping[str, Any], ...]:
        """The durable glossary entries."""
        return self._glossary_entries()

    def broken(self) -> tuple[str, ...]:
        """Ledger files that broke their pinned schema."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None:
            return ()
        broken: list[str] = []
        for folder, schema, pattern in self._ledgers(layout.root, rules):
            _found, bad = lg.read_records(folder, schema, pattern)
            broken.extend(bad)
        return tuple(broken)

    # ------------------------------------------------------------------ actions

    def translate(
        self,
        path: str,
        into: str,
        *,
        text: str = NO_TEXT,
        model: str = "",
        model_version: str = "",
        invoker: str = "",
        actor: str = DEFAULT_ACTOR,
    ) -> TranslationResult:
        """Render one note into another language, recording the model that produced it."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None:
            return TranslationResult("refused", ("CONTRACT_MISSING",), data={"path": path})
        if not self.canonical_allowed():
            return TranslationResult(
                "refused", ("LANG_CANONICAL_UNKNOWN",), data={"canonical": self.canonical()}
            )
        if into not in rules.allowed_languages:
            return TranslationResult(
                "refused",
                ("LANG_TARGET_UNKNOWN",),
                data={"language": into, "allowed": list(rules.allowed_languages)},
            )
        entries, _krules = self._notes()
        live = {str(item["path"]): str(item["hash"]) for item in entries}
        if path not in live:
            return TranslationResult("refused", ("LANG_NOTE_ABSENT",), data={"path": path})
        problem = self._model_problem(model, model_version, rules)
        if problem:
            return TranslationResult("refused", (problem,), data={"path": path})
        if not text.strip():
            return TranslationResult("refused", ("LANG_MODEL_REQUIRED",), data={"path": path})
        base_hash = live[path]
        for record in self._projection_records():
            if (
                str(record["path"]) == path
                and str(record["language"]) == into
                and str(record["base_hash"]) == base_hash
                and str(record["state"]) != lg.STATE_SUPERSEDED
            ):
                return TranslationResult(
                    "nothing",
                    ("LANG_SAME_LANGUAGE",),
                    translation_id=str(record["translation_id"]),
                    data={"path": path, "language": into, "base_hash": base_hash},
                )
        source = self._note_text(layout.root, path)
        glossary = self._glossary_entries()
        offenders = lg.glossary_violations(glossary, into, source, text)
        if offenders:
            return TranslationResult(
                "refused",
                ("LANG_GLOSSARY_CONFLICT",),
                data={"path": path, "language": into, "terms": list(offenders)},
            )
        record = {
            "schema_version": "1",
            "translation_id": lg.translation_id_for(rules, path, into, base_hash),
            "path": path,
            "language": into,
            "base_hash": base_hash,
            "body_hash": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "model": {"name": model, "version": model_version},
            "glossary_fingerprint": lg.glossary_fingerprint(glossary),
            "invoker": invoker or actor or "unknown",
            "derived": True,
            "state": lg.STATE_CURRENT,
            "stamps": _stamps(),
        }
        target = layout.root / lg.projection_path_for(rules, into, path)
        try:
            prior = target.read_bytes() if target.is_file() else None
        except OSError:
            prior = None
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(target, text)
            lg.save_record(
                lg.record_folder_for(layout.root, rules),
                record,
                self._translation_schema or {},
                "translation_id",
                "translation",
            )
        except RECORD_ERRORS:
            # Put back the projection that was valid before this attempt; never delete it.
            with contextlib.suppress(OSError):
                if prior is None:
                    target.unlink(missing_ok=True)
                else:
                    atomic_write_bytes(target, prior)
            return TranslationResult("refused", ("LANG_RECORD_INVALID",), data={"path": path})
        return TranslationResult(
            "translated",
            ("LANG_TRANSLATED",),
            translation_id=str(record["translation_id"]),
            data={
                "translation_id": str(record["translation_id"]),
                "path": path,
                "language": into,
                "projection": lg.projection_path_for(rules, into, path),
                "base_hash": base_hash,
                "model": model,
                "model_version": model_version,
            },
        )

    def glossary_add(
        self, term: str, terms: Mapping[str, str], *, actor: str = DEFAULT_ACTOR
    ) -> GlossaryResult:
        """Fix one term's translation, so terminology stays consistent across runs."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None:
            return GlossaryResult("refused", ("CONTRACT_MISSING",), data={"term": term})
        low, high = rules.term_bounds
        if not low <= len(term) <= high:
            return GlossaryResult(
                "refused", ("LANG_GLOSSARY_INVALID",), data={"term": term, "bounds": [low, high]}
            )
        cleaned = {
            str(key): str(value)
            for key, value in terms.items()
            if re.fullmatch(r"[a-z]{2}", str(key))
        }
        if (
            len(cleaned) < 2
            or any(key not in rules.allowed_languages for key in cleaned)
            or any(not low <= len(value) <= high for value in cleaned.values())
        ):
            return GlossaryResult(
                "refused",
                ("LANG_GLOSSARY_INVALID",),
                data={"term": term, "allowed": list(rules.allowed_languages)},
            )
        for item in self._glossary_entries():
            if str(item["term"]).casefold() == term.casefold():
                return GlossaryResult(
                    "refused",
                    ("LANG_GLOSSARY_DUPLICATE",),
                    entry_id=str(item["entry_id"]),
                    data={"term": term, "entry_id": str(item["entry_id"])},
                )
        record = {
            "schema_version": "1",
            "entry_id": lg.glossary_id_for(rules, term),
            "term": term,
            "terms": dict(cleaned),
            "actor": actor or "unknown",
            "stamps": _stamps(),
        }
        try:
            lg.save_record(
                lg.glossary_folder_for(layout.root, rules),
                record,
                self._glossary_schema or {},
                "entry_id",
                "glossary",
            )
        except RECORD_ERRORS:
            return GlossaryResult("refused", ("LANG_GLOSSARY_INVALID",), data={"term": term})
        return GlossaryResult(
            "applied",
            ("LANG_GLOSSARY_CURRENT",),
            entry_id=str(record["entry_id"]),
            data={"entry_id": str(record["entry_id"]), "term": term, "terms": dict(cleaned)},
        )

    def glossary_remove(self, term: str, *, actor: str = DEFAULT_ACTOR) -> GlossaryResult:
        """Release one glossary term; renderings made under it go stale."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None:
            return GlossaryResult("refused", ("CONTRACT_MISSING",), data={"term": term})
        folder = lg.glossary_folder_for(layout.root, rules)
        for item in self._glossary_entries():
            if str(item["term"]).casefold() != term.casefold():
                continue
            (id_path(folder, str(item["entry_id"]))).unlink(missing_ok=True)
            return GlossaryResult(
                "applied",
                ("LANG_GLOSSARY_CURRENT",),
                entry_id=str(item["entry_id"]),
                data={
                    "entry_id": str(item["entry_id"]),
                    "term": term,
                    "actor": actor or "unknown",
                },
            )
        return GlossaryResult("nothing", ("LANG_GLOSSARY_UNKNOWN",), data={"term": term})

    def switch(self, to: str, *, actor: str = DEFAULT_ACTOR) -> SwitchResult:
        """Preview a canonical-language migration and open its Review case."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None:
            return SwitchResult("refused", ("CONTRACT_MISSING",), data={"to": to})
        if not self.canonical_allowed():
            return SwitchResult(
                "refused", ("LANG_CANONICAL_UNKNOWN",), data={"canonical": self.canonical()}
            )
        if to not in rules.allowed_languages:
            return SwitchResult(
                "refused",
                ("LANG_TARGET_UNKNOWN",),
                data={"language": to, "allowed": list(rules.allowed_languages)},
            )
        current = self.canonical()
        if to == current:
            return SwitchResult(
                "nothing", ("LANG_CANONICAL_CURRENT",), data={"canonical": current, "to": to}
            )
        entries, _krules = self._notes()
        if len(entries) > rules.max_notes_per_plan:
            self._hold_case(
                rules,
                current + "->" + to,
                "LANG_SCOPE_EXCEEDED",
                {"limit": rules.max_notes_per_plan, "notes": len(entries)},
            )
            return SwitchResult(
                "refused",
                ("LANG_SCOPE_EXCEEDED",),
                data={"limit": rules.max_notes_per_plan, "notes": len(entries)},
            )
        rows = [{"path": str(item["path"]), "hash": str(item["hash"])} for item in entries]
        # The migrations already recorded are part of what the plan saw: en -> de -> en -> de is
        # three different decisions, not one that replays.
        plan_id = lg.plan_id_for(
            [current, to, str(len(self.migrations())), *[str(item["hash"]) for item in entries]]
        )
        case_id = self._open_case(
            rules,
            current + "->" + to,
            "LANG_SWITCH_QUEUED",
            {"from": current, "to": to, "notes": len(rows)},
        )
        lg.save_plan(
            lg.plan_folder_for(layout.root, rules),
            plan_id,
            {
                "plan_id": plan_id,
                "from_language": current,
                "to_language": to,
                "case_id": case_id,
                "notes": rows,
                "actor": actor,
            },
        )
        return SwitchResult(
            "queued",
            ("LANG_SWITCH_QUEUED",),
            plan_id=plan_id,
            case_id=case_id,
            data={
                "plan_id": plan_id,
                "case_id": case_id,
                "from_language": current,
                "to_language": to,
                "notes": len(rows),
            },
        )

    def switch_apply(self, plan_id: str, *, actor: str = DEFAULT_ACTOR) -> SwitchResult:
        """Record the migration a reviewed plan named, and mark what it supersedes."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None:
            return SwitchResult("refused", ("CONTRACT_MISSING",), data={"plan_id": plan_id})
        plan = lg.load_plan(lg.plan_folder_for(layout.root, rules), plan_id)
        if plan is None:
            return SwitchResult("refused", ("LANG_PLAN_UNKNOWN",), data={"plan_id": plan_id})
        migration_id = lg.migration_id_for(rules, plan_id)
        for item in self.migrations():
            if str(item["migration_id"]) == migration_id:
                return SwitchResult(
                    "replayed",
                    ("LANG_SWITCH_REPLAYED",),
                    plan_id=plan_id,
                    migration_id=migration_id,
                    data={"plan_id": plan_id, "migration_id": migration_id},
                )
        case_id = str(plan.get("case_id", ""))
        review = module_instance(self._context, "review")
        case = review.case(case_id) if review is not None else None
        if case is None:
            return SwitchResult("refused", ("LANG_PLAN_UNKNOWN",), data={"case_id": case_id})
        consent = review.authorized_decision(case_id) if review is not None else None
        if consent is None:
            return SwitchResult(
                "held",
                ("LANG_SWITCH_HELD",),
                plan_id=plan_id,
                case_id=case_id,
                data={"plan_id": plan_id, "case_id": case_id},
            )
        live = {str(item["path"]): str(item["hash"]) for item in self._notes()[0]}
        planned = {str(item["path"]): str(item["hash"]) for item in plan.get("notes", ())}
        if live != planned:
            return SwitchResult(
                "stale",
                ("LANG_PLAN_STALE",),
                plan_id=plan_id,
                case_id=case_id,
                data={
                    "plan_id": plan_id,
                    "added": sorted(set(live) - set(planned)),
                    "removed": sorted(set(planned) - set(live)),
                    "changed": sorted(
                        key for key in set(live) & set(planned) if live[key] != planned[key]
                    ),
                },
            )
        to = str(plan["to_language"])
        if self.canonical() != to:
            return SwitchResult(
                "stale",
                ("LANG_SWITCH_CONFIG_DIVERGED",),
                plan_id=plan_id,
                case_id=case_id,
                data={"plan_id": plan_id, "configured": self.canonical(), "to": to},
            )
        record = {
            "schema_version": "1",
            "migration_id": migration_id,
            "plan_id": plan_id,
            "from_language": str(plan["from_language"]),
            "to_language": to,
            "case_id": case_id,
            "decision_id": str(consent.decision_id),
            "notes": len(planned),
            "actor": actor or str(plan.get("actor", "")) or "unknown",
            "stamps": _stamps(),
        }
        try:
            lg.save_record(
                lg.migration_folder_for(layout.root, rules),
                record,
                self._migration_schema or {},
                "migration_id",
                "migration",
            )
        except RECORD_ERRORS:
            return SwitchResult("refused", ("LANG_RECORD_INVALID",), data={"plan_id": plan_id})
        superseded = self._mark_superseded(rules, str(plan["from_language"]))
        return SwitchResult(
            "applied",
            ("LANG_SWITCH_APPLIED",),
            plan_id=plan_id,
            case_id=case_id,
            migration_id=migration_id,
            data={
                "plan_id": plan_id,
                "migration_id": migration_id,
                "from_language": record["from_language"],
                "to_language": to,
                "superseded": superseded,
                "notes": len(planned),
            },
        )

    # ------------------------------------------------------------------ internals

    def _ledgers(
        self, root: Path, rules: lg.LanguageRules
    ) -> tuple[tuple[Path, Mapping[str, Any], str], ...]:
        """Every durable language ledger, with the pattern its records answer to."""
        out: list[tuple[Path, Mapping[str, Any], str]] = []
        if self._translation_schema is not None:
            out.append(
                (
                    lg.record_folder_for(root, rules),
                    self._translation_schema,
                    rules.translation_prefix + "*.json",
                )
            )
        if self._glossary_schema is not None:
            out.append(
                (
                    lg.glossary_folder_for(root, rules),
                    self._glossary_schema,
                    rules.glossary_prefix + "*.json",
                )
            )
        if self._migration_schema is not None:
            out.append(
                (
                    lg.migration_folder_for(root, rules),
                    self._migration_schema,
                    rules.migration_prefix + "*.json",
                )
            )
        return tuple(out)

    def _projection_records(self) -> tuple[Mapping[str, Any], ...]:
        """The readable projection records."""
        rules = self._rules
        layout = vault_layout(self._context)
        schema = self._translation_schema
        if rules is None or layout is None or schema is None:
            return ()
        found, _broken = lg.read_records(
            lg.record_folder_for(layout.root, rules), schema, rules.translation_prefix + "*.json"
        )
        return found

    def _glossary_entries(self) -> tuple[Mapping[str, Any], ...]:
        """The readable glossary entries."""
        rules = self._rules
        layout = vault_layout(self._context)
        schema = self._glossary_schema
        if rules is None or layout is None or schema is None:
            return ()
        found, _broken = lg.read_records(
            lg.glossary_folder_for(layout.root, rules), schema, rules.glossary_prefix + "*.json"
        )
        return found

    def _effective_state(
        self, record: Mapping[str, Any], live: Mapping[str, str], fingerprint: str, canonical: str
    ) -> str:
        """Recompute what a projection is now, without rewriting it."""
        if str(record["state"]) == lg.STATE_SUPERSEDED:
            return lg.STATE_SUPERSEDED
        path = str(record["path"])
        if path not in live:
            return lg.STATE_RETIRED
        if (
            live[path] != str(record["base_hash"])
            or str(record["glossary_fingerprint"]) != fingerprint
        ):
            return lg.STATE_STALE
        del canonical
        return lg.STATE_CURRENT

    def _mark_superseded(self, rules: lg.LanguageRules, language: str) -> int:
        """Mark the renderings of a language that is no longer canonical."""
        layout = vault_layout(self._context)
        if layout is None or self._translation_schema is None:
            return 0
        folder = lg.record_folder_for(layout.root, rules)
        count = 0
        for record in self._projection_records():
            if str(record["language"]) != language or str(record["state"]) == lg.STATE_SUPERSEDED:
                continue
            updated = dict(record)
            updated["state"] = lg.STATE_SUPERSEDED
            try:
                lg.save_record(
                    folder, updated, self._translation_schema, "translation_id", "translation"
                )
            except RECORD_ERRORS:
                continue
            count += 1
        return count

    def _model_problem(self, model: str, version: str, rules: lg.LanguageRules) -> str:
        """Why a model identity is not usable, as a reason code."""
        if rules.model_required and not model:
            return "LANG_MODEL_REQUIRED"
        if model and not re.fullmatch(rules.model_name_pattern, model):
            return "LANG_MODEL_INVALID"
        if model and not version:
            return "LANG_MODEL_INVALID"
        return ""

    def _note_text(self, root: Path, path: str) -> str:
        """The canonical body a rendering was made from."""
        try:
            return (root / path).read_text(encoding="utf-8")
        except OSError:
            return ""

    def _notes(self) -> tuple[tuple[Mapping[str, Any], ...], Mapping[str, Any]]:
        """The live knowledge notes, exactly as the layout layer sees them."""
        layout = vault_layout(self._context)
        kmod = module_instance(self._context, "layout")
        if layout is None or kmod is None:
            return (), {}
        krules = kn.knowledge_rules(kmod.contract())
        return kn.note_entries(layout, krules), krules

    def _editorial_language(self) -> str:
        """The canonical language the editorial contract carries, if any."""
        assignment = module_instance(self._context, "assignment")
        if assignment is None:
            return ""
        editorial, _defaults = assignment.editorial()
        return str(dict(editorial).get("canonical_language", ""))

    def _open_case(
        self, rules: lg.LanguageRules, target: str, reason: str, detail: Mapping[str, Any]
    ) -> str:
        """Turn a language decision into an ordinary Review case, and name it."""
        review = module_instance(self._context, "review")
        if review is None:
            return ""
        digest = hashlib.sha256(
            json.dumps(dict(detail), sort_keys=True).encode("utf-8")
        ).hexdigest()
        report = bundle_report(self._context)
        opened = review.open(
            rules.case_kind,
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
            CaseBase(bundle_fingerprint=report.fingerprint if report else ""),
        )
        return str(opened.case_id)

    def _hold_case(
        self, rules: lg.LanguageRules, target: str, reason: str, detail: Mapping[str, Any]
    ) -> None:
        """Record what the kit will not do as a review case of the published kind."""
        review = module_instance(self._context, "review")
        if review is None:
            return
        digest = hashlib.sha256(
            json.dumps(dict(detail), sort_keys=True).encode("utf-8")
        ).hexdigest()
        report = bundle_report(self._context)
        review.open(
            "scope_exceeded",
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
            CaseBase(bundle_fingerprint=report.fingerprint if report else ""),
        )

    # ------------------------------------------------------------------ hooks

    def diagnostics(self) -> tuple[DiagnosticCheck, ...]:
        """Report the language posture, and any language record that broke its contract."""
        checks: list[DiagnosticCheck] = []
        rules = self._rules
        if rules is None:
            return (
                DiagnosticCheck(
                    name="language-contract",
                    message="the language contract is unreadable",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Restore contracts/language.json and re-pin the bundle.",
                    module=self.name,
                ),
            )
        if not self.canonical_allowed():
            checks.append(
                DiagnosticCheck(
                    name="language-canonical",
                    message=(
                        "the configured canonical language "
                        + self.canonical()
                        + " is not in "
                        + ", ".join(rules.allowed_languages)
                    ),
                    severity=DiagnosticSeverity.ERROR,
                    hint="Set modules.language.canonical to an allowed language.",
                    module=self.name,
                )
            )
        broken = self.broken()
        if broken:
            checks.append(
                DiagnosticCheck(
                    name="language-records",
                    message="language records break their contract: " + ", ".join(broken),
                    severity=DiagnosticSeverity.ERROR,
                    hint="Report it: the language ledger is a contract failure.",
                    module=self.name,
                )
            )
        report = self.report()
        rows = list(report["projections"])
        checks.append(
            DiagnosticCheck(
                name="language-posture",
                message=(
                    "canonical "
                    + self.canonical()
                    + ", "
                    + str(len(rows))
                    + " projection(s), "
                    + str(sum(1 for row in rows if str(row["state"]) == lg.STATE_STALE))
                    + " stale, "
                    + str(len(report["data"]["glossary"]))
                    + " glossary entry(ies)"
                ),
                severity=DiagnosticSeverity.INFO,
                hint="A translation is a projection: it never rewrites canonical knowledge.",
                module=self.name,
            )
        )
        return tuple(checks)

    def health(self) -> dict[str, Any]:
        """Extend the lifecycle block with what an operator needs about language."""
        report = self.report()
        rows = list(report["projections"])
        return {
            "canonical": self.canonical(),
            "projections": len(rows),
            "stale": sum(1 for row in rows if str(row["state"]) == lg.STATE_STALE),
            "glossary": len(report["data"]["glossary"]),
            "broken": len(self.broken()),
        }

    def register_cli(self, surface: CliSurface) -> None:
        """Publish kdx language."""
        surface.add_command(
            CliCommand(
                name="language",
                outcome_codes=OUTCOME_CODES,
                help=(
                    "Canonical language, derived translations, the glossary, and a reviewed "
                    "language switch."
                ),
                module_name=self.name,
                subcommands=(
                    CliCommand(
                        name="status",
                        help="Report the canonical language and what the layer holds.",
                        module_name=self.name,
                        handler=_language_status_command,
                        args=_json_args(),
                    ),
                    CliCommand(
                        name="sources",
                        help="Report captured sources whose language differs from canonical.",
                        module_name=self.name,
                        handler=_language_sources_command,
                        args=_json_args(),
                    ),
                    CliCommand(
                        name="projections",
                        help="Read the derived renderings and their state.",
                        module_name=self.name,
                        handler=_language_projections_command,
                        args=_json_args(),
                    ),
                    CliCommand(
                        name="translate",
                        help="Render one note into another language, recording the model.",
                        module_name=self.name,
                        handler=_language_translate_command,
                        args=_translate_args(),
                    ),
                    CliCommand(
                        name="glossary",
                        help="List, fix, or release a glossary term.",
                        module_name=self.name,
                        handler=_language_glossary_command,
                        args=_glossary_args(),
                    ),
                    CliCommand(
                        name="switch",
                        help="Preview a canonical-language migration and open its case.",
                        module_name=self.name,
                        handler=_language_switch_command,
                        args=_switch_args(),
                    ),
                    CliCommand(
                        name="switch-apply",
                        help="Record the migration that plan named.",
                        module_name=self.name,
                        handler=_language_apply_command,
                        args=_apply_args(),
                    ),
                ),
            )
        )


def _stamps() -> dict[str, str]:
    """Every durable record carries the kit, schema, protocol, and policy versions."""
    from assay_wiki.version import stamps

    return dict(stamps())


def _module(request: CliRequest) -> Any:
    """Return the language module through the registry, or None."""
    return module_instance(request.context, "language")


def _outcome(
    request: CliRequest, verdict: str, band: int, codes: tuple[str, ...], data: Mapping[str, Any]
) -> int:
    """Render one language outcome in the shared envelope."""
    registry = reason_registry(request.context)
    details = tuple(detail_or_plain(registry, code) for code in codes)
    return emit(
        Outcome(verdict=verdict, band=band, details=details, data=dict(data)),
        as_json=bool(request.flag("as_json")),
    )


def _missing(request: CliRequest) -> int:
    """Answer when the module is not loaded."""
    return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})


def _language_status_command(request: CliRequest) -> int:
    """Report the canonical language and what the layer holds."""
    module = _module(request)
    if module is None:
        return _missing(request)
    status = module.status()
    kind = str(status["kind"])
    return _outcome(
        request,
        kind,
        STATUS_CODES[kind],
        tuple(status["codes"]),
        dict(status["data"]),
    )


def _language_sources_command(request: CliRequest) -> int:
    """Report foreign sources and how they route."""
    module = _module(request)
    if module is None:
        return _missing(request)
    rows = [dict(item) for item in module.sources()]
    kind = "listed" if rows else "empty"
    codes = ("LANG_SOURCE_FOREIGN",) if rows else ("LANG_NOTHING_TO_SHOW",)
    return _outcome(request, kind, READ_CODES[kind], codes, {"sources": rows, "total": len(rows)})


def _language_projections_command(request: CliRequest) -> int:
    """Read the derived renderings and their state."""
    module = _module(request)
    if module is None:
        return _missing(request)
    broken = module.broken()
    if broken:
        return _outcome(
            request,
            "refused",
            READ_CODES["refused"],
            ("LANG_RECORD_INVALID",),
            {"broken": list(broken)},
        )
    report = module.report()
    rows = list(report["projections"])
    kind = "listed" if rows else "empty"
    return _outcome(
        request,
        kind,
        READ_CODES[kind],
        tuple(report["codes"]),
        {"projections": rows, "total": len(rows)},
    )


def _language_translate_command(request: CliRequest) -> int:
    """Render one note into another language."""
    module = _module(request)
    if module is None:
        return _missing(request)
    text = str(request.option("text", NO_TEXT))
    where = str(request.option("text_file", ""))
    if where:
        try:
            if not may_read_host_files(request):
                raise PermissionError("over rpc and MCP the text goes in --text")
            text = Path(where).read_text(encoding="utf-8")
        except (OSError, ValueError):
            return _outcome(
                request, "refused", TRANSLATE_CODES["refused"], ("LANG_RECORD_INVALID",), {}
            )
    result = module.translate(
        str(request.option("path", "")),
        str(request.option("into", "")),
        text=text,
        model=str(request.option("model", "")),
        model_version=str(request.option("model_version", "")),
        invoker=str(request.option("invoker", "")),
        actor=acting_user(request, DEFAULT_ACTOR),
    )
    return _outcome(request, result.kind, TRANSLATE_CODES[result.kind], result.codes, result.data)


def _language_glossary_command(request: CliRequest) -> int:
    """List, fix, or release a glossary term."""
    module = _module(request)
    if module is None:
        return _missing(request)
    action = str(request.option("action", LIST_ACTION))
    term = str(request.option("term", ""))
    actor = acting_user(request, DEFAULT_ACTOR)
    if action == "list":
        rows = [dict(item) for item in module.glossary()]
        kind = "listed" if rows else "empty"
        return _outcome(
            request,
            kind,
            READ_CODES[kind],
            ("LANG_GLOSSARY_CURRENT",) if rows else ("LANG_GLOSSARY_UNKNOWN",),
            {"entries": rows, "total": len(rows)},
        )
    if action == "add":
        terms: dict[str, str] = {}
        for item in request.option("lang", []) or []:
            key, sep, value = str(item).partition("=")
            if sep:
                terms[key] = value
        result = module.glossary_add(term, terms, actor=actor)
    elif action == "remove":
        result = module.glossary_remove(term, actor=actor)
    else:
        return _outcome(
            request,
            "refused",
            GLOSSARY_CODES["refused"],
            ("LANG_GLOSSARY_INVALID",),
            {"action": action},
        )
    return _outcome(request, result.kind, GLOSSARY_CODES[result.kind], result.codes, result.data)


def _language_switch_command(request: CliRequest) -> int:
    """Preview a canonical-language migration."""
    module = _module(request)
    if module is None:
        return _missing(request)
    result = module.switch(str(request.option("to", "")), actor=acting_user(request, DEFAULT_ACTOR))
    return _outcome(request, result.kind, SWITCH_CODES[result.kind], result.codes, result.data)


def _language_apply_command(request: CliRequest) -> int:
    """Record the migration that plan named."""
    module = _module(request)
    if module is None:
        return _missing(request)
    result = module.switch_apply(
        str(request.option("plan_id", "")), actor=acting_user(request, DEFAULT_ACTOR)
    )
    return _outcome(request, result.kind, APPLY_CODES[result.kind], result.codes, result.data)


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


def _translate_args() -> tuple[CliArgument, ...]:
    """What one rendering names, and who produced it."""
    return (
        *_json_args(),
        CliArgument(
            ("--path",),
            dest="path",
            metavar="PATH",
            help="the knowledge note to render",
            type="str",
            required=True,
        ),
        CliArgument(
            ("--into",),
            dest="into",
            metavar="LANG",
            help="the language to render it into",
            type="str",
            required=True,
        ),
        CliArgument(
            ("--text",),
            dest="text",
            metavar="TEXT",
            help="the rendered text, when it is short",
            type="str",
            default="",
        ),
        CliArgument(
            ("--text-file",),
            dest="text_file",
            metavar="FILE",
            help="a file holding the rendered text",
            type="str",
            default="",
        ),
        CliArgument(
            ("--model",),
            dest="model",
            metavar="NAME",
            help="the model that produced the rendering",
            type="str",
            default="",
        ),
        CliArgument(
            ("--model-version",),
            dest="model_version",
            metavar="VERSION",
            help="the version of that model",
            type="str",
            default="",
        ),
        CliArgument(
            ("--invoker",),
            dest="invoker",
            metavar="NAME",
            help="who ran it: provenance, never authority",
            type="str",
            default="",
        ),
        CliArgument(
            ("--actor",),
            dest="actor",
            metavar="NAME",
            help="who asked for the rendering",
            type="str",
            default=DEFAULT_ACTOR,
        ),
    )


def _glossary_args() -> tuple[CliArgument, ...]:
    """What a glossary edit names."""
    return (
        *_json_args(),
        CliArgument(("action",), dest="action", metavar="ACTION", nargs="?", default=LIST_ACTION),
        CliArgument(
            ("--term",),
            dest="term",
            metavar="TERM",
            help="the canonical term",
            type="str",
            default="",
        ),
        CliArgument(
            ("--lang",),
            dest="lang",
            metavar="LANG=TERM",
            help="the term to use in one language; repeat per language",
            action="append",
            type="str",
            default=None,
        ),
        CliArgument(
            ("--actor",),
            dest="actor",
            metavar="NAME",
            help="who maintains the glossary",
            type="str",
            default=DEFAULT_ACTOR,
        ),
    )


def _switch_args() -> tuple[CliArgument, ...]:
    """What a language migration names."""
    return (
        *_json_args(),
        CliArgument(
            ("--to",),
            dest="to",
            metavar="LANG",
            help="the language to make canonical",
            type="str",
            required=True,
        ),
        CliArgument(
            ("--actor",),
            dest="actor",
            metavar="NAME",
            help="who is switching",
            type="str",
            default=DEFAULT_ACTOR,
        ),
    )


def _apply_args() -> tuple[CliArgument, ...]:
    """The plan id a migration preview produced."""
    return (
        *_json_args(),
        CliArgument(("plan_id",), dest="plan_id", metavar="PLAN_ID", nargs="?", default=""),
        CliArgument(
            ("--actor",),
            dest="actor",
            metavar="NAME",
            help="who is applying it",
            type="str",
            default=DEFAULT_ACTOR,
        ),
    )


MODULE = LanguageModule()
