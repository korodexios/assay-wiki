"""gardening: explicit, delta-driven care for the knowledge layer, always through Review.

Gardening notices what a growing knowledge base gets wrong — unlinked neighbours, declared
lineage that points nowhere, cycles, orphans, empty synthesis — and it never fixes anything
by itself. Every piece of work it proposes is an ordinary allowlisted mutation that enters
Review as an independently decidable child. This layer owns the declarations, the
deterministic delta computation, the ids, and the plan ledger.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote

from kdx_wiki.contract.validate import validate_payload
from kdx_wiki.errors import ContractViolation

from .fsio import atomic_write_text
from .ids import id_path
from .jsonio import loads as json_loads

NL = chr(10)

GARDENING_CONTRACT: str = "gardening.json"
PLAN_SCHEMA: str = "schemas/garden_plan.schema.json"

STATE_PLANNED: str = "planned"
STATE_PROPOSED: str = "proposed"
STATE_APPLIED: str = "applied"
STATE_PARTIAL: str = "partial"
STATE_STALE: str = "stale"

ACTION_ADD_LINK: str = "add_link"

EMITTED_CODES: tuple[str, ...] = (
    "GARD_READY",
    "GARD_EMPTY",
    "GARD_PLANNED",
    "GARD_QUEUED",
    "GARD_APPLIED",
    "GARD_REPLAYED",
    "GARD_HELD",
    "GARD_ORPHAN_FOUND",
    "GARD_DUPLICATE_LINK",
    "GARD_CYCLE_HELD",
    "GARD_LINEAGE_UNRESOLVED",
    "GARD_EMPTY_SYNTHESIS",
    "GARD_SYNTHESIS_PROTECTED",
    "GARD_SOURCES_REQUIRED",
    "GARD_TARGET_REFUSED",
    "GARD_LIMIT_EXCEEDED",
    "GARD_PLAN_UNKNOWN",
    "GARD_STALE",
    "GARD_RECORD_INVALID",
)


@dataclass(frozen=True, slots=True)
class GardeningRules:
    """The pinned gardening contract."""

    plan_folder: str
    state_folder: str
    plan_prefix: str
    op_prefix: str
    case_kind: str
    action: str
    max_ops_per_plan: int
    max_notes: int
    min_overlap: int
    min_word_chars: int
    synthesis_heading: str
    protected_synthesis: str
    lineage_key: str
    link_heading: str


def gardening_rules(contract_dir: Path) -> GardeningRules | None:
    """Read the pinned gardening contract."""
    try:
        payload = json_loads((contract_dir / GARDENING_CONTRACT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    return GardeningRules(
        plan_folder=str(payload.get("plan_folder", "data/garden/plans")),
        state_folder=str(payload.get("state_folder", "var/garden")),
        plan_prefix=str(payload.get("plan_prefix", "gp-")),
        op_prefix=str(payload.get("op_prefix", "go-")),
        case_kind=str(payload.get("case_kind", "garden_link")),
        action=str(payload.get("action", ACTION_ADD_LINK)),
        max_ops_per_plan=int(payload.get("max_ops_per_plan", 20)),
        max_notes=int(payload.get("max_notes", 200)),
        min_overlap=int(payload.get("min_overlap", 1)),
        min_word_chars=int(payload.get("min_word_chars", 4)),
        synthesis_heading=str(payload.get("synthesis_heading", "## Synthesis")),
        protected_synthesis=str(payload.get("protected_synthesis", "human")),
        lineage_key=str(payload.get("lineage_key", "lineage")),
        link_heading=str(payload.get("link_heading", "## Related")),
    )


def plan_id_for(operations: Sequence[Mapping[str, Any]], fingerprint: str) -> str:
    """Identify one plan by the exact work it proposes and the state it saw."""
    payload = json.dumps(
        [
            fingerprint,
            [
                [str(row["source_note"]), str(row["target_note"]), str(row["base_hash"])]
                for row in operations
            ],
        ],
        sort_keys=True,
    )
    return "gp-" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def op_id_for(source_note: str, target_note: str) -> str:
    """Identify one proposed link."""
    payload = json.dumps([source_note, target_note], sort_keys=True)
    return "go-" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


def title_words(title: str, min_word_chars: int) -> set[str]:
    """The deterministic topic words of a note title."""
    words = re.split(r"[\W_]+", str(title).lower())
    return {word for word in words if len(word) >= max(min_word_chars, 1)}


def shared_words(left: set[str], right: set[str]) -> tuple[str, ...]:
    """The topic words two notes share, in sorted order."""
    return tuple(sorted(left & right))


def front_matter(text: str) -> dict[str, str]:
    """Read the flat kdx-wiki block from a note's front matter, deterministically."""
    lines = str(text).split(NL)
    if not lines or lines[0].strip() != "---":
        return {}
    fields: dict[str, str] = {}
    inside = False
    for line in lines[1:]:
        if line.strip() == "---":
            break
        stripped = line.strip()
        if stripped == "kdx-wiki:":
            inside = True
            continue
        if inside:
            if not line.startswith(("  ", "\t")):
                inside = False
                continue
            if ":" not in stripped:
                continue
            key, _, value = stripped.partition(":")
            fields[key.strip()] = value.strip()
    return fields


