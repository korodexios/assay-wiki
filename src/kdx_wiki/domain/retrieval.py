"""Retrieval: find, read and map the knowledge layer without a model and without writing.

Everything here is a pure function of note text. A deterministic lexical index (BM25 over
weighted fields, accent-folded, with a cheap prefix stem) answers "where is it?"; a compact
map answers "what is there?"; links and backlinks answer "what belongs with this?". A
vector fusion hook exists for hosts that bring an embedding model, but nothing in this file
calls one. The same notes always produce the same ranking, so an agent can rely on it.
"""

from __future__ import annotations

import hashlib
import json
import math
import posixpath
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import chain
from pathlib import Path, PurePosixPath
from typing import Any, Final

from .jsonio import loads as json_loads
from .markup import heading_of, link_targets, tags_of, wiki_links, without_code
from .shards import ShardStore

RETRIEVAL_CONTRACT: Final[str] = "retrieval.json"

EMITTED_CODES: Final[tuple[str, ...]] = (
    "RETR_FOUND",
    "RETR_CONTEXT",
    "RETR_GUIDE",
    "RETR_DOCS",
    "RETR_CORPUS_UNKNOWN",
    "RETR_HEALTHY",
    "RETR_ATTENTION",
    "RETR_NO_MATCH",
    "RETR_QUERY_EMPTY",
    "RETR_READ",
    "RETR_MAPPED",
    "RETR_RELATED",
    "RETR_NOTE_UNKNOWN",
    "RETR_SECTION_UNKNOWN",
    "RETR_LAYER_UNKNOWN",
    "RETR_BLOCKED",
    "RETR_SUBMITTED",
    "RETR_SUBMIT_DUPLICATE",
    "RETR_SUBMIT_INVALID",
    "RETR_SUBMIT_TOO_LARGE",
    "RETR_SUBMIT_QUOTA",
    "RETR_AGENT_INVALID",
    "RETR_SEMANTIC_UNAVAILABLE",
    "RETR_SEMANTIC_PARTIAL",
    "RETR_EMBED_PLAN",
    "RETR_EMBED_DONE",
    "RETR_RERANK_UNAVAILABLE",
    "RETR_MODEL_BUSY",
    "RETR_MODELS",
    "RETR_NOTED",
    "RETR_NOTE_DUPLICATE",
    "RETR_NOTEBOOK_QUOTA",
    "RETR_NOTEBOOK_FALLBACK",
    "RETR_PROMOTED",
    "RETR_PROMOTE_INVALID",
    "RETR_RETIRED",
    "RETR_RETIRE_INVALID",
    "RETR_EDITED",
    "RETR_EDIT_INVALID",
    "RETR_USAGE",
)

NL: Final[str] = chr(10)
STEM_LENGTH: Final[int] = 5
STEM_WEIGHT: Final[float] = 0.4
PHRASE_BONUS: Final[float] = 2.0
#: A note whose whole title is the query leads a long note that merely repeats the word.
TITLE_BONUS: Final[float] = 4.0
#: A multi-word query must be matched by words carrying at least this share of its
#: weight (rare words weigh more), so a query that only meets filler words finds nothing.
MIN_COVERAGE: Final[float] = 0.34
#: A word no note holds (not even by its stem) cannot be matched, so it raises that bar by
#: only this share of its weight: a long question in the user's own words still finds the
#: notes that meet the words the vault does use, while a question about something the vault
#: never mentions still finds nothing.
UNKNOWN_WORD_SHARE: Final[float] = 0.5
#: A note that meets only one content word of a question shares a word with it, not a subject:
#: there each word no note holds raises the bar by this share instead, so "How do I renew the
#: domain registration?" is not answered by the one note that says "domain". One-letter words
#: ("s", "v", "a") are not content words. Measured with tools/search_eval.py.
LONE_WORD_SHARE: Final[float] = 1.5
#: kb context leaves out a hit scoring below this share of the best one: it shares a word
#: with the question rather than answering it, and its tokens are better left unspent.
#: Measured with tools/search_eval.py --context 1500 (0.3 and 0.5 tried; 0.5 lost answers).
CONTEXT_MIN_SHARE: Final[float] = 0.3
#: A map of more notes than this is shown as folders with counts; zoom with --under.
MAP_NOTES: Final[int] = 150

#: Folded words that only shape a question (Slovak and English). When a query holds other
#: words, these neither score nor count towards coverage, so "how do I" or "ako môžem" never
#: decide which notes a question finds.
QUESTION_WORDS: Final[frozenset[str]] = frozenset(
    [
        "a",
        "aj",
        "ak",
        "ako",
        "ale",
        "alebo",
        "ani",
        "by",
        "bez",
        "bol",
        "bola",
        "bolo",
        "byt",
        "ci",
        "co",
        "do",
        "este",
        "i",
        "iba",
        "ich",
        "ja",
        "je",
        "jeho",
        "jej",
        "k",
        "kam",
        "kde",
        "kedy",
        "kto",
        "ktora",
        "ktore",
        "ktori",
        "ktorou",
        "ktory",
        "ktoru",
        "ktorej",
        "ktorom",
        "ktorym",
        "ku",
        "len",
        "ma",
        "mam",
        "mame",
        "mat",
        "mi",
        "mne",
        "moj",
        "moze",
        "mozem",
        "mozu",
        "na",
        "nad",
        "nas",
        "nie",
        "o",
        "od",
        "odkial",
        "po",
        "pod",
        "potom",
        "pre",
        "preco",
        "pred",
        "pri",
        "sa",
        "si",
        "sme",
        "so",
        "som",
        "su",
        "ste",
        "ta",
        "tak",
        "tam",
        "teda",
        "ten",
        "to",
        "toto",
        "tu",
        "u",
        "uz",
        "v",
        "vo",
        "z",
        "za",
        "ze",
        "zo",
        "aka",
        "ake",
        "aku",
        "aky",
        "akou",
        "akym",
        "akej",
        "kolko",
        "vsetko",
        "ked",
        "aby",
        "lebo",
        "pretoze",
        "my",
        "vy",
        "oni",
        "the",
        "an",
        "and",
        "or",
        "of",
        "to",
        "in",
        "on",
        "for",
        "with",
        "by",
        "at",
        "from",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "do",
        "does",
        "did",
        "how",
        "what",
        "which",
        "who",
        "whom",
        "whose",
        "when",
        "where",
        "why",
        "can",
        "could",
        "should",
        "would",
        "will",
        "shall",
        "may",
        "might",
        "must",
        "i",
        "me",
        "my",
        "we",
        "our",
        "you",
        "your",
        "it",
        "its",
        "this",
        "that",
        "these",
        "those",
        "there",
        "if",
        "as",
        "into",
        "about",
        "than",
        "then",
        "so",
        "not",
        "no",
        "have",
        "has",
        "had",
        "am",
    ]
)

