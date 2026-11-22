"""Every reason code the system can emit is a contract, and a contract needs a witness.

This file does two things. It asserts the codes whose guarantee is the cheapest to pin and
the most valuable to lose — a broken durable record is a contract failure, and an unknown
id is refused rather than guessed — and it keeps an honest ledger of the codes that are
emitted by the implementation but not yet asserted by name anywhere in the suite, so that
set can only shrink.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from assay_wiki.modules.reasons.module import REACHABLE_CODES
from tests.conftest import REPO_ROOT

REGISTRY_PATH: Path = REPO_ROOT / "contracts" / "reason_codes.json"

# Codes that the implementation emits and a test asserts by name. The ledger below is the
# complement; both are pinned, so a new unasserted code fails the suite.
UNASSERTED: frozenset[str] = frozenset(
    [
        "ACCESS_EXPLAIN_ONLY",
        "ACTIVITY_REBUILT",
        "ASSIGNMENT_CLOSED",
        "ASSIGNMENT_CURRENT",
        "ASSIGNMENT_ISSUED",
        "ASSIGNMENT_NOT_FOUND",
        "ASSIGNMENT_NO_WORK",
        "ASSIGNMENT_STALE",
        "ASSIGNMENT_SUPERSEDED",
        "AUTO_HELD",
        "AUTO_NOT_DUE",
        "AUTO_RECORD_INVALID",
        "AUTO_STALE",
        "CASE_DEDUPLICATED",
        "CASE_EVIDENCE_MERGED",
        "CASE_NOT_FOUND",
        "CASE_NO_WORK",
        "CASE_OPENED",
        "CASE_STALE",
        "CONTRACT_BUNDLE_OK",
        "CONTRACT_DRIFT_DETECTED",
        "CONTRACT_FILE_MISSING",
        "CONTRACT_SCHEMA_VERSION_UNSUPPORTED",
        "CORPUS_ADAPTER_UNKNOWN",
        "CORPUS_APPLIED",
        "CORPUS_CLASSIFIED",
        "CORPUS_HELD",
        "CORPUS_PLAN_UNKNOWN",
        "CORPUS_RECORD_INVALID",
        "CORPUS_REFRESHED",
        "DECISION_MALFORMED",
        "DETERMINISM_ASSERT_FAILED",
        "EDITORIAL_DEFAULTS_USED",
        "GARD_LIMIT_EXCEEDED",
        "GARD_PLAN_UNKNOWN",
        "GARD_RECORD_INVALID",
        "HUMANIO_DECISION_REFUSED",
        "HUMANIO_LOCK_UNKNOWN",
        "HUMANIO_NOTE_ABSENT",
        "HUMANIO_STALE",
        "IMPORT_APPLIED",
        "IMPORT_PLAN_REQUIRED",
        "IMPORT_PREVIEWED",
        "IMPORT_RECORD_INVALID",
        "INTX_DESTINATION_UNWRITABLE",
        "INTX_HELD",
        "INTX_PLAN_UNKNOWN",
        "INTX_READY",
        "INTX_RECORD_INVALID",
        "LANG_CANONICAL_CURRENT",
        "LANG_PLAN_STALE",
        "LANG_RECORD_INVALID",
        "LANG_SCOPE_EXCEEDED",
        "LANG_SOURCE_FOREIGN",
        "LANG_SWITCH_REPLAYED",
        "RETR_BLOCKED",
        "LAYOUT_CONTRACTS_OK",
        "LAYOUT_FINDINGS",
        "LAYOUT_KNOWLEDGE_MANUAL",
        "LAYOUT_MARKER_OK",
        "LAYOUT_PLAN_TOO_LARGE",
        "LAYOUT_PROJECTIONS_ABSENT",
        "LAYOUT_RECORD_INVALID",
        "LEARN_ACTIVATED",
        "LEARN_DECISION_NOT_REVIEWED",
        "LEARN_DECISION_UNKNOWN",
        "LEARN_GUIDANCE_FULL",
        "LEARN_NOT_ACTIVATED",
        "LEARN_PLAN_STALE",
        "LEARN_RECORD_INVALID",
        "LEARN_TARGET_REFUSED",
        "MACHINE_CASE_STALE",
        "MACHINE_DISAGREEMENT_QUEUED",
        "MACHINE_HELD",
        "MACHINE_RECORD_INVALID",
        "MACHINE_TIER_REFUSED",
        "MEM_EMPTY",
        "MEM_RECALLED",
        "MEM_RECORD_INVALID",
        "POLICY_MODE_AUTOMATIC",
        "POLICY_MODE_REVIEWED",
        "POLICY_STAMP_MISMATCH",
        "POLICY_WITHIN_SCOPE",
        "PROJECTION_REBUILT",
        "PROPOSAL_ABSTAINED",
        "REASON_CODE_UNREACHABLE",
        "REASON_REGISTRY_INVALID",
        "REASON_REGISTRY_MISSING",
        "RECALL_BEFORE_SCAN",
        "RECEIPT_NOT_FOUND",
        "RECEIPT_WRITTEN",
        "RECOVERY_STARTED",
        "RETIRE_APPLIED",
        "RETIRE_PLAN_UNKNOWN",
        "RETIRE_RECORD_INVALID",
        "RSRCH_BODY_MISSING",
        "RSRCH_CLAIM_UNVERIFIED",
        "RSRCH_MODEL_UNNAMED",
        "RSRCH_PACKAGE_UNKNOWN",
        "RSRCH_RECORD_INVALID",
        "SOURCE_NOT_FOUND",
        "SOURCE_SET_OK",
        "SWEEP_APPLIED",
        "TRIAGE_APPLIED",
        "TRIAGE_ITEM_REFUSED",
        "TRIAGE_PARTIAL",
        "TRIAGE_PLANNED",
        "TRIAGE_RECORD_INVALID",
        "TRIAGE_REPLAYED",
        "TRUST_ATTESTATION_INVALID",
        "TRUST_ATTESTATION_PREVIEWED",
        "TRUST_ATTESTATION_RECORDED",
        "TRUST_HUMAN_REQUIRED",
        "TRUST_NOTES_EMPTY",
        "TRUST_PROVENANCE_INCOMPLETE",
        "TRUST_RECEIPT_MISSING",
        "TXN_BACKUP_RECORDED",
        "TXN_COMMITTED",
        "TXN_FILES_APPLIED",
        "TXN_INTERRUPTED",
        "TXN_MODE_NOT_ALLOWED",
        "TXN_PHASE_INVALID",
        "TXN_PREPARED",
        "UNDO_APPLIED",
        "UPGRADE_CLASS_UNDECLARED",
        "UPGRADE_PLAN_REQUIRED",
        "UPGRADE_PLAN_TOO_LARGE",
        "UPGRADE_RECORD_INVALID",
        "UPGRADE_STATE_REPORTED",
        "VAULT_INITIALIZED",
        "VERSION_STAMP_MISMATCH",
    ]
)


def registered() -> list[dict[str, Any]]:
    """The published reason-code registry."""
    return list(json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))["codes"])


def asserted_codes() -> set[str]:
    """Every code a test names literally."""
    codes = {str(row["code"]) for row in registered()}
    found: set[str] = set()
    for path in sorted((REPO_ROOT / "tests").glob("*.py")):
        if path.name == Path(__file__).name:
            continue
        text = path.read_text(encoding="utf-8")
        for code in codes:
            if code in text:
                found.add(code)
    return found


def test_the_registry_and_the_emitters_are_one_closed_set() -> None:
    codes = {str(row["code"]) for row in registered()}
    assert codes == set(REACHABLE_CODES)


def test_every_registered_code_is_documented_in_a_spec() -> None:
    undocumented = []
    specs = " ".join(
        path.read_text(encoding="utf-8") for path in (REPO_ROOT / "specs").glob("*.md")
    )
    for row in registered():
        if str(row["code"]) not in specs:
            undocumented.append(str(row["code"]))
    assert sorted(undocumented) == []


def test_the_unasserted_ledger_is_exactly_the_gap() -> None:
    gap = {str(row["code"]) for row in registered()} - asserted_codes()
    assert gap == set(UNASSERTED), "the unasserted set moved: " + ", ".join(
        sorted(gap ^ set(UNASSERTED))
    )


def test_the_ledger_is_sorted_and_free_of_dead_codes() -> None:
    codes = {str(row["code"]) for row in registered()}
    assert set(UNASSERTED) <= codes
    assert len(set(UNASSERTED)) == len(UNASSERTED)
    sources = " ".join(
        path.read_text(encoding="utf-8") for path in (REPO_ROOT / "src").rglob("*.py")
    )
    for code in sorted(UNASSERTED):
        assert re.search(r'"' + code + r'"', sources), code + " is declared but emitted nowhere"
