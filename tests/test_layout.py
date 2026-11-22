"""Spec 0020 acceptance: layout check, and repair only behind a plan id."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from assay_wiki.contract.validate import load_schema, validate_payload
from assay_wiki.domain.repair import REPAIR_SCHEMA
from assay_wiki.modules.layout.module import _layout_check_command, _layout_repair_command
from tests.conftest import REPO_ROOT, module_of, request_for

SCHEMA_DIR = REPO_ROOT / "contracts"


def layout(chassis: Any) -> Any:
    """Return the layout module."""
    return module_of(chassis, "layout")


def marker(vault: Path, folder: str) -> Path:
    """The marker file that uniquely identifies one role folder."""
    return vault / folder / ".assay-wiki.json"


def make_markers(vault: Path) -> None:
    """Give both role folders the marker their role requires."""
    for folder, role in (("data", "durable"), ("var", "disposable")):
        (vault / folder).mkdir(parents=True, exist_ok=True)
        marker(vault, folder).write_text(
            json.dumps({"role": role, "kit_identity": "assay-wiki"}) + chr(10),
            encoding="utf-8",
        )


def repair_folder(vault: Path) -> Path:
    """The durable folder holding the repair records."""
    return vault / "data" / "layout" / "repairs"


def apply_plan(chassis: Any, vault: Path) -> Any:
    """Preview and apply in one step, as a host would."""
    plan = layout(chassis).preview()
    assert plan.kind in ("previewed", "nothing"), plan.codes
    return layout(chassis).apply(plan.plan_id, actor="alex")


def test_a_healthy_vault_checks_intact_with_zero_writes(chassis: Any, vault: Path) -> None:
    make_markers(vault)
    before = sorted(str(item.relative_to(vault)) for item in vault.rglob("*"))
    result = layout(chassis).check()
    assert result.kind == "intact", result.codes
    assert result.codes == ("LAYOUT_INTACT",)
    assert sorted(str(item.relative_to(vault)) for item in vault.rglob("*")) == before


def test_a_missing_marker_is_previewed_then_written(chassis: Any, vault: Path) -> None:
    make_markers(vault)
    marker(vault, "data").unlink()
    found = layout(chassis).check()
    assert found.kind == "findings"
    assert "LAYOUT_MARKER_MISSING" in found.codes
    assert [item["path"] for item in found.findings if item["code"] == "LAYOUT_MARKER_MISSING"] == [
        "data"
    ]
    plan = layout(chassis).preview()
    assert plan.kind == "previewed"
    assert plan.codes == ("LAYOUT_PLAN_PREVIEWED",)
    assert plan.actions == ("create_marker",)
    assert not marker(vault, "data").exists()
    applied = layout(chassis).apply(plan.plan_id, actor="alex")
    assert applied.kind == "repaired"
    assert applied.codes == ("LAYOUT_REPAIRED",)
    assert marker(vault, "data").is_file()
    assert layout(chassis).check().kind == "intact"
    records = sorted(repair_folder(vault).glob("*.json"))
    assert len(records) == 1
    payload = json.loads(records[0].read_text(encoding="utf-8"))
    assert validate_payload(payload, load_schema(SCHEMA_DIR, REPAIR_SCHEMA)) == ()
    assert payload["plan_id"] == plan.plan_id
    assert payload["actions"] == ["create_marker"]
    assert payload["actor"] == "alex"
    assert payload["before_fingerprint"] != payload["after_fingerprint"]


def test_a_missing_role_folder_is_created_and_the_second_pass_is_quiet(
    chassis: Any, vault: Path
) -> None:
    make_markers(vault)
    shutil.rmtree(vault / "var")
    plan = layout(chassis).preview()
    assert plan.actions == ("create_folder", "create_marker")
    applied = layout(chassis).apply(plan.plan_id, actor="alex")
    assert applied.kind == "repaired"
    assert marker(vault, "var").is_file()
    again = layout(chassis).preview()
    assert again.kind == "nothing"
    assert again.codes == ("LAYOUT_NOTHING_TO_REPAIR",)
    assert layout(chassis).apply(again.plan_id, actor="alex").kind == "nothing"


def test_a_uniquely_identified_candidate_is_adopted(chassis: Any, vault: Path) -> None:
    make_markers(vault)
    (vault / "data").rename(vault / "store")
    found = layout(chassis).check()
    assert "LAYOUT_ROLE_MISSING" in found.codes
    plan = layout(chassis).preview()
    assert plan.actions == ("adopt_candidate",)
    assert plan.paths == ("store",)
    applied = layout(chassis).apply(plan.plan_id, actor="alex")
    assert applied.kind == "repaired"
    assert (vault / "data" / ".assay-wiki.json").is_file()
    assert not (vault / "store").exists()
    assert layout(chassis).check().kind == "intact"


def test_two_candidates_stop_the_kit(chassis: Any, vault: Path) -> None:
    make_markers(vault)
    (vault / "data").rename(vault / "store")
    shutil.copytree(vault / "store", vault / "backup")
    found = layout(chassis).check()
    assert found.kind == "blocked"
    assert found.codes == ("LAYOUT_AMBIGUOUS_SOURCE",)
    plan = layout(chassis).preview()
    assert plan.kind == "blocked"
    assert not (vault / "data" / "layout").exists()


def test_a_foreign_marker_is_never_overwritten(chassis: Any, vault: Path) -> None:
    make_markers(vault)
    marker(vault, "var").write_text(
        json.dumps({"role": "durable", "kit_identity": "other-kit"}) + chr(10), encoding="utf-8"
    )
    found = layout(chassis).check()
    assert found.kind == "invalid"
    assert found.codes == ("LAYOUT_MARKER_FOREIGN",)
    assert layout(chassis).preview().kind == "refused"
    assert (
        json.loads(marker(vault, "var").read_text(encoding="utf-8"))["kit_identity"] == "other-kit"
    )


def test_knowledge_layers_stay_manual(chassis: Any, vault: Path) -> None:
    make_markers(vault)
    shutil.rmtree(vault / "wiki")
    found = layout(chassis).check()
    assert found.kind == "findings"
    assert "LAYOUT_LAYER_MISSING" in found.codes
    plan = layout(chassis).preview()
    assert "manual" in plan.manual
    assert (vault / "wiki").exists() is False
    applied = layout(chassis).apply(plan.plan_id, actor="alex")
    assert applied.kind == "nothing"
    assert not (vault / "wiki").exists()
    assert _layout_check_command(request_for(chassis)) == 11


def test_the_plan_id_is_consent(chassis: Any, vault: Path) -> None:
    make_markers(vault)
    marker(vault, "data").unlink()
    plan = layout(chassis).preview()
    stale = layout(chassis).apply("0" * 64, actor="alex")
    assert stale.kind == "stale"
    assert stale.codes == ("LAYOUT_PLAN_STALE",)
    assert not marker(vault, "data").exists()
    missing = layout(chassis).apply("", actor="alex")
    assert missing.kind == "refused"
    assert missing.codes == ("LAYOUT_PLAN_REQUIRED",)
    assert _layout_repair_command(request_for(chassis, apply_plan="0" * 64)) == 40
    assert _layout_repair_command(request_for(chassis, preview=True)) == 0
    assert marker(vault, "data").is_file() is False
    assert _layout_repair_command(request_for(chassis, apply_plan=plan.plan_id)) == 0
    assert marker(vault, "data").is_file()


def test_the_cli_answers_in_published_bands(chassis: Any, vault: Path) -> None:
    assert _layout_check_command(request_for(chassis)) == 11
    assert _layout_repair_command(request_for(chassis, preview=True)) == 0
    assert _layout_check_command(request_for(chassis)) == 11
    plan = layout(chassis).preview()
    assert _layout_repair_command(request_for(chassis, apply_plan=plan.plan_id)) == 0
    assert _layout_check_command(request_for(chassis)) == 0
    assert _layout_repair_command(request_for(chassis, preview=True)) == 10
