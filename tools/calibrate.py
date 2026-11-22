#!/usr/bin/env python3
"""Measure which retrieval settings work best on a golden set (spec 0044, stage 3).

It builds a throwaway vault from a corpus, asks every golden question under a set of settings (one
variable at a time against a baseline), and prints recall@1, recall@5, MRR and the time per query
for
each, plus the cheapest setting that is within one point of the best MRR. Nothing in the real
vault or in `kdx.local.yml` is touched; the recommendation is printed as a snippet to use.

The two models are used strictly one after the other: every embedder call for every setting is made
first, then the reranker is called for all of them, so a server that holds one model at a time swaps
twice in the whole run and not twice per question.

    python tools/calibrate.py --language en
    python tools/calibrate.py --language sk --json
    python tools/calibrate.py --corpus MY_NOTES_DIR --golden my_questions.json

The models are named by `--embedder-model` / `--reranker-model` (or `ASSAY_EMBED_MODEL`,
`ASSAY_RERANK_MODEL`); their endpoints by `ASSAY_EMBED_URL` and `ASSAY_RERANK_URL` as for
`tools/embed.py` and `tools/rerank.py`.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import shutil
import sys
import tempfile
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

ROOT: Final[Path] = Path(__file__).resolve().parents[1]
DEFAULT_CORPUS: Final[Path] = ROOT / "calibration" / "corpus"
GOLDEN_DIR: Final[Path] = ROOT / "calibration" / "golden"
INSTRUCT: Final[str] = (
    "Instruct: Given a question, retrieve the note that answers it" + chr(10) + "Query: "
)


@dataclass(slots=True)
class Setting:
    """One combination of settings to measure."""

    name: str
    embedder: bool = True
    rerank: bool = False
    dim: int = 0
    pieces: int = 1
    piece_chars: int = 0
    prefix: str = ""
    runs: list[dict[str, Any]] = field(default_factory=list)

    def cost(self) -> tuple[int, int, int, int]:
        """Cheaper sorts first: no reranker, no embedder, fewer pieces, shorter vectors."""
        return (int(self.rerank), int(self.embedder), self.pieces, self.dim or 10**9)

    def config(self) -> dict[str, Any]:
        return {
            "embedder_dim_use": self.dim,
            "embedder_pieces": self.pieces,
            "embedder_piece_chars": self.piece_chars,
            "embedder_query_prefix": self.prefix,
        }


def settings_for(matrix: str) -> list[Setting]:
    base = [
        Setting("lexical only", embedder=False),
        Setting("hybrid"),
        Setting("hybrid + rerank", rerank=True),
    ]
    if matrix == "quick":
        return base
    return [
        *base,
        Setting("hybrid, vectors cut to 1024", dim=1024),
        Setting("hybrid, vectors cut to 512", dim=512),
        Setting("hybrid, 2 pieces of 1000", pieces=2, piece_chars=1000),
        Setting("hybrid, 4 pieces of 600", pieces=4, piece_chars=600),
        Setting("hybrid, 8 pieces of 1500", pieces=8, piece_chars=1500),
        Setting("hybrid, query instruction", prefix=INSTRUCT),
        Setting("hybrid + rerank, 4 pieces of 600", rerank=True, pieces=4, piece_chars=600),
    ]


def rank_of(paths: Sequence[str], wanted: str) -> int:
    """1-based rank of the wanted note, 0 when it is not in the list."""
    for number, path in enumerate(paths, start=1):
        if path == wanted:
            return number
    return 0


def metrics(ranks: Sequence[int], seconds: Sequence[float]) -> dict[str, float]:
    total = max(len(ranks), 1)
    return {
        "recall@1": round(sum(1 for r in ranks if r == 1) / total, 3),
        "recall@5": round(sum(1 for r in ranks if 1 <= r <= 5) / total, 3),
        "mrr": round(sum(1 / r for r in ranks if r) / total, 3),
        "seconds_per_query": round(sum(seconds) / max(len(seconds), 1), 2),
    }


def recommend(rows: Sequence[tuple[Setting, dict[str, float]]]) -> Setting | None:
    """The cheapest setting whose MRR is within one point (0.01) of the best"""
    if not rows:
        return None
    best = max(m["mrr"] for _s, m in rows)
    near = [s for s, m in rows if m["mrr"] >= best - 0.01]
    return min(near, key=lambda s: s.cost())


def snippet(setting: Setting, embedder_model: str, reranker_model: str) -> str:
    lines = ["modules:", "  retrieval:"]
    if setting.embedder:
        lines += [
            '    embedder_command: "python tools/embed.py"',
            f'    embedder_model: "{embedder_model}"',
            f"    embedder_dim_use: {setting.dim}",
            f"    embedder_pieces: {setting.pieces}",
            f"    embedder_piece_chars: {setting.piece_chars}",
        ]
        if setting.prefix:
            lines.append(f"    embedder_query_prefix: {json.dumps(setting.prefix)}")
    if setting.rerank:
        lines += [
            '    reranker_command: "python tools/rerank.py"',
            f'    reranker_model: "{reranker_model}"',
        ]
    if len(lines) == 2:
        lines.append('    embedder_command: ""   # lexical search was as good as any model')
    return chr(10).join(lines)


def degrade(text: str, level: str, seed: int) -> str:
    """Make a note worse in a repeatable way: a test of how much a model forgives bad data.

    `light` lowercases, strips markdown marks and swaps about one letter in a hundred.
    `heavy` also drops words, breaks lines in mid sentence and mixes in web page leftovers.
    """
    if level == "none":
        return text
    rng = random.Random(seed)
    text = re.sub(r"[#*`|>_]", " ", text.lower())
    rate = 0.01 if level == "light" else 0.05
    letters = list(text)
    for number in range(1, len(letters) - 1):
        if letters[number].isalpha() and rng.random() < rate:
            letters[number], letters[number + 1] = letters[number + 1], letters[number]
    text = "".join(letters)
    if level != "heavy":
        return text
    junk = [
        "Home | About | Contact",
        "Cookie settings  Accept all",
        "Share on  Print  Email",
        "Page 1 of 3",
    ]
    out: list[str] = []
    for number, line in enumerate(text.splitlines()):
        words = [w for w in line.split() if rng.random() > 0.10]
        if len(words) > 8 and rng.random() < 0.3:
            half = len(words) // 2
            out += [" ".join(words[:half]), " ".join(words[half:])]
        else:
            out.append(" ".join(words))
        if number % 10 == 9:
            out.append(rng.choice(junk))
    return chr(10).join(out)


def self_questions(corpus: Path, count: int, seed: int) -> list[dict[str, str]]:
    """Questions made from the notes themselves: a sentence from the middle of the body, trimmed.

    Weak (the words are in the note) but free: it needs no human, so it works on any corpus.
    """
    rng = random.Random(seed)
    files = sorted(corpus.rglob("*.md"))
    rng.shuffle(files)
    questions: list[dict[str, str]] = []
    for path in files:
        body = path.read_text(encoding="utf-8", errors="replace")
        body = re.sub(r"^---.*?---", "", body, count=1, flags=re.S)
        sentences = [
            x.strip()
            for x in re.split(r"(?<=[.!?])\s+", re.sub(r"[#*`|>]", " ", body))
            if 60 <= len(x.strip()) <= 200 and "http" not in x
        ]
        if not sentences:
            continue
        words = rng.choice(sentences).split()
        questions.append(
            {
                "id": f"self-{len(questions) + 1:03d}",
                "q": " ".join(words[1:-1]),
                "path": path.relative_to(corpus).as_posix(),
                "kind": "sentence",
            }
        )
        if len(questions) >= count:
            break
    return questions


def build_vault(corpus: Path, root: Path, level: str = "none") -> Path:
    vault = root / "vault"
    for folder in ("raw", "review", "wiki", "data", "var"):
        (vault / folder).mkdir(parents=True, exist_ok=True)
    shutil.copytree(corpus, vault / "wiki" / "calibration")
    if level != "none":
        for number, path in enumerate(sorted((vault / "wiki" / "calibration").rglob("*.md"))):
            path.write_text(
                degrade(path.read_text(encoding="utf-8"), level, number), encoding="utf-8"
            )
    return vault


def boot(vault: Path, setting: Setting, args: argparse.Namespace) -> Any:
    from korodexios_core import Chassis, ChassisOptions

    overrides: dict[str, Any] = {
        "core.ipc.enabled": False,
        "core.log.file_enabled": False,
        "core.log.level": "CRITICAL",
        "modules.vault.root": str(vault),
        "modules.retrieval.embedder_command": "",
        "modules.retrieval.reranker_command": "",
    }
    if setting.embedder:
        overrides["modules.retrieval.embedder_command"] = (
            f'"{sys.executable}" "{ROOT / "tools" / "embed.py"}"'
        )
        overrides["modules.retrieval.embedder_model"] = args.embedder_model
        for key, value in setting.config().items():
            overrides[f"modules.retrieval.{key}"] = value
    if setting.rerank:
        overrides["modules.retrieval.reranker_command"] = (
            f'"{sys.executable}" "{ROOT / "tools" / "rerank.py"}"'
        )
        overrides["modules.retrieval.reranker_model"] = args.reranker_model
    instance = Chassis.create(
        ChassisOptions(
            home=ROOT, instance_lock=False, install_signals=False, cli_overrides=overrides
        )
    )
    instance.ensure_initialized()
    return instance


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--language", default="en", help="en (default) or sk: which golden set")
    parser.add_argument("--golden", default="", help="a golden file (JSON) instead of --language")
    parser.add_argument("--corpus", default=str(DEFAULT_CORPUS), help="the folder of notes")
    parser.add_argument("--matrix", choices=("quick", "full"), default="full")
    parser.add_argument(
        "--degrade",
        choices=("none", "light", "heavy"),
        default="none",
        help="make the notes worse (typos, no markup, missing words) to test forgiveness",
    )
    parser.add_argument(
        "--self-questions",
        type=int,
        default=0,
        help="instead of a golden file: this many questions made from the notes' own sentences",
    )
    parser.add_argument("--top", type=int, default=5)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--embedder-model", default=os.environ.get("ASSAY_EMBED_MODEL", "default"))
    parser.add_argument("--reranker-model", default=os.environ.get("ASSAY_RERANK_MODEL", "default"))
    args = parser.parse_args(argv)

    golden_path = Path(args.golden) if args.golden else GOLDEN_DIR / f"{args.language}.json"
    golden = json.loads(golden_path.read_text(encoding="utf-8"))
    questions: list[dict[str, str]] = golden["questions"]
    corpus = Path(args.corpus)
    if args.self_questions > 0:
        questions = self_questions(corpus, args.self_questions, seed=7)
        golden = {"language": "self-made"}
    prefix = "wiki/calibration/"
    sys.path.insert(0, str(ROOT / "src"))

    from assay_wiki.domain import retrieval as rt
    from assay_wiki.domain.services import module_instance

    started = time.monotonic()
    settings = settings_for(args.matrix)
    held: list[tuple[Setting, Any, list[dict[str, Any]]]] = []
    with tempfile.TemporaryDirectory(prefix="assay-calibrate-") as folder:
        vault = build_vault(corpus, Path(folder), args.degrade)
        # Phase 1: everything that needs only the embedder (and lexical search).
        for setting in settings:
            instance = boot(vault, setting, args)
            module = module_instance(instance.context, "retrieval")
            if setting.embedder:
                plan = module.embed_index(apply=True)
                if plan.kind != "embedded":
                    print(
                        f"calibrate: embedding failed for '{setting.name}': {plan.codes}",
                        file=sys.stderr,
                    )
                    instance.shutdown()
                    return 1
            runs: list[dict[str, Any]] = []
            for question in questions:
                tick = time.monotonic()
                found = module.find(
                    question["q"], semantic=setting.embedder, limit=max(args.top, 20)
                )
                runs.append(
                    {
                        "id": question["id"],
                        "kind": question.get("kind", ""),
                        "wanted": prefix + question["path"],
                        "paths": [row["path"] for row in found.data.get("results", [])],
                        "seconds": time.monotonic() - tick,
                        "lines": {
                            row["path"]: int(row.get("line", 0))
                            for row in found.data.get("results", [])
                        },
                        "pieces": dict(module._best_piece),
                        "q": question["q"],
                    }
                )
            held.append((setting, instance, runs))
        # Phase 2: everything that needs only the reranker, so the server swaps models once.
        for setting, instance, runs in held:
            if not setting.rerank:
                continue
            module = module_instance(instance.context, "retrieval")
            index = module._index("wiki")
            for run in runs:
                hits = [
                    rt.Hit(path, 0.0, (), "", run["lines"].get(path, 0)) for path in run["paths"]
                ]
                module._best_piece = run["pieces"]
                tick = time.monotonic()
                reordered, _scores = module._rerank(index, run["q"], hits)
                run["seconds"] += time.monotonic() - tick
                if reordered is not None:
                    run["paths"] = [h.path for h in reordered]
        for _setting, instance, _runs in held:
            instance.shutdown()

    rows: list[tuple[Setting, dict[str, float]]] = []
    report: list[dict[str, Any]] = []
    for setting, _instance, runs in held:
        ranks = [rank_of(run["paths"][: max(args.top, 20)], run["wanted"]) for run in runs]
        result = metrics(ranks, [run["seconds"] for run in runs])
        by_kind: dict[str, float] = {}
        for kind in sorted({run["kind"] for run in runs}):
            picked = [rank for rank, run in zip(ranks, runs, strict=True) if run["kind"] == kind]
            by_kind[kind] = round(sum(1 for r in picked if 1 <= r <= 5) / max(len(picked), 1), 3)
        rows.append((setting, result))
        report.append({"setting": setting.name, **result, "recall@5_by_kind": by_kind})
    chosen = recommend(rows)
    summary = {
        "language": golden.get("language", args.language),
        "degrade": args.degrade,
        "questions": len(questions),
        "notes": len(list(corpus.rglob("*.md"))),
        "seconds": round(time.monotonic() - started, 1),
        "results": report,
        "recommended": chosen.name if chosen else "",
        "snippet": snippet(chosen, args.embedder_model, args.reranker_model) if chosen else "",
    }
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0
    print(
        f"golden set: {summary['language']}, {summary['questions']} questions, "
        f"{summary['notes']} notes"
    )
    print(f"{'setting':44} {'r@1':>5} {'r@5':>5} {'mrr':>5} {'s/q':>6}   r@5 by kind")
    for item in report:
        kinds = " ".join(f"{k}={v}" for k, v in item["recall@5_by_kind"].items())
        print(
            f"{item['setting']:44} {item['recall@1']:5} {item['recall@5']:5} {item['mrr']:5} "
            f"{item['seconds_per_query']:6}   {kinds}"
        )
    print(f"recommended: {summary['recommended']}")
    print(summary["snippet"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
