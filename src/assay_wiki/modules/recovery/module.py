"""recovery: finish or compensate, never guess.

A journal that never reached a terminal phase is a fact about the last crash, not a
question. The pinned phase contract says what each interrupted phase means, and recovery
acts on that table alone: abort what never touched the vault, compensate what did, and
complete what was already committed. Post-crash human bytes are never overwritten.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from korodexios_core import (
    CliCommand,
    CliRequest,
    CliSurface,
    ConfigSchema,
    CoreContext,
    DiagnosticCheck,
    DiagnosticSeverity,
    Module,
)

from assay_wiki.contract.exitbands import OUTCOME_CODES, ExitBand
from assay_wiki.contract.validate import load_schema
from assay_wiki.domain.cases import STATE_APPLIED
from assay_wiki.domain.fsio import LockHeld, atomic_write_bytes, exclusive_lock
from assay_wiki.domain.ids import id_path
from assay_wiki.domain.reasons import Outcome
from assay_wiki.domain.receipts import (
    RECEIPT_SCHEMA,
    ResultHash,
    build_receipt,
    load_receipt,
    save_receipt,
)
from assay_wiki.domain.services import (
    contract_dir_of,
    module_instance,
    reason_registry,
    vault_layout,
)
from assay_wiki.domain.transactions import (
    PHASE_ABORTED,
    PHASE_FINALIZED,
    PHASE_RECOVERED,
    TXN_SCHEMA,
    Transaction,
    broken_transactions,
    hash_of,
    save_transaction,
    staging_dir_for,
    with_phase,
)
from assay_wiki.domain.verdict import Blocker
from assay_wiki.errors import AssayError, TransactionViolation
from assay_wiki.presentation import detail_or_plain, emit, json_arg

NOTHING = "nothing"
ABORTED = "aborted"
COMPENSATED = "compensated"
FINISHED = "finished"
CONFLICT = "conflict"
REFUSED = "refused"

BAND_FOR_KIND = {
    NOTHING: int(ExitBand.NO_WORK),
    ABORTED: int(ExitBand.DONE),
    COMPENSATED: int(ExitBand.DONE),
    FINISHED: int(ExitBand.DONE),
    CONFLICT: int(ExitBand.CONFLICT),
    REFUSED: int(ExitBand.VALIDATION_FAILED),
}


class RecoveryResult:
    """What one recovery pass did, and the codes that say why."""

    def __init__(
        self,
        kind: str,
        codes: Sequence[str],
        transactions: Sequence[Transaction] = (),
        receipts: Sequence[Any] = (),
        problems: Sequence[str] = (),
    ) -> None:
        """Record the outcome of one pass."""
        self.kind = kind
        self.codes = tuple(codes)
        self.transactions = tuple(transactions)
        self.receipts = tuple(receipts)
        self.problems = tuple(problems)


class RecoveryModule(Module):
    """The crash-recovery pass over the transaction journals."""

    name = "recovery"
    description = "Crash recovery over the transaction journals: finish or compensate, never guess."
    version = "0.2.6"

    def __init__(self) -> None:
        super().__init__()
        self._context: CoreContext | None = None
        self._schema: Any = None
        self._receipt_schema: Any = None

    def init(self, context: CoreContext) -> None:
        """Load the pinned schemas and register the change-gate blocker."""
        self._context = context
        root = contract_dir_of(context)
        if root is not None:
            self._schema = load_schema(root, TXN_SCHEMA)
            self._receipt_schema = load_schema(root, RECEIPT_SCHEMA)
        self._register_blocker()

    def _register_blocker(self) -> None:
        """An interrupted journal blocks the change gate."""
        preflight = module_instance(self._context, "preflight")
        if preflight is None:
            return
        register = getattr(preflight, "register_blocker_source", None)
        if register is None:
            return
        try:
            register("txn-interrupted", self._blockers)
        except (AssayError, OSError, ValueError):
            return

    def _blockers(self) -> tuple[Blocker, ...]:
        """Return one blocker per interrupted journal."""
        layout = vault_layout(self._context)
        blockers: list[Blocker] = []
        for name in self.broken():
            blockers.append(
                Blocker(
                    code="BLOCKED_TRANSACTION",
                    message=f"{name} cannot be read, so its transaction cannot be recovered",
                    paths=(
                        (Path(layout.durable_dir) / "transactions" / name).as_posix()
                        if layout is not None
                        else name,
                    ),
                    source=self.name,
                )
            )
        for item in self.interrupted():
            path = ""
            if layout is not None:
                journal = (
                    id_path(layout.root
                    / layout.durable_dir
                    / "transactions", item.transaction_id)
                )
                path = journal.relative_to(layout.root).as_posix()
            blockers.append(
                Blocker(
                    code="BLOCKED_TRANSACTION",
                    message=f"{item.transaction_id} stopped in phase {item.phase}",
                    paths=(path,),
                    source=self.name,
                )
            )
        return tuple(blockers)

    def config_schema(self) -> ConfigSchema:
        """Recovery has no configuration: the contract table is the policy."""
        return ConfigSchema(module=self.name, fields=())

    def interrupted(self) -> tuple[Transaction, ...]:
        """Return the journals that never reached a terminal phase."""
        txn = module_instance(self._context, "txn")
        if txn is None:
            return ()
        found: tuple[Transaction, ...] = txn.interrupted()
        return found

    def report(self) -> tuple[Transaction, ...]:
        """Return the journals recovery would act on, touching nothing."""
        return self.interrupted()

    def broken(self) -> tuple[str, ...]:
        """Return journal names that do not answer the pinned schema."""
        txn = module_instance(self._context, "txn")
        folder = txn.folder() if txn is not None else None
        if folder is None or self._schema is None:
            return ()
        return broken_transactions(folder, self._schema)

    def recover(self) -> RecoveryResult:
        """Finish or compensate every interrupted journal, per the pinned table."""
        layout_for_lock = vault_layout(self._context)
        if layout_for_lock is None:
            return self._recover_locked()
        try:
            with exclusive_lock(
                layout_for_lock.root / layout_for_lock.disposable_dir / "locks" / "txn.lock"
            ):
                return self._recover_locked()
        except LockHeld:
            return RecoveryResult(CONFLICT, ("BLOCKED_TRANSACTION",))

    def _recover_locked(self) -> RecoveryResult:
        """The recovery pass itself, run while this process holds the vault lock."""
        broken = self.broken()
        stuck = self.interrupted()
        if broken and not stuck:
            return RecoveryResult(REFUSED, ("TXN_RECORD_INVALID",), problems=broken)
        if not stuck:
            return RecoveryResult(NOTHING, ("RECOVERY_NOTHING_TO_DO",))
        txn = module_instance(self._context, "txn")
        folder = txn.folder() if txn is not None else None
        receipts_folder = txn.receipts_folder() if txn is not None else None
        layout = vault_layout(self._context)
        if (
            folder is None
            or receipts_folder is None
            or layout is None
            or self._schema is None
            or self._receipt_schema is None
        ):
            return RecoveryResult(REFUSED, ("TXN_RECORD_INVALID",))
        phases = txn.phase_contract()
        outcomes: list[Transaction] = []
        written: list[Any] = []
        codes: list[str] = ["RECOVERY_STARTED"]
        for transaction in stuck:
            action = phases.crash_recovery.get(transaction.phase, "abort")
            if action == "abort" and self._touched(transaction):
                # The journal says nothing was written, but the files say otherwise: the
                # writes happen before their phase is recorded. Put the vault back.
                action = "compensate"
            if action == "abort":
                moved, receipt = self._abort(transaction, folder, receipts_folder, codes)
            elif action == "complete":
                moved, receipt = self._complete(transaction, folder, receipts_folder, codes)
            else:
                try:
                    outcome = self._compensate(
                        transaction,
                        folder,
                        receipts_folder,
                        layout.root,
                        layout.disposable_dir,
                        codes,
                    )
                except TransactionViolation as exc:
                    return RecoveryResult(
                        REFUSED,
                        (exc.code,),
                        problems=(transaction.transaction_id,),
                    )
                if outcome is None:
                    return RecoveryResult(
                        CONFLICT,
                        ("RECOVERY_CONFLICT",),
                        problems=(transaction.transaction_id,),
                    )
                moved, receipt = outcome
            outcomes.append(moved)
            if receipt is not None:
                written.append(receipt)
        phases_seen = [item.phase for item in outcomes]
        if broken:
            codes.append("TXN_RECORD_INVALID")
        if PHASE_RECOVERED in phases_seen:
            return RecoveryResult(
                COMPENSATED,
                (*codes, "RECOVERY_COMPLETED"),
                transactions=outcomes,
                receipts=written,
                problems=broken,
            )
        if PHASE_FINALIZED in phases_seen:
            return RecoveryResult(
                FINISHED,
                (*codes, "RECOVERY_FINISHED"),
                transactions=outcomes,
                receipts=written,
                problems=broken,
            )
        return RecoveryResult(
            ABORTED, tuple(codes), transactions=outcomes, receipts=written, problems=broken
        )

    def _touched(self, transaction: Transaction) -> bool:
        """Whether any target no longer holds the bytes the transaction started from."""
        return any(
            item.after_hash != item.before_hash and self._live_hash(item.target) == item.after_hash
            for item in transaction.operations
        )

    def _abort(
        self,
        transaction: Transaction,
        folder: Path,
        receipts_folder: Path,
        codes: list[str],
    ) -> tuple[Transaction, Any]:
        """Close a journal that never touched the vault."""
        moved = with_phase(
            transaction, PHASE_ABORTED, reason_codes=("TXN_INTERRUPTED", "RECOVERY_STARTED")
        )
        save_transaction(folder, moved, self._schema)
        results = tuple(
            ResultHash(target=item.target, hash=self._live_hash(item.target))
            for item in transaction.operations
        )
        receipt = build_receipt(
            moved,
            verdict="failed",
            reason_codes=("TXN_INTERRUPTED", "RECOVERY_STARTED"),
            result_hashes=results,
            changed=False,
            subject=f"transaction:{transaction.transaction_id}",
        )
        save_receipt(receipts_folder, receipt, self._receipt_schema)
        codes.extend(("TXN_INTERRUPTED", "RECEIPT_WRITTEN"))
        return moved, receipt

    def _complete(
        self,
        transaction: Transaction,
        folder: Path,
        receipts_folder: Path,
        codes: list[str],
    ) -> tuple[Transaction, Any]:
        """Finish a transaction from its commit: the work is already durable."""
        moved = with_phase(transaction, PHASE_FINALIZED, reason_codes=("RECOVERY_FINISHED",))
        save_transaction(folder, moved, self._schema)
        results = tuple(
            ResultHash(target=item.target, hash=self._live_hash(item.target))
            for item in transaction.operations
        )
        receipt = build_receipt(
            moved,
            verdict="pass",
            reason_codes=("RECOVERY_FINISHED", "RECEIPT_WRITTEN"),
            result_hashes=results,
            changed=bool(transaction.operations),
        )
        existing = id_path(receipts_folder, receipt.receipt_id)
        if existing.is_file():
            # The transaction saved its receipt and died before recording `finalized`.
            receipt = load_receipt(existing, self._receipt_schema)
        else:
            save_receipt(receipts_folder, receipt, self._receipt_schema)
        if transaction.case_id:
            review = module_instance(self._context, "review")
            if review is not None:
                review.force_state(transaction.case_id, STATE_APPLIED)
        codes.extend(("RECOVERY_FINISHED", "RECEIPT_WRITTEN"))
        return moved, receipt

    def _compensate(
        self,
        transaction: Transaction,
        folder: Path,
        receipts_folder: Path,
        root: Path,
        disposable: str,
        codes: list[str],
    ) -> tuple[Transaction, Any] | None:
        """Put the vault back to what it was before the transaction started."""
        staging = staging_dir_for(root, disposable, transaction.transaction_id)
        backups = Path(root) / disposable / "backups" / transaction.transaction_id
        for operation in transaction.operations:
            live = self._live_hash(operation.target)
            if live == operation.before_hash:
                continue
            if live != operation.after_hash:
                return None
        for operation in transaction.operations:
            live = self._live_hash(operation.target)
            if live == operation.before_hash:
                continue
            target = root / operation.target
            if operation.before_hash is None:
                if target.is_file():
                    target.unlink()
                continue
            source = staging / "pre" / operation.target
            if not source.is_file():
                source = backups / "pre" / operation.target
            if not source.is_file():
                raise TransactionViolation(
                    f"the staged pre-state for {operation.target} is gone",
                    code="RECOVERY_BACKUP_MISSING",
                    hint="Leave the journal as it is and restore the backup by hand.",
                )
            target.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_bytes(target, source.read_bytes())
        moved = with_phase(transaction, PHASE_RECOVERED, reason_codes=("RECOVERY_COMPLETED",))
        save_transaction(folder, moved, self._schema)
        results = tuple(
            ResultHash(target=item.target, hash=self._live_hash(item.target))
            for item in transaction.operations
        )
        receipt = build_receipt(
            moved,
            verdict="pass",
            reason_codes=("RECOVERY_COMPLETED", "RECEIPT_WRITTEN"),
            result_hashes=results,
            changed=bool(transaction.operations),
            subject=f"transaction:{transaction.transaction_id}",
        )
        save_receipt(receipts_folder, receipt, self._receipt_schema)
        codes.extend(("RECOVERY_COMPLETED", "RECEIPT_WRITTEN"))
        return moved, receipt

    def _live_hash(self, target: str) -> str | None:
        """Return the hash of the live bytes at a vault-relative target."""
        txn = module_instance(self._context, "txn")
        if txn is not None:
            live: str | None = txn.live_hash(target)
            return live
        layout = vault_layout(self._context)
        if layout is None:
            return None
        path = layout.root / target
        return hash_of(path.read_bytes()) if path.is_file() else None

    def diagnostics(self) -> tuple[DiagnosticCheck, ...]:
        """Report interrupted journals and unreadable ones."""
        checks: list[DiagnosticCheck] = []
        for name in self.broken():
            checks.append(
                DiagnosticCheck(
                    name="record-invalid",
                    message=f"{name} does not answer the pinned transaction schema",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Restore it from version control before recovering.",
                    module=self.name,
                )
            )
        for item in self.interrupted():
            checks.append(
                DiagnosticCheck(
                    name="txn-interrupted",
                    message=f"{item.transaction_id} stopped in phase {item.phase}",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Run kdx recover: it finishes or compensates, never guesses.",
                    module=self.name,
                )
            )
        checks.append(
            DiagnosticCheck(
                name="recovery",
                message=f"{len(self.interrupted())} interrupted journals",
                severity=DiagnosticSeverity.INFO,
                module=self.name,
            )
        )
        return tuple(checks)

    def health(self) -> dict[str, Any]:
        """Report the recovery surface for the control plane."""
        return {
            "interrupted": [item.transaction_id for item in self.interrupted()],
            "broken": list(self.broken()),
        }

    def register_cli(self, surface: CliSurface) -> None:
        """Add the recover commands."""
        surface.add_command(
            CliCommand(
                name="recover",
                outcome_codes=OUTCOME_CODES,
                help="Finish or compensate every interrupted transaction.",
                module_name=self.name,
                handler=_recover_command,
                args=json_arg(),
                subcommands=(
                    CliCommand(
                        name="show",
                        help="Report interrupted journals without touching them.",
                        module_name=self.name,
                        handler=_report_command,
                        args=json_arg(),
                    ),
                ),
            )
        )


def _recovery(request: CliRequest) -> Any:
    """Return the recovery module through the registry, or None."""
    return module_instance(request.context, "recovery")


def _outcome(
    request: CliRequest,
    verdict: str,
    band: int,
    codes: Sequence[str],
    data: dict[str, Any],
) -> int:
    """Render one recovery outcome."""
    registry = reason_registry(request.context)
    details = tuple(detail_or_plain(registry, code) for code in codes)
    return emit(
        Outcome(verdict=verdict, band=band, details=details, data=data),
        as_json=bool(request.flag("as_json")),
    )


def _recover_command(request: CliRequest) -> int:
    """Run one recovery pass."""
    module = _recovery(request)
    if module is None:
        return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})
    result = module.recover()
    data = {
        "transactions": [item.transaction_id for item in result.transactions],
        "receipts": [item.receipt_id for item in result.receipts],
        "problems": list(result.problems),
    }
    return _outcome(request, result.kind, BAND_FOR_KIND[result.kind], result.codes, data)


def _report_command(request: CliRequest) -> int:
    """Report interrupted journals without touching anything."""
    module = _recovery(request)
    if module is None:
        return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})
    stuck = module.report()
    return _outcome(
        request,
        "interrupted" if stuck else "healthy",
        int(ExitBand.DONE),
        ("TXN_INTERRUPTED",) if stuck else ("RECOVERY_NOTHING_TO_DO",),
        {
            "interrupted": [
                {"transaction_id": item.transaction_id, "phase": item.phase} for item in stuck
            ],
            "broken": list(module.broken()),
        },
    )


MODULE = RecoveryModule()
