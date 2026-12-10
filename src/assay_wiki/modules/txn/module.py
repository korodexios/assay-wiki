"""txn: phase-checkpointed, allowlisted mutation, and the receipts that prove it.

Nothing writes into the knowledge layer except through a transaction: the plan is frozen
from an approved decision, journaled before each phase, staged in disposable space, applied,
backed up, committed, and finalized by a terminal receipt. Undo is a compensating
transaction, never a rewrite.
"""

from __future__ import annotations

import json
import posixpath
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from korodexios_core import (
    CliArgument,
    CliCommand,
    CliRequest,
    CliSurface,
    ConfigField,
    ConfigKind,
    ConfigSchema,
    CoreContext,
    DiagnosticCheck,
    DiagnosticSeverity,
    Module,
)

from assay_wiki.contract.exitbands import OUTCOME_CODES, ExitBand
from assay_wiki.contract.validate import load_schema
from assay_wiki.domain.cases import STATE_APPLIED, STATE_CLOSED, STATE_OPEN
from assay_wiki.domain.fsio import LockHeld, atomic_write_bytes, atomic_write_text, exclusive_lock
from assay_wiki.domain.ids import id_path
from assay_wiki.domain.policy import MODE_AUTOMATIC, MODE_REVIEWED
from assay_wiki.domain.proposal import with_human_fields
from assay_wiki.domain.reasons import Outcome
from assay_wiki.domain.receipts import (
    RECEIPT_SCHEMA,
    ResultHash,
    broken_receipts,
    build_receipt,
    compensating_receipts,
    load_receipts,
    pass_receipt_for,
    receipts_dir_for,
    save_receipt,
)
from assay_wiki.domain.services import (
    bundle_report,
    contract_dir_of,
    module_instance,
    reason_registry,
    vault_layout,
)
from assay_wiki.domain.tags import note_tags
from assay_wiki.domain.transactions import (
    NON_TERMINAL,
    PHASE_ABORTED,
    PHASE_BACKUP,
    PHASE_COMMITTED,
    PHASE_FILES,
    PHASE_FINALIZED,
    PHASE_PREPARED,
    PHASE_RECOVERED,
    TXN_SCHEMA,
    PlannedOperation,
    Transaction,
    backups_dir_for,
    broken_transactions,
    hash_of,
    interrupted,
    load_allowlist,
    load_phase_contract,
    load_transaction,
    load_transactions,
    new_transaction,
    normalize_bytes,
    save_transaction,
    staging_dir_for,
    transactions_dir_for,
    with_phase,
)
from assay_wiki.errors import RECORD_ERRORS, InjectedCrash, TransactionViolation
from assay_wiki.presentation import detail_or_plain, emit, json_arg

APPLIED = "applied"
REPLAY = "replay"
STALE = "stale"
REFUSED = "refused"
HELD = "held"
BLOCKED = "blocked"
COMPENSATED = "compensated"

BAND_FOR_KIND = {
    APPLIED: int(ExitBand.DONE),
    REPLAY: int(ExitBand.DONE),
    COMPENSATED: int(ExitBand.DONE),
    HELD: int(ExitBand.HELD),
    STALE: int(ExitBand.STALE),
    REFUSED: int(ExitBand.VALIDATION_FAILED),
    BLOCKED: int(ExitBand.BLOCKED),
    "undo_refused": int(ExitBand.UNDO_REFUSED),
}


@dataclass(frozen=True, slots=True)
class ApplyResult:
    """What an apply did, with the records that prove it."""

    kind: str
    codes: tuple[str, ...]
    transaction: Transaction | None = None
    receipt: Any = None
    problems: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class UndoResult:
    """What an undo did: a compensation, or the reason it refused."""

    kind: str
    codes: tuple[str, ...]
    transaction: Transaction | None = None
    receipt: Any = None
    problems: tuple[str, ...] = ()


