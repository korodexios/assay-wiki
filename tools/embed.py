#!/usr/bin/env python3
"""The embedder command for `kdx kb find --semantic` (spec 0037, R-9): a local model, stdlib only.

The kit runs this as `modules.retrieval.embedder_command`, writes `{"model", "texts"}` on stdin and
expects `{"vectors"}` on stdout, one vector per text, in order. Any failure exits non-zero and the
kit keeps its lexical ranking. The kit itself makes no network call; this script is the operator's
choice, like `tools/docs_fetch.py`.

It talks to any server with an OpenAI-style embeddings endpoint, which llama.cpp (`llama-server
--embedding`), Ollama, LM Studio and vLLM all offer, and to Ollama's own `/api/embed`:

    llama-server -m nomic-embed-text-v1.5.Q8_0.gguf --embedding --port 8080

    # kdx.local.yml
    modules:
      retrieval:
        embedder_command: "python tools/embed.py"
        embedder_model: "nomic-embed-text"

Where it connects comes from `--url` or `KB_EMBED_URL` (default
`http://127.0.0.1:8080/v1/embeddings`). A key, when the server wants one, comes only from the
environment variable `KB_EMBED_KEY` and is never printed.
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Sequence
from typing import Any, Final

DEFAULT_URL: Final[str] = "http://127.0.0.1:8080/v1/embeddings"
CONNECT_SECONDS: Final[float] = 1.0
DEFAULT_TIMEOUT: Final[float] = 50.0


def vectors_of(payload: Any, count: int) -> list[list[float]]:
    """Pull the vectors out of an OpenAI-style or an Ollama answer, in the order of the texts."""
    if isinstance(payload, dict) and isinstance(payload.get("data"), list):
        rows = sorted(
            (item for item in payload["data"] if isinstance(item, dict)),
            key=lambda item: int(item.get("index", 0)),
        )
        vectors = [item.get("embedding") for item in rows]
    elif isinstance(payload, dict) and isinstance(payload.get("embeddings"), list):
        vectors = list(payload["embeddings"])
    else:
        raise ValueError("the answer holds neither data[].embedding nor embeddings")
    if len(vectors) != count:
        raise ValueError(f"asked for {count} vectors, got {len(vectors)}")
    clean: list[list[float]] = []
    for vector in vectors:
        if not isinstance(vector, list) or not vector:
            raise ValueError("a vector is not a non-empty list of numbers")
        clean.append([float(value) for value in vector])
    return clean


def embed(url: str, model: str, texts: Sequence[str], timeout: float) -> list[list[float]]:
    """Ask the endpoint for one vector per text."""
    if not texts:
        return []
    headers = {"Content-Type": "application/json"}
    key = os.environ.get("KB_EMBED_KEY", "").strip()
    if key:
        headers["Authorization"] = "Bearer " + key
    request = urllib.request.Request(
        url,
        # Both the OpenAI-style endpoint and Ollama's /api/embed take `model` and `input`.
        data=json.dumps({"model": model, "input": list(texts)}).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    return vectors_of(payload, len(texts))


def reachable(url: str, timeout: float = CONNECT_SECONDS) -> None:
    """Raise at once when nothing listens there: a server that is off must not cost the wait
    that a slow model may."""
    parts = urllib.parse.urlsplit(url)
    port = parts.port or (443 if parts.scheme == "https" else 80)
    socket.create_connection((parts.hostname or "", port), timeout=timeout).close()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default=os.environ.get("KB_EMBED_URL", DEFAULT_URL))
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)
    args = parser.parse_args(argv)
    if not str(args.url).startswith(("http://", "https://")):
        print("embed: the URL must be http:// or https://", file=sys.stderr)
        return 2
    try:
        request = json.loads(sys.stdin.read() or "{}")
        texts = request.get("texts", [])
        if not isinstance(texts, list) or not all(isinstance(item, str) for item in texts):
            raise ValueError("texts must be a list of strings")
        model = str(request.get("model") or "default")
        reachable(str(args.url))
        vectors = embed(str(args.url), model, texts, float(args.timeout))
    except (OSError, ValueError, urllib.error.URLError) as error:
        print(f"embed: {type(error).__name__}: {error}", file=sys.stderr)
        return 1
    sys.stdout.write(json.dumps({"vectors": vectors}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
