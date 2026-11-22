"""Spec 0002 — the reason-code registry: loading, validation, and self-explaining outcomes."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from assay_wiki.contract.bundle import EMITTED_CODES as BUNDLE_CODES
from assay_wiki.domain.access import EMITTED_CODES as ACCESS_CODES
from assay_wiki.domain.assignment import EMITTED_CODES as ASSIGNMENT_CODES
from assay_wiki.domain.automation import EMITTED_CODES as AUTOMATION_CODES
from assay_wiki.domain.bundle import EMITTED_CODES as BNDL_CODES
from assay_wiki.domain.cases import EMITTED_CODES as CASE_CODES
from assay_wiki.domain.corpus import EMITTED_CODES as CORPUS_CODES
from assay_wiki.domain.decisions import EMITTED_CODES as DECISION_CODES
from assay_wiki.domain.gardening import EMITTED_CODES as GARDEN_CODES
from assay_wiki.domain.humanio import EMITTED_CODES as HUMANIO_CODES
from assay_wiki.domain.importer import EMITTED_CODES as IMPORT_CODES
from assay_wiki.domain.interchange import EMITTED_CODES as INTERCHANGE_CODES
from assay_wiki.domain.knowledge import EMITTED_CODES as KNOWLEDGE_CODES
from assay_wiki.domain.language import EMITTED_CODES as LANGUAGE_CODES
from assay_wiki.domain.layout import EMITTED_CODES as LAYOUT_CODES
from assay_wiki.domain.learning import EMITTED_CODES as LEARNING_CODES
from assay_wiki.domain.machine import EMITTED_CODES as MACHINE_CODES
from assay_wiki.domain.memory import EMITTED_CODES as MEMORY_CODES
from assay_wiki.domain.policy import EMITTED_CODES as POLICY_CODES
from assay_wiki.domain.projections import EMITTED_CODES as PROJECTION_CODES
from assay_wiki.domain.proposal import EMITTED_CODES as PROPOSAL_CODES
from assay_wiki.domain.proposer import EMITTED_CODES as PROPOSER_CODES
from assay_wiki.domain.reasons import (
    EMITTED_CODES as REGISTRY_CODES,
)
from assay_wiki.domain.reasons import (
    Outcome,
    ReasonCode,
    ReasonRegistry,
    Severity,
    detail_for,
    load_registry,
)
from assay_wiki.domain.receipts import EMITTED_CODES as RECEIPT_CODES
from assay_wiki.domain.repair import EMITTED_CODES as REPAIR_CODES
from assay_wiki.domain.research import EMITTED_CODES as RESEARCH_CODES
from assay_wiki.domain.retirement import EMITTED_CODES as RETIREMENT_CODES
from assay_wiki.domain.retrieval import EMITTED_CODES as RETRIEVAL_CODES
from assay_wiki.domain.run import EMITTED_CODES as RUN_CODES
from assay_wiki.domain.scan import EMITTED_CODES as SCAN_CODES
from assay_wiki.domain.sources import EMITTED_CODES as SOURCE_CODES
from assay_wiki.domain.sweep import EMITTED_CODES as SWEEP_CODES
from assay_wiki.domain.transactions import EMITTED_CODES as TXN_CODES
from assay_wiki.domain.triage import EMITTED_CODES as TRIAGE_CODES
from assay_wiki.domain.trust import EMITTED_CODES as TRUST_CODES
from assay_wiki.domain.upgrade import EMITTED_CODES as UPGRADE_CODES
from assay_wiki.domain.verdict import EMITTED_CODES as VERDICT_CODES
from assay_wiki.errors import ContractViolation
from tests.conftest import REPO_ROOT, request_for

REGISTRY_PATH = REPO_ROOT / "contracts" / "reason_codes.json"
ALL_EMITTED = frozenset(
    BUNDLE_CODES
    + LAYOUT_CODES
    + REGISTRY_CODES
    + SOURCE_CODES
    + SCAN_CODES
    + RUN_CODES
    + VERDICT_CODES
    + ASSIGNMENT_CODES
    + PROPOSAL_CODES
    + PROPOSER_CODES
    + CASE_CODES
    + DECISION_CODES
    + TXN_CODES
    + RECEIPT_CODES
    + PROJECTION_CODES
    + SWEEP_CODES
    + POLICY_CODES
    + ACCESS_CODES
    + HUMANIO_CODES
    + REPAIR_CODES
    + KNOWLEDGE_CODES
    + UPGRADE_CODES
    + IMPORT_CODES
    + TRIAGE_CODES
    + TRUST_CODES
    + MACHINE_CODES
    + CORPUS_CODES
    + RETIREMENT_CODES
    + LANGUAGE_CODES
    + MEMORY_CODES
    + LEARNING_CODES
    + RESEARCH_CODES
    + GARDEN_CODES
    + INTERCHANGE_CODES
    + AUTOMATION_CODES
    + RETRIEVAL_CODES
    + BNDL_CODES
)


def _write(tmp_path: Path, payload: dict[str, Any]) -> Path:
    path = tmp_path / "reason_codes.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_the_shipped_registry_loads() -> None:
    registry = load_registry(REGISTRY_PATH)
    assert len(registry) > 20
    assert registry.duplicates == ()
    assert registry.has("UNKNOWN_REASON_CODE")


def test_every_emitted_code_is_registered() -> None:
    registry = load_registry(REGISTRY_PATH)
    missing = sorted(ALL_EMITTED - set(registry.codes))
    assert missing == []


def test_every_registered_code_is_emitted_somewhere() -> None:
    registry = load_registry(REGISTRY_PATH)
    unreachable = sorted(set(registry.codes) - ALL_EMITTED)
    assert unreachable == []


def test_severities_are_the_fixed_vocabulary() -> None:
    registry = load_registry(REGISTRY_PATH)
    allowed = {severity.value for severity in Severity}
    assert {entry.severity.value for entry in registry.entries} <= allowed
    assert Severity.ERROR.is_failure
    assert Severity.REVIEW.is_failure
    assert not Severity.SUCCESS.is_failure
    assert not Severity.INFO.is_failure


def test_a_missing_registry_is_fatal(tmp_path: Path) -> None:
    with pytest.raises(ContractViolation) as caught:
        load_registry(tmp_path / "nope.json")
    assert "missing" in str(caught.value)


def test_a_malformed_entry_is_fatal(tmp_path: Path) -> None:
    cases = [
        {"code": "lower_case", "severity": "info", "message": "x"},
        {"code": "OK_CODE", "severity": "bogus", "message": "x"},
        {"code": "OK_CODE", "severity": "info", "message": "   "},
        "not an object",
    ]
    for case in cases:
        path = _write(tmp_path, {"schema_version": "1", "codes": [case]})
        with pytest.raises(ContractViolation):
            load_registry(path)


def test_a_duplicate_code_is_fatal(tmp_path: Path) -> None:
    entry = {"code": "SAME_CODE", "severity": "info", "message": "one"}
    path = _write(tmp_path, {"schema_version": "1", "codes": [entry, dict(entry)]})
    with pytest.raises(ContractViolation) as caught:
        load_registry(path)
    assert "duplicate" in str(caught.value)


def test_an_unknown_schema_version_is_fatal(tmp_path: Path) -> None:
    path = _write(tmp_path, {"schema_version": "99", "codes": []})
    with pytest.raises(ContractViolation) as caught:
        load_registry(path)
    assert "schema_version" in str(caught.value)


def test_a_registry_that_is_not_an_object_is_fatal(tmp_path: Path) -> None:
    path = tmp_path / "reason_codes.json"
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(ContractViolation):
        load_registry(path)


def test_an_unregistered_code_fails_closed() -> None:
    registry = load_registry(REGISTRY_PATH)
    with pytest.raises(ContractViolation) as caught:
        registry.get("NOT_A_CODE")
    assert "unknown reason code" in str(caught.value).lower()
    assert not registry.has("NOT_A_CODE")


def test_details_carry_the_paths_they_speak_about() -> None:
    registry = load_registry(REGISTRY_PATH)
    detail = detail_for(registry, "LAYER_ROOT_MISSING", ("raw",))
    assert detail.code == "LAYER_ROOT_MISSING"
    assert detail.severity == "warning"
    assert detail.paths == ("raw",)
    assert detail.next_action


def test_registry_rejects_duplicate_codes_from_code() -> None:
    registry = ReasonRegistry(
        (
            ReasonCode("SAME_ONE", Severity.INFO, "one"),
            ReasonCode("SAME_ONE", Severity.ERROR, "two"),
        )
    )
    assert registry.duplicates == ("SAME_ONE",)
    assert len(registry) == 1


def test_outcome_explains_itself() -> None:
    registry = load_registry(REGISTRY_PATH)
    outcome = Outcome(
        verdict="held",
        band=30,
        details=(detail_for(registry, "ROLE_DIRS_COLLIDE", ("data", "var")),),
        data={"cases": 1},
    )
    payload = outcome.as_dict()
    assert payload["verdict"] == "held"
    assert payload["exit_code"] == 30
    assert payload["band"] == "hold/review"
    assert payload["worst_severity"] == "error"
    assert payload["reasons"][0]["code"] == "ROLE_DIRS_COLLIDE"
    assert outcome.worst_severity == "error"


def test_outcome_without_reasons_reports_info() -> None:
    assert Outcome("ok", 0).worst_severity == "info"


def test_reasons_list_command_lists_the_registry(chassis: Any) -> None:
    from assay_wiki.modules.reasons.module import _list_command

    assert _list_command(request_for(chassis, as_json=True, severity="")) == 0


def test_reasons_show_command_names_an_unknown_code(chassis: Any) -> None:
    from assay_wiki.modules.reasons.module import _show_command

    assert _show_command(request_for(chassis, as_json=True, code="NOT_A_CODE")) == 20
    assert _show_command(request_for(chassis, as_json=True, code="VAULT_OK")) == 0
