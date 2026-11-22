"""A tiny stdlib client of the knowledge base for agents' helpers (spec 0046, K-1..K-3).

Two jobs, nothing else: the memory hook reads ``/api/v1/kb/*`` with it, and
``python -m assay_wiki.kb_client --headers`` prints the token header for an MCP client's
``headersHelper``, so the client entry for ``POST /api/v1/mcp`` never holds the secret.
The daemon decides every right; this module only carries the caller's token.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

DEFAULT_URL: Final[str] = "http://127.0.0.1:8765"
TIMEOUT_SECONDS: Final[float] = 30.0


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the token to wherever it points; refuse it (K-2)."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


# No proxy and no redirect: the token goes to ASSAY_WIKI_URL and nowhere else.
_OPENER: Final = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


class KbError(Exception):
    """A call that did not succeed; the message never holds the token."""


def token(env: Mapping[str, str]) -> str:
    """The caller's token: ASSAY_WIKI_TOKEN, else the file ASSAY_WIKI_TOKEN_FILE names (K-1)."""
    value = env.get("ASSAY_WIKI_TOKEN", "")
    where = env.get("ASSAY_WIKI_TOKEN_FILE", "")
    if not value and where:
        try:
            value = Path(where).expanduser().read_text(encoding="utf-8").strip()
        except OSError as error:
            raise KbError(f"cannot read ASSAY_WIKI_TOKEN_FILE: {error.strerror}") from error
    if not value:
        raise KbError("ASSAY_WIKI_TOKEN or ASSAY_WIKI_TOKEN_FILE is not set")
    return value


def get(
    route: str,
    arguments: Mapping[str, Any],
    env: Mapping[str, str],
    timeout: float = TIMEOUT_SECONDS,
) -> str:
    """GET ``/api/v1/kb/<route>`` with the caller's token and return the answer text (K-2)."""
    base = env.get("ASSAY_WIKI_URL", DEFAULT_URL).rstrip("/")
    args = {key: value for key, value in arguments.items() if value is not None}
    url = f"{base}/api/v1/kb/{route}" + ("?" + urllib.parse.urlencode(args) if args else "")
    headers = {"X-Kdx-Token": token(env), "Accept": "application/json"}
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with _OPENER.open(request, timeout=timeout) as response:
            return str(response.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", "replace")
        if error.code == 404 and _is_verdict(body):
            return body  # "nothing found" is an answer, not a failure
        raise KbError(f"HTTP {error.code}: {body}") from error
    except (urllib.error.URLError, OSError) as error:
        raise KbError(f"cannot reach {base}: {error}") from error


def _is_verdict(body: str) -> bool:
    try:
        parsed = json.loads(body)
    except ValueError:
        return False
    return isinstance(parsed, dict) and "verdict" in parsed


def main(argv: Sequence[str] | None = None) -> int:
    """``--headers``: print ``{"X-Kdx-Token": ...}`` for an MCP client's headersHelper (K-3)."""
    args = list(sys.argv[1:] if argv is None else argv)
    if args != ["--headers"]:
        print("usage: python -m assay_wiki.kb_client --headers", file=sys.stderr)
        return 2
    try:
        print(json.dumps({"X-Kdx-Token": token(dict(os.environ))}))
    except KbError as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