_TOKEN: Final[re.Pattern[str]] = re.compile(r"[^\W_]+")
#: The combining accent marks NFKD splits off a letter (a with a caron becomes a, then the mark).
_MARKS: Final[re.Pattern[str]] = re.compile(
    r"[\u0300-\u036f\u1ab0-\u1aff\u1dc0-\u1dff\u20d0-\u20ff\ufe20-\ufe2f]+"
)
#: Front matter keys whose values are searchable labels (people write all of these).
TAG_FIELDS: Final[tuple[str, ...]] = (
    "tags",
    "tag",
    "category",
    "categories",
    "keywords",
    "aliases",
)
#: Prefix of the lookup keys that hold aliases, so a file name always wins over an alias.
ALIAS_KEY: Final[str] = "alias:"
MAX_INLINE_TAGS: Final[int] = 64


@dataclass(frozen=True, slots=True)
class RetrievalRules:
    """What the pinned retrieval contract says one query and one submission may do."""

    layers: tuple[str, ...]
    default_layer: str
    note_extensions: tuple[str, ...]
    default_limit: int
    max_limit: int
    snippet_chars: int
    summary_chars: int
    max_read_chars: int
    max_query_chars: int
    max_notes: int
    large_note_bytes: int
    field_weights: Mapping[str, float]
    k1: float
    b: float
    agent_folder: str
    max_submit_bytes: int
    max_agent_notes: int
    max_agent_bytes: int
    embedder_timeout_seconds: int
    embedder_batch: int
    embedder_chars: int
    context_tokens: int
    tier_boost: Mapping[str, float]
    docs_prefix: str
    docs_boost: float
    context_max_tokens: int
    context_per_note_tokens: int
    notebook_folder: str = "raw/notebook"
    max_notebook_notes: int = 100
    max_notebook_bytes: int = 8388608
    notebook_fallback_below: int = 3
    notebook_scan_share: float = 0.5
    embedder_max_chunks: int = 1
    embedder_new_per_find: int = 64
    model_lock_seconds: int = 120
    rerank_candidates: int = 20
    rerank_max_candidates: int = 50
    rerank_chars: int = 1500
    rerank_timeout_seconds: int = 120


def _weights(value: Any) -> dict[str, float]:
    base = {"title": 3.0, "heading": 2.0, "tag": 2.5, "path": 1.5, "body": 1.0}
    if isinstance(value, Mapping):
        for key in base:
            if isinstance(value.get(key), int | float):
                base[key] = float(value[key])
    return base


def _boosts(value: Any) -> dict[str, float]:
    """The score multiplier per trust tier; a tier that is not named keeps its score."""
    if not isinstance(value, Mapping):
        return {}
    return {
        str(tier): float(factor)
        for tier, factor in value.items()
        if isinstance(factor, int | float) and factor > 0
    }


def boost_hits(
    hits: Sequence[Hit],
    tiers: Mapping[str, str],
    boosts: Mapping[str, float],
    *,
    prefix: str = "",
    prefix_boost: float = 1.0,
) -> list[Hit]:
    """Lift vouched-for and official notes above equally good ones; order stays stable.

    A note's factor is its tier's factor times the prefix factor when it lives under the
    official documentation prefix, so a gold documentation page leads and an unreviewed
    update of it still outranks an ordinary note.
    """
    lifted = [
        Hit(
            hit.path,
            round(
                hit.score
                * boosts.get(tiers.get(hit.path, ""), 1.0)
                * (prefix_boost if prefix and hit.path.startswith(prefix) else 1.0),
                4,
            ),
            hit.matched,
            hit.snippet,
            hit.line,
        )
        for hit in hits
    ]
    return sorted(lifted, key=lambda hit: (-hit.score, hit.path))