def lineage_of(fields: Mapping[str, str], key: str) -> tuple[str, ...]:
    """The lineage a note declares, in the order it declared it."""
    raw = str(fields.get(key, ""))
    return tuple(part.strip() for part in raw.split(";") if part.strip())


def synthesis_empty(text: str, heading: str) -> bool:
    """Whether a note carries the synthesis heading with nothing under it."""
    body = str(text)
    index = body.find(heading)
    if index < 0:
        return False
    tail = body[index + len(heading) :]
    next_heading = tail.find(NL + "#")
    section = tail if next_heading < 0 else tail[:next_heading]
    return not section.strip()


def relative_link(source_note: str, target_note: str) -> str:
    """The link text that points from one knowledge note to another."""
    source_parts = PurePosixPath(source_note).parent.parts
    target_parts = PurePosixPath(target_note).parts
    common = 0
    while (
        common < len(source_parts)
        and common < len(target_parts) - 1
        and source_parts[common] == target_parts[common]
    ):
        common += 1
    ups = len(source_parts) - common
    return "../" * ups + "/".join(target_parts[common:])


def _link_target(source_note: str, target_note: str) -> str:
    """The relative link, percent-encoded so a space cannot break the markdown."""
    return quote(relative_link(source_note, target_note), safe="/")


def link_present(text: str, source_note: str, target_note: str) -> bool:
    """Whether the note already links to the target note, in any written form."""
    body = str(text)
    quote_mark = chr(34)
    relative = relative_link(source_note, target_note)
    forms = {relative, quote(relative, safe="/"), target_note}
    if PurePosixPath(source_note).parent == PurePosixPath(target_note).parent:
        name = PurePosixPath(target_note).name
        forms |= {name, quote(name, safe="/"), "./" + name}
    return any(
        "](" + form + ")" in body or "](" + quote_mark + form + quote_mark + ")" in body
        for form in forms
    )


def with_link(text: str, source_note: str, target_note: str, heading: str) -> str:
    """The note text with one link line added under the link heading (a whole line)."""
    crlf = chr(13) + NL
    eol = crlf if crlf in str(text) else NL
    line = (
        "- ["
        + PurePosixPath(target_note).stem
        + "]("
        + _link_target(source_note, target_note)
        + ")"
    )
    lines = str(text).replace(crlf, NL).rstrip(NL).split(NL)
    for index, existing in enumerate(lines):
        if existing.strip() == heading.strip():
            lines.insert(index + 1, line)
            return eol.join(lines) + eol
    lines.extend(["", heading, line])
    return eol.join(lines) + eol


def closes_cycle(edges: Mapping[str, Iterable[str]], source: str, target: str) -> bool:
    """Whether adding source -> target would close a cycle."""
    seen: set[str] = set()
    queue: list[str] = [target]
    while queue:
        current = queue.pop(0)
        if current == source:
            return True
        if current in seen:
            continue
        seen.add(current)
        queue.extend(str(item) for item in edges.get(current, ()))
    return False


def is_orphan(
    path: str, inbound: Mapping[str, int], outbound: Iterable[str], declared: Iterable[str]
) -> bool:
    """Whether a note connects to nothing and declares no lineage."""
    if int(inbound.get(path, 0)) > 0:
        return False
    if any(str(item) for item in outbound):
        return False
    return not any(str(item) for item in declared)


def plan_folder_for(root: Path, rules: GardeningRules) -> Path:
    """The durable garden plan ledger."""
    return root / rules.plan_folder


def save_plan(folder: Path, plan: Mapping[str, Any], schema: Mapping[str, Any]) -> Path:
    """Write one durable garden plan, refusing to write a broken one."""
    problems = validate_payload(dict(plan), schema)
    if problems:
        raise ContractViolation(
            "garden plan is invalid: " + "; ".join(str(item) for item in problems[:4]),
            hint="Report it: the garden ledger is a contract failure.",
        )
    folder.mkdir(parents=True, exist_ok=True)
    path = id_path(folder, str(plan["plan_id"]))
    atomic_write_text(path, json.dumps(dict(plan), indent=2, sort_keys=True) + NL)
    return path


def load_plan(folder: Path, plan_id: str) -> dict[str, Any] | None:
    """Read one garden plan by id."""
    path = id_path(folder, plan_id)
    if not path.is_file():
        return None
    try:
        payload = json_loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def read_plans(
    folder: Path, schema: Mapping[str, Any]
) -> tuple[tuple[dict[str, Any], ...], tuple[str, ...]]:
    """Read the plan ledger and name the plans that broke their contract."""
    if not folder.is_dir():
        return (), ()
    good: list[dict[str, Any]] = []
    broken: list[str] = []
    for path in sorted(folder.glob("gp-*.json")):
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


def knowledge_target_ok(path: str, wiki_folder: str) -> bool:
    """Whether a garden target sits inside the knowledge layer and nothing else."""
    pure = PurePosixPath(path)
    if pure.is_absolute() or ".." in pure.parts or not pure.parts:
        return False
    return pure.parts[0] == wiki_folder and pure.suffix == ".md"
