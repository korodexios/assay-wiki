"""The layer contract: capture → review → knowledge, and the roles the state folders play.

The three fixed layer roots are the contract every surface shares. Their names are
configuration; their identity and their one-way flow are not. Moving or merging one
is a repair decision for a human, never an automatic action.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from ..errors import LayoutViolation

LAYER_RAW: Final[str] = "raw"
LAYER_REVIEW: Final[str] = "review"
LAYER_WIKI: Final[str] = "wiki"
LAYERS: Final[tuple[str, ...]] = (LAYER_RAW, LAYER_REVIEW, LAYER_WIKI)

LAYER_PURPOSE: Final[dict[str, str]] = {
    LAYER_RAW: "captured material: input, never knowledge",
    LAYER_REVIEW: "the human decisions that authorize compiled knowledge",
    LAYER_WIKI: "compiled knowledge: never re-enters as input without review",
}

ROLE_VAULT: Final[str] = "vault_root"
ROLE_LAYER: Final[str] = "layer"
ROLE_DURABLE: Final[str] = "durable"
ROLE_DISPOSABLE: Final[str] = "disposable"
ROLE_CONTRACT: Final[str] = "contract"
ROLE_INFRASTRUCTURE: Final[str] = "infrastructure"
ROLE_OUTSIDE: Final[str] = "outside"
ROLE_UNCLASSIFIED: Final[str] = "unclassified"

INFRASTRUCTURE_FOLDERS: Final[tuple[str, ...]] = (
    "src",
    "tests",
    "specs",
    "contracts",
    "docs",
    "tools",
)

EMITTED_CODES: Final[tuple[str, ...]] = (
    "VAULT_OK",
    "VAULT_INITIALIZED",
    "LAYER_ROOT_MISSING",
    "LAYER_ROOT_IS_FILE",
    "LAYER_NESTED",
    "LAYER_NAME_INVALID",
    "LAYER_UNKNOWN",
    "CREATION_ROOT_OUTSIDE_WIKI",
    "ROLE_DIRS_COLLIDE",
    "PATH_OUTSIDE_VAULT",
    "PATH_UNCLASSIFIED",
)


@dataclass(frozen=True, slots=True)
class LayerFinding:
    """One layout problem: a reason code and the paths it names. Messages come from the registry."""

    code: str
    paths: tuple[str, ...] = ()


RESERVED_NAMES: frozenset[str] = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{n}" for n in range(1, 10)),
        *(f"LPT{n}" for n in range(1, 10)),
    }
)


def normalize_layer_name(value: str) -> str:
    """Return a clean vault-relative folder path, or an empty string when unusable."""
    text = str(value).strip().replace("\\", "/")
    if not text or text.startswith("/") or text.startswith("~"):
        return ""
    parts = [part for part in text.split("/") if part]
    if not parts or any(part in ("..", ".") for part in parts):
        return ""
    if any(":" in part or part.split(".", 1)[0].upper() in RESERVED_NAMES for part in parts):
        return ""
    return "/".join(parts)


@dataclass(frozen=True, slots=True)
class PathClass:
    """What a path is: which layer it belongs to, which role it plays, and why."""

    target: Path
    inside_vault: bool
    layer: str | None
    role: str
    code: str

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-friendly view of the classification."""
        return {
            "path": str(self.target),
            "inside_vault": self.inside_vault,
            "layer": self.layer,
            "role": self.role,
            "code": self.code,
        }


