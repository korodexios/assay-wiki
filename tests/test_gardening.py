"""M11e: gardening and the zettelkasten posture — explicit, delta-driven, always Review."""

from __future__ import annotations

import contextlib
import hashlib
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from kdx_core import Chassis, ChassisOptions

from kdx_wiki.modules.gardening.module import (
    _gardening_apply_command,
    _gardening_children_command,
    _gardening_lineage_command,
    _gardening_plan_command,
    _gardening_propose_command,
    _gardening_status_command,
)
from tests.conftest import REPO_ROOT, module_of, request_for, with_suppressed_errors

NL = chr(10)


@contextlib.contextmanager
def gardening_chassis(vault: Path) -> Iterator[Any]:
    """Boot the chassis with the dormant gardening layer awake."""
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
                "modules.gardening.enabled": True,
            },
        )
    )
    instance.ensure_initialized()
    try:
        yield instance
    finally:
        with_suppressed_errors(lambda: instance.shutdown())


def garden(chassis: Any) -> Any:
    return module_of(chassis, "gardening")


def review(chassis: Any) -> Any:
    return module_of(chassis, "review")


def note(vault: Path, rel: str, title: str, text: str, front: str = "") -> Path:
    """Write one knowledge note, with an optional kdx-wiki front matter block."""
    path = vault / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    head = "---" + NL + "kdx-wiki:" + NL + front + "---" + NL if front else ""
    path.write_text(head + "# " + title + NL + NL + text + NL, encoding="utf-8")
    return path


def linked(text: str, target: str) -> str:
    """A note body that already links another note."""
    stem = target.split(".")[0]
    return text + NL + NL + "## Related" + NL + "- [" + stem + "](" + target + ")" + NL


def trio(vault: Path) -> None:
    """Four notes that share the topic word core and do not link each other."""
    note(vault, "wiki/topics/a-core.md", "A core", "One core note.")
    note(vault, "wiki/topics/b-core.md", "B core", "A second core note.")
    note(vault, "wiki/topics/c-core.md", "C core", "A third core note.")
    note(vault, "wiki/topics/d-core.md", "D core", "A fourth core note.")


def plans(vault: Path) -> list[dict[str, Any]]:
    """The durable garden plans."""
    folder = vault / "data/garden/plans"
    if not folder.is_dir():
        return []
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("gp-*.json"))]


