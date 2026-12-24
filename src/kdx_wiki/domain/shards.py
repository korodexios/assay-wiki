"""A disposable key/value cache saved as many small files, so no cache file grows past a limit.

Each key lives in one of 256 shard files chosen by the hash of the key. A shard is written only
when one of its keys changed, and a shard made for other rules (another ``key``) or one that
cannot be read counts as empty. Nothing here is an authority: delete the folder and only time
is lost. With 256 shards a file stays far under 1 MB until the cache holds tens of thousands of
notes; ``oversized`` names any shard that does not, so a test and the health report can say so.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import shutil
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from .fsio import atomic_write_text

SHARD_BYTES_LIMIT: Final[int] = 524_288


def shard_of(name: str, depth: int = 2) -> str:
    return hashlib.sha1(name.encode("utf-8"), usedforsecurity=False).hexdigest()[:depth]


def oversized(folder: Path, depth: int = 2) -> list[str]:
    """The shard files in a folder that are over the size limit."""
    if not folder.is_dir():
        return []
    return [
        item.name
        for item in folder.glob("?" * depth + ".json")
        if item.stat().st_size > SHARD_BYTES_LIMIT
    ]


class ShardStore:
    """Items by name, loaded from and saved to a folder of shard files."""

    def __init__(self, folder: Path | None, key: str, depth: int = 2) -> None:
        self.folder = folder
        self.key = key
        self.depth = depth
        self.items: dict[str, dict[str, Any]] = {}
        self.dirty: set[str] = set()
        self._load()

    def _load(self) -> None:
        if self.folder is None or not self.folder.is_dir():
            return
        for path in sorted(self.folder.glob("?" * self.depth + ".json")):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(payload, dict) or payload.get("key") != self.key:
                    continue
                for name, value in dict(payload["items"]).items():
                    if isinstance(value, dict):
                        self.items[str(name)] = value
            except (OSError, ValueError, TypeError, KeyError):
                continue

    def touch(self, name: str) -> None:
        self.dirty.add(shard_of(name, self.depth))

    def put(self, name: str, value: dict[str, Any]) -> None:
        self.items[name] = value
        self.touch(name)

    def drop_except(self, names: set[str]) -> None:
        for gone in [name for name in self.items if name not in names]:
            del self.items[gone]
            self.touch(gone)

    def save(self) -> None:
        """Write the shards that changed; a folder that cannot be written costs only time."""
        if self.folder is None or not self.dirty:
            return
        grouped: dict[str, dict[str, Any]] = {name: {} for name in self.dirty}
        for name, value in self.items.items():
            shard = shard_of(name, self.depth)
            if shard in grouped:
                grouped[shard][name] = value
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            for shard, items in grouped.items():
                target = self.folder / f"{shard}.json"
                if not items:
                    target.unlink(missing_ok=True)
                    continue
                text = json.dumps({"key": self.key, "items": items}, separators=(",", ":"))
                atomic_write_text(target, text)
        except OSError:
            return
        self.dirty.clear()


CHUNK_BYTES: Final[int] = 400_000
CHUNK_MARK: Final[str] = "chunked"
CHUNK_SET: Final[str] = "chunk_set"


def write_chunked(
    path: Path, data: Mapping[str, Any], key: str, *, indent: int | None = None
) -> None:
    """Write a record whose list ``key`` may be long as a small head plus numbered chunk files.

    The chunks of one write go to a fresh generation folder ``<name>.d/<generation>/`` named by
    the hash of their bytes, and the head that names that generation (and the hash) is replaced
    last. A crash at any point leaves the old head reading its old, untouched chunks, or the new
    head reading complete new ones: never a mix. Older generations are removed afterwards. A
    record whose list is short is written as one plain file.
    """
    body = dict(data)
    rows = body.get(key)
    chunks_dir = path.with_suffix(".d")
    generation = ""
    if isinstance(rows, list) and len(json.dumps(rows)) > CHUNK_BYTES:
        groups: list[list[Any]] = [[]]
        size = 0
        for row in rows:
            weight = len(json.dumps(row)) + 1
            if groups[-1] and size + weight > CHUNK_BYTES:
                groups.append([])
                size = 0
            groups[-1].append(row)
            size += weight
        texts = [json.dumps(group) + chr(10) for group in groups]
        digest = hashlib.sha256("".join(texts).encode("utf-8")).hexdigest()
        generation = digest[:16]
        folder = chunks_dir / generation
        folder.mkdir(parents=True, exist_ok=True)
        for number, text in enumerate(texts):
            atomic_write_text(folder / f"{number:05d}.json", text)
        body[key] = []
        body[CHUNK_MARK] = {key: len(texts)}
        body[CHUNK_SET] = {"generation": generation, "sha256": digest}
    atomic_write_text(path, json.dumps(body, indent=indent, sort_keys=True) + chr(10))
    _drop_other_generations(chunks_dir, generation)


def _drop_other_generations(chunks_dir: Path, keep: str) -> None:
    """Remove every chunk folder and loose chunk file the head no longer names."""
    if not chunks_dir.is_dir():
        return
    with contextlib.suppress(OSError):
        for item in chunks_dir.iterdir():
            if item.name == keep:
                continue
            if item.is_dir():
                shutil.rmtree(item, ignore_errors=True)
            elif item.suffix == ".json":
                item.unlink(missing_ok=True)
        if not keep:
            chunks_dir.rmdir()


def read_chunked(path: Path) -> dict[str, Any]:
    """Read a record written by ``write_chunked``; raises OSError or ValueError when broken.

    Chunks whose bytes do not hash to what the head recorded are a broken record, not a short
    list. Records from before generations (chunks directly in ``<name>.d/``) still read.
    """
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("not a record")
    marks = payload.pop(CHUNK_MARK, None)
    chunk_set = payload.pop(CHUNK_SET, None)
    if isinstance(marks, dict):
        folder = path.with_suffix(".d")
        expected = ""
        if isinstance(chunk_set, dict):
            folder = folder / str(chunk_set.get("generation", ""))
            expected = str(chunk_set.get("sha256", ""))
        for key, count in marks.items():
            texts = [
                (folder / f"{number:05d}.json").read_text("utf-8") for number in range(int(count))
            ]
            if expected and hashlib.sha256("".join(texts).encode("utf-8")).hexdigest() != expected:
                raise ValueError("chunk files do not match the record head")
            rows: list[Any] = []
            for text in texts:
                rows.extend(json.loads(text))
            payload[str(key)] = rows
    return payload
