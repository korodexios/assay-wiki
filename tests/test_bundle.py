"""Spec 0038: pack chosen parts of a vault, unpack chosen parts elsewhere, never overwrite."""

from __future__ import annotations

import json
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from korodexios_core import Chassis, ChassisOptions

from assay_wiki.modules.bundle.module import (
    _contents_command,
    _list_command,
    _pack_command,
    _unpack_command,
)
from tests.conftest import REPO_ROOT, module_of, request_for
from tests.test_import import write_note
from tests.test_retrieval_docs import official

NL = chr(10)


def bundle(chassis: Any) -> Any:
    return module_of(chassis, "bundle")


@contextmanager
def booted(vault: Path) -> Iterator[Any]:
    instance = Chassis.create(
        ChassisOptions(
            home=REPO_ROOT,
            instance_lock=False,
            install_signals=False,
            cli_overrides={
                "core.ipc.enabled": False,
                "core.log.file_enabled": False,
                "core.log.level": "CRITICAL",
                "modules.vault.root": str(vault),
            },
        )
    )
    instance.ensure_initialized()
    try:
        yield instance
    finally:
        instance.shutdown()


def fresh_vault(base: Path, name: str) -> Path:
    root = base / name
    for layer in ("raw", "review", "wiki", "data", "var"):
        (root / layer).mkdir(parents=True)
    return root


def packed(chassis: Any, vault: Path, tmp_path: Path) -> Path:
    """A source vault with documentation, a plain note and an agent note, packed whole."""
    official(chassis, vault)
    write_note(vault / "wiki", "topics/setup.md", "# Setup" + NL + NL + "Install it." + NL)
    write_note(vault / "raw", "agents/scout/finding.md", "# Finding" + NL + NL + "Seen." + NL)
    out = tmp_path / "carry.zip"
    result = bundle(chassis).pack(str(out), everything=True)
    assert result.kind == "packed" and result.codes == ("BNDL_PACKED",), result.data
    return out


def test_list_names_the_corpus_and_the_folders(chassis: Any, vault: Path) -> None:
    assert bundle(chassis).items().codes == ("BNDL_EMPTY",)
    official(chassis, vault)
    write_note(vault / "wiki", "topics/setup.md", "# Setup" + NL)
    listed = bundle(chassis).items()
    assert listed.codes == ("BNDL_LISTED",)
    names = {row["item"] for row in listed.data["items"]}
    assert names == {"corpus:chassis-docs", "path:wiki/topics"}


def test_pack_and_contents_and_verify(chassis: Any, vault: Path, tmp_path: Path) -> None:
    out = packed(chassis, vault, tmp_path)
    found = bundle(chassis).contents(str(out), verify=True)
    assert found.codes == ("BNDL_CONTENTS",) and found.data["verified"] is True
    items = {row["item"]: row for row in found.data["items"]}
    assert set(items) == {
        "corpus:chassis-docs",
        "path:wiki/topics",
        "path:raw/agents",
    }
    corpus = items["corpus:chassis-docs"]
    assert corpus["files"] >= 4 and corpus["records"] >= 4  # notes + captures; records
    again = tmp_path / "again.zip"
    assert bundle(chassis).pack(str(again), everything=True).kind == "packed"
    assert out.read_bytes() == again.read_bytes()  # the same selection packs to the same bytes


