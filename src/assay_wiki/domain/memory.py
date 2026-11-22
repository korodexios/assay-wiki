"""memory: the boundary a recalled item has to cross, and the ledgers that prove it.

Memory is advice: never evidence, never permission. The kit holds no provider credential and
makes no provider call; a host hands the recalled items to the kit, which bounds them,
classifies each one as used, ignored, or blocked, and records what it did. This layer owns the
declarations, the deterministic classification, the ids, and the durable records.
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

MEMORY_CONTRACT: str = "memory.json"
RECALL_SCHEMA: str = "schemas/recall.schema.json"
ACK_SCHEMA: str = "schemas/ack.schema.json"
EXPORT_SCHEMA: str = "schemas/export.schema.json"

DISPOSITION_USED: str = "used"
DISPOSITION_IGNORED: str = "ignored"
DISPOSITION_BLOCKED: str = "blocked"

OUTCOME_RECALLED: str = "recalled"
OUTCOME_EMPTY: str = "empty"
OUTCOME_FAILED: str = "failed"

WHY_AUTHORITY: str = "authority"
WHY_BOUND: str = "bound"
WHY_PATH: str = "unknown_path"

EMITTED_CODES: tuple[str, ...] = (
    "MEM_READY",
    "MEM_ABSENT",
    "MEM_RECALLED",
    "MEM_EMPTY",
    "MEM_USED",
    "MEM_IGNORED",
    "MEM_BLOCKED_INJECTION",
    "MEM_LIMIT_EXCEEDED",
    "MEM_SCAN_FIRST",
    "MEM_PROVIDER_FAILED",
    "MEM_ACK_RECORDED",
    "MEM_ACK_DUPLICATE",
    "MEM_EPISODE_UNKNOWN",
    "MEM_RECORD_INVALID",
    "MEM_IMPORTED",
    "MEM_IMPORT_INVALID",
    "MEM_IMPORT_DUPLICATE",
)


@dataclass(frozen=True, slots=True)
class MemoryRules:
    """The pinned memory contract."""

    recall_folder: str
    ack_folder: str
    plan_folder: str
    recall_prefix: str
    ack_prefix: str
    capture_folder: str
    max_recalled_per_run: int
    max_summary_chars: int
    max_items_per_export: int
    dispositions: tuple[str, ...]
    authority_patterns: tuple[str, ...]


def memory_rules(contract_dir: Path) -> MemoryRules | None:
    """Read the pinned memory contract."""
    try:
        payload = json_loads((contract_dir / MEMORY_CONTRACT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    patterns = payload.get("authority_patterns", [])
    dispositions = payload.get("dispositions", [])
    return MemoryRules(
        recall_folder=str(payload.get("recall_folder", "data/memory/recalls")),
        ack_folder=str(payload.get("ack_folder", "data/memory/acks")),
        plan_folder=str(payload.get("plan_folder", "var/memory/plans")),
        recall_prefix=str(payload.get("recall_prefix", "mr-")),
        ack_prefix=str(payload.get("ack_prefix", "mk-")),
        capture_folder=str(payload.get("capture_folder", "raw/memory")),
        max_recalled_per_run=int(payload.get("max_recalled_per_run", 8)),
        max_summary_chars=int(payload.get("max_summary_chars", 400)),
        max_items_per_export=int(payload.get("max_items_per_export", 1)),
        dispositions=tuple(str(item) for item in dispositions if isinstance(item, str)),
        authority_patterns=tuple(str(item) for item in patterns if isinstance(item, str)),
    )


def episode_id_for(provider: str, summary: str) -> str:
    """Identify one recalled item by what the provider said about it."""
    payload = json.dumps([provider, summary], sort_keys=True)
    return "ep-" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


def recall_id_for(
    provider: str, episodes: Sequence[str], outcome: str, error: str, sequence: int
) -> str:
    """Identify one recall event: the same items twice is two events, not one."""
    payload = json.dumps([provider, sorted(episodes), outcome, error, sequence], sort_keys=True)
    return "mr-" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def ack_id_for(episode: str, action: str) -> str:
    """Identify one retention acknowledgement, so a retry is the same record."""
    payload = json.dumps([episode, action], sort_keys=True)
    return "mk-" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def export_slug(body: str) -> str:
    """Name the captured file for one exported memory body."""
    return "memory-" + hashlib.sha256(body.encode("utf-8")).hexdigest()[:12] + ".md"


def asks_for_authority(rules: MemoryRules, text: str) -> bool:
    """Whether a recalled item tried to grant itself authority."""
    for pattern in rules.authority_patterns:
        try:
            if re.search(pattern, text, re.IGNORECASE):
                return True
        except re.error:
            continue
    return False


def classify(rules: MemoryRules, item: Mapping[str, Any], live: Iterable[str]) -> tuple[str, str]:
    """Decide one recalled item: used, ignored, or blocked, and why."""
    summary = str(item.get("summary", ""))
    if asks_for_authority(rules, summary):
        return DISPOSITION_BLOCKED, WHY_AUTHORITY
    where = str(item.get("path", ""))
    if where and where not in set(live):
        return DISPOSITION_IGNORED, WHY_PATH
    return DISPOSITION_USED, ""


def normalize_items(
    rules: MemoryRules, items: Sequence[Mapping[str, Any]], provider: str
) -> list[dict[str, Any]]:
    """Give every recalled item an identity and a bounded summary, in the order it arrived."""
    rows: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, Mapping):
            continue
        summary = " ".join(str(item.get("summary") or "").split())[: rules.max_summary_chars]
        if not summary:
            continue
        episode = str(item.get("episode_id", ""))
        if not re.fullmatch(r"ep-[0-9a-f]{12}", episode):
            episode = episode_id_for(provider, summary)
        rows.append(
            {
                "episode_id": episode,
                "summary": summary,
                "path": str(item.get("path", "")),
                "origin": "provider",
            }
        )
    return rows


def recall_folder_for(root: Path, rules: MemoryRules) -> Path:
    """The durable recall ledger."""
    return root / rules.recall_folder


def ack_folder_for(root: Path, rules: MemoryRules) -> Path:
    """The durable retention acknowledgement ledger."""
    return root / rules.ack_folder


def save_record(
    folder: Path, record: Mapping[str, Any], schema: Mapping[str, Any], key: str, label: str
) -> Path:
    """Write one durable memory record, refusing to write a broken one."""
    problems = validate_payload(dict(record), schema)
    if problems:
        raise ContractViolation(
            f"{label} record is invalid: " + "; ".join(str(item) for item in problems[:4]),
            hint="Report it: the memory ledger is a contract failure.",
        )
    folder.mkdir(parents=True, exist_ok=True)
    path = id_path(folder, str(record[key]))
    atomic_write_text(path, json.dumps(dict(record), indent=2, sort_keys=True) + NL)
    return path


def read_records(
    folder: Path, schema: Mapping[str, Any], pattern: str
) -> tuple[tuple[dict[str, Any], ...], tuple[str, ...]]:
    """Read a memory ledger and name the records that broke their contract."""
    if not folder.is_dir():
        return (), ()
    good: list[dict[str, Any]] = []
    broken: list[str] = []
    for path in sorted(folder.glob(pattern)):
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
