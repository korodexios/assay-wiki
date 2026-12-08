#!/usr/bin/env python3
"""Measure lexical search on golden question sets, with no model and no real vault.

It builds a throwaway vault from every golden set's corpus (each under wiki/<corpus name>/),
optionally adds deterministic filler notes so word rarity looks like a real vault, asks every
question with `kb find` and prints, per set: hit@1, hit@5, MRR, the share of questions that
found nothing at all, and the time per question.

    python tools/search_eval.py
    python tools/search_eval.py --filler 3000 --json
    python tools/search_eval.py --golden calibration/golden/sk-native.json
    python tools/search_eval.py --compare before.json after.json

A set whose questions name no path holds questions the vault cannot answer: there only the
`empty` share counts (higher is better, a hit there is noise).

The last line is one score from 0 to 1: the mean over all questions of 1/rank (0 when the note is
not in the top 10), and for a question without an answer 1 when nothing came back. A set marked
`"in_score": false` (asked in another language than its notes) is shown but not counted.

Filler notes are whole sentences from Slovak and English templates on everyday topics, the same for
the same --seed. Compare two runs question by question:

    python tools/search_eval.py --json > before.json   # on the old code
    python tools/search_eval.py --json > after.json    # on the new code
    python tools/search_eval.py --compare before.json after.json

Used to check a change to lexical ranking: keep it only when no set gets worse.
"""

from __future__ import annotations

import argparse
import json
import random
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


