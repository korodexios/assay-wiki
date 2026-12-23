"""research: generated reports as context, with anchors that must verify or nothing lands.

A research package is the most seductive input in the system: it arrives already organized.
The rule that makes it safe is narrow and absolute. It is context, never proof. Only
excerpts that appear verbatim in captured originals may support a claim, and a package that
cannot show them is refused whole. The layer is dormant by default: disabled, it is not
loaded.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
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
from assay_wiki.domain import research as rs
from assay_wiki.domain.actors import acting_user
from assay_wiki.domain.fsio import atomic_write_text
from assay_wiki.domain.ids import NEVER_THERE
from assay_wiki.domain.jsonio import loads as json_loads
from assay_wiki.domain.reasons import Outcome
from assay_wiki.domain.services import (
    contract_dir_of,
    module_instance,
    reason_registry,
    vault_layout,
)
from assay_wiki.domain.sources import file_hash_of
from assay_wiki.errors import CONFIG_ERRORS, RECORD_ERRORS
from assay_wiki.presentation import detail_or_plain, emit

DEFAULT_ACTOR: str = ""
LAYER_RAW: str = "raw"

EMITTED_CODES: tuple[str, ...] = rs.EMITTED_CODES

INTAKE_CODES: Mapping[str, int] = {
    "intaked": int(ExitBand.DONE),
    "duplicate": 10,
    "refused": int(ExitBand.VALIDATION_FAILED),
}
VERIFY_CODES: Mapping[str, int] = {
    "verified": int(ExitBand.DONE),
    "stale": 40,
    "refused": int(ExitBand.VALIDATION_FAILED),
}
READ_CODES: Mapping[str, int] = {
    "ok": int(ExitBand.DONE),
    "listed": int(ExitBand.DONE),
    "empty": 10,
    "refused": int(ExitBand.VALIDATION_FAILED),
}


@dataclass(frozen=True, slots=True)
class IntakeResult:
    """What one research package intake did."""

    kind: str
    codes: tuple[str, ...]
    package_id: str = ""
    data: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class VerifyResult:
    """What re-checking a package's anchors against live captures did."""

    kind: str
    codes: tuple[str, ...]
    package_id: str = ""
    data: Mapping[str, Any] = field(default_factory=dict)


