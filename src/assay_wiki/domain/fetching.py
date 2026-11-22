"""Fetching documentation: a declared host command, never the kit's own network call.

The kit makes no network call. A human declares, for a corpus, the command that produces its
current files (a script of theirs that downloads and converts to Markdown) and, optionally, a
cheap command that says whether upstream moved at all. The kit runs those as plain argument
lists (no shell, a time limit, a staging folder inside disposable state), and everything that
comes back goes through the ordinary corpus refresh: classification, the declared adapter,
validation, a classified diff, a plan id, and Review. The command is configuration written by
the operator, never a value taken from a request.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

EMITTED_CODES: Final[tuple[str, ...]] = (
    "CORPUS_FETCH_UNDECLARED",
    "CORPUS_FETCH_FAILED",
    "CORPUS_FETCH_UNSAFE",
    "CORPUS_UPSTREAM_SAME",
)

#: What a `check` command exits with when upstream has not moved (0 means "it moved").
UPSTREAM_SAME: Final[int] = 10
DEFAULT_TIMEOUT: Final[int] = 300
MAX_TIMEOUT: Final[int] = 3600
TAIL_CHARS: Final[int] = 600


@dataclass(frozen=True, slots=True)
class FetchSpec:
    """How one corpus is brought up to date."""

    name: str
    fetch: tuple[str, ...]
    check: tuple[str, ...]
    commit: tuple[str, ...]
    dest: str
    timeout: int


def _argv(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):
        return (value,) if value.strip() else ()
    if isinstance(value, Sequence) and not isinstance(value, bytes):
        items = tuple(str(item) for item in value if isinstance(item, str | int | float))
        return items if items and items[0].strip() else ()
    return ()


def fetch_specs(value: Any) -> dict[str, FetchSpec]:
    """Read the operator's declarations; an entry without a fetch command is ignored."""
    if not isinstance(value, Mapping):
        return {}
    found: dict[str, FetchSpec] = {}
    for name, entry in value.items():
        if not isinstance(entry, Mapping):
            continue
        fetch = _argv(entry.get("fetch"))
        if not fetch:
            continue
        try:
            timeout = int(entry.get("timeout", DEFAULT_TIMEOUT))
        except (TypeError, ValueError):
            timeout = DEFAULT_TIMEOUT
        found[str(name)] = FetchSpec(
            name=str(name),
            fetch=fetch,
            check=_argv(entry.get("check")),
            commit=_argv(entry.get("commit")),
            dest=str(entry.get("dest", "") or ""),
            timeout=min(max(timeout, 1), MAX_TIMEOUT),
        )
    return found


def expand(argv: Sequence[str], *, dest: Path, name: str) -> list[str]:
    """Fill `{dest}` and `{name}` in an argument list; nothing else is interpreted."""
    return [item.replace("{dest}", str(dest)).replace("{name}", name) for item in argv]


def staging_folder(root: Path, disposable_dir: str, spec: FetchSpec) -> Path | None:
    """Where the command writes. It must be strictly inside this corpus's own disposable folder.

    The folder is emptied before every fetch, so a destination that reaches the disposable root
    or another subsystem's cache (the search cache, another corpus) is refused.
    """
    own = (root / disposable_dir).resolve() / "corpora" / spec.name
    chosen = (root / spec.dest) if spec.dest else own / "incoming"
    try:
        resolved = chosen.resolve()
    except OSError:
        return None
    if resolved == own or own not in resolved.parents:
        return None
    return resolved


def clear_folder(folder: Path) -> None:
    """Empty the staging folder so a file upstream removed is not left behind."""
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True, exist_ok=True)


def run_command(argv: Sequence[str], *, cwd: Path, timeout: int) -> tuple[int, str]:
    """Run one declared command; -1 means it could not run or ran out of time."""
    try:
        done = subprocess.run(
            list(argv),
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            shell=False,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
    except subprocess.TimeoutExpired:
        return -1, "timed out after " + str(timeout) + " s"
    except (OSError, ValueError) as error:
        return -1, str(error)
    text = (done.stderr or done.stdout or "").strip()
    return done.returncode, text[-TAIL_CHARS:]
