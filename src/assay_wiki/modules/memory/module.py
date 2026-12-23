"""memory: advice in, recorded, bounded, and never a permission.

The kit holds no provider credential and makes no provider call. A host recalls, the kit
bounds what came back, classifies every item as used, ignored, or blocked, and writes it down.
A provider failure changes no knowledge. Retention is the host's own operation; the kit records
acknowledgements and never deletes. Exported memory re-enters as captured material and goes
through ordinary Review. The layer is dormant by default: disabled, it is not loaded.
"""

from __future__ import annotations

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
from assay_wiki.contract.validate import load_schema, validate_payload
from assay_wiki.domain import knowledge as kn
from assay_wiki.domain import memory as mm
from assay_wiki.domain.actors import acting_user
from assay_wiki.domain.fsio import atomic_write_text
from assay_wiki.domain.ids import NEVER_THERE
from assay_wiki.domain.jsonio import loads as json_loads
from assay_wiki.domain.reasons import Outcome
from assay_wiki.domain.research import safe_capture_folder
from assay_wiki.domain.run import CallLedger
from assay_wiki.domain.services import (
    contract_dir_of,
    module_instance,
    reason_registry,
    vault_layout,
)
from assay_wiki.errors import CONFIG_ERRORS, RECORD_ERRORS, AssayError
from assay_wiki.presentation import detail_or_plain, emit

DEFAULT_ACTOR: str = ""
NO_ERROR: str = ""
DEFAULT_ACTION: str = "deleted"

EMITTED_CODES: tuple[str, ...] = mm.EMITTED_CODES

READINESS_CODES: Mapping[str, int] = {
    "ok": int(ExitBand.DONE),
    "empty": 10,
    "refused": int(ExitBand.VALIDATION_FAILED),
}
RECALL_CODES: Mapping[str, int] = {
    "recalled": int(ExitBand.DONE),
    "empty": 10,
    "failed": int(ExitBand.DONE),
    "refused": int(ExitBand.VALIDATION_FAILED),
}
ACK_CODES: Mapping[str, int] = {
    "applied": int(ExitBand.DONE),
    "replayed": int(ExitBand.DONE),
    "refused": int(ExitBand.VALIDATION_FAILED),
}
IMPORT_CODES: Mapping[str, int] = {
    "applied": int(ExitBand.DONE),
    "duplicate": 10,
    "refused": int(ExitBand.VALIDATION_FAILED),
}
READ_CODES: Mapping[str, int] = {
    "listed": int(ExitBand.DONE),
    "empty": 10,
    "refused": int(ExitBand.VALIDATION_FAILED),
}

ACK_ACTIONS: tuple[str, ...] = ("deleted", "retained", "redacted")


@dataclass(frozen=True, slots=True)
class RecallResult:
    """What one bounded recall recorded."""

    kind: str
    codes: tuple[str, ...]
    recall_id: str = ""
    data: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class AckResult:
    """What one retention acknowledgement did."""

    kind: str
    codes: tuple[str, ...]
    ack_id: str = ""
    data: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ImportResult:
    """What one memory export did on its way back in."""

    kind: str
    codes: tuple[str, ...]
    source_id: str = ""
    data: Mapping[str, Any] = field(default_factory=dict)


