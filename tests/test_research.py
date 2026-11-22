"""M11d: research intake — context with mandatory anchors, failing closed."""

from __future__ import annotations

import contextlib
import hashlib
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from korodexios_core import Chassis, ChassisOptions

from assay_wiki.modules.research.module import (
    _research_claims_command,
    _research_packages_command,
    _research_status_command,
    _research_verify_command,
)
from tests.conftest import REPO_ROOT, module_of, request_for, with_suppressed_errors

NL = chr(10)
BODY = (
    "# Chassis"
    + NL
    + NL
    + "The core is read-only and centrally maintained; a project never edits it."
    + NL
)
PARAPHRASE = "the core cannot be edited by projects"


@contextlib.contextmanager
def research_chassis(vault: Path) -> Iterator[Any]:
    """Boot the chassis with the dormant research layer awake."""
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
                "modules.research.enabled": True,
            },
        )
    )
    instance.ensure_initialized()
    try:
        yield instance
    finally:
        with_suppressed_errors(lambda: instance.shutdown())


def research(chassis: Any) -> Any:
    return module_of(chassis, "research")


def captured(
    vault: Path, chassis: Any, name: str = "chassis.md", text: str = BODY
) -> dict[str, str]:
    """Capture one source and return the row a package cites it with."""
    path = vault / "raw" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    identity = module_of(chassis, "identity")
    result = identity.capture(path)
    row = next(
        item for item in identity.records() if str(item.source_id) == str(result.identity.source_id)
    )
    return {
        "source_id": str(row.source_id),
        "locator": str(row.locator),
        "hash": str(row.file_hash),
    }


def envelope(row: dict[str, str], **over: Any) -> dict[str, Any]:
    """One research package envelope."""
    payload: dict[str, Any] = {
        "schema_version": "1",
        "title": "What the core guarantees",
        "language": "en",
        "model": {"name": "local-llm", "version": "1"},
        "invoker": "alex",
        "generated_at": "2026-10-30T09:00:00+00:00",
        "body": "# Report" + NL + NL + "The core is read-only and centrally maintained." + NL,
        "sources": [row],
        "claims": [
            {
                "text": "Projects cannot edit the core.",
                "anchors": [
                    {
                        "source_id": row["source_id"],
                        "excerpt": "The core is read-only and centrally maintained",
                    }
                ],
            }
        ],
    }
    payload.update(over)
    return payload


def written(vault: Path) -> list[dict[str, Any]]:
    """The durable package records."""
    folder = vault / "data/research/packages"
    if not folder.is_dir():
        return []
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("rp-*.json"))]


def test_a_verified_package_is_recorded_as_context(vault: Path) -> None:
    with research_chassis(vault) as instance:
        row = captured(vault, instance)
        result = research(instance).intake(envelope(row), actor="alex")
        assert result.kind == "intaked", result.codes
        assert result.codes == ("RSRCH_INTAKE", "RSRCH_CONTEXT_ONLY")
        record = written(vault)[0]
        assert record["state"] == "current"
        assert record["verification"]["context_only"] is True
        assert all(bool(item["verified"]) for item in record["verification"]["anchors"])
        reports = list((vault / "raw/research").glob("research-*.md"))
        assert len(reports) == 1
        origins = {
            str(item.source_id): str(item.origin)
            for item in module_of(instance, "identity").records()
        }
        assert origins[str(record["report_source_id"])] == "ai"
        assert _research_packages_command(request_for(instance, as_json=True)) == 0
        assert (
            _research_claims_command(
                request_for(instance, package_id=result.package_id, as_json=True)
            )
            == 0
        )


def test_a_package_without_sources_fails_closed(vault: Path) -> None:
    with research_chassis(vault) as instance:
        row = captured(vault, instance)
        result = research(instance).intake(envelope(row, sources=[]), actor="alex")
        assert result.kind == "refused"
        assert result.codes == ("RSRCH_NO_SOURCES",)
        assert written(vault) == []
        assert not (vault / "data/research").exists()


def test_a_package_naming_an_unregistered_source_is_refused(vault: Path) -> None:
    with research_chassis(vault) as instance:
        row = captured(vault, instance)
        ghost = {"source_id": "src-" + "0" * 16, "locator": row["locator"], "hash": row["hash"]}
        result = research(instance).intake(envelope(row, sources=[ghost]), actor="alex")
        assert result.kind == "refused"
        assert result.codes == ("RSRCH_SOURCE_UNKNOWN",)
        assert result.data["source_id"] == ghost["source_id"]
        assert written(vault) == []


def test_a_paraphrased_anchor_is_refused_by_name(vault: Path) -> None:
    with research_chassis(vault) as instance:
        row = captured(vault, instance)
        claims = [
            {
                "text": "Projects cannot edit the core.",
                "anchors": [{"source_id": row["source_id"], "excerpt": PARAPHRASE}],
            }
        ]
        result = research(instance).intake(envelope(row, claims=claims), actor="alex")
        assert result.kind == "refused"
        assert result.codes == ("RSRCH_ANCHOR_UNVERIFIED",)
        assert str(next(iter(result.data["failures"]))["claim_id"])
        assert written(vault) == []
        assert not (vault / "raw/research").exists()


