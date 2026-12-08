"""Spec 0027, "Keeping documentation current": fetch with the operator's command, diff, apply."""

from __future__ import annotations

import hashlib
import http.server
import json
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from korodexios_core import Chassis, ChassisOptions
from tools import docs_fetch

from tests.conftest import REPO_ROOT, module_of, request_for
from tests.test_corpus import docs_corpus

NL = chr(10)
FENCE = chr(96) * 3


class Site:
    """A tiny documentation site on 127.0.0.1 that can change between fetches."""

    def __init__(self, pages: dict[str, str]) -> None:
        self.pages = dict(pages)
        self.requests: list[tuple[str, str]] = []
        site = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def _serve(self, send_body: bool) -> None:
                site.requests.append((self.command, self.path))
                text = site.pages.get(self.path)
                if text is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                data = text.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/markdown")
                self.send_header("ETag", '"' + hashlib.sha256(data).hexdigest()[:16] + '"')
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                if send_body:
                    self.wfile.write(data)

            def do_GET(self) -> None:
                self._serve(True)

            def do_HEAD(self) -> None:
                self._serve(False)

            def log_message(self, *args: Any) -> None:
                return

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def __enter__(self) -> Site:
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.server.shutdown()
        self.server.server_close()


def pages() -> dict[str, str]:
    folder = Path(__file__).parent  # unused: only the fixture text below matters
    del folder
    return {
        "/guide.md": NL.join(
            [
                "# Guide",
                "",
                "## Setup",
                "",
                "Read the manual.",
                "",
                "## Run",
                "",
                FENCE + "bash",
                "kdx run --once",
                FENCE,
                "",
            ]
        ),
        "/cli.md": NL.join(
            [
                "# CLI",
                "",
                "## Commands",
                "",
                "| name | what |",
                "| --- | --- |",
                "| run | one pass |",
                "",
                "## Flags",
                "",
                "Every command answers with --json.",
                "",
            ]
        ),
    }


def manifest_for(site: Site, folder: Path) -> Path:
    path = folder / "docs.json"
    path.write_text(
        json.dumps(
            {
                "base": site.base + "/",
                "pages": [
                    {"url": "guide.md", "path": "guide.md"},
                    {"url": "cli.md", "path": "cli.md"},
                ],
            }
        ),
        encoding="utf-8",
    )
    return path


@contextmanager
def synced_chassis(vault: Path, sources: dict[str, Any]) -> Iterator[Any]:
    instance = Chassis.create(
        ChassisOptions(
            home=REPO_ROOT,
            instance_lock=False,
            install_signals=False,
            cli_overrides={
                "core.ipc.enabled": False,
                "core.log.file_enabled": False,
                "core.log.level": "CRITICAL",
                "modules.vault.root": str(vault),
                "modules.corpus.sources": sources,
            },
        )
    )
    instance.ensure_initialized()
    try:
        yield instance
    finally:
        instance.shutdown()


def declaration(manifest: Path) -> dict[str, Any]:
    tool = str(Path(docs_fetch.__file__).resolve())
    return {
        "chassis-docs": {
            "check": [sys.executable, tool, "--manifest", str(manifest), "--check"],
            "fetch": [sys.executable, tool, "--manifest", str(manifest), "--out", "{dest}"],
            "commit": [sys.executable, tool, "--manifest", str(manifest), "--commit"],
            "timeout": 60,
        }
    }


def test_sources_written_as_yaml_leaves_are_read_back(vault: Path, tmp_path: Path) -> None:
    """kdx.yml is flattened to leaves; the declarations must come back as one mapping."""
    entry = declaration(tmp_path / "manifest.json")["chassis-docs"]
    instance = Chassis.create(
        ChassisOptions(
            home=REPO_ROOT,
            instance_lock=False,
            install_signals=False,
            cli_overrides={
                "core.ipc.enabled": False,
                "core.log.file_enabled": False,
                "core.log.level": "CRITICAL",
                "modules.vault.root": str(vault),
                **{f"modules.corpus.sources.chassis-docs.{key}": entry[key] for key in entry},
            },
        )
    )
    instance.ensure_initialized()
    try:
        found = module_of(instance, "corpus").sources()
    finally:
        instance.shutdown()
    assert list(found) == ["chassis-docs"]
    assert found["chassis-docs"].fetch == tuple(entry["fetch"])
    assert found["chassis-docs"].timeout == 60


