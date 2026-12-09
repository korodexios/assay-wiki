"""M8c: upgrades traverse declared edges only, behind a plan id, with hash-checked rollback."""

from __future__ import annotations

import contextlib
import hashlib
import json
from pathlib import Path
from typing import Any

from assay_wiki.domain import upgrade as up
from assay_wiki.modules.layout.module import _layout_rollback_command, _layout_upgrade_command
from tests.conftest import REPO_ROOT, request_for


def layout(chassis: Any) -> Any:
    from tests.conftest import module_of

    return module_of(chassis, "layout")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def record(chassis: Any, vault: Path, rel: str, payload: dict[str, Any]) -> Path:
    path = vault / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + chr(10), encoding="utf-8")
    return path


def baseline(chassis: Any, vault: Path, files: list[tuple[str, str]]) -> None:
    """Record what the kit last wrote, so a later upgrade can tell an edit from a copy."""
    rules = up.migration_rules(layout(chassis).contract())
    entries = [
        {"path": path, "action": "apply", "before_hash": digest, "after_hash": digest}
        for path, digest in files
    ]
    made = up.new_upgrade(
        plan_id="0" * 64,
        edge="0->1",
        actions=("apply",),
        files=entries,
        collisions=(),
        actor="alex",
    )
    schema = up.load_upgrade_schema(REPO_ROOT / "contracts")
    up.save_upgrade(up.upgrade_folder(vault, rules), made, schema)
    for path, _ in files:
        up.write_snapshot(
            vault,
            rules,
            str(made["upgrade_id"]),
            path,
            "post",
            (vault / path).read_bytes(),
        )


def state(vault: Path, version: str) -> None:
    (vault / "data" / "state.json").write_text(
        json.dumps(
            {
                "schema_version": "1",
                "vault_version": version,
                "kit_identity": "assay-wiki",
                "stamps": {
                    "kit": "0.2.4",
                    "schema": "1",
                    "protocol": "1",
                    "policy": "1",
                },
            },
            indent=2,
            sort_keys=True,
        )
        + chr(10),
        encoding="utf-8",
    )


def durable_files(vault: Path) -> dict[str, str]:
    found: dict[str, str] = {}
    for path in sorted((vault / "data").rglob("*.json")):
        if path.parent.name == "upgrades":
            continue
        found[path.relative_to(vault).as_posix()] = digest(path.read_bytes())
    return found


def test_an_unrecorded_vault_adopts_version_one(chassis: Any, vault: Path) -> Any:
    before = up.tree_hashes(vault)
    plan = layout(chassis).upgrade()
    assert plan.kind == "previewed"
    assert "UPGRADE_STATE_MISSING" in plan.codes
    assert "UPGRADE_PLAN_PREVIEWED" in plan.codes
    assert plan.edge == "0->1"
    assert "write_state" in plan.actions
    assert len(plan.plan_id) == 64
    assert up.tree_hashes(vault) == before, "a preview writes nothing"

    applied = layout(chassis).apply_upgrade(plan.plan_id, actor="alex")
    assert applied.kind == "applied"
    assert "UPGRADE_APPLIED" in applied.codes
    assert "UPGRADE_SNAPSHOT_RECORDED" in applied.codes
    assert applied.upgrade_id.startswith("up-")
    assert json.loads((vault / "data" / "state.json").read_text())["vault_version"] == "1"
    assert (vault / "var" / "upgrades" / applied.upgrade_id).is_dir()

    again = layout(chassis).upgrade()
    assert again.kind == "nothing"
    assert "UPGRADE_NOTHING_TO_DO" in again.codes
    assert _layout_upgrade_command(request_for(chassis)) == 10


def test_no_declared_edge_stops_the_kit(chassis: Any, vault: Path) -> None:
    state(vault, "9")
    plan = layout(chassis).upgrade()
    assert plan.kind == "refused"
    assert "UPGRADE_EDGE_UNDECLARED" in plan.codes
    assert _layout_upgrade_command(request_for(chassis)) == 20
    assert (
        not list((vault / "data" / "upgrades").glob("*.json"))
        if (vault / "data" / "upgrades").exists()
        else True
    )


