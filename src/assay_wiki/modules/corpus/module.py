"""corpus: refresh external documentation through declared, versioned adapters.

The host supplies the new version; the kit classifies the corpus into a declared documentation
type, runs that type's adapter, validates the output against the capture contract, and shows a
bounded classified diff. Nothing mangled is ingested, the previous capture stays authoritative
until a human applies the plan, and a content change re-opens review through the ordinary spine
rather than a second path of its own.
"""

from __future__ import annotations

import hashlib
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
from assay_wiki.domain import corpus as cp
from assay_wiki.domain import fetching
from assay_wiki.domain.actors import acting_user
from assay_wiki.domain.cases import CaseBase, Evidence, OperationBase
from assay_wiki.domain.fsio import atomic_write_text
from assay_wiki.domain.reasons import Outcome
from assay_wiki.domain.services import (
    bundle_report,
    contract_dir_of,
    module_instance,
    reason_registry,
    vault_layout,
)
from assay_wiki.errors import CONFIG_ERRORS, RECORD_ERRORS, SourceViolation
from assay_wiki.presentation import detail_or_plain, emit

DEFAULT_ACTOR: str = ""
DEFAULT_NAME: str = ""
NAME_FALLBACK: str = "corpus"

EMITTED_CODES: tuple[str, ...] = cp.EMITTED_CODES

PLAN_CODES: Mapping[str, int] = {
    "planned": int(ExitBand.DONE),
    "nothing": 10,
    "held": int(ExitBand.QUEUED),
    "refused": int(ExitBand.VALIDATION_FAILED),
}
APPLY_CODES: Mapping[str, int] = {
    "applied": int(ExitBand.DONE),
    "replayed": 10,
    "stale": int(ExitBand.STALE),
    "refused": int(ExitBand.VALIDATION_FAILED),
    "held": int(ExitBand.QUEUED),
}
LIST_CODES: Mapping[str, int] = {"listed": int(ExitBand.DONE), "empty": 10}
SYNC_CODES: Mapping[str, int] = {
    "planned": int(ExitBand.DONE),
    "applied": int(ExitBand.DONE),
    "unchanged": 10,
    "held": int(ExitBand.QUEUED),
    "refused": int(ExitBand.VALIDATION_FAILED),
    "stale": int(ExitBand.STALE),
}


@dataclass(frozen=True, slots=True)
class CorpusPlan:
    """A zero-write view of a corpus refresh, plus the plan id that binds its apply."""

    kind: str
    codes: tuple[str, ...]
    plan_id: str = ""
    data: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class RefreshResult:
    """What applying a corpus plan did."""

    kind: str
    codes: tuple[str, ...]
    refresh_id: str = ""
    data: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class SyncResult:
    """What bringing one corpus up to date did."""

    kind: str
    codes: tuple[str, ...]
    data: Mapping[str, Any] = field(default_factory=dict)