class ResearchModule(Module):
    """Research intake: context with mandatory anchors, failing closed."""

    name = "research"
    description = (
        "Research intake: a generated report is context, never proof; every claim anchor is "
        "verified verbatim against captured originals, and the package fails closed without them."
    )
    version = "0.8.1"

    def __init__(self) -> None:
        super().__init__()
        self._context: CoreContext | None = None
        self._rules: rs.ResearchRules | None = None
        self._intake_schema: Mapping[str, Any] | None = None
        self._package_schema: Mapping[str, Any] | None = None

    def init(self, context: CoreContext) -> None:
        super().init(context)
        self._context = context
        self._rules = None
        self._intake_schema = None
        self._package_schema = None
        contract_dir = contract_dir_of(context)
        if contract_dir is not None:
            self._rules = rs.research_rules(contract_dir)
            self._intake_schema = load_schema(contract_dir, rs.INTAKE_SCHEMA)
            self._package_schema = load_schema(contract_dir, rs.PACKAGE_SCHEMA)

    def on_config_reload(self, config: ScopedConfig) -> None:
        self.init(self.require_context())

    def config_schema(self) -> ConfigSchema:
        """The one switch this module reads; every bound lives in the contract."""
        return ConfigSchema(
            module=self.name,
            fields=(
                ConfigField(
                    "capture_folder",
                    ConfigKind.STR,
                    "raw/research",
                    description="where a generated report body is captured as material",
                ),
            ),
        )

    def rules(self) -> rs.ResearchRules | None:
        """The pinned research contract."""
        return self._rules

    def set_rules(self, rules: rs.ResearchRules | None) -> None:
        """Swap the contract view, so a published bound can be exercised in tests."""
        self._rules = rules

    def folder(self) -> Path:
        """The durable research package ledger."""
        layout = vault_layout(self._context)
        rules = self._rules
        if layout is None or rules is None:
            return Path(NEVER_THERE)
        return rs.package_folder_for(layout.root, rules)

    # ------------------------------------------------------------------ reading

    def packages(self) -> tuple[Mapping[str, Any], ...]:
        """The durable package records that satisfy their contract."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None or self._package_schema is None:
            return ()
        found, _broken = rs.read_packages(
            rs.package_folder_for(layout.root, rules), self._package_schema
        )
        return found

    def broken(self) -> tuple[str, ...]:
        """Package files that broke their pinned schema."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None or self._package_schema is None:
            return ()
        _found, bad = rs.read_packages(
            rs.package_folder_for(layout.root, rules), self._package_schema
        )
        return bad

    def status(self) -> Mapping[str, Any]:
        """The research posture: packages on record, their states, and the pinned bounds."""
        rules = self._rules
        if rules is None:
            return {"kind": "refused", "codes": ("CONTRACT_MISSING",), "data": {}}
        if self.broken():
            return {"kind": "refused", "codes": ("RSRCH_RECORD_INVALID",), "data": {}}
        rows = [dict(item) for item in self.packages()]
        data = {
            "packages": len(rows),
            "current": len([item for item in rows if str(item["state"]) == rs.STATE_CURRENT]),
            "stale": len([item for item in rows if str(item["state"]) == rs.STATE_STALE]),
            "claims": sum(len(list(item["claims"])) for item in rows),
            "max_sources": rules.max_sources,
            "max_claims": rules.max_claims,
            "capture_folder": self.capture_folder(),
        }
        if not rows:
            return {"kind": "empty", "codes": ("RSRCH_EMPTY",), "data": data}
        return {"kind": "ok", "codes": ("RSRCH_READY", "RSRCH_LISTED"), "data": data}

    def claims(self, package_id: str) -> Mapping[str, Any]:
        """Every claim in one package, with whether its anchors verify."""
        record = self._package(package_id)
        if record is None:
            return {
                "kind": "refused",
                "codes": ("RSRCH_PACKAGE_UNKNOWN",),
                "data": {"package_id": package_id},
            }
        verified = {
            (str(row["claim_id"]), str(row["source_id"]))
            for row in record["verification"]["anchors"]
            if bool(row["verified"])
        }
        rows: list[dict[str, Any]] = []
        unverified = False
        for claim in record["claims"]:
            claim_id = str(claim["claim_id"])
            anchors = [
                {
                    "source_id": str(item["source_id"]),
                    "excerpt": str(item["excerpt"]),
                    "verified": (claim_id, str(item["source_id"])) in verified,
                }
                for item in claim["anchors"]
            ]
            supported = any(bool(item["verified"]) for item in anchors)
            unverified = unverified or not supported
            rows.append(
                {
                    "claim_id": claim_id,
                    "text": str(claim["text"]),
                    "supported": supported,
                    "anchors": anchors,
                }
            )
        kind = "listed" if rows else "empty"
        codes = ["RSRCH_LISTED"]
        if unverified:
            codes.append("RSRCH_CLAIM_UNVERIFIED")
        return {
            "kind": kind,
            "codes": tuple(codes),
            "data": {"package_id": package_id, "claims": rows, "total": len(rows)},
        }

    # ------------------------------------------------------------------ actions

    def intake(self, envelope: Mapping[str, Any], *, actor: str = DEFAULT_ACTOR) -> IntakeResult:
        """Verify one research package against captured originals, or refuse it whole."""
        rules = self._rules
        layout = vault_layout(self._context)
        if (
            rules is None
            or layout is None
            or self._intake_schema is None
            or self._package_schema is None
        ):
            return IntakeResult("refused", ("CONTRACT_MISSING",), data={})
        problems = validate_payload(dict(envelope), self._intake_schema)
        if problems:
            return IntakeResult(
                "refused",
                ("RSRCH_PACKAGE_INVALID",),
                data={"problems": [str(item) for item in problems[:4]]},
            )
        body = str(envelope["body"])
        if not body.strip():
            return IntakeResult("refused", ("RSRCH_BODY_MISSING",), data={})
        if len(body) > rules.max_body_chars:
            return IntakeResult(
                "refused",
                ("RSRCH_LIMIT_EXCEEDED",),
                data={"bound": "body_chars", "limit": rules.max_body_chars, "value": len(body)},
            )
        title = " ".join(str(envelope["title"]).split())
        if len(title) > rules.max_title_chars:
            return IntakeResult(
                "refused",
                ("RSRCH_LIMIT_EXCEEDED",),
                data={"bound": "title_chars", "limit": rules.max_title_chars, "value": len(title)},
            )
        warnings: list[str] = []
        model = dict(envelope["model"])
        if not rs.model_named(rules, model):
            warnings.append("RSRCH_MODEL_UNNAMED")
        sources = [dict(row) for row in envelope["sources"]]
        if not sources:
            return IntakeResult("refused", ("RSRCH_NO_SOURCES",), data={})
        if len(sources) > rules.max_sources:
            return IntakeResult(
                "refused",
                ("RSRCH_LIMIT_EXCEEDED",),
                data={"bound": "sources", "limit": rules.max_sources, "value": len(sources)},
            )
        claims: list[dict[str, Any]] = []
        for claim in envelope["claims"]:
            text = " ".join(str(claim["text"]).split())
            claim_id = str(claim.get("claim_id", "")) or rs.claim_id_for(text)
            anchor_rows = [dict(item) for item in claim["anchors"]]
            if len(anchor_rows) > rules.max_anchors_per_claim:
                return IntakeResult(
                    "refused",
                    ("RSRCH_LIMIT_EXCEEDED",),
                    data={
                        "bound": "anchors_per_claim",
                        "limit": rules.max_anchors_per_claim,
                        "value": len(anchor_rows),
                    },
                )
            for anchor in anchor_rows:
                if not rs.anchor_ok(rules, str(anchor["excerpt"])):
                    return IntakeResult(
                        "refused",
                        ("RSRCH_LIMIT_EXCEEDED",),
                        data={
                            "bound": "excerpt_chars",
                            "limit": rules.min_excerpt_chars,
                            "max_limit": rules.max_excerpt_chars,
                            "claim_id": claim_id,
                            "excerpt": str(anchor["excerpt"])[: rules.max_excerpt_chars],
                        },
                    )
            claims.append({"claim_id": claim_id, "text": text, "anchors": anchor_rows})
        if len(claims) > rules.max_claims:
            return IntakeResult(
                "refused",
                ("RSRCH_LIMIT_EXCEEDED",),
                data={"bound": "claims", "limit": rules.max_claims, "value": len(claims)},
            )
        if not claims:
            warnings.append("RSRCH_NO_CLAIMS")
        ledger = self._ledger_rows()
        for row in sources:
            known = ledger.get(str(row["source_id"]))
            if (
                known is None
                or str(known.locator) != str(row["locator"])
                or str(known.file_hash) != str(row["hash"])
                or str(known.origin) == "ai"
            ):
                # An unknown id, a made-up locator or hash, or a generated report posing as an
                # original: none of these is evidence.
                return IntakeResult(
                    "refused",
                    ("RSRCH_SOURCE_UNKNOWN",),
                    data={"source_id": str(row["source_id"]), "locator": str(row["locator"])},
                )
        bodies = self._bodies(rs.source_ids_in(sources))
        anchors, failures = rs.verify_anchors(rules, claims, bodies)
        if failures:
            return IntakeResult(
                "refused",
                ("RSRCH_ANCHOR_UNVERIFIED",),
                data={"failures": list(failures)[:8], "checked": len(anchors)},
            )
        package_id = rs.package_id_for(model, body, rs.source_ids_in(sources), claims)
        for item in self.packages():
            if str(item["package_id"]) == package_id:
                return IntakeResult(
                    "duplicate",
                    ("RSRCH_DUPLICATE",),
                    package_id=package_id,
                    data={"package_id": package_id, "state": str(item["state"])},
                )
        captured = self._capture_report(title, body, str(envelope["language"]), actor)
        if captured is None:
            return IntakeResult(
                "refused", ("RSRCH_RECORD_INVALID",), data={"package_id": package_id}
            )
        record = {
            "schema_version": "1",
            "package_id": package_id,
            "title": title,
            "language": str(envelope["language"]),
            "model": model,
            "invoker": str(envelope.get("invoker", "")) or "unknown",
            "generated_at": str(envelope["generated_at"]),
            "body": body,
            "sources": sources,
            "claims": claims,
            "verification": {
                "verified_at": _now(),
                "anchors": [dict(row) for row in anchors],
                "context_only": rs.CONTEXT_ONLY,
            },
            "state": rs.STATE_CURRENT,
            "report_source_id": captured,
            "actor": actor or "unknown",
            "stamps": _stamps(),
        }
        try:
            rs.save_package(rs.package_folder_for(layout.root, rules), record, self._package_schema)
        except RECORD_ERRORS:
            return IntakeResult(
                "refused", ("RSRCH_RECORD_INVALID",), data={"package_id": package_id}
            )
        return IntakeResult(
            "intaked",
            ("RSRCH_INTAKE", "RSRCH_CONTEXT_ONLY", *warnings),
            package_id=package_id,
            data={
                "package_id": package_id,
                "report_source_id": captured,
                "sources": len(sources),
                "claims": len(claims),
                "anchors": len(anchors),
                "context_only": True,
            },
        )

    def verify(self, package_id: str) -> VerifyResult:
        """Re-check every anchor against the captured bytes as they stand now."""
        rules = self._rules
        layout = vault_layout(self._context)
        if rules is None or layout is None or self._package_schema is None:
            return VerifyResult("refused", ("CONTRACT_MISSING",), data={"package_id": package_id})
        record = self._package(package_id)
        if record is None:
            return VerifyResult(
                "refused", ("RSRCH_PACKAGE_UNKNOWN",), data={"package_id": package_id}
            )
        ledger = self._ledger_rows()
        for row in record["sources"]:
            if str(row["source_id"]) not in ledger:
                return VerifyResult(
                    "refused",
                    ("RSRCH_SOURCE_UNKNOWN",),
                    data={"package_id": package_id, "source_id": str(row["source_id"])},
                )
        bodies = self._bodies(rs.source_ids_in([dict(row) for row in record["sources"]]))
        anchors, failures = rs.verify_anchors(
            rules, [dict(row) for row in record["claims"]], bodies
        )
        updated = dict(record)
        updated["verification"] = {
            "verified_at": _now(),
            "anchors": [dict(row) for row in anchors],
            "context_only": rs.CONTEXT_ONLY,
        }
        updated["state"] = rs.STATE_STALE if failures else rs.STATE_CURRENT
        try:
            rs.save_package(
                rs.package_folder_for(layout.root, rules), updated, self._package_schema
            )
        except RECORD_ERRORS:
            return VerifyResult(
                "refused", ("RSRCH_RECORD_INVALID",), data={"package_id": package_id}
            )
        if failures:
            return VerifyResult(
                "stale",
                ("RSRCH_ANCHOR_STALE",),
                package_id=package_id,
                data={
                    "package_id": package_id,
                    "failures": list(failures)[:8],
                    "checked": len(anchors),
                },
            )
        return VerifyResult(
            "verified",
            ("RSRCH_VERIFIED",),
            package_id=package_id,
            data={"package_id": package_id, "anchors": len(anchors), "state": rs.STATE_CURRENT},
        )

    # ------------------------------------------------------------------ internals

    def capture_folder(self) -> str:
        """Where a generated report body is captured."""
        try:
            configured = str(self.config.get("capture_folder", rs.DEFAULT_CAPTURE))
        except CONFIG_ERRORS:
            return rs.DEFAULT_CAPTURE
        return rs.safe_capture_folder(configured)

    def _package(self, package_id: str) -> Mapping[str, Any] | None:
        """One durable package by id."""
        for item in self.packages():
            if str(item["package_id"]) == package_id:
                return item
        return None

    def _ledger_rows(self) -> Mapping[str, Any]:
        """The durable source ledger, keyed by source id."""
        identity = module_instance(self._context, "identity")
        if identity is None:
            return {}
        return {str(item.source_id): item for item in identity.records()}

    def _bodies(self, source_ids: Sequence[str]) -> Mapping[str, str]:
        """The captured bytes behind each cited source, as they stand on disk."""
        layout = vault_layout(self._context)
        ledger = self._ledger_rows()
        root = layout.layer_path(LAYER_RAW) if layout is not None else None
        bodies: dict[str, str] = {}
        if root is None:
            return bodies
        for source_id in source_ids:
            row = ledger.get(source_id)
            if row is None:
                continue
            path = root / str(row.locator)
            if not path.is_file() or str(row.origin) == "ai":
                continue
            try:
                data = path.read_bytes()
                if file_hash_of(data) != str(row.file_hash):
                    # The file is no longer what was captured; its text proves nothing.
                    continue
                bodies[source_id] = data.decode("utf-8")
            except (OSError, UnicodeDecodeError):
                continue
        return bodies

    def _capture_report(self, title: str, body: str, language: str, actor: str) -> str:
        """Capture the generated report as material, so it is reviewable like anything else."""
        layout = vault_layout(self._context)
        identity = module_instance(self._context, "identity")
        if layout is None or identity is None:
            return ""
        target = layout.root / self.capture_folder() / rs.report_slug(title, body)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.is_file():
                atomic_write_text(target, body)
        except OSError:
            return ""
        captured = identity.capture(target, origin="ai", language=language or None)
        return str(getattr(captured.identity, "source_id", ""))

    # ------------------------------------------------------------------ hooks

    def diagnostics(self) -> tuple[DiagnosticCheck, ...]:
        """Report the research posture, any stale package, and any broken record."""
        rules = self._rules
        if rules is None:
            return (
                DiagnosticCheck(
                    name="research-contract",
                    message="the research contract is unreadable",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Restore contracts/research.json and re-pin the bundle.",
                    module=self.name,
                ),
            )
        checks: list[DiagnosticCheck] = []
        broken = self.broken()
        if broken:
            checks.append(
                DiagnosticCheck(
                    name="research-records",
                    message="research records break their contract: " + ", ".join(broken),
                    severity=DiagnosticSeverity.ERROR,
                    hint="Report it: the research ledger is a contract failure.",
                    module=self.name,
                )
            )
        rows = [dict(item) for item in self.packages()]
        stale = [str(item["package_id"]) for item in rows if str(item["state"]) == rs.STATE_STALE]
        if stale:
            checks.append(
                DiagnosticCheck(
                    name="research-stale",
                    message="research anchors no longer verify against captures: "
                    + ", ".join(stale),
                    severity=DiagnosticSeverity.WARNING,
                    hint="Re-capture the source, then run kdx research verify.",
                    module=self.name,
                )
            )
        checks.append(
            DiagnosticCheck(
                name="research-posture",
                message=(
                    str(len(rows))
                    + " research package(s) on record, "
                    + str(sum(len(list(item["claims"])) for item in rows))
                    + " claim(s), all context only"
                ),
                severity=DiagnosticSeverity.INFO,
                hint="A research package never changes knowledge by itself.",
                module=self.name,
            )
        )
        return tuple(checks)

    def health(self) -> dict[str, Any]:
        """Extend the lifecycle block with what an operator needs about research."""
        rows = [dict(item) for item in self.packages()]
        return {
            "packages": len(rows),
            "current": len([item for item in rows if str(item["state"]) == rs.STATE_CURRENT]),
            "stale": len([item for item in rows if str(item["state"]) == rs.STATE_STALE]),
            "broken": len(self.broken()),
            "capture_folder": self.capture_folder(),
        }

    def register_cli(self, surface: CliSurface) -> None:
        """Publish kdx research."""
        surface.add_command(
            CliCommand(
                name="research",
                outcome_codes=OUTCOME_CODES,
                help=(
                    "Research intake: a generated report is context, never proof; anchors are "
                    "verified against captured originals and the package fails closed without them."
                ),
                module_name=self.name,
                subcommands=(
                    CliCommand(
                        name="status",
                        help="Report the packages on record, their states, and the pinned bounds.",
                        module_name=self.name,
                        handler=_research_status_command,
                        args=_json_args(),
                    ),
                    CliCommand(
                        name="packages",
                        help="Read the durable package ledger.",
                        module_name=self.name,
                        handler=_research_packages_command,
                        args=_json_args(),
                    ),
                    CliCommand(
                        name="intake",
                        help=(
                            "Verify one research package against captured originals, or refuse it."
                        ),
                        module_name=self.name,
                        handler=_research_intake_command,
                        args=_intake_args(),
                    ),
                    CliCommand(
                        name="claims",
                        help="List one package's claims and whether their anchors verify.",
                        module_name=self.name,
                        handler=_research_claims_command,
                        args=_package_args(),
                    ),
                    CliCommand(
                        name="verify",
                        help="Re-check every anchor against the captures as they stand now.",
                        module_name=self.name,
                        handler=_research_verify_command,
                        args=_package_args(),
                    ),
                ),
            )
        )


