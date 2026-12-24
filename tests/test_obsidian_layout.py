"""Obsidian compatibility: one front matter per note, and the tier block survives a rewrite."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from kdx_wiki.domain import trust as tr
from tests.test_trust import trust, write_note

NL = chr(10)
HASH = "a" * 64
RULES = tr.trust_rules(Path(__file__).resolve().parent.parent / "contracts")
FIELDS = {"tier": "silver", "bound_hash": HASH, "origin": "human"}


def rules() -> tr.TrustRules:
    assert RULES is not None
    return RULES


def test_the_block_joins_the_authors_front_matter_and_comes_back_out() -> None:
    rest = "---" + NL + "title: Real" + NL + "tags: [a, b]" + NL + "---" + NL + "# Body" + NL
    text = tr.compose(FIELDS, rest, rules())
    assert text.count("---" + NL) == 2, "one front matter, not two"
    assert text.index("title: Real") < text.index("kdx-wiki:")
    block, again, problem = tr.split_block(text, rules())
    assert not problem and again == rest
    assert tr.parse_block(block, rules())[0]["tier"] == "silver"


def test_a_note_without_front_matter_gets_one_for_the_block_only() -> None:
    text = tr.compose(FIELDS, "# Body" + NL, rules())
    assert text.startswith("---" + NL + "kdx-wiki:")
    assert tr.split_block(text, rules())[1] == "# Body" + NL


def test_the_older_double_header_reads_to_the_same_rest_and_hash() -> None:
    rest = "---" + NL + "title: Real" + NL + "---" + NL + "Body" + NL
    legacy = tr.render_block(FIELDS, rules()) + rest
    merged = tr.compose(FIELDS, rest, rules())
    assert tr.is_legacy_layout(legacy, rules()) and not tr.is_legacy_layout(merged, rules())
    assert tr.split_block(legacy, rules())[1] == tr.split_block(merged, rules())[1] == rest
    plain = tr.render_block(FIELDS, rules()) + "Body" + NL
    assert not tr.is_legacy_layout(plain, rules())


def test_a_block_obsidian_rewrote_still_reads() -> None:
    text = (
        "---\ntags:\n  - x\nkdx-wiki:\n    tier: \"silver\"\n    origin: 'human'\n"
        f'    bound_hash: "{HASH}"\ntitle: Moved\n---\nBody\n'
    )
    block, rest, problem = tr.split_block(text, rules())
    assert not problem
    fields, bad = tr.parse_block(block, rules())
    assert not bad and fields["tier"] == "silver" and fields["origin"] == "human"
    assert rest == "---\ntags:\n  - x\ntitle: Moved\n---\nBody\n"
    crlf = text.replace(NL, chr(13) + NL)
    assert tr.split_block(crlf, rules())[1] == rest


def test_a_note_that_only_starts_with_a_rule_is_not_a_block() -> None:
    assert tr.split_block("---" + NL + "just text" + NL, rules()) == (
        "",
        "---" + NL + "just text" + NL,
        "",
    )
    unclosed = "---" + NL + "kdx-wiki:" + NL + "  tier: gold" + NL
    assert tr.split_block(unclosed, rules())[2] == tr.INVALID_BLOCK


def test_carry_block_keeps_the_live_block_on_a_rewrite() -> None:
    live = tr.compose(FIELDS, "---" + NL + "title: Old" + NL + "---" + NL + "Old" + NL, rules())
    new = "---" + NL + "title: New" + NL + "---" + NL + "New" + NL
    carried = tr.carry_block(live, new, rules())
    block, rest, _ = tr.split_block(carried, rules())
    assert block == tr.split_block(live, rules())[0] and rest == new


def test_migration_folds_old_notes_and_changes_no_tier(chassis: Any, vault: Path) -> None:
    rel = "wiki/inbox/one.md"
    rest = "---" + NL + "title: One" + NL + "tags: [x]" + NL + "---" + NL + "# One" + NL
    write_note(vault, rel, rest)
    module = trust(chassis)
    assert module.change(rel, "silver", actor="alex").kind == "applied"
    path = vault / rel
    legacy = tr.render_block(FIELDS | {"bound_hash": tr.body_hash(rest)}, rules()) + rest
    path.write_text(legacy, encoding="utf-8")
    before = next(item for item in module.report().notes if str(item["path"]) == rel)

    preview = module.migrate_layout()
    assert preview.kind == "previewed" and preview.data["paths"] == [rel]
    assert path.read_text(encoding="utf-8") == legacy, "a preview writes nothing"

    done = module.migrate_layout(apply=True)
    assert done.kind == "applied"
    text = path.read_text(encoding="utf-8")
    assert not tr.is_legacy_layout(text, rules()) and text.count("---" + NL) == 2
    after = next(item for item in module.report().notes if str(item["path"]) == rel)
    assert (after["tier"], after["state"]) == (before["tier"], before["state"])
    assert module.migrate_layout().kind == "nothing"


def test_inline_tags_are_read_but_not_code_headings_or_numbers() -> None:
    from kdx_wiki.domain import retrieval as rt

    text = NL.join(
        [
            "# Title",
            "",
            "Notes on #networking and #proj/alpha-1 today, issue #1234, colour `#fff`.",
            "See [anchor](#section) and the entity &#169; or #",
            "```",
            "#include <x>",
            "```",
            "#2fa is a tag, #vpn too",
        ]
    )
    assert rt.inline_tags(text) == ("networking", "proj/alpha-1", "2fa", "vpn")


def test_a_note_searches_by_its_inline_tag(chassis: Any, vault: Path) -> None:
    from tests.test_retrieval import note, retrieval

    note(vault, "wiki/a.md", "# Tunnels" + NL + NL + "Body about #wireguard setup." + NL)
    note(vault, "wiki/b.md", "# Other" + NL + NL + "Nothing here." + NL)
    assert retrieval(chassis).find("tunnels", tag="wireguard").kind == "found"


def test_a_link_resolves_through_an_alias_but_a_file_name_wins(chassis: Any, vault: Path) -> None:
    from tests.test_retrieval import doc, note, retrieval

    note(
        vault,
        "wiki/real.md",
        doc("---", "aliases: [Virtual Private Network, VPN]", "---", "# Real"),
    )
    note(vault, "wiki/vpn.md", doc("# A file called vpn"))
    note(vault, "wiki/user.md", doc("# User", "", "See [[Virtual Private Network]] and [[VPN]]."))
    links = retrieval(chassis).related("wiki/user.md").data["links"]
    assert [item["path"] for item in links] == ["wiki/real.md", "wiki/vpn.md"]
    back = retrieval(chassis).related("wiki/real.md").data["backlinks"]
    assert [item["path"] for item in back] == ["wiki/user.md"]


def big_note() -> str:
    sections = [
        f"## Section {number}{NL}{NL}" + ("word " * 400 + NL) * 6 + NL for number in range(1, 13)
    ]
    return "---" + NL + "title: Big" + NL + "---" + NL + "# Big" + NL + NL + "".join(sections)


def test_a_split_plan_is_lossless_and_each_part_fits() -> None:
    from kdx_wiki.domain import splitting as sp

    text = big_note()
    plan = sp.plan_split("wiki/big.md", text, "f" * 64, "Big", 30_000)
    assert plan is not None and len(plan.parts) >= 4
    assert sp.lossless(plan, text)
    assert all(sp.size_of(part.slice) <= 30_000 for part in plan.parts)
    assert plan.index_text.startswith("---" + NL + "title: Big")
    assert "[[big/01 " in plan.index_text
    assert sp.plan_split("wiki/big.md", "# small", "f" * 64, "Big", 30_000) is None


def test_a_split_never_cuts_inside_a_code_fence() -> None:
    from kdx_wiki.domain import splitting as sp

    fence = "```" + NL + ("## not a heading" + NL + "x" * 80 + NL) * 400 + "```" + NL
    text = "# T" + NL + NL + fence + NL + "## Real" + NL + "tail" + NL
    plan = sp.plan_split("wiki/f.md", text, "f" * 64, "T", 20_000)
    assert plan is not None and sp.lossless(plan, text)
    assert all(part.slice.count("```") % 2 == 0 for part in plan.parts)


def test_split_applies_only_the_previewed_plan_and_keeps_every_byte(
    chassis: Any, vault: Path
) -> None:
    from tests.test_trust import write_note

    layout = chassis.context  # noqa: F841 (the module is reached through the registry)
    from tests.conftest import module_of

    module = module_of(chassis, "layout")
    path = write_note(vault, "wiki/inbox/big.md", big_note())
    preview = module.split("wiki/inbox/big.md", max_bytes=30_000)
    assert preview.kind == "previewed" and path.read_text(encoding="utf-8") == big_note()
    plan_id = preview.data["plan_id"]
    assert module.split("wiki/inbox/big.md", max_bytes=30_000, apply_plan="0" * 64).kind == "stale"
    assert (
        module.split("wiki/inbox/big.md", max_bytes=30_000, apply_plan=plan_id).kind == "refused"
    ), "a split needs a named human"
    done = module.split("wiki/inbox/big.md", max_bytes=30_000, apply_plan=plan_id, actor="alex")
    assert done.kind == "applied", done
    parts = [vault / item["path"] for item in preview.data["parts"]]
    assert all(part.is_file() for part in parts)
    original_body = big_note().split("---" + NL, 2)[2]
    rebuilt = "".join(part.read_text(encoding="utf-8").split("---" + NL, 2)[2] for part in parts)

    # the spine ends every note with exactly one newline, so only blank lines at the cuts differ
    def content(text: str) -> list[str]:
        return [line for line in text.split(NL) if line.strip() and not line.startswith("> Part ")]

    assert content(original_body.replace("# Big" + NL + NL, "", 1)) == content(rebuilt)
    index = path.read_text(encoding="utf-8")
    assert "## Parts" in index and "title: Big" in index
    assert module.split("wiki/inbox/big.md", max_bytes=30_000).kind == "nothing"


def test_part_names_use_only_characters_obsidian_accepts() -> None:
    from kdx_wiki.domain import splitting as sp

    sections = [f"## A/B: what? [x] #1 | c-d_e{n}{NL}{NL}" + "word " * 3000 + NL for n in range(6)]
    text = "# T" + NL + NL + "".join(sections)
    plan = sp.plan_split("wiki/Big note.md", text, "f" * 64, "T", 20_000)
    assert plan is not None
    for part in plan.parts:
        name = part.path.rsplit("/", 1)[1]
        assert not any(ch in name[:-3] for ch in chr(92) + '/:*?"<>|#^[]{}%-_'), name
        assert not any(ch in part.title for ch in "|[]#^"), part.title


def small_limit(module: Any, monkeypatch: Any, mode: str) -> None:
    monkeypatch.setattr(module, "split_limit", lambda: 100_000)
    monkeypatch.setattr(module, "split_mode", lambda: mode)


def test_manual_mode_only_lists_big_notes_with_their_plan(
    chassis: Any, vault: Path, monkeypatch: Any
) -> None:
    from tests.conftest import module_of
    from tests.test_trust import write_note

    module = module_of(chassis, "layout")
    small_limit(module, monkeypatch, "manual")
    path = write_note(vault, "wiki/inbox/big.md", big_note())
    result = module.split_scan()
    assert result.kind == "attention" and result.codes == ("LAYOUT_PLAN_REQUIRED",)
    row = result.data["waiting"][0]
    assert row["path"] == "wiki/inbox/big.md" and row["plan_id"] and "--apply-plan" in row["do"]
    assert path.read_text(encoding="utf-8") == big_note(), "manual mode writes nothing"
    health = module_of(chassis, "retrieval").problems()
    item = next(i for i in health.data["items"] if "too large" in i["problem"])
    assert item["mode"] == "manual" and item["plans"][0]["plan_id"] == row["plan_id"]
    assert "split --scan --apply" in item["do"]


def test_auto_mode_splits_unvouched_notes_but_never_a_gold_one(
    chassis: Any, vault: Path, monkeypatch: Any
) -> None:
    from tests.conftest import module_of
    from tests.test_trust import trust, write_note

    module = module_of(chassis, "layout")
    small_limit(module, monkeypatch, "auto")
    write_note(vault, "wiki/inbox/plain.md", big_note())
    gold = write_note(vault, "wiki/inbox/official.md", big_note())
    plan = trust(chassis).attest(["wiki/inbox/official.md"], tier="gold", actor="alex")
    assert trust(chassis).apply_attestation(plan.plan_id, tier="gold", actor="alex").kind == (
        "recorded"
    )
    before = gold.read_bytes()

    result = module.split_scan()
    assert [row["path"] for row in result.data["split"]] == ["wiki/inbox/plain.md"]
    assert [row["path"] for row in result.data["waiting"]] == ["wiki/inbox/official.md"]
    assert result.kind == "attention" and gold.read_bytes() == before
    assert (vault / "wiki" / "inbox" / "plain").is_dir()
    assert module.split_scan().data["waiting"][0]["path"] == "wiki/inbox/official.md"

    done = module.split_scan(apply=True, actor="alex")
    assert done.kind == "applied" and [r["path"] for r in done.data["split"]] == [
        "wiki/inbox/official.md"
    ]
    assert module.split_scan().kind == "nothing"


def test_split_parts_name_their_neighbours_and_carry_the_parent_in_the_title() -> None:
    from kdx_wiki.domain import splitting as sp

    plan = sp.plan_split("wiki/Big note.md", big_note(), "f" * 64, "Big note", 30_000)
    assert plan is not None and len(plan.parts) > 2
    first, middle, last = plan.parts[0], plan.parts[1], plan.parts[-1]
    assert 'title: "Big note: ' in middle.text and "part: 2" in middle.text
    assert "previous: " not in first.text and "next: " in first.text
    assert "next: " not in last.text and "previous: " in last.text
    assert "[[Big note]]" in middle.text and "· next: [[Big note/03 " in middle.text


def test_a_note_saved_while_the_parts_are_written_is_stale_and_the_parts_go_away(
    chassis: Any, vault: Path, monkeypatch: Any
) -> None:
    from tests.conftest import module_of
    from tests.test_trust import write_note

    module = module_of(chassis, "layout")
    txn = module_of(chassis, "txn")
    path = write_note(vault, "wiki/inbox/big.md", big_note())
    preview = module.split("wiki/inbox/big.md", max_bytes=30_000)
    edited = big_note() + "my edit" + NL
    real = txn.apply_operations

    def save_first(operations: Any, **kwargs: Any) -> Any:
        if any(item["action"] == "revise_note" for item in operations):
            path.write_bytes(edited.encode("utf-8"))
        return real(operations, **kwargs)

    monkeypatch.setattr(txn, "apply_operations", save_first)
    done = module.split(
        "wiki/inbox/big.md", max_bytes=30_000, apply_plan=preview.data["plan_id"], actor="alex"
    )
    assert done.kind == "stale", done
    assert path.read_bytes() == edited.encode("utf-8"), "the human's save is never overwritten"
    parts = [item["path"] for item in preview.data["parts"]]
    assert sorted(done.data["rolled_back"]) == sorted(parts) and done.data["left_behind"] == []
    assert not any((vault / part).exists() for part in parts), "no text is left twice"


def test_an_unreadable_file_where_a_part_goes_is_a_refusal_not_a_crash(
    chassis: Any, vault: Path
) -> None:
    from tests.conftest import module_of
    from tests.test_trust import write_note

    module = module_of(chassis, "layout")
    write_note(vault, "wiki/inbox/big.md", big_note())
    preview = module.split("wiki/inbox/big.md", max_bytes=30_000)
    clash = vault / preview.data["parts"][0]["path"]
    clash.parent.mkdir(parents=True, exist_ok=True)
    clash.write_bytes(b"\xff\xfe not utf-8")
    done = module.split(
        "wiki/inbox/big.md", max_bytes=30_000, apply_plan=preview.data["plan_id"], actor="alex"
    )
    assert done.kind == "refused" and done.codes == ("LAYOUT_MOVE_TARGET_EXISTS",)


def test_an_automatic_split_is_recorded_as_automatic_and_can_be_undone(
    chassis: Any, vault: Path, monkeypatch: Any
) -> None:
    from tests.conftest import module_of
    from tests.test_trust import write_note

    module = module_of(chassis, "layout")
    txn = module_of(chassis, "txn")
    small_limit(module, monkeypatch, "auto")
    write_note(vault, "wiki/inbox/plain.md", big_note())
    assert module.split_scan().kind == "applied"
    modes = {item.mode for item in txn.transactions() if item.subject.startswith("split:")}
    assert modes == {"automatic"}, "nobody reviewed it, so the receipt must not say so"
    steps = sorted(
        (item for item in txn.transactions() if item.subject.startswith("split:")),
        key=lambda item: item.subject,
        reverse=True,
    )
    for item in steps:
        assert txn.undo(item.transaction_id).kind == "compensated", item.subject
    assert (vault / "wiki/inbox/plain.md").read_text(encoding="utf-8") == big_note()
    assert not (vault / "wiki/inbox/plain").exists() or not any(
        (vault / "wiki/inbox/plain").iterdir()
    )


def test_a_body_opening_with_a_near_delimiter_keeps_the_live_block() -> None:
    # "--- " (a trailing space) does not open a front matter for the reader, so the writer
    # must not put the block inside it either: the tier would be lost instead of read stale.
    live = tr.compose(FIELDS, "# Body" + NL, rules())
    for opener in ("--- ", "---" + chr(9), "---  "):
        new = opener + NL + "title: x" + NL + "---" + NL + "Changed body" + NL
        kept = tr.carry_block(live, new, rules())
        block, _rest, problem = tr.split_block(kept, rules())
        assert not problem, kept
        assert tr.parse_block(block, rules())[0] == FIELDS, kept


def test_a_broken_header_from_the_writer_keeps_the_live_block() -> None:
    # A rewrite whose own header is never closed must not cost the note its tier: the live
    # block stays in front, the writer's lines stay body text, and the note reads stale.
    live = tr.compose(FIELDS, "# Body" + NL, rules())
    new = NL.join(["---", "kdx-wiki:", "  tier: gold", "# Body", "", "Changed body", ""])
    assert tr.split_block(new, rules())[2] == tr.INVALID_BLOCK
    kept = tr.carry_block(live, new, rules())
    block, rest, problem = tr.split_block(kept, rules())
    assert not problem, kept
    assert tr.parse_block(block, rules())[0] == FIELDS, kept
    assert "Changed body" in rest
