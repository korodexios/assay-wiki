"""knowledge layout: the user's hierarchy, and the rules one reviewed move must pass.

Inside the fixed knowledge root the topic folders belong to the user. This module owns the
shape rules a move must satisfy and the report of where the notes actually are; it never moves
or writes a note itself.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from assay_wiki.domain.fsio import sorted_posix
from assay_wiki.domain.layout import RESERVED_NAMES, VaultLayout

EMITTED_CODES: tuple[str, ...] = (
    "LAYOUT_NOTES_REPORTED",
    "LAYOUT_NOTES_EMPTY",
    "LAYOUT_PLACEMENT_OUTSIDE_ROOT",
    "LAYOUT_MOVE_QUEUED",
    "LAYOUT_MOVE_UNCHANGED",
    "LAYOUT_MOVE_SOURCE_ABSENT",
    "LAYOUT_MOVE_TARGET_EXISTS",
    "LAYOUT_MOVE_OUTSIDE_LAYER",
    "LAYOUT_MOVE_RESERVED_PATH",
    "LAYOUT_PATH_UNSAFE",
    "LAYOUT_MOVE_NOT_REVIEWED",
    "LAYOUT_MOVE_IDENTITY_KEPT",
)

CODE_OUTSIDE_LAYER: str = "LAYOUT_MOVE_OUTSIDE_LAYER"
CODE_RESERVED: str = "LAYOUT_MOVE_RESERVED_PATH"
CODE_UNSAFE: str = "LAYOUT_PATH_UNSAFE"
CODE_SOURCE_ABSENT: str = "LAYOUT_MOVE_SOURCE_ABSENT"
CODE_TARGET_EXISTS: str = "LAYOUT_MOVE_TARGET_EXISTS"
CODE_UNCHANGED: str = "LAYOUT_MOVE_UNCHANGED"
CODE_PLACEMENT: str = "LAYOUT_PLACEMENT_OUTSIDE_ROOT"

DEFAULT_RULES: dict[str, Any] = {
    "note_glob": "*.md",
    "layer": "wiki",
    "path_pattern": "^[A-Za-z0-9][A-Za-z0-9 ._/-]{0,199}$",
    "max_depth": 6,
    "max_path_chars": 200,
    "reserved": ["wiki/.projections"],
    "move_requires_review": True,
    "max_operations_per_move": 1,
}


def knowledge_rules(contract: Mapping[str, Any]) -> dict[str, Any]:
    """Return the pinned knowledge-layout rules, filled from the frozen defaults."""
    declared = contract.get("knowledge") or {}
    rules = dict(DEFAULT_RULES)
    for key, value in declared.items():
        rules[key] = value
    return rules


def _pattern(rules: Mapping[str, Any]) -> re.Pattern[str]:
    """Compile the pinned path pattern."""
    return re.compile(str(rules.get("path_pattern", DEFAULT_RULES["path_pattern"])))


def path_is_safe(path: str, rules: Mapping[str, Any]) -> bool:
    """Say whether one vault-relative path answers the pinned shape, depth, and length."""
    if not path or len(path) > int(rules.get("max_path_chars", 200)):
        return False
    parts = path.split("/")
    if path.startswith("/") or path.endswith("/") or ".." in parts:
        return False
    if any(not part or part in (".", "..") or part.endswith((" ", ".")) for part in parts):
        return False
    if not path.lower().endswith(".md") or ".." in path:
        return False
    if any(part.split(".", 1)[0].upper() in RESERVED_NAMES for part in parts):
        return False
    if len(path.split("/")) > int(rules.get("max_depth", 6)):
        return False
    return bool(_pattern(rules).match(path))


def inside_layer(path: str, layer: str) -> bool:
    """Say whether a path sits inside one fixed layer root."""
    return path == layer or path.startswith(layer.rstrip("/") + "/")


def is_reserved(path: str, rules: Mapping[str, Any]) -> bool:
    """Say whether a path is under a folder reserved for derived views."""
    for folder in rules.get("reserved", ()):
        if path == str(folder) or path.startswith(str(folder).rstrip("/") + "/"):
            return True
    return False


def under_root(path: str, roots: Sequence[str]) -> bool:
    """Say whether a path sits under one of the configured creation roots."""
    return any(path == str(root) or path.startswith(str(root).rstrip("/") + "/") for root in roots)


def _hidden(path: Path, folder: Path) -> bool:
    """Whether any part of the path is editor furniture, including a tombstone folder."""
    return any(part.startswith(".") for part in path.relative_to(folder).parts)


def note_entries(layout: VaultLayout, rules: Mapping[str, Any]) -> tuple[dict[str, Any], ...]:
    """Return every knowledge note: its path, its content hash, and where it sits."""
    folder = layout.layer_path(str(rules.get("layer", "wiki")))
    if not folder.is_dir():
        return ()
    entries: list[dict[str, Any]] = []
    for path in sorted_posix(folder.rglob(str(rules.get("note_glob", "*.md")))):
        if not path.is_file() or _hidden(path, folder):
            continue
        try:
            data = path.read_bytes()
        except OSError:
            continue
        relative = layout.relative(path)
        entries.append(
            {
                "path": relative,
                "hash": hashlib.sha256(data).hexdigest(),
                "at_creation_root": under_root(relative, layout.creation_roots),
            }
        )
    return tuple(entries)


def topic_folders(entries: Sequence[Mapping[str, Any]], layer: str) -> tuple[str, ...]:
    """Return the topic folders the user made, below the fixed layer root."""
    folders: set[str] = set()
    for item in entries:
        path = str(item.get("path", ""))
        parent = path.rsplit("/", 1)[0] if "/" in path else ""
        while parent and parent != layer:
            folders.add(parent)
            parent = parent.rsplit("/", 1)[0] if "/" in parent else ""
    return tuple(sorted(folders))


def tree_fingerprint(entries: Sequence[Mapping[str, Any]]) -> str:
    """Return a clock-free fingerprint of where the knowledge notes are."""
    rows = [(str(item.get("path", "")), str(item.get("hash", ""))) for item in entries]
    return hashlib.sha256(json.dumps(sorted(rows), sort_keys=True).encode("utf-8")).hexdigest()


def move_problem(
    source: str,
    target: str,
    layout: VaultLayout,
    rules: Mapping[str, Any],
    entries: Sequence[Mapping[str, Any]],
    *,
    allow_hidden: bool = False,
) -> tuple[str, str]:
    """Return the first rule a requested move breaks, and the path it broke it on.

    A person's move may not enter a hidden folder; retirement moves into its own tombstone
    folder and says so with ``allow_hidden``.
    """
    layer = str(rules.get("layer", "wiki"))
    if source == target:
        return CODE_UNCHANGED, source
    for path in (source, target):
        if not path_is_safe(path, rules):
            return CODE_UNSAFE, path
        if not inside_layer(path, layer):
            return CODE_OUTSIDE_LAYER, path
        if is_reserved(path, rules):
            return CODE_RESERVED, path
        if not allow_hidden and any(part.startswith(".") for part in path.split("/")):
            return CODE_UNSAFE, path
    known = {str(item.get("path", "")): str(item.get("hash", "")) for item in entries}
    if source not in known:
        return CODE_SOURCE_ABSENT, source
    if target in known:
        return CODE_TARGET_EXISTS, target
    return "", ""