class TxnModule(Module):
    """The transaction engine: phases, allowlist, receipts, compensation."""

    name = "txn"
    description = (
        "Phase-checkpointed allowlisted transactions, terminal receipts, and compensating undo."
    )
    version = "0.4.0"

    def __init__(self) -> None:
        super().__init__()
        self._context: CoreContext | None = None
        self._schema: Mapping[str, Any] | None = None
        self._receipt_schema: Mapping[str, Any] | None = None
        self._phases: Any = None
        self._allow: Mapping[str, Mapping[str, Any]] = {}
        self._forbidden: tuple[str, ...] = ()
        self._max_operations = 20
        self._promotion = "reviewed"
        self.crash_at = ""

    def init(self, context: CoreContext) -> None:
        """Load the pinned transaction contracts."""
        self._context = context
        root = contract_dir_of(context)
        if root is not None:
            self._schema = load_schema(root, TXN_SCHEMA)
            self._receipt_schema = load_schema(root, RECEIPT_SCHEMA)
            self._phases = load_phase_contract(root)
            self._allow, self._forbidden = load_allowlist(root)
        self._max_operations = self.config.get_int("max_operations", 20)
        self._promotion = str(self.config.get("promotion_mode", "reviewed"))

    def on_config_reload(self, context: CoreContext) -> None:
        """Re-read the bounds and the promotion switch on reload."""
        self._max_operations = self.config.get_int("max_operations", 20)
        self._promotion = str(self.config.get("promotion_mode", "reviewed"))

    def config_schema(self) -> ConfigSchema:
        """Declare the transaction configuration."""
        return ConfigSchema(
            module=self.name,
            fields=(
                ConfigField(
                    key="max_operations",
                    kind=ConfigKind.INT,
                    default=20,
                    description="How many operations one transaction may carry.",
                ),
                ConfigField(
                    key="promotion_mode",
                    kind=ConfigKind.STR,
                    default="reviewed",
                    choices=("reviewed", "automatic"),
                    description="The explicit promotion switch; reviewed is the default.",
                ),
            ),
        )

    # ------------------------------------------------------------------ folders

    def folder(self) -> Path | None:
        """Return the durable journal folder."""
        layout = vault_layout(self._context)
        if layout is None:
            return None
        return transactions_dir_for(layout.root, layout.durable_dir)

    def receipts_folder(self) -> Path | None:
        """Return the durable receipt folder."""
        layout = vault_layout(self._context)
        if layout is None:
            return None
        return receipts_dir_for(layout.root, layout.durable_dir)

    def schema(self) -> Mapping[str, Any] | None:
        """Return the pinned journal schema."""
        return self._schema

    def receipt_schema(self) -> Mapping[str, Any] | None:
        """Return the pinned receipt schema."""
        return self._receipt_schema

    def phase_contract(self) -> Any:
        """Return the pinned phase contract."""
        return self._phases

    def max_operations(self) -> int:
        """Return the operation bound one transaction may carry."""
        policy = module_instance(self._context, "policy")
        if policy is None:
            return self._max_operations
        published = int(policy.view().limits.get("max_operations", self._max_operations))
        return min(self._max_operations, published)

    def max_notes_touched(self) -> int:
        """Return how many distinct notes one transaction may change."""
        policy = module_instance(self._context, "policy")
        if policy is None:
            return self._max_operations
        return int(policy.view().limits.get("max_notes_touched", self._max_operations))

    def promotion_budget(self) -> int:
        """Return how many automatic promotions the ledger may still hold."""
        policy = module_instance(self._context, "policy")
        if policy is None:
            return 10**6
        return int(policy.budget())

    def promotion_mode(self) -> str:
        """Return the promotion switch: automatic only when policy and module agree."""
        policy = module_instance(self._context, "policy")
        if policy is not None and policy.promotion_mode() != self._promotion:
            return MODE_REVIEWED
        return self._promotion

    # ------------------------------------------------------------------- reads

    def transactions(self) -> tuple[Transaction, ...]:
        """Return every readable journal."""
        folder = self.folder()
        if folder is None or self._schema is None:
            return ()
        return load_transactions(folder, self._schema)

    def transaction(self, transaction_id: str) -> Transaction | None:
        """Return one journal by id, or None.

        A journal that does not answer the pinned schema reads as absent here, as it
        does in transactions(): a corrupt file must not cascade a TransactionViolation
        through undo and show. The commands name the break explicitly.
        """
        folder = self.folder()
        if folder is None or self._schema is None:
            return None
        path = id_path(folder, transaction_id)
        if not path.is_file():
            return None
        try:
            return load_transaction(path, self._schema)
        except TransactionViolation:
            return None

    def transaction_is_broken(self, transaction_id: str) -> bool:
        """Whether a journal file exists but does not answer the pinned schema."""
        folder = self.folder()
        if folder is None or self._schema is None:
            return False
        path = id_path(folder, transaction_id)
        if not path.is_file():
            return False
        try:
            load_transaction(path, self._schema)
        except TransactionViolation:
            return True
        return False

    def interrupted(self) -> tuple[Transaction, ...]:
        """Return the journals that never reached a terminal phase."""
        return interrupted(self.transactions())

    def receipts(self) -> tuple[Any, ...]:
        """Return every readable receipt."""
        folder = self.receipts_folder()
        if folder is None or self._receipt_schema is None:
            return ()
        return load_receipts(folder, self._receipt_schema)

    def live_hash(self, target: str) -> str | None:
        """Return the hash of the live bytes at a vault-relative target."""
        layout = vault_layout(self._context)
        if layout is None:
            return None
        path = layout.root / target
        if not path.is_file():
            return None
        return hash_of(path.read_bytes())

    # ---------------------------------------------------------------- planning

    def plan(
        self,
        operations: Sequence[Mapping[str, Any] | Any],
        *,
        actor: str = "automation",
        trust_block: bool = False,
        allow_exact: bool = False,
    ) -> tuple[tuple[PlannedOperation, ...], tuple[str, ...]]:
        """Freeze the plan: allowlist, layer, access, forbidden prefixes, live hashes.

        Only a caller that is the trust layer (``trust_block``) may change a note's trust
        block; for every other rewrite the live block is carried over unchanged.
        """
        planned: list[PlannedOperation] = []
        problems: list[str] = []
        for item in operations:
            action = _field(item, "action")
            target = _field(item, "target")
            rule = self._allow.get(action)
            if rule is None:
                problems.append(f"TXN_TARGET_NOT_ALLOWLISTED:{action}")
                continue
            layer = str(rule.get("layer", ""))
            if not self._target_allowed(target, layer):
                problems.append(f"TXN_TARGET_NOT_ALLOWLISTED:{target}")
                continue
            verdict = self._access_verdict(action, target, actor, derived=not trust_block)
            if verdict is not None and not verdict.allowed:
                problems.append(f"{verdict.codes[0]}:{target}")
                continue
            if action == "move_note":
                moves, problem = self._plan_move(item, actor)
                if problem:
                    problems.append(problem)
                    continue
                planned.extend(moves)
                continue
            live = self.live_hash(target)
            requires = bool(rule.get("requires_base_hash"))
            base_hash = _optional_field(item, "base_hash")
            if requires:
                if base_hash != live:
                    problems.append(f"TXN_BASE_HASH_STALE:{target}")
                    continue
            elif (action == "create_note" and live is not None) or (
                action == "delete_note" and live is None
            ):
                problems.append(f"TXN_BASE_HASH_STALE:{target}")
                continue
            if action == "delete_note":
                planned.append(
                    PlannedOperation(
                        action=action,
                        target=target,
                        before_hash=live,
                        after_hash=None,
                    )
                )
                continue
            exact = item.get("exact") if allow_exact and isinstance(item, Mapping) else None
            if isinstance(exact, bytes):
                planned.append(
                    PlannedOperation(
                        action=action,
                        target=target,
                        before_hash=live,
                        after_hash=hash_of(exact),
                        exact=exact,
                    )
                )
                continue
            body = _field(item, "body")
            if action == "revise_note" and not trust_block:
                body = self._carry_trust_block(target, body)
            data = normalize_bytes(body)
            planned.append(
                PlannedOperation(
                    action=action,
                    target=target,
                    before_hash=live,
                    after_hash=hash_of(data),
                    body=body,
                )
            )
        return tuple(planned), tuple(problems)

    def _carry_trust_block(self, target: str, body: str) -> str:
        """Keep the live trust block when a note is rewritten by anyone but the trust layer."""
        layout = vault_layout(self._context)
        trust = module_instance(self._context, "trust")
        rules = trust.rules() if trust is not None else None
        path = layout.root / target if layout is not None else None
        if rules is None or path is None or not path.is_file():
            return body
        try:
            live = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return body
        from assay_wiki.domain.trust import carry_block

        return carry_block(live, body, rules)

    def _plan_move(self, item: Any, actor: str) -> tuple[list[PlannedOperation], str]:
        """Expand one reviewed move into the two primitive writes that apply it."""
        layout = vault_layout(self._context)
        if layout is None:
            return [], "TXN_PLAN_INVALID"
        source = _field(item, "source")
        target = _field(item, "target")
        if not source or not target or source == target:
            return [], "TXN_PLAN_INVALID"
        if not self._target_allowed(source, "wiki") or not self._target_allowed(target, "wiki"):
            return [], "TXN_TARGET_NOT_ALLOWLISTED:" + (source or target)
        verdict = self._access_verdict("move_note", source, actor)
        if verdict is not None and not verdict.allowed:
            return [], str(verdict.codes[0]) + ":" + source
        path = layout.root / source
        if not path.is_file():
            return [], "LAYOUT_MOVE_SOURCE_ABSENT:" + source
        data = path.read_bytes()
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            return [], "TXN_PLAN_INVALID:" + source
        base_hash = _optional_field(item, "base_hash")
        if base_hash != hash_of(data):
            return [], "TXN_BASE_HASH_STALE:" + source
        if self.live_hash(target) is not None:
            return [], "LAYOUT_MOVE_TARGET_EXISTS:" + target
        return [
            PlannedOperation(
                action="create_note",
                target=target,
                before_hash=None,
                after_hash=hash_of(data),
                exact=data,
            ),
            PlannedOperation(
                action="delete_note",
                target=source,
                before_hash=hash_of(data),
                after_hash=None,
            ),
        ], ""

    def _access_verdict(
        self, action: str, target: str, actor: str, *, derived: bool = True
    ) -> Any:
        """Ask the access model about one planned mutation, or None when absent."""
        access = module_instance(self._context, "access")
        if access is None:
            return None
        intent = "create" if action == "create_note" else "apply"
        tags = self._tags_of(target, derived=derived)
        return access.evaluate(intent, target, tags=tags, actor=actor)

    def _tags_of(self, target: str, *, derived: bool = True) -> tuple[str, ...]:
        """Read the classification tags the note already carries (none for a new note)."""
        layout = vault_layout(self._context)
        if layout is None:
            return ()
        try:
            return note_tags((layout.root / target).read_text(encoding="utf-8"), derived=derived)
        except (OSError, UnicodeDecodeError):
            return ()

    def _target_allowed(self, target: str, layer: str) -> bool:
        """Say whether a target is inside the layer its action names, and writable."""
        layout = vault_layout(self._context)
        if layout is None or not target:
            return False
        pure = Path(target)
        if pure.is_absolute() or ".." in pure.parts:
            return False
        folder = str(layout.layer_folders.get(layer, ""))
        relative = pure.as_posix()
        if not folder or not relative.startswith(folder + "/"):
            return False
        return not any(relative.lower().startswith(str(item).lower()) for item in self._forbidden)

    # ------------------------------------------------------------------ apply

    def apply_operations(
        self,
        operations: Sequence[Mapping[str, Any] | Any],
        *,
        subject: str,
        mode: str,
        decision_id: str = "",
        proposal_id: str = "",
        case_id: str = "",
        compensates: str = "",
        actor: str = "automation",
        trust_block: bool = False,
    ) -> ApplyResult:
        """Run one plan through every phase, or refuse with the codes that explain it.

        One writer at a time: a second apply that finds the vault lock held is blocked, so
        two processes can never interleave a transaction.
        """
        layout = vault_layout(self._context)
        if layout is None:
            return self._apply_locked(
                operations,
                subject=subject,
                mode=mode,
                decision_id=decision_id,
                proposal_id=proposal_id,
                case_id=case_id,
                compensates=compensates,
                actor=actor,
                trust_block=trust_block,
            )
        try:
            with exclusive_lock(layout.root / layout.disposable_dir / "locks" / "txn.lock"):
                return self._apply_locked(
                    operations,
                    subject=subject,
                    mode=mode,
                    decision_id=decision_id,
                    proposal_id=proposal_id,
                    case_id=case_id,
                    compensates=compensates,
                    actor=actor,
                    trust_block=trust_block,
                )
        except LockHeld:
            return ApplyResult(BLOCKED, ("BLOCKED_TRANSACTION",))

    def _apply_locked(
        self,
        operations: Sequence[Mapping[str, Any] | Any],
        *,
        subject: str,
        mode: str,
        decision_id: str = "",
        proposal_id: str = "",
        case_id: str = "",
        compensates: str = "",
        actor: str = "automation",
        trust_block: bool = False,
    ) -> ApplyResult:
        """The transaction itself, run while the vault lock is held."""
        if self._schema is None or self._receipt_schema is None or self._phases is None:
            return ApplyResult(REFUSED, ("TXN_PLAN_INVALID",))
        report = bundle_report(self._context)
        if report is None or not report.ok:
            return ApplyResult(BLOCKED, ("BLOCKED_CONTRACT_DRIFT",))
        if self.interrupted():
            return ApplyResult(
                BLOCKED,
                ("BLOCKED_TRANSACTION",),
                problems=tuple(item.transaction_id for item in self.interrupted()),
            )
        receipts = self.receipts()
        existing = pass_receipt_for(receipts, subject)
        if existing is not None:
            self._complete_case(case_id)
            return ApplyResult(REPLAY, ("TXN_ALREADY_APPLIED", "RECEIPT_REPLAY"), receipt=existing)
        touched = [
            str(_field(item, "source") or _field(item, "target"))
            if _field(item, "action") == "move_note"
            else str(_field(item, "target"))
            for item in operations
        ]
        touched += [
            str(_field(item, "target"))
            for item in operations
            if _field(item, "action") == "move_note"
        ]
        canonical = [posixpath.normpath(item).lower() for item in touched]
        if len(set(canonical)) != len(canonical):
            return ApplyResult(REFUSED, ("TXN_PLAN_INVALID",), problems=("duplicate targets",))
        if len(list(operations)) > self.max_operations():
            return ApplyResult(HELD, ("TXN_SCOPE_EXCEEDED",))
        if mode == MODE_AUTOMATIC and any(
            _field(item, "action") == "move_note" for item in operations
        ):
            return ApplyResult(REFUSED, ("LAYOUT_MOVE_NOT_REVIEWED",))
        if len({str(_field(item, "target")) for item in operations}) > self.max_notes_touched():
            return ApplyResult(HELD, ("POLICY_SCOPE_EXCEEDED",))
        planned, problems = self.plan(
            operations,
            actor=actor,
            trust_block=trust_block or bool(compensates),
            allow_exact=bool(compensates),
        )
        if problems:
            stale = [item for item in problems if item.startswith("TXN_BASE_HASH_STALE")]
            protected = [item for item in problems if item.startswith("ACCESS_PROTECTED_TAG")]
            denied = [
                item
                for item in problems
                if item.startswith("ACCESS_") and not item.startswith("ACCESS_PROTECTED_TAG")
            ]
            other = [
                item for item in problems if not item.startswith(("TXN_BASE_HASH_STALE", "ACCESS_"))
            ]
            if stale and not other and not denied:
                return ApplyResult(STALE, ("TXN_BASE_HASH_STALE",), problems=tuple(stale))
            if protected and not other and not denied and not stale:
                return ApplyResult(HELD, ("ACCESS_PROTECTED_TAG",), problems=tuple(protected))
            if denied and not other and not stale:
                codes = tuple(dict.fromkeys(item.split(":", 1)[0] for item in denied))
                return ApplyResult(REFUSED, codes, problems=tuple(denied))
            if any(item.startswith("TXN_TARGET_NOT_ALLOWLISTED") for item in problems):
                codes = ("TXN_TARGET_NOT_ALLOWLISTED",)
            elif other:
                codes = tuple(dict.fromkeys(item.split(":", 1)[0] for item in other))
            else:
                codes = ("TXN_BASE_HASH_STALE",)
            return ApplyResult(REFUSED, codes, problems=problems)
        layout = vault_layout(self._context)
        if layout is None:
            return ApplyResult(REFUSED, ("TXN_PLAN_INVALID",))
        moved = any(_field(item, "action") == "move_note" for item in operations)
        transaction = new_transaction(
            subject=subject,
            mode=mode,
            operations=planned,
            base_fingerprint=report.fingerprint,
            decision_id=decision_id,
            proposal_id=proposal_id,
            case_id=case_id,
            compensates=compensates,
        )
        staging = staging_dir_for(layout.root, layout.disposable_dir, transaction.transaction_id)
        backups = backups_dir_for(layout.root, layout.disposable_dir, transaction.transaction_id)
        folder = self.folder()
        assert folder is not None
        self._enter(PHASE_PREPARED)
        self._stage(staging, transaction.operations)
        transaction = self._record(transaction, PHASE_PREPARED, ("TXN_PREPARED",), folder)
        moved_targets = tuple(
            item.target
            for item in transaction.operations
            if self.live_hash(item.target) != item.before_hash
        )
        if moved_targets:
            # Someone wrote a target between planning and writing: nothing of ours is on disk yet.
            self._abandon(transaction, folder)
            return ApplyResult(STALE, ("TXN_BASE_HASH_STALE",), problems=moved_targets)
        self._enter(PHASE_FILES)
        self._write_files(layout.root, staging, transaction.operations)
        transaction = self._record(transaction, PHASE_FILES, ("TXN_FILES_APPLIED",), folder)
        self._enter(PHASE_BACKUP)
        self._record_backup(backups, staging, transaction)
        transaction = self._record(transaction, PHASE_BACKUP, ("TXN_BACKUP_RECORDED",), folder)
        self._enter(PHASE_COMMITTED)
        transaction = self._record(transaction, PHASE_COMMITTED, ("TXN_COMMITTED",), folder)
        self._enter(PHASE_FINALIZED)
        results = tuple(
            ResultHash(target=item.target, hash=self.live_hash(item.target))
            for item in transaction.operations
        )
        receipt = build_receipt(
            transaction,
            verdict="pass",
            reason_codes=("TXN_FINALIZED", "RECEIPT_WRITTEN")
            + (("LAYOUT_MOVE_IDENTITY_KEPT",) if moved else ()),
            result_hashes=results,
            changed=bool(transaction.operations),
        )
        receipts_folder = self.receipts_folder()
        assert receipts_folder is not None
        save_receipt(receipts_folder, receipt, self._receipt_schema)
        transaction = self._record(transaction, PHASE_FINALIZED, ("TXN_FINALIZED",), folder)
        if case_id:
            review = module_instance(self._context, "review")
            if review is not None:
                review.force_state(case_id, STATE_APPLIED)
        return ApplyResult(
            APPLIED,
            ("TXN_FINALIZED", "RECEIPT_WRITTEN")
            + (("LAYOUT_MOVE_IDENTITY_KEPT",) if moved else ()),
            transaction=transaction,
            receipt=receipt,
        )

    def _abandon(self, transaction: Transaction, folder: Path) -> None:
        """Close a journal that never wrote a file, without leaving a blocker behind."""
        moved = with_phase(transaction, PHASE_ABORTED, reason_codes=("TXN_BASE_HASH_STALE",))
        assert self._schema is not None
        save_transaction(folder, moved, self._schema)

    def _complete_case(self, case_id: str) -> None:
        """A receipt exists for this case's apply: the case is applied, whoever got here first."""
        review = module_instance(self._context, "review")
        if case_id and review is not None:
            review.force_state(case_id, STATE_APPLIED)

    def _enter(self, phase: str) -> None:
        """Stop the run at an injected point, before the phase's side effects."""
        if self.crash_at == phase:
            raise InjectedCrash(f"injected crash before the {phase} phase")

    def _record(
        self,
        transaction: Transaction,
        phase: str,
        codes: Sequence[str],
        folder: Path,
    ) -> Transaction:
        """Append one completed phase to the journal and write it."""
        previous = transaction.phase
        if previous and not self._phases.allows(previous, phase):
            raise TransactionViolation(
                f"a transaction cannot move from {previous!r} to {phase!r}",
                code="TXN_PHASE_INVALID",
                hint="The phase order is a pinned contract; never skip a phase.",
            )
        moved = with_phase(transaction, phase, reason_codes=codes)
        schema = self._schema
        if schema is None:
            raise TransactionViolation(
                "the transaction schema is not loaded",
                code="TXN_RECORD_INVALID",
            )
        save_transaction(folder, moved, schema)
        return moved

    def _stage(self, staging: Path, operations: Sequence[PlannedOperation]) -> None:
        """Copy the pre-bytes and stage the post-bytes in disposable space."""
        layout = vault_layout(self._context)
        if layout is None:
            return
        for operation in operations:
            source = layout.root / operation.target
            if source.is_file():
                _copy(source, staging / "pre" / operation.target)
            if operation.after_hash is not None:
                data = operation.exact or normalize_bytes(_body_of(operation))
                _write(staging / "post" / operation.target, data)

    def _write_files(
        self,
        root: Path,
        staging: Path,
        operations: Sequence[PlannedOperation],
    ) -> None:
        """Apply the post-bytes into the knowledge layer."""
        for operation in operations:
            target = root / operation.target
            if operation.after_hash is None:
                if target.is_file():
                    target.unlink()
                continue
            staged = staging / "post" / operation.target
            if not staged.is_file():
                raise TransactionViolation(
                    f"the staged bytes for {operation.target} are missing",
                    code="TXN_PLAN_INVALID",
                    hint="Re-prepare the transaction; staging is disposable, the plan is not.",
                )
            target.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_bytes(target, staged.read_bytes())

    def _record_backup(
        self,
        backups: Path,
        staging: Path,
        transaction: Transaction,
    ) -> None:
        """Copy the pre-state into the scoped backup folder and write its manifest."""
        layout = vault_layout(self._context)
        if layout is None:
            return
        entries: list[dict[str, Any]] = []
        for operation in transaction.operations:
            source = staging / "pre" / operation.target
            entry: dict[str, Any] = {
                "target": operation.target,
                "before_hash": operation.before_hash,
                "after_hash": operation.after_hash,
            }
            if source.is_file():
                copied = _copy(source, backups / "pre" / operation.target)
                entry["backup"] = copied.relative_to(layout.root).as_posix()
            entries.append(entry)
        backups.mkdir(parents=True, exist_ok=True)
        manifest = {
            "transaction_id": transaction.transaction_id,
            "operations": entries,
        }
        atomic_write_text(
            backups / "manifest.json",
            json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        )

    # -------------------------------------------------------------- decisions

    def apply_decision(self, decision_id: str) -> ApplyResult:
        """Apply what a human decided, re-validating against live state."""
        review = module_instance(self._context, "review")
        if review is None:
            return ApplyResult(REFUSED, ("TXN_PLAN_INVALID",))
        decision = review.decision(decision_id)
        if decision is None or decision.outcome not in ("recorded", "replay"):
            return ApplyResult(REFUSED, ("DECISION_UNKNOWN_CASE",), problems=(decision_id,))
        case = review.case(decision.case_id)
        if case is None:
            return ApplyResult(REFUSED, ("DECISION_UNKNOWN_CASE",), problems=(decision.case_id,))
        subject = f"decision:{decision_id}"
        existing = pass_receipt_for(self.receipts(), subject)
        if existing is not None:
            self._complete_case(case.case_id)
            return ApplyResult(REPLAY, ("TXN_ALREADY_APPLIED", "RECEIPT_REPLAY"), receipt=existing)
        if case.state in (STATE_APPLIED, STATE_CLOSED):
            # The case already reached a terminal state, possibly through its owning
            # module (a garden child, a language switch): the decision is finished
            # business, never a fatal plan error.
            return ApplyResult(REPLAY, ("TXN_ALREADY_APPLIED",))
        if case.state != "decided":
            return ApplyResult(REFUSED, ("TXN_PLAN_INVALID",), problems=(f"case {case.state}",))
        proposal = module_instance(self._context, "proposal")
        typed = (
            proposal.find(case.base.proposal_id)
            if proposal is not None and case.base.proposal_id
            else None
        )
        if typed is None:
            return self._apply_record_only(decision, case)
        operations: Sequence[Any] = typed.operations
        if decision.action == "modify" and decision.fields:
            operations, problem = with_human_fields(
                typed.operations, decision.fields, self.live_hash
            )
            if problem:
                return ApplyResult(REFUSED, ("TXN_PLAN_INVALID",), problems=(problem,))
        outcome = self.apply_operations(
            operations,
            subject=subject,
            mode="reviewed",
            decision_id=decision_id,
            proposal_id=typed.proposal_id,
            case_id=case.case_id,
            actor=_actor_of(decision),
        )
        if outcome.kind == REFUSED:
            # A plan the spine will not run must not leave the case stuck as `decided`.
            review = module_instance(self._context, "review")
            if review is not None:
                review.force_state(case.case_id, STATE_OPEN)
        return outcome

    def _apply_record_only(self, decision: Any, case: Any) -> ApplyResult:
        """Complete a decided case that carries no proposal: drift and trust drift.

        These cases are durable signals, not file plans: a drift approve re-captures
        the drifted bytes as a new source that supersedes the old capture (the old
        record is never rewritten), and a trust drift re-binds the note's tier block
        to its live bytes through the ordinary transaction spine.
        """
        kind = str(getattr(case, "kind", ""))
        action = str(getattr(decision, "action", ""))
        review = module_instance(self._context, "review")
        if kind == "drift" and action in ("approve", "modify"):
            layout = vault_layout(self._context)
            identity = module_instance(self._context, "identity")
            locator = next(
                (str(item.locator) for item in case.evidence if str(item.kind) == "locator"),
                "",
            )
            if layout is None or identity is None or not locator:
                return ApplyResult(REFUSED, ("TXN_PLAN_INVALID",), problems=(case.case_id,))
            try:
                identity.capture(layout.root / locator, supersede_locator=True)
            except RECORD_ERRORS as error:
                code = str(getattr(error, "code", "") or "TXN_PLAN_INVALID")
                return ApplyResult(REFUSED, (code,), problems=(locator,))
            if review is not None:
                review.force_state(case.case_id, STATE_APPLIED)
            return ApplyResult(APPLIED, ("SOURCE_CAPTURED",))
        if kind == "trust_change" and action in ("approve", "demote_silver"):
            trust = module_instance(self._context, "trust")
            target = next((str(item.target) for item in case.base.operations), "")
            if trust is None or not target:
                return ApplyResult(REFUSED, ("TXN_PLAN_INVALID",), problems=(case.case_id,))
            operation, codes = trust.rebind_operation(
                target, "silver" if action == "demote_silver" else ""
            )
            if operation is None:
                return ApplyResult(REFUSED, codes or ("TXN_PLAN_INVALID",), problems=(target,))
            return self.apply_operations(
                [operation],
                subject=f"decision:{decision.decision_id}",
                mode="reviewed",
                decision_id=decision.decision_id,
                case_id=case.case_id,
                trust_block=True,
            )
        return ApplyResult(REFUSED, ("TXN_PLAN_INVALID",), problems=(f"kind {kind}",))

    def apply_proposal(self, proposal_id: str, *, mode: str = "reviewed") -> ApplyResult:
        """Apply a durable typed proposal directly."""
        if mode == MODE_AUTOMATIC and self.promotion_budget() <= 0:
            return ApplyResult(HELD, ("POLICY_SCOPE_EXCEEDED",))
        proposal = module_instance(self._context, "proposal")
        typed = proposal.find(proposal_id) if proposal is not None else None
        if typed is None:
            return ApplyResult(REFUSED, ("TXN_PLAN_INVALID",), problems=(proposal_id,))
        return self.apply_operations(
            typed.operations,
            subject=f"proposal:{proposal_id}",
            mode=mode,
            proposal_id=proposal_id,
            actor="human" if mode == MODE_REVIEWED else "automation",
        )

    # ------------------------------------------------------------------- undo

    def undo(self, transaction_id: str) -> UndoResult:
        """Compensate one automatic promotion, or refuse with the reason."""
        transaction = self.transaction(transaction_id)
        if transaction is None:
            if self.transaction_is_broken(transaction_id):
                return UndoResult(REFUSED, ("TXN_RECORD_INVALID", "UNDO_REFUSED"))
            return UndoResult(REFUSED, ("TXN_NOT_FOUND", "UNDO_REFUSED"))
        receipts = self.receipts()
        originals = [
            item
            for item in receipts
            if item.transaction_id == transaction_id and item.verdict == "pass"
        ]
        if not originals:
            return UndoResult(REFUSED, ("UNDO_RECEIPT_MISSING", "UNDO_REFUSED"))
        if transaction.mode not in ("automatic", "compensation"):
            return UndoResult(REFUSED, ("UNDO_THROUGH_REVIEW", "UNDO_REFUSED"))
        if compensating_receipts(receipts, transaction_id):
            return UndoResult(REFUSED, ("UNDO_ALREADY_COMPENSATED", "UNDO_REFUSED"))
        for item in originals[0].result_hashes:
            if self.live_hash(item.target) != item.hash:
                return UndoResult(REFUSED, ("UNDO_HASH_MISMATCH", "UNDO_REFUSED"))
        layout = vault_layout(self._context)
        inverse: list[dict[str, Any]] = []
        for operation in transaction.operations:
            if operation.action == "create_note":
                inverse.append(
                    {
                        "action": "delete_note",
                        "target": operation.target,
                        "base_hash": operation.after_hash,
                        "body": "",
                    }
                )
                continue
            if layout is None:
                return UndoResult(REFUSED, ("RECOVERY_BACKUP_MISSING", "UNDO_REFUSED"))
            backup = (
                backups_dir_for(layout.root, layout.disposable_dir, transaction_id)
                / "pre"
                / operation.target
            )
            if not backup.is_file():
                return UndoResult(REFUSED, ("RECOVERY_BACKUP_MISSING", "UNDO_REFUSED"))
            inverse.append(
                {
                    "action": "revise_note",
                    "target": operation.target,
                    "base_hash": self.live_hash(operation.target),
                    "body": "",
                    "exact": backup.read_bytes(),
                }
            )
        applied = self.apply_operations(
            inverse,
            subject=f"undo:{transaction_id}",
            mode="compensation",
            compensates=transaction_id,
        )
        if applied.kind != APPLIED:
            return UndoResult(REFUSED, (*applied.codes, "UNDO_REFUSED"))
        return UndoResult(
            COMPENSATED,
            ("UNDO_APPLIED",),
            transaction=applied.transaction,
            receipt=applied.receipt,
        )

    # ------------------------------------------------------------- diagnostics

    def diagnostics(self) -> tuple[DiagnosticCheck, ...]:
        """Report the state of the transaction spine."""
        checks: list[DiagnosticCheck] = []
        folder = self.folder()
        if folder is None or self._schema is None or self._receipt_schema is None:
            return (
                DiagnosticCheck(
                    name="contract",
                    message="the transaction contract could not be loaded",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Check contracts/transaction_phases.json and the two schemas.",
                    module=self.name,
                ),
            )
        broken = broken_transactions(folder, self._schema) + broken_receipts(
            self.receipts_folder() or folder, self._receipt_schema
        )
        for name in broken:
            checks.append(
                DiagnosticCheck(
                    name="record-invalid",
                    message=f"{name} does not answer the pinned transaction schema",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Restore it from version control; the system never rewrites history.",
                    module=self.name,
                )
            )
        for item in self.interrupted():
            checks.append(
                DiagnosticCheck(
                    name="txn-interrupted",
                    message=f"{item.transaction_id} stopped in phase {item.phase}",
                    severity=DiagnosticSeverity.WARNING,
                    hint="Run kdx recover: it finishes or compensates, never guesses.",
                    module=self.name,
                )
            )
        committed_without_receipt = [
            item
            for item in self.transactions()
            if item.phase == PHASE_COMMITTED
            and not any(
                receipt.transaction_id == item.transaction_id for receipt in self.receipts()
            )
        ]
        for item in committed_without_receipt:
            checks.append(
                DiagnosticCheck(
                    name="receipt-missing",
                    message=f"{item.transaction_id} is committed with no terminal receipt",
                    severity=DiagnosticSeverity.WARNING,
                    hint="Run kdx recover: it completes the transaction from its commit.",
                    module=self.name,
                )
            )
        checks.append(
            DiagnosticCheck(
                name="transactions",
                message=(
                    f"{len(self.transactions())} journals, "
                    f"{len(self.interrupted())} interrupted, "
                    f"{len(self.receipts())} receipts"
                ),
                severity=DiagnosticSeverity.INFO,
                module=self.name,
            )
        )
        return tuple(checks)

    def health(self) -> dict[str, Any]:
        """Report the transaction spine for the control plane."""
        journals = self.transactions()
        folder = self.folder()
        broken: list[str] = []
        if folder is not None and self._schema is not None:
            broken = list(broken_transactions(folder, self._schema))
            receipts = self.receipts_folder()
            if receipts is not None and self._receipt_schema is not None:
                broken += list(broken_receipts(receipts, self._receipt_schema))
        return {
            "journals": len(journals),
            "interrupted": len([item for item in journals if item.phase in NON_TERMINAL]),
            "finalized": len([item for item in journals if item.phase == PHASE_FINALIZED]),
            "recovered": len([item for item in journals if item.phase == PHASE_RECOVERED]),
            "aborted": len([item for item in journals if item.phase == PHASE_ABORTED]),
            "receipts": len(self.receipts()),
            "invalid": len(broken),
            "invalid_records": sorted(broken)[:8],
            "promotion_mode": self.promotion_mode(),
        }

    # -------------------------------------------------------------------- cli

    def register_cli(self, surface: CliSurface) -> None:
        """Add the apply, promote, undo, and txn commands."""
        surface.add_command(
            CliCommand(
                name="apply",
                outcome_codes=OUTCOME_CODES,
                help="Apply what a human decided, through a phase-checkpointed transaction.",
                module_name=self.name,
                handler=_apply_command,
                args=(
                    CliArgument(
                        ("decision_id",),
                        dest="decision_id",
                        nargs="?",
                        default="",
                        help="The decision to apply.",
                    ),
                    *json_arg(),
                ),
            )
        )
        surface.add_command(
            CliCommand(
                name="promote",
                outcome_codes=OUTCOME_CODES,
                help="The bounded automatic promotion path; always undoable.",
                module_name=self.name,
                handler=_promote_command,
                args=(
                    CliArgument(
                        ("proposal_id",),
                        dest="proposal_id",
                        nargs="?",
                        default="",
                        help="The accepted proposal to promote.",
                    ),
                    *json_arg(),
                ),
            )
        )
        surface.add_command(
            CliCommand(
                name="undo",
                outcome_codes=OUTCOME_CODES,
                help="Compensate an automatic promotion; never a history rewrite.",
                module_name=self.name,
                handler=_undo_command,
                args=(
                    CliArgument(
                        ("transaction_id",),
                        dest="transaction_id",
                        nargs="?",
                        default="",
                        help="The transaction to compensate.",
                    ),
                    *json_arg(),
                ),
            )
        )
        surface.add_command(
            CliCommand(
                name="journal",
                outcome_codes=OUTCOME_CODES,
                help="Read the transaction journals and their health.",
                module_name=self.name,
                subcommands=(
                    CliCommand(
                        name="show",
                        help="Show one transaction journal.",
                        module_name=self.name,
                        handler=_show_command,
                        args=(
                            CliArgument(
                                ("transaction_id",),
                                dest="transaction_id",
                                nargs="?",
                                default="",
                                help="The transaction id to show.",
                            ),
                            *json_arg(),
                        ),
                    ),
                    CliCommand(
                        name="list",
                        help="List the transaction journals.",
                        module_name=self.name,
                        handler=_list_command,
                        args=json_arg(),
                    ),
                    CliCommand(
                        name="health",
                        help="Report interrupted journals without touching them.",
                        module_name=self.name,
                        handler=_health_command,
                        args=json_arg(),
                    ),
                ),
            )
        )


