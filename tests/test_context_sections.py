"""kb context hands over the section that holds the question, not the one that names the note."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tests.conftest import module_of

NL = chr(10)
#: An intro longer than one note's share of the budget (500 tokens, about 2 000 characters).
LONG = " ".join(["Copies live on two kinds of media and one of them leaves the house."] * 40)


def note(vault: Path, rel: str, *lines: str) -> None:
    path = vault / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((NL.join(lines) + NL).encode("utf-8"))


def pieces(chassis: Any, query: str, tokens: int = 1500) -> list[dict[str, Any]]:
    packed = module_of(chassis, "retrieval").context_pack(query, tokens=tokens)
    assert packed.kind == "found", packed
    return list(packed.data["pieces"])


def test_the_section_with_the_answer_is_packed_not_the_title(chassis: Any, vault: Path) -> None:
    note(
        vault,
        "wiki/backup/plan.md",
        "# Backup plan",
        "",
        "The backup plan follows the three two one rule.",
        "",
        LONG,
        "",
        "## Snapshots",
        "",
        "Daily snapshots are kept for fourteen days.",
        "",
        "## Exclusions",
        "",
        "Caches are not part of the backup.",
    )
    first = pieces(chassis, "How long are daily backup snapshots kept?")[0]
    assert first["path"] == "wiki/backup/plan.md"
    assert first["heading"] == "Snapshots", first
    assert "fourteen days" in first["text"] and not first["truncated"]


def test_a_note_whose_words_meet_no_section_keeps_the_old_choice(chassis: Any, vault: Path) -> None:
    note(vault, "wiki/a.md", "---", "tags: [zebra]", "---", "# Title", "", "Plain words.")
    first = pieces(chassis, "zebra")[0]
    assert first["path"] == "wiki/a.md" and first["text"]


def test_a_heading_without_text_below_it_is_not_chosen(chassis: Any, vault: Path) -> None:
    note(
        vault,
        "wiki/ports.md",
        "# Ports",
        "",
        "## Proxy ports",
        "",
        "### Details",
        "",
        "The proxy listens on port 8443 for every service.",
    )
    first = pieces(chassis, "proxy ports")[0]
    assert "8443" in first["text"], first
