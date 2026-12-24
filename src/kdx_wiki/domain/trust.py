"""Trust tiers: the block a note carries, the hash it is bound to, the attestation ledger.

A tier is metadata on the note itself, never a folder. The block is machine-written and bound
to the hash of the body below it, so the block can never refer to itself and an edit can never
be mistaken for approval.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from kdx_wiki.contract.validate import validate_payload
from kdx_wiki.domain.transactions import hash_of, normalize_bytes

from .fsio import atomic_write_text
from .ids import id_path
from .jsonio import loads as json_loads

NL = chr(10)
CR = chr(13)

TRUST_CONTRACT = "trust.json"
ATTESTATION_SCHEMA = "attestation.schema.json"
DEFAULT_TIER = "bronze"
GOLD = "gold"
UNKNOWN = "unknown"
ORIGINS = ("external", "human", "ai", "mixed", "unknown")
ACTOR_KINDS = ("automation", "human", "machine")
INVALID_BLOCK = "TRUST_FRONT_MATTER_INVALID"
MOVE_CODE = "LAYOUT_MOVE_IDENTITY_KEPT"

EMITTED_CODES: tuple[str, ...] = (
    "TRUST_REPORTED",
    "TRUST_NOTES_EMPTY",
    "TRUST_NOTE_UNKNOWN",
    "TRUST_TIER_DEFAULTED",
    "TRUST_TIER_CURRENT",
    "TRUST_TIER_STALE",
    "TRUST_TIER_UNKNOWN",
    "TRUST_FRONT_MATTER_INVALID",
    "TRUST_CEILING_REACHED",
    "TRUST_HUMAN_REQUIRED",
    "TRUST_TIER_UNCHANGED",
    "TRUST_ATTESTATION_PREVIEWED",
    "TRUST_ATTESTATION_RECORDED",
    "TRUST_ATTESTATION_EMPTY",
    "TRUST_ATTESTATION_STALE",
    "TRUST_ATTESTATION_INVALID",
    "TRUST_CHANGE_QUEUED",
    "TRUST_PROVENANCE_INCOMPLETE",
    "TRUST_RECEIPT_MISSING",
)

HEX64 = re.compile(r"^[0-9a-f]{64}$")
ID16 = re.compile(r"^[a-z]{2,4}-[0-9a-f]{16}$")


@dataclass(frozen=True, slots=True)
class TrustRules:
    """What the pinned trust contract says a tier is and where its records live."""

    ranks: Mapping[str, int]
    order: tuple[str, ...]
    delimiter: str
    block_key: str
    fields: tuple[str, ...]
    required: tuple[str, ...]
    ceiling: str
    grantors: Mapping[str, tuple[str, ...]]
    origins: tuple[str, ...]
    attestation_folder: str
    max_notes: int
    note_glob: str
    layer: str
    case_type: str


def trust_rules(contract_dir: Path) -> TrustRules | None:
    """Read the pinned trust contract; a missing or malformed one is named, not guessed."""
    try:
        payload = json_loads((contract_dir / TRUST_CONTRACT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    block = payload.get("block")
    tiers = payload.get("tiers")
    if not isinstance(block, dict) or not isinstance(tiers, list):
        return None
    ranks: dict[str, int] = {}
    for item in tiers:
        if not isinstance(item, dict):
            return None
        name = str(item.get("name", ""))
        rank = item.get("rank")
        if not name or not isinstance(rank, int):
            return None
        ranks[name] = rank
    if DEFAULT_TIER not in ranks:
        return None
    grantors: dict[str, tuple[str, ...]] = {}
    declared = payload.get("grantors")
    if isinstance(declared, dict):
        for tier, kinds in declared.items():
            if isinstance(kinds, list):
                grantors[str(tier)] = tuple(str(kind) for kind in kinds)
    fields = _strings(block.get("fields"))
    required = _strings(block.get("required"))
    if not fields or not required or not any(item in fields for item in required):
        return None
    origins = tuple(str(item) for item in _strings(payload.get("origins")) if item in ORIGINS)
    return TrustRules(
        ranks=ranks,
        order=tuple(sorted(ranks, key=lambda name: ranks[name])),
        delimiter=str(block.get("delimiter", "---")) or "---",
        block_key=str(block.get("key", "kdx-wiki")) or "kdx-wiki",
        fields=fields,
        required=required,
        ceiling=str(payload.get("machine_ceiling", DEFAULT_TIER)) or DEFAULT_TIER,
        grantors=grantors,
        origins=origins or ORIGINS,
        attestation_folder=str(payload.get("attestation_folder", "")),
        max_notes=int(payload.get("max_notes_per_attestation", 0) or 0),
        note_glob=str(payload.get("note_glob", "*.md")) or "*.md",
        layer=str(payload.get("layer", "")),
        case_type=str(payload.get("case_type", "")),
    )


def _strings(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(str(item) for item in value if isinstance(item, (str, int)))


def rank_of(tier: str, rules: TrustRules) -> int:
    return int(rules.ranks.get(tier, -1))


def grant_allowed(tier: str, actor_kind: str, rules: TrustRules) -> bool:
    """Say whether an actor kind may hold a note at this tier."""
    kinds = rules.grantors.get(tier)
    if kinds is None:
        return False
    return actor_kind in kinds


def split_block(text: str, rules: TrustRules) -> tuple[str, str, str]:
    """Return the machine block, the rest of the note without it, and the problem.

    The block is the ``kdx-wiki:`` key of the note's one front matter, wherever Obsidian put it
    among the author's own properties. The rest is the note with only that key removed, so the
    author's properties and the body stay byte for byte what the author wrote and the bound
    hash covers them. A note labelled by an earlier version (a block of its own above the
    author's front matter) reads the same way and gives the same rest.
    """
    text = text.replace(CR + NL, NL)
    opener = rules.delimiter + NL
    if not text.startswith(opener):
        return "", text, ""
    lines = text.split(NL)
    end = next(
        (index for index in range(1, len(lines)) if lines[index].rstrip() == rules.delimiter),
        None,
    )
    key = rules.block_key + ":"
    if end is None:
        unclosed = any(line.rstrip() == key for line in lines[1:])
        return "", text, INVALID_BLOCK if unclosed else ""
    inner = lines[1:end]
    start = next((index for index, line in enumerate(inner) if line.rstrip() == key), None)
    if start is None:
        return "", text, ""
    stop = start + 1
    while stop < len(inner) and (inner[stop].startswith((" ", chr(9))) or not inner[stop].strip()):
        stop += 1
    block = NL.join(inner[start:stop])
    remaining = inner[:start] + inner[stop:]
    tail = NL.join(lines[end + 1 :])
    if not any(line.strip() for line in remaining):
        return block, tail, ""
    return block, NL.join([rules.delimiter, *remaining, rules.delimiter]) + NL + tail, ""


def compose(fields: Mapping[str, str], rest: str, rules: TrustRules) -> str:
    """Write the guarded block into the note's one front matter, creating it when absent."""
    return attach_block(render_inner(fields, rules), rest, rules)


def attach_block(block: str, rest: str, rules: TrustRules) -> str:
    """Put a block (``kdx-wiki:`` and its indented lines) last among the properties of ``rest``."""
    lines = block.split(NL)
    rest_lines = rest.split(NL)
    # The same opener split_block reads: the delimiter alone on the first line. A first line
    # such as "--- " is body text to the reader, so a block put below it would be lost.
    if rest_lines and rest_lines[0].removesuffix(CR) == rules.delimiter:
        for end in range(1, len(rest_lines)):
            if rest_lines[end].rstrip() == rules.delimiter:
                return NL.join([*rest_lines[:end], *lines, *rest_lines[end:]])
    return NL.join([rules.delimiter, *lines, rules.delimiter]) + NL + rest


def carry_block(live_text: str, new_text: str, rules: TrustRules) -> str:
    """Keep the live trust block on a rewritten note.

    Only the trust layer changes a block. Anyone else rewriting a note supplies a body; the
    block already on the note stays exactly as it was, so the new bytes read as stale instead
    of silently dropping a tier or accepting a block the writer made up. A note that has no
    usable block yet gets none from the writer either: the block it brings is taken off, so
    an approved revision never grants a tier the trust layer did not write.
    """
    live_block, _, live_problem = split_block(live_text, rules)
    new_block, new_rest, new_problem = split_block(new_text, rules)
    if new_problem:
        # The writer's header is never closed: its lines stay body text. A live block still
        # goes in front, so the note reads stale instead of losing its tier; without one the
        # note is left for a person to fix (the trust layer reports it and never trusts it).
        if live_block and not live_problem:
            return attach_block(live_block, new_text, rules)
        return new_text
    rest = new_rest if new_block else new_text
    # A writer may bring more than one block: with the first taken off, the next front matter
    # would be read as the note's own. Every block it brings is taken off. One that cannot be
    # read (an unclosed front matter) stays as body text: the live block then goes in front
    # of it, and without a live block the trust layer cannot read the note, never trusts it.
    while new_block:
        new_block, deeper, problem = split_block(rest, rules)
        if problem:
            break
        if new_block:
            rest = deeper
    if live_block and not live_problem:
        return attach_block(live_block, rest, rules)
    return rest


def parse_block(block: str, rules: TrustRules) -> tuple[dict[str, str], str]:
    """Read the guarded fields; a block that cannot be trusted is named, never guessed.

    Quotes around a value and any indentation are accepted, because Obsidian may rewrite them.
    """
    if not block:
        return {}, ""
    lines = [line for line in block.split(NL) if line.strip()]
    if not lines or lines[0].strip() != rules.block_key + ":":
        return {}, INVALID_BLOCK
    fields: dict[str, str] = {}
    for line in lines[1:]:
        key, separator, value = line.partition(":")
        key = key.strip().strip("\"'")
        value = value.strip().strip("\"'").strip()
        if not separator or not key or not value or key not in fields_ok(rules):
            return {}, INVALID_BLOCK
        if key in fields:
            return {}, INVALID_BLOCK
        fields[key] = value
    for key in rules.required:
        if key not in fields:
            return {}, INVALID_BLOCK
    if fields.get("tier") not in rules.ranks:
        return {}, INVALID_BLOCK
    if not HEX64.match(fields.get("bound_hash", "")):
        return {}, INVALID_BLOCK
    if fields.get("attestation", "") and not ID16.match(fields["attestation"]):
        return {}, INVALID_BLOCK
    if fields.get("origin", "") and fields["origin"] not in rules.origins:
        return {}, INVALID_BLOCK
    return fields, ""


def fields_ok(rules: TrustRules) -> tuple[str, ...]:
    return rules.fields


def render_inner(fields: Mapping[str, str], rules: TrustRules) -> str:
    """Write the ``kdx-wiki:`` key and its fields in the declared order, without delimiters."""
    lines = [rules.block_key + ":"]
    for key in rules.fields:
        value = fields.get(key, "")
        if value:
            lines.append("  " + key + ": " + value)
    return NL.join(lines)


def render_block(fields: Mapping[str, str], rules: TrustRules) -> str:
    """Write the block as a front matter of its own (the layout earlier versions wrote)."""
    return NL.join([rules.delimiter, render_inner(fields, rules), rules.delimiter]) + NL


def is_legacy_layout(text: str, rules: TrustRules) -> bool:
    """Whether a note still carries the block above a second front matter of the author's."""
    block, rest, problem = split_block(text, rules)
    if not block or problem:
        return False
    normal = text.replace(CR + NL, NL)
    opener = rules.delimiter + NL
    first_end = normal.find(NL + rules.delimiter + NL, len(opener))
    only_block = first_end >= 0 and all(
        line.startswith((" ", chr(9))) or not line.strip() or line.rstrip() == rules.block_key + ":"
        for line in normal[len(opener) : first_end].split(NL)
    )
    return only_block and rest.startswith(opener)


def body_hash(body: str) -> str:
    """Hash the body exactly as the transaction spine would write it."""
    return hash_of(normalize_bytes(body))


def read_note(
    path: Path,
    rules: TrustRules,
    backing: Callable[[Mapping[str, str], str], bool] | None = None,
) -> dict[str, Any]:
    """Read one note's tier state: current, stale, defaulted, or unknown.

    A Gold block is only a claim written in the note. When ``backing`` is given, Gold counts
    only if the callable confirms a human attestation record backs these exact fields and
    bytes; otherwise the claim is ignored and the note reads as the default tier.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return {
            "tier": UNKNOWN,
            "state": "unknown",
            "block": {},
            "body_hash": "",
            "problem": INVALID_BLOCK,
        }
    block, body, problem = split_block(text, rules)
    if problem:
        return {
            "tier": UNKNOWN,
            "state": "unknown",
            "block": {},
            "body_hash": "",
            "problem": problem,
        }
    live = body_hash(body)
    if not block:
        return {
            "tier": DEFAULT_TIER,
            "state": "defaulted",
            "block": {},
            "body_hash": live,
            "problem": "",
        }
    fields, problem = parse_block(block, rules)
    if problem:
        return {
            "tier": UNKNOWN,
            "state": "unknown",
            "block": {},
            "body_hash": live,
            "problem": problem,
        }
    if backing is not None and fields.get("tier") == GOLD and not backing(fields, live):
        return {
            "tier": DEFAULT_TIER,
            "state": "defaulted",
            "block": {},
            "body_hash": live,
            "problem": "",
        }
    state = "current" if fields.get("bound_hash") == live else "stale"
    return {
        "tier": str(fields["tier"]),
        "state": state,
        "block": fields,
        "body_hash": live,
        "problem": "",
    }


def plan_id_for(tier: str, notes: Sequence[Mapping[str, str]]) -> str:
    """Bind a preview to the exact notes and body hashes it saw."""
    payload = {
        "tier": tier,
        "notes": [[str(item["path"]), str(item["body_hash"])] for item in notes],
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def attestation_id_for(plan_id: str, tier: str, sequence: int = 0) -> str:
    """The id of the Nth grant of one plan; the first grant keeps the historical id."""
    payload: dict[str, Any] = {"plan_id": plan_id, "tier": tier}
    if sequence:
        payload["sequence"] = sequence
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
    return "at-" + digest[:16]


def batch_subject(plan_id: str, index: int, sequence: int = 0) -> str:
    """One idempotence key per attestation batch; a colon inside would break the journal pattern."""
    suffix = "s" + str(sequence) if sequence else ""
    return "attest:" + plan_id[:24] + suffix + "_" + str(index)


def change_subject(path: str, tier: str, body_hash: str, sequence: int = 0) -> str:
    """One idempotence key per tier change, bound to the bytes and to how often they changed."""
    payload: dict[str, Any] = {"path": path, "tier": tier, "bound": body_hash}
    if sequence:
        payload["sequence"] = sequence
    return (
        "trust:"
        + hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:32]
    )


def attestation_folder_for(root: Path, rules: TrustRules) -> Path:
    return root / rules.attestation_folder


def new_attestation(
    *,
    attestation_id: str,
    plan_id: str,
    tier: str,
    actor: str,
    actor_kind: str,
    notes: Sequence[Mapping[str, str]],
    receipts: Sequence[str],
    stamps: Mapping[str, str],
) -> dict[str, Any]:
    return {
        "schema_version": "1",
        "attestation_id": attestation_id,
        "plan_id": plan_id,
        "tier": tier,
        "actor": actor,
        "actor_kind": actor_kind,
        "notes": [dict(item) for item in notes],
        "receipts": list(receipts),
        "stamps": dict(stamps),
    }


def save_attestation(
    folder: Path, record: Mapping[str, Any], schema: Mapping[str, Any] | None
) -> Path:
    """Write one durable attestation, refusing a record that breaks its pinned schema."""
    folder.mkdir(parents=True, exist_ok=True)
    if schema is not None:
        problems = validate_payload(dict(record), schema)
        if problems:
            from kdx_wiki.errors import ContractViolation

            raise ContractViolation(
                "attestation record is invalid: " + "; ".join(problems[:4]),
                hint="Report it: the trust ledger is a contract failure.",
            )
    path = id_path(folder, str(record["attestation_id"]))
    atomic_write_text(path, json.dumps(dict(record), indent=2, sort_keys=True) + NL)
    return path


def load_attestations(folder: Path, schema: Mapping[str, Any] | None) -> tuple[dict[str, Any], ...]:
    if not folder.is_dir():
        return ()
    found: list[dict[str, Any]] = []
    for path in sorted(folder.glob("*.json")):
        try:
            payload = json_loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(payload, dict):
            found.append(payload)
    if schema is not None:
        found = [item for item in found if not validate_payload(item, schema)]
    return tuple(found)


def broken_attestations(folder: Path, schema: Mapping[str, Any] | None) -> tuple[str, ...]:
    """Name the attestation records that no longer satisfy their pinned schema."""
    if schema is None or not folder.is_dir():
        return ()
    broken: list[str] = []
    for path in sorted(folder.glob("*.json")):
        try:
            payload = json_loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            broken.append(path.name)
            continue
        if not isinstance(payload, dict) or validate_payload(payload, schema):
            broken.append(path.name)
    return tuple(broken)


def attestation_for(
    records: Sequence[Mapping[str, Any]], attestation_id: str
) -> Mapping[str, Any] | None:
    for record in records:
        if str(record.get("attestation_id", "")) == attestation_id:
            return record
    return None


def move_edges(receipts: Sequence[Any]) -> dict[str, set[str]]:
    """The durable rename edges, read from the receipts that recorded a reviewed move.

    A reviewed move is one receipt that creates a path and deletes another over the same
    bytes, carrying LAYOUT_MOVE_IDENTITY_KEPT. That pair is a note's identity surviving a
    folder change: the two paths name one note. Nothing here reads prose, file dates, or a
    path pattern — the ledger is the only authority.
    """
    edges: dict[str, set[str]] = {}
    for receipt in receipts:
        codes = {str(code) for code in getattr(receipt, "reason_codes", ())}
        if MOVE_CODE not in codes:
            continue
        created: dict[str, str] = {}
        for operation in getattr(receipt, "operations", ()):
            if str(operation.action) == "create_note" and operation.after_hash:
                created[str(operation.after_hash)] = str(operation.target)
        for operation in getattr(receipt, "operations", ()):
            if str(operation.action) != "delete_note" or not operation.before_hash:
                continue
            twin = created.get(str(operation.before_hash))
            if not twin:
                continue
            edges.setdefault(str(operation.target), set()).add(twin)
            edges.setdefault(twin, set()).add(str(operation.target))
    return edges


def path_aliases(edges: Mapping[str, set[str]], path: str) -> frozenset[str]:
    """Every path that has named this note, following the durable rename edges."""
    seen = {path}
    frontier = [path]
    while frontier:
        for other in edges.get(frontier.pop(), ()):
            if other not in seen:
                seen.add(other)
                frontier.append(other)
    return frozenset(seen)


def attestations_for_path(
    records: Sequence[Mapping[str, Any]], path: str, aliases: Iterable[str] = ()
) -> tuple[Mapping[str, Any], ...]:
    """Every attestation that names one note, newest first.

    An attestation names a note, not a folder: the paths an attestation recorded are the
    paths that note has had, so a reviewed move does not orphan the grant. The attestation
    record itself is never rewritten — the durable move ledger is what says which paths name
    the same note.
    """
    names = {path, *aliases}
    found = [
        record
        for record in records
        if any(str(item.get("path", "")) in names for item in record.get("notes", []))
    ]
    return tuple(reversed(found))


def gold_backed(
    records: Sequence[Mapping[str, Any]],
    relative: str,
    fields: Mapping[str, str],
    aliases: Iterable[str] = (),
) -> bool:
    """Whether a human Gold attestation record names this note and the hash the block binds."""
    wanted = str(fields.get("attestation", ""))
    bound = str(fields.get("bound_hash", ""))
    record = attestation_for(records, wanted) if wanted else None
    if record is None or str(record.get("tier", "")) != GOLD:
        return False
    if str(record.get("actor_kind", "")) != "human":
        return False
    names = {relative, *aliases}
    return any(
        str(item.get("path", "")) in names and str(item.get("body_hash", "")) == bound
        for item in record.get("notes", [])
    )


def verification_leg(
    records: Sequence[Mapping[str, Any]],
    path: str,
    live_hash: str,
    aliases: Iterable[str] = (),
) -> tuple[list[dict[str, Any]], bool]:
    """The trust grants that name this note, and whether each still matches the live bytes."""
    names = {path, *aliases}
    events: list[dict[str, Any]] = []
    for record in attestations_for_path(records, path, aliases):
        bound = ""
        for item in record.get("notes", []):
            if str(item.get("path", "")) in names:
                bound = str(item.get("body_hash", ""))
                break
        events.append(
            {
                "attestation_id": str(record.get("attestation_id", "")),
                "tier": str(record.get("tier", "")),
                "actor": str(record.get("actor", "")),
                "actor_kind": str(record.get("actor_kind", "")),
                "current": bound == live_hash,
            }
        )
    return events, any(bool(item["current"]) for item in events)