# Filler notes are made of whole sentences, so they read like the notes of a real vault: the same
# everyday words ("disk", "server", "kontajner", "záloha") in other contexts, in Slovak and English.
FILLER_WORDS: Final[dict[str, dict[str, tuple[str, ...]]]] = {
    "en": {
        "thing": (
            "the printer",
            "the laptop",
            "the router",
            "the kitchen tablet",
            "the media server",
            "the garden sensor",
            "the old disk",
            "the game console",
            "the doorbell camera",
            "the music library",
            "the shared calendar",
            "the photo frame",
            "the backup drive",
            "the test container",
            "the build server",
            "the wiki page",
            "the spreadsheet",
            "the invoice folder",
            "the car charger",
            "the weather station",
            "the smart lamp",
            "the mail filter",
            "the browser profile",
            "the guest laptop",
            "the scanner",
        ),
        "topic": (
            "invoices",
            "holidays",
            "the garden",
            "recipes",
            "the car",
            "the bicycle",
            "school",
            "music",
            "photography",
            "the budget",
            "insurance",
            "the flat",
            "a birthday",
            "fitness",
            "a board game",
            "the neighbours",
            "the heating",
            "the balcony",
            "a trip",
            "the dentist",
        ),
        "time": (
            "every Monday",
            "on the last Friday of the month",
            "in the evening",
            "after lunch",
            "twice a year",
            "at 18:00",
            "before the weekend",
            "in spring",
            "every morning",
            "when it rains",
            "on public holidays",
            "once a quarter",
        ),
        "person": (
            "Peter",
            "the landlord",
            "the school",
            "a neighbour",
            "the shop",
            "grandma",
            "the bank",
        ),
        "verb": (
            "is cleaned",
            "is checked",
            "is updated",
            "is restarted",
            "is charged",
            "is paid",
            "is moved",
            "is replaced",
            "is written down",
            "is reviewed",
            "is sorted",
            "is ordered",
        ),
        "place": (
            "in the hallway",
            "in the cellar",
            "on the shelf",
            "in the blue folder",
            "in the shared drive",
            "in the drawer",
            "on the balcony",
            "in the car",
            "at the office",
            "in the attic",
        ),
    },
    "sk": {
        "thing": (
            "tlačiareň",
            "notebook",
            "smerovač",
            "tablet v kuchyni",
            "mediálny server",
            "senzor v záhrade",
            "starý disk",
            "herná konzola",
            "kamera pri dverách",
            "hudobná knižnica",
            "spoločný kalendár",
            "fotorámik",
            "záložný disk",
            "testovací kontajner",
            "zostavovací server",
            "stránka wiki",
            "tabuľka výdavkov",
            "priečinok s faktúrami",
            "nabíjačka auta",
            "meteostanica",
            "múdra lampa",
            "poštový filter",
            "profil prehliadača",
            "notebook pre hostí",
            "skener",
        ),
        "topic": (
            "faktúry",
            "dovolenka",
            "záhrada",
            "recepty",
            "auto",
            "bicykel",
            "škola",
            "hudba",
            "fotografie",
            "rozpočet",
            "poistenie",
            "byt",
            "narodeniny",
            "cvičenie",
            "spoločenská hra",
            "susedia",
            "kúrenie",
            "balkón",
            "výlet",
            "zubár",
        ),
        "time": (
            "každý pondelok",
            "v posledný piatok mesiaca",
            "večer",
            "po obede",
            "dvakrát do roka",
            "o 18:00",
            "pred víkendom",
            "na jar",
            "každé ráno",
            "keď prší",
            "cez sviatky",
            "raz za štvrťrok",
        ),
        "person": ("Peter", "prenajímateľ", "škola", "sused", "obchod", "babka", "banka"),
        "verb": (
            "sa čistí",
            "sa kontroluje",
            "sa aktualizuje",
            "sa reštartuje",
            "sa nabíja",
            "sa platí",
            "sa presúva",
            "sa vymieňa",
            "sa zapisuje",
            "sa prezerá",
            "sa triedi",
            "sa objednáva",
        ),
        "place": (
            "v predsieni",
            "v pivnici",
            "na poličke",
            "v modrom priečinku",
            "na zdieľanom disku",
            "v zásuvke",
            "na balkóne",
            "v aute",
            "v kancelárii",
            "na povale",
        ),
    },
}
FILLER_SENTENCES: Final[dict[str, tuple[str, ...]]] = {
    "en": (
        "{Thing} {verb} {time}.",
        "If {thing} stops working, ask {person} first and then check {thing2}.",
        "The note about {topic} is kept {place}.",
        "{Thing} was bought for {topic}; since then it {verb2} {time}.",
        "Nobody remembers why {thing} {verb} {time}, but it still works.",
        "{Person} wants the list for {topic} by {time}.",
        "Keep {thing} {place}; {thing2} stays where it is.",
        "When {topic} comes up, {thing} {verb} and {thing2} {verb2}.",
        "The password for {thing} is not written here; ask {person}.",
        "{Thing} {verb} {time} and it takes about {number} minutes.",
        "There are {number} items about {topic} {place}.",
        "Do not mix {topic} with {topic2}; they have separate folders.",
    ),
    "sk": (
        "{Thing} {verb} {time}.",
        "Ak {thing} prestane fungovať, spýtaj sa, kto je {person}, a skontroluj {thing2}.",
        "Poznámka o téme {topic} je {place}.",
        "{Thing} pribudol kvôli téme {topic}; odvtedy {verb} {time}.",
        "Nikto si nepamätá, prečo {thing} {verb} {time}, ale funguje to.",
        "{Person} chce zoznam k téme {topic} {time}.",
        "{Thing} nechaj {place}; {thing2} ostáva na svojom mieste.",
        "Keď príde reč na tému {topic}, {thing} {verb} a {thing2} {verb2}.",
        "Heslo pre {thing} tu nie je zapísané; spýtaj sa, kto je {person}.",
        "{Thing} {verb} {time} a zaberie to asi {number} minút.",
        "K téme {topic} je {place} {number} vecí.",
        "Tému {topic} nemiešaj s témou {topic2}; majú oddelené priečinky.",
    ),
}
FILLER_TITLES: Final[dict[str, tuple[str, ...]]] = {
    "en": ("Notes on {topic}", "{Thing} and {topic}", "How we handle {topic}", "Log: {thing}"),
    "sk": ("Poznámky: {topic}", "{Thing} a {topic}", "Ako riešime: {topic}", "Denník: {thing}"),
}


