"""corpus: declared documentation types, versioned adapters, and the durable corpus ledger.

A corpus is external documentation the kit refreshes. This layer owns the pinned adapter
declarations, the deterministic classification and normalization, the checks that make adapter
output fail closed, and the durable records of what was registered and refreshed. It never
captures, applies, or opens a case: the module drives the ordinary spine."""

from __future__ import annotations

import hashlib
import json
import posixpath
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from assay_wiki.contract.validate import validate_payload
from assay_wiki.domain.sources import body_hash_of as identity_body_hash
from assay_wiki.domain.transactions import hash_of
from assay_wiki.errors import ContractViolation

from .fsio import sorted_posix
from .ids import id_path
from .jsonio import loads as json_loads
from .shards import read_chunked, write_chunked

NL = chr(10)
FENCE = chr(96) * 3

ADAPTERS_CONTRACT: str = "adapters.json"
CORPUS_SCHEMA: str = "schemas/corpus.schema.json"
REFRESH_SCHEMA: str = "schemas/refresh.schema.json"

ACTION_UNCHANGED: str = "unchanged"
ACTION_FORMATTING: str = "formatting_only"
ACTION_CONTENT: str = "content_changed"
ACTION_NEW: str = "new"
ACTION_REMOVED: str = "removed"

WRITING_ACTIONS: tuple[str, ...] = (ACTION_NEW, ACTION_CONTENT)

EMITTED_CODES: tuple[str, ...] = (
    "CORPUS_CLASSIFIED",
    "CORPUS_REFRESHED",
    "CORPUS_APPLIED",
    "CORPUS_NO_CHANGE",
    "CORPUS_FORMATTING_ONLY",
    "CORPUS_PLAN_REPLAYED",
    "CORPUS_REOPENED",
    "CORPUS_TYPE_UNKNOWN",
    "CORPUS_TYPE_AMBIGUOUS",
    "CORPUS_CONTENT_LOST",
    "CORPUS_LINK_BROKEN",
    "CORPUS_HELD",
    "CORPUS_SCOPE_EXCEEDED",
    "CORPUS_STALE",
    "CORPUS_ADAPTER_MISMATCH",
    "CORPUS_ADAPTER_UNKNOWN",
    "CORPUS_NAME_INVALID",
    "CORPUS_PLAN_UNKNOWN",
    "CORPUS_RECORD_INVALID",
    "CORPUS_FETCH_UNDECLARED",
    "CORPUS_FETCH_FAILED",
    "CORPUS_FETCH_UNSAFE",
    "CORPUS_UPSTREAM_SAME",
)

IGNORED_FOLDERS: frozenset[str] = frozenset(
    {".obsidian", ".trash", ".git", "attachments", "_attachments", "assets"}
)

WORD = re.compile(r"[A-Za-z0-9_]+")
NAME_PATTERN = re.compile(r"[a-z][a-z0-9_-]{1,39}")
HEADING = re.compile(r"^#{1,6} ", re.M)
TABLE = re.compile(r"^[ \t]*\|?[ \t]*:?-{3,}:?[ \t]*(\|[ \t]*:?-{3,}:?[ \t]*)+\|?[ \t]*$", re.M)
MAX_FILE_BYTES = 1048576
IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp"})
WIKILINK = re.compile(r"\[\[([^\]|#]+)(?:\|[^\]]+)?\]\]")
CODE_SPAN = re.compile(r"(`{3,}|~{3,}).*?\1|`[^`\n]*`", re.DOTALL)
MDLINK = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
CALLOUT = re.compile(r"^>[ \t]*\[![a-zA-Z-]+\][ \t]*(.*)$", re.M)


@dataclass(frozen=True, slots=True)
class AdapterDeclaration:
    """One declared documentation type, exactly as the bundle states it."""

    type: str
    version: str
    extensions: tuple[str, ...]
    frontmatter: bool
    markers: tuple[str, ...]
    probes: Mapping[str, int]
    transformations: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CorpusRules:
    """The pinned corpus contract."""

    min_score: int
    max_files: int
    corpus_folder: str
    plan_folder: str
    corpus_id_prefix: str
    refresh_id_prefix: str
    adapters: tuple[AdapterDeclaration, ...]