def test_an_unedited_record_is_applied(chassis: Any, vault: Path) -> None:
    path = record(chassis, vault, "data/notes/index.json", {"entries": ["a"], "fingerprint": "f"})
    baseline(chassis, vault, [(path.relative_to(vault).as_posix(), digest(path.read_bytes()))])
    plan = layout(chassis).upgrade()
    by_path = {str(item["path"]): item for item in plan.files}
    assert by_path["data/notes/index.json"]["action"] == "apply"

    applied = layout(chassis).apply_upgrade(plan.plan_id, actor="alex")
    assert applied.kind == "applied"
    written = json.loads(path.read_text(encoding="utf-8"))
    assert written["schema_version"] == "1"
    assert written["entries"] == ["a"]
    assert applied.files["data/notes/index.json"]["after_hash"] == digest(path.read_bytes())


def test_a_disjoint_edit_is_merged(chassis: Any, vault: Path) -> None:
    path = record(chassis, vault, "data/notes/index.json", {"entries": ["a"], "fingerprint": "f"})
    baseline(chassis, vault, [(path.relative_to(vault).as_posix(), digest(path.read_bytes()))])
    record(chassis, vault, "data/notes/index.json", {"entries": ["a", "b"], "fingerprint": "f"})
    plan = layout(chassis).upgrade()
    by_path = {str(item["path"]): item for item in plan.files}
    assert by_path["data/notes/index.json"]["action"] == "merge"

    applied = layout(chassis).apply_upgrade(plan.plan_id, actor="alex")
    assert applied.kind == "applied"
    assert "UPGRADE_MERGE_KEPT" in applied.codes
    written = json.loads(path.read_text(encoding="utf-8"))
    assert written["entries"] == ["a", "b"], "the human edit is kept"
    assert written["schema_version"] == "1", "the migration field is kept"


def test_an_overlapping_edit_becomes_a_review_case(chassis: Any, vault: Path) -> None:
    path = record(
        chassis, vault, "data/notes/index.json", {"entries": ["a"], "schema_version": "1"}
    )
    baseline(chassis, vault, [(path.relative_to(vault).as_posix(), digest(path.read_bytes()))])
    record(chassis, vault, "data/notes/index.json", {"entries": ["a"], "schema_version": "0"})
    untouched = digest(path.read_bytes())
    plan = layout(chassis).upgrade()
    by_path = {str(item["path"]): item for item in plan.files}
    assert by_path["data/notes/index.json"]["action"] == "collision"

    applied = layout(chassis).apply_upgrade(plan.plan_id, actor="alex")
    assert applied.kind == "collisions"
    assert "UPGRADE_COLLISION_QUEUED" in applied.codes
    assert digest(path.read_bytes()) == untouched, "a collision leaves the human bytes alone"
    assert _layout_upgrade_command(request_for(chassis)) == 31

    from tests.conftest import module_of

    cases = [item for item in module_of(chassis, "review").cases() if item.kind == "upgrade_merge"]
    assert len(cases) == 1
    assert cases[0].target == "data/notes/index.json"


def test_captured_material_is_never_rewritten(chassis: Any, vault: Path) -> None:
    (vault / "raw").mkdir(parents=True, exist_ok=True)
    note = vault / "raw" / "note.md"
    note.write_text(
        "# Mine" + chr(10) + chr(10) + "Edited by hand after the kit wrote it." + chr(10),
        encoding="utf-8",
    )
    kept = digest(note.read_bytes())
    plan = layout(chassis).upgrade()
    by_path = {str(item["path"]): item for item in plan.files}
    assert by_path["raw/note.md"]["action"] == "keep"
    applied = layout(chassis).apply_upgrade(plan.plan_id, actor="alex")
    assert applied.kind == "applied"
    assert digest(note.read_bytes()) == kept


