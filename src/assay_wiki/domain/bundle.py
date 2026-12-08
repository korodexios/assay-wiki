"""bundle: pack chosen parts of a vault into one file, and unpack chosen parts of it elsewhere.

A bundle is a zip: a manifest that names every file with its hash, the vault files themselves
(`files/raw/...`, `files/wiki/...`) and the durable records they rest on (`ledger/<kind>/...`:
the source records, corpus registrations, attestations and receipts). Carrying the records
with the notes is what lets a note arrive as Gold only when its attestation arrives with it and
still matches the bytes; nothing is asserted by the bundle itself.

Packing reads the vault and writes one file outside it. Unpacking is a plan first (what is new,
what is already there, what would clash) and an apply second, by a named human, that writes only
what is new: it never overwrites, never deletes, and checks every hash before it writes a byte.
The manifest guards against damage, not against a forger: a bundle is trusted exactly as far as
the person who unpacks it trusts where it came from.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from assay_wiki.contract.validate import validate_payload
from assay_wiki.domain.fsio import atomic_write_bytes
from assay_wiki.domain.ids import is_safe_id
from assay_wiki.domain.jsonio import loads as json_loads
from assay_wiki.domain.layout import VaultLayout
from assay_wiki.domain.retrieval import TAG_FIELDS, fold, split_front_matter
from assay_wiki.domain.shards import read_chunked, write_chunked

BUNDLE_CONTRACT: str = "bundle.json"
BUNDLE_SCHEMA: str = "schemas/bundle_record.schema.json"
MANIFEST_NAME: str = "manifest.json"
FORMAT_VERSION: str = "1"
KIND_COPY: str = "copy"
KIND_SHARE: str = "share"
#: What a person receiving a shared bundle may choose to do with its notes.
TRUST_CHOICES: tuple[str, ...] = ("review", "bronze", "silver")
SHARE_FOLDER: str = "shared"
TAGS_LISTED: int = 60
NL = chr(10)

EMITTED_CODES: tuple[str, ...] = (
    "BNDL_LISTED",
    "BNDL_PACKED",
    "BNDL_CONTENTS",
    "BNDL_PLANNED",
    "BNDL_APPLIED",
    "BNDL_NOTHING_NEW",
    "BNDL_EMPTY",
    "BNDL_ITEM_UNKNOWN",
    "BNDL_DESTINATION_INVALID",
    "BNDL_BUNDLE_INVALID",
    "BNDL_VERIFY_FAILED",
    "BNDL_CONFLICT",
    "BNDL_HUMAN_REQUIRED",
    "BNDL_PLAN_UNKNOWN",
    "BNDL_LIMIT_EXCEEDED",
    "BNDL_RECORD_INVALID",
    "BNDL_AUTHOR_INVALID",
    "BNDL_TRUST_UNKNOWN",
)

#: kind, folder below the durable directory, schema, file-name pattern
LEDGER: tuple[tuple[str, str, str, str], ...] = (
    ("source", "sources", "schemas/source.schema.json", r"src-[0-9a-f]{16}\.json"),
    ("corpus", "corpora", "schemas/corpus.schema.json", r"cp-[0-9a-f]{16}\.json"),
    ("refresh", "corpora/refreshes", "schemas/refresh.schema.json", r"rf-[0-9a-f]{16}\.json"),
    (
        "attestation",
        "trust/attestations",
        "schemas/attestation.schema.json",
        r"at-[0-9a-f]{16}\.json",
    ),
    ("receipt", "receipts", "schemas/receipt.schema.json", r"rt-[0-9a-f]{16}\.json"),
)
LEDGER_BY_KIND: dict[str, tuple[str, str, str]] = {row[0]: row[1:] for row in LEDGER}
_ITEM = re.compile(r"^(corpus|path|root|tag):(.+)$")


@dataclass(frozen=True, slots=True)
class BundleRules:
    """The bounds a bundle must stay inside."""

    folder: str
    id_prefix: str
    max_files: int
    max_bytes: int
    max_member_bytes: int


def bundle_rules(contract_dir: Path) -> BundleRules | None:
    """Read the pinned bundle contract; None when it cannot be read."""
    try:
        payload = json_loads((contract_dir / BUNDLE_CONTRACT).read_text(encoding="utf-8"))
        return BundleRules(
            folder=str(payload["folder"]),
            id_prefix=str(payload["id_prefix"]),
            max_files=int(payload["max_files"]),
            max_bytes=int(payload["max_bytes"]),
            max_member_bytes=int(payload["max_member_bytes"]),
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None


@dataclass(frozen=True, slots=True)
class Item:
    """One thing that can be packed: a documentation corpus or a folder."""

    item_id: str
    label: str
    prefixes: tuple[str, ...]
    corpus: str = ""
    files: int = 0
    bytes: int = 0
    #: Explicit members (for a tag), and whether a prefix means only the files directly in it.
    members: tuple[str, ...] = ()
    flat: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "item": self.item_id,
            "label": self.label,
            "files": self.files,
            "bytes": self.bytes,
        }


@dataclass(slots=True)
class Selection:
    """What a set of items resolves to inside one vault."""

    files: dict[str, Path] = field(default_factory=dict)
    ledger: dict[tuple[str, str], Path] = field(default_factory=dict)
    #: Bytes that replace a file's own (a shared note leaves without its trust block).
    override: dict[str, bytes] = field(default_factory=dict)
    by_item: dict[str, tuple[list[str], list[tuple[str, str]]]] = field(default_factory=dict)


def sha256_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


#: Ledger kinds whose long list is saved in chunk files next to the record (shards.py).
CHUNKED_LEDGER: dict[str, str] = {"corpus": "files"}


def record_bytes(path: Path, kind: str) -> bytes:
    """The bytes a bundle carries for one durable record.

    A record saved in chunks travels whole (head and chunks joined, in the form a short record
    is written in), so the receiving vault gets every file of a big corpus and not a head that
    points at chunks it never received. A record that cannot be joined travels as it is and
    fails the schema check on the other side, which is the truth.
    """
    if kind in CHUNKED_LEDGER:
        try:
            whole = read_chunked(path)
        except (OSError, ValueError, TypeError):
            return path.read_bytes()
        return (json.dumps(whole, indent=2, sort_keys=True) + chr(10)).encode("utf-8")
    return path.read_bytes()


def write_record(target: Path, kind: str, data: bytes) -> None:
    """Write one received record the way this vault saves it (chunked when it is long)."""
    if kind in CHUNKED_LEDGER:
        write_chunked(target, json_loads(data.decode("utf-8")), CHUNKED_LEDGER[kind], indent=2)
        return
    atomic_write_bytes(target, data)


# --------------------------------------------------------------------------- safe names


def safe_member(path: str, layers: Sequence[str]) -> bool:
    """A vault-relative path a bundle may carry: below raw/ or wiki/, plain, not hidden."""
    if not path or len(path) > 400 or "\\" in path or path.startswith("/"):
        return False
    if any(ord(ch) < 32 for ch in path):
        return False
    parts = PurePosixPath(path).parts
    if "/".join(parts) != path:
        # "wiki/./a.md", "wiki//a.md" and "wiki/a.md/" are "wiki/a.md" once joined: a member
        # is named one way only, so one file cannot come twice with two contents.
        return False
    if len(parts) < 2 or parts[0] not in layers:
        return False
    if ":" in parts[0]:
        return False
    return all(part not in {"", ".", ".."} and not part.startswith(".") for part in parts)


def safe_ledger(kind: str, name: str) -> bool:
    row = next((item for item in LEDGER if item[0] == kind), None)
    return row is not None and re.fullmatch(row[3], name) is not None


# --------------------------------------------------------------------------- listing items


def _walk(folder: Path, *, flat: bool = False) -> Iterable[tuple[str, Path]]:
    """Plain files below *folder* as (path relative to it, path), hidden names skipped."""
    if not folder.is_dir():
        return
    for here, folders, names in os.walk(folder):
        if flat and here != str(folder):
            return
        folders[:] = sorted(
            name
            for name in folders
            if not name.startswith(".") and not os.path.islink(os.path.join(here, name))
        )
        for name in sorted(names):
            path = Path(here, name)
            if name.startswith(".") or path.is_symlink():
                continue
            yield path.relative_to(folder).as_posix(), path


def _measure(
    layout: VaultLayout, prefixes: Sequence[str], *, flat: bool = False
) -> tuple[int, int]:
    count = size = 0
    for prefix in prefixes:
        for _relative, path in _walk(layout.root / prefix, flat=flat):
            count += 1
            try:
                size += path.stat().st_size
            except OSError:
                continue
    return count, size


def _ledger_files(layout: VaultLayout, kind: str) -> list[Path]:
    folder = layout.root / layout.durable_dir / LEDGER_BY_KIND[kind][0]
    if not folder.is_dir():
        return []
    return sorted(
        path
        for path in folder.iterdir()
        if path.is_file() and re.fullmatch({r[0]: r[3] for r in LEDGER}[kind], path.name)
    )


def _read(path: Path) -> dict[str, Any] | None:
    try:
        payload = json_loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def corpus_records(layout: VaultLayout) -> dict[str, tuple[str, Path]]:
    """Corpus name -> (corpus id, record path)."""
    found: dict[str, tuple[str, Path]] = {}
    for path in _ledger_files(layout, "corpus"):
        record = _read(path)
        if record and is_safe_id(str(record.get("name", ""))):
            found[str(record["name"])] = (str(record.get("corpus_id", path.stem)), path)
    return found


def tag_index(layout: VaultLayout) -> dict[str, tuple[str, list[str]]]:
    """Folded tag (or category, keyword) -> (the label as first written, note paths).

    Notes are found by the same front matter the search reads, so a category is whatever the
    person wrote under tags, category, categories, keywords or aliases.
    """
    wiki = layout.layer_folder("wiki")
    found: dict[str, tuple[str, list[str]]] = {}
    for relative, path in _walk(layout.root / wiki):
        if not relative.lower().endswith(".md"):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace").replace(chr(13) + NL, NL)
        except OSError:
            continue
        fields, _body, _skipped = split_front_matter(text)
        labels: list[str] = []
        for key in TAG_FIELDS:
            value = fields.get(key) or []
            labels.extend(re.split(r"[,\s]+", value) if isinstance(value, str) else map(str, value))
        for label in labels:
            label = label.lstrip("#").strip()
            if label:
                _first, members = found.setdefault(fold(label), (label, []))
                if f"{wiki}/{relative}" not in members:
                    members.append(f"{wiki}/{relative}")
    return found


def list_items(layout: VaultLayout) -> list[Item]:
    """Everything that can be packed: each corpus, then each top-level folder of wiki and raw."""
    wiki = layout.layer_folder("wiki")
    raw = layout.layer_folder("raw")
    items: list[Item] = []
    for name in sorted(corpus_records(layout)):
        prefixes = (f"{wiki}/corpora/{name}", f"{raw}/corpora/{name}")
        count, size = _measure(layout, prefixes)
        items.append(Item(f"corpus:{name}", f"documentation {name}", prefixes, name, count, size))
    for layer in (wiki, raw):
        folder = layout.root / layer
        if not folder.is_dir():
            continue
        for child in sorted(folder.iterdir()):
            if not child.is_dir() or child.name.startswith(".") or child.is_symlink():
                continue
            if child.name == "corpora":
                continue
            prefix = f"{layer}/{child.name}"
            count, size = _measure(layout, (prefix,))
            if count:
                items.append(Item(f"path:{prefix}", f"folder {prefix}", (prefix,), "", count, size))
    for layer in (wiki, raw):
        count, size = _measure(layout, (layer,), flat=True)
        if count:
            items.append(
                Item(
                    f"root:{layer}",
                    f"files directly in {layer}/",
                    (layer,),
                    "",
                    count,
                    size,
                    flat=True,
                )
            )
    for key, (label, members) in sorted(
        tag_index(layout).items(), key=lambda row: (-len(row[1][1]), row[0])
    )[:TAGS_LISTED]:
        size = sum((layout.root / member).stat().st_size for member in members)
        items.append(
            Item(
                f"tag:{key}",
                f"notes tagged {label}",
                (),
                "",
                len(members),
                size,
                tuple(sorted(members)),
            )
        )
    return items


def resolve_items(layout: VaultLayout, wanted: Sequence[str]) -> tuple[list[Item], str]:
    """The items named, or the first name that is not one."""
    layers = (layout.layer_folder("wiki"), layout.layer_folder("raw"))
    known = {item.item_id: item for item in list_items(layout)}
    chosen: list[Item] = []
    for name in wanted:
        if name in known:
            chosen.append(known[name])
            continue
        match = _ITEM.match(name)
        if match and match.group(1) == "tag":
            key = fold(match.group(2).lstrip("#"))
            label, members = tag_index(layout).get(key, ("", []))
            if members:
                size = sum((layout.root / member).stat().st_size for member in members)
                chosen.append(
                    Item(
                        f"tag:{key}",
                        f"notes tagged {label}",
                        (),
                        "",
                        len(members),
                        size,
                        tuple(sorted(members)),
                    )
                )
                continue
        if match and match.group(1) == "path":
            rel = match.group(2).strip("/")
            if safe_member(rel + "/x", layers) and (layout.root / rel).is_dir():
                count, size = _measure(layout, (rel,))
                chosen.append(Item(f"path:{rel}", f"folder {rel}", (rel,), "", count, size))
                continue
        return [], name
    unique = {item.item_id: item for item in chosen}
    return [unique[key] for key in sorted(unique)], ""


# --------------------------------------------------------------------------- selection


def select(layout: VaultLayout, items: Sequence[Item]) -> Selection:
    """Resolve items to files and to the durable records those files rest on."""
    selection = Selection()
    raw = layout.layer_folder("raw")
    corpora = corpus_records(layout)
    corpus_ids: dict[str, str] = {}
    sources = [(path, _read(path)) for path in _ledger_files(layout, "source")]
    attestations = [(path, _read(path)) for path in _ledger_files(layout, "attestation")]
    refreshes = [(path, _read(path)) for path in _ledger_files(layout, "refresh")]
    for item in items:
        files: list[str] = []
        ledger: list[tuple[str, str]] = []
        for prefix in item.prefixes:
            for relative, path in _walk(layout.root / prefix, flat=item.flat):
                member = f"{prefix}/{relative}"
                selection.files[member] = path
                files.append(member)
        for member in item.members:
            if (layout.root / member).is_file():
                selection.files[member] = layout.root / member
                files.append(member)
        if item.corpus and item.corpus in corpora:
            corpus_id, record_path = corpora[item.corpus]
            corpus_ids[item.corpus] = corpus_id
            key = ("corpus", record_path.name)
            selection.ledger[key] = record_path
            ledger.append(key)
            for path, record in refreshes:
                if record and str(record.get("corpus_id", "")) == corpus_id:
                    selection.ledger[("refresh", path.name)] = path
                    ledger.append(("refresh", path.name))
        chosen = set(files)
        for path, record in sources:
            if record and f"{raw}/{record.get('locator', '')}" in chosen:
                selection.ledger[("source", path.name)] = path
                ledger.append(("source", path.name))
        receipts: set[str] = set()
        for path, record in attestations:
            notes = record.get("notes", []) if record else []
            if any(str(note.get("path", "")) in chosen for note in notes if isinstance(note, dict)):
                selection.ledger[("attestation", path.name)] = path
                ledger.append(("attestation", path.name))
                receipts.update(str(rid) for rid in (record or {}).get("receipts", []))
        for rid in sorted(receipts):
            receipt = (
                layout.root / layout.durable_dir / LEDGER_BY_KIND["receipt"][0] / f"{rid}.json"
            )
            if receipt.is_file() and safe_ledger("receipt", receipt.name):
                selection.ledger[("receipt", receipt.name)] = receipt
                ledger.append(("receipt", receipt.name))
        selection.by_item[item.item_id] = (sorted(set(files)), sorted(set(ledger)))
    return selection


# --------------------------------------------------------------------------- manifest


def build_manifest(
    items: Sequence[Item],
    selection: Selection,
    stamps: Mapping[str, str],
    *,
    kind: str = KIND_COPY,
    author: str = "",
) -> dict[str, Any]:
    """The manifest for a selection: every file and record with its hash, items with members."""
    files: list[dict[str, Any]] = []
    for member in sorted(selection.files):
        path = selection.files[member]
        data = selection.override.get(member)
        files.append(
            {
                "path": member,
                "sha256": sha256_of(data) if data is not None else file_sha256(path),
                "bytes": len(data) if data is not None else path.stat().st_size,
            }
        )
    ledger: list[dict[str, Any]] = []
    for ledger_kind, name in sorted(selection.ledger):
        data = record_bytes(selection.ledger[(ledger_kind, name)], ledger_kind)
        ledger.append(
            {
                "kind": ledger_kind,
                "name": name,
                "sha256": sha256_of(data),
                "bytes": len(data),
            }
        )
    manifest: dict[str, Any] = {
        "format": FORMAT_VERSION,
        "kind": kind,
        "stamps": dict(stamps),
        "items": [
            {
                "item": item.item_id,
                "label": item.label,
                "files": selection.by_item[item.item_id][0],
                "ledger": [list(pair) for pair in selection.by_item[item.item_id][1]],
            }
            for item in items
        ],
        "files": files,
        "ledger": ledger,
        "total_bytes": sum(int(row["bytes"]) for row in files)
        + sum(int(row["bytes"]) for row in ledger),
    }
    if kind == KIND_SHARE:
        manifest["author"] = author
    return manifest


def shared_text(data: bytes, block_split: Any) -> bytes:
    """A note as it leaves in a share: the trust block removed, because tiers are not shared."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return data
    _block, body, problem = block_split(text)
    if problem:
        return data
    # exactly the bytes the transaction spine writes for a note body: LF, one final newline
    cleaned: str = str(body).replace(chr(13) + NL, NL).rstrip(NL) + NL
    return cleaned.encode("utf-8")


