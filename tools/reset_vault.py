"""Reset a vault to its empty, freshly initialised shape.

Removes everything the system produced or captured (``raw/``, ``review/``, ``wiki/``,
durable records under ``data/``, and disposable ``var/``) and keeps the layer roots,
their ``.gitkeep`` markers and ``data/state.json``. Intended for dummy or demo data only:
the ledger and receipts are durable evidence, so nothing is deleted without ``--yes``.

    python tools/reset_vault.py            # dry run: lists what would be removed
    python tools/reset_vault.py --yes      # actually remove it
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LAYER_ROOTS = ("raw", "review", "wiki")
KEPT = {".gitkeep", "state.json"}


def victims(vault: Path) -> list[Path]:
    """Top-level entries to remove: contents of each layer root, data/ and var/."""
    found: list[Path] = []
    for name in (*LAYER_ROOTS, "data", "var"):
        folder = vault / name
        if folder.is_dir():
            found.extend(sorted(p for p in folder.iterdir() if p.name not in KEPT))
    return found


def remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else "")
    parser.add_argument("--vault", type=Path, default=ROOT, help="vault root (default: the repo)")
    parser.add_argument("--yes", action="store_true", help="delete instead of listing")
    args = parser.parse_args(argv)
    vault = args.vault.resolve()
    if not (vault / "kdx.yml").is_file():
        print(f"{vault} is not a vault (no kdx.yml)", file=sys.stderr)
        return 2
    targets = victims(vault)
    for target in targets:
        print(("remove " if args.yes else "would remove ") + str(target.relative_to(vault)))
        if args.yes:
            remove(target)
    print(f"{len(targets)} entries {'removed' if args.yes else 'would be removed'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
