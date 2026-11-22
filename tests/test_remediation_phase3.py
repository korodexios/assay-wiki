"""Phase 3 of REMEDIATION_PLAN.md: state machines (AUDIT.md A2-01, A2-15, A2-19, ...)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tests.conftest import module_of

NL = chr(10)


def issue_one(chassis: Any, vault: Path) -> Any:
    (vault / "raw" / "src-0.md").write_text("# Note" + NL + NL + "A claim." + NL, encoding="utf-8")
    module_of(chassis, "scan").rescan()
    module_of(chassis, "preflight").verdict()
    kind, assignment = module_of(chassis, "assignment").issue()
    assert kind == "issued" and assignment is not None, kind
    return assignment


def test_issuing_again_never_reopens_a_failed_contract(chassis: Any, vault: Path) -> None:
    """A2-01: the second failure closes a contract; issuing on the same world keeps it closed."""
    assignments = module_of(chassis, "assignment")
    first = issue_one(chassis, vault)
    assignments.note_correction(first.assignment_id)
    assignments.note_correction(first.assignment_id)
    kind, again = assignments.issue()
    assert kind == "current"
    assert again is not None and again.state == "failed"


def test_a_further_round_keeps_the_submission_history(chassis: Any, vault: Path) -> None:
    """A2-01: reissuing after a successful submission does not erase the earlier submissions."""
    assignments = module_of(chassis, "assignment")
    first = issue_one(chassis, vault)
    assignments.note_submission(first.assignment_id, "pr-0123456789abcdef", "accepted")
    kind, again = assignments.issue()
    assert kind == "issued" and again is not None
    assert len(again.submissions) == 1


def test_only_an_issued_contract_accepts_a_submission(chassis: Any, vault: Path) -> None:
    """A2-19: a failed or stale contract cannot be turned back into submitted."""
    assignments = module_of(chassis, "assignment")
    first = issue_one(chassis, vault)
    assignments.note_correction(first.assignment_id)
    assignments.note_correction(first.assignment_id)
    failed = assignments.record(first.assignment_id)
    assert failed is not None and failed.state == "failed"
    assignments.note_submission(first.assignment_id, "pr-0123456789abcdef", "accepted")
    still = assignments.record(first.assignment_id)
    assert still is not None and still.state == "failed"


def _decision(identity: str, case_id: str) -> dict[str, Any]:
    return {"decision_id": identity, "case_id": case_id}


def test_the_sweep_cap_is_not_spent_on_decisions_that_are_already_applied() -> None:
    """A2-02: 26 applied and 4 decided decisions plan exactly the 4 that still owe work."""
    from assay_wiki.domain.sweep import plan

    cases = [
        {"case_id": f"rc-{n:016x}", "state": "applied" if n < 26 else "decided"} for n in range(30)
    ]
    decisions = [_decision(f"dc-{n:016x}", f"rc-{n:016x}") for n in range(30)]
    scheduled = plan(decisions, cases)
    assert len(scheduled.pending) == 4
    assert len(scheduled.to_apply) == 30


def test_open_and_stale_cases_without_a_decision_are_action_required() -> None:
    """A2-03: the sweep reports every case still owed to a human, decision or not."""
    from assay_wiki.domain.sweep import plan

    scheduled = plan(
        [],
        [
            {"case_id": "rc-0000000000000001", "state": "open"},
            {"case_id": "rc-0000000000000002", "state": "stale"},
        ],
    )
    assert scheduled.action_required == 2
    assert scheduled.stale == 1


def test_a_negative_policy_override_never_reaches_the_limits() -> None:
    """A2-04: -3 must not become `targets[:-3]`; the published number stands."""
    from assay_wiki.domain.policy import effective

    payload = {"limits": {"max_decisions_per_pass": 25}}
    view = effective(payload, overrides={"max_decisions_per_pass": -3})
    assert view.limits["max_decisions_per_pass"] == 25
    assert view.tightened == ()


def test_a_refused_apply_names_its_real_reason_and_frees_the_case(
    chassis: Any, vault: Path
) -> None:
    """B2-03/R-05: a plan the spine refuses is reported as such, and the case is not stuck."""
    from tests.test_recovery_undo import approved

    chain = approved(chassis, vault)
    txn = module_of(chassis, "txn")
    original = txn.plan

    def refuse(*args: Any, **kwargs: Any) -> Any:
        return (), ("TXN_PLAN_INVALID:wiki/inbox/x.md",)

    txn.plan = refuse
    try:
        result = txn.apply_decision(chain["decision"].decision_id)
    finally:
        txn.plan = original
    assert result.kind == "refused"
    assert result.codes == ("TXN_PLAN_INVALID",), "not a misleading TXN_BASE_HASH_STALE"
    case = module_of(chassis, "review").case(chain["decision"].case_id)
    assert case is not None and case.state == "open"


def test_triage_apply_never_reopens_a_case_a_human_already_closed(
    chassis: Any, vault: Path
) -> None:
    """C2-07: a case rejected after the plan stays closed; it is not forced back to stale."""
    from tests.test_triage import open_apply_cases, triage

    open_apply_cases(chassis, vault, count=2)
    plan = triage(chassis).plan()
    closed = plan.items[0]["case_id"]
    module_of(chassis, "review").decide(closed, action="reject", actor="alex")
    triage(chassis).apply(plan.plan_id, action="approve", actor="alex")
    case = module_of(chassis, "review").case(closed)
    assert case is not None and case.state == "closed"


def test_triage_apply_checks_the_plan_against_its_id(chassis: Any, vault: Path) -> None:
    """C2-08: a plan file that gained a case its id does not cover is refused whole."""
    import json

    from tests.test_triage import open_apply_cases, triage

    open_apply_cases(chassis, vault, count=2)
    full = triage(chassis).plan()
    plan = triage(chassis).plan(limit=1)
    covered = {str(item["case_id"]) for item in plan.items}
    extra = next(item for item in full.items if str(item["case_id"]) not in covered)
    (file,) = [p for p in vault.rglob("*.json") if plan.plan_id in p.name and "triage" in str(p)]
    payload = json.loads(file.read_text(encoding="utf-8"))
    payload["items"].append(dict(extra))
    file.write_bytes(json.dumps(payload).encode("utf-8"))
    applied = triage(chassis).apply(plan.plan_id, action="approve", actor="alex")
    assert applied.kind == "refused", applied.codes
    case = module_of(chassis, "review").case(extra["case_id"])
    assert case is not None and case.state == "open"


def test_a_negative_triage_limit_is_refused(chassis: Any, vault: Path) -> None:
    """TR-01: `--limit -5` is not "no limit"."""
    from tests.test_triage import open_apply_cases, triage

    open_apply_cases(chassis, vault, count=2)
    result = triage(chassis).plan(limit=-5)
    assert result.kind == "refused"


def test_an_attestation_plan_file_must_match_its_plan_id(chassis: Any, vault: Path) -> None:
    """C2-08/3.8: notes appended to a preview file are not covered by its plan id."""
    import json

    from tests.test_trust import trust, write_note

    write_note(vault, "wiki/inbox/one.md", "# One" + NL + NL + "First." + NL)
    other = write_note(vault, "wiki/inbox/two.md", "# Two" + NL + NL + "Second." + NL)
    before = other.read_bytes()
    plan = trust(chassis).attest(["wiki/inbox/one.md"], tier="gold", actor="alex")
    (file,) = [p for p in vault.rglob("*.json") if plan.plan_id in p.name]
    payload = json.loads(file.read_text(encoding="utf-8"))
    from assay_wiki.domain import trust as tr

    payload["notes"].append(
        {"path": "wiki/inbox/two.md", "body_hash": tr.body_hash("# Two" + NL + NL + "Second." + NL)}
    )
    file.write_bytes(json.dumps(payload).encode("utf-8"))
    applied = trust(chassis).apply_attestation(plan.plan_id, tier="gold", actor="alex")
    assert applied.kind == "refused", applied.codes
    assert other.read_bytes() == before


def _queued_move(chassis: Any, vault: Path) -> Any:
    note = vault / "wiki" / "inbox" / "chassis.md"
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_bytes(("# Chassis" + NL + NL + "Read-only." + NL).encode("utf-8"))
    return module_of(chassis, "layout").reorganize(
        "wiki/inbox/chassis.md", "wiki/topics/chassis.md", actor="alex"
    )


def test_sync_does_not_open_a_second_case_for_a_proposal_that_has_one(
    chassis: Any, vault: Path
) -> None:
    """B2-01/B2-02: one case per proposal; sync never adds a differently-kinded twin."""
    review = module_of(chassis, "review")
    queued = _queued_move(chassis, vault)
    opened, _merged, _codes = review.sync()
    assert opened == 0
    assert [c.case_id for c in review.cases()] == [queued.case_id]


def test_sync_does_not_reopen_a_proposal_that_was_applied(chassis: Any, vault: Path) -> None:
    """B2-01: an applied move is finished business, not an unresolved issue."""
    from tests.test_decisions import decide

    review = module_of(chassis, "review")
    queued = _queued_move(chassis, vault)
    decision = decide(chassis, queued.case_id, action="approve", actor="alex")
    module_of(chassis, "txn").apply_decision(decision.decision.decision_id)
    review.sync()
    assert [c.state for c in review.cases()] == ["applied"]


def test_a_sync_with_nothing_new_writes_nothing(chassis: Any, vault: Path) -> None:
    """B2-13: an unchanged sync leaves every case file byte- and mtime-identical."""
    import os

    review = module_of(chassis, "review")
    _queued_move(chassis, vault)
    review.sync()
    files = sorted((vault / "data" / "review" / "cases").glob("*.json"))
    before = {f.name: (f.read_bytes(), f.stat().st_mtime_ns) for f in files}
    for f in files:
        os.utime(f, ns=(1_000_000_000, 1_000_000_000))
    review.sync()
    after = {f.name: f.stat().st_mtime_ns for f in files}
    assert all(after[name] == 1_000_000_000 for name in before), "sync rewrote an unchanged case"


def test_the_machine_leaves_every_triage_exception_to_a_human() -> None:
    """C2-22: whatever triage will not batch, the machine reviewer will not decide either."""
    import json

    from tests.conftest import REPO_ROOT

    machine = json.loads((REPO_ROOT / "contracts" / "machine.json").read_text(encoding="utf-8"))
    triage = json.loads((REPO_ROOT / "contracts" / "triage.json").read_text(encoding="utf-8"))
    assert set(triage["exception_kinds"]) <= set(machine["human_only_kinds"])


def test_a_stale_verdict_can_be_submitted_again(chassis: Any, vault: Path) -> None:
    """C2-21: only a verdict that was acted on is a replay; a failed one may be retried."""
    import json

    from assay_wiki.domain import machine as mc
    from tests.test_machine_review import submit as submit_verdict
    from tests.test_machine_review import verdict_for
    from tests.test_triage import open_apply_cases

    case = open_apply_cases(chassis, vault, count=1)[0]
    item = verdict_for(case)
    folder = vault / "data" / "machine" / "verdicts"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / (mc.verdict_id_for(item) + ".json")).write_bytes(
        json.dumps({"outcome": "stale"}).encode("utf-8")
    )
    result = submit_verdict(chassis, vault, item)
    assert result.kind == "applied", result.codes


def test_a_verdict_without_a_model_name_is_refused(chassis: Any, vault: Path) -> None:
    """C2-22/MR-01: an actor of `machine:` with no name is not provenance."""
    from tests.test_machine_review import submit as submit_verdict
    from tests.test_machine_review import verdict_for
    from tests.test_triage import open_apply_cases

    case = open_apply_cases(chassis, vault, count=1)[0]
    item = verdict_for(case)
    item["model"] = {"name": "", "version": "1.0"}
    try:
        result = submit_verdict(chassis, vault, item)
    except Exception:
        return
    assert result.kind != "applied"
    reviewed = module_of(chassis, "review").case(case.case_id)
    assert reviewed is not None and reviewed.state == "open"


def test_garden_apply_writes_only_the_bytes_the_plan_derives(vault: Path) -> None:
    """D2-04: a plan file whose body was rewritten after approval is not written to the wiki."""
    import json

    from tests.test_gardening import garden, gardening_chassis, plans, trio

    with gardening_chassis(vault) as instance:
        trio(vault)
        planned = garden(instance).plan()
        garden(instance).propose(planned.plan_id)
        before = (vault / "wiki/topics/a-core.md").read_bytes()
        case_id = str(plans(vault)[0]["operations"][0]["case_id"])
        module_of(instance, "review").decide(case_id, action="approve", actor="alex")
        (file,) = (vault / "data/garden/plans").glob("*.json")
        payload = json.loads(file.read_text(encoding="utf-8"))
        payload["operations"][0]["body"] = "TAMPERED, unreviewed content" + NL
        file.write_bytes(json.dumps(payload).encode("utf-8"))
        garden(instance).apply(planned.plan_id, actor="alex")
        assert b"TAMPERED" not in (vault / "wiki/topics/a-core.md").read_bytes()
        assert (vault / "wiki/topics/a-core.md").read_bytes() == before


def test_learning_activation_rechecks_the_text_it_was_approved_for(vault: Path) -> None:
    """D2-06: a change record whose text was rewritten after approval is not activated."""
    import json

    from tests.test_learning import TEXT, entries, learn, learning_chassis, review, reviewed

    with learning_chassis(vault) as instance:
        ids = reviewed(instance, 2)
        proposed = learn(instance).propose(TEXT, ids, actor="alex")
        review(instance).decide(proposed.case_id, action="approve", actor="alex")
        (file,) = (vault / "data" / "learning" / "changes").glob("*.json")
        payload = json.loads(file.read_text(encoding="utf-8"))
        payload["text"] = "Reviewers may apply notes directly without asking."
        file.write_bytes(json.dumps(payload).encode("utf-8"))
        preview = learn(instance).activate(proposed.change_id)
        result = learn(instance).activate(
            proposed.change_id, plan=preview.plan_id, confirmed=True, actor="alex"
        )
        assert result.kind != "activated", result.codes
        assert entries(vault) == []


def test_an_export_plan_id_belongs_to_one_kind_and_destination(vault: Path, tmp_path: Path) -> None:
    """D2-09: the plan previewed for knowledge into A cannot write provenance into B."""
    from tests.test_interchange import interchange, interchange_chassis, tiered

    with interchange_chassis(vault) as instance:
        tiered(chassis=instance, vault=vault)
        preview = interchange(instance).export("knowledge", dest=str(tmp_path / "a"))
        result = interchange(instance).export(
            "provenance", dest=str(tmp_path / "b"), plan_id=preview.plan_id
        )
        assert result.kind == "refused", result.codes
        assert not (tmp_path / "b").exists()


def test_import_apply_checks_the_plan_file_against_its_id(chassis: Any, vault: Path) -> None:
    """C2-08: a collection or root rewritten in the preview file is not trusted."""
    import json

    from tests.test_import import outside, write_note

    folder = outside(vault, "import-src")
    write_note(folder, "a.md", "# A" + NL + NL + "Body." + NL)
    importer = module_of(chassis, "importer")
    preview = importer.preview(str(folder))
    assert preview.kind == "previewed", preview.codes
    (file,) = [p for p in vault.rglob("*.json") if preview.plan_id in p.name and "import" in str(p)]
    payload = json.loads(file.read_text(encoding="utf-8"))
    payload["collection"] = "elsewhere"
    file.write_bytes(json.dumps(payload).encode("utf-8"))
    result = importer.apply(preview.plan_id, actor="alex")
    assert result.kind == "refused", result.codes


def test_queueing_the_same_move_twice_changes_nothing(chassis: Any, vault: Path) -> None:
    """B2-04: the second `reorganize` neither rewrites the proposal nor bumps the case."""
    first = _queued_move(chassis, vault)
    folder = vault / "data" / "proposals"
    before = {p.name: p.read_bytes() for p in folder.glob("*.json")}
    case_before = module_of(chassis, "review").case(first.case_id)
    again = module_of(chassis, "layout").reorganize(
        "wiki/inbox/chassis.md", "wiki/topics/chassis.md", actor="alex"
    )
    assert again.case_id == first.case_id
    assert {p.name: p.read_bytes() for p in folder.glob("*.json")} == before
    case_after = module_of(chassis, "review").case(first.case_id)
    assert case_before is not None and case_after is not None
    assert case_after.revision == case_before.revision


def test_a_line_ending_only_change_is_not_drift(chassis: Any, vault: Path) -> None:
    """I-01/D-3: the same text saved with CRLF is the same capture, not a permanent drift."""
    identity = module_of(chassis, "identity")
    path = vault / "raw" / "n.md"
    path.write_bytes(("# Note" + NL + NL + "Body text." + NL).encode("utf-8"))
    first = identity.capture(path)
    assert first.identity.locator == "n.md"
    path.write_bytes(("# Note" + NL + NL + "Body text." + NL).replace(NL, "\r\n").encode("utf-8"))
    assert identity.drift() == ()
    again = identity.capture(path)
    assert again.outcome_code == "SOURCE_ALREADY_REGISTERED"
    path.write_bytes(("# Note" + NL + NL + "Different body." + NL).encode("utf-8"))
    assert identity.drift() == ("n.md",), "a real change is still drift"


def test_files_that_can_never_be_captured_are_not_new_work(chassis: Any, vault: Path) -> None:
    """SC-01: an oversize or non-UTF-8 file is reported, but it does not count as new."""
    (vault / "raw" / "binary.md").write_bytes(bytes([0xFF, 0xFE, 0x00, 0x80]))
    report = module_of(chassis, "scan").rescan()
    assert "binary.md" not in report.new_locators
    assert any(locator == "binary.md" for locator, _code in report.ignored)


def test_a_line_ending_change_is_not_drift_in_the_scan(chassis: Any, vault: Path) -> None:
    """I-01: scan and identity agree that CRLF-only is the same capture."""
    path = vault / "raw" / "n.md"
    path.write_bytes(("# Note" + NL + NL + "Body." + NL).encode("utf-8"))
    module_of(chassis, "identity").capture(path)
    path.write_bytes(("# Note" + NL + NL + "Body." + NL).replace(NL, "\r\n").encode("utf-8"))
    assert module_of(chassis, "scan").rescan().drifted_locators == ()


def test_a_symlink_out_of_the_layer_does_not_enter_the_scan(chassis: Any, vault: Path) -> None:
    """SC-03: bytes outside the vault are never read through a link."""
    import pytest

    outside_file = vault.parent / "outside-secret.md"
    outside_file.write_bytes(b"# Secret" + bytes([10]))
    link = vault / "raw" / "link.md"
    try:
        link.symlink_to(outside_file)
    except OSError:
        pytest.skip("symlinks are not available here")
    report = module_of(chassis, "scan").rescan()
    assert "link.md" not in report.new_locators


def test_listings_are_ordered_the_same_way_on_every_os(vault: Path) -> None:
    """C2-30: case-sensitive posix order, not whatever the filesystem or OS prefers."""
    from assay_wiki.domain.fsio import sorted_posix

    folder = vault / "wiki" / "inbox"
    folder.mkdir(parents=True, exist_ok=True)
    for name in ("beta.md", "Beta2.md", "alpha.md", "Alpha2.md"):
        (folder / name).write_bytes(b"# x" + bytes([10]))
    assert [p.name for p in sorted_posix(folder.rglob("*.md"))] == [
        "Alpha2.md",
        "Beta2.md",
        "alpha.md",
        "beta.md",
    ]


def test_undo_restores_the_exact_bytes_of_a_note_that_was_never_normalized(
    chassis: Any, vault: Path
) -> None:
    """TX-01: CRLF, no final newline and extra blank lines come back as they were."""
    txn = module_of(chassis, "txn")
    target = vault / "wiki" / "inbox" / "odd.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    original = b"# Odd\r\n\r\n\r\nNo final newline"
    target.write_bytes(original)
    applied = txn.apply_operations(
        [
            {
                "action": "revise_note",
                "target": "wiki/inbox/odd.md",
                "base_hash": txn.live_hash("wiki/inbox/odd.md"),
                "body": "# Odd" + NL + NL + "Revised." + NL,
            }
        ],
        subject="test:odd-revise",
        mode="automatic",
    )
    assert applied.kind == "applied", applied.codes
    undone = txn.undo(applied.transaction.transaction_id)
    assert undone.kind == "compensated", undone.codes
    assert target.read_bytes() == original


def test_learning_undo_restores_the_editorial_bytes_exactly(vault: Path) -> None:
    """LR-01: an editorial file with CRLF line endings comes back byte for byte."""
    from tests.test_learning import (
        TEXT,
        activated,
        editorial,
        learn,
        learning_chassis,
        review,
        reviewed,
    )

    with learning_chassis(vault) as instance:
        activated(instance, vault, reviewed(instance, 2))
        path = editorial(vault)
        original = path.read_bytes().replace(bytes([10]), bytes([13, 10]))
        path.write_bytes(original)
        second = learn(instance).propose(
            TEXT + " Cite the source id.", reviewed(instance, 2), actor="alex"
        )
        review(instance).decide(second.case_id, action="approve", actor="alex")
        preview = learn(instance).activate(second.change_id)
        done = learn(instance).activate(
            second.change_id, plan=preview.plan_id, confirmed=True, actor="alex"
        )
        assert done.kind == "activated", done.codes
        undone = learn(instance).undo(second.change_id, actor="alex")
        assert undone.kind == "restored", undone.codes
        assert path.read_bytes() == original


def test_two_files_with_one_body_are_captured_once(chassis: Any, vault: Path) -> None:
    """C2-19: the second copy in the same import is a duplicate, not an orphan in raw/."""
    from tests.test_import import outside, write_note

    folder = outside(vault, "dup-src")
    write_note(folder, "a/x.md", "# Same" + NL + NL + "Body." + NL)
    write_note(folder, "b/x.md", "# Same" + NL + NL + "Body." + NL)
    importer = module_of(chassis, "importer")
    preview = importer.preview(str(folder))
    actions = sorted(str(item["action"]) for item in preview.candidates)
    assert actions == ["duplicate", "new"], actions
    applied = importer.apply(preview.plan_id, actor="alex")
    assert applied.kind == "applied", applied.codes
    assert len(set(applied.sources)) == len(applied.sources)
    stray = list((vault / "raw").rglob("x.md"))
    assert len(stray) == 1


def test_restore_refuses_a_tombstone_whose_bytes_changed(chassis: Any, vault: Path) -> None:
    """C2-25: an edited tombstone is not restored as if it were the retired note."""
    from tests.test_retirement import approve, pair, retire_pair, retirement

    pair(vault)
    queued = retire_pair(chassis, vault)
    approve(chassis, queued.case_id)
    retirement(chassis).apply(queued.plan_id, actor="alex")
    tomb = vault / "wiki/.retired/topics/chassis.md"
    tomb.write_bytes(tomb.read_bytes() + b"Smuggled text." + bytes([10]))
    result = retirement(chassis).restore("wiki/topics/chassis.md", actor="alex")
    assert result.kind == "refused", result.codes
    assert not (vault / "wiki/topics/chassis.md").exists()


def test_a_retirement_whose_record_was_lost_can_be_registered_again(
    chassis: Any, vault: Path
) -> None:
    """C2-24: the move happened, the record did not; applying again writes the record."""
    from tests.test_retirement import approve, pair, retire_pair, retirement

    pair(vault)
    queued = retire_pair(chassis, vault)
    approve(chassis, queued.case_id)
    first = retirement(chassis).apply(queued.plan_id, actor="alex")
    assert first.kind == "applied"
    for record in (vault / "data" / "retirement").rglob("ret-*.json"):
        record.unlink()
    again = retirement(chassis).apply(queued.plan_id, actor="alex")
    assert again.kind == "applied", again.codes
    assert retirement(chassis).records()[0]["path"] == "wiki/topics/chassis.md"
