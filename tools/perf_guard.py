#!/usr/bin/env python3
"""Check that kb find and kb context in one process (as the daemon runs them) did not get slower.

Milliseconds depend on the machine, so the tool measures a ratio: the median time of a search
divided by the time of a fixed reference job on the same machine in the same run (folding and
splitting into words every note text of the vault, held in memory, plain Python). The ratios are
compared with the ones saved in tools/perf_baseline.json; a ratio more than --tolerance times
the saved one fails (exit code 1).

    python tools/perf_guard.py              # measure and compare (about a minute, 4 000 notes)
    python tools/perf_guard.py --save       # measure and keep the result as the new baseline
    python tools/perf_guard.py --notes 1000 --json

The vault is a throwaway one: the golden corpora plus filler notes of whole sentences (see
tools/search_eval.py), so the numbers are the same for everyone with the same seed.
"""

from __future__ import annotations

import argparse
import importlib
import json
import re
import statistics
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path
from typing import Any, Final

ROOT: Final[Path] = Path(__file__).resolve().parents[1]
BASELINE: Final[Path] = ROOT / "tools" / "perf_baseline.json"
QUESTIONS: Final[tuple[str, ...]] = (
    "Ako obnovím jeden súbor zo zálohy restic?",
    "Kde sa nachádza repozitár projektu assay-wiki na serveri?",
    "How do I replace a failed disk in the pool?",
    "proxmox disk",
    "restic",
    "What should I check when a browser shows a certificate warning?",
    "Aký rozsah adries dostávajú hostia z DHCP?",
    "Which Grafana dashboard shows the weather station?",
    "tablet v kuchyni",
    "How long does a cold start of the embedding model take?",
)
_WORD: Final[re.Pattern[str]] = re.compile(r"[^\W_]+")


def _median_seconds(action: Callable[[], Any], rounds: int) -> float:
    times = []
    for _ in range(rounds):
        tick = time.perf_counter()
        action()
        times.append(time.perf_counter() - tick)
    return statistics.median(times)


def reference_job(texts: Sequence[str]) -> int:
    """Fixed work that does not depend on the code under test: fold and split every text."""
    total = 0
    for text in texts:
        total += len(_WORD.findall(text.casefold()))
    return total


def measure(notes: int, seed: int, rounds: int) -> dict[str, Any]:
    sys.path.insert(0, str(ROOT / "tools"))
    sys.path.insert(0, str(ROOT / "src"))
    from assay_wiki.domain.services import module_instance

    search_eval: Any = importlib.import_module("search_eval")

    sets = search_eval.load_sets(sorted(search_eval.GOLDEN.glob("*.json")))
    with tempfile.TemporaryDirectory(prefix="assay-perf-guard-") as temp:
        vault = search_eval.build_vault(Path(temp), sets, notes, seed)
        texts = [path.read_text(encoding="utf-8") for path in sorted(vault.rglob("*.md"))]
        instance = search_eval.boot(vault)
        try:
            module = module_instance(instance.context, "retrieval")
            module.find("warm up the index", notebook="off")
            module.context_pack("warm up the index")
            reference = _median_seconds(lambda: reference_job(texts), rounds)
            find = statistics.median(
                _median_seconds(partial(module.find, q, notebook="off"), rounds) for q in QUESTIONS
            )
            context = statistics.median(
                _median_seconds(partial(module.context_pack, q), rounds) for q in QUESTIONS
            )
        finally:
            instance.shutdown()
    return {
        "notes": len(texts),
        "seed": seed,
        "reference_ms": round(1000 * reference, 2),
        "find_ms": round(1000 * find, 2),
        "context_ms": round(1000 * context, 2),
        "find_ratio": round(find / reference, 4),
        "context_ratio": round(context / reference, 4),
    }


def verdict(result: dict[str, Any], baseline: dict[str, Any], tolerance: float) -> list[str]:
    """The ratios that grew past the tolerance, as lines; empty when all is well."""
    problems = []
    for key in ("find_ratio", "context_ratio"):
        allowed = float(baseline[key]) * tolerance
        if float(result[key]) > allowed:
            problems.append(
                f"{key} {result[key]:.4f} is above {allowed:.4f} "
                f"(baseline {baseline[key]:.4f} x {tolerance})"
            )
    return problems


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--notes", type=int, default=4000, help="filler notes in the vault")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--rounds", type=int, default=5, help="runs per question (median)")
    parser.add_argument("--tolerance", type=float, default=1.3)
    parser.add_argument("--save", action="store_true", help="keep this run as the baseline")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    result = measure(args.notes, args.seed, args.rounds)
    if args.save:
        BASELINE.write_text(json.dumps(result, indent=2) + chr(10), encoding="utf-8")
    baseline = json.loads(BASELINE.read_text(encoding="utf-8")) if BASELINE.is_file() else None
    if baseline is not None and baseline.get("notes") != result["notes"]:
        print(f"baseline is for {baseline.get('notes')} notes, not {result['notes']}: not compared")
        baseline = None
    problems = verdict(result, baseline, args.tolerance) if baseline else []
    if args.json:
        print(json.dumps({"result": result, "baseline": baseline, "problems": problems}, indent=2))
    else:
        print(
            f"{result['notes']} notes: reference {result['reference_ms']} ms, "
            f"find {result['find_ms']} ms (ratio {result['find_ratio']}), "
            f"context {result['context_ms']} ms (ratio {result['context_ratio']})"
        )
        if baseline is None and not BASELINE.is_file():
            print("no baseline yet: run with --save")
        for line in problems:
            print("SLOWER: " + line)
        if baseline and not problems:
            print(f"ok: within {args.tolerance}x of the baseline")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