def _sentence(rng: random.Random, language: str, template: str) -> str:
    words = FILLER_WORDS[language]
    values = {
        "thing": rng.choice(words["thing"]),
        "thing2": rng.choice(words["thing"]),
        "topic": rng.choice(words["topic"]),
        "topic2": rng.choice(words["topic"]),
        "time": rng.choice(words["time"]),
        "person": rng.choice(words["person"]),
        "verb": rng.choice(words["verb"]),
        "verb2": rng.choice(words["verb"]),
        "place": rng.choice(words["place"]),
        "number": str(rng.randint(2, 90)),
    }
    values["Thing"] = values["thing"][:1].upper() + values["thing"][1:]
    values["Person"] = values["person"][:1].upper() + values["person"][1:]
    return template.format(**values)


def filler_note(rng: random.Random) -> str:
    """One note of whole sentences in one language: a title, one to four sections."""
    language = rng.choice(("en", "sk"))
    title = _sentence(rng, language, rng.choice(FILLER_TITLES[language]))
    lines = [f"# {title}", ""]
    for _ in range(rng.randint(1, 4)):
        heading = _sentence(rng, language, rng.choice(FILLER_TITLES[language]))
        sentences = [
            _sentence(rng, language, rng.choice(FILLER_SENTENCES[language]))
            for _ in range(rng.randint(2, 7))
        ]
        lines += [f"## {heading}", "", " ".join(sentences), ""]
    return chr(10).join(lines)


def filler(vault: Path, count: int, seed: int) -> None:
    """*count* notes of whole template sentences, the same for the same seed."""
    rng = random.Random(seed)
    folder = vault / "wiki" / "filler"
    for number in range(max(count, 0)):
        target = folder / f"f{number // 500:02d}" / f"note-{number:05d}.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(filler_note(rng), encoding="utf-8", newline=chr(10))


def build_vault(root: Path, sets: Sequence[dict[str, Any]], count: int, seed: int) -> Path:
    vault = root / "vault"
    for folder in ("raw", "review", "wiki", "data", "var"):
        (vault / folder).mkdir(parents=True, exist_ok=True)
    corpora: dict[str, Path] = {}
    for item in sets:
        corpora[item["corpus_dir"].name] = item["corpus_dir"]
    for name, corpus in corpora.items():
        shutil.copytree(corpus, vault / "wiki" / name)
    filler(vault, count, seed)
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
                "kind": question.get("kind", ""),
                "rank": rank,
                "found": len(paths),
                "seconds": seconds,
            }
        )
    total = len(rows) or 1
    unanswerable = all(not question["path"] for question in item["questions"])
    return {
        "set": item["name"],
        "questions": len(rows),
        "in_score": bool(item.get("in_score", True)),
        "unanswerable": unanswerable,
        "hit1": 0.0 if unanswerable else sum(1 for row in rows if row["rank"] == 1) / total,
        "hit5": 0.0 if unanswerable else sum(1 for row in rows if 0 < row["rank"] <= 5) / total,
        "mrr": 0.0 if unanswerable else sum(1 / row["rank"] for row in rows if row["rank"]) / total,
        "empty": sum(1 for row in rows if row["found"] == 0) / total,
        "ms_per_question": 1000 * sum(row["seconds"] for row in rows) / total,
        "rows": rows,
    }


def _flat(text: str) -> str:
    return " ".join(text.split())


def measure_context(module: Any, item: dict[str, Any], tokens: int) -> dict[str, Any]:
    """Does `kb context` with *tokens* hand over the section that holds the answer?

    A question's `answer` is a phrase of its note; it counts as delivered when a piece holds it
    whole (a piece cut before it does not count). Tokens of pieces without the answer are waste;
    for a question without an answer every token is waste.
    """
    rows = []
    for question in item["questions"]:
        tick = time.monotonic()
        packed = module.context_pack(question["q"], tokens=tokens)
        seconds = time.monotonic() - tick
        pieces = packed.data.get("pieces", []) if packed.kind == "found" else []
        answer = _flat(question.get("answer", ""))
        used = wasted = 0
        delivered = False
        for piece in pieces:
            cost = (len(piece["text"]) + 3) // 4
            used += cost
            if answer and answer in _flat(piece["text"]):
                delivered = True
            else:
                wasted += cost
        rows.append(
            {
                "id": question["id"],
                "q": question["q"],
                "delivered": delivered,
                "pieces": len(pieces),
                "used": used,
                "wasted": wasted,
                "seconds": seconds,
            }
        )
    total = len(rows) or 1
    answerable = [
        row for row, question in zip(rows, item["questions"], strict=True) if question.get("answer")
    ]
    return {
        "set": item["name"],
        "questions": len(rows),
        "in_score": bool(item.get("in_score", True)),
        "unanswerable": not answerable,
        "delivered": sum(1 for row in answerable if row["delivered"]) / (len(answerable) or 1),
        "used": sum(row["used"] for row in rows) / total,
        "wasted": sum(row["wasted"] for row in rows) / total,
        "ms_per_question": 1000 * sum(row["seconds"] for row in rows) / total,
        "rows": rows,
    }