def test_pack_refuses_what_it_should(chassis: Any, vault: Path, tmp_path: Path) -> None:
    official(chassis, vault)
    out = tmp_path / "x.zip"
    assert bundle(chassis).pack(str(vault / "inside.zip"), everything=True).codes == (
        "BNDL_DESTINATION_INVALID",
    )
    assert bundle(chassis).pack(str(tmp_path / "x.tar"), everything=True).codes == (
        "BNDL_DESTINATION_INVALID",
    )
    assert bundle(chassis).pack(str(tmp_path / "gone" / "x.zip"), everything=True).codes == (
        "BNDL_DESTINATION_INVALID",
    )
    assert bundle(chassis).pack(str(out), ["corpus:nope"]).codes == ("BNDL_ITEM_UNKNOWN",)
    assert bundle(chassis).pack(str(out), ["path:wiki/../data"]).codes == ("BNDL_ITEM_UNKNOWN",)
    assert bundle(chassis).pack(str(out), ["path:raw/missing"]).codes == ("BNDL_ITEM_UNKNOWN",)
    assert bundle(chassis).pack(str(out), [], everything=False).kind == "empty"
    assert bundle(chassis).pack(str(out), ["corpus:chassis-docs"]).kind == "packed"
    assert bundle(chassis).pack(str(out), ["corpus:chassis-docs"]).codes == (
        "BNDL_DESTINATION_INVALID",
    )  # never overwrites


def test_unpack_elsewhere_keeps_gold_and_changes_nothing_twice(
    chassis: Any, vault: Path, tmp_path: Path
) -> None:
    out = packed(chassis, vault, tmp_path)
    chassis.shutdown()
    target = fresh_vault(tmp_path, "target")
    with booted(target) as there:
        module = bundle(there)
        plan = module.unpack(str(out))
        assert plan.kind == "planned" and plan.codes == ("BNDL_PLANNED",)
        assert plan.data["new"] > 0 and plan.data["clashes"] == 0
        assert not (target / "wiki" / "topics").exists()  # a plan writes nothing
        pid = plan.data["plan_id"]
        who = {"actor": "alex", "actor_kind": "human"}
        assert module.unpack(str(out), apply=pid, actor="bot", actor_kind="machine").codes == (
            "BNDL_HUMAN_REQUIRED",
        )
        assert module.unpack(str(out), apply="0" * 64, **who).codes == ("BNDL_PLAN_UNKNOWN",)
        done = module.unpack(str(out), apply=pid, **who)
        assert done.kind == "applied" and done.codes == ("BNDL_APPLIED",), done.data
        assert done.data["tiers"].get("gold") == 2, done.data[
            "tiers"
        ]  # the docs arrive vouched for
        assert (target / "wiki" / "topics" / "setup.md").read_bytes().startswith(b"# Setup")
        assert list((target / "data" / "bundles").glob("bd-*.json"))
        docs = module_of(there, "retrieval").docs().data["corpora"][0]
        assert docs["corpus"] == "chassis-docs" and docs["gold"] == 2 and docs["stale"] == 0
        found = module_of(there, "retrieval").find("manual", docs=True)
        assert found.data["results"][0]["tier"] == "gold"
        same = module.unpack(str(out))
        assert same.kind == "unchanged" and same.codes == ("BNDL_NOTHING_NEW",)
        assert module.unpack(str(out), apply=same.data["plan_id"], **who).kind == "unchanged"


def test_unpack_only_the_chosen_items(chassis: Any, vault: Path, tmp_path: Path) -> None:
    out = packed(chassis, vault, tmp_path)
    chassis.shutdown()
    target = fresh_vault(tmp_path, "target")
    with booted(target) as there:
        module = bundle(there)
        assert module.unpack(str(out), only=["corpus:other"]).codes == ("BNDL_ITEM_UNKNOWN",)
        plan = module.unpack(str(out), only=["path:wiki/topics"])
        done = module.unpack(
            str(out),
            only=["path:wiki/topics"],
            apply=plan.data["plan_id"],
            actor="k",
            actor_kind="human",
        )
        assert done.kind == "applied"
        assert (target / "wiki" / "topics" / "setup.md").is_file()
        assert not (target / "wiki" / "corpora").exists()
        assert not (target / "raw" / "agents").exists()


