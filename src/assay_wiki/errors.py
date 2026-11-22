"""assay-wiki failures: each carries a message, an operator hint, and a published band."""

from __future__ import annotations

from typing import ClassVar

from korodexios_core import KorodexiosError

from .contract.exitbands import ExitBand


class AssayError(KorodexiosError):
    """Base for expected assay-wiki failures; never renders a Python traceback."""

    exit_code: ClassVar[int] = int(ExitBand.VALIDATION_FAILED)


class ContractViolation(AssayError):
    """The system's own contract bundle does not verify: fatal, and it blocks work."""

    exit_code: ClassVar[int] = int(ExitBand.CONTRACT_DRIFT)
    default_hint: ClassVar[str | None] = (
        "Restore the file, or re-pin the bundle with 'make pin' and review the change."
    )


class SourceViolation(AssayError):
    """A source identity rule refused an operation, and it names its reason code."""

    exit_code: ClassVar[int] = int(ExitBand.VALIDATION_FAILED)

    def __init__(self, message: str, *, code: str, hint: str | None = None) -> None:
        super().__init__(message, hint=hint)
        self.code = code


class AssignmentViolation(AssayError):
    """A work contract could not be frozen, read, or honoured; it names its reason code."""

    exit_code: ClassVar[int] = int(ExitBand.VALIDATION_FAILED)

    def __init__(self, message: str, *, code: str, hint: str | None = None) -> None:
        super().__init__(message, hint=hint)
        self.code = code


class ProposalViolation(AssayError):
    """A proposal record could not be read or written as the contract demands."""

    exit_code: ClassVar[int] = int(ExitBand.VALIDATION_FAILED)

    def __init__(self, message: str, *, code: str, hint: str | None = None) -> None:
        super().__init__(message, hint=hint)
        self.code = code


class ReviewViolation(AssayError):
    """A review case or decision could not be opened, read, or honoured."""

    exit_code: ClassVar[int] = int(ExitBand.VALIDATION_FAILED)

    def __init__(self, message: str, *, code: str, hint: str | None = None) -> None:
        super().__init__(message, hint=hint)
        self.code = code


class TransactionViolation(AssayError):
    """A transaction, receipt, or recovery step could not be taken."""

    exit_code: ClassVar[int] = int(ExitBand.VALIDATION_FAILED)

    def __init__(self, message: str, *, code: str, hint: str | None = None) -> None:
        super().__init__(message, hint=hint)
        self.code = code


class InjectedCrash(AssayError):
    """A deliberate stop at a transaction phase, used to prove recovery."""

    exit_code: ClassVar[int] = int(ExitBand.ENVIRONMENT)

    def __init__(self, message: str) -> None:
        super().__init__(message, hint="Run kdx recover: it finishes or compensates.")


class DeterminismViolation(AssayError):
    """A deterministic path made a model or memory call, or recalled before scanning."""

    exit_code: ClassVar[int] = int(ExitBand.ENVIRONMENT)
    default_hint: ClassVar[str | None] = (
        "Find the call: the deterministic path asserts zero, and the scan precedes recall."
    )


class LayoutViolation(AssayError):
    """The vault layout breaks the layer contract, so no work may start on it."""

    exit_code: ClassVar[int] = int(ExitBand.VALIDATION_FAILED)
    default_hint: ClassVar[str | None] = (
        "Fix the configuration or the folder by hand: moving a fixed layer root is a human "
        "repair decision."
    )


# What a record read or write may legitimately raise: an OS failure, malformed content, or one
# of our own contract errors. Anything else is a bug and must surface, not be swallowed.
RECORD_ERRORS: tuple[type[BaseException], ...] = (OSError, ValueError, AssayError)
# What a configuration lookup may raise for a missing or mistyped value.
CONFIG_ERRORS: tuple[type[BaseException], ...] = (KeyError, TypeError, ValueError, AttributeError)