def share_target(layers: Mapping[str, str], author: str, member: str, mode: str) -> str:
    """Where a shared note lands: kept under wiki/shared/<author>, or raw/ to be reviewed."""
    layer = layers["raw"] if mode == "review" else layers["wiki"]
    rest = member.split("/", 1)[1]
    return f"{layer}/{SHARE_FOLDER}/{author}/{rest}"


def manifest_bytes(manifest: Mapping[str, Any]) -> bytes:
    return (json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False) + NL).encode("utf-8")


def bundle_id(rules: BundleRules, manifest: Mapping[str, Any]) -> str:
    return rules.id_prefix + sha256_of(manifest_bytes(manifest))[:16]


def check_manifest(manifest: Any, layers: Sequence[str], rules: BundleRules) -> tuple[str, ...]:
    """Everything wrong with a manifest that was read from a file; empty means usable."""
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT_VERSION:
        return ("the manifest is missing or of another format",)
    kind = manifest.get("kind", KIND_COPY)
    if kind not in (KIND_COPY, KIND_SHARE):
        return ("the manifest is of an unknown kind",)
    if kind == KIND_SHARE and (
        not is_safe_id(str(manifest.get("author", ""))) or manifest.get("ledger")
    ):
        return ("a share names an author and carries no records",)
    problems: list[str] = []
    files = manifest.get("files")
    ledger = manifest.get("ledger")
    items = manifest.get("items")
    if not isinstance(files, list) or not isinstance(ledger, list) or not isinstance(items, list):
        return ("the manifest lacks its files, ledger or items",)
    known_files: set[str] = set()
    for row in files:
        path = str(row.get("path", "")) if isinstance(row, dict) else ""
        digest = str(row.get("sha256", "")) if isinstance(row, dict) else ""
        if not safe_member(path, layers) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
            problems.append(f"unsafe or malformed file entry {path!r}")
        if kind == KIND_SHARE and not path.startswith(layers[0] + "/"):
            problems.append(f"a share carries only notes, not {path!r}")
        known_files.add(path)
    known_ledger: set[tuple[str, str]] = set()
    for row in ledger:
        kind = str(row.get("kind", "")) if isinstance(row, dict) else ""
        name = str(row.get("name", "")) if isinstance(row, dict) else ""
        digest = str(row.get("sha256", "")) if isinstance(row, dict) else ""
        if not safe_ledger(kind, name) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
            problems.append(f"unsafe or malformed record entry {kind}/{name}")
        known_ledger.add((kind, name))
    for item in items:
        if not isinstance(item, dict) or _ITEM.match(str(item.get("item", ""))) is None:
            problems.append("a malformed item")
            continue
        if not set(map(str, item.get("files", []))) <= known_files:
            problems.append(f"{item['item']} names files the manifest does not list")
        pairs = {(str(a), str(b)) for a, b in item.get("ledger", [])}
        if not pairs <= known_ledger:
            problems.append(f"{item['item']} names records the manifest does not list")
    if len(files) > rules.max_files or int(manifest.get("total_bytes", 0)) > rules.max_bytes:
        problems.append("the bundle is larger than the contract allows")
    return tuple(problems[:6])


