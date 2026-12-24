#!/usr/bin/env python3
"""Fetch a documentation site as Markdown, the host side of `kdx corpus sync`.

The kit makes no network call; this script is the operator's command. It is stdlib only.

    python tools/docs_fetch.py --manifest docs.json --check         # exit 10: upstream unchanged
    python tools/docs_fetch.py --manifest docs.json --out DEST      # write Markdown below DEST
    python tools/docs_fetch.py --manifest docs.json --commit        # remember that version

The manifest lists the pages (a base URL is optional, pages may be absolute):

    {"base": "https://docs.example.com/", "pages": [
        {"url": "guide/intro.html", "path": "guide/intro.md"},
        {"url": "https://docs.example.com/api.md", "path": "api.md"}]}

`--check` compares what the server says about each page (ETag, Last-Modified, length) with the
state saved by the last `--commit` (a fetch only leaves a pending state; the corpus commits it
after it really took that version, so a fetch that was never applied is fetched again), so an
unchanged site costs one cheap request per page.
Output is deterministic: no timestamps, so an unchanged page produces identical bytes and the
corpus refresh sees `unchanged`. HTML is converted to plain Markdown (headings, paragraphs,
lists, code, links); anything that is already Markdown or text is written as it arrived.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Sequence
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from typing import Any, Final

EXIT_SAME: Final[int] = 10
EXIT_FAILED: Final[int] = 1
TIMEOUT: Final[int] = 30
SKIPPED_TAGS: Final[frozenset[str]] = frozenset(
    {"script", "style", "nav", "header", "footer", "aside", "form", "noscript", "svg"}
)
NL: Final[str] = chr(10)
FENCE: Final[str] = chr(96) * 3


class _Markdown(HTMLParser):
    """A small, predictable HTML to Markdown converter for documentation pages."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title = ""
        self._skip = 0
        self._pre = False
        self._in_title = False
        self._href: list[str] = []
        self._list: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in SKIPPED_TAGS:
            self._skip += 1
            return
        if self._skip:
            return
        values = dict(attrs)
        if tag == "title":
            self._in_title = True
        elif tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self.parts.append(NL * 2 + "#" * int(tag[1]) + " ")
        elif tag in {"p", "div", "section", "article", "table", "tr"}:
            self.parts.append(NL * 2)
        elif tag == "br":
            self.parts.append(NL)
        elif tag in {"ul", "ol"}:
            self._list.append(tag)
            self.parts.append(NL)
        elif tag == "li":
            marker = "1. " if self._list and self._list[-1] == "ol" else "- "
            self.parts.append(NL + "  " * max(len(self._list) - 1, 0) + marker)
        elif tag == "pre":
            self._pre = True
            self.parts.append(NL * 2 + FENCE + NL)
        elif tag == "code" and not self._pre:
            self.parts.append(chr(96))
        elif tag in {"strong", "b"}:
            self.parts.append("**")
        elif tag in {"em", "i"}:
            self.parts.append("_")
        elif tag == "a":
            self._href.append(values.get("href") or "")
            self.parts.append("[")
        elif tag in {"td", "th"}:
            self.parts.append(" | ")

    def handle_endtag(self, tag: str) -> None:
        if tag in SKIPPED_TAGS:
            self._skip = max(self._skip - 1, 0)
            return
        if self._skip:
            return
        if tag == "title":
            self._in_title = False
        elif tag in {"h1", "h2", "h3", "h4", "h5", "h6", "p", "div", "section", "article"}:
            self.parts.append(NL)
        elif tag in {"ul", "ol"} and self._list:
            self._list.pop()
            self.parts.append(NL)
        elif tag == "pre":
            self._pre = False
            self.parts.append(NL + FENCE + NL * 2)
        elif tag == "code" and not self._pre:
            self.parts.append(chr(96))
        elif tag in {"strong", "b"}:
            self.parts.append("**")
        elif tag in {"em", "i"}:
            self.parts.append("_")
        elif tag == "a" and self._href:
            self.parts.append("](" + self._href.pop() + ")")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
            return
        if self._skip:
            return
        self.parts.append(data if self._pre else re.sub(r"\s+", " ", data))


def html_to_markdown(html: str, source: str) -> str:
    """Convert one HTML page; the title and the source URL go in front matter, nothing else."""
    parser = _Markdown()
    parser.feed(html)
    body = "".join(parser.parts)
    body = re.sub(r"[ \t]+" + NL, NL, body)
    body = re.sub(NL + r"{3,}", NL * 2, body).strip(NL)
    title = " ".join(parser.title.split())
    head = ["---"]
    if title:
        head.append("title: " + title)
    head.append("source: " + source)
    head.append("---")
    return NL.join(head) + NL * 2 + body + NL


