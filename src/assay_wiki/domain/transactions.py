"""Transactions: phase-checkpointed, allowlisted mutation of the knowledge layer.

A plan is frozen from an approved decision, journaled before each phase runs, staged in
disposable space, applied, backed up, committed, and finalized by a receipt. A crash always
leaves a journal that names the last completed phase, so recovery can finish or compensate
instead of guessing.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from ..errors import TransactionViolation
from ..version import stamps
from .assignment import now_iso
from .fsio import atomic_write_text
from .ids import id_path
from .jsonio import loads as json_loads

TXN_SCHEMA: Final[str] = "schemas/transaction.schema.json"
PHASE_CONTRACT: Final[str] = "transaction_phases.json"
ID_PREFIX: Final[str] = "tx-"
ID_HEX: Final[int] = 16

PHASE_PREPARED: Final[str] = "prepared"
PHASE_FILES: Final[str] = "files_applied"
PHASE_BACKUP: Final[str] = "backup_recorded"
PHASE_COMMITTED: Final[str] = "committed"
PHASE_FINALIZED: Final[str] = "finalized"
PHASE_ABORTED: Final[str] = "aborted"
PHASE_RECOVERED: Final[str] = "recovered"
PHASES: Final[tuple[str, ...]] = (
    PHASE_PREPARED,
    PHASE_FILES,
    PHASE_BACKUP,
    PHASE_COMMITTED,
    PHASE_FINALIZED,
)
NON_TERMINAL: Final[tuple[str, ...]] = PHASES[:-1]
MODES: Final[tuple[str, ...]] = ("reviewed", "automatic", "compensation", "recovery")

RECOVERY_CODES: Final[tuple[str, ...]] = (
    "RECOVERY_STARTED",
    "RECOVERY_COMPLETED",
    "RECOVERY_FINISHED",
    "RECOVERY_CONFLICT",
    "RECOVERY_NOTHING_TO_DO",
    "RECOVERY_BACKUP_MISSING",
)
COMPENSATION_CODES: Final[tuple[str, ...]] = (
    "UNDO_APPLIED",
    "UNDO_REFUSED",
    "UNDO_HASH_MISMATCH",
    "UNDO_THROUGH_REVIEW",
    "UNDO_ALREADY_COMPENSATED",
    "UNDO_RECEIPT_MISSING",
)


EMITTED_CODES: Final[tuple[str, ...]] = (
    "TXN_PREPARED",
    "TXN_FILES_APPLIED",
    "TXN_BACKUP_RECORDED",
    "TXN_COMMITTED",
    "TXN_FINALIZED",
    "TXN_INTERRUPTED",
    "TXN_PHASE_INVALID",
    "TXN_PLAN_INVALID",
    "TXN_TARGET_NOT_ALLOWLISTED",
    "TXN_BASE_HASH_STALE",
    "TXN_SCOPE_EXCEEDED",
    "TXN_ALREADY_APPLIED",
    "TXN_RECORD_INVALID",
    "TXN_NOT_FOUND",
    "TXN_MODE_NOT_ALLOWED",
    "BLOCKED_TRANSACTION",
    *RECOVERY_CODES,
    *COMPENSATION_CODES,
)


@dataclass(frozen=True, slots=True)
class JournalEntry:
    """One completed phase, with the moment it was recorded."""

    phase: str
    at: str

    def as_dict(self) -> dict[str, Any]:
        """Return the record shape."""
        return {"phase": self.phase, "at": self.at}


@dataclass(frozen=True, slots=True)
class PlannedOperation:
    """One mutation: the target, the bytes it replaces, the bytes it writes."""

    action: str
    target: str
    before_hash: str | None
    after_hash: str | None
    staged_pre: str = ""
    staged_post: str = ""
    body: str = ""
    exact: bytes = b""

    def as_dict(self) -> dict[str, Any]:
        """Return the record shape."""
        return {
            "action": self.action,
            "target": self.target,
            "before_hash": self.before_hash,
            "after_hash": self.after_hash,
            "staged_pre": self.staged_pre,
            "staged_post": self.staged_post,
        }


@dataclass(frozen=True, slots=True)
class Transaction:
    """The durable journal of one mutation."""

    transaction_id: str
    subject: str
    mode: str
    phase: str
    operations: tuple[PlannedOperation, ...]
    journal: tuple[JournalEntry, ...]
    base_fingerprint: str
    created_at: str
    updated_at: str
    compensates: str = ""
    decision_id: str = ""
    proposal_id: str = ""
    case_id: str = ""
    reason_codes: tuple[str, ...] = ()
    stamps: Mapping[str, str] = field(default_factory=dict)

    def as_record(self) -> dict[str, Any]:
        """Return the durable record shape the pinned schema describes."""
        return {
            "transaction_id": self.transaction_id,
            "subject": self.subject,
            "mode": self.mode,
            "phase": self.phase,
            "operations": [item.as_dict() for item in self.operations],
            "journal": [item.as_dict() for item in self.journal],
            "compensates": self.compensates,
            "decision_id": self.decision_id,
            "proposal_id": self.proposal_id,
            "case_id": self.case_id,
            "base_fingerprint": self.base_fingerprint,
            "reason_codes": list(self.reason_codes),
            "stamps": dict(self.stamps),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    def validate(self, schema: Mapping[str, Any]) -> tuple[str, ...]:
        """Return every way this record breaks the pinned schema."""
        from ..contract.validate import validate_payload

        return validate_payload(self.as_record(), schema)

    def as_dict(self) -> dict[str, Any]:
        """Return the command-facing view."""
        return self.as_record()


@dataclass(frozen=True, slots=True)
class PhaseContract:
    """The published phase order, its legal transitions, and the recovery table."""

    phases: tuple[str, ...]
    transitions: Mapping[str, tuple[str, ...]]
    terminal: tuple[str, ...]
    crash_recovery: Mapping[str, str]

    def allows(self, current: str, nxt: str) -> bool:
        """Say whether one phase may follow another."""
        return nxt in self.transitions.get(current, ())


def load_phase_contract(contract_dir: Path) -> PhaseContract:
    """Read the pinned phase contract; a missing one is a contract failure."""
    path = contract_dir / PHASE_CONTRACT
    if not path.is_file():
        raise TransactionViolation(
            f"the phase contract {path} is declared by the bundle and missing",
            code="TXN_PHASE_INVALID",
            hint="Restore contracts/transaction_phases.json.",
        )
    try:
        payload = json_loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise TransactionViolation(
            f"the phase contract {path} is not readable JSON: {exc}",
            code="TXN_PHASE_INVALID",
        ) from exc
    phases = payload.get("phases")
    transitions = payload.get("transitions")
    terminal = payload.get("terminal")
    recovery = payload.get("crash_recovery")
    if not isinstance(phases, list) or not isinstance(transitions, dict):
        raise TransactionViolation(
            f"the phase contract {path} needs 'phases' and 'transitions'",
            code="TXN_PHASE_INVALID",
        )
    if not isinstance(terminal, list) or not isinstance(recovery, dict):
        raise TransactionViolation(
            f"the phase contract {path} needs 'terminal' and 'crash_recovery'",
            code="TXN_PHASE_INVALID",
        )
    return PhaseContract(
        phases=tuple(str(item) for item in phases),
        transitions={
            str(key): tuple(str(entry) for entry in value)
            for key, value in transitions.items()
            if isinstance(value, list)
        },
        terminal=tuple(str(item) for item in terminal),
        crash_recovery={str(key): str(value) for key, value in recovery.items()},
    )


def plan_fingerprint(plan: Mapping[str, Any]) -> str:
    """Return the hash of a plan, the identity of one intended mutation."""
    return hashlib.sha256(json.dumps(dict(plan), sort_keys=True).encode("utf-8")).hexdigest()


def transaction_id_for(plan: Mapping[str, Any]) -> str:
    """Return the id of one plan: the same plan always gives the same id."""
    return f"{ID_PREFIX}{plan_fingerprint(plan)[:ID_HEX]}"


def normalize_bytes(body: str) -> bytes:
    """Normalize the bytes a note write produces: one trailing newline."""
    text = body.replace("\r\n", "\n")
    return (text.rstrip("\n") + "\n").encode("utf-8")


def hash_of(data: bytes) -> str:
    """Return the hash of exact bytes."""
    return hashlib.sha256(data).hexdigest()


def transactions_dir_for(layout_root: Path, durable_dir: str) -> Path:
    """Return the durable journal folder."""
    return layout_root / durable_dir / "transactions"


def staging_dir_for(layout_root: Path, disposable_dir: str, transaction_id: str) -> Path:
    """Return the disposable staging folder for one transaction."""
    return layout_root / disposable_dir / "staging" / transaction_id


def backups_dir_for(layout_root: Path, disposable_dir: str, transaction_id: str) -> Path:
    """Return the disposable backup folder for one transaction."""
    return layout_root / disposable_dir / "backups" / transaction_id


def new_transaction(
    *,
    subject: str,
    mode: str,
    operations: Sequence[PlannedOperation],
    base_fingerprint: str,
    decision_id: str = "",
    proposal_id: str = "",
    case_id: str = "",
    compensates: str = "",
) -> Transaction:
    """Build the journal for one plan, before any phase has run."""
    plan = {
        "subject": subject,
        "mode": mode,
        "compensates": compensates,
        "operations": [
            {
                "action": item.action,
                "target": item.target,
                "before_hash": item.before_hash,
                "after_hash": item.after_hash,
            }
            for item in operations
        ],
    }
    moment = now_iso()
    return Transaction(
        transaction_id=transaction_id_for(plan),
        subject=subject,
        mode=mode,
        phase="",
        operations=tuple(operations),
        journal=(),
        base_fingerprint=base_fingerprint,
        created_at=moment,
        updated_at=moment,
        compensates=compensates,
        decision_id=decision_id,
        proposal_id=proposal_id,
        case_id=case_id,
        stamps=dict(stamps()),
    )


def with_phase(
    transaction: Transaction,
    phase: str,
    *,
    reason_codes: Sequence[str] = (),
) -> Transaction:
    """Record that a phase completed; the journal only ever appends."""
    from dataclasses import replace

    return replace(
        transaction,
        phase=phase,
        journal=(*transaction.journal, JournalEntry(phase=phase, at=now_iso())),
        updated_at=now_iso(),
        reason_codes=tuple(reason_codes) if reason_codes else transaction.reason_codes,
    )


def save_transaction(folder: Path, transaction: Transaction, schema: Mapping[str, Any]) -> Path:
    """Write one journal, refusing to write one that breaks the pinned schema."""
    problems = transaction.validate(schema)
    if problems:
        raise TransactionViolation(
            "a transaction journal does not answer the pinned schema: " + "; ".join(problems[:4]),
            code="TXN_RECORD_INVALID",
            hint="Fix the code that built it; the schema is never relaxed to fit.",
        )
    folder.mkdir(parents=True, exist_ok=True)
    path = id_path(folder, transaction.transaction_id)
    atomic_write_text(path, json.dumps(transaction.as_record(), indent=2, sort_keys=True) + "\n")
    return path


def load_transaction(path: Path, schema: Mapping[str, Any]) -> Transaction:
    """Read one journal and check it against the pinned schema."""
    from ..contract.validate import validate_payload

    try:
        payload = json_loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise TransactionViolation(
            f"the transaction journal {path} is not readable JSON: {exc}",
            code="TXN_RECORD_INVALID",
        ) from exc
    problems = validate_payload(payload, schema)
    if problems:
        raise TransactionViolation(
            f"the transaction journal {path} does not answer the pinned schema: "
            + "; ".join(problems[:4]),
            code="TXN_RECORD_INVALID",
        )
    return Transaction(
        transaction_id=str(payload["transaction_id"]),
        subject=str(payload["subject"]),
        mode=str(payload["mode"]),
        phase=str(payload["phase"]),
        operations=tuple(
            PlannedOperation(
                action=str(item["action"]),
                target=str(item["target"]),
                before_hash=item.get("before_hash"),
                after_hash=item.get("after_hash"),
                staged_pre=str(item.get("staged_pre", "")),
                staged_post=str(item.get("staged_post", "")),
            )
            for item in payload["operations"]
        ),
        journal=tuple(
            JournalEntry(phase=str(item["phase"]), at=str(item["at"]))
            for item in payload["journal"]
        ),
        base_fingerprint=str(payload["base_fingerprint"]),
        created_at=str(payload["created_at"]),
        updated_at=str(payload["updated_at"]),
        compensates=str(payload["compensates"]),
        decision_id=str(payload["decision_id"]),
        proposal_id=str(payload["proposal_id"]),
        case_id=str(payload["case_id"]),
        reason_codes=tuple(str(item) for item in payload["reason_codes"]),
        stamps=dict(payload["stamps"]),
    )


def load_transactions(folder: Path, schema: Mapping[str, Any]) -> tuple[Transaction, ...]:
    """Read every readable journal, in sorted order."""
    if not folder.is_dir():
        return ()
    found: list[Transaction] = []
    for path in sorted(folder.glob("*.json")):
        try:
            found.append(load_transaction(path, schema))
        except TransactionViolation:
            continue
    return tuple(found)


def broken_transactions(folder: Path, schema: Mapping[str, Any]) -> tuple[str, ...]:
    """Return the journal names that do not answer the pinned schema."""
    if not folder.is_dir():
        return ()
    broken: list[str] = []
    for path in sorted(folder.glob("*.json")):
        try:
            load_transaction(path, schema)
        except TransactionViolation:
            broken.append(path.name)
    return tuple(broken)


def interrupted(transactions: Sequence[Transaction]) -> tuple[Transaction, ...]:
    """Return the journals that never reached a terminal phase."""
    return tuple(item for item in transactions if item.phase in NON_TERMINAL)


def load_allowlist(contract_dir: Path) -> tuple[Mapping[str, Any], tuple[str, ...]]:
    """Read the mutation allowlist and the forbidden prefixes."""
    path = contract_dir / "allowlist.json"
    if not path.is_file():
        raise TransactionViolation(
            f"the mutation allowlist {path} is declared by the bundle and missing",
            code="TXN_TARGET_NOT_ALLOWLISTED",
        )
    try:
        payload = json_loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise TransactionViolation(
            f"the mutation allowlist {path} is not readable JSON: {exc}",
            code="TXN_TARGET_NOT_ALLOWLISTED",
        ) from exc
    actions = payload.get("actions")
    prefixes = payload.get("forbidden_prefixes")
    if not isinstance(actions, list) or not isinstance(prefixes, list):
        raise TransactionViolation(
            f"the mutation allowlist {path} needs 'actions' and 'forbidden_prefixes'",
            code="TXN_TARGET_NOT_ALLOWLISTED",
        )
    rules: dict[str, Mapping[str, Any]] = {}
    for entry in actions:
        if isinstance(entry, dict) and entry.get("name"):
            rules[str(entry["name"])] = entry
    return rules, tuple(str(item) for item in prefixes)


__all__ = [
    "COMPENSATION_CODES",
    "EMITTED_CODES",
    "ID_HEX",
    "ID_PREFIX",
    "MODES",
    "NON_TERMINAL",
    "PHASES",
    "PHASE_ABORTED",
    "PHASE_BACKUP",
    "PHASE_COMMITTED",
    "PHASE_CONTRACT",
    "PHASE_FILES",
    "PHASE_FINALIZED",
    "PHASE_PREPARED",
    "PHASE_RECOVERED",
    "RECOVERY_CODES",
    "TXN_SCHEMA",
    "PhaseContract",
    "PlannedOperation",
    "Transaction",
    "backups_dir_for",
    "broken_transactions",
    "hash_of",
    "interrupted",
    "load_allowlist",
    "load_phase_contract",
    "load_transaction",
    "load_transactions",
    "new_transaction",
    "normalize_bytes",
    "plan_fingerprint",
    "save_transaction",
    "staging_dir_for",
    "transaction_id_for",
    "transactions_dir_for",
    "with_phase",
]