class MemoryModule(Module):
    """The memory boundary: readiness, bounded recall, retention acks, and re-entry."""

    name = "memory"
    description = (
        "Memory boundary: advice only, honest readiness, bounded recall recorded as used, "
        "ignored, or blocked, retention acknowledgements without deletion, and exported "
        "memory re-entering as captured material."
    )
    version = "0.8.1"

    def __init__(self) -> None:
        super().__init__()
        self._context: CoreContext | None = None
        self._rules: mm.MemoryRules | None = None
        self._recall_schema: Mapping[str, Any] | None = None
        self._ack_schema: Mapping[str, Any] | None = None
        self._export_schema: Mapping[str, Any] | None = None
        self._ledger = CallLedger()

    def init(self, context: CoreContext) -> None:
        super().init(context)
        self._context = context
        self._rules = None
        self._recall_schema = None
        self._ack_schema = None
        self._export_schema = None
        self._ledger = CallLedger()
        contract_dir = contract_dir_of(context)
        if contract_dir is not None:
            self._rules = mm.memory_rules(contract_dir)
            self._recall_schema = load_schema(contract_dir, mm.RECALL_SCHEMA)
            self._ack_schema = load_schema(contract_dir, mm.ACK_SCHEMA)
            self._export_schema = load_schema(contract_dir, mm.EXPORT_SCHEMA)

    def on_config_reload(self, config: ScopedConfig) -> None:
        self.init(self.require_context())

    def config_schema(self) -> ConfigSchema:
        """The two switches this module reads; the bounds live in the contract."""
        return ConfigSchema(
            module=self.name,
            fields=(
                ConfigField(
                    "provider",
                    ConfigKind.STR,
                    "",
                    description="the declared memory provider name; the kit holds no credential",
                ),
            ),
        )

    def rules(self) -> mm.MemoryRules | None:
        """The pinned memory contract."""
        return self._rules

    def set_rules(self, rules: mm.MemoryRules | None) -> None:
        """Swap the contract view, so a published bound can be exercised in tests."""
        self._rules = rules

    def provider(self) -> str:
        """The declared provider name, as configuration states it."""
        try:
            return str(self.config.get("provider", ""))
        except CONFIG_ERRORS:
            return ""

    def ledger(self) -> CallLedger:
        """The memory calls this process actually made."""
        return self._ledger

    def folder(self) -> Path:
        """The durable recall ledger."""
        layout = vault_layout(self._context)
        rules = self._rules
        if layout is None or rules is None:
            return Path(NEVER_THERE)
        return mm.recall_folder_for(layout.root, rules)

    # ------------------------------------------------------------------ posture

    def readiness(self) -> Mapping[str, Any]:
        """An honest, sanitized declaration of what the kit can and cannot do with memory."""
        rules = self._rules
        if rules is None:
            return {"kind": "refused", "codes": ("CONTRACT_MISSING",), "data": {}}
        declared = self.provider()
        data = {
            "provider": declared,
            "credentials_held": False,
            "kit_calls": self._ledger.memory_calls,
            "max_recalled_per_run": rules.max_recalled_per_run,
            "recalls": len(self.recalls()),
            "acks": len(self.acks()),
        }
        if not declared:
            return {"kind": "empty", "codes": ("MEM_ABSENT",), "data": data}
        return {"kind": "ok", "codes": ("MEM_READY",), "data": data}

    def recalls(self) -> tuple[Mapping[str, Any], ...]:
        """The durable recall records that satisfy their contract."""
        return self._read(mm.RECALL_SCHEMA, self._recall_schema, rules_key="recall_folder")

    def acks(self) -> tuple[Mapping[str, Any], ...]:
        """The durable retention acknowledgements."""
        return self._read(mm.ACK_SCHEMA, self._ack_schema, rules_key="ack_folder")

    def episodes(self) -> tuple[Mapping[str, Any], ...]:
        """Every recalled item, with the recall it came from and its disposition."""
        rows: list[Mapping[str, Any]] = []
        for record in self.recalls():
            for item in record.get("items", ()):
                row = dict(item)
                row["recall_id"] = str(record["recall_id"])
                row["provider"] = str(record["provider"])
                rows.append(row)
        return tuple(rows)

    def broken(self) -> tuple[str, ...]:
        """Ledger files that broke their pinned schema."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None:
            return ()
        broken: list[str] = []
        for schema, folder_key, prefix in self._ledgers():
            if schema is None:
                continue
            folder = self._folder_for(layout.root, rules, folder_key)
            _found, bad = mm.read_records(folder, schema, prefix + "*.json")
            broken.extend(bad)
        return tuple(broken)

    # ------------------------------------------------------------------ actions

    def recall(
        self,
        items: Sequence[Mapping[str, Any]],
        *,
        provider: str = "",
        error: str = NO_ERROR,
        invoker: str = "",
    ) -> RecallResult:
        """Record what the host recalled, bounded, with a disposition per item."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None:
            return RecallResult("refused", ("CONTRACT_MISSING",), data={})
        if module_instance(self._context, "scan").report() is None:
            return RecallResult("refused", ("MEM_SCAN_FIRST",), data={})
        if not self._ledger.scan_completed:
            self._ledger.note_scan()
        who = provider or self.provider() or "unknown"
        error = " ".join(error.split())[: rules.max_summary_chars]
        if error:
            self._ledger.note_recall(who)
            record = self._recall_record(rules, who, (), [], mm.OUTCOME_FAILED, error)
            self._save(mm.RECALL_SCHEMA, self._recall_schema, "recall_folder", record, "recall")
            return RecallResult(
                "failed",
                ("MEM_PROVIDER_FAILED",),
                recall_id=str(record["recall_id"]),
                data={"recall_id": str(record["recall_id"]), "provider": who, "error": error},
            )
        rows = mm.normalize_items(rules, items, who)
        if not rows:
            self._ledger.note_recall(who)
            record = self._recall_record(rules, who, (), [], mm.OUTCOME_EMPTY, "")
            self._save(mm.RECALL_SCHEMA, self._recall_schema, "recall_folder", record, "recall")
            return RecallResult(
                "empty",
                ("MEM_EMPTY",),
                recall_id=str(record["recall_id"]),
                data={"recall_id": str(record["recall_id"]), "provider": who},
            )
        self._ledger.note_recall(who)
        live = {str(item["path"]) for item in self._notes()[0]}
        kept = rows[: rules.max_recalled_per_run]
        dropped = rows[rules.max_recalled_per_run :]
        classified: list[dict[str, Any]] = []
        for item in kept:
            disposition, why = mm.classify(rules, item, live)
            row = dict(item)
            row["disposition"] = disposition
            row["why"] = why
            classified.append(row)
        codes = ["MEM_RECALLED"]
        if any(str(row["disposition"]) == mm.DISPOSITION_USED for row in classified):
            codes.append("MEM_USED")
        if any(str(row["disposition"]) == mm.DISPOSITION_IGNORED for row in classified):
            codes.append("MEM_IGNORED")
        if any(str(row["disposition"]) == mm.DISPOSITION_BLOCKED for row in classified):
            codes.append("MEM_BLOCKED_INJECTION")
        if dropped:
            codes.append("MEM_LIMIT_EXCEEDED")
        record = self._recall_record(
            rules,
            who,
            [str(row["episode_id"]) for row in classified],
            [str(row["episode_id"]) for row in dropped],
            mm.OUTCOME_RECALLED,
            "",
        )
        record["items"] = classified
        self._save(mm.RECALL_SCHEMA, self._recall_schema, "recall_folder", record, "recall")
        return RecallResult(
            "recalled",
            tuple(codes),
            recall_id=str(record["recall_id"]),
            data={
                "recall_id": str(record["recall_id"]),
                "provider": who,
                "items": classified,
                "dropped": [str(row["episode_id"]) for row in dropped],
            },
        )

    def ack(
        self, episode_id: str, action: str = DEFAULT_ACTION, *, actor: str = DEFAULT_ACTOR
    ) -> AckResult:
        """Acknowledge what the host did about one episode; the kit never deletes."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None:
            return AckResult("refused", ("CONTRACT_MISSING",), data={"episode_id": episode_id})
        if action not in ACK_ACTIONS:
            return AckResult(
                "refused",
                ("MEM_RECORD_INVALID",),
                data={"episode_id": episode_id, "action": action, "allowed": list(ACK_ACTIONS)},
            )
        found = next(
            (
                str(record["recall_id"])
                for record in self.recalls()
                if any(str(item["episode_id"]) == episode_id for item in record.get("items", ()))
            ),
            "",
        )
        if not found:
            return AckResult("refused", ("MEM_EPISODE_UNKNOWN",), data={"episode_id": episode_id})
        ack_id = mm.ack_id_for(episode_id, action)
        for item in self.acks():
            if str(item["ack_id"]) == ack_id:
                return AckResult(
                    "replayed",
                    ("MEM_ACK_DUPLICATE",),
                    ack_id=ack_id,
                    data={"ack_id": ack_id, "episode_id": episode_id, "action": action},
                )
        record = {
            "schema_version": "1",
            "ack_id": ack_id,
            "episode_id": episode_id,
            "recall_id": found,
            "action": action,
            "actor": actor or "unknown",
            "stamps": _stamps(),
        }
        try:
            mm.save_record(
                mm.ack_folder_for(layout.root, rules),
                record,
                self._ack_schema or {},
                "ack_id",
                "acknowledgement",
            )
        except RECORD_ERRORS:
            return AckResult("refused", ("MEM_RECORD_INVALID",), data={"episode_id": episode_id})
        return AckResult(
            "applied",
            ("MEM_ACK_RECORDED",),
            ack_id=ack_id,
            data={"ack_id": ack_id, "episode_id": episode_id, "action": action, "recall_id": found},
        )

    def import_export(
        self, payload: Mapping[str, Any], *, actor: str = DEFAULT_ACTOR
    ) -> ImportResult:
        """Bring exported memory knowledge back in as captured material."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None or self._export_schema is None:
            return ImportResult("refused", ("CONTRACT_MISSING",), data={})
        problems = validate_payload(dict(payload), self._export_schema)
        if problems:
            return ImportResult(
                "refused",
                ("MEM_IMPORT_INVALID",),
                data={"problems": [str(item) for item in problems[:4]]},
            )
        body = str(payload["body"])
        target = (
            layout.root
            / safe_capture_folder(rules.capture_folder, "raw/memory")
            / mm.export_slug(body)
        )
        already = target.is_file() and target.read_text(encoding="utf-8") == body
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if not already:
                atomic_write_text(target, body)
        except OSError:
            return ImportResult("refused", ("MEM_IMPORT_INVALID",), data={"path": str(target)})
        identity = module_instance(self._context, "identity")
        if identity is None:
            return ImportResult("refused", ("MEM_IMPORT_INVALID",), data={"path": str(target)})
        try:
            captured = identity.capture(
                target, origin="external", language=str(payload.get("language", "")) or None
            )
        except AssayError:
            if not already:
                target.unlink(missing_ok=True)  # nothing registered it, so nothing keeps it
            return ImportResult("refused", ("MEM_IMPORT_INVALID",), data={"path": str(target)})
        source_id = str(getattr(captured.identity, "source_id", ""))
        relative = str(target.relative_to(layout.root))
        outcome = str(getattr(captured, "outcome_code", ""))
        if outcome in {"SOURCE_DUPLICATE", "SOURCE_ALREADY_REGISTERED"}:
            return ImportResult(
                "duplicate",
                ("MEM_IMPORT_DUPLICATE",),
                source_id=source_id,
                data={"path": relative, "source_id": source_id},
            )
        return ImportResult(
            "applied",
            ("MEM_IMPORTED",),
            source_id=source_id,
            data={
                "path": relative,
                "source_id": source_id,
                "provider": str(payload["provider"]),
                "actor": actor or "unknown",
            },
        )

    # ------------------------------------------------------------------ internals

    def _ledgers(self) -> tuple[tuple[Mapping[str, Any] | None, str, str], ...]:
        """Every durable memory ledger: its schema, folder key, and record prefix."""
        rules = self._rules
        return (
            (
                self._recall_schema,
                "recall_folder",
                rules.recall_prefix if rules else "mr-",
            ),
            (
                self._ack_schema,
                "ack_folder",
                rules.ack_prefix if rules else "mk-",
            ),
        )

    def _folder_for(self, root: Path, rules: mm.MemoryRules, key: str) -> Path:
        """One durable memory folder by its contract key."""
        where = getattr(rules, key)
        return root / str(where)

    def _read(
        self, schema_key: str, schema: Mapping[str, Any] | None, *, rules_key: str
    ) -> tuple[Mapping[str, Any], ...]:
        """Read one memory ledger."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None or schema is None:
            return ()
        del schema_key
        found, _broken = mm.read_records(
            self._folder_for(layout.root, rules, rules_key),
            schema,
            ("mr-" if rules_key == "recall_folder" else "mk-") + "*.json",
        )
        return found

    def _save(
        self,
        schema_key: str,
        schema: Mapping[str, Any] | None,
        folder_key: str,
        record: Mapping[str, Any],
        label: str,
    ) -> None:
        """Write one memory record through the pinned schema."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None or schema is None:
            return
        del schema_key
        mm.save_record(
            self._folder_for(layout.root, rules, folder_key), record, schema, "recall_id", label
        )

    def _recall_sequence(self) -> int:
        """How many recall files exist, valid or not: a broken one still owns its id."""
        layout = vault_layout(self._context)
        rules = self._rules
        if layout is None or rules is None:
            return 0
        folder = mm.recall_folder_for(layout.root, rules)
        return len(list(folder.glob("*.json"))) if folder.is_dir() else 0

    def _recall_record(
        self,
        rules: mm.MemoryRules,
        provider: str,
        episodes: Sequence[str],
        dropped: Sequence[str],
        outcome: str,
        error: str,
    ) -> dict[str, Any]:
        """Build one recall record, identified by what it held."""
        return {
            "schema_version": "1",
            "recall_id": mm.recall_id_for(
                provider, episodes, outcome, error, self._recall_sequence()
            ),
            "provider": provider,
            "outcome": outcome,
            "items": [],
            "dropped": list(dropped),
            "error": error,
            "memory_calls": self._ledger.memory_calls,
            "invoker": provider,
            "stamps": _stamps(),
        }

    def _notes(self) -> tuple[tuple[Mapping[str, Any], ...], Mapping[str, Any]]:
        """The live knowledge notes, exactly as the layout layer sees them."""
        layout = vault_layout(self._context)
        kmod = module_instance(self._context, "layout")
        if layout is None or kmod is None:
            return (), {}
        krules = kn.knowledge_rules(kmod.contract())
        return kn.note_entries(layout, krules), krules

    # ------------------------------------------------------------------ hooks

    def diagnostics(self) -> tuple[DiagnosticCheck, ...]:
        """Report the memory posture, a failed provider, and any broken record."""
        rules = self._rules
        if rules is None:
            return (
                DiagnosticCheck(
                    name="memory-contract",
                    message="the memory contract is unreadable",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Restore contracts/memory.json and re-pin the bundle.",
                    module=self.name,
                ),
            )
        checks: list[DiagnosticCheck] = []
        broken = self.broken()
        if broken:
            checks.append(
                DiagnosticCheck(
                    name="memory-records",
                    message="memory records break their contract: " + ", ".join(broken),
                    severity=DiagnosticSeverity.ERROR,
                    hint="Report it: the memory ledger is a contract failure.",
                    module=self.name,
                )
            )
        latest = self.recalls()
        if latest and str(latest[-1]["outcome"]) == mm.OUTCOME_FAILED:
            checks.append(
                DiagnosticCheck(
                    name="memory-provider",
                    message=(
                        "the last memory recall failed: "
                        + str(latest[-1].get("error", "") or "no detail")
                    ),
                    severity=DiagnosticSeverity.WARNING,
                    hint="The knowledge verdict did not change; the host may retry.",
                    module=self.name,
                )
            )
        checks.append(
            DiagnosticCheck(
                name="memory-posture",
                message=(
                    "provider "
                    + (self.provider() or "undeclared")
                    + ", "
                    + str(len(self.recalls()))
                    + " recall(s), "
                    + str(self._ledger.memory_calls)
                    + " memory call(s) this session, bound "
                    + str(rules.max_recalled_per_run)
                ),
                severity=DiagnosticSeverity.INFO,
                hint="Memory is advice: it never becomes evidence or permission.",
                module=self.name,
            )
        )
        return tuple(checks)

    def health(self) -> dict[str, Any]:
        """Extend the lifecycle block with what an operator needs about memory."""
        return {
            "provider": self.provider() or "undeclared",
            "recalls": len(self.recalls()),
            "episodes": len(self.episodes()),
            "acks": len(self.acks()),
            "memory_calls": self._ledger.memory_calls,
            "broken": len(self.broken()),
        }

    def register_cli(self, surface: CliSurface) -> None:
        """Publish kdx memory."""
        surface.add_command(
            CliCommand(
                name="memory",
                outcome_codes=OUTCOME_CODES,
                help=(
                    "The memory boundary: honest readiness, bounded recall, retention acks, "
                    "and exported memory re-entering as captured material."
                ),
                module_name=self.name,
                subcommands=(
                    CliCommand(
                        name="readiness",
                        help="Declare honestly what the kit holds and what it has called.",
                        module_name=self.name,
                        handler=_memory_readiness_command,
                        args=_json_args(),
                    ),
                    CliCommand(
                        name="recall",
                        help="Record what the host recalled, bounded, with a disposition per item.",
                        module_name=self.name,
                        handler=_memory_recall_command,
                        args=_recall_args(),
                    ),
                    CliCommand(
                        name="episodes",
                        help="Read every recalled item and how it was dispositioned.",
                        module_name=self.name,
                        handler=_memory_episodes_command,
                        args=_json_args(),
                    ),
                    CliCommand(
                        name="ack",
                        help="Acknowledge what the host did about one episode.",
                        module_name=self.name,
                        handler=_memory_ack_command,
                        args=_ack_args(),
                    ),
                    CliCommand(
                        name="import",
                        help="Bring exported memory knowledge back in as captured material.",
                        module_name=self.name,
                        handler=_memory_import_command,
                        args=_import_args(),
                    ),
                ),
            )
        )