def page_list(manifest: dict[str, Any]) -> list[tuple[str, str]]:
    """The (absolute url, relative output path) pairs, with unsafe paths refused."""
    base = str(manifest.get("base", ""))
    pairs: list[tuple[str, str]] = []
    for item in manifest.get("pages", ()):
        url = urllib.parse.urljoin(base, str(item["url"]))
        path = str(
            item.get("path") or PurePosixPath(urllib.parse.urlsplit(url).path).name or "index.md"
        )
        clean = PurePosixPath(path)
        if clean.is_absolute() or ".." in clean.parts or not clean.parts:
            raise ValueError(f"unsafe output path {path!r}")
        pairs.append((url, clean.as_posix()))
    return pairs


def _open(url: str, method: str) -> tuple[bytes, dict[str, str]]:
    request = urllib.request.Request(
        url, method=method, headers={"User-Agent": "kdx-wiki-docs-fetch"}
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        headers = {key.lower(): value for key, value in response.headers.items()}
        return (response.read() if method == "GET" else b""), headers


def signature(url: str) -> str:
    """What the server says about a page, as one comparable string."""
    try:
        _body, headers = _open(url, "HEAD")
    except urllib.error.HTTPError as error:
        if error.code not in {403, 405, 501}:
            raise
        body, headers = _open(url, "GET")
        return "body:" + hashlib.sha256(body).hexdigest()
    parts = [
        headers.get("etag", ""),
        headers.get("last-modified", ""),
        headers.get("content-length", ""),
    ]
    if not any(parts):
        body, _ = _open(url, "GET")
        return "body:" + hashlib.sha256(body).hexdigest()
    return "|".join(parts)


def state_path(manifest_path: Path, explicit: str) -> Path:
    return (
        Path(explicit) if explicit else manifest_path.with_suffix(manifest_path.suffix + ".state")
    )


def pending_path(saved: Path) -> Path:
    """Where a fetch leaves its signatures until the corpus actually took that version."""
    return saved.with_suffix(saved.suffix + ".pending")


def load_state(path: Path) -> dict[str, str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def check(manifest: dict[str, Any], state: dict[str, str]) -> bool:
    """True when every page still has the signature saved by the last fetch."""
    pairs = page_list(manifest)
    if not state or set(state) != {url for url, _ in pairs}:
        return False
    return all(signature(url) == state.get(url) for url, _ in pairs)


def fetch(manifest: dict[str, Any], out: Path) -> dict[str, str]:
    """Write every page below *out*; return the signatures to remember."""
    signatures: dict[str, str] = {}
    for url, relative in page_list(manifest):
        body, headers = _open(url, "GET")
        text = body.decode("utf-8", errors="replace")
        kind = headers.get("content-type", "").lower()
        if "html" in kind or text.lstrip().lower().startswith(("<!doctype html", "<html")):
            text = html_to_markdown(text, url)
        target = out / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode("utf-8"))
        parts = [
            headers.get("etag", ""),
            headers.get("last-modified", ""),
            headers.get("content-length", ""),
        ]
        signatures[url] = (
            "|".join(parts) if any(parts) else "body:" + hashlib.sha256(body).hexdigest()
        )
    return signatures


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else "")
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--check", action="store_true", help="exit 10 when upstream is unchanged")
    parser.add_argument(
        "--commit", action="store_true", help="remember the last fetch as the version we hold"
    )
    parser.add_argument("--state", default="", help="where signatures are remembered")
    args = parser.parse_args(argv)
    try:
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        saved = state_path(args.manifest, args.state)
        if args.commit:
            pending = pending_path(saved)
            if pending.is_file():
                pending.replace(saved)
            return 0
        if args.check:
            return EXIT_SAME if check(manifest, load_state(saved)) else 0
        if args.out is None:
            parser.error("--out is required unless --check is given")
        remembered = fetch(manifest, args.out)
        pending_path(saved).write_text(
            json.dumps(remembered, indent=2, sort_keys=True) + NL, encoding="utf-8"
        )
    except (OSError, ValueError, KeyError, urllib.error.URLError) as error:
        print(f"docs_fetch: {error}", file=sys.stderr)
        return EXIT_FAILED
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