def _phase_code(phase: str) -> str:
    """Return the registered code that names one journal phase."""
    if phase in ("aborted", "recovered"):
        return "TXN_INTERRUPTED"
    return f"TXN_{phase.upper()}" if phase else "TXN_INTERRUPTED"


def _txn(request: CliRequest) -> Any:
    """Return the transaction module through the registry, or None."""
    return module_instance(request.context, "txn")


def _field(item: Any, name: str) -> str:
    """Read one string field from a mapping or an object."""
    if isinstance(item, Mapping):
        return str(item.get(name, "") or "")
    return str(getattr(item, name, "") or "")


def _optional_field(item: Any, name: str) -> str | None:
    """Read one optional string field from a mapping or an object."""
    value = item.get(name) if isinstance(item, Mapping) else getattr(item, name, None)
    return None if value is None else str(value)


def _actor_of(decision: Any) -> str:
    """Name the kind of actor behind a decision: a person, or a machine reviewer.

    Access rules differ for the two (a human-authored synthesis can only be revised by a
    person). The reviewer module records its decisions as ``machine:<model>``; every other
    decision was taken by a person.
    """
    return "automation" if str(getattr(decision, "actor", "")).startswith("machine:") else "human"


def _body_of(operation: PlannedOperation) -> str:
    """Return the body staged for one planned operation."""
    return operation.body