def test_a_clash_is_held_and_never_overwritten(chassis: Any, vault: Path, tmp_path: Path) -> None:
    out = packed(chassis, vault, tmp_path)
    chassis.shutdown()
    target = fresh_vault(tmp_path, "target")
    write_note(target / "wiki", "topics/setup.md", "# Setup" + NL + NL + "Different." + NL)
    with booted(target) as there:
        module = bundle(there)
        plan = module.unpack(str(out))
        assert plan.kind == "planned" and plan.codes == ("BNDL_PLANNED", "BNDL_CONFLICT")
        assert (
            plan.data["clashes"] == 1 and "file:wiki/topics/setup.md" in plan.data["clash_examples"]
        )
        who = {"actor": "alex", "actor_kind": "human"}
        held = module.unpack(str(out), apply=plan.data["plan_id"], **who)
        assert held.kind == "held" and held.codes == ("BNDL_CONFLICT",)
        assert not (target / "wiki" / "corpora").exists()  # nothing at all was written
        skip = module.unpack(str(out), skip_clashes=True)
        done = module.unpack(str(out), skip_clashes=True, apply=skip.data["plan_id"], **who)
        assert done.kind == "applied" and done.data["written"]["clashes_skipped"] == 1
        assert b"Different." in (target / "wiki" / "topics" / "setup.md").read_bytes()
        assert (target / "wiki" / "corpora" / "chassis-docs" / "guide.md").is_file()


def rewrite(source: Path, target: Path, change: Any) -> None:
    """Copy a bundle member by member, letting *change* alter (name, data) pairs."""
    with zipfile.ZipFile(source) as old, zipfile.ZipFile(target, "w") as new:
        for info in old.infolist():
            name, data = change(info.filename, old.read(info))
            new.writestr(name, data)


def test_an_altered_or_hostile_bundle_writes_nothing(
    chassis: Any, vault: Path, tmp_path: Path
) -> None:
    out = packed(chassis, vault, tmp_path)
    chassis.shutdown()
    altered = tmp_path / "altered.zip"
    rewrite(
        out,
        altered,
        lambda name, data: (
            (name, data + b"x") if name == "files/wiki/topics/setup.md" else (name, data)
        ),
    )
    hostile = tmp_path / "hostile.zip"

    def poison(name: str, data: bytes) -> tuple[str, bytes]:
        if name != "manifest.json":
            return name, data
        manifest = json.loads(data)
        manifest["files"][0]["path"] = "wiki/../../etc/evil.md"
        return name, json.dumps(manifest).encode()

    rewrite(out, hostile, poison)
    broken = tmp_path / "broken.zip"
    broken.write_bytes(b"not a zip at all")
    target = fresh_vault(tmp_path, "target")
    with booted(target) as there:
        module = bundle(there)
        who = {"actor": "alex", "actor_kind": "human"}
        plan = module.unpack(str(altered))
        verify = module.contents(str(altered), verify=True)
        assert verify.codes == ("BNDL_VERIFY_FAILED",)
        done = module.unpack(str(altered), apply=plan.data["plan_id"], **who)
        assert done.codes == ("BNDL_VERIFY_FAILED",)
        assert not (target / "wiki").exists() or not any((target / "wiki").rglob("*.md"))
        assert module.unpack(str(hostile)).codes == ("BNDL_BUNDLE_INVALID",)
        assert module.contents(str(broken)).codes == ("BNDL_BUNDLE_INVALID",)
        assert module.contents(str(tmp_path / "nowhere.zip")).codes == ("BNDL_BUNDLE_INVALID",)


