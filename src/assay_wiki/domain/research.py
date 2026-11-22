"""research: generated reports as context, with anchors that must verify or the package fails.

A research package says what a model read and what it concluded. Only excerpts that appear
verbatim in captured originals may support a claim, and a package that cannot show them is
refused whole. This layer owns the declarations, the deterministic anchor verification, the
ids, and the durable package ledger.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from assay_wiki.contract.validate import validate_payload
from assay_wiki.errors import ContractViolation

from .fsio import atomic_write_text
from .ids import id_path
from .jsonio import loads as json_loads

NL = chr(10)

RESEARCH_CONTRACT: str = "research.json"
INTAKE_SCHEMA: str = "schemas/research_intake.schema.json"
PACKAGE_SCHEMA: str = "schemas/package.schema.json"

STATE_CURRENT: str = "current"
STATE_STALE: str = "stale"

CONTEXT_ONLY: bool = True

EMITTED_CODES: tuple[str, ...] = (
    "RSRCH_PACKAGE_INVALID",
    "RSRCH_READY",
    "RSRCH_EMPTY",
    "RSRCH_LISTED",
    "RSRCH_INTAKE",
    "RSRCH_DUPLICATE",
    "RSRCH_CONTEXT_ONLY",
    "RSRCH_NO_SOURCES",
    "RSRCH_SOURCE_UNKNOWN",
    "RSRCH_ANCHOR_UNVERIFIED",
    "RSRCH_NO_CLAIMS",
    "RSRCH_BODY_MISSING",
    "RSRCH_MODEL_UNNAMED",
    "RSRCH_PACKAGE_UNKNOWN",
    "RSRCH_VERIFIED",
    "RSRCH_ANCHOR_STALE",
    "RSRCH_CLAIM_UNVERIFIED",
    "RSRCH_LIMIT_EXCEEDED",
    "RSRCH_RECORD_INVALID",
)


@dataclass(frozen=True, slots=True)
class ResearchRules:
    """The pinned research contract."""

    package_folder: str
    capture_folder: str
    state_folder: str
    package_prefix: str
    claim_prefix: str
    max_sources: int
    max_claims: int
    max_anchors_per_claim: int
    min_excerpt_chars: int
    max_excerpt_chars: int
    max_body_chars: int
    max_title_chars: int
    model_name_pattern: str


def research_rules(contract_dir: Path) -> ResearchRules | None:
    """Read the pinned research contract."""
    try:
        payload = json_loads((contract_dir / RESEARCH_CONTRACT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    return ResearchRules(
        package_folder=str(payload.get("package_folder", "data/research/packages")),
        capture_folder=str(payload.get("capture_folder", "raw/research")),
        state_folder=str(payload.get("state_folder", "var/research")),
        package_prefix=str(payload.get("package_prefix", "rp-")),
        claim_prefix=str(payload.get("claim_prefix", "cl-")),
        max_sources=int(payload.get("max_sources", 12)),
        max_claims=int(payload.get("max_claims", 24)),
        max_anchors_per_claim=int(payload.get("max_anchors_per_claim", 4)),
        min_excerpt_chars=int(payload.get("min_excerpt_chars", 12)),
        max_excerpt_chars=int(payload.get("max_excerpt_chars", 300)),
        max_body_chars=int(payload.get("max_body_chars", 20000)),
        max_title_chars=int(payload.get("max_title_chars", 120)),
        model_name_pattern=str(payload.get("model_name_pattern", r"^[a-z0-9][a-z0-9._-]{0,39}$")),
    )


DEFAULT_CAPTURE = "raw/research"


def safe_capture_folder(value: str, default: str = DEFAULT_CAPTURE) -> str:
    """A report body is captured under raw/; anything else falls back to the default."""
    from .layout import normalize_layer_name

    folder = normalize_layer_name(value)
    if not folder.startswith("raw/"):
        return default
    return folder


def package_id_for(
    model: Mapping[str, str],
    body: str,
    source_ids: Sequence[str],
    claims: Sequence[Mapping[str, Any]],
) -> str:
    """Identify one package by what generated it, what it says, and what it cites."""
    payload = json.dumps(
        [
            str(model.get("name", "")),
            str(model.get("version", "")),
            body,
            sorted(source_ids),
            [
                [str(row["text"]), [str(item["excerpt"]) for item in row["anchors"]]]
                for row in claims
            ],
        ],
        sort_keys=True,
    )
    return "rp-" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def claim_id_for(text: str) -> str:
    """Identify one claim by its text."""
    return "cl-" + hashlib.sha256(normalize(str(text)).encode("utf-8")).hexdigest()[:12]


def report_slug(title: str, body: str) -> str:
    """Name the captured report file for one package."""
    digest = hashlib.sha256((str(title) + "\x00" + body).encode("utf-8")).hexdigest()
    return "research-" + digest[:12] + ".md"


def normalize(text: str) -> str:
    """Collapse whitespace, so an anchor matches a re-wrapped capture."""
    return " ".join(str(text).split())


def find_anchor(text: str, excerpt: str) -> int:
    """Where an excerpt appears in captured text, or -1 when it does not."""
    return normalize(text).find(normalize(excerpt))


def anchor_ok(rules: ResearchRules, excerpt: str) -> bool:
    """Whether an excerpt is inside the pinned length bounds."""
    clean = normalize(excerpt)
    return rules.min_excerpt_chars <= len(clean) <= rules.max_excerpt_chars


def verify_anchors(
    rules: ResearchRules, claims: Sequence[Mapping[str, Any]], bodies: Mapping[str, str]
) -> tuple[tuple[dict[str, Any], ...], tuple[dict[str, Any], ...]]:
    """Check every anchor against the captured bytes of the source it cites."""
    rows: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    for claim in claims:
        claim_id = str(claim["claim_id"])
        for anchor in claim["anchors"]:
            source_id = str(anchor["source_id"])
            excerpt = str(anchor["excerpt"])
            body = bodies.get(source_id)
            offset = -1 if body is None else find_anchor(body, excerpt)
            inside = anchor_ok(rules, excerpt)
            verified = body is not None and offset >= 0 and inside
            rows.append(
                {
                    "claim_id": claim_id,
                    "source_id": source_id,
                    "offset": max(offset, 0),
                    "verified": verified,
                }
            )
            if not verified:
                failures.append(
                    {
                        "claim_id": claim_id,
                        "source_id": source_id,
                        "excerpt": excerpt[: rules.max_excerpt_chars],
                        "reason": "unbounded" if body is not None and not inside else "not_found",
                    }
                )
    return tuple(rows), tuple(failures)


def package_folder_for(root: Path, rules: ResearchRules) -> Path:
    """The durable research package ledger."""
    return root / rules.package_folder


def save_package(folder: Path, record: Mapping[str, Any], schema: Mapping[str, Any]) -> Path:
    """Write one durable research package, refusing to write a broken one."""
    problems = validate_payload(dict(record), schema)
    if problems:
        raise ContractViolation(
            "research package record is invalid: " + "; ".join(str(item) for item in problems[:4]),
            hint="Report it: the research ledger is a contract failure.",
        )
    folder.mkdir(parents=True, exist_ok=True)
    path = id_path(folder, str(record["package_id"]))
    atomic_write_text(path, json.dumps(dict(record), indent=2, sort_keys=True) + NL)
    return path


def read_packages(
    folder: Path, schema: Mapping[str, Any]
) -> tuple[tuple[dict[str, Any], ...], tuple[str, ...]]:
    """Read the package ledger and name the records that broke their contract."""
    if not folder.is_dir():
        return (), ()
    good: list[dict[str, Any]] = []
    broken: list[str] = []
    for path in sorted(folder.glob("rp-*.json")):
        try:
            payload = json_loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            broken.append(path.name)
            continue
        if isinstance(payload, dict) and not validate_payload(payload, schema):
            good.append(payload)
        else:
            broken.append(path.name)
    return tuple(good), tuple(broken)


def source_ids_in(rows: Iterable[Mapping[str, Any]]) -> tuple[str, ...]:
    """The sources one package cites, in order."""
    return tuple(str(row["source_id"]) for row in rows)


def model_named(rules: ResearchRules, model: Mapping[str, Any]) -> bool:
    """Whether the generating model is named the way the contract expects."""
    name = str(model.get("name", ""))
    version = str(model.get("version", ""))
    if not name or not version:
        return False
    try:
        return re.fullmatch(rules.model_name_pattern, name) is not None
    except re.error:
        return False
