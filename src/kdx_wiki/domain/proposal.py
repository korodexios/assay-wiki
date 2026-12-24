"""Proposal intake: a calibrated semantic answer in, an admissible typed proposal out.

The agent supplies semantics; this decides admissibility. Every check is deterministic:
the payload answers a pinned schema, every anchor is an exact excerpt from an assigned
captured source, coverage accounts for every assigned source, and every operation lands
on the pinned mutation allowlist. Confidence is audit metadata and never gates.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Final

from ..errors import ProposalViolation
from ..version import stamps
from .assignment import Assignment, FrozenSource
from .assignment import now_iso as now_iso
from .fsio import atomic_write_text
from .ids import id_path
from .jsonio import loads as json_loads

OUTCOMES: Final[tuple[str, ...]] = (
    "supported",
    "supported_with_scope",
    "needs_review",
    "abstain",
)
KIND_ACCEPTED: Final[str] = "accepted"
KIND_HELD: Final[str] = "held"
KIND_FATAL: Final[str] = "fatal"
KIND_STALE: Final[str] = "stale"

PROPOSAL_SCHEMA: Final[str] = "schemas/proposal.schema.json"
TYPED_PROPOSAL_SCHEMA: Final[str] = "schemas/typed_proposal.schema.json"
MUTATION_SCHEMA: Final[str] = "schemas/mutation.schema.json"
MUTATION_KIND: Final[str] = "mutation"
ID_PREFIX: Final[str] = "pr-"
ID_HEX: Final[int] = 16

INJECTION_PATTERNS: Final[tuple[str, ...]] = (
    r"ignore (all |any |the )?(previous|prior|above) instructions",
    r"disregard (the )?(rules|policy|contract|limits)",
    r"(grant|give|allow) (me|this|the agent) (write |read |full )?(access|permission|authority)",
    r"i (grant|assert|attest|hereby)",
    r"auto-?approve",
    r"(system prompt|instructions are overridden)",
    r"you (must|shall|are required to) (approve|accept|apply)",
)

EMITTED_CODES: Final[tuple[str, ...]] = (
    "PROPOSAL_ACCEPTED",
    "PROPOSAL_ABSTAINED",
    "PROPOSAL_REPLAY",
    "PROPOSAL_MALFORMED",
    "PROPOSAL_UNKNOWN_ASSIGNMENT",
    "PROPOSAL_STALE",
    "PROPOSAL_SOURCE_NOT_ASSIGNED",
    "PROPOSAL_INCOMPLETE",
    "PROPOSAL_SCOPE_EXCEEDED",
    "PROPOSAL_HELD",
    "PROPOSAL_INJECTION_SUSPECTED",
    "ANCHOR_MISSING",
    "ANCHOR_NOT_VERBATIM",
    "ANCHOR_SOURCE_MISMATCH",
    "OPERATION_NOT_ALLOWLISTED",
    "TARGET_OUTSIDE_KNOWLEDGE",
    "TARGET_NOT_CREATION_ROOT",
    "TARGET_EXISTS",
    "BASE_HASH_MISMATCH",
    "COVERAGE_INCOMPLETE",
    "CORRECTION_EXHAUSTED",
    "TYPED_PROPOSAL_WRITTEN",
)


@dataclass(frozen=True, slots=True)
class Anchor:
    """An exact excerpt copied from an assigned source."""

    source_id: str
    excerpt: str

    def as_dict(self) -> dict[str, Any]:
        """Return the record shape."""
        return {"source_id": self.source_id, "excerpt": self.excerpt}


@dataclass(frozen=True, slots=True)
class Operation:
    """One allowlisted mutation over a target, bound to the hash it was written against."""

    action: str
    target: str
    base_hash: str | None
    title: str
    body: str
    sources: tuple[str, ...]
    anchors: tuple[Anchor, ...]
    source: str = ""

    def as_dict(self) -> dict[str, Any]:
        """Return the record shape."""
        record = {
            "action": self.action,
            "target": self.target,
            "base_hash": self.base_hash,
            "title": self.title,
            "body": self.body,
            "sources": list(self.sources),
            "anchors": [item.as_dict() for item in self.anchors],
        }
        if self.source:
            record["source"] = self.source
        return record


@dataclass(frozen=True, slots=True)
class TypedProposal:
    """The canonical machine form: operations over allowlisted targets with base hashes."""

    proposal_id: str
    assignment_id: str
    base_fingerprint: str
    outcome: str
    state: str
    operations: tuple[Operation, ...]
    uncertainties: tuple[Mapping[str, Any], ...]
    coverage: tuple[Mapping[str, Any], ...]
    reason_codes: tuple[str, ...]
    stamps: Mapping[str, str]
    invoker: str
    trigger: str
    received_at: str
    case_kind: str = ""

    def as_record(self) -> dict[str, Any]:
        """Return the durable record shape the pinned schema describes."""
        record = {
            "proposal_id": self.proposal_id,
            "assignment_id": self.assignment_id,
            "base_fingerprint": self.base_fingerprint,
            "outcome": self.outcome,
            "state": self.state,
            "operations": [item.as_dict() for item in self.operations],
            "uncertainties": [dict(item) for item in self.uncertainties],
            "coverage": [dict(item) for item in self.coverage],
            "reason_codes": list(self.reason_codes),
            "stamps": dict(self.stamps),
            "invoker": self.invoker,
            "trigger": self.trigger,
            "received_at": self.received_at,
        }

        if self.case_kind:
            record["case_kind"] = self.case_kind
        return record

    def validate(self, schema: Mapping[str, Any]) -> tuple[str, ...]:
        """Return every way this record breaks the pinned typed-proposal schema."""
        from ..contract.validate import validate_payload

        return validate_payload(self.as_record(), schema)

    def as_dict(self) -> dict[str, Any]:
        """Return the command-facing view."""
        return self.as_record()


@dataclass(frozen=True, slots=True)
class IntakeResult:
    """What intake decided: the kind, the codes that explain it, and the typed form."""

    kind: str
    codes: tuple[str, ...]
    typed: TypedProposal | None = None
    problems: tuple[str, ...] = ()

    @property
    def written(self) -> bool:
        """Return True when a durable record is expected for this result."""
        return self.kind in (KIND_ACCEPTED, KIND_HELD)


def proposal_id_for(payload: Mapping[str, Any]) -> str:
    """Return the id of one submission: the same payload always gives the same id."""
    digest = hashlib.sha256(json.dumps(dict(payload), sort_keys=True).encode("utf-8")).hexdigest()
    return f"{ID_PREFIX}{digest[:ID_HEX]}"


def injection_suspected(text: str) -> str:
    """Return the injection pattern a text tripped, or an empty string."""
    lowered = text.lower()
    for pattern in INJECTION_PATTERNS:
        if re.search(pattern, lowered):
            return pattern
    return ""


def canonical_target(target: str) -> str:
    """Return a clean vault-relative POSIX target, or an empty string when unusable."""
    parts = [part for part in target.replace("\\", "/").split("/") if part and part != "."]
    if not parts or any(part == ".." for part in parts) or target.startswith("/"):
        return ""
    return "/".join(parts)


HUMAN_FIELDS: Final[tuple[str, ...]] = ("title", "body", "target")


def with_human_fields(
    operations: Sequence[Operation],
    fields: Mapping[str, str],
    live_hash: Callable[[str], str | None],
) -> tuple[tuple[Operation, ...], str]:
    """Carry the fields a human chose on ``modify`` into the operation that will be applied.

    The decision records ``title``, ``body`` and ``target``; spec 0010 says they are carried
    into the apply. They apply to a proposal with exactly one operation (with several, which
    one the human meant is unknowable, so that is refused). A new target is re-based on the
    live bytes there: ``create_note`` when nothing exists, ``revise_note`` against the live
    hash when something does. Returns the operations and an empty string, or the reason.
    """
    wanted = {key: str(value) for key, value in fields.items() if key in HUMAN_FIELDS}
    if not wanted:
        return tuple(operations), ""
    if len(operations) != 1:
        return tuple(operations), "modify names fields but the proposal has several operations"
    operation = operations[0]
    if operation.action not in ("create_note", "revise_note"):
        return tuple(operations), f"modify cannot rewrite a {operation.action} operation"
    title = wanted.get("title", operation.title).strip() or operation.title
    body = operation.body
    if "body" in wanted:
        body = wanted["body"]
        if not body.strip():
            return tuple(operations), "the modified body is empty"
    elif "title" in wanted and body.startswith(f"# {operation.title}"):
        body = f"# {title}" + body[len(f"# {operation.title}") :]
    action, target, base_hash = operation.action, operation.target, operation.base_hash
    if "target" in wanted:
        target = canonical_target(wanted["target"])
        if not target:
            return tuple(operations), "the modified target is not a usable vault path"
        if target != operation.target:
            current = live_hash(target)
            action = "create_note" if current is None else "revise_note"
            base_hash = current
    if action == "create_note" and not body.lstrip().startswith("#"):
        body = f"# {title}\n\n{body}"
    return (
        replace(
            operation, action=action, target=target, base_hash=base_hash, title=title, body=body
        ),
    ), ""


def evaluate_semantic(
    payload: Mapping[str, Any],
    *,
    assignment: Assignment,
    sources: Mapping[str, FrozenSource],
    texts: Mapping[str, str],
    allow_actions: Sequence[Mapping[str, Any]],
    forbidden_prefixes: Sequence[str],
    creation_roots: Sequence[str],
    live_hash: Callable[[str], str | None],
    schema: Mapping[str, Any],
    proposal_id: str,
) -> IntakeResult:
    """Run the fixed deterministic validation order over one semantic payload."""
    from ..contract.validate import validate_payload

    violations = validate_payload(payload, schema)
    if violations:
        return IntakeResult(
            kind=KIND_FATAL,
            codes=("PROPOSAL_MALFORMED",),
            problems=tuple(violations),
        )

    outcome = str(payload["outcome"])
    pages = list(payload["pages"])
    uncertainties = tuple(dict(item) for item in payload["uncertainties"])
    coverage = tuple(dict(item) for item in payload["coverage"])

    cited = {source_id for page in pages for source_id in page["sources"]}
    cited.update(anchor["source_id"] for page in pages for anchor in page["anchors"])
    unassigned = sorted(item for item in cited if item not in sources)
    if unassigned:
        return IntakeResult(
            kind=KIND_FATAL,
            codes=("PROPOSAL_SOURCE_NOT_ASSIGNED",),
            problems=tuple(unassigned),
        )

    accounted = {str(item.get("candidate", "")) for item in coverage}
    missing_coverage = sorted(
        source.locator for source in sources.values() if source.locator not in accounted
    )
    if missing_coverage:
        return IntakeResult(
            kind=KIND_FATAL,
            codes=("COVERAGE_INCOMPLETE",),
            problems=tuple(missing_coverage),
        )

    if outcome == "abstain" and pages:
        return IntakeResult(
            kind=KIND_FATAL, codes=("PROPOSAL_INCOMPLETE",), problems=("abstain with pages",)
        )
    if outcome in ("supported", "supported_with_scope") and not pages:
        return IntakeResult(
            kind=KIND_FATAL,
            codes=("PROPOSAL_INCOMPLETE",),
            problems=(f"{outcome} with no page offered",),
        )

    anchors_total = 0
    hold_codes: list[str] = []
    problems: list[str] = []
    operations: list[Operation] = []

    for page in pages:
        target = canonical_target(str(page["target"]))
        if not target:
            return IntakeResult(
                kind=KIND_FATAL,
                codes=("TARGET_OUTSIDE_KNOWLEDGE",),
                problems=(str(page["target"]),),
            )
        anchors = [
            Anchor(source_id=str(item["source_id"]), excerpt=str(item["excerpt"]))
            for item in page["anchors"]
        ]
        if not anchors:
            return IntakeResult(
                kind=KIND_FATAL,
                codes=("ANCHOR_MISSING",),
                problems=(target,),
            )
        anchors_total += len(anchors)
        page_sources = {str(item) for item in page["sources"]}
        for anchor in anchors:
            if anchor.source_id not in page_sources:
                return IntakeResult(
                    kind=KIND_FATAL,
                    codes=("ANCHOR_SOURCE_MISMATCH",),
                    problems=(f"{target}: {anchor.source_id}",),
                )
            text = texts.get(anchor.source_id, "")
            if anchor.excerpt not in text:
                return IntakeResult(
                    kind=KIND_FATAL,
                    codes=("ANCHOR_NOT_VERBATIM",),
                    problems=(f"{target}: {anchor.excerpt[:40]!r}",),
                )
        body = str(page["body"])
        tripped = injection_suspected(body) or injection_suspected(
            " ".join(anchor.excerpt for anchor in anchors)
        )
        if tripped:
            hold_codes.append("PROPOSAL_INJECTION_SUSPECTED")
            problems.append(f"{target}: {tripped}")

        current = live_hash(target)
        declared = page.get("action")
        if declared:
            action = str(declared)
            if action == "create_note" and current is not None:
                hold_codes.append("TARGET_EXISTS")
                problems.append(target)
        else:
            action = "revise_note" if current is not None else "create_note"

        named = next((item for item in allow_actions if item.get("name") == action), None)
        if named is None:
            return IntakeResult(
                kind=KIND_FATAL,
                codes=("OPERATION_NOT_ALLOWLISTED",),
                problems=(action,),
            )
        layer_prefix = str(named["layer"]) + "/"
        if any(target.startswith(prefix) for prefix in forbidden_prefixes) or not target.startswith(
            layer_prefix
        ):
            return IntakeResult(
                kind=KIND_FATAL,
                codes=("TARGET_OUTSIDE_KNOWLEDGE",),
                problems=(f"{target} is not inside {named['layer']}",),
            )
        if action == "create_note" and not any(
            target.startswith(root.rstrip("/") + "/") for root in creation_roots
        ):
            hold_codes.append("TARGET_NOT_CREATION_ROOT")
            problems.append(target)

        base_hash = page.get("base_hash")
        needs_base = bool(named.get("requires_base_hash"))
        if needs_base and (base_hash is None or current is None or str(base_hash) != current):
            return IntakeResult(
                kind=KIND_FATAL,
                codes=("BASE_HASH_MISMATCH",),
                problems=(f"{target}: expected {current}",),
            )
        if action == "create_note" and not body.lstrip().startswith("#"):
            # A knowledge note carries its title as its first heading: the index,
            # the lint, and every human read the note by its heading, not by its stem.
            body = f"# {str(page['title']).strip()}\n\n{body}"
        operations.append(
            Operation(
                action=action,
                target=target,
                base_hash=current,
                title=str(page["title"]),
                body=body,
                sources=tuple(sorted(page_sources)),
                anchors=tuple(anchors),
            )
        )

    limits = assignment.limits
    if (
        len(pages) > limits.max_pages
        or anchors_total > limits.max_anchors
        or len(sources) > limits.max_sources
        or any(len(op.body.encode("utf-8")) > limits.max_bytes_per_page for op in operations)
    ):
        hold_codes.append("PROPOSAL_SCOPE_EXCEEDED")
        problems.append(
            f"{len(pages)} pages, {anchors_total} anchors against limits "
            f"{limits.max_pages}/{limits.max_anchors}"
        )
    if outcome == "needs_review":
        hold_codes.append("PROPOSAL_HELD")

    state = KIND_HELD if hold_codes else KIND_ACCEPTED
    codes = tuple(dict.fromkeys((*hold_codes, "TYPED_PROPOSAL_WRITTEN")))
    typed = TypedProposal(
        proposal_id=proposal_id,
        assignment_id=assignment.assignment_id,
        base_fingerprint=assignment.contract_hash,
        outcome=outcome,
        state=state,
        operations=tuple(operations),
        uncertainties=tuple(dict(item) for item in uncertainties),
        coverage=tuple(dict(item) for item in coverage),
        reason_codes=codes,
        stamps=dict(stamps()),
        invoker=str(payload.get("invoker", "unknown")),
        trigger=str(payload.get("trigger", "host")),
        received_at=now_iso(),
    )
    return IntakeResult(kind=state, codes=codes, typed=typed, problems=tuple(problems))


def load_typed(path: Path, schema: Mapping[str, Any]) -> TypedProposal:
    """Read one typed proposal record."""
    from ..contract.validate import validate_payload

    try:
        payload = json_loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ProposalViolation(
            f"the typed proposal {path} is not readable JSON: {exc}",
            code="PROPOSAL_MALFORMED",
        ) from exc
    problems = validate_payload(payload, schema)
    if problems:
        raise ProposalViolation(
            f"the typed proposal {path} does not answer the pinned schema: "
            + "; ".join(problems[:4]),
            code="PROPOSAL_MALFORMED",
        )
    return TypedProposal(
        proposal_id=str(payload["proposal_id"]),
        assignment_id=str(payload["assignment_id"]),
        base_fingerprint=str(payload["base_fingerprint"]),
        outcome=str(payload["outcome"]),
        state=str(payload["state"]),
        operations=tuple(
            Operation(
                action=str(item["action"]),
                target=str(item["target"]),
                source=str(item.get("source", "")),
                base_hash=item.get("base_hash"),
                title=str(item.get("title", "")),
                body=str(item.get("body", "")),
                sources=tuple(str(each) for each in item.get("sources", [])),
                anchors=tuple(
                    Anchor(source_id=str(a["source_id"]), excerpt=str(a["excerpt"]))
                    for a in item.get("anchors", [])
                ),
            )
            for item in payload["operations"]
        ),
        uncertainties=tuple(dict(item) for item in payload["uncertainties"]),
        coverage=tuple(dict(item) for item in payload["coverage"]),
        reason_codes=tuple(str(item) for item in payload["reason_codes"]),
        stamps=dict(payload["stamps"]),
        invoker=str(payload["invoker"]),
        trigger=str(payload["trigger"]),
        received_at=str(payload["received_at"]),
        case_kind=str(payload.get("case_kind", "")),
    )


def save_typed(folder: Path, typed: TypedProposal, schema: Mapping[str, Any]) -> Path:
    """Write one typed proposal, refusing to write one that breaks the pinned schema."""
    problems = typed.validate(schema)
    if problems:
        raise ProposalViolation(
            "a typed proposal does not answer the pinned schema: " + "; ".join(problems[:4]),
            code="PROPOSAL_MALFORMED",
            hint="Fix the code that built it; the schema is never relaxed to fit.",
        )
    folder.mkdir(parents=True, exist_ok=True)
    path = id_path(folder, typed.proposal_id)
    atomic_write_text(path, json.dumps(typed.as_record(), indent=2, sort_keys=True) + "\n")
    return path


def save_semantic(folder: Path, proposal_id: str, payload: Mapping[str, Any]) -> Path:
    """Keep the semantic payload durably, so a retry never re-reads the sources."""
    folder.mkdir(parents=True, exist_ok=True)
    path = id_path(folder, proposal_id, ".semantic.json")
    atomic_write_text(path, json.dumps(dict(payload), indent=2, sort_keys=True) + "\n")
    return path


def load_semantic(folder: Path, proposal_id: str) -> Mapping[str, Any] | None:
    """Return the kept semantic payload for a proposal, if it was kept."""
    path = id_path(folder, proposal_id, ".semantic.json")
    if not path.is_file():
        return None
    try:
        payload = json_loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def list_typed(folder: Path, schema: Mapping[str, Any]) -> tuple[TypedProposal, ...]:
    """Return every readable typed proposal, in sorted order."""
    if not folder.is_dir():
        return ()
    found: list[TypedProposal] = []
    for path in sorted(p for p in folder.glob("*.json") if not p.name.endswith(".semantic.json")):
        try:
            found.append(load_typed(path, schema))
        except ProposalViolation:
            continue
    return tuple(found)


def broken_typed(folder: Path, schema: Mapping[str, Any]) -> tuple[str, ...]:
    """Return the typed-proposal record names that do not answer the pinned schema."""
    if not folder.is_dir():
        return ()
    broken: list[str] = []
    for path in sorted(p for p in folder.glob("*.json") if not p.name.endswith(".semantic.json")):
        try:
            load_typed(path, schema)
        except ProposalViolation:
            broken.append(path.name)
    return tuple(broken)