def context_summary(results: Sequence[dict[str, Any]]) -> dict[str, float]:
    """Over the sets in the score: share delivered, mean tokens used and wasted per question."""
    counted = [result for result in results if result["in_score"]]
    answerable = [row for result in counted if not result["unanswerable"] for row in result["rows"]]
    every = [row for result in counted for row in result["rows"]]
    return {
        "delivered": sum(1 for row in answerable if row["delivered"]) / (len(answerable) or 1),
        "used": sum(row["used"] for row in every) / (len(every) or 1),
        "wasted": sum(row["wasted"] for row in every) / (len(every) or 1),
    }


def question_score(result: dict[str, Any], row: dict[str, Any]) -> float:
    """1/rank for a question with an answer; for one without, 1 when nothing came back."""
    if result["unanswerable"]:
        return 1.0 if row["found"] == 0 else 0.0
    return 1.0 / row["rank"] if row["rank"] else 0.0


def summary_score(results: Sequence[dict[str, Any]]) -> float:
    """One number from 0 to 1: the mean question score over every set counted in the score.

    A set marked `"in_score": false` (questions in another language than the notes) is left out:
    lexical search cannot answer it by design.
    """
    scores = [
        question_score(result, row)
        for result in results
        if result["in_score"]
        for row in result["rows"]
    ]
    return sum(scores) / len(scores) if scores else 0.0


def compare(before: dict[str, Any], after: dict[str, Any], verbose: bool = False) -> list[str]:
    """Lines comparing two --json runs: per set, then every question that changed."""
    lines = [f"score {before['score']:.4f} -> {after['score']:.4f}"]
    if "context" in before and "context" in after:
        old_context, new_context = before["context"], after["context"]
        lines.append(
            f"context answer {old_context['delivered']:.3f} -> {new_context['delivered']:.3f}  "
            f"tokens {old_context['used']:.0f} -> {new_context['used']:.0f}  "
            f"waste {old_context['wasted']:.0f} -> {new_context['wasted']:.0f}"
        )
        old_rows = {row["id"]: row for result in before["context_sets"] for row in result["rows"]}
        for result in after["context_sets"]:
            for row in result["rows"]:
                was = old_rows.get(row["id"])
                if was is None or was["delivered"] == row["delivered"]:
                    continue
                if was["delivered"] or verbose:
                    label = "LOST  " if was["delivered"] else "gained"
                    lines.append(f"    context {label} {row['q']}")
    old_sets = {result["set"]: result for result in before["sets"]}
    for new in after["sets"]:
        old = old_sets.get(new["set"])
        if old is None:
            lines.append(f"{new['set']:<12} only in the second run")
            continue
        lines.append(
            f"{new['set']:<12} hit@1 {old['hit1']:.2f}->{new['hit1']:.2f}  "
            f"hit@5 {old['hit5']:.2f}->{new['hit5']:.2f}  MRR {old['mrr']:.3f}->{new['mrr']:.3f}  "
            f"empty {old['empty']:.2f}->{new['empty']:.2f}  "
            f"ms {old['ms_per_question']:.0f}->{new['ms_per_question']:.0f}"
        )
        old_rows = {row["id"]: row for row in old["rows"]}
        for row in new["rows"]:
            was = old_rows.get(row["id"])
            if was is None:
                continue
            a, b = question_score(old, was), question_score(new, row)
            if b < a:
                label = "WORSE "
            elif b > a and verbose:
                label = "better"
            else:
                continue
            if new["unanswerable"]:
                lines.append(f"    {label} found {was['found']} -> {row['found']}  {row['q']}")
            else:
                lines.append(
                    f"    {label} rank {was['rank'] or '-'} -> {row['rank'] or '-'}  {row['q']}"
                )
    return lines


