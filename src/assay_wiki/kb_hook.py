"""Memory reminder hook (spec 0046 H-1..H-3): citable knowledge-base context for a prompt.

Wired as a Claude Code ``UserPromptSubmit`` hook: reads the hook JSON on stdin, asks the knowledge
base for the best sections, prints a short block that the agent sees as context. Any failure is
silent: a hook must never block the user.
"""

from __future__ import annotations

import json
import os
import re
import sys
import unicodedata
from collections.abc import Mapping
from typing import Any, Final, TextIO

from assay_wiki import kb_client

MIN_PROMPT_CHARS: Final[int] = 20
MAX_TERMS: Final[int] = 8
MAX_PIECES: Final[int] = 3
MAX_FALLBACKS: Final[int] = 3
SNIPPET_CHARS: Final[int] = 420
TOKEN_BUDGET: Final[int] = 600
# Per call: up to 1 + MAX_FALLBACKS calls must fit the hook's own timeout (6 s in settings).
CALL_TIMEOUT_SECONDS: Final[float] = 1.2
_WORD = re.compile(r"[\w][\w.-]{3,}", re.UNICODE)
#: Third-party documentation is large and matches almost any single word (H-5).
CORPORA_PREFIX: Final[str] = "wiki/corpora/"


def _fold(text: str) -> str:
    """Lower case without diacritics, so 'nové' and 'nove' are one word."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def terms(prompt: str) -> str:
    """The longest distinct words of a prompt, in order of appearance (lexical search, H-2)."""
    seen: dict[str, None] = {}
    for match in _WORD.findall(prompt.lower()):
        word = match.strip(".-")  # "firewall." at the end of a sentence is "firewall"
        if len(word) >= 4:
            seen.setdefault(word, None)
    chosen = set(sorted(seen, key=len, reverse=True)[:MAX_TERMS])
    return " ".join(word for word in seen if word in chosen)


def relevant(piece: Mapping[str, Any], attempt: str, full: bool) -> bool:
    """H-4/H-5: every word of the attempt must match; a fallback word must name the piece.

    Search ranks a note that matches only part of a query, so a full attempt counts only
    when the piece's ``matched`` terms cover every word (a piece without the field, from an
    older daemon, counts as before). A single-word fallback counts only when the word is a
    whole word of the path, heading or title; for third-party documentation under
    ``wiki/corpora/``, where nearly any word appears in some heading, only of the path.
    """
    words = _words(attempt)
    matched = piece.get("matched")
    if isinstance(matched, list) and not words <= {_fold(str(term)) for term in matched}:
        return False
    if full:
        return True
    path = str(piece.get("path", ""))
    if path.startswith(CORPORA_PREFIX):
        return words <= _words(path)
    return words <= _words(f"{path} {piece.get('heading', '')} {piece.get('title', '')}")


def _words(text: str) -> set[str]:
    """The index's words of *text*: folded, split at anything not a letter or digit."""
    return set(re.findall(r"[^\W_]+", _fold(text), re.UNICODE))


def render(answer: Mapping[str, Any], attempt: str = "", full: bool = True) -> str:
    """A compact, citable block from a ``kb_context`` answer; empty when nothing was found."""
    data = answer.get("data")
    pieces = data.get("pieces") if isinstance(data, dict) else None
    if answer.get("verdict") != "found" or not isinstance(pieces, list):
        return ""
    pieces = [piece for piece in pieces if relevant(piece, attempt, full)]
    if not pieces:
        return ""
    lines = ["Knowledge base (assay-wiki) may help; cite path:line, say when it is bronze:"]
    for piece in pieces[:MAX_PIECES]:
        text = " ".join(str(piece.get("text", "")).split())[:SNIPPET_CHARS]
        lines.append(f"- {piece.get('path')}:{piece.get('line')} - {text}")
    return "\n".join(lines)


def candidates(query: str) -> list[str]:
    """The full query, then its longest words one by one: search is AND, one odd word kills it."""
    split = query.split()  # already distinct; a stable sort keeps ties in prompt order
    words = sorted(split, key=len, reverse=True)[:MAX_FALLBACKS]
    return [query, *words] if len(split) > 1 else [query]


def run(stdin: TextIO, env: Mapping[str, str]) -> str:
    """The text to print for one hook invocation (H-1)."""
    payload = json.load(stdin)
    prompt = str(payload.get("prompt", "")) if isinstance(payload, dict) else ""
    query = terms(prompt) if len(prompt) >= MIN_PROMPT_CHARS else ""
    for index, attempt in enumerate(candidates(query) if query else []):
        raw = kb_client.get(
            "context", {"q": attempt, "tokens": TOKEN_BUDGET}, env, timeout=CALL_TIMEOUT_SECONDS
        )
        block = render(json.loads(raw), attempt, full=index == 0)
        if block:
            return block
    return ""


def main() -> None:
    try:
        text = run(sys.stdin, dict(os.environ))
    except (kb_client.KbError, OSError, ValueError):  # a hook never blocks the prompt (H-3)
        return
    if text:
        print(text)


if __name__ == "__main__":
    main()