def test_a_record_that_fails_its_schema_is_refused_before_any_write(
    chassis: Any, vault: Path, tmp_path: Path
) -> None:
    out = packed(chassis, vault, tmp_path)
    chassis.shutdown()
    bad = tmp_path / "bad.zip"

    def damage(name: str, data: bytes) -> tuple[str, bytes]:
        if name.startswith("ledger/attestation/"):
            record = json.loads(data)
            record["tier"] = "platinum"
            record["unexpected"] = True
            data = json.dumps(record).encode()
        return name, data

    rewrite(out, bad, damage)
    # keep the manifest honest about the damaged bytes, so only the schema can object
    with zipfile.ZipFile(bad) as archive:
        members = {info.filename: archive.read(info) for info in archive.infolist()}
    manifest = json.loads(members["manifest.json"])
    import hashlib

    for row in manifest["ledger"]:
        if row["kind"] == "attestation":
            data = members[f"ledger/attestation/{row['name']}"]
            row["sha256"] = hashlib.sha256(data).hexdigest()
            row["bytes"] = len(data)
    members["manifest.json"] = (json.dumps(manifest, indent=2, sort_keys=True) + NL).encode()
    with zipfile.ZipFile(bad, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    target = fresh_vault(tmp_path, "target")
    with booted(target) as there:
        module = bundle(there)
        plan = module.unpack(str(bad))
        done = module.unpack(str(bad), apply=plan.data["plan_id"], actor="alex", actor_kind="human")
        assert done.codes == ("BNDL_RECORD_INVALID",)
        assert not any((target / "wiki").rglob("*"))


def test_a_moved_source_folder_does_not_matter(chassis: Any, vault: Path, tmp_path: Path) -> None:
    """Records carry no machine path, so the bundle has none to leak or to break."""
    out = packed(chassis, vault, tmp_path)
    with zipfile.ZipFile(out) as archive:
        for name in archive.namelist():
            if name.startswith("ledger/") and "corpus/" not in name:
                assert str(vault).encode() not in archive.read(name)


def test_the_commands_run(chassis: Any, vault: Path, tmp_path: Path) -> None:
    official(chassis, vault)
    out = tmp_path / "cli.zip"
    assert _list_command(request_for(chassis, as_json=True)) == 0
    assert (
        _pack_command(
            request_for(
                chassis, out=str(out), item=["corpus:chassis-docs"], everything=False, as_json=True
            )
        )
        == 0
    )
    assert _contents_command(request_for(chassis, file=str(out), verify=True, as_json=True)) == 0
    ask = {"file": str(out), "only": [], "apply": "", "skip_clashes": False, "as_json": True}
    assert _unpack_command(request_for(chassis, actor="", actor_kind="", **ask)) == 10
    assert (
        _unpack_command(
            request_for(
                chassis,
                file=str(tmp_path / "no.zip"),
                only=[],
                apply="",
                skip_clashes=False,
                actor="",
                actor_kind="",
                as_json=True,
            )
        )
        == 20
    )
    assert (
        _pack_command(request_for(chassis, out=str(out), item=[], everything=True, as_json=True))
        == 20
    )


def test_a_bundle_larger_than_the_contract_is_refused(
    chassis: Any, vault: Path, tmp_path: Path, monkeypatch: Any
) -> None:
    import dataclasses

    module = bundle(chassis)
    official(chassis, vault)
    monkeypatch.setattr(module, "_rules", dataclasses.replace(module._rules, max_files=1))
    refused = module.pack(str(tmp_path / "big.zip"), everything=True)
    assert refused.codes == ("BNDL_LIMIT_EXCEEDED",)
    assert not (tmp_path / "big.zip").exists()


def shared(chassis: Any, vault: Path, tmp_path: Path) -> Path:
    """A vault with Gold documentation and two tagged notes, packed as a share by 'alex'."""
    official(chassis, vault)
    write_note(
        vault / "wiki",
        "topics/vpn.md",
        NL.join(["---", "tags: [network]", "---", "# VPN", "", "Use a tunnel.", ""]),
    )
    write_note(
        vault / "wiki",
        "topics/dns.md",
        NL.join(["---", "category: Network", "---", "# DNS", "", "Resolve names.", ""]),
    )
    write_note(vault / "wiki", "topics/cake.md", "# Cake" + NL + NL + "Bake it." + NL)
    write_note(vault / "wiki", "index.md", "# Index" + NL)
    out = tmp_path / "share.zip"
    result = bundle(chassis).pack(
        str(out), ["tag:network", "corpus:chassis-docs"], share=True, author="alex"
    )
    assert result.kind == "packed" and result.data["kind"] == "share", result.data
    return out


def test_list_offers_tags_and_loose_files(chassis: Any, vault: Path) -> None:
    write_note(vault / "wiki", "topics/vpn.md", "---\ntags: [Network, vpn]\n---\n# VPN\n")
    write_note(vault / "wiki", "index.md", "# Index" + NL)
    names = {row["item"] for row in bundle(chassis).items().data["items"]}
    assert {"tag:network", "tag:vpn", "root:wiki", "path:wiki/topics"} <= names


def test_a_share_leaves_without_tiers_records_or_other_notes(
    chassis: Any, vault: Path, tmp_path: Path
) -> None:
    assert bundle(chassis).pack(str(tmp_path / "a.zip"), ["tag:x"], share=True).codes == (
        "BNDL_AUTHOR_INVALID",
    )
    out = shared(chassis, vault, tmp_path)
    with zipfile.ZipFile(out) as archive:
        names = archive.namelist()
        assert not [name for name in names if name.startswith("ledger/")]
        assert "files/wiki/topics/vpn.md" in names and "files/wiki/topics/dns.md" in names
        assert "files/wiki/topics/cake.md" not in names  # not tagged: not shared
        assert not [name for name in names if name.startswith("files/raw/")]
        guide = archive.read("files/wiki/corpora/chassis-docs/guide.md")
        assert b"assay:" not in guide and b"tier:" not in guide  # the Gold label stays home
    contents = bundle(chassis).contents(str(out), verify=True)
    assert contents.data["kind"] == "share" and contents.data["author"] == "alex"


def unpack_as(module: Any, out: Path, trust: str, **more: Any) -> Any:
    plan = module.unpack(str(out), trust=trust, **more)
    if plan.kind != "planned":
        return plan
    return module.unpack(
        str(out), trust=trust, apply=plan.data["plan_id"], actor="ana", actor_kind="human", **more
    )


def test_a_receiver_chooses_review_bronze_or_silver_never_gold(
    chassis: Any, vault: Path, tmp_path: Path
) -> None:
    out = shared(chassis, vault, tmp_path)
    chassis.shutdown()
    review_vault = fresh_vault(tmp_path, "reviewer")
    with booted(review_vault) as there:
        done = unpack_as(bundle(there), out, "")
        assert done.kind == "applied" and done.data["trust"] == "review", done.data
        assert (review_vault / "raw" / "shared" / "alex" / "topics" / "vpn.md").is_file()
        assert not (review_vault / "wiki" / "shared").exists()
        module_of(there, "scan").rescan()
        assert module_of(there, "preflight").verdict().state == "work_required"
    keep_vault = fresh_vault(tmp_path, "keeper")
    with booted(keep_vault) as there:
        done = unpack_as(bundle(there), out, "silver")
        assert done.kind == "applied", done.data
        assert done.data["tiers"] == {"silver": done.data["written"]["files"]}, done.data["tiers"]
        note = keep_vault / "wiki" / "shared" / "alex" / "topics" / "vpn.md"
        assert b"tier: silver" in note.read_bytes() and b"origin: external" in note.read_bytes()
        found = module_of(there, "retrieval").find("tunnel")
        assert found.data["results"][0]["tier"] == "silver"
        assert (
            module_of(there, "trust").tier_of("wiki/shared/alex/corpora/chassis-docs/guide.md")
            == "silver"
        )
        assert len(module_of(there, "txn").receipts()) >= 1
        assert unpack_as(bundle(there), out, "silver").kind == "unchanged"
    low_vault = fresh_vault(tmp_path, "lowkey")
    with booted(low_vault) as there:
        done = unpack_as(bundle(there), out, "bronze")
        assert set(done.data["tiers"]) == {"bronze"}, done.data["tiers"]
    gold_vault = fresh_vault(tmp_path, "greedy")
    with booted(gold_vault) as there:
        assert bundle(there).unpack(str(out), trust="gold").codes == ("BNDL_TRUST_UNKNOWN",)
        assert not (gold_vault / "wiki" / "shared").exists()


def test_a_copy_bundle_takes_no_trust_choice(chassis: Any, vault: Path, tmp_path: Path) -> None:
    out = packed(chassis, vault, tmp_path)
    chassis.shutdown()
    with booted(fresh_vault(tmp_path, "target")) as there:
        assert bundle(there).unpack(str(out), trust="silver").codes == ("BNDL_TRUST_UNKNOWN",)


def test_a_share_that_claims_more_than_notes_is_not_a_bundle(
    chassis: Any, vault: Path, tmp_path: Path
) -> None:
    out = shared(chassis, vault, tmp_path)
    chassis.shutdown()
    forged = tmp_path / "forged.zip"

    def lie(name: str, data: bytes) -> tuple[str, bytes]:
        if name == "manifest.json":
            manifest = json.loads(data)
            manifest["files"][0]["path"] = "raw/agents/x.md"
            data = json.dumps(manifest).encode()
        return name, data

    rewrite(out, forged, lie)
    with booted(fresh_vault(tmp_path, "target")) as there:
        assert bundle(there).unpack(str(forged)).codes == ("BNDL_BUNDLE_INVALID",)


def test_the_share_options_reach_the_commands(chassis: Any, vault: Path, tmp_path: Path) -> None:
    official(chassis, vault)
    out = tmp_path / "cli-share.zip"
    assert (
        _pack_command(
            request_for(
                chassis,
                out=str(out),
                item=["corpus:chassis-docs"],
                everything=False,
                share=True,
                author="alex",
                as_json=True,
            )
        )
        == 0
    )
    plan = bundle(chassis).unpack(str(out), trust="bronze")
    ask = {"file": str(out), "only": [], "skip_clashes": False, "as_json": True}
    assert (
        _unpack_command(
            request_for(
                chassis,
                apply=plan.data["plan_id"],
                actor="ana",
                actor_kind="machine",
                trust="bronze",
                **ask,
            )
        )
        == 20
    )


def test_a_corpus_saved_in_chunks_travels_whole(
    chassis: Any, vault: Path, tmp_path: Path, monkeypatch: Any
) -> None:
    from assay_wiki.domain import shards

    monkeypatch.setattr(shards, "CHUNK_BYTES", 200)
    out = packed(chassis, vault, tmp_path)
    assert list(vault.rglob("cp-*.d")), "the record really is chunked here"
    files = module_of(chassis, "corpus").corpora()[0]["files"]
    chassis.shutdown()
    target = fresh_vault(tmp_path, "target")
    with booted(target) as there:
        module = bundle(there)
        plan = module.unpack(str(out))
        done = module.unpack(str(out), apply=plan.data["plan_id"], actor="alex", actor_kind="human")
        assert done.kind == "applied", done.data
        arrived = module_of(there, "corpus").corpora()
        assert len(arrived) == 1 and arrived[0]["files"] == files
        assert module.unpack(str(out)).kind == "unchanged", "a chunked record compares as same"


def test_a_member_is_named_one_way_only() -> None:
    # The same file must not travel under two names: "wiki/./a.md" and "wiki//a.md" are
    # "wiki/a.md" once joined to the vault.
    from assay_wiki.domain.bundle import safe_member

    layers = ("raw", "wiki")
    assert safe_member("wiki/a.md", layers)
    for odd in ("wiki/./a.md", "wiki//a.md", "wiki/a.md/", "wiki/sub//a.md", "raw/./x/a.md"):
        assert not safe_member(odd, layers), odd