def _now() -> str:
    """The timestamp of one verification pass."""
    return datetime.now(UTC).isoformat(timespec="seconds")


def _stamps() -> dict[str, str]:
    """Every durable record carries the kit, schema, protocol, and policy versions."""
    from assay_wiki.version import stamps

    return dict(stamps())


def _module(request: CliRequest) -> Any:
    """Return the research module through the registry, or None."""
    return module_instance(request.context, "research")


def _outcome(
    request: CliRequest, verdict: str, band: int, codes: tuple[str, ...], data: Mapping[str, Any]
) -> int:
    """Render one research outcome in the shared envelope."""
    registry = reason_registry(request.context)
    details = tuple(detail_or_plain(registry, code) for code in codes)
    return emit(
        Outcome(verdict=verdict, band=band, details=details, data=dict(data)),
        as_json=bool(request.flag("as_json")),
    )


def _missing(request: CliRequest) -> int:
    """Answer when the module is not loaded."""
    return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})


def _research_status_command(request: CliRequest) -> int:
    """Report the research posture."""
    module = _module(request)
    if module is None:
        return _missing(request)
    status = module.status()
    kind = str(status["kind"])
    return _outcome(request, kind, READ_CODES[kind], tuple(status["codes"]), dict(status["data"]))


def _research_packages_command(request: CliRequest) -> int:
    """Read the package ledger."""
    module = _module(request)
    if module is None:
        return _missing(request)
    broken = module.broken()
    if broken:
        return _outcome(
            request,
            "refused",
            READ_CODES["refused"],
            ("RSRCH_RECORD_INVALID",),
            {"broken": list(broken)},
        )
    rows = [
        {
            "package_id": str(item["package_id"]),
            "title": str(item["title"]),
            "state": str(item["state"]),
            "model": dict(item["model"]),
            "sources": len(list(item["sources"])),
            "claims": len(list(item["claims"])),
            "report_source_id": str(item["report_source_id"]),
        }
        for item in module.packages()
    ]
    kind = "listed" if rows else "empty"
    codes = ("RSRCH_LISTED",) if rows else ("RSRCH_EMPTY",)
    return _outcome(request, kind, READ_CODES[kind], codes, {"packages": rows, "total": len(rows)})