# --------------------------------------------------------------------------- planning


@dataclass(frozen=True, slots=True)
class PlanRow:
    kind: str  # file or a ledger kind
    name: str
    state: str  # new, same, clash
    sha256: str
    bytes: int
    member: str = ""


def classify(
    layout: VaultLayout,
    manifest: Mapping[str, Any],
    chosen: Sequence[str],
    place: Any = None,
    view: Any = None,
) -> list[PlanRow]:
    """Compare what the chosen items carry with what the target vault already holds."""
    wanted_files: set[str] = set()
    wanted_ledger: set[tuple[str, str]] = set()
    for item in manifest["items"]:
        if item["item"] in chosen:
            wanted_files.update(map(str, item["files"]))
            wanted_ledger.update((str(a), str(b)) for a, b in item["ledger"])
    rows: list[PlanRow] = []
    durable = layout.root / layout.durable_dir
    for row in manifest["files"]:
        if row["path"] not in wanted_files:
            continue
        where = place(row["path"]) if place is not None else row["path"]
        target = layout.root / where
        rows.append(
            PlanRow(
                "file",
                where,
                _state(target, row["sha256"], view if where.endswith(".md") else None),
                row["sha256"],
                row["bytes"],
                row["path"],
            )
        )
    for row in manifest["ledger"]:
        if (row["kind"], row["name"]) not in wanted_ledger:
            continue
        target = durable / LEDGER_BY_KIND[row["kind"]][0] / row["name"]
        rows.append(
            PlanRow(
                row["kind"],
                row["name"],
                _record_state(target, row["kind"], row["sha256"]),
                row["sha256"],
                row["bytes"],
            )
        )
    return rows