def test_rollback_is_hash_checked(chassis: Any, vault: Path) -> None:
    path = record(chassis, vault, "data/notes/index.json", {"entries": ["a"], "fingerprint": "f"})
    before = digest(path.read_bytes())
    plan = layout(chassis).upgrade()
    applied = layout(chassis).apply_upgrade(plan.plan_id, actor="alex")
    assert applied.kind == "applied"
    assert digest(path.read_bytes()) != before

    rolled = layout(chassis).rollback(upgrade_id=applied.upgrade_id)
    assert rolled.kind == "previewed"
    assert "UPGRADE_ROLLBACK_PREVIEWED" in rolled.codes
    done = layout(chassis).apply_rollback(
        rolled.plan_id, upgrade_id=applied.upgrade_id, actor="alex"
    )
    assert done.kind == "applied"
    assert "UPGRADE_ROLLBACK_APPLIED" in done.codes
    assert digest(path.read_bytes()) == before
    refused = layout(chassis).apply_upgrade(plan.plan_id, actor="alex")
    assert refused.kind == "stale", "the vault moved, so the old plan id is refused"
    replay = layout(chassis).upgrade()
    assert replay.kind == "previewed"
    assert "data/notes/index.json" in {str(item["path"]) for item in replay.files}
    again = layout(chassis).apply_upgrade(replay.plan_id, actor="alex")
    assert again.kind == "applied"
    assert digest(path.read_bytes()) != before
    rolled_again = layout(chassis).rollback(upgrade_id=again.upgrade_id)
    assert rolled_again.kind == "previewed"

    path.write_text(path.read_text(encoding="utf-8") + chr(10), encoding="utf-8")
    moved = layout(chassis).rollback(upgrade_id=applied.upgrade_id)
    assert moved.kind == "mismatch"
    assert moved.codes == ("UPGRADE_ROLLBACK_HASH_MISMATCH",)
    assert _layout_rollback_command(request_for(chassis, upgrade=applied.upgrade_id)) == 41


def test_retry_is_idempotent(chassis: Any, vault: Path) -> None:
    plan = layout(chassis).upgrade()
    first = layout(chassis).apply_upgrade(plan.plan_id, actor="alex")
    assert first.kind == "applied"
    files = durable_files(vault)
    second = layout(chassis).apply_upgrade(plan.plan_id, actor="alex")
    assert second.kind == "nothing"
    assert second.codes == ("UPGRADE_NOTHING_TO_DO",)
    assert durable_files(vault) == files
    assert len(list((vault / "data" / "upgrades").glob("*.json"))) == 1
    assert layout(chassis).apply_upgrade("0" * 64, actor="alex").codes[0] == "UPGRADE_PLAN_STALE"


def test_an_upgrade_that_dies_midway_leaves_a_record_and_can_be_rolled_back(
    chassis: Any, vault: Path
) -> None:
    """L-01/B2-07: the record is written before the first file, so a crash is recoverable."""
    import sys

    first = record(chassis, vault, "data/notes/a.json", {"entries": ["a"], "fingerprint": "f"})
    second = record(chassis, vault, "data/notes/b.json", {"entries": ["b"], "fingerprint": "f"})
    before = (first.read_bytes(), second.read_bytes())
    plan = layout(chassis).upgrade()
    module: Any = sys.modules[type(layout(chassis)).__module__]
    original = module.atomic_write_bytes
    calls: list[str] = []

    def fail_on_second(path: Any, data: bytes) -> None:
        if str(path).endswith(("a.json", "b.json")):
            calls.append(Path(path).name)
            if len(calls) == 2:
                raise OSError("disk went away")
        original(path, data)

    module.atomic_write_bytes = fail_on_second
    try:
        with contextlib.suppress(OSError):
            layout(chassis).apply_upgrade(plan.plan_id, actor="alex")
    finally:
        module.atomic_write_bytes = original
    assert len(list((vault / "data" / "upgrades").glob("*.json"))) == 1

    rolled = layout(chassis).rollback()
    assert rolled.kind == "previewed", rolled.codes
    done = layout(chassis).apply_rollback(rolled.plan_id, actor="alex")
    assert done.kind == "applied", done.codes
    assert (first.read_bytes(), second.read_bytes()) == before


def test_a_rollback_with_a_missing_snapshot_restores_nothing(chassis: Any, vault: Path) -> None:
    """B2-07: every snapshot is checked before the first file is touched."""
    record(chassis, vault, "data/notes/a.json", {"entries": ["a"], "fingerprint": "f"})
    record(chassis, vault, "data/notes/b.json", {"entries": ["b"], "fingerprint": "f"})
    plan = layout(chassis).upgrade()
    applied = layout(chassis).apply_upgrade(plan.plan_id, actor="alex")
    assert applied.kind == "applied"
    rules = up.migration_rules(layout(chassis).contract())
    gone = up.snapshot_root(vault, rules) / applied.upgrade_id / "pre" / "data/notes/b.json"
    gone.unlink()
    after = {name: (vault / "data/notes" / name).read_bytes() for name in ("a.json", "b.json")}

    rolled = layout(chassis).rollback(upgrade_id=applied.upgrade_id)
    result = layout(chassis).apply_rollback(
        rolled.plan_id, upgrade_id=applied.upgrade_id, actor="alex"
    )
    assert result.kind == "refused", result.codes
    assert {name: (vault / "data/notes" / name).read_bytes() for name in after} == after