def _copy(source: Path, destination: Path) -> Path:
    """Copy bytes through a disposable path, creating parents."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(destination, source.read_bytes())
    return destination


def _write(destination: Path, data: bytes) -> Path:
    """Write bytes through a disposable path, creating parents."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(destination, data)
    return destination


def _outcome(
    request: CliRequest,
    verdict: str,
    band: int,
    codes: Sequence[str],
    data: Mapping[str, Any],
) -> int:
    """Render one transaction outcome."""
    registry = reason_registry(request.context)
    details = tuple(detail_or_plain(registry, code) for code in codes)
    return emit(
        Outcome(verdict=verdict, band=band, details=details, data=dict(data)),
        as_json=bool(request.flag("as_json")),
    )


def _result_data(result: Any) -> dict[str, Any]:
    """Return the command-facing view of an apply or undo result."""
    data: dict[str, Any] = {}
    if result.transaction is not None:
        data["transaction_id"] = result.transaction.transaction_id
        data["phase"] = result.transaction.phase
        data["mode"] = result.transaction.mode
    if result.receipt is not None:
        data["receipt_id"] = result.receipt.receipt_id
        data["verdict"] = result.receipt.verdict
        data["changed"] = result.receipt.changed
    if result.problems:
        data["problems"] = list(result.problems)
    return data


