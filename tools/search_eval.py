#!/usr/bin/env python3
"""Measure lexical search on golden question sets, with no model and no real vault.

It builds a throwaway vault from every golden set's corpus (each under wiki/<corpus name>/),
optionally adds deterministic filler notes so word rarity looks like a real vault, asks every
question with `kb find` and prints, per set: hit@1, hit@5, MRR, the share of questions that
found nothing at all, and the time per question.

    python tools/search_eval.py
    python tools/search_eval.py --filler 3000 --json
    python tools/search_eval.py --golden calibration/golden/sk-native.json

A set whose questions name no path holds questions the vault cannot answer: there only the
`empty` share counts (higher is better, a hit there is noise).

Used to check a change to lexical ranking: keep it only when no set gets worse.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import shutil
import sys
import tempfile
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Final

ROOT: Final[Path] = Path(__file__).resolve().parents[1]
GOLDEN: Final[Path] = ROOT / "calibration" / "golden"


def load_sets(paths: Sequence[Path]) -> list[dict[str, Any]]:
    """Every golden set, with its corpus resolved against the repository."""
    sets = []
    for path in paths:
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["name"] = path.stem
        payload["corpus_dir"] = ROOT / str(payload["corpus"])
        sets.append(payload)
    return sets


def filler(vault: Path, corpora: Sequence[Path], count: int, seed: int) -> None:
    """*count* notes of shuffled corpus words: noise with realistic word frequencies."""
    words: list[str] = []
    for corpus in corpora:
        for path in sorted(corpus.rglob("*.md")):
            words += re.findall(r"[^\W_]+", path.read_text(encoding="utf-8"))
    if not words or count <= 0:
        return
    rng = random.Random(seed)
    folder = vault / "wiki" / "filler"
    for number in range(count):
        target = folder / f"f{number // 500:02d}" / f"note-{number:05d}.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        title = " ".join(rng.choice(words) for _ in range(rng.randint(2, 5)))
        body = " ".join(rng.choice(words) for _ in range(rng.randint(40, 220)))
        target.write_text(f"# {title}\n\n{body}\n", encoding="utf-8", newline=chr(10))


def build_vault(root: Path, sets: Sequence[dict[str, Any]], count: int, seed: int) -> Path:
    vault = root / "vault"
    for folder in ("raw", "review", "wiki", "data", "var"):
        (vault / folder).mkdir(parents=True, exist_ok=True)
    corpora: dict[str, Path] = {}
    for item in sets:
        corpora[item["corpus_dir"].name] = item["corpus_dir"]
    for name, corpus in corpora.items():
        shutil.copytree(corpus, vault / "wiki" / name)
    filler(vault, list(corpora.values()), count, seed)
    return vault


def boot(vault: Path) -> Any:
    from korodexios_core import Chassis, ChassisOptions

    instance = Chassis.create(
        ChassisOptions(
            home=ROOT,
            instance_lock=False,
            install_signals=False,
            cli_overrides={
                "core.ipc.enabled": False,
                "core.log.file_enabled": False,
                "core.log.level": "CRITICAL",
                "modules.vault.root": str(vault),
                "modules.retrieval.embedder_command": "",
                "modules.retrieval.reranker_command": "",
            },
        )
    )
    instance.ensure_initialized()
    return instance


def measure(module: Any, item: dict[str, Any], top: int) -> dict[str, Any]:
    prefix = "wiki/" + item["corpus_dir"].name + "/"
    rows = []
    for question in item["questions"]:
        tick = time.monotonic()
        found = module.find(question["q"], limit=max(top, 10), notebook="off")
        seconds = time.monotonic() - tick
        paths = [row["path"] for row in found.data.get("results", [])]
        wanted = prefix + question["path"] if question["path"] else ""
        rank = paths.index(wanted) + 1 if wanted in paths else 0
        rows.append(
            {
                "id": question["id"],
                "q": question["q"],
                "rank": rank,
                "found": len(paths),
                "seconds": seconds,
            }
        )
    if all(not question["path"] for question in item["questions"]):
        # A set of questions the vault has no answer to: the less it returns, the better.
        total = len(rows) or 1
        return {
            "set": item["name"],
            "questions": len(rows),
            "hit1": 0.0,
            "hit5": 0.0,
            "mrr": 0.0,
            "empty": sum(1 for row in rows if row["found"] == 0) / total,
            "ms_per_question": 1000 * sum(row["seconds"] for row in rows) / total,
            "rows": rows,
        }
    total = len(rows) or 1
    return {
        "set": item["name"],
        "questions": len(rows),
        "hit1": sum(1 for row in rows if row["rank"] == 1) / total,
        "hit5": sum(1 for row in rows if 0 < row["rank"] <= 5) / total,
        "mrr": sum(1 / row["rank"] for row in rows if row["rank"]) / total,
        "empty": sum(1 for row in rows if row["found"] == 0) / total,
        "ms_per_question": 1000 * sum(row["seconds"] for row in rows) / total,
        "rows": rows,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--golden", action="append", type=Path, default=[])
    parser.add_argument("--filler", type=int, default=2000, help="noise notes to add")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--top", type=int, default=5)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--misses", action="store_true", help="list the questions not in top 5")
    args = parser.parse_args(argv)
    golden = args.golden or sorted(GOLDEN.glob("*.json"))
    sets = load_sets(golden)
    sys.path.insert(0, str(ROOT / "src"))
    from assay_wiki.domain.services import module_instance

    with tempfile.TemporaryDirectory(prefix="assay-search-eval-") as temp:
        vault = build_vault(Path(temp), sets, args.filler, args.seed)
        instance = boot(vault)
        try:
            module = module_instance(instance.context, "retrieval")
            module.find("warm up the index", notebook="off")
            results = [measure(module, item, args.top) for item in sets]
        finally:
            instance.shutdown()
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
        return 0
    print(f"{'set':<12} {'n':>3} {'hit@1':>6} {'hit@5':>6} {'MRR':>6} {'empty':>6} {'ms/q':>7}")
    for result in results:
        print(
            f"{result['set']:<12} {result['questions']:>3} {result['hit1']:>6.2f} "
            f"{result['hit5']:>6.2f} {result['mrr']:>6.3f} {result['empty']:>6.2f} "
            f"{result['ms_per_question']:>7.1f}"
        )
        if args.misses:
            for row in result["rows"]:
                if not 0 < row["rank"] <= 5 and (row["found"] or result["hit5"]):
                    print(f"    miss rank={row['rank']} found={row['found']}  {row['q']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
