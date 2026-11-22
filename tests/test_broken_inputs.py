"""Realistic broken-input acceptance: what the vault must catch, and what it must never do.

Every test here feeds the system material a careless human or a flailing agent would
leave behind: wikilinks that point at nothing, frontmatter with a byte-order mark,
unreadable bytes inside an import, decisions on cases that have no file plan, and
apply calls against records that already finished. The contract under test is that
each break is named with a registered reason code, nothing half-writes, and no stuck
record ever turns a completion pass into a fatal error.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from assay_wiki.domain.cases import CaseBase, Evidence
from assay_wiki.domain.projections import links_of, title_of
from tests.conftest import module_of

STALE_HASH = "e" * 64


def write(path: Path, text: str) -> Path:
    """Write a file, creating its parents."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# --------------------------------------------------------------- knowledge lint


def test_a_broken_wikilink_is_a_lint_finding(chassis: Any, vault: Path) -> None:
    """An Obsidian wikilink to a missing note is named, not silently ignored."""
    write(vault / "wiki/inbox/wanted.md", "# Wanted\n\nA real target.\n")
    write(
        vault / "wiki/topics/holder.md",
        "# Holder\n\nGood: [[wanted]]. Broken: [[Ghost Page]]. Alias: [[wanted|the want]]."
        " Heading: [[#top]].\n",
    )
    _codes, findings = module_of(chassis, "projections").lint()
    broken = [item for item in findings if item["code"] == "LINT_LINK_BROKEN"]
    assert len(broken) == 1, findings
    assert "Ghost Page" in str(broken[0]["detail"])
    assert broken[0]["path"] == "wiki/topics/holder.md"


def test_a_wikilink_resolves_across_folders_by_note_name(chassis: Any, vault: Path) -> None:
    """A bare note name finds the note anywhere in the knowledge layer."""
    write(vault / "wiki/deep/nested/anchor.md", "# Anchor\n")
    write(vault / "wiki/inbox/pointer.md", "# Pointer\n\nSee [[anchor]].\n")
    _codes, findings = module_of(chassis, "projections").lint()
    assert not [item for item in findings if item["code"] == "LINT_LINK_BROKEN"], findings


def test_links_of_reads_both_link_dialects() -> None:
    """Markdown links and wikilinks are both extracted; aliases and headings are stripped."""
    text = "[md](a.md) [[Bare]] [[Alias|display]] [[#Heading]] [[a [nested] c]]"
    assert links_of(text) == ("a.md", "Bare", "Alias")


def test_a_byte_order_mark_does_not_blind_the_title(chassis: Any, vault: Path) -> None:
    """A BOM-prefixed note still titles itself by its heading, not its file stem."""
    write(vault / "wiki/inbox/bom.md", "\ufeff# Bom Heading Note\n\nBody.\n")
    assert title_of("\ufeff# Bom Heading Note\n", Path("bom.md")) == "Bom Heading Note"
    module_of(chassis, "projections").rebuild()
    index = (vault / "data/projections/index.md").read_text(encoding="utf-8")
    assert "Bom Heading Note" in index


# ---------------------------------------------------------------- the spine


def test_a_created_note_carries_its_title_as_a_heading(chassis: Any, vault: Path) -> None:
    """A page the spine creates is a knowledge note: its title is its first heading."""
    from tests.test_transactions import approved

    chain = approved(chassis, vault)
    result = module_of(chassis, "txn").apply_decision(chain["decision"].decision_id)
    assert result.kind == "applied", result.codes
    page = vault / "wiki/inbox/chassis.md"
    assert page.is_file()
    assert page.read_text(encoding="utf-8").startswith("# ")


def test_apply_of_an_unknown_decision_names_the_decision(chassis: Any, vault: Path) -> None:
    """A missing decision is a missing decision, not a malformed plan."""
    result = module_of(chassis, "txn").apply_decision("dc-0000000000000000")
    assert result.kind == "refused"
    assert "DECISION_UNKNOWN_CASE" in result.codes


def test_a_terminal_case_applies_as_a_replay(chassis: Any, vault: Path) -> None:
    """A decision whose case already finished is finished business, never fatal."""
    review = module_of(chassis, "review")
    case = review.open(
        "uncertainty",
        "wiki/inbox/x.md",
        "PROPOSAL_HELD",
        (Evidence(kind="locator", hash="e" * 64, locator="raw/note.md"),),
        CaseBase(bundle_fingerprint="b" * 64),
    )
    decision = review.decide(case.case_id, action="approve", actor="alex")
    assert decision.kind == "recorded"
    review.force_state(case.case_id, "applied")
    result = module_of(chassis, "txn").apply_decision(decision.decision.decision_id)
    assert result.kind == "replay", result.codes
    assert "TXN_ALREADY_APPLIED" in result.codes