class CorpusModule(Module):
    """Declared adapters, fail-closed validation, and a classified corpus diff."""

    name = "corpus"
    description = (
        "Refresh external documentation through declared versioned adapters: "
        "deterministic classification, fail-closed output validation, and a "
        "classified content-versus-formatting diff behind a plan id."
    )
    version = "0.8.1"

    def __init__(self) -> None:
        super().__init__()
        self._context: CoreContext | None = None
        self._rules: cp.CorpusRules | None = None
        self._corpus_schema: Mapping[str, Any] | None = None
        self._refresh_schema: Mapping[str, Any] | None = None

    def init(self, context: CoreContext) -> None:
        super().init(context)
        self._context = context
        self._rules = None
        self._corpus_schema = None
        self._refresh_schema = None
        contract_dir = contract_dir_of(context)
        if contract_dir is not None:
            self._rules = cp.corpus_rules(contract_dir)
            self._corpus_schema = load_schema(contract_dir, cp.CORPUS_SCHEMA)
            self._refresh_schema = load_schema(contract_dir, cp.REFRESH_SCHEMA)

    def on_config_reload(self, config: ScopedConfig) -> None:
        self.init(self.require_context())

    def config_schema(self) -> ConfigSchema:
        """The adapter declarations are the contract; configuration cannot widen them.

        `sources` is the one thing configuration adds: per corpus, the operator's own commands
        (`fetch`, optional `check`, optional `dest` and `timeout`) that bring its files up to date.
        """
        return ConfigSchema(
            module=self.name,
            fields=(
                ConfigField(
                    "sources",
                    ConfigKind.MAPPING,
                    {},
                    description="per corpus: fetch/check argument lists, dest, timeout",
                ),
            ),
        )

    def rules(self) -> cp.CorpusRules | None:
        """The pinned adapter declarations."""
        return self._rules

    def set_rules(self, rules: cp.CorpusRules | None) -> None:
        """Swap the contract view, so a declared bound can be exercised in tests."""
        self._rules = rules

    def adapters(self) -> tuple[Mapping[str, Any], ...]:
        """The declared documentation types, in declaration order."""
        rules = self._rules
        if rules is None:
            return ()
        return tuple(
            {
                "type": decl.type,
                "version": decl.version,
                "extensions": list(decl.extensions),
                "transformations": list(decl.transformations),
                "implemented": cp.implementation_matches(decl),
            }
            for decl in rules.adapters
        )

    def refresh(self, source: str, *, corpus: str = "", adapter: str = "") -> CorpusPlan:
        """Classify, normalize, validate, and diff a corpus: a preview, writing nothing."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None:
            return CorpusPlan("refused", ("CONTRACT_MISSING",), data={"source": source})
        folder = Path(source)
        if not folder.is_dir():
            return CorpusPlan("refused", ("CORPUS_PLAN_UNKNOWN",), data={"source": source})
        if corpus and cp.NAME_PATTERN.fullmatch(corpus) is None:
            return CorpusPlan("refused", ("CORPUS_NAME_INVALID",), data={"corpus": corpus})
        name = corpus or _safe_name(folder)
        declared = {decl.type: decl for decl in rules.adapters}
        chosen = ""
        if adapter:
            if adapter not in declared:
                return CorpusPlan("refused", ("CORPUS_ADAPTER_UNKNOWN",), data={"adapter": adapter})
            chosen = adapter
        for decl in rules.adapters:
            if not cp.implementation_matches(decl):
                self._open_case(
                    "scope_exceeded",
                    "corpora/" + name,
                    "CORPUS_ADAPTER_MISMATCH",
                    name,
                    {"type": decl.type, "declared": decl.version},
                )
                return CorpusPlan(
                    "refused",
                    ("CORPUS_ADAPTER_MISMATCH",),
                    data={"type": decl.type, "declared": decl.version},
                )
        candidates = cp.walk_corpus(folder, rules)
        if len(candidates) > rules.max_files:
            self._open_case(
                "scope_exceeded",
                "corpora/" + name,
                "CORPUS_SCOPE_EXCEEDED",
                name,
                {"files": len(candidates), "limit": rules.max_files},
            )
            return CorpusPlan(
                "held",
                ("CORPUS_SCOPE_EXCEEDED",),
                data={"files": len(candidates), "limit": rules.max_files},
            )
        classification = cp.classify(candidates, rules)
        if not chosen:
            if classification.score < rules.min_score:
                self._open_case(
                    "scope_exceeded",
                    "corpora/" + name,
                    "CORPUS_TYPE_UNKNOWN",
                    name,
                    {"best": classification.type, "score": classification.score},
                )
                return CorpusPlan(
                    "held",
                    ("CORPUS_TYPE_UNKNOWN",),
                    plan_id="",
                    data={
                        "signals": [dict(row) for row in classification.signals],
                        "best": classification.type,
                        "score": classification.score,
                    },
                )
            if classification.runner_up_score >= classification.score >= rules.min_score:
                self._open_case(
                    "scope_exceeded",
                    "corpora/" + name,
                    "CORPUS_TYPE_AMBIGUOUS",
                    name,
                    {"best": classification.type, "runner_up": classification.runner_up},
                )
                return CorpusPlan(
                    "held",
                    ("CORPUS_TYPE_AMBIGUOUS",),
                    data={
                        "signals": [dict(row) for row in classification.signals],
                        "best": classification.type,
                        "runner_up": classification.runner_up,
                    },
                )
            chosen = classification.type
        decl = declared[chosen]
        lost = cp.content_lost(decl, candidates)
        if lost[0]:
            self._open_case(
                "scope_exceeded",
                "corpora/" + name,
                "CORPUS_CONTENT_LOST",
                name,
                {"path": lost[0], "before": lost[1], "after": lost[2]},
            )
            return CorpusPlan(
                "held",
                ("CORPUS_CONTENT_LOST",),
                data={"path": lost[0], "before": lost[1], "after": lost[2]},
            )
        introduced, inherited = cp.link_report(decl, candidates)
        broken = introduced[0] if introduced else ("", "")
        if broken[0]:
            self._open_case(
                "scope_exceeded",
                "corpora/" + name,
                "CORPUS_LINK_BROKEN",
                name,
                {"path": broken[0], "target": broken[1]},
            )
            return CorpusPlan(
                "held",
                ("CORPUS_LINK_BROKEN",),
                data={"path": broken[0], "target": broken[1]},
            )
        source_root = str(folder.resolve())
        corpus_id = cp.corpus_id_for(rules, name)
        previous = self._registration(name)
        rows = _diff(candidates, decl, previous)
        plan_id = cp.plan_id_for(rows, [name, source_root, chosen, decl.version])
        cp.save_plan(
            cp.plan_folder_for(layout.root, rules),
            plan_id,
            {
                "plan_id": plan_id,
                "corpus": name,
                "corpus_id": corpus_id,
                "source_root": source_root,
                "type": chosen,
                "adapter": chosen,
                "adapter_version": decl.version,
                "chosen_by": "human" if adapter else "",
                "classification": {
                    "type": classification.type,
                    "score": classification.score,
                    "runner_up": classification.runner_up,
                    "runner_up_score": classification.runner_up_score,
                    "signals": [dict(row) for row in classification.signals],
                },
                "rows": rows,
            },
        )
        summary = _summary(rows)
        formatting = sum(1 for row in rows if row["action"] == cp.ACTION_FORMATTING)
        writing = [row for row in rows if row["action"] in cp.WRITING_ACTIONS]
        data: dict[str, Any] = {
            "plan_id": plan_id,
            "corpus": name,
            "type": chosen,
            "adapter": chosen,
            "adapter_version": decl.version,
            "chosen_by": "human" if adapter else "",
            "classification": {
                "type": classification.type,
                "score": classification.score,
                "runner_up": classification.runner_up,
                "runner_up_score": classification.runner_up_score,
            },
            "signals": [dict(row) for row in classification.signals],
            "summary": summary,
            "files": rows,
        }
        if inherited:
            data["dead_links"] = {
                "count": len(inherited),
                "examples": [{"path": path, "link": link} for path, link in inherited[:5]],
                "note": "links that already pointed at nothing in the source; not blocking",
            }
        if not writing:
            codes = (
                ("CORPUS_NO_CHANGE", "CORPUS_FORMATTING_ONLY")
                if formatting
                else ("CORPUS_NO_CHANGE",)
            )
            return CorpusPlan("nothing", codes, plan_id=plan_id, data=data)
        return CorpusPlan(
            "planned", ("CORPUS_CLASSIFIED", "CORPUS_REFRESHED"), plan_id=plan_id, data=data
        )

    def apply(
        self,
        plan_id: str,
        *,
        actor: str = DEFAULT_ACTOR,
        actor_kind: str = "",
        official: bool = False,
    ) -> RefreshResult:
        """Capture what the plan named, through the identity layer, behind the plan id.

        With ``official`` a named human declares the corpus official documentation: its notes
        are written into the knowledge layer as Gold through the trust layer's attestation.
        """
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None:
            return RefreshResult("refused", ("CONTRACT_MISSING",), data={"plan_id": plan_id})
        if official and (not actor or actor_kind != "human"):
            return RefreshResult("refused", ("TRUST_HUMAN_REQUIRED",), data={"plan_id": plan_id})
        plan = cp.load_plan(cp.plan_folder_for(layout.root, rules), plan_id)
        if plan is None:
            return RefreshResult("refused", ("CORPUS_PLAN_UNKNOWN",), data={"plan_id": plan_id})
        refreshes = cp.refresh_folder_for(layout.root, rules)
        done = cp.refresh_for_plan(refreshes, plan_id)
        if done is not None:
            if official:
                return self._mirror(
                    str(plan["corpus"]), plan_id, actor, actor_kind, grant=True, base=done
                )
            retried = self._mirror(
                str(plan["corpus"]), plan_id, actor, actor_kind, grant=False, base=done
            )
            if retried.kind == "refused":
                return retried
            return RefreshResult(
                "replayed",
                ("CORPUS_PLAN_REPLAYED",),
                refresh_id=str(done["refresh_id"]),
                data={
                    "plan_id": plan_id,
                    "refresh_id": str(done["refresh_id"]),
                    "captured": list(done.get("captured", ())),
                    "opened": list(done.get("opened", ())),
                },
            )
        name = str(plan["corpus"])
        folder = Path(str(plan["source_root"]))
        declared = {decl.type: decl for decl in rules.adapters}
        decl = declared.get(str(plan["adapter"]))
        if decl is None:
            return RefreshResult("refused", ("CORPUS_ADAPTER_UNKNOWN",), data={"plan_id": plan_id})
        candidates = cp.walk_corpus(folder, rules)
        previous = self._registration(name)
        rows = _diff(candidates, decl, previous)
        binding = [name, str(plan["source_root"]), decl.type, decl.version]
        if cp.plan_id_for(rows, binding) != plan_id:
            return RefreshResult(
                "stale",
                ("CORPUS_STALE",),
                data={"plan_id": plan_id, "corpus": name},
            )
        identity = module_instance(self._context, "identity")
        if identity is None:
            return RefreshResult("refused", ("CORPUS_RECORD_INVALID",), data={"plan_id": plan_id})
        raw_root = layout.layer_path("raw")
        captured: list[str] = []
        files: list[dict[str, Any]] = []
        superseded: list[str] = []
        codes: list[str] = ["CORPUS_APPLIED"]
        for row in rows:
            locator = "corpora/" + name + "/" + str(row["path"])
            stored = locator
            if row["action"] in cp.WRITING_ACTIONS:
                target = raw_root / locator
                target.parent.mkdir(parents=True, exist_ok=True)
                existed = target.is_file()
                atomic_write_text(target, cp.normalize(decl, str(row["text"]), str(row["path"])))
                prior = str(row.get("source_id", ""))
                try:
                    result = identity.capture(
                        target,
                        supersedes=(prior,) if prior else (),
                        origin="external",
                        supersede_locator=bool(prior),
                    )
                except SourceViolation as error:
                    return RefreshResult(
                        "refused",
                        (str(error.code),),
                        data={"plan_id": plan_id, "path": str(row["path"])},
                    )
                source_id = str(result.identity.source_id)
                stored = str(result.identity.locator)
                if stored != locator and not existed:
                    # The identity layer holds these bytes already, under another locator.
                    # The file this apply wrote would be a capture no source record names,
                    # so it does not stay: the registration points at the capture that is.
                    target.unlink(missing_ok=True)
                    if "SOURCE_DUPLICATE" not in codes:
                        codes.append("SOURCE_DUPLICATE")
                captured.append(source_id)
                file_hash = str(result.identity.file_hash)
                body_hash = str(result.identity.body_hash)
                if row["action"] == cp.ACTION_CONTENT and prior:
                    superseded.append(prior)
            else:
                source_id = str(row.get("source_id", ""))
                file_hash = str(row["external_hash"])
                body_hash = str(row["body_hash"])
            files.append(
                {
                    "path": str(row["path"]),
                    "locator": stored,
                    "source_id": source_id,
                    "file_hash": file_hash,
                    "external_hash": str(row["external_hash"]),
                    "body_hash": body_hash,
                }
            )
        registration: dict[str, Any] = {
            "schema_version": "1",
            "corpus_id": str(plan["corpus_id"]),
            "name": name,
            "source_root": str(plan["source_root"]),
            "type": str(plan["type"]),
            "adapter": str(plan["adapter"]),
            "adapter_version": str(plan["adapter_version"]),
            "classification": dict(plan["classification"]),
            "files": files,
            "actor": actor,
            "stamps": _stamps(),
        }
        if plan.get("chosen_by"):
            registration["chosen_by"] = actor
        try:
            cp.save_corpus(
                cp.corpus_folder_for(layout.root, rules), registration, self._corpus_schema or {}
            )
        except RECORD_ERRORS:
            return RefreshResult("refused", ("CORPUS_RECORD_INVALID",), data={"plan_id": plan_id})
        opened = self._reopen_review(superseded)
        if opened:
            codes.append("CORPUS_REOPENED")
        counts = {str(row["action"]): int(row["count"]) for row in _summary(rows)}
        record = {
            "schema_version": "1",
            "refresh_id": cp.refresh_id_for(rules, plan_id),
            "plan_id": plan_id,
            "corpus_id": str(plan["corpus_id"]),
            "type": str(plan["type"]),
            "adapter": str(plan["adapter"]),
            "adapter_version": str(plan["adapter_version"]),
            "actor": actor,
            "counts": counts,
            "captured": captured,
            "opened": opened,
            "outcome": "applied",
            "stamps": _stamps(),
        }
        cp.save_refresh(refreshes, record, self._refresh_schema or {})
        mirrored = self._mirror(name, plan_id, actor, actor_kind, grant=official, base=record)
        if mirrored.kind == "refused":
            return mirrored
        codes.extend(mirrored.codes)
        return RefreshResult(
            "applied",
            tuple(dict.fromkeys(codes)),
            refresh_id=str(record["refresh_id"]),
            data={
                "plan_id": plan_id,
                "corpus": name,
                "refresh_id": str(record["refresh_id"]),
                "captured": captured,
                "opened": opened,
                "summary": counts,
            },
        )

    def _mirror(
        self,
        name: str,
        plan_id: str,
        actor: str,
        actor_kind: str,
        *,
        grant: bool,
        base: Mapping[str, Any],
    ) -> RefreshResult:
        """Hand the corpus's notes to the trust layer: Gold when granted, stale when moved."""
        layout = vault_layout(self._context)
        trust = module_instance(self._context, "trust")
        registration = self._registration(name)
        if layout is None or trust is None or registration is None:
            return RefreshResult("applied", (), data={"plan_id": plan_id})
        raw_root = layout.layer_path("raw")
        wiki_folder = str(layout.layer_folders.get("wiki", "wiki"))
        notes: list[dict[str, str]] = []
        for entry in registration.get("files", ()):
            relative = str(entry["path"])
            source = raw_root / str(entry["locator"])
            if not relative.endswith(".md") or not source.is_file():
                continue
            notes.append(
                {
                    "path": f"{wiki_folder}/corpora/{name}/{relative}",
                    "text": source.read_text(encoding="utf-8"),
                }
            )
        result = trust.mirror_official(
            notes, plan_id=plan_id, actor=actor, actor_kind=actor_kind, grant=grant
        )
        if result.kind == "refused":
            return RefreshResult("refused", tuple(result.codes), data={"plan_id": plan_id})
        extra = tuple(result.codes) if result.kind == "recorded" else ()
        return RefreshResult(
            "applied",
            extra,
            refresh_id=str(base.get("refresh_id", "")),
            data={
                "plan_id": plan_id,
                "corpus": name,
                "refresh_id": str(base.get("refresh_id", "")),
                "captured": list(base.get("captured", ())),
                "opened": list(base.get("opened", ())),
                "attestation_id": result.attestation_id,
                "official": grant,
            },
        )

    def _registration(self, name: str) -> Mapping[str, Any] | None:
        """The durable registration for a corpus name, if one exists."""
        for record in self.corpora():
            if str(record.get("name", "")) == name:
                return record
        return None

    def corpora(self) -> tuple[Mapping[str, Any], ...]:
        """The durable corpus registrations."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None or self._corpus_schema is None:
            return ()
        return cp.load_corpus(cp.corpus_folder_for(layout.root, rules), self._corpus_schema)

    def broken_records(self) -> list[str]:
        """The corpus registrations that are damaged (left out of ``corpora``)."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None or self._corpus_schema is None:
            return []
        return cp.broken_corpus(cp.corpus_folder_for(layout.root, rules), self._corpus_schema)

    def refreshes(self) -> tuple[Mapping[str, Any], ...]:
        """The durable refresh ledger."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None or self._refresh_schema is None:
            return ()
        return cp.load_refreshes(cp.refresh_folder_for(layout.root, rules), self._refresh_schema)

    def _reopen_review(self, superseded: Sequence[str]) -> list[str]:
        """Open the review a content change earns, through the ordinary spine.

        A superseded capture is worth a case only while a knowledge note cites it: the note's
        own bytes did not move, so its tier and attestation are untouched, but the source it
        was built from is gone. One case per note — the ordinary issue fingerprint deduplicates
        it and merges the evidence when several of a note's sources moved together.
        """
        if not superseded:
            return []
        trust = module_instance(self._context, "trust")
        review = module_instance(self._context, "review")
        identity = module_instance(self._context, "identity")
        if trust is None or review is None or identity is None:
            return []
        citing = trust.notes_citing(superseded)
        if not citing:
            return []
        known = dict(trust.note_entries())
        report = bundle_report(self._context)
        opened: list[str] = []
        for note, cited in sorted(citing.items()):
            evidence: list[Evidence] = []
            for source_id in cited:
                record = identity.find(source_id)
                if record is None:
                    continue
                evidence.append(
                    Evidence(
                        kind="source",
                        hash=str(record.file_hash),
                        source_id=source_id,
                        locator=str(record.locator),
                    )
                )
            if not evidence:
                continue
            path = known.get(note)
            digest = ""
            if path is not None and path.is_file():
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
            case = review.open(
                "drift",
                note,
                "CORPUS_REOPENED",
                tuple(evidence),
                CaseBase(
                    bundle_fingerprint=report.fingerprint if report else "",
                    operations=(OperationBase(target=note, base_hash=digest or None),),
                ),
            )
            opened.append(str(case.case_id))
        return opened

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
            CaseBase(bundle_fingerprint=report.fingerprint if report else ""),
        )

    def diagnostics(self) -> tuple[DiagnosticCheck, ...]:
        """Report the declared adapters, whether they are implemented, and the ledger state."""
        checks: list[DiagnosticCheck] = []
        rules = self._rules
        if rules is None:
            checks.append(
                DiagnosticCheck(
                    name="corpus-contract",
                    message="the adapter declarations are unreadable",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Restore contracts/adapters.json and re-pin the bundle.",
                    module=self.name,
                )
            )
        else:
            missing = [decl.type for decl in rules.adapters if not cp.implementation_matches(decl)]
            if missing:
                checks.append(
                    DiagnosticCheck(
                        name="corpus-adapters",
                        message="adapter implementations drift from their declaration: "
                        + ", ".join(missing),
                        severity=DiagnosticSeverity.ERROR,
                        hint="Re-declare the adapter in the contract bundle and re-pin.",
                        module=self.name,
                    )
                )
            broken = self.broken_records()
            if broken:
                checks.append(
                    DiagnosticCheck(
                        name="corpus-records",
                        message="CORPUS_RECORD_INVALID: damaged corpus registration(s): "
                        + ", ".join(broken[:5]),
                        severity=DiagnosticSeverity.ERROR,
                        hint="Restore the record (and its .d/ chunk folder) from a backup; "
                        "the corpus is left out until then.",
                        module=self.name,
                    )
                )
            checks.append(
                DiagnosticCheck(
                    name="corpus-posture",
                    message=(
                        f"{len(rules.adapters)} declared adapter(s), "
                        f"{len(self.corpora())} registered corpus(-ies), "
                        f"{len(self.refreshes())} refresh(es) recorded"
                    ),
                    severity=DiagnosticSeverity.INFO,
                    hint="A refresh is applied only behind the plan id its preview named.",
                    module=self.name,
                )
            )
        return tuple(checks)

    def health(self) -> dict[str, Any]:
        """Extend the lifecycle block with what an operator needs about corpora."""
        rules = self._rules
        return {
            "adapters": len(rules.adapters) if rules is not None else 0,
            "corpora": len(self.corpora()),
            "refreshes": len(self.refreshes()),
        }

    def sources(self) -> dict[str, fetching.FetchSpec]:
        """The operator's fetch declarations (configuration, never a request value)."""
        try:
            return fetching.fetch_specs(self.config.get_mapping("sources"))
        except CONFIG_ERRORS:
            return {}

    def sync(
        self, name: str, *, apply: bool = False, actor: str = DEFAULT_ACTOR, force: bool = False
    ) -> SyncResult:
        """Bring one declared corpus up to date: check, fetch, diff, and optionally capture.

        Nothing is trusted from the fetch: its output is staged inside disposable state and then
        goes through the ordinary refresh. Applying here never attests anything; an official
        corpus whose sources moved reads stale until a human applies the plan with --official.
        """
        layout = vault_layout(self._context)
        if self._rules is None or layout is None:
            return SyncResult("refused", ("CONTRACT_MISSING",), {"corpus": name})
        spec = self.sources().get(name)
        if spec is None:
            return SyncResult("refused", ("CORPUS_FETCH_UNDECLARED",), {"corpus": name})
        folder = fetching.staging_folder(layout.root, layout.disposable_dir, spec)
        if folder is None:
            return SyncResult(
                "refused", ("CORPUS_FETCH_UNSAFE",), {"corpus": name, "dest": spec.dest}
            )
        if spec.check and not force:
            code, tail = fetching.run_command(
                fetching.expand(spec.check, dest=folder, name=name),
                cwd=layout.root,
                timeout=spec.timeout,
            )
            if code == fetching.UPSTREAM_SAME:
                return SyncResult("unchanged", ("CORPUS_UPSTREAM_SAME",), {"corpus": name})
            if code != 0:
                return SyncResult(
                    "refused",
                    ("CORPUS_FETCH_FAILED",),
                    {"corpus": name, "step": "check", "exit": code, "output": tail},
                )
        try:
            fetching.clear_folder(folder)
        except OSError:
            return SyncResult(
                "refused", ("CORPUS_FETCH_UNSAFE",), {"corpus": name, "dest": str(folder)}
            )
        code, tail = fetching.run_command(
            fetching.expand(spec.fetch, dest=folder, name=name),
            cwd=layout.root,
            timeout=spec.timeout,
        )
        if code != 0:
            return SyncResult(
                "refused",
                ("CORPUS_FETCH_FAILED",),
                {"corpus": name, "step": "fetch", "exit": code, "output": tail},
            )
        plan = self.refresh(str(folder), corpus=name)
        data: dict[str, Any] = {"corpus": name, "plan": dict(plan.data), "plan_id": plan.plan_id}
        if plan.kind == "nothing":
            self._commit_fetch(spec, folder, layout.root, data)
            return SyncResult("unchanged", plan.codes, data)
        if plan.kind == "held":
            return SyncResult("held", plan.codes, data)
        if plan.kind != "planned":
            return SyncResult("refused", plan.codes, data)
        if not apply:
            return SyncResult("planned", plan.codes, data)
        done = self.apply(plan.plan_id, actor=actor)
        data["applied"] = dict(done.data)
        data["refresh_id"] = done.refresh_id
        kind = "applied" if done.kind in {"applied", "replayed"} else done.kind
        if kind == "applied":
            self._commit_fetch(spec, folder, layout.root, data)
        return SyncResult(kind, (*plan.codes, *done.codes), data)

    def _commit_fetch(
        self, spec: fetching.FetchSpec, folder: Path, root: Path, data: dict[str, Any]
    ) -> None:
        """Tell the fetcher this version is now the one we hold (so the next check can say same)."""
        if not spec.commit:
            return
        code, tail = fetching.run_command(
            fetching.expand(spec.commit, dest=folder, name=spec.name),
            cwd=root,
            timeout=spec.timeout,
        )
        data["commit_exit"] = code
        if code != 0:
            data["commit_output"] = tail

    def register_cli(self, surface: CliSurface) -> None:
        """Publish kdx corpus."""
        surface.add_command(
            CliCommand(
                name="corpus",
                outcome_codes=OUTCOME_CODES,
                help="Refresh external documentation through declared versioned adapters.",
                module_name=self.name,
                subcommands=(
                    CliCommand(
                        name="refresh",
                        help=(
                            "Classify, normalize, validate, and diff a corpus: "
                            "a zero-write preview."
                        ),
                        module_name=self.name,
                        handler=_corpus_refresh_command,
                        args=_refresh_args(),
                    ),
                    CliCommand(
                        name="apply",
                        help="Capture what the plan named, superseding the old captures.",
                        module_name=self.name,
                        handler=_corpus_apply_command,
                        args=_apply_args(),
                    ),
                    CliCommand(
                        name="sync",
                        help="Fetch declared corpora with the operator command, diff, apply.",
                        module_name=self.name,
                        handler=_corpus_sync_command,
                        args=_sync_args(),
                    ),
                    CliCommand(
                        name="list",
                        help="Read the durable corpus registrations.",
                        module_name=self.name,
                        handler=_corpus_list_command,
                        args=_json_args(),
                    ),
                    CliCommand(
                        name="adapters",
                        help="Read the declared documentation types and their versions.",
                        module_name=self.name,
                        handler=_corpus_adapters_command,
                        args=_json_args(),
                    ),
                ),
            )
        )


