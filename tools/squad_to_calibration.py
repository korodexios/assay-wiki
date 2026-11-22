#!/usr/bin/env python3
"""Turn the public SQuAD v1.1 dev set into a calibration corpus and golden set (spec 0044).

SQuAD (Rajpurkar et al., Stanford) is licensed CC BY-SA 4.0; its passages come from Wikipedia.
Nothing is bundled with this project: you download the file yourself and convert it here.

    curl -LO https://rajpurkar.github.io/SQuAD-explorer/dataset/dev-v1.1.json
    python tools/squad_to_calibration.py dev-v1.1.json OUTDIR --questions 150
    python tools/calibrate.py --corpus OUTDIR/corpus --golden OUTDIR/golden.json

Each article becomes one note (its paragraphs in order, so the answer sits somewhere inside a long
note) and each question points at the article that holds its answer. Questions are sampled with a
fixed seed so two runs compare.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

ATTRIBUTION = (
    "Source: SQuAD v1.1 development set, Rajpurkar et al., Stanford University, "
    "licensed CC BY-SA 4.0 (https://creativecommons.org/licenses/by-sa/4.0/). "
    "Passages are from Wikipedia. These files are a converted copy."
)


def slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "article"


def convert(data: dict[str, Any], out: Path, count: int, seed: int) -> tuple[int, int]:
    corpus = out / "corpus"
    corpus.mkdir(parents=True, exist_ok=True)
    questions: list[dict[str, str]] = []
    for article in data["data"]:
        title = str(article["title"]).replace("_", " ")
        name = slug(title) + ".md"
        paragraphs = [str(p["context"]).strip() for p in article["paragraphs"]]
        body = f"---{chr(10)}title: {title}{chr(10)}---{chr(10)}# {title}{chr(10)}{chr(10)}"
        body += (chr(10) * 2).join(paragraphs) + chr(10)
        (corpus / name).write_text(body, encoding="utf-8")
        for paragraph in article["paragraphs"]:
            for qa in paragraph["qas"]:
                questions.append({"q": str(qa["question"]).strip(), "path": name, "kind": "squad"})
    random.Random(seed).shuffle(questions)
    picked = questions[:count]
    for number, row in enumerate(picked, start=1):
        row["id"] = f"squad-{number:04d}"
    golden = {"language": "en", "corpus": "corpus", "source": ATTRIBUTION, "questions": picked}
    (out / "golden.json").write_text(
        json.dumps(golden, ensure_ascii=False, indent=2) + chr(10), encoding="utf-8"
    )
    (out / "ATTRIBUTION.txt").write_text(ATTRIBUTION + chr(10), encoding="utf-8")
    return len(data["data"]), len(picked)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("source", help="dev-v1.1.json")
    parser.add_argument("out", help="a new folder for corpus/ and golden.json")
    parser.add_argument("--questions", type=int, default=150)
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args(argv)
    out = Path(args.out)
    if out.exists() and any(out.iterdir()):
        print("squad: the output folder must be new or empty", file=sys.stderr)
        return 2
    try:
        data = json.loads(Path(args.source).read_text(encoding="utf-8"))
        notes, asked = convert(data, out, args.questions, args.seed)
    except (OSError, ValueError, KeyError) as error:
        print(f"squad: {type(error).__name__}: {error}", file=sys.stderr)
        return 1
    print(f"{notes} notes, {asked} questions in {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