# ---------------------------------------------------- drift and trust drift


def open_drift(chassis: Any, vault: Path) -> tuple[str, Any]:
    """Capture a source, edit the file, and open the drift case the scan earned."""
    write(vault / "raw/note.md", "# Captured\n\nOriginal bytes.\n")
    identity = module_of(chassis, "identity")
    first = identity.capture(vault / "raw/note.md")
    write(vault / "raw/note.md", "# Captured\n\nOriginal bytes.\nA human appended a line.\n")
    review = module_of(chassis, "review")
    case = review.open(
        "drift",
        "raw/note.md",
        "SOURCE_DRIFT",
        (Evidence(kind="locator", hash="e" * 64, locator="raw/note.md"),),
        CaseBase(bundle_fingerprint="b" * 64),
    )
    return str(first.identity.source_id), case


def test_approving_a_drift_case_re_captures_by_supersede(chassis: Any, vault: Path) -> None:
    """Drift completes: the new bytes become a new source; the old record is kept."""
    old_id, case = open_drift(chassis, vault)
    review = module_of(chassis, "review")
    decision = review.decide(case.case_id, action="approve", actor="alex")
    assert decision.kind == "recorded"
    result = module_of(chassis, "txn").apply_decision(decision.decision.decision_id)
    assert result.kind == "applied", result.codes
    assert "SOURCE_CAPTURED" in result.codes
    records = {item.source_id: item for item in module_of(chassis, "identity").records()}
    assert len(records) == 2
    assert records[old_id].superseded_by, "the old capture must point at its replacement"
    stored = review.case(case.case_id)
    assert stored is not None and stored.state == "applied"


def attested_then_edited(chassis: Any, vault: Path, rel: str, title: str) -> None:
    """A note a human attested Gold, whose body was then edited under the attestation."""
    path = vault / rel
    write(path, "# " + title + "\n\nAttested text.\n")
    trust = module_of(chassis, "trust")
    plan = trust.attest([rel], tier="gold", actor="alex", actor_kind="human")
    assert trust.apply_attestation(plan.plan_id, tier="gold", actor="alex").kind == "recorded"
    edited = path.read_text(encoding="utf-8") + "Edited afterwards.\n"
    path.write_bytes(edited.encode("utf-8"))


def test_approving_a_trust_drift_rebinds_the_tier_to_live_bytes(chassis: Any, vault: Path) -> None:
    """A decided trust drift re-binds the note's tier block to the bytes as they stand."""
    attested_then_edited(chassis, vault, "wiki/inbox/attested.md", "Attested")
    trust = module_of(chassis, "trust")
    drift = trust.check()
    assert drift.cases, drift.data
    review = module_of(chassis, "review")
    decision = review.decide(drift.cases[0], action="approve", actor="alex")
    assert decision.kind == "recorded", decision.codes
    result = module_of(chassis, "txn").apply_decision(decision.decision.decision_id)
    assert result.kind == "applied", result.codes
    entry = next(item for item in trust.report().notes if item["path"] == "wiki/inbox/attested.md")
    assert entry["state"] == "current", entry
    assert entry["tier"] == "silver", "re-binding changed bytes never re-grants Gold"


def test_demote_silver_lowers_the_tier_on_the_live_bytes(chassis: Any, vault: Path) -> None:
    """The trust_change choice demote_silver lands Silver, bound to the current bytes."""
    attested_then_edited(chassis, vault, "wiki/inbox/overclaimed.md", "Overclaimed")
    trust = module_of(chassis, "trust")
    drift = trust.check()
    review = module_of(chassis, "review")
    decision = review.decide(drift.cases[0], action="demote_silver", actor="alex")
    result = module_of(chassis, "txn").apply_decision(decision.decision.decision_id)
    assert result.kind == "applied", result.codes
    entry = next(
        item for item in trust.report().notes if item["path"] == "wiki/inbox/overclaimed.md"
    )
    assert entry["tier"] == "silver" and entry["state"] == "current"


# ------------------------------------------------------------------- sweep