@dataclass(frozen=True, slots=True)
class VaultLayout:
    """The vault: one plain folder holding the three fixed layers plus operational state."""

    root: Path
    layer_folders: Mapping[str, str]
    creation_roots: Sequence[str]
    durable_dir: str
    disposable_dir: str
    contract_dir: str

    def layer_folder(self, layer: str) -> str:
        """Return the configured folder for *layer*; an unknown layer is a contract error."""
        folder = self.layer_folders.get(layer)
        if folder is None:
            raise LayoutViolation(
                f"layer {layer!r} is not one of {', '.join(LAYERS)}",
                hint="Name raw, review, or wiki.",
            )
        return folder

    def layer_path(self, layer: str) -> Path:
        """Return the absolute path of one fixed layer root."""
        return self.root / self.layer_folder(layer)

    def relative(self, target: Path) -> str:
        """Return *target* as a vault-relative path, or an empty string when it is outside."""
        resolved = Path(target)
        if not resolved.is_absolute():
            resolved = self.root / resolved
        try:
            rel = resolved.resolve().relative_to(self.root)
        except ValueError:
            return ""
        return rel.as_posix()

    def classify(self, target: Path) -> PathClass:
        """Say what a path is. Unclassified material is never written by the system."""
        rel = self.relative(Path(target))
        if not rel:
            return PathClass(Path(target), False, None, ROLE_OUTSIDE, "PATH_OUTSIDE_VAULT")
        if rel == ".":
            return PathClass(Path(target), True, None, ROLE_VAULT, "")
        for layer in LAYERS:
            folder = self.layer_folder(layer)
            if rel == folder or rel.startswith(folder + "/"):
                return PathClass(Path(target), True, layer, ROLE_LAYER, "")
        for role, folder in (
            (ROLE_DURABLE, self.durable_dir),
            (ROLE_DISPOSABLE, self.disposable_dir),
            (ROLE_CONTRACT, self.contract_dir),
        ):
            if folder and (rel == folder or rel.startswith(folder + "/")):
                return PathClass(Path(target), True, None, role, "")
        if rel.split("/")[0] in INFRASTRUCTURE_FOLDERS:
            return PathClass(Path(target), True, None, ROLE_INFRASTRUCTURE, "")
        return PathClass(Path(target), True, None, ROLE_UNCLASSIFIED, "PATH_UNCLASSIFIED")

    def missing_layers(self) -> tuple[str, ...]:
        """Return the fixed layers whose root folder does not exist yet."""
        return tuple(layer for layer in LAYERS if not self.layer_path(layer).is_dir())

    def ensure_layers(self) -> tuple[str, ...]:
        """Create missing fixed layer roots; returns the layers it created. Never moves one."""
        created: list[str] = []
        for layer in self.missing_layers():
            path = self.layer_path(layer)
            path.mkdir(parents=True, exist_ok=True)
            created.append(layer)
        return tuple(created)

    def findings(self) -> tuple[LayerFinding, ...]:
        """Return every way this layout breaks the layer contract."""
        findings: list[LayerFinding] = []
        folders: dict[str, str] = {}
        for layer in LAYERS:
            configured = str(self.layer_folders.get(layer, ""))
            folder = normalize_layer_name(configured)
            if not folder:
                findings.append(
                    LayerFinding("LAYER_NAME_INVALID", (f"modules.vault.layer_{layer}",))
                )
                continue
            folders[layer] = folder
            if self.layer_path(layer).exists() and not self.layer_path(layer).is_dir():
                findings.append(LayerFinding("LAYER_ROOT_IS_FILE", (folder,)))
        for first in sorted(folders):
            for second in sorted(folders):
                if first == second:
                    continue
                if folders[second] == folders[first] or folders[second].startswith(
                    folders[first] + "/"
                ):
                    findings.append(LayerFinding("LAYER_NESTED", (folders[first], folders[second])))
        wiki = folders.get(LAYER_WIKI, "")
        for root in self.creation_roots:
            folder = normalize_layer_name(root)
            if not folder or not (folder == wiki or folder.startswith(wiki + "/")):
                findings.append(LayerFinding("CREATION_ROOT_OUTSIDE_WIKI", (str(root),)))
        durable = normalize_layer_name(self.durable_dir)
        disposable = normalize_layer_name(self.disposable_dir)
        contract = normalize_layer_name(self.contract_dir)
        for label, value in (
            ("durable_dir", durable),
            ("disposable_dir", disposable),
            ("contract_dir", contract),
        ):
            if not value:
                findings.append(LayerFinding("LAYER_NAME_INVALID", (f"modules.vault.{label}",)))
                continue
            for folder in folders.values():
                if (
                    value == folder
                    or value.startswith(folder + "/")
                    or folder.startswith(value + "/")
                ):
                    findings.append(LayerFinding("ROLE_DIRS_COLLIDE", (value, folder)))
        if (
            durable
            and disposable
            and (
                durable == disposable
                or durable.startswith(disposable + "/")
                or disposable.startswith(durable + "/")
            )
        ):
            findings.append(LayerFinding("ROLE_DIRS_COLLIDE", (durable, disposable)))
        return tuple(findings)

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-friendly view of the layout."""
        return {
            "root": str(self.root),
            "layers": {layer: self.layer_folders.get(layer, "") for layer in LAYERS},
            "purposes": {layer: LAYER_PURPOSE[layer] for layer in LAYERS},
            "creation_roots": list(self.creation_roots),
            "durable_dir": self.durable_dir,
            "disposable_dir": self.disposable_dir,
            "contract_dir": self.contract_dir,
            "missing_layers": list(self.missing_layers()),
        }