def _corpus_sync_command(request: CliRequest) -> int:
    """Bring declared corpora up to date; the worst answer decides the band."""
    module = _corpus(request)
    if module is None:
        return _missing(request)
    names = [str(item) for item in (request.option("names", []) or [])]
    if request.flag("all"):
        names = sorted(module.sources())
    if not names:
        return _outcome(
            request,
            "refused",
            int(ExitBand.VALIDATION_FAILED),
            ("CORPUS_FETCH_UNDECLARED",),
            {"corpora": []},
        )
    results = [
        module.sync(
            name,
            apply=bool(request.flag("apply")),
            actor=acting_user(request, DEFAULT_ACTOR),
            force=bool(request.flag("force")),
        )
        for name in names
    ]
    order = ["refused", "held", "applied", "planned", "unchanged"]
    worst = min(results, key=lambda row: order.index(row.kind) if row.kind in order else 0)
    codes = tuple(dict.fromkeys(code for row in results for code in row.codes))
    band = SYNC_CODES.get(worst.kind, int(ExitBand.VALIDATION_FAILED))
    data = {
        "corpora": [
            {"corpus": row.data.get("corpus", ""), "kind": row.kind, **dict(row.data)}
            for row in results
        ]
    }
    return _outcome(request, worst.kind, band, codes, data)


