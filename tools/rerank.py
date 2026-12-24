#!/usr/bin/env python3
"""The reranker command for `kdx kb find --rerank` (spec 0043, E-1): a local model, stdlib only.

The kit runs this as `modules.retrieval.reranker_command`, writes `{"model", "query", "documents"}`
on stdin and expects `{"scores"}` on stdout, one number per document, in order, higher is better.
Any failure exits non-zero and the kit keeps the ranking it had. The kit itself makes no network
call; this script is the operator's choice, like `tools/embed.py`.

It talks to a server with a `/v1/rerank` endpoint (llama.cpp `llama-server --reranking`, or a
router in front of it, vLLM, Jina, Cohere-compatible servers):

    # kdx.local.yml
    modules:
      retrieval:
        reranker_command: "python tools/rerank.py"
        reranker_model: "Qwen3-Reranker-4B.i1-Q6_K"

Where it connects comes from `--url` or `KB_RERANK_URL` (default
`http://127.0.0.1:8080/v1/rerank`). A key, when the server wants one, comes only from the
environment variable `KB_RERANK_KEY` and is never printed.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import socket
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Sequence
from typing import Any, Final

DEFAULT_URL: Final[str] = "http://127.0.0.1:8080/v1/rerank"
CONNECT_SECONDS: Final[float] = 1.0
DEFAULT_TIMEOUT: Final[float] = 110.0


def scores_of(payload: Any, count: int) -> list[float]:
    """Pull one score per document, in the order of the documents, out of a rerank answer."""
    if not isinstance(payload, dict):
        raise ValueError("the answer is not an object")
    rows = payload.get("results", payload.get("data"))
    if isinstance(rows, list):
        scores: list[float | None] = [None] * count
        for position, item in enumerate(rows):
            if not isinstance(item, dict):
                raise ValueError("a result is not an object")
            index = int(item.get("index", position))
            value = item.get("relevance_score", item.get("score"))
            if not 0 <= index < count or not isinstance(value, int | float):
                raise ValueError("a result has no usable index or score")
            scores[index] = float(value)
    elif isinstance(payload.get("scores"), list):
        scores = [float(x) for x in payload["scores"]]
    else:
        raise ValueError("the answer holds neither results[].relevance_score nor scores")
    if len(scores) != count or any(x is None or not math.isfinite(x) for x in scores):
        raise ValueError(f"asked for {count} scores, got a different or incomplete set")
    return [float(x) for x in scores if x is not None]


def rerank(
    url: str, model: str, query: str, documents: Sequence[str], timeout: float
) -> list[float]:
    """Ask the endpoint to score every document against the query."""
    if not documents:
        return []
    headers = {"Content-Type": "application/json"}
    key = os.environ.get("KB_RERANK_KEY", "").strip()
    if key:
        headers["Authorization"] = "Bearer " + key
    request = urllib.request.Request(
        url,
        data=json.dumps(
            {"model": model, "query": query, "documents": list(documents), "top_n": len(documents)}
        ).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    return scores_of(payload, len(documents))


def reachable(url: str, timeout: float = CONNECT_SECONDS) -> None:
    """Raise at once when nothing listens there: a server that is off must not cost the wait
    that a slow model may."""
    parts = urllib.parse.urlsplit(url)
    port = parts.port or (443 if parts.scheme == "https" else 80)
    socket.create_connection((parts.hostname or "", port), timeout=timeout).close()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default=os.environ.get("KB_RERANK_URL", DEFAULT_URL))
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)
    args = parser.parse_args(argv)
    if not str(args.url).startswith(("http://", "https://")):
        print("rerank: the URL must be http:// or https://", file=sys.stderr)
        return 2
    try:
        request = json.loads(sys.stdin.read() or "{}")
        query = request.get("query", "")
        documents = request.get("documents", [])
        if not isinstance(query, str) or not isinstance(documents, list):
            raise ValueError("query must be a string and documents a list")
        if not all(isinstance(item, str) for item in documents):
            raise ValueError("documents must be a list of strings")
        model = str(request.get("model") or "default")
        reachable(str(args.url))
        scores = rerank(str(args.url), model, query, documents, float(args.timeout))
    except (OSError, ValueError, urllib.error.URLError) as error:
        print(f"rerank: {type(error).__name__}: {error}", file=sys.stderr)
        return 1
    sys.stdout.write(json.dumps({"scores": scores}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
