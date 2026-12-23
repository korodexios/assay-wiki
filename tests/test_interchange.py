"""M12a: interchange — export-only knowledge, provenance, and a redacted support document."""

from __future__ import annotations

import contextlib
import hashlib
import json
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

from kdx_core import Chassis, ChassisOptions

from assay_wiki.modules.interchange.module import (
    _interchange_exports_command,
    _interchange_knowledge_command,
    _interchange_provenance_command,
    _interchange_status_command,
    _interchange_support_command,
)
from tests.conftest import REPO_ROOT, module_of, request_for, with_suppressed_errors

NL = chr(10)


@contextlib.contextmanager
def interchange_chassis(vault: Path, dest: Path | None = None) -> Iterator[Any]:
    """Boot the chassis with the dormant interchange layer awake."""
    overrides = {
        "core.ipc.enabled": False,
        "core.log.file_enabled": False,
        "core.log.level": "CRITICAL",
        "modules.vault.root": str(vault),
        "modules.interchange.enabled": True,
    }
    instance = Chassis.create(
        ChassisOptions(
            home=REPO_ROOT,
            instance_lock=False,
            install_signals=False,
            cli_overrides=overrides,
        )
    )
    instance.ensure_initialized()
    try:
        yield instance
    finally:
        with_suppressed_errors(lambda: instance.shutdown())


def interchange(chassis: Any) -> Any:
    return module_of(chassis, "interchange")


def trust(chassis: Any) -> Any:
    return module_of(chassis, "trust")


def note(vault: Path, rel: str, title: str, text: str) -> Path:
    """Write one knowledge note with no tier of its own."""
    path = vault / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# " + title + NL + NL + text + NL, encoding="utf-8")
    return path


def corpus(vault: Path) -> None:
    """Three notes, two of them tiered through the ordinary trust path."""
    note(vault, "wiki/topics/alpha.md", "Alpha", "First knowledge note.")
    note(vault, "wiki/topics/beta.md", "Beta", "Second knowledge note.")
    note(vault, "wiki/inbox/gamma.md", "Gamma", "Third knowledge note.")


def tiered(chassis: Any, vault: Path) -> None:
    """Raise two notes through Review-free trust changes: one silver, one gold."""
    corpus(vault)
    trust(chassis).change("wiki/topics/alpha.md", "silver", actor="alex", actor_kind="human")
    plan = trust(chassis).attest(["wiki/topics/beta.md"], tier="gold", actor="alex")
    applied = trust(chassis).apply_attestation(plan.plan_id, tier="gold", actor="alex")
    assert applied.kind == "recorded", applied.codes


def edit(vault: Path, rel: str, text: str) -> Path:
    """Rewrite a note's body, keeping its front matter and title."""
    path = vault / rel
    current = path.read_text(encoding="utf-8")
    head = ""
    if current.startswith("---" + NL):
        end = current.index(NL + "---" + NL, 3) + len(NL + "---" + NL)
        head = current[:end]
    title = next(line for line in current.split(NL) if line.startswith("# "))
    path.write_text(head + title + NL + NL + text + NL, encoding="utf-8")
    return path


def records(vault: Path) -> list[dict[str, Any]]:
    """The durable export ledger."""
    folder = vault / "data/interchange/exports"
    if not folder.is_dir():
        return []
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("ix-*.json"))]


