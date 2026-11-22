"""Print the numbers VERIFICATION.md quotes, computed from the repository itself.

Run `uv run python tools/stats.py` (or `make stats`). Nothing here is typed by hand: the test
counts come from pytest's collection, the registry size from the contract file, and the live
vault inventory from the durable folders.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def count(folder: Path, pattern: str) -> int:
    return len(list(folder.glob(pattern))) if folder.is_dir() else 0


def collected_tests() -> int:
    run = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    total = 0
    for line in run.stdout.splitlines():
        match = re.fullmatch(r"(\S+\.py): (\d+)", line.strip())
        if match:
            total += int(match.group(2))
    return total


def main() -> int:
    registry = json.loads((ROOT / "contracts" / "reason_codes.json").read_text(encoding="utf-8"))
    codes = registry.get("codes", registry)
    tests = sorted((ROOT / "tests").glob("test_*.py"))
    functions = sum(
        len(re.findall(r"^\s*def test_", path.read_text(encoding="utf-8"), re.M)) for path in tests
    )
    data = ROOT / "data"
    stats = {
        "specs": count(ROOT / "specs", "0*.md"),
        "contract_files": count(ROOT / "contracts", "*.json")
        + count(ROOT / "contracts" / "schemas", "*.json"),
        "schemas": count(ROOT / "contracts" / "schemas", "*.json"),
        "reason_codes": len(codes),
        "modules": count(ROOT / "src" / "assay_wiki" / "modules", "*/kdx_module.toml"),
        "test_files": len(tests),
        "test_functions": functions,
        "tests_collected": collected_tests(),
        "live": {
            "raw_files": sum(1 for p in (ROOT / "raw").rglob("*") if p.is_file()),
            "sources": count(data / "sources", "*.json"),
            "cases": count(data / "review" / "cases", "*.json"),
            "decisions": count(data / "review" / "decisions", "*.json"),
            "transactions": count(data / "transactions", "*.json"),
            "receipts": count(data / "receipts", "*.json"),
            "attestations": count(data / "trust" / "attestations", "*.json"),
        },
    }
    print(json.dumps(stats, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