def corpus_rules(contract_dir: Path) -> CorpusRules | None:
    """Read the pinned adapter declarations."""
    try:
        payload = json_loads((contract_dir / ADAPTERS_CONTRACT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    declared = payload.get("adapters")
    if not isinstance(declared, list):
        return None
    adapters: list[AdapterDeclaration] = []
    for item in declared:
        if not isinstance(item, dict):
            return None
        probes = item.get("probes")
        if not isinstance(probes, dict):
            return None
        adapters.append(
            AdapterDeclaration(
                type=str(item.get("type", "")),
                version=str(item.get("version", "")),
                extensions=tuple(str(ext) for ext in item.get("extensions", ())),
                frontmatter=bool(item.get("frontmatter", False)),
                markers=tuple(str(marker) for marker in item.get("markers", ())),
                probes={str(key): int(value) for key, value in probes.items()},
                transformations=tuple(str(name) for name in item.get("transformations", ())),
            )
        )
    return CorpusRules(
        min_score=int(payload.get("min_score", 2)),
        max_files=int(payload.get("max_files", 2000)),
        corpus_folder=str(payload.get("corpus_folder", "data/corpora")),
        plan_folder=str(payload.get("plan_folder", "var/corpora/plans")),
        corpus_id_prefix=str(payload.get("corpus_id_prefix", "cp-")),
        refresh_id_prefix=str(payload.get("refresh_id_prefix", "rf-")),
        adapters=tuple(adapters),
    )


def implementation_matches(decl: AdapterDeclaration) -> bool:
    """Whether the code registry still matches the pinned declaration for this type."""
    declared = DECLARED.get(decl.type)
    return (
        declared is not None and declared[0] == decl.version and declared[1] == decl.transformations
    )


def normalize_heading_spacing(text: str, path: str = "") -> str:
    """Collapse the spacing an author controls: heading padding and blank runs."""

    def change(part: str) -> str:
        spaced = re.sub(r"^(#{1,6})[ \t]+", r"\1 ", part, flags=re.M)
        return re.sub(NL + "{3,}", NL + NL, spaced)

    pieces = re.split("(^" + FENCE + ".*?^" + FENCE + "[^" + NL + "]*$)", text, flags=re.M | re.S)
    # Fenced code is content, not layout: only the prose between fences is normalised.
    return "".join(piece if index % 2 else change(piece) for index, piece in enumerate(pieces))


def unwrap_callouts(text: str, path: str = "") -> str:
    """Turn a callout marker into a plain quote: the marker is decoration."""
    return CALLOUT.sub(r"> \1", text)


def frontmatter_end(text: str) -> int:
    """Where a complete frontmatter block ends, or -1 when there is not one."""
    text = text.replace("\r\n", NL)
    if not text.startswith("---" + NL):
        return -1
    end = text.find(NL + "---" + NL, 3)
    if end == -1:
        return len(text) if text.endswith(NL + "---") else -1
    return end + len(NL + "---" + NL)


def strip_frontmatter(text: str, path: str = "") -> str:
    """Remove a declared YAML frontmatter block, exactly as declared.

    An unterminated block is not a block: the adapter swallows the rest of the file, and
    the content check below is what refuses that.
    """
    text = text.replace("\r\n", NL)
    end = frontmatter_end(text)
    if end == -1:
        if text.startswith("---" + NL):
            # An opened block that never closes swallows the rest; the content check refuses it.
            return ""
        return text
    return text[end:]


def wikilinks_to_links(text: str, path: str = "") -> str:
    """Rewrite a wiki link, which a vault resolves from its root, as a file-relative link.

    Relativizing is part of the declared transformation: the output has to mean the same
    thing to a markdown reader that the wikilink meant to the vault.
    """

    def replace(match: re.Match[str]) -> str:
        target = match.group(1).strip()
        whole = match.group(0)
        label = target.rsplit("/", 1)[-1]
        if "|" in whole:
            label = whole.split("|", 1)[1].rstrip("]")
        return "[" + label + "](" + relative_link(target + ".md", path) + ")"

    return WIKILINK.sub(replace, text)


def relative_link(target: str, path: str) -> str:
    """Express a corpus-root path as a link from the folder of 'path'."""
    folder = posixpath.dirname(path)
    if not folder:
        return target
    depth = len([part for part in posixpath.normpath(folder).split("/") if part])
    return "../" * depth + target


TRANSFORMATIONS: Mapping[str, Any] = {
    "normalize_heading_spacing": normalize_heading_spacing,
    "unwrap_callouts": unwrap_callouts,
    "strip_frontmatter": strip_frontmatter,
    "wikilinks_to_links": wikilinks_to_links,
}

DECLARED: Mapping[str, tuple[str, tuple[str, ...]]] = {
    "korodexios-docs": ("1", ("normalize_heading_spacing", "unwrap_callouts")),
    "obsidian-vault": ("1", ("strip_frontmatter", "wikilinks_to_links")),
    "plain-markdown": ("1", ("normalize_heading_spacing",)),
}


def normalize(decl: AdapterDeclaration, text: str, path: str = "") -> str:
    """Run the declared adapter over one file, in declaration order."""
    result = text
    for name in decl.transformations:
        step = TRANSFORMATIONS.get(name)
        if step is None:
            return result
        result = step(result, path)
    return result


def content_tokens(decl: AdapterDeclaration, text: str) -> tuple[str, ...]:
    """The words a file carries, ignoring the structure the adapter may rewrite."""
    if "strip_frontmatter" in decl.transformations:
        end = frontmatter_end(text)
        source = text[end:] if end != -1 else text
    else:
        source = text
    if "unwrap_callouts" in decl.transformations:
        source = CALLOUT.sub(r"> \1", source)
    return tuple(WORD.findall(source.replace(".md)", ")")))


def body_hash_of(text: str) -> str:
    """The body hash the identity layer records for this text."""
    return identity_body_hash(text)


def file_hash_of(data: bytes) -> str:
    """The stored-bytes hash the identity layer records."""
    return hash_of(data)


@dataclass(frozen=True, slots=True)
class Candidate:
    """One file of the corpus the host supplied."""

    path: str
    text: str
    file_hash: str
    extension: str


def walk_corpus(folder: Path, rules: CorpusRules) -> tuple[Candidate, ...]:
    """Read the corpus the host placed, ignoring editor furniture."""
    if not folder.is_dir():
        return ()
    found: list[Candidate] = []
    known = {ext.lower() for decl in rules.adapters for ext in decl.extensions}
    for path in sorted_posix(folder.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(folder)
        if any(part.startswith(".") or part in IGNORED_FOLDERS for part in relative.parts[:-1]):
            continue
        if relative.parts[0].startswith("."):
            continue
        if path.is_symlink():
            continue
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                continue
            data = path.read_bytes()
            text = data.decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        found.append(
            Candidate(
                path=relative.as_posix(),
                text=text,
                file_hash=file_hash_of(data),
                extension=path.suffix.lower(),
            )
        )
    # Documentation extensions only; a corpus with none of them stays whole so it is held, not lost.
    documented = [item for item in found if item.extension in known]
    return tuple(documented or found)


def _probe_value(name: str, candidates: Sequence[Candidate]) -> int:
    if name == "heading_sections":
        return sum(1 for item in candidates if len(HEADING.findall(item.text)) >= 2)
    if name == "fenced_code":
        return sum(1 for item in candidates if FENCE in item.text)
    if name == "tables":
        return sum(1 for item in candidates if TABLE.search(item.text))
    if name == "wikilinks":
        return sum(1 for item in candidates if "[[" in item.text)
    if name == "frontmatter":
        return sum(1 for item in candidates if item.text.startswith("---" + NL))
    if name == "tags":
        return sum(
            1 for item in candidates if re.search(r"(^|\s)#[A-Za-z][A-Za-z0-9_-]+", item.text)
        )
    if name == "plain_paragraphs":
        return sum(
            1
            for item in candidates
            if not HEADING.search(item.text) and len(WORD.findall(item.text)) >= 3
        )
    return 0


@dataclass(frozen=True, slots=True)
class Classification:
    """What the deterministic fingerprint decided, and the signals that decided it."""

    type: str
    score: int
    runner_up: str
    runner_up_score: int
    signals: tuple[Mapping[str, Any], ...]


def classify(candidates: Sequence[Candidate], rules: CorpusRules) -> Classification:
    """Score every declared type over the corpus, deterministically."""
    rows: list[Mapping[str, Any]] = []
    scored: list[tuple[int, AdapterDeclaration]] = []
    for decl in rules.adapters:
        total = 0
        allowed = set(decl.extensions)
        if candidates and all(item.extension in allowed for item in candidates):
            total += 1
            rows.append({"signal": "extensions", "adapter": decl.type, "value": 1})
        for marker in decl.markers:
            if marker and any(marker in item.text for item in candidates):
                total += 1
                rows.append({"signal": "marker", "adapter": decl.type, "value": 1})
        for name, threshold in sorted(decl.probes.items()):
            value = _probe_value(name, candidates)
            if value >= threshold:
                total += 1
                rows.append({"signal": "probe:" + name, "adapter": decl.type, "value": 1})
        rows.append({"signal": "total", "adapter": decl.type, "value": total})
        scored.append((total, decl))
    scored.sort(key=lambda pair: (-pair[0], pair[1].type))
    best_score, best = scored[0] if scored else (0, rules.adapters[0])
    runner_score, runner = scored[1] if len(scored) > 1 else (0, rules.adapters[-1])
    return Classification(
        type=best.type,
        score=best_score,
        runner_up=runner.type,
        runner_up_score=runner_score,
        signals=tuple(rows),
    )


def dead_links(decl: AdapterDeclaration, candidates: Sequence[Candidate]) -> list[tuple[str, str]]:
    """Every output link that does not resolve inside the corpus, as (file, link).

    A link means what markdown says it means: relative to the file that carries it.
    A target ending in a slash names a folder, satisfied by any file inside it. A link
    into a dot-prefixed folder names what the corpus walk never reads, so the contract
    makes no claim about it. Neither does a link to a file of another kind (source code, a
    page the site generates): only what could be one of the corpus's own documents is checked.
    """
    present = {item.path for item in candidates}
    found: list[tuple[str, str]] = []
    own = {ext.lower() for ext in decl.extensions}
    for item in candidates:
        output = normalize(decl, item.text, item.path)
        for target in MDLINK.findall(CODE_SPAN.sub(" ", output)):
            where = target.strip().split(" ", 1)[0].split("#", 1)[0].strip("<>")
            if not where or "://" in where or where.startswith(("/", "mailto:", "tel:")):
                continue
            kind = posixpath.splitext(where)[1].lower()
            if kind in IMAGE_EXTENSIONS or (kind and kind not in own):
                continue
            resolved = posixpath.normpath(posixpath.join(posixpath.dirname(item.path), where))
            if any(part.startswith(".") for part in resolved.split("/") if part):
                continue
            if where.endswith("/"):
                if not any(name.startswith(resolved + "/") for name in present):
                    found.append((item.path, where))
                continue
            if not kind and any(
                name == resolved + ext or name.startswith(resolved + "/")
                for name in present
                for ext in own
            ):
                continue  # a site link without the extension, or to a folder of pages
            if resolved not in present:
                found.append((item.path, where))
    return found


def broken_links(decl: AdapterDeclaration, candidates: Sequence[Candidate]) -> tuple[str, str]:
    """The first dead output link, or ("", "")."""
    found = dead_links(decl, candidates)
    return found[0] if found else ("", "")


def link_report(
    decl: AdapterDeclaration, candidates: Sequence[Candidate]
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Split the dead output links into (introduced by the adapter, inherited from the source).

    A page that already points at nothing in its source is the author's loose end, not the
    system's: it is reported and never stops a refresh. A link the declared transformation broke
    (a wiki link that resolved by name in the source and does not once rewritten) is the
    system's fault and holds the refresh.
    """
    stems = {posixpath.splitext(posixpath.basename(item.path))[0] for item in candidates}
    present = {item.path for item in candidates}
    mine: dict[str, set[str]] = {}
    for item in candidates:
        for match in WIKILINK.finditer(item.text):
            target = match.group(1).strip()
            alive = target + ".md" in present or target.rsplit("/", 1)[-1] in stems
            if alive:
                mine.setdefault(item.path, set()).add(relative_link(target + ".md", item.path))
    introduced: list[tuple[str, str]] = []
    inherited: list[tuple[str, str]] = []
    for path, where in dead_links(decl, candidates):
        (introduced if where in mine.get(path, set()) else inherited).append((path, where))
    return introduced, inherited


def content_lost(decl: AdapterDeclaration, candidates: Sequence[Candidate]) -> tuple[str, int, int]:
    """Name the first file whose output does not carry the same words.

    The comparison is a set, not a sequence: a declared transformation may reorder,
    duplicate, or restructure what it was declared to restructure. What it may never do
    is drop a word or invent one.
    """
    for item in candidates:
        output = normalize(decl, item.text, item.path)
        before = set(content_tokens(decl, item.text))
        after = set(content_tokens(decl, output))
        if before != after:
            return item.path, len(before), len(after)
    return "", 0, 0


def corpus_id_for(rules: CorpusRules, name: str) -> str:
    """Identify a corpus registration by its name alone.

    Where the files sit differs between machines (a drive letter, a mount), so the folder is
    never part of the identity: the same vault copied elsewhere keeps the same corpora.
    """
    digest = hashlib.sha256(name.encode("utf-8")).hexdigest()
    return rules.corpus_id_prefix + digest[:16]


def refresh_id_for(rules: CorpusRules, plan_id: str) -> str:
    """Identify the durable record of one applied plan."""
    return rules.refresh_id_prefix + hashlib.sha256(plan_id.encode("utf-8")).hexdigest()[:16]


def plan_id_for(rows: Sequence[Mapping[str, Any]], binding: Sequence[str]) -> str:
    """Bind a preview to exactly what it saw."""
    payload = json.dumps({"rows": list(rows), "binding": list(binding)}, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def corpus_folder_for(root: Path, rules: CorpusRules) -> Path:
    """The durable corpus registrations."""
    return root / rules.corpus_folder


def refresh_folder_for(root: Path, rules: CorpusRules) -> Path:
    """The durable refresh ledger."""
    return root / rules.corpus_folder / "refreshes"


def plan_folder_for(root: Path, rules: CorpusRules) -> Path:
    """The disposable preview consent."""
    return root / rules.plan_folder


def save_plan(folder: Path, plan_id: str, payload: Mapping[str, Any]) -> Path:
    """Write the disposable plan the apply must name (long ``rows`` go to chunk files)."""
    folder.mkdir(parents=True, exist_ok=True)
    path = id_path(folder, plan_id)
    write_chunked(path, payload, "rows", indent=2)
    return path


def load_plan(folder: Path, plan_id: str) -> dict[str, Any] | None:
    """Read one disposable plan, if it is still there (and all of its chunks)."""
    path = id_path(folder, plan_id)
    if not path.is_file():
        return None
    try:
        return read_chunked(path)
    except (OSError, ValueError, TypeError):
        return None


def save_corpus(folder: Path, record: Mapping[str, Any], schema: Mapping[str, Any]) -> Path:
    """Write one corpus registration, refusing to write a broken one."""
    return save_record(folder, str(record["corpus_id"]), record, schema, "corpus registration")


def save_refresh(folder: Path, record: Mapping[str, Any], schema: Mapping[str, Any]) -> Path:
    """Write one refresh record, refusing to write a broken one."""
    return save_record(folder, str(record["refresh_id"]), record, schema, "refresh record")


def save_record(
    folder: Path,
    name: str,
    record: Mapping[str, Any],
    schema: Mapping[str, Any],
    label: str,
) -> Path:
    """Write one durable corpus-layer record against its pinned schema."""
    problems = validate_payload(dict(record), schema)
    if problems:
        raise ContractViolation(
            "corpus registration is invalid: " + "; ".join(str(item) for item in problems[:4]),
            hint="Report it: the corpus ledger is a contract failure.",
        )
    folder.mkdir(parents=True, exist_ok=True)
    path = id_path(folder, name)
    write_chunked(path, record, "files", indent=2)
    return path


def load_corpus(folder: Path, schema: Mapping[str, Any]) -> tuple[dict[str, Any], ...]:
    """Read every corpus registration that satisfies its contract."""
    if not folder.is_dir():
        return ()
    found: list[dict[str, Any]] = []
    for path in sorted(folder.glob("cp-*.json")):
        try:
            payload = read_chunked(path)
        except (OSError, ValueError, TypeError):
            continue
        if not validate_payload(payload, schema):
            found.append(payload)
    return tuple(found)


def broken_corpus(folder: Path, schema: Mapping[str, Any]) -> list[str]:
    """The corpus registrations that cannot be read whole or break their schema.

    ``load_corpus`` leaves them out so one damaged record never stops the rest; this names
    them, so a corpus never disappears without a word.
    """
    if not folder.is_dir():
        return []
    broken: list[str] = []
    for path in sorted(folder.glob("cp-*.json")):
        try:
            payload = read_chunked(path)
        except (OSError, ValueError, TypeError):
            broken.append(path.name)
            continue
        if validate_payload(payload, schema):
            broken.append(path.name)
    return broken


def load_refreshes(folder: Path, schema: Mapping[str, Any]) -> tuple[dict[str, Any], ...]:
    """Read the durable refresh ledger."""
    if not folder.is_dir():
        return ()
    found: list[dict[str, Any]] = []
    for path in sorted(folder.glob("rf-*.json")):
        try:
            payload = json_loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(payload, dict) and not validate_payload(payload, schema):
            found.append(payload)
    return tuple(found)


def refresh_for_plan(folder: Path, plan_id: str) -> dict[str, Any] | None:
    """Find the refresh a plan id already produced, if any."""
    for record in load_refreshes(folder, {}):
        if str(record.get("plan_id", "")) == plan_id:
            return record
    return None