def test_the_fetch_tool_checks_cheaply_and_writes_deterministic_markdown(tmp_path: Path) -> None:
    with Site(pages()) as site:
        manifest = manifest_for(site, tmp_path)
        out = tmp_path / "out"
        assert docs_fetch.main(["--manifest", str(manifest), "--check"]) == 0  # never fetched
        assert docs_fetch.main(["--manifest", str(manifest), "--out", str(out)]) == 0
        # A fetch alone is not remembered: until the corpus took it, upstream still counts as moved.
        assert docs_fetch.main(["--manifest", str(manifest), "--check"]) == 0
        assert docs_fetch.main(["--manifest", str(manifest), "--commit"]) == 0
        assert (out / "guide.md").read_text(encoding="utf-8") == pages()["/guide.md"]
        before = len(site.requests)
        assert docs_fetch.main(["--manifest", str(manifest), "--check"]) == docs_fetch.EXIT_SAME
        assert {method for method, _ in site.requests[before:]} == {"HEAD"}  # no body downloaded
        site.pages["/guide.md"] += "More." + NL
        assert docs_fetch.main(["--manifest", str(manifest), "--check"]) == 0
        assert docs_fetch.main(["--manifest", str(tmp_path / "missing.json"), "--check"]) == 1


def test_html_becomes_stable_markdown_without_timestamps() -> None:
    html = (
        "<html><head><title>Retention</title><style>x{}</style></head><body>"
        "<nav>menu</nav><h1>Retention</h1><p>Keep <b>receipts</b> and see "
        '<a href="/rules">the rules</a>.</p><ul><li>one</li><li>two</li></ul>'
        "<pre>kdx run --once</pre><footer>bye</footer></body></html>"
    )
    first = docs_fetch.html_to_markdown(html, "https://example.test/r")
    assert first == docs_fetch.html_to_markdown(html, "https://example.test/r")
    assert first.startswith("---" + NL + "title: Retention" + NL + "source: https://example.test/r")
    assert "# Retention" in first and "**receipts**" in first and "[the rules](/rules)" in first
    assert "- one" in first and "- two" in first and "kdx run --once" in first
    assert "menu" not in first and "bye" not in first and "x{}" not in first


def test_an_unsafe_output_path_in_a_manifest_is_refused() -> None:
    for bad in ("../x.md", "/etc/x.md"):
        try:
            docs_fetch.page_list({"base": "http://h/", "pages": [{"url": "a", "path": bad}]})
        except ValueError:
            continue
        raise AssertionError(bad)