def retrieval_rules(contract_dir: Path) -> RetrievalRules | None:
    """Read the pinned retrieval contract; a malformed one is named, not guessed."""
    try:
        payload = json_loads((contract_dir / RETRIEVAL_CONTRACT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    layers = tuple(str(item) for item in payload.get("layers", ()) if isinstance(item, str))
    extensions = tuple(
        str(item).lower() for item in payload.get("note_extensions", ()) if isinstance(item, str)
    )
    if not layers or not extensions:
        return None
    return RetrievalRules(
        layers=layers,
        default_layer=str(payload.get("default_layer", layers[0])),
        note_extensions=extensions,
        default_limit=int(payload.get("default_limit", 8)),
        max_limit=int(payload.get("max_limit", 50)),
        snippet_chars=int(payload.get("snippet_chars", 240)),
        summary_chars=int(payload.get("summary_chars", 140)),
        max_read_chars=int(payload.get("max_read_chars", 24000)),
        max_query_chars=int(payload.get("max_query_chars", 400)),
        max_notes=int(payload.get("max_notes", 5000)),
        large_note_bytes=int(payload.get("large_note_bytes", 0)),
        field_weights=_weights(payload.get("field_weights")),
        k1=float(payload.get("k1", 1.2)),
        b=float(payload.get("b", 0.75)),
        agent_folder=str(payload.get("agent_folder", "raw/agents")),
        max_submit_bytes=int(payload.get("max_submit_bytes", 65536)),
        max_agent_notes=int(payload.get("max_agent_notes", 200)),
        max_agent_bytes=int(payload.get("max_agent_bytes", 8388608)),
        embedder_timeout_seconds=int(payload.get("embedder_timeout_seconds", 60)),
        embedder_batch=int(payload.get("embedder_batch", 32)),
        embedder_chars=int(payload.get("embedder_chars", 1500)),
        context_tokens=int(payload.get("context_tokens", 1500)),
        tier_boost=_boosts(payload.get("tier_boost")),
        docs_prefix=str(payload.get("docs_prefix", "wiki/corpora/")),
        docs_boost=float(payload.get("docs_boost", 1.0)),
        context_max_tokens=int(payload.get("context_max_tokens", 8000)),
        context_per_note_tokens=int(payload.get("context_per_note_tokens", 500)),
        notebook_folder=str(payload.get("notebook_folder", "raw/notebook")).strip("/"),
        max_notebook_notes=int(payload.get("max_notebook_notes", 100)),
        max_notebook_bytes=int(payload.get("max_notebook_bytes", 8388608)),
        notebook_fallback_below=int(payload.get("notebook_fallback_below", 3)),
        notebook_scan_share=float(payload.get("notebook_scan_share", 0.5)),
        embedder_max_chunks=max(int(payload.get("embedder_max_chunks", 1)), 1),
        embedder_new_per_find=max(int(payload.get("embedder_new_per_find", 64)), 1),
        model_lock_seconds=max(int(payload.get("model_lock_seconds", 120)), 0),
        rerank_candidates=max(int(payload.get("rerank_candidates", 20)), 1),
        rerank_max_candidates=max(int(payload.get("rerank_max_candidates", 50)), 1),
        rerank_chars=max(int(payload.get("rerank_chars", 1500)), 200),
        rerank_timeout_seconds=max(int(payload.get("rerank_timeout_seconds", 120)), 1),
    )


# ---------------------------------------------------------------------------- text


def fold(text: str) -> str:
    """Lower-case and strip accents, so "Příhoda" and "prihoda" are one word."""
    text = str(text)
    if text.isascii():
        return text.casefold()
    decomposed = unicodedata.normalize("NFKD", text)
    return _MARKS.sub("", decomposed).casefold()


def tokens(text: str) -> list[str]:
    """The folded words of a text, in order."""
    return _TOKEN.findall(fold(text))


def stem_of(token: str) -> str:
    """A crude, language-free stem: the first characters of a long word."""
    return token[:STEM_LENGTH] if len(token) > STEM_LENGTH else ""


# ---------------------------------------------------------------------------- notes


@dataclass(frozen=True, slots=True)
class ParsedNote:
    """What a search needs to know about one note.

    The body is read lazily when a note comes from the saved index: most queries never need the
    text of more than a few notes, so a cold start does not read the corpus.
    """

    path: str
    title: str
    tags: tuple[str, ...]
    headings: tuple[tuple[int, str, int], ...]  # level, text, 1-based line
    body_start: int  # 1-based line where the body starts
    summary: str
    file_hash: str
    aliases: tuple[str, ...] = ()
    text: str = field(default="", repr=False, compare=False)
    loader: Callable[[], str] | None = field(default=None, repr=False, compare=False)

    @property
    def body(self) -> str:
        if not self.text and self.loader is not None:
            object.__setattr__(self, "text", self.loader())
        return self.text

    def meta(self) -> dict[str, Any]:
        """The parts worth saving: everything but the text."""
        return {
            "title": self.title,
            "tags": list(self.tags),
            "headings": [list(item) for item in self.headings],
            "body_start": self.body_start,
            "summary": self.summary,
            "aliases": list(self.aliases),
        }


def note_from_meta(
    path: str, file_hash: str, meta: Mapping[str, Any], loader: Callable[[], str]
) -> ParsedNote | None:
    """Rebuild a note from saved parts; anything malformed means the note is parsed afresh."""
    try:
        return ParsedNote(
            path=path,
            title=str(meta["title"]),
            tags=tuple(str(item) for item in meta["tags"]),
            headings=tuple((int(a), str(b), int(c)) for a, b, c in meta["headings"]),
            body_start=int(meta["body_start"]),
            summary=str(meta["summary"]),
            file_hash=file_hash,
            aliases=tuple(str(item) for item in meta["aliases"]),
            loader=loader,
        )
    except (KeyError, TypeError, ValueError):
        return None


def body_of_bytes(data: bytes) -> str:
    """The body exactly as ``parse_note`` sees it (front matter off, line ends normalised)."""
    text = data.decode("utf-8", errors="replace").replace(chr(13) + NL, NL)
    return split_front_matter(text)[1]


def _may_hold_tag(body: str) -> bool:
    """A cheap look for a `#` that starts a word, so most notes skip the regex altogether."""
    position = body.find("#")
    while position != -1:
        after = body[position + 1 : position + 2]
        if (position == 0 or body[position - 1].isspace()) and (after.isalnum() or after == "_"):
            return True
        position = body.find("#", position + 1)
    return False


def inline_tags(body: str) -> tuple[str, ...]:
    """The #tags written in the prose of a note, as Obsidian reads them (code does not count)."""
    if not _may_hold_tag(body):
        return ()
    prose = without_code(body)
    found: list[str] = []
    for line in prose.split(NL):
        if heading_of(line) is not None:
            continue
        found.extend(tag.strip("/-") for tag in tags_of(line))
    return tuple(dict.fromkeys(tag for tag in found if tag))[:MAX_INLINE_TAGS]


def split_front_matter(text: str) -> tuple[dict[str, Any], str, int]:
    """Return (fields, body, number of lines the front matter took).

    A note the trust layer has labelled starts with its own `---` block and then the author's
    own front matter; both are read, the author's fields win, and both count as front matter.
    """
    text = text.lstrip(chr(0xFEFF))
    fields: dict[str, Any] = {}
    taken = 0
    body = text
    for _ in range(2):
        block = _one_block(body)
        if block is None:
            break
        more, body, lines = block
        fields = {**fields, **more}
        taken += lines
    return fields, body, taken


def _one_block(text: str) -> tuple[dict[str, Any], str, int] | None:
    lines = text.split(NL)
    if not lines or lines[0].strip() != "---":
        return None
    for end in range(1, len(lines)):
        if lines[end].strip() == "---":
            return _front_fields(lines[1:end]), NL.join(lines[end + 1 :]), end + 1
    return None


def _front_fields(lines: Sequence[str]) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    current = ""
    block = ""
    for line in lines:
        if block:
            if line.startswith((" ", "\t")) or not line.strip():
                if line.strip():
                    fields[block] = (str(fields[block]) + " " + line.strip()).strip()
                continue
            block = ""
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        stripped = line.strip()
        if stripped.startswith("- ") and current:
            existing = fields.get(current)
            if not isinstance(existing, list):
                existing = []
                fields[current] = existing
            existing.append(stripped[2:].strip().strip("\"'"))
            continue
        if line.startswith((" ", "\t")) or ":" not in stripped:
            continue
        key, _, value = stripped.partition(":")
        current = key.strip().lower()
        value = value.strip()
        if not value:
            fields[current] = []
        elif value[:1] in {"|", ">"}:
            fields[current] = ""
            block = current
        elif value.startswith("[") and value.endswith("]"):
            fields[current] = [
                item.strip().strip("\"'") for item in value[1:-1].split(",") if item.strip()
            ]
        else:
            fields[current] = _unquote_scalar(value)
    return fields


def _unquote_scalar(value: str) -> str:
    """Strip one pair of quotes and undo the escapes a double-quoted scalar may carry."""
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        inner = value[1:-1]
        if value[0] == '"':
            return inner.replace('\\"', '"').replace("\\\\", "\\")
        return inner.replace("''", "'")
    return value


def parse_note(path: str, data: bytes, rules: RetrievalRules) -> ParsedNote:
    """Parse one note's bytes. Undecodable bytes are replaced; a search never crashes on one."""
    text = data.decode("utf-8", errors="replace").replace(chr(13) + NL, NL)
    fields, body, skipped = split_front_matter(text)
    headings: list[tuple[int, str, int]] = []
    in_fence = False
    for offset, line in enumerate(body.split(NL)):
        if line.lstrip().startswith(("```", "~~~")):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        heading = heading_of(line)
        if heading is not None:
            headings.append((*heading, skipped + offset + 1))
    title = str(fields.get("title") or "")
    if not title:
        first = next((text_ for level, text_, _ in headings if level == 1), "")
        title = first or PurePosixPath(path).stem.replace("-", " ").replace("_", " ")
    raw_tags: list[Any] = []
    for key in TAG_FIELDS:
        value = fields.get(key) or []
        raw_tags.extend(re.split(r"[,\s]+", value) if isinstance(value, str) else value)
    raw_tags.extend(inline_tags(body))
    tags = tuple(
        dict.fromkeys(str(item).lstrip("#").strip() for item in raw_tags if str(item).strip())
    )
    raw_aliases: list[Any] = []
    for key in ("aliases", "alias"):
        value = fields.get(key) or []
        raw_aliases.extend([value] if isinstance(value, str) else value)
    aliases = tuple(dict.fromkeys(str(item).strip() for item in raw_aliases if str(item).strip()))
    return ParsedNote(
        path=path,
        title=title,
        tags=tags,
        headings=tuple(headings),
        text=body,
        body_start=skipped + 1,
        summary=first_paragraph(body, rules.summary_chars),
        file_hash=hashlib.sha256(data).hexdigest(),
        aliases=aliases,
    )


def first_paragraph(body: str, limit: int) -> str:
    """The first prose paragraph, flattened and cut: what a map shows beside a title."""
    paragraph: list[str] = []
    in_fence = False
    for line in body.split(NL):
        stripped = line.strip()
        if stripped.startswith(("```", "~~~")):
            in_fence = not in_fence
            continue
        if in_fence or stripped.startswith(("#", "|", ">", "---")):
            if paragraph:
                break
            continue
        if not stripped:
            if paragraph:
                break
            continue
        paragraph.append(stripped)
    flat = " ".join(paragraph)
    return flat if len(flat) <= limit else flat[: max(limit - 1, 1)].rstrip() + "…"


# ---------------------------------------------------------------------------- index


@dataclass(slots=True)
class Index:
    """A deterministic lexical index over parsed notes."""

    notes: dict[str, ParsedNote] = field(default_factory=dict)
    bags: dict[str, dict[str, float]] = field(default_factory=dict)
    lengths: dict[str, float] = field(default_factory=dict)
    document_frequency: dict[str, int] = field(default_factory=dict)
    average_length: float = 0.0
    #: Folded body text per note, filled the first time a phrase needs it.
    folded: dict[str, str] = field(default_factory=dict)
    #: What every note links to, worked out the first time somebody asks for backlinks.
    outbound: dict[str, list[str]] | None = None
    #: Note paths by comparable name, what every wiki link resolves through.
    stems: dict[str, list[str]] | None = None


def _bag(note: ParsedNote, rules: RetrievalRules) -> tuple[dict[str, float], float]:
    weights = rules.field_weights
    bag: dict[str, float] = {}

    def add(words: Iterable[str], weight: float) -> None:
        for word in words:
            bag[word] = bag.get(word, 0.0) + weight
            stem = stem_of(word)
            if stem:
                key = "~" + stem
                bag[key] = bag.get(key, 0.0) + weight

    add(tokens(note.title), weights["title"])
    add(tokens(" ".join(text for _level, text, _line in note.headings)), weights["heading"])
    add(tokens(" ".join(note.tags)), weights["tag"])
    add(tokens(note.path.replace("/", " ")), weights["path"])
    body_words = tokens(note.body)
    add(body_words, weights["body"])
    return bag, float(len(body_words) + 8)


#: Bump when tokens, stems, parsing or the bag change, so every saved entry is thrown away.
INDEX_CACHE_VERSION: Final[int] = 3
#: A saved signature is trusted only for a file that was quiet this long when it was read.
RACY_NS: Final[int] = 2_000_000_000


def index_cache_key(rules: RetrievalRules) -> str:
    """What a saved entry depends on besides the note: the code version and the field weights."""
    payload = json.dumps(
        {"v": INDEX_CACHE_VERSION, "weights": dict(sorted(rules.field_weights.items()))},
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def build_index(
    notes: Iterable[ParsedNote], rules: RetrievalRules, store: ShardStore | None = None
) -> Index:
    """Build the index; notes are taken in path order so the result is reproducible.

    With a ``store`` a note whose content hash is already saved costs no tokenising; the store
    is updated in place (new and changed bags in, notes that are gone out).
    """
    index = Index()
    ordered = sorted(notes, key=lambda item: item.path)
    if store is not None:
        store.drop_except({note.path for note in ordered})
    for note in ordered:
        entry = store.items.get(note.path) if store is not None else None
        if entry is not None and entry.get("hash") == note.file_hash and "bag" in entry:
            saved = entry["bag"]
            # The cache is our own JSON: its weights are floats already, so the saved dict is
            # used as it is (no copy of every word). Anything else is converted.
            if type(saved) is dict and all(type(weight) is float for weight in saved.values()):
                bag = saved
            else:
                bag = {str(word): float(weight) for word, weight in dict(saved).items()}
            length = float(entry["length"])
        else:
            bag, length = _bag(note, rules)
            if store is not None:
                kept = dict(entry) if entry is not None else {}
                kept.update({"hash": note.file_hash, "bag": bag, "length": length})
                store.put(note.path, kept)
        index.notes[note.path] = note
        index.bags[note.path] = bag
        index.lengths[note.path] = length
    # Counted in C, in the same first-seen order as a loop over the bags would give.
    index.document_frequency.update(Counter(chain.from_iterable(index.bags.values())))
    count = len(index.notes)
    index.average_length = (sum(index.lengths.values()) / count) if count else 0.0
    return index


@dataclass(frozen=True, slots=True)
class Hit:
    """One ranked answer."""

    path: str
    score: float
    matched: tuple[str, ...]
    snippet: str
    line: int


def query_terms(query: str) -> list[str]:
    """The distinct folded words of a query, in order."""
    return list(dict.fromkeys(tokens(query)))


def _idf(index: Index, key: str) -> float:
    count = len(index.notes)
    seen = index.document_frequency.get(key, 0)
    return math.log(1.0 + (count - seen + 0.5) / (seen + 0.5))


def _known(index: Index, term: str) -> bool:
    """Whether any note holds the word, or a word with its stem."""
    if index.document_frequency.get(term):
        return True
    stem = stem_of(term)
    return bool(stem) and bool(index.document_frequency.get("~" + stem))


def _cover_weight(index: Index, term: str) -> float:
    """What a word weighs towards coverage: its rarity, or its stem's when only that is held."""
    stem = stem_of(term)
    if not index.document_frequency.get(term) and stem and index.document_frequency.get("~" + stem):
        return _idf(index, "~" + stem)
    return _idf(index, term)


def search(
    index: Index,
    query: str,
    rules: RetrievalRules,
    *,
    keep: Callable[[ParsedNote], bool] | None = None,
    refine: int = 0,
) -> list[Hit]:
    """Rank every note for a query. Ties break by path, so the order never wobbles.

    The phrase bonus and the snippet cost far more than the score, so with *refine* they
    are computed only for that many best candidates; the rest keep their plain score and
    no snippet. 0 refines every match."""
    terms = query_terms(query)
    if not terms or not index.notes:
        return []
    folded_query = " ".join(tokens(query))
    terms = [term for term in terms if term not in QUESTION_WORDS and len(term) > 1] or terms
    weights = {term: _cover_weight(index, term) for term in terms}
    known = [term for term in terms if _known(index, term)]
    if not known:
        return []
    needed = (
        MIN_COVERAGE
        * (
            sum(weights[term] for term in known)
            + UNKNOWN_WORD_SHARE * sum(weights[term] for term in terms if term not in known)
        )
        if len(terms) > 1
        else 0.0
    )
    # The bar for a note that meets a single content word (see LONE_WORD_SHARE).
    lone = needed + MIN_COVERAGE * (LONE_WORD_SHARE - UNKNOWN_WORD_SHARE) * sum(
        weights[term] for term in terms if term not in known
    )
    ranked: list[tuple[float, str, tuple[str, ...]]] = []
    for path in sorted(index.notes):
        note = index.notes[path]
        if keep is not None and not keep(note):
            continue
        bag = index.bags[path]
        length = index.lengths[path]
        norm = (
            1.0
            - rules.b
            + rules.b * (length / index.average_length if index.average_length else 1.0)
        )
        score = 0.0
        matched: list[str] = []
        for term in terms:
            part = 0.0
            exact = bag.get(term, 0.0)
            if exact:
                part += _idf(index, term) * (exact * (rules.k1 + 1.0)) / (exact + rules.k1 * norm)
            stem = stem_of(term)
            if stem:
                loose = bag.get("~" + stem, 0.0)
                if loose and not exact:
                    key = "~" + stem
                    part += (
                        STEM_WEIGHT
                        * _idf(index, key)
                        * (loose * (rules.k1 + 1.0))
                        / (loose + rules.k1 * norm)
                    )
            if part:
                matched.append(term)
                score += part
        if matched and sum(weights[term] for term in matched) >= (
            needed if len(matched) > 1 else lone
        ):
            if " ".join(tokens(note.title)) == folded_query:
                score += TITLE_BONUS
            ranked.append((score, path, tuple(matched)))
    ranked.sort(key=lambda row: (-row[0], row[1]))
    window = len(ranked) if refine <= 0 else min(len(ranked), refine)
    hits: list[Hit] = []
    for position, (score, path, words) in enumerate(ranked):
        if position >= window:
            hits.append(Hit(path, round(score, 4), words, "", 0))
            continue
        note = index.notes[path]
        if len(terms) > 1:
            text = index.folded.get(path)
            if text is None:
                text = index.folded[path] = " ".join(tokens(note.body))
            if folded_query in text:
                score += PHRASE_BONUS
        snippet, line = snippet_for(note, terms, rules.snippet_chars)
        hits.append(Hit(path, round(score, 4), words, snippet, line))
    hits[:window] = sorted(hits[:window], key=lambda hit: (-hit.score, hit.path))
    return hits


def snippet_for(note: ParsedNote, terms: Sequence[str], limit: int) -> tuple[str, int]:
    """A verbatim slice of the body around the first line that holds a query word.

    The slice is a substring of the note so an agent can quote it; the line number is
    the note's own, front matter included, so the quote can be found again.
    """
    wanted = set(terms) | {stem_of(term) for term in terms if stem_of(term)}
    lines = note.body.split(NL)
    best = -1
    for offset, line in enumerate(lines):
        words = tokens(line)
        if any(word in wanted or word[:STEM_LENGTH] in wanted for word in words):
            best = offset
            break
    if best < 0:
        text = note.summary or note.title
        return text[:limit], note.body_start
    text = lines[best].strip()
    if len(text) > limit:
        lowered = fold(text)
        cut = 0
        for word in wanted:
            found = lowered.find(word)
            if found >= 0:
                cut = max(found - limit // 4, 0)
                break
        text = ("…" if cut else "") + text[cut : cut + limit].strip() + "…"
    return text, note.body_start + best


# ---------------------------------------------------------------------------- reading


def outline_of(note: ParsedNote) -> list[dict[str, Any]]:
    """The headings a small model can ask for one by one."""
    return [{"level": level, "heading": text, "line": line} for level, text, line in note.headings]


def section_of(note: ParsedNote, heading: str) -> tuple[str, int] | None:
    """The text under one heading (case- and accent-insensitive), up to the next of its level."""
    wanted = fold(heading).strip()
    lines = note.body.split(NL)
    for position, (level, text, line) in enumerate(note.headings):
        if fold(text).strip() != wanted:
            continue
        start = line - note.body_start + 1
        end = len(lines)
        for next_level, _text, next_line in note.headings[position + 1 :]:
            if next_level <= level:
                end = next_line - note.body_start
                break
        return NL.join(lines[start - 1 : end]).strip(NL), line
    return None


def section_around(note: ParsedNote, line: int) -> tuple[str, int, str]:
    """The section that holds a note line: (heading, its line, its text), or the intro."""
    owner: tuple[int, str, int] | None = None
    for level, text, at in note.headings:
        if at <= line:
            owner = (level, text, at)
        else:
            break
    lines = note.body.split(NL)
    if owner is None:
        end = (note.headings[0][2] - note.body_start) if note.headings else len(lines)
        return "", note.body_start, NL.join(lines[:end]).strip(NL)
    found = section_of(note, owner[1])
    # Two headings may share a name; the first one wins, which is still a real section.
    if found is None:
        return owner[1], owner[2], ""
    return owner[1], found[1], found[0]


def leaf_sections(note: ParsedNote) -> list[tuple[str, int, str]]:
    """Every heading with the text up to the next heading of any level, and the intro before them.

    Each item is (heading, its line, its text with the heading line); an empty intro is left out.
    """
    lines = note.body.split(NL)
    marks = [(text, at) for _level, text, at in note.headings]
    found: list[tuple[str, int, str]] = []
    first = (marks[0][1] - note.body_start) if marks else len(lines)
    intro = NL.join(lines[:first]).strip(NL)
    if intro.strip():
        found.append(("", note.body_start, intro))
    for position, (text, at) in enumerate(marks):
        start = at - note.body_start
        end = marks[position + 1][1] - note.body_start if position + 1 < len(marks) else len(lines)
        found.append((text, at, NL.join(lines[start:end]).strip(NL)))
    return found


def best_sections(
    index: Index, note: ParsedNote, hit: Hit, room_chars: int
) -> tuple[str, int, str] | None:
    """The sections of a hit that hold the query, best first, as one piece in note order.

    A section counts a matched word when it holds the word or a word with its stem; rare words
    weigh more. The best section is always taken; the others that hold a query word follow while
    they fit in *room_chars*, so a short note comes whole and a long one only where it answers.
    The piece is named after the best section. None when no section with text below its heading
    holds a matched word.
    """
    wanted = [(term, stem_of(term), _idf(index, term)) for term in hit.matched]
    scored: list[tuple[float, int, tuple[str, int, str]]] = []
    for position, section in enumerate(leaf_sections(note)):
        heading, _at, text = section
        below = text.split(NL)[1:] if heading else [text]
        if not "".join(below).strip():
            continue
        words = set(tokens(text))
        cut = {word[:STEM_LENGTH] for word in words}
        weight = sum(idf for term, stem, idf in wanted if term in words or (stem and stem in cut))
        if weight > 0:
            scored.append((weight, position, section))
    if not scored:
        return None
    scored.sort(key=lambda item: (-item[0], item[1]))
    chosen = [scored[0]]
    used = len(scored[0][2][2])
    for item in scored[1:]:
        if used + 2 + len(item[2][2]) > room_chars:
            continue
        chosen.append(item)
        used += 2 + len(item[2][2])
    chosen.sort(key=lambda item: item[1])
    heading, at, _text = scored[0][2]
    return heading, at, (NL + NL).join(item[2][2] for item in chosen)


def approx_tokens(text: str) -> int:
    """A language-free token estimate (four characters a token) used only for budgeting."""
    return (len(text) + 3) // 4


def pack_context(
    index: Index, hits: Sequence[Hit], *, budget_tokens: int, per_note_tokens: int
) -> tuple[list[dict[str, Any]], int]:
    """The best sections of each hit, in rank order, until the token budget is spent.

    Each piece is made of the sections that hold the query (see `best_sections`), not the section
    of the first line that holds a query word, which is often the whole note below its title.

    This is what a small model can be handed instead of whole notes: every piece names its
    note, heading, line and hash, so the model can cite it or ask for more with `read`.
    """
    pieces: list[dict[str, Any]] = []
    used = 0
    top = max((hit.score for hit in hits), default=0.0)
    for hit in hits:
        note = index.notes.get(hit.path)
        if note is None:
            continue
        if pieces and hit.score < CONTEXT_MIN_SHARE * top:
            continue
        room = min(per_note_tokens, budget_tokens - used)
        if room <= 0:
            break
        picked = best_sections(index, note, hit, room * 4)
        heading, at, text = picked if picked is not None else section_around(note, hit.line)
        text = text.strip()
        if not text:
            continue
        allowed = room * 4
        cut = len(text) > allowed
        shown = text[:allowed].rstrip() + ("…" if cut else "")
        used += approx_tokens(shown)
        pieces.append(
            {
                "path": note.path,
                "title": note.title,
                "heading": heading,
                "line": at,
                "hash": note.file_hash,
                "score": hit.score,
                "matched": list(hit.matched),
                "truncated": cut,
                "text": shown,
            }
        )
    return pieces, used


def stems_of(known: Iterable[str]) -> dict[str, list[str]]:
    """Note paths grouped by comparable name, the lookup every wiki link resolves through.

    When given the parsed notes (not only their paths) the aliases a note declares are filed
    under their own keys, so ``[[Alias]]`` finds the note but a file of that name still wins.
    """
    by_stem: dict[str, list[str]] = {}
    for path in known:
        by_stem.setdefault(_slug(PurePosixPath(path).stem), []).append(path)
    if isinstance(known, Mapping):
        for path, note in known.items():
            for alias in getattr(note, "aliases", ()):
                options = by_stem.setdefault(ALIAS_KEY + _slug(alias), [])
                if path not in options:
                    options.append(path)
    return by_stem


def links_of(
    note: ParsedNote,
    known: Mapping[str, ParsedNote],
    by_stem: Mapping[str, list[str]] | None = None,
) -> list[str]:
    """The notes this one links to, as paths that exist, in order of first appearance.

    Code (fences and inline spans) is not prose, so a link inside it counts for nothing. A
    wiki link may name a stem, a path below the layer, or a path with an extension; when several
    notes share a stem the nearest one wins (same folder, then the shortest path) and a tie is
    left unresolved rather than guessed.
    """
    return list(dict.fromkeys(named_links(note, known, by_stem).values()))


def named_links(
    note: ParsedNote,
    known: Mapping[str, ParsedNote],
    by_stem: Mapping[str, list[str]] | None = None,
    titles: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Each link of a note as it is written, and the note it leads to.

    *titles* (see `titles_of`) also resolves `[[Title]]`: agents name notes by title, because the
    file name of a notebook note changes with every version.
    """
    found: dict[str, str] = {}
    stems = by_stem if by_stem is not None else stems_of(known)
    base = posixpath.dirname(note.path)
    prose = without_code(note.body)
    for target in link_targets(prose):
        clean = target.strip("<>").split("#", 1)[0]
        if not clean or "://" in clean or clean.startswith("mailto:"):
            continue
        resolved = posixpath.normpath(posixpath.join(base, _unquote(clean)))
        if resolved in known and resolved != note.path:
            found[target] = resolved
    for link in wiki_links(prose):
        name = link.target.strip()
        chosen = _wiki_target(name, note.path, stems, known)
        chosen = chosen or (titles or {}).get(_slug(name), "")
        if chosen and chosen != note.path:
            found[name] = chosen
    return found


def titles_of(notes: Iterable[ParsedNote]) -> dict[str, str]:
    """The path behind each title that only one note has."""
    seen: dict[str, list[str]] = {}
    for note in notes:
        seen.setdefault(_slug(note.title), []).append(note.path)
    return {title: paths[0] for title, paths in seen.items() if title and len(paths) == 1}


def _slug(value: str) -> str:
    """Names compare without case, accents, or the difference between space, dash and underscore."""
    return re.sub(r"[\s_\-]+", "-", fold(value)).strip("-")


def _wiki_target(
    target: str, source: str, by_stem: Mapping[str, list[str]], known: Mapping[str, ParsedNote]
) -> str:
    """Resolve one wiki link to a note path, or to nothing when it is missing or ambiguous."""
    clean = target.replace(chr(92), "/").strip("/")
    if not clean:
        return ""
    pure = PurePosixPath(clean)
    options = by_stem.get(_slug(pure.stem), [])
    if not options and len(pure.parts) == 1:
        options = by_stem.get(ALIAS_KEY + _slug(clean), []) or by_stem.get(
            ALIAS_KEY + _slug(pure.stem), []
        )
    if len(pure.parts) > 1:
        tail = [_slug(part) for part in PurePosixPath(pure.with_suffix("").as_posix()).parts]
        options = [
            path
            for path in options
            if [_slug(part) for part in PurePosixPath(path).with_suffix("").parts][-len(tail) :]
            == tail
        ]
    options = [path for path in options if path != source]
    if len(options) <= 1:
        return options[0] if options else ""
    folder = posixpath.dirname(source)
    nearest = [path for path in options if posixpath.dirname(path) == folder]
    pool = nearest or options
    shortest = min(len(PurePosixPath(path).parts) for path in pool)
    pool = [path for path in pool if len(PurePosixPath(path).parts) == shortest]
    return pool[0] if len(pool) == 1 else ""


def _unquote(value: str) -> str:
    from urllib.parse import unquote

    return unquote(value)


def outbound_of(note: ParsedNote, index: Index) -> list[str]:
    """The notes one note links to. Only backlinks need every other note read."""
    if index.outbound is not None:
        return index.outbound[note.path]
    if index.stems is None:
        index.stems = stems_of(index.notes)
    return links_of(note, index.notes, index.stems)


def related_to(path: str, index: Index) -> dict[str, list[dict[str, Any]]]:
    """Outbound links, inbound backlinks, and notes that share tags with this one."""
    note = index.notes.get(path)
    if note is None:
        return {"links": [], "backlinks": [], "shared_tags": []}
    if index.outbound is None:
        stems = index.stems = index.stems or stems_of(index.notes)
        index.outbound = {
            other: links_of(parsed, index.notes, stems) for other, parsed in index.notes.items()
        }
    outbound = index.outbound[path]
    inbound = sorted(other for other, targets in index.outbound.items() if path in targets)
    mine = set(note.tags)
    shared: list[dict[str, Any]] = []
    for other, parsed in sorted(index.notes.items()):
        common = sorted(mine & set(parsed.tags))
        if other != path and common:
            shared.append({"path": other, "tags": common})
    return {
        "links": [_ref(index.notes[item]) for item in outbound],
        "backlinks": [_ref(index.notes[item]) for item in inbound],
        "shared_tags": [{**_ref(index.notes[row["path"]]), "tags": row["tags"]} for row in shared],
    }


def _ref(note: ParsedNote) -> dict[str, str]:
    return {"path": note.path, "title": note.title}


# ---------------------------------------------------------------------------- map


def map_of(
    notes: Iterable[ParsedNote],
    layer: str,
    *,
    depth: int,
    tiers: Mapping[str, str],
    under: str = "",
    max_notes: int = 0,
) -> dict[str, Any]:
    """A folder tree with one line per note: the cheapest thing a small model can read first.

    *under* limits the map to one folder. When more than *max_notes* notes would be listed
    the map shows folders with note counts instead, and says how to zoom in.
    """
    root: dict[str, Any] = {"folders": {}, "notes": []}
    scope = under.strip("/")
    chosen = [
        note
        for note in sorted(notes, key=lambda item: item.path)
        if not scope or note.path == scope or note.path.startswith(scope + "/")
    ]
    if max_notes and len(chosen) > max_notes:
        return _outline(chosen, layer, scope)
    for note in chosen:
        relative = PurePosixPath(note.path)
        parts = (
            relative.parts[1:] if relative.parts and relative.parts[0] == layer else relative.parts
        )
        node = root
        for folder in parts[:-1][: max(depth, 0)]:
            node = node["folders"].setdefault(folder, {"folders": {}, "notes": []})
        node["notes"].append(
            {
                "path": note.path,
                "title": note.title,
                "summary": note.summary,
                "tier": tiers.get(note.path, ""),
                "tags": list(note.tags),
            }
        )
    return {"layer": layer, "tree": _freeze(root), "notes": _count(root), "under": scope}


def _outline(notes: Sequence[ParsedNote], layer: str, scope: str) -> dict[str, Any]:
    """Folders with note counts, one level below the scope: what a big map shrinks to."""
    start = len(PurePosixPath(scope).parts) if scope else (1 if layer else 0)
    counts: dict[str, int] = {}
    direct = 0
    for note in notes:
        parts = PurePosixPath(note.path).parts
        if len(parts) <= start + 1:
            direct += 1
            continue
        key = "/".join(parts[: start + 1])
        counts[key] = counts.get(key, 0) + 1
    lines = [f"{name}/ ({count} notes)" for name, count in sorted(counts.items())]
    if direct:
        lines.append(f"({direct} notes directly here)")
    hint = "too many notes to list: read a folder with --under PATH (or ?under=PATH)"
    return {
        "layer": layer,
        "under": scope,
        "notes": len(notes),
        "collapsed": True,
        "folders": [{"path": name, "notes": count} for name, count in sorted(counts.items())],
        "tree": {"notes": [], "folders": {}},
        "text": NL.join([*lines, hint]),
    }


def _freeze(node: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "notes": list(node["notes"]),
        "folders": {name: _freeze(child) for name, child in sorted(node["folders"].items())},
    }


def _count(node: Mapping[str, Any]) -> int:
    return len(node["notes"]) + sum(_count(child) for child in node["folders"].values())


def render_map(tree: Mapping[str, Any], *, indent: int = 0) -> str:
    """The map as plain indented text, the form that costs a small model the fewest tokens."""
    pad = "  " * indent
    lines: list[str] = []
    for note in tree["notes"]:
        tier = f" [{note['tier']}]" if note.get("tier") else ""
        summary = f" - {note['summary']}" if note.get("summary") else ""
        lines.append(f"{pad}{note['path']}{tier}: {note['title']}{summary}")
    for name, child in tree["folders"].items():
        lines.append(f"{pad}{name}/")
        lines.append(render_map(child, indent=indent + 1))
    return NL.join(line for line in lines if line)


# ---------------------------------------------------------------------------- submissions

_AGENT_SLUG: Final[re.Pattern[str]] = re.compile(r"[^a-z0-9]+")


def slug_of(title: str) -> str:
    """A file-name-safe slug for a submission title."""
    slug = _AGENT_SLUG.sub("-", fold(title)).strip("-")
    return slug[:48] or "note"


def submission_text(
    agent: str, title: str, body: str, kind: str, *, promoted_from: str = ""
) -> str:
    """The captured note: provenance in front matter, the agent's words verbatim below."""
    header = [
        "---",
        f"title: {' '.join(title.split())}",
        f"agent: {agent}",
        f"kind: {kind}",
        "origin: ai",
        *([f"promoted_from: {promoted_from}"] if promoted_from else []),
        "---",
        "",
    ]
    return NL.join(header) + body.strip(NL) + NL


def submission_parts(text: str) -> tuple[dict[str, str], str] | None:
    """Split a note written by submission_text into its header fields and its body.

    Only the exact shape submission_text writes is accepted; anything else is None, so a
    hand-edited or foreign file is never mistaken for an agent's note.
    """
    lines = text.replace(chr(13) + NL, NL).split(NL)
    if not lines or lines[0] != "---":
        return None
    try:
        end = lines.index("---", 1)
    except ValueError:
        return None
    fields: dict[str, str] = {}
    for line in lines[1:end]:
        key, sep, value = line.partition(": ")
        if not sep or key not in SUBMISSION_FIELDS:
            return None
        fields[key] = value
    if not {"title", "agent", "kind", "origin"} <= fields.keys():
        return None
    body = NL.join(lines[end + 1 :]).strip(NL)
    return fields, body


#: The header keys submission_text may write.
SUBMISSION_FIELDS: Final[frozenset[str]] = frozenset(
    {"title", "agent", "kind", "origin", "promoted_from"}
)


def in_notebook(path: str, folder: str, agent: str = "") -> bool:
    """True when a vault-relative path lies in the notebook (of one agent, when named)."""
    root = folder.strip("/") + "/"
    if agent:
        root += agent + "/"
    return path.startswith(root) and ".." not in path.split("/")


def submission_name(title: str, text: str) -> str:
    """Name a submission by its title and its content, so the same note is the same file."""
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:10]
    return f"{slug_of(title)}-{digest}.md"


# ---------------------------------------------------------------------------- vectors


def cosine(left: Sequence[float], right: Sequence[float]) -> float:
    """Cosine similarity; zero when either vector has no length."""
    dot = sum(a * b for a, b in zip(left, right, strict=False))
    norm = math.sqrt(sum(a * a for a in left)) * math.sqrt(sum(b * b for b in right))
    return dot / norm if norm else 0.0


def fuse(lexical: Sequence[str], semantic: Sequence[str], *, k: int = 60) -> list[str]:
    """Reciprocal rank fusion: two rankings in, one out, no score scales to tune."""
    scores: dict[str, float] = {}
    for ranking in (lexical, semantic):
        for rank, path in enumerate(ranking):
            scores[path] = scores.get(path, 0.0) + 1.0 / (k + rank + 1)
    return sorted(scores, key=lambda path: (-scores[path], path))


def vector_key(model: str, path: str, file_hash: str) -> str:
    """The cache key of one note's vector: it changes when the note or the model does."""
    return hashlib.sha256(json.dumps([model, path, file_hash]).encode("utf-8")).hexdigest()