def _apply_command(request: CliRequest) -> int:
    """Apply one decision."""
    module = _txn(request)
    if module is None:
        return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})
    result = module.apply_decision(str(request.option("decision_id", "")))
    return _outcome(
        request, result.kind, BAND_FOR_KIND[result.kind], result.codes, _result_data(result)
    )


def _promote_command(request: CliRequest) -> int:
    """Run the bounded automatic promotion path."""
    module = _txn(request)
    if module is None:
        return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})
    if module.promotion_mode() != "automatic":
        return _outcome(
            request,
            "refused",
            int(ExitBand.VALIDATION_FAILED),
            ("TXN_MODE_NOT_ALLOWED",),
            {"promotion_mode": module.promotion_mode()},
        )
    result = module.apply_proposal(str(request.option("proposal_id", "")), mode="automatic")
    return _outcome(
        request, result.kind, BAND_FOR_KIND[result.kind], result.codes, _result_data(result)
    )


def _undo_command(request: CliRequest) -> int:
    """Compensate one transaction."""
    module = _txn(request)
    if module is None:
        return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})
    result = module.undo(str(request.option("transaction_id", "")))
    if result.kind == COMPENSATED:
        return _outcome(
            request, result.kind, int(ExitBand.DONE), result.codes, _result_data(result)
        )
    band = (
        int(ExitBand.UNDO_REFUSED)
        if "UNDO_RECEIPT_MISSING" not in result.codes
        else int(ExitBand.VALIDATION_FAILED)
    )
    if "TXN_NOT_FOUND" in result.codes or "TXN_RECORD_INVALID" in result.codes:
        band = int(ExitBand.VALIDATION_FAILED)
    return _outcome(request, result.kind, band, result.codes, _result_data(result))


