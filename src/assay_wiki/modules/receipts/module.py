"""receipts: the read side of the terminal proof of every durable operation.

A receipt is written once and never edited. This module reads them, names the ones that
break the pinned schema, and answers the two questions anyone asks after a run: what
succeeded, and what exactly changed.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from korodexios_core import (
    CliArgument,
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
from assay_wiki.domain.ids import id_path
from assay_wiki.domain.reasons import Outcome
from assay_wiki.domain.receipts import (
    RECEIPT_SCHEMA,
    broken_receipts,
    compensating_receipts,
    load_receipt,
    load_receipts,
    pass_receipt_for,
    receipts_dir_for,
    receipts_for_transaction,
)
from assay_wiki.domain.services import (
    contract_dir_of,
    module_instance,
    reason_registry,
    vault_layout,
)
from assay_wiki.presentation import detail_or_plain, emit, json_arg


class ReceiptsModule(Module):
    """The read side of the receipt ledger."""

    name = "receipts"
    description = (
        "Read side of the terminal receipt ledger: what succeeded and what exactly changed."
    )
    version = "0.4.0"

    def __init__(self) -> None:
        super().__init__()
        self._context: CoreContext | None = None
        self._schema: Mapping[str, Any] | None = None

    def init(self, context: CoreContext) -> None:
        """Load the pinned receipt schema."""
        self._context = context
        root = contract_dir_of(context)
        if root is not None:
            self._schema = load_schema(root, RECEIPT_SCHEMA)

    def config_schema(self) -> ConfigSchema:
        """The receipt ledger needs no configuration of its own."""
        return ConfigSchema(module=self.name, fields=())

    def folder(self) -> Path | None:
        """Return the durable receipt folder."""
        layout = vault_layout(self._context)
        if layout is None:
            return None
        return receipts_dir_for(layout.root, layout.durable_dir)

    def schema(self) -> Mapping[str, Any] | None:
        """Return the pinned receipt schema."""
        return self._schema

    def receipts(self) -> tuple[Any, ...]:
        """Return every readable receipt, in sorted order."""
        folder = self.folder()
        if folder is None or self._schema is None:
            return ()
        return load_receipts(folder, self._schema)

    def receipt(self, receipt_id: str) -> Any:
        """Return one receipt by id, or None."""
        folder = self.folder()
        if folder is None or self._schema is None:
            return None
        path = id_path(folder, receipt_id)
        if not path.is_file():
            return None
        return load_receipt(path, self._schema)

    def for_subject(self, subject: str) -> Any:
        """Return the terminal pass receipt for one subject, or None."""
        return pass_receipt_for(self.receipts(), subject)

    def for_transaction(self, transaction_id: str) -> tuple[Any, ...]:
        """Return every receipt that names one transaction."""
        return receipts_for_transaction(self.receipts(), transaction_id)

    def compensating(self, transaction_id: str) -> tuple[Any, ...]:
        """Return the receipts that compensated one transaction."""
        return compensating_receipts(self.receipts(), transaction_id)

    def diagnostics(self) -> tuple[DiagnosticCheck, ...]:
        """Name the receipts that do not answer the pinned schema."""
        folder = self.folder()
        if folder is None or self._schema is None:
            return (
                DiagnosticCheck(
                    name="contract",
                    message="the receipt schema could not be loaded",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Check contracts/schemas/receipt.schema.json.",
                    module=self.name,
                ),
            )
        checks = [
            DiagnosticCheck(
                name="record-invalid",
                message=f"{name} does not answer the pinned receipt schema",
                severity=DiagnosticSeverity.ERROR,
                hint="Restore it from version control; a receipt is never rewritten in place.",
                module=self.name,
            )
            for name in broken_receipts(folder, self._schema)
        ]
        ledger = self.receipts()
        checks.append(
            DiagnosticCheck(
                name="ledger",
                message=(
                    f"{len(ledger)} receipts, "
                    f"{len([item for item in ledger if item.compensates])} compensations"
                ),
                severity=DiagnosticSeverity.INFO,
                module=self.name,
            )
        )
        return tuple(checks)

    def health(self) -> dict[str, Any]:
        """Report the ledger for the control plane."""
        stored = self.receipts()
        return {
            "receipts": len(stored),
            "pass": len([item for item in stored if item.verdict == "pass"]),
            "failed": len([item for item in stored if item.verdict == "failed"]),
            "compensations": len([item for item in stored if item.compensates]),
        }

    def register_cli(self, surface: CliSurface) -> None:
        """Add the receipt read commands."""
        surface.add_command(
            CliCommand(
                name="receipt",
                outcome_codes=OUTCOME_CODES,
                help="Read the terminal proof of what the system actually changed.",
                module_name=self.name,
                subcommands=(
                    CliCommand(
                        name="show",
                        help="Show one receipt.",
                        module_name=self.name,
                        handler=_show_command,
                        args=(
                            CliArgument(
                                ("receipt_id",),
                                dest="receipt_id",
                                nargs="?",
                                default="",
                                help="The receipt id to show.",
                            ),
                            *json_arg(),
                        ),
                    ),
                    CliCommand(
                        name="list",
                        help="List the receipts, oldest id first.",
                        module_name=self.name,
                        handler=_list_command,
                        args=json_arg(),
                    ),
                ),
            )
        )


def _receipts(request: CliRequest) -> Any:
    """Return the receipts module through the registry, or None."""
    return module_instance(request.context, "receipts")


def _outcome(
    request: CliRequest,
    verdict: str,
    band: int,
    codes: Sequence[str],
    data: Mapping[str, Any],
) -> int:
    """Render one ledger answer."""
    registry = reason_registry(request.context)
    details = tuple(detail_or_plain(registry, code) for code in codes)
    return emit(
        Outcome(verdict=verdict, band=band, details=details, data=dict(data)),
        as_json=bool(request.flag("as_json")),
    )


def _show_command(request: CliRequest) -> int:
    """Show one receipt."""
    module = _receipts(request)
    if module is None:
        return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})
    receipt = module.receipt(str(request.option("receipt_id", "")))
    if receipt is None:
        return _outcome(
            request, "not_found", int(ExitBand.VALIDATION_FAILED), ("RECEIPT_NOT_FOUND",), {}
        )
    return _outcome(
        request,
        "shown",
        int(ExitBand.DONE),
        ("RECEIPT_WRITTEN",),
        {"receipt": receipt.as_dict()},
    )


def _list_command(request: CliRequest) -> int:
    """List the receipts."""
    module = _receipts(request)
    if module is None:
        return _outcome(request, "unregistered", int(ExitBand.ENVIRONMENT), (), {})
    stored = module.receipts()
    return _outcome(
        request,
        "listed",
        int(ExitBand.DONE),
        ("RECEIPT_WRITTEN",) if stored else ("RECOVERY_NOTHING_TO_DO",),
        {
            "receipts": [
                {
                    "receipt_id": item.receipt_id,
                    "subject": item.subject,
                    "transaction_id": item.transaction_id,
                    "verdict": item.verdict,
                    "changed": item.changed,
                    "written_at": item.written_at,
                }
                for item in stored
            ],
            "count": len(stored),
        },
    )


MODULE = ReceiptsModule()
