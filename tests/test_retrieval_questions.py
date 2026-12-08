"""Questions in a person's own words: words the vault never uses must not hide the answer."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import REPO_ROOT, module_of

CORPUS = REPO_ROOT / "calibration" / "corpus-sk"


@pytest.fixture()
def corpus(vault: Path) -> Path:
    shutil.copytree(CORPUS, vault / "wiki" / "sk")
    return vault


def _paths(chassis: Any, query: str) -> list[str]:
    found = module_of(chassis, "retrieval").find(query, notebook="off")
    return [row["path"] for row in found.data.get("results", [])]


@pytest.mark.parametrize(
    ("query", "path"),
    [
        ("Aký mesačný príjem chceme dosiahnuť z balíkov?", "projekty/comfyui-balicky.md"),
        ("Čo urobiť, keď agent stratí svoj token do chatu?", "servery/buzz.md"),
        ("Na akej adrese beží chat pre agentov?", "servery/buzz.md"),
        ("Ktorú číslicu verzie mám zvýšiť pri oprave chyby?", "postupy/vydanie-verzie.md"),
        (
            "assay-wiki projekt umiestnenie repozitár korodexios-core aktualizácia na novú verziu",
            "projekty/assay-wiki-umiestnenie.md",
        ),
    ],
)
def test_a_full_question_finds_its_note(chassis: Any, corpus: Path, query: str, path: str) -> None:
    assert _paths(chassis, query)[:1] == ["wiki/sk/" + path]


@pytest.mark.parametrize(
    "query",
    [
        "Ako sa volá prezident Francúzska?",
        "Kedy otvára pošta v sobotu ráno?",
        "What is the capital of Australia?",
    ],
)
def test_a_question_the_vault_cannot_answer_finds_nothing(
    chassis: Any, corpus: Path, query: str
) -> None:
    assert _paths(chassis, query) == []


def test_single_words_search_as_before(chassis: Any, corpus: Path) -> None:
    assert _paths(chassis, "proxmox")[:1] == ["wiki/sk/servery/proxmox.md"]
    assert _paths(chassis, "ako")


@pytest.fixture()
def both(vault: Path) -> Path:
    shutil.copytree(CORPUS, vault / "wiki" / "sk")
    shutil.copytree(REPO_ROOT / "calibration" / "corpus", vault / "wiki" / "en")
    return vault


@pytest.mark.parametrize(
    "query",
    [
        "Koľko stojí letenka do Londýna?",
        "Koľko stojí licencia Windows?",
        "How do I renew the domain registration?",
        "What is the Kubernetes ingress controller?",
    ],
)
def test_words_the_vault_never_uses_keep_a_question_from_being_half_answered(
    chassis: Any, both: Path, query: str
) -> None:
    # One common word the vault does use ("stojí", "is", "do") is not an answer to a
    # question whose subject the vault never mentions.
    assert _paths(chassis, query) == []