def test_the_same_package_intakes_once(vault: Path) -> None:
    with research_chassis(vault) as instance:
        row = captured(vault, instance)
        first = research(instance).intake(envelope(row), actor="alex")
        again = research(instance).intake(envelope(row), actor="alex")
        assert again.kind == "duplicate"
        assert again.codes == ("RSRCH_DUPLICATE",)
        assert again.package_id == first.package_id
        assert len(written(vault)) == 1
        assert len(list((vault / "raw/research").glob("research-*.md"))) == 1


def test_a_changed_source_makes_the_package_stale(vault: Path) -> None:
    with research_chassis(vault) as instance:
        row = captured(vault, instance)
        taken = research(instance).intake(envelope(row), actor="alex")
        path = vault / "raw" / row["locator"]
        path.write_text(
            "# Chassis" + NL + NL + "The core is now described differently altogether." + NL,
            encoding="utf-8",
        )
        checked = research(instance).verify(taken.package_id)
        assert checked.kind == "stale"
        assert checked.codes == ("RSRCH_ANCHOR_STALE",)
        assert written(vault)[0]["state"] == "stale"
        assert path.read_text(encoding="utf-8").startswith("# Chassis")
        assert [
            check.name
            for check in research(instance).diagnostics()
            if check.severity.value == "warning"
        ] == ["research-stale"]


def test_verifying_again_after_a_correction_returns_it_to_current(vault: Path) -> None:
    with research_chassis(vault) as instance:
        row = captured(vault, instance)
        taken = research(instance).intake(envelope(row), actor="alex")
        path = vault / "raw" / row["locator"]
        path.write_text("# Chassis" + NL + NL + "Nothing of the sort." + NL, encoding="utf-8")
        assert research(instance).verify(taken.package_id).kind == "stale"
        path.write_text(BODY, encoding="utf-8")
        checked = research(instance).verify(taken.package_id)
        assert checked.kind == "verified"
        assert checked.codes == ("RSRCH_VERIFIED",)
        assert written(vault)[0]["state"] == "current"
        assert (
            _research_verify_command(
                request_for(instance, package_id=taken.package_id, as_json=True)
            )
            == 0
        )
        assert (
            _research_verify_command(
                request_for(instance, package_id="rp-" + "0" * 16, as_json=True)
            )
            == 20
        )


def test_a_report_without_claims_is_still_context(vault: Path) -> None:
    with research_chassis(vault) as instance:
        row = captured(vault, instance)
        result = research(instance).intake(envelope(row, claims=[]), actor="alex")
        assert result.kind == "intaked"
        assert "RSRCH_NO_CLAIMS" in result.codes
        assert written(vault)[0]["claims"] == []
        assert research(instance).claims(result.package_id)["kind"] == "empty"


def test_a_package_over_a_pinned_bound_is_refused(vault: Path) -> None:
    with research_chassis(vault) as instance:
        row = captured(vault, instance)
        short = envelope(
            row,
            claims=[
                {
                    "text": "Too short to anchor.",
                    "anchors": [{"source_id": row["source_id"], "excerpt": "read-only"}],
                }
            ],
        )
        result = research(instance).intake(short, actor="alex")
        assert result.kind == "refused"
        assert result.codes == ("RSRCH_LIMIT_EXCEEDED",)
        assert result.data["bound"] == "excerpt_chars"
        many = envelope(row, sources=[row] * 20)
        over = research(instance).intake(many, actor="alex")
        assert over.kind == "refused"
        assert over.codes == ("RSRCH_LIMIT_EXCEEDED",)
        assert over.data["bound"] == "sources"
        assert written(vault) == []


def test_a_disabled_research_layer_does_zero_work(chassis: Any, vault: Path) -> None:
    assert chassis.registry.get("research") is None
    assert "research" not in chassis.registry.names()
    chassis.start()
    assert chassis.run_once() == 0
    assert not (vault / "data/research").exists()


def test_a_broken_package_record_is_a_contract_failure(vault: Path) -> None:
    with research_chassis(vault) as instance:
        row = captured(vault, instance)
        taken = research(instance).intake(envelope(row), actor="alex")
        path = next(iter(sorted((vault / "data/research/packages").glob("rp-*.json"))))
        payload = json.loads(path.read_text(encoding="utf-8"))
        del payload["verification"]
        path.write_text(json.dumps(payload), encoding="utf-8")
        assert research(instance).broken() == (path.name,)
        assert _research_packages_command(request_for(instance, as_json=True)) == 20
        assert _research_status_command(request_for(instance, as_json=True)) == 20
        errors = [
            check for check in research(instance).diagnostics() if check.severity.value == "error"
        ]
        assert [check.name for check in errors] == ["research-records"]
        assert taken.package_id


def test_status_reports_the_packages_on_record(vault: Path) -> None:
    with research_chassis(vault) as instance:
        empty = research(instance).status()
        assert empty["kind"] == "empty"
        assert empty["codes"] == ("RSRCH_EMPTY",)
        assert _research_status_command(request_for(instance, as_json=True)) == 10
        row = captured(vault, instance)
        research(instance).intake(envelope(row), actor="alex")
        status = research(instance).status()
        assert status["kind"] == "ok"
        assert status["codes"] == ("RSRCH_READY", "RSRCH_LISTED")
        assert status["data"]["packages"] == 1
        assert status["data"]["max_sources"] == 12
        assert _research_status_command(request_for(instance, as_json=True)) == 0
        digest = hashlib.sha256(b"x").hexdigest()
        assert len(digest) == 64
