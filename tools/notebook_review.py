#!/usr/bin/env python3
"""Find similar and outdated notes in the agents' notebooks. Read-only: it changes nothing.

An agent's notebook is a diary: the same subject is written down again as it changes ("v0.3
released", then "v0.4 released"; "the rule is X", then "correction: the rule is Y"), and search
returns the old and the new note alike. This tool groups the notes of one agent that say nearly
the same thing and names, in each group, the newest note and the older ones it likely replaces.

    python tools/notebook_review.py VAULT                 # a real vault, read only
    python tools/notebook_review.py --synthetic 400       # a throwaway vault of made-up notes,
                                                          # with the right answer, so it is measured
    python tools/notebook_review.py VAULT --json

Two notes are similar when their words overlap enough: the words they share over all their
words, each word weighed by how rare it is in the notebook (a word every note uses says
nothing). A group is the newest note and the older notes like it. Newer means a later
modification time. Nothing is retired: that stays a decision of the agent or a person.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import sys
import tempfile
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

ROOT: Final[Path] = Path(__file__).resolve().parents[1]
NOTEBOOK: Final[str] = "raw/notebook"
#: Words that say nothing about the subject (Slovak and English).
FILLER: Final[frozenset[str]] = frozenset(
    {
        "a",
        "aj",
        "ako",
        "ale",
        "alebo",
        "je",
        "na",
        "pre",
        "sa",
        "so",
        "v",
        "vo",
        "z",
        "zo",
        "do",
        "od",
        "po",
        "pri",
        "o",
        "k",
        "ku",
        "to",
        "ten",
        "ta",
        "tie",
        "su",
        "bol",
        "bola",
        "bolo",
        "uz",
        "este",
        "len",
        "nie",
        "ani",
        "by",
        "sme",
        "som",
        "ste",
        "the",
        "an",
        "and",
        "or",
        "of",
        "in",
        "on",
        "for",
        "with",
        "at",
        "from",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "it",
        "its",
        "this",
        "that",
        "as",
        "not",
        "no",
    }
)
THRESHOLD: Final[float] = 0.4
#: Words of a note used to find its candidates: the rarest few.
PROBE_WORDS: Final[int] = 4


@dataclass(frozen=True)
class Note:
    path: str
    agent: str
    title: str
    words: frozenset[str]
    mtime: float


def _tokens(text: str) -> list[str]:
    sys.path.insert(0, str(ROOT / "src"))
    from assay_wiki.domain.retrieval import tokens

    return tokens(text)


def read_notes(vault: Path) -> list[Note]:
    """Every note in every agent's notebook, hidden folders (retired notes) skipped."""
    sys.path.insert(0, str(ROOT / "src"))
    from assay_wiki.domain.retrieval import submission_parts

    folder = vault / NOTEBOOK
    notes: list[Note] = []
    if not folder.is_dir():
        return notes
    for agent_dir in sorted(folder.iterdir()):
        if not agent_dir.is_dir() or agent_dir.name.startswith("."):
            continue
        for path in sorted(agent_dir.glob("*.md")):
            try:
                text = path.read_text(encoding="utf-8")
                stat = path.stat()
            except (OSError, UnicodeDecodeError):
                continue
            parts = submission_parts(text)
            title, body = (
                (parts[0].get("title", path.stem), parts[1]) if parts else (path.stem, text)
            )
            words = [word for word in _tokens(title) * 2 + _tokens(body) if word not in FILLER]
            notes.append(
                Note(
                    path=path.relative_to(vault).as_posix(),
                    agent=agent_dir.name,
                    title=title,
                    words=frozenset(words),
                    mtime=stat.st_mtime,
                )
            )
    return notes


def rarity(notes: Sequence[Note]) -> dict[str, float]:
    """How much a shared word says: a word in few notes of the notebook says more."""
    frequency: dict[str, int] = {}
    for note in notes:
        for word in note.words:
            frequency[word] = frequency.get(word, 0) + 1
    count = len(notes) or 1
    return {word: math.log(1.0 + count / seen) for word, seen in frequency.items()}


def similarity(left: Note, right: Note, weight: dict[str, float]) -> float:
    """Shared words over all words of the two notes, each word weighed by its rarity."""
    union = sum(weight[word] for word in left.words | right.words)
    shared = sum(weight[word] for word in left.words & right.words)
    return shared / union if union else 0.0