def _stamps() -> dict[str, str]:
    """Every durable record carries the kit, schema, protocol, and policy versions."""
    from assay_wiki.version import stamps

    return dict(stamps())


def _module(request: CliRequest) -> Any:
    """Return the memory module through the registry, or None."""
    return module_instance(request.context, "memory")


def _outcome(
    request: CliRequest, verdict: str, band: int, codes: tuple[str, ...], data: Mapping[str, Any]
) -> int:
    """Render one memory outcome in the shared envelope."""
    registry = reason_registry(request.context)
    details = tuple(detail_or_plain(registry, code) for code in codes)
    return emit(
        Outcome(verdict=verdict, band=band, details=details, data=dict(data)),
        as_json=bool(request.flag("as_json")),
    )


def _missing(request: CliRequest) -> int:
    """Answer when the module is not loaded."""
    return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})


def _memory_readiness_command(request: CliRequest) -> int:
    """Report readiness honestly."""
    module = _module(request)
    if module is None:
        return _missing(request)
    status = module.readiness()
    kind = str(status["kind"])
    return _outcome(
        request, kind, READINESS_CODES[kind], tuple(status["codes"]), dict(status["data"])
    )


def _memory_recall_command(request: CliRequest) -> int:
    """Record a host recall from a payload file."""
    module = _module(request)
    if module is None:
        return _missing(request)
    where = str(request.option("file", ""))
    try:
        payload = json_loads(Path(where).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _outcome(
            request, "refused", RECALL_CODES["refused"], ("MEM_RECORD_INVALID",), {"file": where}
        )
    if not isinstance(payload, dict):
        return _outcome(
            request, "refused", RECALL_CODES["refused"], ("MEM_RECORD_INVALID",), {"file": where}
        )
    items = payload.get("items", [])
    result = module.recall(
        list(items) if isinstance(items, list) else [],
        provider=str(payload.get("provider", "")),
        error=str(payload.get("error") or NO_ERROR),
        invoker=str(request.option("invoker", "")),
    )
    return _outcome(request, result.kind, RECALL_CODES[result.kind], result.codes, result.data)


def _memory_episodes_command(request: CliRequest) -> int:
    """Read the recall ledger and every item in it."""
    module = _module(request)
    if module is None:
        return _missing(request)
    broken = module.broken()
    if broken:
        return _outcome(
            request,
            "refused",
            READ_CODES["refused"],
            ("MEM_RECORD_INVALID",),
            {"broken": list(broken)},
        )
    rows = [dict(item) for item in module.episodes()]
    kind = "listed" if rows else "empty"
    codes = ("MEM_RECALLED",) if rows else ("MEM_EMPTY",)
    return _outcome(request, kind, READ_CODES[kind], codes, {"episodes": rows, "total": len(rows)})


def _memory_ack_command(request: CliRequest) -> int:
    """Acknowledge one episode."""
    module = _module(request)
    if module is None:
        return _missing(request)
    result = module.ack(
        str(request.option("episode_id", "")),
        str(request.option("action", DEFAULT_ACTION)),
        actor=acting_user(request, DEFAULT_ACTOR),
    )
    return _outcome(request, result.kind, ACK_CODES[result.kind], result.codes, result.data)


def _memory_import_command(request: CliRequest) -> int:
    """Bring one exported memory envelope back in."""
    module = _module(request)
    if module is None:
        return _missing(request)
    where = str(request.option("file", ""))
    try:
        payload = json_loads(Path(where).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _outcome(
            request, "refused", IMPORT_CODES["refused"], ("MEM_IMPORT_INVALID",), {"file": where}
        )
    if not isinstance(payload, dict):
        return _outcome(
            request, "refused", IMPORT_CODES["refused"], ("MEM_IMPORT_INVALID",), {"file": where}
        )
    result = module.import_export(payload, actor=acting_user(request, DEFAULT_ACTOR))
    return _outcome(request, result.kind, IMPORT_CODES[result.kind], result.codes, result.data)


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


def _recall_args() -> tuple[CliArgument, ...]:
    """The payload file a host recall arrives in."""
    return (
        *_json_args(),
        CliArgument(
            ("--file",),
            dest="file",
            metavar="FILE",
            help="a JSON payload naming the provider, the items, and any provider error",
            type="str",
            required=True,
        ),
        CliArgument(
            ("--invoker",),
            dest="invoker",
            metavar="NAME",
            help="who ran the recall: provenance, never authority",
            type="str",
            default="",
        ),
    )


def _ack_args() -> tuple[CliArgument, ...]:
    """What one retention acknowledgement names."""
    return (
        *_json_args(),
        CliArgument(
            ("--episode",),
            dest="episode_id",
            metavar="EPISODE_ID",
            help="the episode from a recorded recall",
            type="str",
            required=True,
        ),
        CliArgument(
            ("--action",),
            dest="action",
            metavar="ACTION",
            help="what the host did: deleted, retained, or redacted",
            type="str",
            default=DEFAULT_ACTION,
        ),
        CliArgument(
            ("--actor",),
            dest="actor",
            metavar="NAME",
            help="who acknowledged it",
            type="str",
            default=DEFAULT_ACTOR,
        ),
    )


def _import_args() -> tuple[CliArgument, ...]:
    """The envelope file an exported memory arrives in."""
    return (
        *_json_args(),
        CliArgument(
            ("--file",),
            dest="file",
            metavar="FILE",
            help="a memory export envelope validated against the pinned schema",
            type="str",
            required=True,
        ),
        CliArgument(
            ("--actor",),
            dest="actor",
            metavar="NAME",
            help="who brought it back in",
            type="str",
            default=DEFAULT_ACTOR,
        ),
    )


MODULE = MemoryModule()