def test_sync_downloads_once_then_replaces_only_what_changed(vault: Path, tmp_path: Path) -> None:
    with Site(pages()) as site:
        manifest = manifest_for(site, tmp_path)
        with synced_chassis(vault, declaration(manifest)) as instance:
            corpus = module_of(instance, "corpus")
            preview = corpus.sync("chassis-docs")
            assert preview.kind == "planned", (preview.kind, preview.codes, preview.data)
            assert preview.data["plan_id"] and not corpus.corpora()
            first = corpus.sync("chassis-docs", apply=True, actor="alex")
            assert first.kind == "applied", (first.kind, first.codes, first.data)
            assert len(module_of(instance, "identity").records()) == 2

            fetched = len(site.requests)
            same = corpus.sync("chassis-docs", apply=True, actor="alex")
            assert same.kind == "unchanged" and same.codes == ("CORPUS_UPSTREAM_SAME",)
            assert {method for method, _ in site.requests[fetched:]} == {"HEAD"}

            site.pages["/guide.md"] = pages()["/guide.md"].replace(
                "Read the manual.", "Read the manual twice."
            )
            changed = corpus.sync("chassis-docs", apply=True, actor="alex")
            assert changed.kind == "applied", (changed.kind, changed.codes, changed.data)
            summary = {
                str(row["action"]): int(row["count"]) for row in changed.data["plan"]["summary"]
            }
            assert summary["content_changed"] == 1 and summary["unchanged"] == 1
            records = module_of(instance, "identity").records()
            assert len(records) == 3  # one new capture; the unchanged page was not recaptured
            assert any(record.superseded_by for record in records)
            staged = vault / "var" / "corpora" / "chassis-docs" / "incoming" / "guide.md"
            assert "twice" in staged.read_text(encoding="utf-8")


def test_sync_refuses_what_is_undeclared_unsafe_or_failing(vault: Path, tmp_path: Path) -> None:
    sources = {
        "broken": {"fetch": [sys.executable, "-c", "import sys; sys.exit(3)"]},
        "escape": {"fetch": [sys.executable, "-c", "pass"], "dest": "../outside"},
        "inside": {"fetch": [sys.executable, "-c", "pass"], "dest": "raw/notes"},
        "other-cache": {"fetch": [sys.executable, "-c", "pass"], "dest": "var/retrieval"},
        "other-corpus": {"fetch": [sys.executable, "-c", "pass"], "dest": "var/corpora/else/x"},
        "own-root": {"fetch": [sys.executable, "-c", "pass"], "dest": "var/corpora/own-root"},
        "unknown-binary": {"fetch": ["definitely-not-a-program-xyz"]},
    }
    with synced_chassis(vault, sources) as instance:
        corpus = module_of(instance, "corpus")
        assert corpus.sync("nothing").codes == ("CORPUS_FETCH_UNDECLARED",)
        assert corpus.sync("escape").codes == ("CORPUS_FETCH_UNSAFE",)
        assert corpus.sync("inside").codes == ("CORPUS_FETCH_UNSAFE",)
        for name in ("other-cache", "other-corpus", "own-root"):
            assert corpus.sync(name).codes == ("CORPUS_FETCH_UNSAFE",)
        failed = corpus.sync("broken")
        assert failed.kind == "refused" and failed.codes == ("CORPUS_FETCH_FAILED",)
        assert failed.data["exit"] == 3 and failed.data["step"] == "fetch"
        assert corpus.sync("unknown-binary").codes == ("CORPUS_FETCH_FAILED",)
        assert not (vault / "raw" / "notes").exists()


def test_the_sync_command_syncs_all_and_reports_the_worst(vault: Path, tmp_path: Path) -> None:
    from assay_wiki.modules.corpus.module import _corpus_sync_command

    with Site(pages()) as site:
        manifest = manifest_for(site, tmp_path)
        with synced_chassis(vault, declaration(manifest)) as instance:
            ask = {"names": [], "all": True, "as_json": True, "actor": "alex"}
            assert _corpus_sync_command(request_for(instance, apply=False, force=False, **ask)) == 0
            assert _corpus_sync_command(request_for(instance, apply=True, force=False, **ask)) == 0
            assert _corpus_sync_command(request_for(instance, apply=True, force=False, **ask)) == 10
            ask["names"], ask["all"] = ["ghost"], False
            assert (
                _corpus_sync_command(request_for(instance, apply=False, force=False, **ask)) == 20
            )
            ask["names"] = []
            assert (
                _corpus_sync_command(request_for(instance, apply=False, force=False, **ask)) == 20
            )


def test_an_unstaged_corpus_folder_helper_is_still_the_same_adapter(tmp_path: Path) -> None:
    folder = docs_corpus(tmp_path / "docs")
    assert (folder / "guide.md").is_file()
