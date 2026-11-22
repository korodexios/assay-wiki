"""Spec 0046 K-1..K-3: the agents' helper client carries the token and nothing else."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from assay_wiki import kb_client

seen: list[dict[str, Any]] = []


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        seen.append({"path": self.path, "token": self.headers.get("X-Kdx-Token")})
        good = self.headers.get("X-Kdx-Token") == "good"
        self.send_response(200 if good else 401)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"ok": true}' if good else b'{"error": "token"}')

    def log_message(self, format: str, *args: Any) -> None:
        return


def _serve(handler: type[BaseHTTPRequestHandler]) -> tuple[HTTPServer, str]:
    server = HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


@pytest.fixture
def env() -> Iterator[dict[str, str]]:
    seen.clear()
    server, url = _serve(_Handler)
    yield {"ASSAY_WIKI_URL": url, "ASSAY_WIKI_TOKEN": "good"}
    server.shutdown()


def test_a_read_sends_the_token_and_the_query(env: dict[str, str]) -> None:
    assert json.loads(kb_client.get("context", {"q": "opnsense", "tokens": 600}, env)) == {
        "ok": True
    }
    assert seen == [{"path": "/api/v1/kb/context?q=opnsense&tokens=600", "token": "good"}]


def test_a_refusal_is_an_error_that_never_echoes_the_token(env: dict[str, str]) -> None:
    with pytest.raises(kb_client.KbError) as caught:
        kb_client.get("guide", {}, {**env, "ASSAY_WIKI_TOKEN": "secret-bad"})
    assert "401" in str(caught.value) and "secret-bad" not in str(caught.value)
    with pytest.raises(kb_client.KbError):
        kb_client.get("guide", {}, {"ASSAY_WIKI_URL": env["ASSAY_WIKI_URL"]})


def test_the_token_can_come_from_a_file(tmp_path: Path, env: dict[str, str]) -> None:
    token_file = tmp_path / "t"
    token_file.write_text("good\n", encoding="utf-8")
    from_file = {"ASSAY_WIKI_URL": env["ASSAY_WIKI_URL"], "ASSAY_WIKI_TOKEN_FILE": str(token_file)}
    assert json.loads(kb_client.get("guide", {}, from_file)) == {"ok": True}
    from_file["ASSAY_WIKI_TOKEN_FILE"] = str(tmp_path / "missing")
    with pytest.raises(kb_client.KbError):
        kb_client.get("guide", {}, from_file)


def test_an_empty_search_is_an_answer_not_an_error() -> None:
    body = '{"verdict": "empty", "codes": ["RETR_NO_MATCH"]}'

    class Empty(_Handler):
        def do_GET(self) -> None:
            self.send_response(404)
            self.end_headers()
            self.wfile.write(body.encode())

    server, url = _serve(Empty)
    try:
        assert (
            kb_client.get("find", {"q": "x"}, {"ASSAY_WIKI_URL": url, "ASSAY_WIKI_TOKEN": "t"})
            == body
        )
    finally:
        server.shutdown()


def test_a_redirect_is_never_followed_with_the_token() -> None:
    hits: list[str] = []

    class Redirect(_Handler):
        def do_GET(self) -> None:
            hits.append(self.path)
            self.send_response(302)
            self.send_header("Location", "/elsewhere")
            self.end_headers()

    server, url = _serve(Redirect)
    try:
        with pytest.raises(kb_client.KbError):
            kb_client.get("guide", {}, {"ASSAY_WIKI_URL": url, "ASSAY_WIKI_TOKEN": "t"})
        assert hits == ["/api/v1/kb/guide"]
    finally:
        server.shutdown()


def test_headers_prints_the_token_header_for_a_headers_helper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    token_file = tmp_path / "t"
    token_file.write_text("abc\n", encoding="utf-8")
    monkeypatch.delenv("ASSAY_WIKI_TOKEN", raising=False)
    monkeypatch.setenv("ASSAY_WIKI_TOKEN_FILE", str(token_file))
    assert kb_client.main(["--headers"]) == 0
    assert json.loads(capsys.readouterr().out) == {"X-Kdx-Token": "abc"}
    monkeypatch.setenv("ASSAY_WIKI_TOKEN_FILE", str(tmp_path / "missing"))
    assert kb_client.main(["--headers"]) == 1
    assert kb_client.main([]) == 2