def _sync_args() -> tuple[CliArgument, ...]:
    return (
        *_json_args(),
        CliArgument(("names",), dest="names", nargs="*", default=[], help="corpus names to sync"),
        CliArgument(("--all",), dest="all", action="store_true", help="every declared corpus"),
        CliArgument(
            ("--apply",), dest="apply", action="store_true", help="capture, not just preview"
        ),
        CliArgument(
            ("--force",), dest="force", action="store_true", help="skip the cheap upstream check"
        ),
        CliArgument(
            ("--actor",), dest="actor", type="str", default=DEFAULT_ACTOR, help="who ran it"
        ),
    )


def _safe_name(folder: Path) -> str:
    """Turn a folder name into a corpus name the contract accepts."""
    cleaned = "".join(char if char.isalnum() else "-" for char in folder.name.lower()).strip("-")
    return cleaned[:40] if len(cleaned) >= 2 else NAME_FALLBACK


def _diff(
    candidates: tuple[cp.Candidate, ...],
    decl: cp.AdapterDeclaration,
    previous: Mapping[str, Any] | None,
) -> list[dict[str, Any]]:
    """Classify every file against the previous registration."""
    known: dict[str, Mapping[str, Any]] = {}
    if previous is not None:
        known = {str(item["path"]): item for item in previous.get("files", ())}
    rows: list[dict[str, Any]] = []
    for item in candidates:
        output = cp.normalize(decl, item.text, item.path)
        body_hash = cp.body_hash_of(output)
        prior = known.get(item.path)
        if prior is None:
            action = cp.ACTION_NEW
        elif str(prior.get("external_hash") or prior["file_hash"]) == item.file_hash:
            action = cp.ACTION_UNCHANGED
        elif str(prior["body_hash"]) == body_hash:
            action = cp.ACTION_FORMATTING
        else:
            action = cp.ACTION_CONTENT
        row: dict[str, Any] = {
            "path": item.path,
            "action": action,
            "external_hash": item.file_hash,
            "body_hash": body_hash,
            "text": item.text,
        }
        if prior is not None:
            row["source_id"] = str(prior["source_id"])
        rows.append(row)
    for path, prior in sorted(known.items()):
        if all(item.path != path for item in candidates):
            rows.append(
                {
                    "path": path,
                    "action": cp.ACTION_REMOVED,
                    "external_hash": str(prior["file_hash"]),
                    "body_hash": str(prior["body_hash"]),
                    "source_id": str(prior["source_id"]),
                    "text": "",
                }
            )
    return rows