def wiki_hashes(vault: Path) -> dict[str, str]:
    """The bytes of every knowledge note."""
    root = vault / "wiki"
    return {
        str(p.relative_to(vault)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*.md"))
    }


def test_a_preview_names_the_plan_and_writes_nothing(vault: Path, tmp_path: Path) -> None:
    with interchange_chassis(vault) as instance:
        tiered(chassis=instance, vault=vault)
        before = wiki_hashes(vault)
        result = interchange(instance).export("knowledge", dest=str(tmp_path / "out"))
        assert result.kind == "previewed", result.codes
        assert "INTX_PREVIEW" in result.codes
        assert result.data["counts"]["notes"] == 3
        assert result.data["counts"]["gold"] == 1
        assert result.data["counts"]["silver"] == 1
        assert result.data["counts"]["bronze"] == 1
        assert not (tmp_path / "out").exists()
        assert records(vault) == []
        assert wiki_hashes(vault) == before
        assert (
            _interchange_knowledge_command(
                request_for(instance, dest=str(tmp_path / "out"), as_json=True)
            )
            == 31
        )


def test_the_exact_plan_id_writes_outside_the_vault_and_records_it(
    vault: Path, tmp_path: Path
) -> None:
    with interchange_chassis(vault) as instance:
        tiered(chassis=instance, vault=vault)
        before = wiki_hashes(vault)
        preview = interchange(instance).export("knowledge", dest=str(tmp_path / "out"))
        written = interchange(instance).export(
            "knowledge", dest=str(tmp_path / "out"), plan_id=preview.plan_id
        )
        assert written.kind == "written", written.codes
        assert written.codes == ("INTX_EXPORTED",)
        out = tmp_path / "out"
        manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["kind"] == "knowledge"
        assert len(manifest["notes"]) == 3
        assert (out / "knowledge" / "topics" / "alpha.md").is_file()
        assert (out / "knowledge" / "inbox" / "gamma.md").is_file()
        assert (out / "knowledge" / "topics" / "alpha.md").read_bytes() == (
            vault / "wiki/topics/alpha.md"
        ).read_bytes()
        assert wiki_hashes(vault) == before
        record = records(vault)[0]
        assert record["state"] == "written"
        assert record["export_id"] == preview.plan_id
        assert record["counts"]["notes"] == 3
        assert _interchange_exports_command(request_for(instance, as_json=True)) == 0


def test_a_destination_inside_the_vault_is_refused(vault: Path) -> None:
    with interchange_chassis(vault) as instance:
        tiered(chassis=instance, vault=vault)
        inside = interchange(instance).export("knowledge", dest=str(vault / "export"))
        assert inside.kind == "refused"
        assert inside.codes == ("INTX_DESTINATION_INSIDE",)
        missing = interchange(instance).export("knowledge", dest="")
        assert missing.kind == "refused"
        assert missing.codes == ("INTX_DESTINATION_REQUIRED",)
        assert records(vault) == []
        assert not (vault / "export").exists()
        assert (
            _interchange_knowledge_command(
                request_for(instance, dest=str(vault / "export"), as_json=True)
            )
            == 20
        )


def test_a_plan_goes_stale_when_the_knowledge_layer_moves(vault: Path, tmp_path: Path) -> None:
    with interchange_chassis(vault) as instance:
        tiered(chassis=instance, vault=vault)
        preview = interchange(instance).export("knowledge", dest=str(tmp_path / "out"))
        note(vault, "wiki/topics/beta.md", "Beta", "A human rewrote this note.")
        written = interchange(instance).export(
            "knowledge", dest=str(tmp_path / "out"), plan_id=preview.plan_id
        )
        assert written.kind == "stale"
        assert written.codes == ("INTX_STALE",)
        assert not (tmp_path / "out").exists()
        assert records(vault) == []
        assert (
            _interchange_knowledge_command(
                request_for(
                    instance, dest=str(tmp_path / "out"), plan_id=preview.plan_id, as_json=True
                )
            )
            == 40
        )


def test_presenting_the_plan_again_is_a_replay(vault: Path, tmp_path: Path) -> None:
    with interchange_chassis(vault) as instance:
        tiered(chassis=instance, vault=vault)
        preview = interchange(instance).export("knowledge", dest=str(tmp_path / "out"))
        first = interchange(instance).export(
            "knowledge", dest=str(tmp_path / "out"), plan_id=preview.plan_id
        )
        body = (tmp_path / "out" / "knowledge" / "topics" / "alpha.md").read_bytes()
        again = interchange(instance).export(
            "knowledge", dest=str(tmp_path / "out"), plan_id=preview.plan_id
        )
        assert again.kind == "replayed"
        assert again.codes == ("INTX_REPLAYED",)
        assert first.data["export_id"] == again.data["export_id"]
        assert (tmp_path / "out" / "knowledge" / "topics" / "alpha.md").read_bytes() == body
        assert len(records(vault)) == 1
        assert (
            _interchange_knowledge_command(
                request_for(
                    instance, dest=str(tmp_path / "out"), plan_id=preview.plan_id, as_json=True
                )
            )
            == 10
        )


def test_the_provenance_export_carries_the_four_legs_separately(
    vault: Path, tmp_path: Path
) -> None:
    with interchange_chassis(vault) as instance:
        tiered(chassis=instance, vault=vault)
        preview = interchange(instance).export("provenance", dest=str(tmp_path / "prov"))
        written = interchange(instance).export(
            "provenance", dest=str(tmp_path / "prov"), plan_id=preview.plan_id
        )
        assert written.kind == "written", written.codes
        document = json.loads((tmp_path / "prov" / "provenance.json").read_text(encoding="utf-8"))
        rows = {str(row["path"]): row for row in document["notes"]}
        assert rows["wiki/topics/beta.md"]["tier"] == "gold"
        assert rows["wiki/topics/beta.md"]["tier_state"] == "current"
        assert rows["wiki/topics/alpha.md"]["tier"] == "silver"
        assert rows["wiki/inbox/gamma.md"]["tier"] == "bronze"
        assert rows["wiki/inbox/gamma.md"]["origin"] == "unknown"
        for row in rows.values():
            assert set(row) >= {
                "path",
                "hash",
                "tier",
                "tier_state",
                "origin",
                "sources",
                "verification",
                "ledger",
            }
        assert (
            _interchange_provenance_command(
                request_for(instance, dest=str(tmp_path / "prov"), as_json=True)
            )
            == 10
        )


def test_a_stale_tier_is_exported_as_stale(vault: Path, tmp_path: Path) -> None:
    with interchange_chassis(vault) as instance:
        tiered(chassis=instance, vault=vault)
        edit(vault, "wiki/topics/beta.md", "Edited after the attestation.")
        preview = interchange(instance).export("provenance", dest=str(tmp_path / "prov"))
        written = interchange(instance).export(
            "provenance", dest=str(tmp_path / "prov"), plan_id=preview.plan_id
        )
        assert written.kind == "written", written.codes
        document = json.loads((tmp_path / "prov" / "provenance.json").read_text(encoding="utf-8"))
        rows = {str(row["path"]): row for row in document["notes"]}
        assert rows["wiki/topics/beta.md"]["tier"] == "gold"
        assert rows["wiki/topics/beta.md"]["tier_state"] == "stale"
        assert written.data["counts"]["stale_tiers"] == 1


def test_the_support_document_is_redacted_by_construction(vault: Path, tmp_path: Path) -> None:
    with interchange_chassis(vault) as instance:
        tiered(chassis=instance, vault=vault)
        support = interchange(instance).support()
        assert support.kind == "shown", support.codes
        assert "INTX_REDACTED" in support.codes
        document = support.data["document"]
        text = json.dumps(document, sort_keys=True)
        assert str(vault) not in text
        for rel in ("wiki/topics/alpha.md", "wiki/topics/beta.md", "wiki/inbox/gamma.md"):
            assert '"' + rel + '"' not in text
        for key in ("body", "text", "excerpt", "secret", "token"):
            assert '"' + key + '"' not in text
        assert document["notes_by_tier"]["gold"] == 1
        assert document["notes_by_tier"]["bronze"] == 1
        assert len(document["contract_bundle"]) == 64
        assert document["stamps"]["kit"]
        written = interchange(instance).support(dest=str(tmp_path / "sup"))
        assert written.kind == "written"
        on_disk = json.loads((tmp_path / "sup" / "support.json").read_text(encoding="utf-8"))
        assert on_disk["notes_by_tier"] == document["notes_by_tier"]
        assert (
            _interchange_support_command(
                request_for(instance, dest=str(tmp_path / "sup"), as_json=True)
            )
            == 10
        )


def test_an_empty_knowledge_layer_exports_nothing(vault: Path, tmp_path: Path) -> None:
    with interchange_chassis(vault) as instance:
        empty = interchange(instance).export("knowledge", dest=str(tmp_path / "out"))
        assert empty.kind == "empty"
        assert empty.codes == ("INTX_EMPTY",)
        assert not (tmp_path / "out").exists()
        assert _interchange_status_command(request_for(instance, as_json=True)) == 10


def test_a_pinned_bound_refuses_the_write(vault: Path, tmp_path: Path) -> None:
    with interchange_chassis(vault) as instance:
        corpus(vault)
        module = interchange(instance)
        rules = module.rules()
        assert rules is not None
        module.set_rules(replace(rules, max_notes=2))
        preview = module.export("knowledge", dest=str(tmp_path / "out"))
        assert preview.kind == "refused"
        assert preview.codes == ("INTX_LIMIT_EXCEEDED",)
        assert not (tmp_path / "out").exists()
        assert records(vault) == []


def test_a_disabled_interchange_layer_does_zero_work(chassis: Any, vault: Path) -> None:
    assert chassis.registry.get("interchange") is None
    assert "interchange" not in chassis.registry.names()
    corpus(vault)
    chassis.start()
    assert chassis.run_once() == 0
    assert not (vault / "data/interchange").exists()


def test_a_broken_export_record_is_a_contract_failure(vault: Path, tmp_path: Path) -> None:
    with interchange_chassis(vault) as instance:
        tiered(chassis=instance, vault=vault)
        preview = interchange(instance).export("knowledge", dest=str(tmp_path / "out"))
        interchange(instance).export(
            "knowledge", dest=str(tmp_path / "out"), plan_id=preview.plan_id
        )
        path = next(iter(sorted((vault / "data/interchange/exports").glob("ix-*.json"))))
        payload = json.loads(path.read_text(encoding="utf-8"))
        del payload["counts"]
        path.write_text(json.dumps(payload), encoding="utf-8")
        assert interchange(instance).broken() == (path.name,)
        assert _interchange_status_command(request_for(instance, as_json=True)) == 20
        assert _interchange_exports_command(request_for(instance, as_json=True)) == 20
        errors = [
            check
            for check in interchange(instance).diagnostics()
            if check.severity.value == "error"
        ]
        assert [check.name for check in errors] == ["interchange-records"]