def _show_command(request: CliRequest) -> int:
    """Show one journal."""
    module = _txn(request)
    if module is None:
        return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})
    transaction = module.transaction(str(request.option("transaction_id", "")))
    if transaction is None:
        txn_id = str(request.option("transaction_id", ""))
        if module.transaction_is_broken(txn_id):
            return _outcome(
                request,
                "invalid",
                int(ExitBand.VALIDATION_FAILED),
                ("TXN_RECORD_INVALID",),
                {"transaction_id": txn_id},
            )
        return _outcome(
            request, "not_found", int(ExitBand.VALIDATION_FAILED), ("TXN_NOT_FOUND",), {}
        )
    return _outcome(
        request,
        "shown",
        int(ExitBand.DONE),
        (_phase_code(transaction.phase),),
        {"transaction": transaction.as_dict()},
    )


def _list_command(request: CliRequest) -> int:
    """List the journals."""
    module = _txn(request)
    if module is None:
        return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})
    journals = module.transactions()
    return _outcome(
        request,
        "listed",
        int(ExitBand.DONE),
        ("TXN_FINALIZED",) if journals else ("RECOVERY_NOTHING_TO_DO",),
        {"transactions": [item.as_dict() for item in journals], "count": len(journals)},
    )


def _health_command(request: CliRequest) -> int:
    """Report interrupted journals without touching anything."""
    module = _txn(request)
    if module is None:
        return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})
    stuck = module.interrupted()
    health = module.health()
    broken = int(health.get("invalid", 0))
    if stuck:
        verdict, codes = "interrupted", ("TXN_INTERRUPTED",)
    elif broken:
        verdict, codes = "invalid", ("TXN_RECORD_INVALID",)
    else:
        verdict, codes = "healthy", ("RECOVERY_NOTHING_TO_DO",)
    return _outcome(
        request,
        verdict,
        int(ExitBand.DONE),
        codes,
        {"interrupted": [item.transaction_id for item in stuck], "health": health},
    )


MODULE = TxnModule()
