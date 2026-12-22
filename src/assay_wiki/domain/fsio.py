"""Durable file writes: whole-file replacement that never leaves half a record behind.

Every durable record (journals, receipts, cases, decisions, plans, ...) is written
through here. A plain ``Path.write_text`` truncates the target first, so a crash in
the middle leaves a cut-off file; on Windows it also turns every newline into CRLF,
which changes the bytes that are hashed. These helpers write a sibling temporary file,
flush it to disk, and swap it in with ``os.replace`` (atomic on the same volume), and
they always write ``\\n`` line endings.
"""

from __future__ import annotations

import contextlib
import os
import threading
import time
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Final

from kdx_core.fsio import atomic_write_bytes as core_bytes
from kdx_core.fsio import atomic_write_text as core_text
from kdx_core.kernel.instance_lock import lock_descriptor, unlock_descriptor

EMITTED_CODES: Final[tuple[str, ...]] = ()


def atomic_write_bytes(path: Path, data: bytes) -> Path:
    """Replace *path* with *data* atomically (the core primitive); the parent is created."""
    return core_bytes(path, data)


def atomic_write_text(path: Path, text: str) -> Path:
    """Replace *path* with *text* as UTF-8 with ``\n`` line endings, atomically."""
    return core_text(path, text)


def sorted_posix(paths: Iterable[Path]) -> list[Path]:
    """Order paths by their posix text, case-sensitively, identically on every OS."""
    return sorted(paths, key=lambda item: item.as_posix())


class LockHeld(OSError):
    """Another writer holds the lock."""


@contextlib.contextmanager
def exclusive_lock(path: Path) -> Iterator[None]:
    """Hold an OS-level exclusive lock on *path* for the block, or raise ``LockHeld``.

    The lock belongs to the open file, not to the file's existence: a crashed or killed
    writer releases it at once on every platform, so there is no stale-lock timeout to wait
    out and no takeover race. The file is disposable state, removed on release.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0)
    for _attempt in range(3):
        descriptor = os.open(target, flags, 0o644)
        try:
            lock_descriptor(descriptor)
        except OSError:
            os.close(descriptor)
            raise LockHeld(f"{target.name} is held by another writer") from None
        try:
            same = os.path.samestat(os.fstat(descriptor), os.stat(target))
        except OSError:
            same = False
        if same:
            break
        # The previous holder unlinked the file between our open and our lock: retry.
        unlock_descriptor(descriptor)
        os.close(descriptor)
    else:
        raise LockHeld(f"{target.name} could not be taken")
    try:
        os.ftruncate(descriptor, 0)
        os.write(descriptor, str(os.getpid()).encode("ascii"))
        yield
    finally:
        # The file goes while the lock is still held: a writer that opened it before sees that
        # its file is gone and starts again. Removing it after the release let that writer
        # lock the doomed file while a third one locked a new file: two holders at once.
        # Windows cannot remove an open file, and there nobody else can have it open and
        # still remove it, so it goes after the close.
        if os.name != "nt":
            with contextlib.suppress(OSError):
                target.unlink()
        unlock_descriptor(descriptor)
        os.close(descriptor)
        if os.name == "nt":
            with contextlib.suppress(OSError):
                target.unlink()


#: How long a record writer waits for the one before it.
WRITER_WAIT_SECONDS: Final[float] = 30.0
_WRITER_POLL_SECONDS: Final[float] = 0.01
_held = threading.local()


@contextlib.contextmanager
def record_writer(root: Path, *, timeout: float = WRITER_WAIT_SECONDS) -> Iterator[None]:
    """Be the only writer of durable records below *root* (a disposable folder) for the block.

    The daemon answers several requests at once and a terminal may work beside it, while a
    record is read, judged and written back in separate steps. One lock serves every such
    record, so two of them can never wait for each other. A thread that already holds it goes
    straight on; another one waits, and raises ``LockHeld`` when *timeout* passes.
    """
    path = Path(root) / "locks" / "records.lock"
    mine: set[str] = _held.__dict__.setdefault("paths", set())
    key = os.path.abspath(path)
    if key in mine:
        yield
        return
    limit = time.monotonic() + timeout
    with contextlib.ExitStack() as stack:
        while True:
            try:
                stack.enter_context(exclusive_lock(path))
                break
            except LockHeld:
                if time.monotonic() >= limit:
                    raise
                time.sleep(_WRITER_POLL_SECONDS)
        mine.add(key)
        try:
            yield
        finally:
            mine.discard(key)