def test_the_sweep_survives_a_decision_it_cannot_apply(chassis: Any, vault: Path) -> None:
    """A decided case with no file plan is action required, never a fatal exit 20."""
    review = module_of(chassis, "review")
    case = review.open(
        "uncertainty",
        "wiki/inbox/x.md",
        "PROPOSAL_HELD",
        (Evidence(kind="locator", hash="e" * 64, locator="raw/note.md"),),
        CaseBase(bundle_fingerprint="b" * 64),
    )
    decision = review.decide(case.case_id, action="approve", actor="alex")
    assert decision.kind == "recorded"
    result = module_of(chassis, "sweep").sweep()
    assert result.kind == "action_required", (result.kind, result.codes)
    assert "SWEEP_STALE" in result.codes and "SWEEP_ACTION_REQUIRED" in result.codes
    assert result.problems == [decision.decision.decision_id]
    assert result.action_required >= 1


def test_the_sweep_replays_a_decision_applied_through_its_module(chassis: Any, vault: Path) -> None:
    """A decision whose case was applied by its owning module counts as replayed."""
    review = module_of(chassis, "review")
    case = review.open(
        "garden_link",
        "wiki/inbox/a.md",
        "GARD_QUEUED",
        (Evidence(kind="locator", hash="e" * 64, locator="raw/note.md"),),
        CaseBase(bundle_fingerprint="b" * 64),
    )
    decision = review.decide(case.case_id, action="approve", actor="alex")
    review.force_state(case.case_id, "applied")
    result = module_of(chassis, "sweep").sweep()
    assert result.kind == "replayed", (result.kind, result.codes)
    assert f"decision:{decision.decision.decision_id}" in result.replayed


# ------------------------------------------------------------------ triage


def test_a_triage_batch_reject_lands_without_a_refused_apply(chassis: Any, vault: Path) -> None:
    """Reject closes a case at the decision; the batch must count it as landed."""
    review = module_of(chassis, "review")
    review.open(
        "uncertainty",
        "wiki/inbox/x.md",
        "PROPOSAL_HELD",
        (Evidence(kind="locator", hash="e" * 64, locator="raw/note.md"),),
        CaseBase(bundle_fingerprint="b" * 64),
    )
    triage = module_of(chassis, "triage")
    planned = triage.plan()
    assert planned.kind == "planned", planned.codes
    batch = triage.apply(str(planned.data["plan_id"]), action="reject", actor="alex")
    assert batch.kind == "applied", (batch.kind, batch.codes)
    for item in batch.items:
        assert item["outcome"] in ("applied", "replay"), item
    stored = [case for case in review.cases() if case.kind == "uncertainty"]
    assert stored and all(case.state == "closed" for case in stored)


# ----------------------------------------------------------------- scan view


def test_a_superseded_capture_stops_owning_its_locator() -> None:
    """After a drift re-capture the scan sees current bytes, not a permanent drift."""
    import hashlib
    import tempfile

    from assay_wiki.domain.scan import scan_capture_layer
    from assay_wiki.domain.sources import SourceIdentity

    with tempfile.TemporaryDirectory() as raw:
        layer = Path(raw)
        (layer / "note.md").write_text("# Captured\n\nNew bytes.\n", encoding="utf-8")
        digest = hashlib.sha256((layer / "note.md").read_bytes()).hexdigest()
        stamps = {"kit": "0.1.0", "schema": "1", "protocol": "1", "policy": "1"}
        old = SourceIdentity(
            source_id="src-0000000000000001",
            body_hash="b" * 64,
            file_hash="a" * 64,
            locator="note.md",
            captured_at="2026-01-01T00:00:00+00:00",
            superseded_by=("src-0000000000000002",),
            stamps=stamps,
        )
        new = SourceIdentity(
            source_id="src-0000000000000002",
            body_hash=digest,
            file_hash=digest,
            locator="note.md",
            captured_at="2026-01-02T00:00:00+00:00",
            supersedes=("src-0000000000000001",),
            stamps=stamps,
        )
        report = scan_capture_layer(
            layer_root=layer,
            records=(old, new),
            max_files=5000,
            max_bytes=2097152,
            contract_fingerprint="c",
            layout_fingerprint="l",
            stamps=stamps,
        )
        assert report.drifted_locators == (), report.findings
        assert report.new_locators == () and report.vanished_locators == ()


