"""Receipts: the immutable terminal proof of every durable operation.

Success is defined by a receipt, not by a side effect: recovery completes from a matching
terminal receipt, undo is receipt-linked, and a retry returns the original receipt instead
of applying the change twice.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from ..errors import TransactionViolation
from ..version import stamps
from .assignment import now_iso
from .fsio import atomic_write_text
from .ids import id_path
from .jsonio import loads as json_loads
from .transactions import PlannedOperation, Transaction

RECEIPT_SCHEMA: Final[str] = "schemas/receipt.schema.json"
ID_PREFIX: Final[str] = "rt-"
ID_HEX: Final[int] = 16

VERDICT_PASS: Final[str] = "pass"
VERDICT_CONTINUE: Final[str] = "continue"
VERDICT_HELD: Final[str] = "held"
VERDICT_FAILED: Final[str] = "failed"
VERDICTS: Final[tuple[str, ...]] = (
    VERDICT_PASS,
    VERDICT_CONTINUE,
    VERDICT_HELD,
    VERDICT_FAILED,
)

EMITTED_CODES: Final[tuple[str, ...]] = (
    "RECEIPT_WRITTEN",
    "RECEIPT_REPLAY",
    "RECEIPT_NOT_FOUND",
    "RECEIPT_RECORD_INVALID",
    "RECEIPT_MISSING",
)


@dataclass(frozen=True, slots=True)
class ResultHash:
    """The hash a target ended at, or None when the operation removed it."""

    target: str
    hash: str | None

    def as_dict(self) -> dict[str, Any]:
        """Return the record shape."""
        return {"target": self.target, "hash": self.hash}


@dataclass(frozen=True)
class Receipt:
    """One immutable terminal proof. A later event is a new receipt, never an edit."""

    receipt_id: str
    subject: str
    transaction_id: str
    verdict: str
    changed: bool
    operations: tuple[PlannedOperation, ...]
    result_hashes: tuple[ResultHash, ...]
    reason_codes: tuple[str, ...]
    mode: str
    stamps: Mapping[str, str]
    written_at: str
    transaction: Mapping[str, Any]
    compensates: str = ""

    def as_record(self) -> dict[str, Any]:
        """Return the durable record shape the pinned schema describes."""
        return {
            "receipt_id": self.receipt_id,
            "subject": self.subject,
            "transaction_id": self.transaction_id,
            "verdict": self.verdict,
            "changed": self.changed,
            "operations": [
                {
                    "action": item.action,
                    "target": item.target,
                    "before_hash": item.before_hash,
                    "after_hash": item.after_hash,
                }
                for item in self.operations
            ],
            "result_hashes": [item.as_dict() for item in self.result_hashes],
            "reason_codes": list(self.reason_codes),
            "compensates": self.compensates,
            "mode": self.mode,
            "stamps": dict(self.stamps),
            "written_at": self.written_at,
            "transaction": dict(self.transaction),
        }

    def validate(self, schema: Mapping[str, Any]) -> tuple[str, ...]:
        """Return every way this record breaks the pinned schema."""
        from ..contract.validate import validate_payload

        return validate_payload(self.as_record(), schema)

    def as_dict(self) -> dict[str, Any]:
        """Return the command-facing view."""
        return self.as_record()


def receipt_body(
    *,
    subject: str,
    transaction_id: str,
    verdict: str,
    operations: Sequence[PlannedOperation],
    result_hashes: Sequence[ResultHash],
    mode: str,
    compensates: str,
) -> dict[str, Any]:
    """Return exactly the content the receipt id is a pure function of."""
    return {
        "subject": subject,
        "transaction_id": transaction_id,
        "verdict": verdict,
        "operations": [
            {
                "action": item.action,
                "target": item.target,
                "before_hash": item.before_hash,
                "after_hash": item.after_hash,
            }
            for item in operations
        ],
        "result_hashes": [item.as_dict() for item in result_hashes],
        "mode": mode,
        "compensates": compensates,
        "stamps": dict(stamps()),
    }


def receipt_id_for(body: Mapping[str, Any]) -> str:
    """Return the id of one receipt body."""
    digest = hashlib.sha256(json.dumps(dict(body), sort_keys=True).encode("utf-8")).hexdigest()
    return f"{ID_PREFIX}{digest[:ID_HEX]}"


def build_receipt(
    transaction: Transaction,
    *,
    verdict: str,
    reason_codes: Sequence[str],
    result_hashes: Sequence[ResultHash],
    changed: bool,
    subject: str | None = None,
) -> Receipt:
    """Build one receipt for one journal and derive its content-addressed id."""
    body = receipt_body(
        subject=subject or transaction.subject,
        transaction_id=transaction.transaction_id,
        verdict=verdict,
        operations=transaction.operations,
        result_hashes=tuple(result_hashes),
        mode=transaction.mode,
        compensates=transaction.compensates,
    )
    return Receipt(
        receipt_id=receipt_id_for(body),
        subject=body["subject"],
        transaction_id=transaction.transaction_id,
        verdict=verdict,
        changed=changed,
        operations=transaction.operations,
        result_hashes=tuple(result_hashes),
        reason_codes=tuple(reason_codes),
        mode=transaction.mode,
        stamps=dict(stamps()),
        written_at=now_iso(),
        transaction=transaction.as_record(),
        compensates=transaction.compensates,
    )


def receipts_dir_for(layout_root: Path, durable_dir: str) -> Path:
    """Return the durable receipt folder."""
    return layout_root / durable_dir / "receipts"


def save_receipt(folder: Path, receipt: Receipt, schema: Mapping[str, Any]) -> Path:
    """Write one receipt, refusing to write one that breaks the pinned schema."""
    problems = receipt.validate(schema)
    if problems:
        raise TransactionViolation(
            "a receipt does not answer the pinned schema: " + "; ".join(problems[:4]),
            code="RECEIPT_RECORD_INVALID",
            hint="Fix the code that built it; a receipt is never rewritten in place.",
        )
    folder.mkdir(parents=True, exist_ok=True)
    path = id_path(folder, receipt.receipt_id)
    text = json.dumps(receipt.as_record(), indent=2, sort_keys=True) + "\n"
    if path.is_file():
        if path.read_bytes() == text.encode("utf-8"):
            return path
        raise TransactionViolation(
            f"a different receipt already exists under {receipt.receipt_id}",
            code="RECEIPT_RECORD_INVALID",
            hint="A receipt is written once and never replaced; record a new receipt instead.",
        )
    atomic_write_text(path, text)
    return path


def load_receipt(path: Path, schema: Mapping[str, Any]) -> Receipt:
    """Read one receipt and check it against the pinned schema."""
    from ..contract.validate import validate_payload

    try:
        payload = json_loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise TransactionViolation(
            f"the receipt {path} is not readable JSON: {exc}",
            code="RECEIPT_RECORD_INVALID",
        ) from exc
    problems = validate_payload(payload, schema)
    if problems:
        raise TransactionViolation(
            f"the receipt {path} does not answer the pinned schema: " + "; ".join(problems[:4]),
            code="RECEIPT_RECORD_INVALID",
        )
    return Receipt(
        receipt_id=str(payload["receipt_id"]),
        subject=str(payload["subject"]),
        transaction_id=str(payload["transaction_id"]),
        verdict=str(payload["verdict"]),
        changed=bool(payload["changed"]),
        operations=tuple(
            PlannedOperation(
                action=str(item["action"]),
                target=str(item["target"]),
                before_hash=item.get("before_hash"),
                after_hash=item.get("after_hash"),
            )
            for item in payload["operations"]
        ),
        result_hashes=tuple(
            ResultHash(target=str(item["target"]), hash=item.get("hash"))
            for item in payload["result_hashes"]
        ),
        reason_codes=tuple(str(item) for item in payload["reason_codes"]),
        mode=str(payload["mode"]),
        stamps=dict(payload["stamps"]),
        written_at=str(payload["written_at"]),
        transaction=dict(payload["transaction"]),
        compensates=str(payload["compensates"]),
    )


def load_receipts(folder: Path, schema: Mapping[str, Any]) -> tuple[Receipt, ...]:
    """Read every readable receipt, in sorted order."""
    if not folder.is_dir():
        return ()
    found: list[Receipt] = []
    for path in sorted(folder.glob("*.json")):
        try:
            found.append(load_receipt(path, schema))
        except TransactionViolation:
            continue
    return tuple(found)


def broken_receipts(folder: Path, schema: Mapping[str, Any]) -> tuple[str, ...]:
    """Return the receipt names that do not answer the pinned schema."""
    if not folder.is_dir():
        return ()
    broken: list[str] = []
    for path in sorted(folder.glob("*.json")):
        try:
            load_receipt(path, schema)
        except TransactionViolation:
            broken.append(path.name)
    return tuple(broken)


def pass_receipt_for(receipts: Sequence[Receipt], subject: str) -> Receipt | None:
    """Return the terminal pass receipt for one subject, if one exists."""
    for item in receipts:
        if item.subject == subject and item.verdict == VERDICT_PASS:
            return item
    return None


def receipts_for_transaction(
    receipts: Sequence[Receipt], transaction_id: str
) -> tuple[Receipt, ...]:
    """Return every receipt that names one transaction."""
    return tuple(item for item in receipts if item.transaction_id == transaction_id)


def compensating_receipts(receipts: Sequence[Receipt], transaction_id: str) -> tuple[Receipt, ...]:
    """Return the receipts that compensated one transaction."""
    return tuple(item for item in receipts if item.compensates == transaction_id)


__all__ = [
    "EMITTED_CODES",
    "RECEIPT_SCHEMA",
    "VERDICTS",
    "VERDICT_CONTINUE",
    "VERDICT_FAILED",
    "VERDICT_HELD",
    "VERDICT_PASS",
    "Receipt",
    "ResultHash",
    "broken_receipts",
    "build_receipt",
    "compensating_receipts",
    "load_receipt",
    "load_receipts",
    "pass_receipt_for",
    "receipt_id_for",
    "receipts_dir_for",
    "receipts_for_transaction",
    "save_receipt",
]