def similar_pairs(notes: Sequence[Note], threshold: float) -> dict[int, dict[int, float]]:
    """For every note, the notes of the same agent at or above *threshold*.

    Only notes that share one of their rarest words are compared, so a notebook of thousands of
    notes costs far fewer than all pairs.
    """
    weight = rarity(notes)
    by_word: dict[tuple[str, str], list[int]] = {}
    for number, note in enumerate(notes):
        rare = sorted(note.words, key=lambda word: (-weight[word], word))[:PROBE_WORDS]
        for word in rare:
            by_word.setdefault((note.agent, word), []).append(number)
    seen: set[tuple[int, int]] = set()
    near: dict[int, dict[int, float]] = {}
    for members in by_word.values():
        for position, left in enumerate(members):
            for right in members[position + 1 :]:
                key = (left, right) if left < right else (right, left)
                if key in seen:
                    continue
                seen.add(key)
                score = similarity(notes[key[0]], notes[key[1]], weight)
                if score >= threshold:
                    near.setdefault(key[0], {})[key[1]] = score
                    near.setdefault(key[1], {})[key[0]] = score
    return near


def groups_of(notes: Sequence[Note], near: dict[int, dict[int, float]]) -> list[list[int]]:
    """Groups built around the newest note: each older note joins the newest one it is like.

    No chains: A like B and B like C does not put A with C unless A is like C's group head.
    """
    order = sorted(range(len(notes)), key=lambda item: (-notes[item].mtime, notes[item].path))
    taken: set[int] = set()
    groups: list[list[int]] = []
    for head in order:
        if head in taken:
            continue
        members = [head] + [
            other
            for other in sorted(near.get(head, {}), key=lambda item: -notes[item].mtime)
            if other not in taken and notes[other].mtime <= notes[head].mtime
        ]
        taken.update(members)
        if len(members) > 1:
            groups.append(members)
    return groups


def review(vault: Path, threshold: float = THRESHOLD) -> dict[str, Any]:
    tick = time.monotonic()
    notes = read_notes(vault)
    near = similar_pairs(notes, threshold)
    groups: list[dict[str, Any]] = []
    for members in groups_of(notes, near):
        ordered = sorted(members, key=lambda item: (notes[item].mtime, notes[item].path))
        newest = notes[ordered[-1]]
        groups.append(
            {
                "agent": newest.agent,
                "newest": {"path": newest.path, "title": newest.title},
                "older": [
                    {"path": notes[item].path, "title": notes[item].title}
                    for item in reversed(ordered[:-1])
                ],
            }
        )
    groups.sort(key=lambda group: (group["agent"], -len(group["older"]), group["newest"]["path"]))
    per_agent: dict[str, int] = {}
    for note in notes:
        per_agent[note.agent] = per_agent.get(note.agent, 0) + 1
    return {
        "notes": len(notes),
        "per_agent": per_agent,
        "groups": groups,
        "likely_outdated": sum(len(group["older"]) for group in groups),
        "pairs_compared_ms": round(1000 * (time.monotonic() - tick)),
    }


# ---------------------------------------------------------------------------- synthetic vault

SUBJECTS: Final[tuple[str, ...]] = (
    "korodexios-core",
    "assay-wiki",
    "kdx-sonus",
    "local-model-lab",
    "comfyui balíky",
    "buzz chat",
    "gpu server",
    "proxmox záloha",
    "opnsense pravidlá",
    "tím agentov",
    "qwen benchmark",
    "release token",
    "dns resolver",
    "restic obnova",
    "llama server",
    "embedding model",
)
FACTS: Final[tuple[str, ...]] = (
    "beží na porte {n}",
    "testy prešli {n} z {m}",
    "pravidlo je {w}",
    "verzia {n}.{m} je vydaná",
    "príkaz na spustenie je {w} {n}",
    "cesta je ~/{w}/{n}",
    "čas merania {n} sekúnd",
    "model {w} odpovedá za {n} ms",
)
WORDS: Final[tuple[str, ...]] = (
    "start",
    "stop",
    "lokálne",
    "vzdialene",
    "kontajner",
    "služba",
    "repozitár",
    "zálohu",
    "vetva",
    "pin",
    "kontrola",
    "tunel",
)