def test_re_capture_after_a_supersede_is_idempotent(chassis: Any, vault: Path) -> None:
    """Capturing the same bytes again names the live record, not the superseded one."""
    write(vault / "raw/note.md", "# One\n\nFirst bytes.\n")
    identity = module_of(chassis, "identity")
    first = identity.capture(vault / "raw/note.md")
    write(vault / "raw/note.md", "# One\n\nSecond bytes.\n")
    second = identity.capture(vault / "raw/note.md", supersede_locator=True)
    again = identity.capture(vault / "raw/note.md")
    assert again.identity.source_id == second.identity.source_id
    assert again.outcome_code == "SOURCE_ALREADY_REGISTERED", again.outcome_code
    assert first.identity.source_id != second.identity.source_id
    assert identity.drift() == (), "a superseded capture must not haunt its locator"
    write(vault / "raw/note.md", "# One\n\nThird bytes now drift again.\n")
    assert identity.drift() == ("note.md",)


# ------------------------------------------------------------------ import


def test_an_unreadable_candidate_is_named_at_preview_and_blocks_apply(
    chassis: Any, vault: Path, tmp_path: Path
) -> None:
    """Preview names the unreadable file; apply refuses and writes nothing at all."""
    corpus = tmp_path / "corpus"
    write(corpus / "good.md", "# Good\n\nReadable bytes.\n")
    write_bytes(corpus / "bad.md", b"# Bad\n\n\xff\xfe not text \x80\n")
    importer = module_of(chassis, "importer")
    preview = importer.preview(str(corpus), collection="broken")
    assert preview.kind == "previewed", preview.codes
    assert "IMPORT_FILE_UNREADABLE" in preview.codes, preview.codes
    result = importer.apply(str(preview.plan_id), actor="alex")
    assert result.kind == "refused", result.codes
    assert "IMPORT_FILE_UNREADABLE" in result.codes
    captured = vault / "raw/imports"
    assert not captured.exists() or not list(captured.rglob("*")), "a refused import writes nothing"
    assert module_of(chassis, "identity").records() == ()


def test_an_import_recovers_after_the_bad_file_is_fixed(
    chassis: Any, vault: Path, tmp_path: Path
) -> None:
    """The same corpus imports cleanly once the unreadable bytes are made readable."""
    corpus = tmp_path / "corpus"
    write(corpus / "good.md", "# Good\n\nReadable bytes.\n")
    write_bytes(corpus / "bad.md", b"\xff\xfe\n")
    importer = module_of(chassis, "importer")
    first = importer.preview(str(corpus), collection="broken")
    assert importer.apply(str(first.plan_id), actor="alex").kind == "refused"
    write(corpus / "bad.md", "# Bad fixed\n\nNow readable.\n")
    second = importer.preview(str(corpus), collection="broken")
    assert "IMPORT_FILE_UNREADABLE" not in second.codes
    applied = importer.apply(str(second.plan_id), actor="alex")
    assert applied.kind == "applied", applied.codes
    assert len(module_of(chassis, "identity").records()) == 2


