"""tools/embed.py: the real embedder command behind `kb find --semantic` (spec 0037, R-9)."""

from __future__ import annotations

import io
import json
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from tools import embed

from tests.conftest import REPO_ROOT

NL = chr(10)


def toy_vector(text: str) -> list[float]:
    low = text.lower()
    return [float(low.count("coffee") + low.count("espresso")), float(low.count("chassis")), 0.01]


class _Handler(BaseHTTPRequestHandler):
    shape = "openai"
    seen_auth = ""

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8"))
        type(self).seen_auth = self.headers.get("Authorization", "")
        texts = body["input"]
        if type(self).shape == "openai":
            rows = [{"index": i, "embedding": toy_vector(t)} for i, t in enumerate(texts)]
            answer: dict[str, Any] = {"data": list(reversed(rows))}  # order comes from index
        else:
            answer = {"embeddings": [toy_vector(t) for t in texts]}
        data = json.dumps(answer).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args: Any) -> None:
        return


@pytest.fixture
def server() -> Iterator[str]:
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}/v1/embeddings"
    finally:
        httpd.shutdown()
        httpd.server_close()


def run(argv: list[str], payload: dict[str, Any], monkeypatch: Any, capsys: Any) -> int:
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    return embed.main(argv)


@pytest.mark.parametrize("shape", ["openai", "ollama"])
def test_vectors_come_back_in_the_order_of_the_texts(
    server: str, shape: str, monkeypatch: Any, capsys: Any
) -> None:
    monkeypatch.setattr(_Handler, "shape", shape)
    code = run(
        ["--url", server], {"model": "m", "texts": ["coffee", "chassis"]}, monkeypatch, capsys
    )
    assert code == 0
    assert json.loads(capsys.readouterr().out) == {
        "vectors": [toy_vector("coffee"), toy_vector("chassis")]
    }


def test_the_key_comes_only_from_the_environment(
    server: str, monkeypatch: Any, capsys: Any
) -> None:
    monkeypatch.setenv("ASSAY_EMBED_KEY", "secret-123")
    assert run(["--url", server], {"model": "m", "texts": ["x"]}, monkeypatch, capsys) == 0
    assert _Handler.seen_auth == "Bearer secret-123"
    assert "secret-123" not in capsys.readouterr().out


def test_a_failure_exits_non_zero_so_the_kit_keeps_lexical(monkeypatch: Any, capsys: Any) -> None:
    dead = "http://127.0.0.1:9/v1/embeddings"
    assert run(["--url", dead, "--timeout", "2"], {"texts": ["x"]}, monkeypatch, capsys) == 1
    assert run(["--url", "file:///etc/passwd"], {"texts": ["x"]}, monkeypatch, capsys) == 2
    with pytest.raises(ValueError):
        embed.vectors_of({"data": [{"index": 0, "embedding": [1.0]}]}, 2)


def test_semantic_search_runs_through_the_tool(server: str, vault: Path) -> None:
    from tests.test_retrieval import doc, hybrid_chassis, note, retrieval, seed

    seed(vault)
    note(vault, "wiki/topics/drinks.md", doc("# Drinks", "", "Espresso is a strong brew."))
    wrapper = vault.parent / "embed_cmd.py"
    wrapper.write_text(
        NL.join(
            [
                "import sys",
                f"sys.path.insert(0, {str(REPO_ROOT)!r})",
                "from tools import embed",
                f"raise SystemExit(embed.main(['--url', {server!r}]))",
            ]
        )
        + NL,
        encoding="utf-8",
    )
    instance = hybrid_chassis(vault, wrapper)
    try:
        found = retrieval(instance).find("coffee", semantic=True)
        assert found.data["mode"] == "hybrid", found.codes
        assert found.data["results"][0]["path"] == "wiki/topics/drinks.md"
    finally:
        instance.shutdown()