def _state(target: Path, digest: str, view: Any = None) -> str:
    if not target.exists():
        return "new"
    try:
        if view is not None and target.is_file():
            return "same" if sha256_of(view(target.read_bytes())) == digest else "clash"
        return "same" if target.is_file() and file_sha256(target) == digest else "clash"
    except OSError:
        return "clash"


def _record_state(target: Path, kind: str, digest: str) -> str:
    if not target.exists():
        return "new"
    try:
        return "same" if sha256_of(record_bytes(target, kind)) == digest else "clash"
    except OSError:
        return "clash"


def plan_id_for(bundle: str, rows: Sequence[PlanRow], skip_clashes: bool) -> str:
    material = json.dumps(
        [bundle, skip_clashes, [(r.kind, r.name, r.state, r.sha256) for r in rows]],
        sort_keys=True,
    )
    return sha256_of(material.encode("utf-8"))


def ledger_problem(
    payload: Any, kind: str, contract_dir: Path, load_schema: Any
) -> tuple[str, ...]:
    """Schema problems of one durable record that is about to be written."""
    try:
        schema = load_schema(contract_dir, LEDGER_BY_KIND[kind][1])
    except (OSError, ValueError, KeyError):
        return ("the schema for this record is unavailable",)
    return validate_payload(payload, schema)


def new_record(
    rules: BundleRules,
    bundle: str,
    manifest_digest: str,
    actor: str,
    actor_kind: str,
    chosen: Sequence[str],
    counts: Mapping[str, Any],
    stamps: Mapping[str, str],
) -> dict[str, Any]:
    """The durable record of one apply."""
    return {
        "schema_version": "1",
        "record_id": rules.id_prefix
        + sha256_of(f"{bundle}|{manifest_digest}|{actor}".encode())[:16],
        "bundle_id": bundle,
        "manifest_sha256": manifest_digest,
        "actor": actor,
        "actor_kind": actor_kind,
        "items": sorted(chosen),
        "counts": dict(counts),
        "stamps": dict(stamps),
    }