def wiki_hashes(vault: Path) -> dict[str, str]:
    """The bytes of every knowledge note."""
    root = vault / "wiki"
    return {
        str(p.relative_to(vault)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*.md"))
    }


def decided(chassis: Any, plan: dict[str, Any], count: int = 1) -> list[str]:
    """Approve the first count children of one plan."""
    ids: list[str] = []
    for op in list(plan["operations"])[:count]:
        case = review(chassis).case(str(op["case_id"]))
        assert case is not None
        result = review(chassis).decide(str(op["case_id"]), action="approve", actor="alex")
        assert result.kind == "recorded", result.codes
        ids.append(str(result.decision.decision_id))
    return ids


def test_a_plan_records_the_delta_without_touching_the_wiki(vault: Path) -> None:
    with gardening_chassis(vault) as instance:
        trio(vault)
        before = wiki_hashes(vault)
        result = garden(instance).plan()
        assert result.kind == "planned", result.codes
        assert "GARD_PLANNED" in result.codes
        assert len(result.data["operations"]) == 2
        assert wiki_hashes(vault) == before
        record = plans(vault)[0]
        assert record["state"] == "planned"
        assert len(record["fingerprint"]) == 64
        assert record["notes_scanned"] == 4
        assert _gardening_plan_command(request_for(instance, as_json=True)) == 31


def test_proposing_opens_one_independently_decidable_child_per_operation(vault: Path) -> None:
    with gardening_chassis(vault) as instance:
        trio(vault)
        planned = garden(instance).plan()
        proposed = garden(instance).propose(planned.plan_id)
        assert proposed.kind == "queued", proposed.codes
        assert proposed.codes == ("GARD_QUEUED",)
        cases = [case for case in review(instance).cases() if case.kind == "garden_link"]
        assert len(cases) == 2
        assert all(case.state == "open" for case in cases)
        record = plans(vault)[0]
        assert record["state"] == "proposed"
        assert all(str(op["case_id"]).startswith("rc-") for op in record["operations"])
        assert (
            _gardening_propose_command(request_for(instance, plan_id=planned.plan_id, as_json=True))
            == 10
        )
        assert (
            _gardening_children_command(
                request_for(instance, plan_id=planned.plan_id, as_json=True)
            )
            == 31
        )


def test_applying_a_plan_applies_decided_children_and_holds_the_rest(vault: Path) -> None:
    with gardening_chassis(vault) as instance:
        trio(vault)
        planned = garden(instance).plan()
        garden(instance).propose(planned.plan_id)
        decided(instance, plans(vault)[0], 1)
        applied = garden(instance).apply(planned.plan_id, actor="alex")
        assert applied.kind == "partial", applied.codes
        assert applied.data["applied"] == 1
        assert applied.data["held"] == 1
        assert "GARD_APPLIED" in applied.codes and "GARD_HELD" in applied.codes
        text = (vault / "wiki/topics/a-core.md").read_text(encoding="utf-8")
        assert "## Related" in text and "](b-core.md)" in text
        assert plans(vault)[0]["state"] == "partial"
        assert (
            _gardening_apply_command(
                request_for(instance, plan_id=planned.plan_id, actor="alex", as_json=True)
            )
            == 0
        )


def test_reapplying_a_decided_child_is_a_replay(vault: Path) -> None:
    with gardening_chassis(vault) as instance:
        trio(vault)
        planned = garden(instance).plan()
        garden(instance).propose(planned.plan_id)
        decided(instance, plans(vault)[0], 1)
        first = garden(instance).apply(planned.plan_id, actor="alex")
        assert first.data["applied"] == 1
        text = (vault / "wiki/topics/a-core.md").read_text(encoding="utf-8")
        again = garden(instance).apply(planned.plan_id, actor="alex")
        assert again.data["replayed"] == 1
        assert "GARD_REPLAYED" in again.codes
        assert (vault / "wiki/topics/a-core.md").read_text(encoding="utf-8") == text


def test_a_plan_goes_stale_when_the_knowledge_layer_moves(vault: Path) -> None:
    with gardening_chassis(vault) as instance:
        trio(vault)
        planned = garden(instance).plan()
        garden(instance).propose(planned.plan_id)
        decided(instance, plans(vault)[0], 1)
        note(vault, "wiki/topics/b-core.md", "B core", "A human rewrote this core note.")
        applied = garden(instance).apply(planned.plan_id, actor="alex")
        assert applied.kind == "stale"
        assert applied.codes == ("GARD_STALE",)
        assert plans(vault)[0]["state"] == "stale"
        assert "## Related" not in (vault / "wiki/topics/a-core.md").read_text(encoding="utf-8")
        assert (
            _gardening_apply_command(
                request_for(instance, plan_id=planned.plan_id, actor="alex", as_json=True)
            )
            == 40
        )


def test_an_existing_link_is_never_proposed_again(vault: Path) -> None:
    with gardening_chassis(vault) as instance:
        trio(vault)
        path = vault / "wiki/topics/a-core.md"
        path.write_text(
            path.read_text(encoding="utf-8")
            + NL
            + "## Related"
            + NL
            + "- [B core](b-core.md)"
            + NL,
            encoding="utf-8",
        )
        result = garden(instance).plan()
        pairs = {
            (str(op["source_note"]), str(op["target_note"])) for op in result.data["operations"]
        }
        assert ("wiki/topics/a-core.md", "wiki/topics/b-core.md") not in pairs
        codes = [str(item["code"]) for item in plans(vault)[0]["findings"]]
        assert "GARD_DUPLICATE_LINK" in codes


def test_a_link_that_would_close_a_cycle_is_held(vault: Path) -> None:
    with gardening_chassis(vault) as instance:
        note(vault, "wiki/topics/a-core.md", "A core", linked("Links to c.", "c-core.md"))
        note(vault, "wiki/topics/b-core.md", "B core", linked("Links to a.", "a-core.md"))
        note(vault, "wiki/topics/c-core.md", "C core", linked("Links to b.", "b-core.md"))
        result = garden(instance).plan()
        assert result.data["operations"] == []
        findings = {str(item["code"]) for item in plans(vault)[0]["findings"]}
        assert "GARD_CYCLE_HELD" in findings


def test_declared_lineage_must_resolve_and_may_not_cycle(vault: Path) -> None:
    with gardening_chassis(vault) as instance:
        note(
            vault,
            "wiki/topics/a-core.md",
            "A core",
            "Declares lineage.",
            front="  lineage: wiki/topics/missing.md" + NL,
        )
        note(vault, "wiki/topics/b-core.md", "B core", "A second core note.")
        result = garden(instance).plan()
        findings = {str(item["code"]) for item in plans(vault)[0]["findings"]}
        assert "GARD_LINEAGE_UNRESOLVED" in findings
        report = garden(instance).lineage()
        assert report["kind"] == "listed"
        assert report["data"]["unresolved"][0]["path"] == "wiki/topics/a-core.md"
        assert _gardening_lineage_command(request_for(instance, as_json=True)) == 0
    with gardening_chassis(vault) as instance:
        note(
            vault,
            "wiki/topics/a-core.md",
            "A core",
            "x",
            front="  lineage: wiki/topics/b-core.md" + NL,
        )
        note(
            vault,
            "wiki/topics/b-core.md",
            "B core",
            "y",
            front="  lineage: wiki/topics/a-core.md" + NL,
        )
        earlier = {str(item["plan_id"]) for item in plans(vault)}
        result = garden(instance).plan()
        # Plans are listed by id, a hash, so the new one may come before or after the first.
        (made,) = [item for item in plans(vault) if str(item["plan_id"]) not in earlier]
        findings = {str(item["code"]) for item in made["findings"]}
        assert "GARD_CYCLE_HELD" in findings
        assert result.data["operations"] == []


def test_an_orphan_is_reported_and_one_candidate_link_is_proposed(vault: Path) -> None:
    with gardening_chassis(vault) as instance:
        trio(vault)
        result = garden(instance).plan()
        findings = {str(item["code"]) for item in plans(vault)[0]["findings"]}
        assert "GARD_ORPHAN_FOUND" in findings
        assert len(result.data["operations"]) == 2


def test_empty_synthesis_is_reported_and_human_synthesis_is_protected(vault: Path) -> None:
    with gardening_chassis(vault) as instance:
        note(
            vault,
            "wiki/topics/a-core.md",
            "A core",
            "Nothing written yet." + NL + NL + "## Synthesis" + NL,
        )
        note(
            vault,
            "wiki/topics/b-core.md",
            "B core",
            linked("Written by a human.", "b-core.md"),
            front="  synthesis: human" + NL,
        )
        result = garden(instance).plan()
        findings = {str(item["code"]) for item in plans(vault)[0]["findings"]}
        assert "GARD_EMPTY_SYNTHESIS" in findings
        assert "GARD_SYNTHESIS_PROTECTED" in findings
        pairs = {
            (str(op["source_note"]), str(op["target_note"])) for op in result.data["operations"]
        }
        assert all("b-core.md" not in pair[0] for pair in pairs)


def test_an_operation_must_name_its_source_and_reason(vault: Path) -> None:
    with gardening_chassis(vault) as instance:
        trio(vault)
        missing = garden(instance).plan(
            explicit=[
                {
                    "source_note": "wiki/topics/a-core.md",
                    "target_note": "wiki/topics/b-core.md",
                    "source": "",
                    "why": "",
                }
            ]
        )
        assert missing.kind == "refused"
        assert missing.codes == ("GARD_SOURCES_REQUIRED",)
        outside = garden(instance).plan(
            explicit=[
                {
                    "source_note": "raw/a.md",
                    "target_note": "wiki/topics/b-core.md",
                    "source": "raw/source.md",
                    "why": "shared topic",
                }
            ]
        )
        assert outside.kind == "refused"
        assert outside.codes == ("GARD_TARGET_REFUSED",)
        assert plans(vault) == []
        assert (
            _gardening_plan_command(
                request_for(
                    instance,
                    source_note="wiki/topics/a-core.md",
                    target_note="wiki/topics/b-core.md",
                    source="",
                    why="",
                    as_json=True,
                )
            )
            == 20
        )


def test_a_disabled_gardening_layer_does_zero_work(chassis: Any, vault: Path) -> None:
    assert chassis.registry.get("gardening") is None
    assert "gardening" not in chassis.registry.names()
    trio(vault)
    chassis.start()
    assert chassis.run_once() == 0
    assert not (vault / "data/garden").exists()


def test_a_broken_plan_record_is_a_contract_failure(vault: Path) -> None:
    with gardening_chassis(vault) as instance:
        trio(vault)
        planned = garden(instance).plan()
        path = next(iter(sorted((vault / "data/garden/plans").glob("gp-*.json"))))
        payload = json.loads(path.read_text(encoding="utf-8"))
        del payload["findings"]
        path.write_text(json.dumps(payload), encoding="utf-8")
        assert garden(instance).broken() == (path.name,)
        assert _gardening_status_command(request_for(instance, as_json=True)) == 20
        assert (
            _gardening_children_command(
                request_for(instance, plan_id=planned.plan_id, as_json=True)
            )
            == 20
        )
        errors = [
            check for check in garden(instance).diagnostics() if check.severity.value == "error"
        ]
        assert [check.name for check in errors] == ["garden-records"]


def test_status_reports_the_garden_posture(vault: Path) -> None:
    with gardening_chassis(vault) as instance:
        empty = garden(instance).status()
        assert empty["kind"] == "empty"
        assert empty["codes"] == ("GARD_EMPTY",)
        assert _gardening_status_command(request_for(instance, as_json=True)) == 10
        trio(vault)
        planned = garden(instance).plan()
        status = garden(instance).status()
        assert status["kind"] == "ok"
        assert status["codes"] == ("GARD_READY", "GARD_PLANNED")
        assert status["data"]["plans"] == 1
        assert status["data"]["max_ops_per_plan"] == 20
        assert _gardening_status_command(request_for(instance, as_json=True)) == 0
        assert garden(instance).health()["plans"] == 1
        assert planned.plan_id == plans(vault)[0]["plan_id"]