def _research_intake_command(request: CliRequest) -> int:
    """Intake one research package from an envelope file."""
    module = _module(request)
    if module is None:
        return _missing(request)
    where = str(request.option("file", ""))
    try:
        payload = json_loads(Path(where).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _outcome(
            request, "refused", INTAKE_CODES["refused"], ("RSRCH_PACKAGE_INVALID",), {"file": where}
        )
    if not isinstance(payload, dict):
        return _outcome(
            request, "refused", INTAKE_CODES["refused"], ("RSRCH_PACKAGE_INVALID",), {"file": where}
        )
    result = module.intake(payload, actor=acting_user(request, DEFAULT_ACTOR))
    return _outcome(request, result.kind, INTAKE_CODES[result.kind], result.codes, result.data)


def _research_claims_command(request: CliRequest) -> int:
    """List one package's claims."""
    module = _module(request)
    if module is None:
        return _missing(request)
    report = module.claims(str(request.option("package_id", "")))
    kind = str(report["kind"])
    return _outcome(request, kind, READ_CODES[kind], tuple(report["codes"]), dict(report["data"]))


def _research_verify_command(request: CliRequest) -> int:
    """Re-check one package's anchors."""
    module = _module(request)
    if module is None:
        return _missing(request)
    result = module.verify(str(request.option("package_id", "")))
    return _outcome(request, result.kind, VERIFY_CODES[result.kind], result.codes, result.data)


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


def _package_args() -> tuple[CliArgument, ...]:
    """The package one command acts on."""
    return (
        *_json_args(),
        CliArgument(
            ("package_id",),
            dest="package_id",
            metavar="PACKAGE_ID",
            nargs="?",
            default="",
            help="the research package to act on",
        ),
    )


def _intake_args() -> tuple[CliArgument, ...]:
    """The envelope file a research package arrives in."""
    return (
        *_json_args(),
        CliArgument(
            ("--file",),
            dest="file",
            metavar="FILE",
            help="a research package envelope validated against the pinned schema",
            type="str",
            required=True,
        ),
        CliArgument(
            ("--actor",),
            dest="actor",
            metavar="NAME",
            help="who brought the package in",
            type="str",
            default=DEFAULT_ACTOR,
        ),
    )


MODULE = ResearchModule()