def run(
    sets: Sequence[dict[str, Any]], count: int, seed: int, top: int, context_tokens: int = 0
) -> dict[str, Any]:
    from assay_wiki.domain.services import module_instance

    with tempfile.TemporaryDirectory(prefix="assay-search-eval-") as temp:
        vault = build_vault(Path(temp), sets, count, seed)
        instance = boot(vault)
        try:
            module = module_instance(instance.context, "retrieval")
            module.find("warm up the index", notebook="off")
            results = [measure(module, item, top) for item in sets]
            context = (
                [measure_context(module, item, context_tokens) for item in sets]
                if context_tokens
                else []
            )
        finally:
            instance.shutdown()
    report: dict[str, Any] = {
        "filler": count,
        "seed": seed,
        "score": summary_score(results),
        "sets": results,
    }
    if context:
        report["context_tokens"] = context_tokens
        report["context"] = context_summary(context)
        report["context_sets"] = context
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--golden", action="append", type=Path, default=[])
    parser.add_argument("--filler", type=int, default=2000, help="noise notes to add")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--top", type=int, default=5)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--misses", action="store_true", help="list the questions not in top 5")
    parser.add_argument(
        "--compare",
        nargs=2,
        type=Path,
        metavar=("BEFORE", "AFTER"),
        help="compare two --json outputs question by question (runs nothing)",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="with --compare: also gains")
    parser.add_argument(
        "--context",
        type=int,
        default=0,
        metavar="TOKENS",
        help="also measure kb context with this budget (for example 1500)",
    )
    args = parser.parse_args(argv)
    if args.compare:
        before, after = (json.loads(path.read_text(encoding="utf-8")) for path in args.compare)
        print(chr(10).join(compare(before, after, args.verbose)))
        return 0
    golden = args.golden or sorted(GOLDEN.glob("*.json"))
    sets = load_sets(golden)
    sys.path.insert(0, str(ROOT / "src"))
    report = run(sets, args.filler, args.seed, args.top, args.context)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    print(f"{'set':<12} {'n':>3} {'hit@1':>6} {'hit@5':>6} {'MRR':>6} {'empty':>6} {'ms/q':>7}")
    for result in report["sets"]:
        note = "" if result["in_score"] else "  (not in score)"
        print(
            f"{result['set']:<12} {result['questions']:>3} {result['hit1']:>6.2f} "
            f"{result['hit5']:>6.2f} {result['mrr']:>6.3f} {result['empty']:>6.2f} "
            f"{result['ms_per_question']:>7.1f}{note}"
        )
        if args.misses:
            for row in result["rows"]:
                if result["unanswerable"]:
                    if row["found"]:
                        print(f"    noise found={row['found']}  {row['q']}")
                elif not 0 < row["rank"] <= 5:
                    print(f"    miss rank={row['rank']} found={row['found']}  {row['q']}")
    print(f"score {report['score']:.4f}")
    if "context" in report:
        print()
        print(f"kb context, {report['context_tokens']} tokens")
        print(f"{'set':<12} {'n':>3} {'answer':>7} {'tokens':>7} {'waste':>7} {'ms/q':>7}")
        for result in report["context_sets"]:
            print(
                f"{result['set']:<12} {result['questions']:>3} {result['delivered']:>7.2f} "
                f"{result['used']:>7.0f} {result['wasted']:>7.0f} {result['ms_per_question']:>7.1f}"
            )
            if args.misses:
                for row in result["rows"]:
                    if not result["unanswerable"] and not row["delivered"]:
                        print(f"    missed pieces={row['pieces']}  {row['q']}")
        total = report["context"]
        print(
            f"context answer {total['delivered']:.3f}  tokens {total['used']:.0f}  "
            f"waste {total['wasted']:.0f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
