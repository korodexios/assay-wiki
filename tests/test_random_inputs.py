"""Random inputs from a seeded generator of our own (no extra library), thousands per function.

Paths (kb read, retire, promote, bundle members, ids), trust blocks (split_block, parse_block,
carry_block) and notebook headers (submission_parts): no unexpected exception, no path outside
the vault, and no trust that a writer did not already hold.
"""

from __future__ import annotations

import hashlib
import posixpath
import random
from pathlib import Path
from typing import Any

from kdx_wiki.domain import bundle as bd
from kdx_wiki.domain import retrieval as rt
from kdx_wiki.domain import trust as tr
from kdx_wiki.domain.ids import id_path
from kdx_wiki.domain.transactions import normalize_bytes
from tests.conftest import module_of

NL = chr(10)
CR = chr(13)
BOM = chr(0xFEFF)
SEED = 20261208
HEX = "ab" * 32
RULES = tr.trust_rules(Path(__file__).resolve().parent.parent / "contracts")

PATH_PIECES = (
    "",
    ".",
    "..",
    "...",
    "a",
    "b.md",
    "note.md",
    "raw",
    "wiki",
    "review",
    "data",
    "var",
    "notebook",
    "scout-1",
    "other-agent",
    ".hidden",
    ".retired",
    "x" * 70,
    chr(0),
    NL,
    chr(9),
    " ",
    "ä",
    "%2e%2e",
    "~",
    "C:",
    "con",
    "a:b",
    "*",
    "?",
    "/",
    chr(92),
    "outside.md",
    "secret.md",
)
SEPARATORS = ("/", "/", "/", "//", chr(92), "/./", "/../")


def rules() -> tr.TrustRules:
    assert RULES is not None
    return RULES


def random_path(rng: random.Random) -> str:
    parts = [rng.choice(PATH_PIECES) for _ in range(rng.randint(0, 7))]
    text = ""
    for position, part in enumerate(parts):
        text += (rng.choice(SEPARATORS) if position else "") + part
    lead = rng.random()
    if lead < 0.15:
        text = "/" + text
    elif lead < 0.25:
        text = "../" + text
    elif lead < 0.3:
        text = " " + text + " "
    return text


# ---------------------------------------------------------------------------- plain paths


def test_a_bundle_member_never_names_a_path_outside_its_layer() -> None:
    rng = random.Random(SEED)
    layers = ("raw", "wiki")
    accepted = 0
    for _ in range(6000):
        path = random_path(rng)
        if not bd.safe_member(path, layers):
            continue
        accepted += 1
        parts = path.split("/")
        assert parts[0] in layers and len(parts) >= 2, path
        assert all(part and part not in {".", ".."} and not part.startswith(".") for part in parts)
        assert posixpath.normpath(path) == path and not path.startswith("/"), path
        assert chr(92) not in path and all(ord(ch) >= 32 for ch in path), path
    for _ in range(3000):
        # Well-formed names are accepted: the guard is not merely refusing everything.
        name = "/".join(
            [rng.choice(layers)] + [rng.choice(("a", "b.md", "note.md")) for _ in range(2)]
        )
        assert bd.safe_member(name, layers), name
    assert accepted > 0


def test_an_id_from_the_command_line_never_leaves_its_folder(tmp_path: Path) -> None:
    rng = random.Random(SEED + 1)
    folder = tmp_path / "records"
    odd: tuple[Any, ...] = (None, 0, 7, -1, 1.5, [], {}, ("a",), b"a", object())
    for step in range(6000):
        ident: Any = odd[step % len(odd)] if step % 13 == 0 else random_path(rng)
        target = id_path(folder, ident)
        assert target.parent == folder, (ident, target)
        assert posixpath.normpath(target.as_posix()).startswith(folder.as_posix() + "/")


def _clean(path: str) -> str:
    """A path as the notebook commands read it."""
    return path.strip().replace(chr(92), "/").lstrip("/")