def _summary(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Count each classification once, in a stable order."""
    order = (
        cp.ACTION_CONTENT,
        cp.ACTION_NEW,
        cp.ACTION_FORMATTING,
        cp.ACTION_REMOVED,
        cp.ACTION_UNCHANGED,
    )
    return [
        {"action": action, "count": sum(1 for row in rows if row["action"] == action)}
        for action in order
    ]


def _stamps() -> dict[str, str]:
    """Every durable record carries the kit, schema, protocol, and policy versions."""
    from assay_wiki.version import stamps

    return dict(stamps())


def _corpus(request: CliRequest) -> Any:
    """Return the corpus module through the registry, or None."""
    return module_instance(request.context, "corpus")


def _outcome(
    request: CliRequest, verdict: str, band: int, codes: tuple[str, ...], data: Mapping[str, Any]
) -> int:
    """Render one corpus outcome in the shared envelope."""
    registry = reason_registry(request.context)
    details = tuple(detail_or_plain(registry, code) for code in codes)
    return emit(
        Outcome(verdict=verdict, band=band, details=details, data=dict(data)),
        as_json=bool(request.flag("as_json")),
    )


def _missing(request: CliRequest) -> int:
    """Answer when the module is not loaded."""
    return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})


def _corpus_refresh_command(request: CliRequest) -> int:
    """Classify, normalize, validate, and diff a corpus."""
    module = _corpus(request)
    if module is None:
        return _missing(request)
    plan = module.refresh(
        str(request.option("source", "")),
        corpus=str(request.option("corpus_name", DEFAULT_NAME)),
        adapter=str(request.option("adapter", "")),
    )
    return _outcome(request, plan.kind, PLAN_CODES[plan.kind], plan.codes, plan.data)


def _corpus_apply_command(request: CliRequest) -> int:
    """Capture what the plan named."""
    module = _corpus(request)
    if module is None:
        return _missing(request)
    result = module.apply(
        str(request.option("plan_id", "")),
        actor=acting_user(request, DEFAULT_ACTOR),
        actor_kind=str(request.option("actor_kind", "") or ""),
        official=bool(request.flag("official")),
    )
    return _outcome(request, result.kind, APPLY_CODES[result.kind], result.codes, result.data)


def _corpus_list_command(request: CliRequest) -> int:
    """Read the durable corpus registrations."""
    module = _corpus(request)
    if module is None:
        return _missing(request)
    records = [dict(item) for item in module.corpora()]
    kind = "listed" if records else "empty"
    codes = ("CORPUS_APPLIED",) if records else ("CORPUS_NO_CHANGE",)
    return _outcome(
        request, kind, LIST_CODES[kind], codes, {"corpora": records, "total": len(records)}
    )


def _corpus_adapters_command(request: CliRequest) -> int:
    """Read the declared documentation types."""
    module = _corpus(request)
    if module is None:
        return _missing(request)
    declared = [dict(item) for item in module.adapters()]
    kind = "listed" if declared else "empty"
    codes = ("CORPUS_CLASSIFIED",) if declared else ("CORPUS_RECORD_INVALID",)
    return _outcome(
        request, kind, LIST_CODES[kind], codes, {"adapters": declared, "total": len(declared)}
    )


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


def _refresh_args() -> tuple[CliArgument, ...]:
    """What a refresh may be pointed at."""
    return (
        *_json_args(),
        CliArgument(
            ("--from",),
            dest="source",
            metavar="FOLDER",
            help="the refreshed corpus the host placed where the kit can read it",
            type="path",
            required=True,
        ),
        CliArgument(
            ("--corpus",),
            dest="corpus_name",
            metavar="NAME",
            help="the corpus this refresh belongs to",
            type="str",
            default=DEFAULT_NAME,
        ),
        CliArgument(
            ("--adapter",),
            dest="adapter",
            metavar="TYPE",
            help="the human choice of documentation type, when classification was held",
            type="str",
            default="",
        ),
    )


def _apply_args() -> tuple[CliArgument, ...]:
    """The plan id a preview named."""
    return (
        *_json_args(),
        CliArgument(("plan_id",), dest="plan_id", metavar="PLAN_ID", nargs="?", default=""),
        CliArgument(
            ("--actor",),
            dest="actor",
            metavar="NAME",
            help="who is applying the refresh",
            type="str",
            default=DEFAULT_ACTOR,
        ),
        CliArgument(
            ("--actor-kind",),
            dest="actor_kind",
            metavar="KIND",
            help="human, machine or automation; --official needs human",
            type="str",
            default="",
        ),
        CliArgument(
            ("--official",),
            dest="official",
            action="store_true",
            help="declare this corpus official documentation: a named human makes it Gold",
        ),
    )


MODULE = CorpusModule()
