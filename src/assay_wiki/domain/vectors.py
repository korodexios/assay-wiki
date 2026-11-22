"""Vectors for semantic search (spec 0043): compact storage, shortening, chunking, ranking.

Pure logic with no model call. A vector is stored as base64 of little-endian float32 (4096 floats
are ~22 KB, not ~80 KB as JSON text) and is already unit length, so a cosine is a dot product.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import re
import sys
from array import array
from collections.abc import Mapping, Sequence
from operator import mul
from typing import Final

#: Vector shards are named by three hex digits (4096 files), so a shard of 4096-float vectors
#: stays far under the 400 KB limit of spec 0040 even for tens of thousands of chunks.
VECTOR_DEPTH: Final[int] = 3
_PARAGRAPHS: Final[re.Pattern[str]] = re.compile(r"\n\s*\n")
_HEADING: Final[re.Pattern[str]] = re.compile(r"^#{1,6}\s", re.MULTILINE)


def normalise(vector: Sequence[float]) -> list[float]:
    """The vector scaled to unit length; a zero vector stays zero."""
    norm = math.sqrt(sum(x * x for x in vector))
    return [x / norm for x in vector] if norm else [float(x) for x in vector]


def shorten(vector: Sequence[float], use_dim: int) -> list[float]:
    """Keep the first `use_dim` coordinates (Matryoshka) and normalise; 0 keeps them all."""
    kept = vector[:use_dim] if 0 < use_dim < len(vector) else vector
    return normalise(kept)


def pack(vector: Sequence[float]) -> str:
    """Base64 of little-endian float32."""
    numbers = array("f", vector)
    if sys.byteorder == "big":  # pragma: no cover - the stored form is little-endian
        numbers.byteswap()
    return base64.b64encode(numbers.tobytes()).decode("ascii")


def unpack(text: str) -> array[float]:
    """The vector `pack` made, as a compact array (4 bytes a value); ValueError otherwise."""
    raw = base64.b64decode(text.encode("ascii"), validate=True)
    if len(raw) % 4:
        raise ValueError("a vector is a whole number of float32 values")
    numbers = array("f")
    numbers.frombytes(raw)
    if sys.byteorder == "big":  # pragma: no cover
        numbers.byteswap()
    return numbers


def dot(left: Sequence[float], right: Sequence[float]) -> float:
    """Dot product; for unit vectors this is the cosine. Different lengths score zero."""
    if len(left) != len(right):
        return 0.0
    return float(sum(map(mul, left, right)))


def fingerprint(model: str, use_dim: int, chars: int, chunks: int, document_prefix: str) -> str:
    """Names everything a stored vector depends on; another fingerprint is another store."""
    payload = json.dumps([model, use_dim, chars, chunks, document_prefix])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def chunk_name(path: str, number: int) -> str:
    return f"{path}#{number}"


def split_chunks(title: str, body: str, chars: int, limit: int) -> list[str]:
    """Cut a note into at most `limit` pieces of at most `chars` characters, title in front.

    Pieces end at a heading or a blank line when one is near; a note that fits is one piece.
    With `limit` 1 this is the note's first `chars` characters, as before spec 0043.
    """
    chars = max(chars, 200)
    limit = max(limit, 1)
    head = (title.strip() + "\n") if title.strip() else ""
    room = max(chars - len(head), 100)
    text = body.strip()
    if not text:
        return [head.strip()[:chars]] if head.strip() else []
    pieces: list[str] = []
    start = 0
    while start < len(text) and len(pieces) < limit:
        end = min(start + room, len(text))
        if end < len(text):
            window = text[start:end]
            cut = max(
                (m.start() for m in _HEADING.finditer(window) if m.start() > room // 3),
                default=-1,
            )
            if cut < 0:
                gaps = [m.start() for m in _PARAGRAPHS.finditer(window) if m.start() > room // 3]
                cut = gaps[-1] if gaps else -1
            if cut > 0:
                end = start + cut
        piece = text[start:end].strip()
        if piece:
            pieces.append((head + piece)[:chars])
        start = max(end, start + 1)
    return pieces


def window_around(title: str, body: str, line: int, chars: int) -> str:
    """The title and the lines around body line `line` (0-based), up to `chars` characters.

    Lines are added on both sides while they fit, so the matching line is never the one cut off.
    """
    lines = body.split(chr(10))
    centre = min(max(line, 0), len(lines) - 1)
    head = title.strip() + chr(10) if title.strip() else ""
    room = max(chars - len(head), 1)
    text = lines[centre][:room]
    low = high = centre
    grew = True
    while grew:
        grew = False
        if high < len(lines) - 1 and len(text) + len(lines[high + 1]) + 1 <= room:
            high += 1
            text = text + chr(10) + lines[high]
            grew = True
        if low > 0 and len(text) + len(lines[low - 1]) + 1 <= room:
            low -= 1
            text = lines[low] + chr(10) + text
            grew = True
    return head + text


def best_pieces(
    query: Sequence[float], vectors: Mapping[str, Sequence[Sequence[float]]]
) -> dict[str, tuple[float, int]]:
    """For each note its best score and which piece gave it."""
    best: dict[str, tuple[float, int]] = {}
    for path, chunks in vectors.items():
        scored = [(dot(query, chunk), -number) for number, chunk in enumerate(chunks)]
        if scored:
            top = max(scored)
            best[path] = (top[0], -top[1])
    return best


def best_scores(
    query: Sequence[float], vectors: Mapping[str, Sequence[Sequence[float]]]
) -> dict[str, float]:
    """For each note the best dot product over its chunks."""
    scores: dict[str, float] = {}
    for path, chunks in vectors.items():
        if chunks:
            scores[path] = max(dot(query, chunk) for chunk in chunks)
    return scores