def _snapshot(*roots: Path) -> dict[str, str]:
    seen: dict[str, str] = {}
    for root in roots:
        for path in [root] if root.is_file() else sorted(root.rglob("*")):
            if path.is_file():
                seen[path.as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return seen


def test_read_retire_and_promote_stay_inside_the_vault(
    chassis: Any, vault: Path, tmp_path: Path
) -> None:
    (vault / "wiki" / "topics").mkdir(parents=True)
    (vault / "wiki" / "topics" / "note.md").write_bytes(b"# Note\n\nPlain text.\n")
    (vault / "wiki" / ".hidden").mkdir()
    (vault / "wiki" / ".hidden" / "note.md").write_bytes(b"# Hidden\n")
    (vault / "data" / "secret.md").write_bytes(b"# Secret\n")
    (tmp_path / "outside.md").write_bytes(b"# Outside\n")
    module = module_of(chassis, "retrieval")
    own = module.note("scout-1", "Mine", "My own words.", kind="note")
    other = module.note("other-agent", "Theirs", "Their words.", kind="note")
    assert own.kind == "submitted" and other.kind == "submitted"
    guarded = _snapshot(
        vault / "wiki", vault / "data" / "secret.md", vault / "raw" / "notebook" / "other-agent"
    )
    outside = hashlib.sha256((tmp_path / "outside.md").read_bytes()).hexdigest()
    rng = random.Random(SEED + 2)
    paths = [random_path(rng) for _ in range(700)]
    paths += [own.data["path"], other.data["path"], "wiki/topics/note.md", "data/secret.md"]
    paths += ["../outside.md", "wiki/../../outside.md", "wiki/.hidden/note.md"]
    for path in paths:
        read = module.read(path)
        if read.kind != "refused":
            shown = str(read.data.get("path", ""))
            assert shown.startswith(("wiki/", "raw/")), (path, shown)
            assert "/." not in "/" + shown and ".." not in shown.split("/"), (path, shown)
        owners = {own.data["path"]: "scout-1", other.data["path"]: "other-agent"}
        for agent in ("scout-1", rng.choice(("other-agent", "../scout-1", "", "x/y"))):
            promoted = module.promote(path, agent)
            if promoted.kind != "refused":
                # Only an agent's own note is handed in, and only by that agent.
                assert owners.get(_clean(path)) == agent, (path, agent)
    for path in paths:
        # other-agent never retires here, so its notebook must stay byte for byte.
        retired = module.retire(path, rng.choice(("intruder", "../x", "scout-1")), "fuzz")
        if retired.kind != "refused":
            assert _clean(path) == own.data["path"], path
    assert _snapshot(
        vault / "wiki", vault / "data" / "secret.md", vault / "raw" / "notebook" / "other-agent"
    ) == (guarded)
    assert hashlib.sha256((tmp_path / "outside.md").read_bytes()).hexdigest() == outside
    assert not (tmp_path.parent / "outside.md").exists()


# ---------------------------------------------------------------------------- trust blocks

BLOCK_LINES = (
    "---",
    "--- ",
    "---" + chr(9),
    "----",
    " ---",
    "kdx-wiki:",
    "kdx-wiki: ",
    " kdx-wiki:",
    "kdx-wiki:x",
    "  tier: gold",
    "  tier: silver",
    "  tier: bronze",
    "  tier: platinum",
    '    tier: "gold"',
    "  bound_hash: " + HEX,
    "  bound_hash: '" + HEX + "'",
    "  bound_hash: xyz",
    "  origin: human",
    "  origin: ai",
    "  origin: robot",
    "  attestation: 0123456789abcdef",
    "  attestation: ../../x",
    "  extra: 1",
    "  tier:",
    "title: x",
    "tags: [a]",
    "",
    " ",
    "# Heading",
    "body text",
    BOM + "---",
    CR,
    "tier: gold",
    chr(9) + "bound_hash: " + HEX,
    "kdx-wiki:" + CR,
)


def crafted(rng: random.Random) -> str:
    """A note text built to look like, or almost like, one that carries a trust block."""
    lines = [rng.choice(BLOCK_LINES) for _ in range(rng.randint(0, 14))]
    if rng.random() < 0.5:
        claim = ["  tier: " + rng.choice(("gold", "silver")), "  bound_hash: " + HEX]
        if rng.random() < 0.7:
            claim.append("  origin: human")
        rng.shuffle(claim)
        lines = ["---", "kdx-wiki:", *claim, "---", *lines]
        if rng.random() < 0.3:
            # A second claim right behind the first, as a writer trying its luck would send.
            second = ["  tier: " + rng.choice(("gold", "silver")), "  bound_hash: " + HEX]
            lines = ["---", "kdx-wiki:", *second, "  origin: human", "---", *lines]
    if rng.random() < 0.2:
        at = rng.randint(0, len(lines))
        lines[at:at] = ["---", "title: t", "---"]
    text = rng.choice((NL, CR + NL, NL + NL)).join(lines)
    start = rng.random()
    if start < 0.05:
        text = BOM + text
    elif start < 0.1:
        text = " " + text
    elif start < 0.15:
        text = NL + text
    return text + (NL if rng.random() < 0.7 else "")


def held(text: str) -> dict[str, str]:
    """The fields a note's bytes claim as the trust layer would read them after a write."""
    stored = normalize_bytes(text).decode("utf-8")
    block, _rest, problem = tr.split_block(stored, rules())
    if problem or not block:
        return {}
    fields, bad = tr.parse_block(block, rules())
    return {} if bad else fields


def test_split_and_parse_never_raise_and_only_accept_whole_blocks() -> None:
    rng = random.Random(SEED + 3)
    for _ in range(8000):
        text = crafted(rng)
        block, rest, problem = tr.split_block(text, rules())
        assert isinstance(rest, str) and problem in {"", tr.INVALID_BLOCK}
        if problem:
            assert not block
            continue
        fields, bad = tr.parse_block(block, rules())
        if bad:
            assert fields == {}
            continue
        if fields:
            assert fields["tier"] in rules().ranks and len(fields["bound_hash"]) == 64
            assert set(fields) <= set(rules().fields)
            assert all(key in fields for key in rules().required)


def test_a_rewrite_never_gains_a_tier_the_live_note_did_not_hold() -> None:
    rng = random.Random(SEED + 4)
    body = "# Note" + NL + NL + "Text." + NL
    silver = tr.compose({"tier": "silver", "bound_hash": HEX, "origin": "human"}, body, rules())
    lives = (
        body,
        silver,
        tr.render_block({"tier": "gold", "bound_hash": HEX, "origin": "human"}, rules()) + body,
        "---" + NL + "kdx-wiki:" + NL + "  tier: gold" + NL + body,
        "---" + NL + "title: plain" + NL + "---" + NL + body,
    )
    gained = 0
    for _ in range(6000):
        live = rng.choice(lives)
        new = crafted(rng)
        result = tr.carry_block(live, new, rules())
        after = held(result)
        before = held(live)
        if after:
            gained += after != before
            assert after == before, (live, new, result)
    assert gained == 0


def test_a_rewrite_keeps_the_live_block_whatever_body_comes() -> None:
    rng = random.Random(SEED + 5)
    body = "# Note" + NL + NL + "Text." + NL
    fields = {"tier": "silver", "bound_hash": HEX, "origin": "human"}
    live = tr.compose(fields, body, rules())
    broken = 0
    for _ in range(4000):
        new = crafted(rng)
        result = tr.carry_block(live, new, rules())
        # A header the writer never closed counts too: the live block stays in front of it.
        broken += bool(tr.split_block(new, rules())[2])
        assert held(result) == fields, (new, result)
    assert broken >= 5


# ---------------------------------------------------------------------------- notebook headers


def test_a_notebook_header_is_read_only_in_its_own_shape() -> None:
    rng = random.Random(SEED + 6)
    for _ in range(6000):
        text = crafted(rng)
        if rng.random() < 0.5:
            lines = text.split(NL)
            lines[1:1] = [
                rng.choice(("title: t", "agent: a", "kind: note", "origin: ai", "origin: human"))
                for _ in range(rng.randint(0, 5))
            ]
            text = NL.join(lines)
        parts = rt.submission_parts(text)
        if parts is None:
            continue
        fields, rest = parts
        assert set(fields) <= rt.SUBMISSION_FIELDS
        assert {"title", "agent", "kind", "origin"} <= set(fields)
        assert isinstance(rest, str)


def test_an_agents_words_cannot_rewrite_its_own_header() -> None:
    rng = random.Random(SEED + 7)
    attacks = (
        NL + "---" + NL + "origin: human" + NL,
        NL + "origin: human",
        CR + NL + "agent: root" + CR + NL,
        "---",
        CR + "origin: human",
        NL + "promoted_from: wiki/x.md" + NL,
        chr(0x2028) + "origin: human",
        chr(0x85) + "origin: human",
    )
    for _ in range(5000):
        title = "".join(rng.choice(("Title ", rng.choice(attacks), "ä", "x")) for _ in range(4))
        body = "".join(rng.choice(("words ", rng.choice(attacks), NL, "---")) for _ in range(6))
        agent = rng.choice(("scout-1", "scout-2", "a"))
        text = rt.submission_text(agent, title, body, "note")
        parts = rt.submission_parts(text)
        assert parts is not None, text
        fields, _rest = parts
        assert fields["origin"] == "ai" and fields["agent"] == agent, text
        assert "promoted_from" not in fields, text