def synthetic(vault: Path, count: int, seed: int) -> set[frozenset[str]]:
    """Write *count* made-up notebook notes; return the groups that are truly one subject."""
    sys.path.insert(0, str(ROOT / "src"))
    from assay_wiki.domain.retrieval import submission_name, submission_text

    rng = random.Random(seed)
    truth: dict[tuple[str, int], list[str]] = {}
    now = time.time() - 86_400 * 30
    agents = ("claude-pxx", "hermes", "dsh")
    for number in range(count):
        agent = rng.choice(agents)
        # A third of the notes revisit a subject this agent already wrote about.
        repeats = [key for key in truth if key[0] == agent]
        key = rng.choice(repeats) if repeats and rng.random() < 0.35 else (agent, number)
        subject = SUBJECTS[key[1] % len(SUBJECTS)] + f" {key[1]}"
        topic_rng = random.Random(f"{seed}-{key}")
        base = [topic_rng.choice(FACTS) for _ in range(4)]
        facts = [
            fact.format(n=rng.randint(1, 99), m=rng.randint(1, 9), w=rng.choice(WORDS))
            if rng.random() < 0.4
            else fact.format(
                n=topic_rng.randint(1, 99), m=topic_rng.randint(1, 9), w=topic_rng.choice(WORDS)
            )
            for fact in base
        ]
        prefix = rng.choice(("", "Oprava: ", "Stav: ", "Update: "))
        title = f"{prefix}{subject} ({number})"
        body = f"Poznámka k téme {subject}. " + ". ".join(facts) + "."
        text = submission_text(agent, title, body, "note")
        folder = vault / NOTEBOOK / agent
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / submission_name(title, text)
        path.write_text(text, encoding="utf-8", newline=chr(10))
        stamp = now + number * 60
        os.utime(path, (stamp, stamp))
        truth.setdefault(key, []).append(path.relative_to(vault).as_posix())
    return {frozenset(paths) for paths in truth.values() if len(paths) > 1}


def score(found: dict[str, Any], truth: set[frozenset[str]]) -> dict[str, float]:
    """Pairwise precision and recall of the groups found against the true groups."""

    def pairs(groups: Iterable[Iterable[str]]) -> set[frozenset[str]]:
        out: set[frozenset[str]] = set()
        for group in groups:
            items = sorted(group)
            out.update(
                frozenset((a, b)) for position, a in enumerate(items) for b in items[position + 1 :]
            )
        return out

    found_pairs = pairs(
        [group["newest"]["path"], *(item["path"] for item in group["older"])]
        for group in found["groups"]
    )
    true_pairs = pairs(truth)
    hit = len(found_pairs & true_pairs)
    return {
        "precision": hit / len(found_pairs) if found_pairs else 1.0,
        "recall": hit / len(true_pairs) if true_pairs else 1.0,
        "true_pairs": len(true_pairs),
        "found_pairs": len(found_pairs),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("vault", nargs="?", type=Path, help="a vault to read (never changed)")
    parser.add_argument("--synthetic", type=int, default=0, help="made-up notes instead")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--threshold", type=float, default=THRESHOLD)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if bool(args.vault) == bool(args.synthetic):
        parser.error("give a vault or --synthetic N")
    quality: dict[str, float] = {}
    if args.synthetic:
        with tempfile.TemporaryDirectory(prefix="assay-notebook-review-") as temp:
            vault = Path(temp)
            truth = synthetic(vault, args.synthetic, args.seed)
            found = review(vault, args.threshold)
            quality = score(found, truth)
    else:
        found = review(args.vault, args.threshold)
    if quality:
        found["quality"] = quality
    if args.json:
        print(json.dumps(found, ensure_ascii=False, indent=2))
        return 0
    print(
        f"{found['notes']} notes, {len(found['groups'])} groups of similar notes, "
        f"{found['likely_outdated']} likely outdated ({found['pairs_compared_ms']} ms)"
    )
    for group in found["groups"][:40]:
        print(f"  {group['agent']}: newest {group['newest']['path']}  {group['newest']['title']}")
        for item in group["older"]:
            print(f"      older {item['path']}  {item['title']}")
    if quality:
        print(
            f"precision {quality['precision']:.2f}  recall {quality['recall']:.2f}  "
            f"(true pairs {quality['true_pairs']:.0f}, found {quality['found_pairs']:.0f})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