def write_bytes(path: Path, data: bytes) -> Path:
    """Write raw bytes, creating the parents."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


# ------------------------------------------------------- broken durable records


def corrupt_case(chassis: Any, review: Any) -> str:
    """Open a case, then break its durable record; return the case id."""
    case = review.open(
        "uncertainty",
        "wiki/inbox/x.md",
        "PROPOSAL_HELD",
        (Evidence(kind="locator", hash="e" * 64, locator="raw/note.md"),),
        CaseBase(bundle_fingerprint="b" * 64),
    )
    folder = review.folder()
    assert folder is not None
    (folder / f"{case.case_id}.json").write_text("{ not json", encoding="utf-8")
    return str(case.case_id)


def test_a_broken_case_reads_as_absent_and_is_named_explicitly(chassis: Any, vault: Path) -> None:
    """One corrupt case file must not raise through lookups, and show must name the break."""
    review = module_of(chassis, "review")
    case_id = corrupt_case(chassis, review)
    assert review.case(case_id) is None, "a corrupt record must read as absent, not raise"
    assert review.case_is_broken(case_id)
    assert not review.case_is_broken("rc-0000000000000000"), "a missing file is not a broken one"


def test_humanio_names_a_broken_case_instead_of_cascading(chassis: Any, vault: Path) -> None:
    """Render and edit on a corrupt case answer with a code, not a ReviewViolation."""
    review = module_of(chassis, "review")
    case_id = corrupt_case(chassis, review)
    humanio = module_of(chassis, "humanio")
    rendered = humanio.render(case_id)
    assert rendered.kind == "refused" and rendered.codes == ("CASE_RECORD_INVALID",)
    edited = humanio.edit(case_id, action="approve")
    assert edited.kind == "refused" and edited.codes == ("CASE_RECORD_INVALID",)


def test_one_broken_case_does_not_cascade_other_module_diagnostics(
    chassis: Any, vault: Path
) -> None:
    """Humanio and trust diagnostics survive a case file that fails its schema."""
    review = module_of(chassis, "review")
    corrupt_case(chassis, review)
    for name in ("humanio", "trust"):
        checks = module_of(chassis, name).diagnostics()
        assert isinstance(checks, tuple), name


def test_undo_and_show_name_a_broken_journal(chassis: Any, vault: Path) -> None:
    """A journal that fails its schema is refused by name, and health counts it."""
    txn = module_of(chassis, "txn")
    folder = txn.folder()
    assert folder is not None
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "tx-000000000000000000000000000f.json").write_text("nope", encoding="utf-8")
    broken = "tx-000000000000000000000000000f"
    result = txn.undo(broken)
    assert result.kind == "refused" and "TXN_RECORD_INVALID" in result.codes, result.codes
    assert txn.transaction(broken) is None
    health = txn.health()
    assert health["invalid"] >= 1, health


def test_a_missing_capture_target_is_named_missing(chassis: Any, vault: Path) -> None:
    """A path that is not there is SOURCE_MISSING, not a generic unreadable error."""
    import pytest

    from assay_wiki.errors import SourceViolation

    with pytest.raises(SourceViolation) as caught:
        module_of(chassis, "identity").capture(vault / "raw/never-was.md")
    assert caught.value.code == "SOURCE_MISSING"


# ------------------------------------------------------------ honest refusals


def test_trust_change_names_an_unknown_note(chassis: Any, vault: Path) -> None:
    """A tier change for a note the layer does not hold is named by the note, not the tier."""
    write(vault / "wiki/inbox/real.md", "# Real\n\nBytes.\n")
    result = module_of(chassis, "trust").change("wiki/inbox/never.md", "silver", actor="alex")
    assert result.kind == "refused" and result.codes == ("TRUST_NOTE_UNKNOWN",), result.codes


def test_triage_apply_names_an_unknown_plan(chassis: Any, vault: Path) -> None:
    """An unknown plan id is TRIAGE_PLAN_UNKNOWN; the required code stays for no id."""
    triage = module_of(chassis, "triage")
    result = triage.apply("f" * 64, action="approve", actor="alex")
    assert result.kind == "refused" and result.codes == ("TRIAGE_PLAN_UNKNOWN",)
    empty = triage.apply("", action="approve", actor="alex")
    assert empty.kind == "refused" and empty.codes == ("TRIAGE_PLAN_REQUIRED",)


def test_policy_refuses_a_negative_limit(chassis: Any) -> None:
    """A negative budget is not a scope; it is refused as an invalid value."""
    from tests.conftest import request_for

    policy = module_of(chassis, "policy")
    codes, _scope = policy.scope_from(["max_files=-1"])
    assert codes == ("POLICY_SCOPE_INVALID",)
    codes, _scope = policy.scope_from_request(request_for(chassis, max_files=-1, scope=()))
    assert codes == ("POLICY_SCOPE_INVALID",)
    codes, scope = policy.scope_from_request(request_for(chassis, max_files=3, scope=()))
    assert codes == () and scope == {"max_files": 3}


# ------------------------------------------------------------------- import


def test_import_leaves_symlinks_out_of_the_corpus(
    chassis: Any, vault: Path, tmp_path: Path
) -> None:
    """A symlink into the corpus is named and skipped; its target is never captured."""
    corpus = tmp_path / "corpus"
    write(corpus / "real.md", "# Real\n\nInside bytes.\n")
    outside = tmp_path / "outside-secret.txt"
    outside.write_text("# Outside\n\nNot corpus material.\n", encoding="utf-8")
    try:
        (corpus / "link.md").symlink_to(outside)
    except OSError as error:  # Windows needs a privilege to create symlinks
        pytest.skip(f"symlinks are not available here: {error}")
    preview = module_of(chassis, "importer").preview(str(corpus), collection="links")
    assert preview.kind == "previewed", preview.codes
    ignored = {str(item["path"]): str(item["reason"]) for item in preview.data["ignored"]}
    assert ignored.get("link.md") == "symlink", ignored
    assert all(str(item["path"]) != "link.md" for item in preview.data["candidates"])


def test_import_refuses_an_empty_source(chassis: Any, vault: Path) -> None:
    """An empty --from is a missing source, never the current working directory."""
    preview = module_of(chassis, "importer").preview("", collection="empty")
    assert preview.kind == "refused" and preview.codes == ("IMPORT_SOURCE_MISSING",)
