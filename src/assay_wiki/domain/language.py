"""language: the canonical-language posture, the glossary, and derived translations.

English is the default canonical language of authored knowledge; captured sources keep the
language they arrived in. A translation is a projection: model-attributed, marked derived,
bound to the note hash and the glossary fingerprint it was rendered under, and never a second
truth. This layer owns the declarations, the ids, the durable records, and the deterministic
glossary check; the module drives the ordinary spine.
"""

from __future__ import annotations

import hashlib
import json
import posixpath
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from assay_wiki.contract.validate import validate_payload
from assay_wiki.errors import ContractViolation

from .fsio import atomic_write_text
from .ids import id_path
from .jsonio import loads as json_loads

NL = chr(10)

LANGUAGE_CONTRACT: str = "language.json"
TRANSLATION_SCHEMA: str = "schemas/translation.schema.json"
GLOSSARY_SCHEMA: str = "schemas/glossary.schema.json"
MIGRATION_SCHEMA: str = "schemas/migration.schema.json"

STATE_CURRENT: str = "current"
STATE_STALE: str = "stale"
STATE_SUPERSEDED: str = "superseded"
STATE_RETIRED: str = "retired"

ROUTE_DIRECT: str = "direct"
ROUTE_TRANSLATE: str = "translate"

EMITTED_CODES: tuple[str, ...] = (
    "LANG_CANONICAL_CURRENT",
    "LANG_CANONICAL_UNKNOWN",
    "LANG_TARGET_UNKNOWN",
    "LANG_SAME_LANGUAGE",
    "LANG_NOTHING_TO_SHOW",
    "LANG_NOTE_ABSENT",
    "LANG_TRANSLATED",
    "LANG_TRANSLATION_STALE",
    "LANG_MODEL_REQUIRED",
    "LANG_MODEL_INVALID",
    "LANG_GLOSSARY_CONFLICT",
    "LANG_GLOSSARY_DUPLICATE",
    "LANG_GLOSSARY_INVALID",
    "LANG_GLOSSARY_UNKNOWN",
    "LANG_GLOSSARY_CURRENT",
    "LANG_SCOPE_EXCEEDED",
    "LANG_PLAN_UNKNOWN",
    "LANG_PLAN_STALE",
    "LANG_SWITCH_QUEUED",
    "LANG_SWITCH_HELD",
    "LANG_SWITCH_APPLIED",
    "LANG_SWITCH_REPLAYED",
    "LANG_SWITCH_CONFIG_DIVERGED",
    "LANG_RECORD_INVALID",
    "LANG_SOURCE_FOREIGN",
)


@dataclass(frozen=True, slots=True)
class LanguageRules:
    """The pinned language contract."""

    canonical_default: str
    allowed_languages: tuple[str, ...]
    projection_folder: str
    record_folder: str
    glossary_folder: str
    migration_folder: str
    plan_folder: str
    translation_prefix: str
    glossary_prefix: str
    migration_prefix: str
    case_kind: str
    max_notes_per_plan: int
    model_required: bool
    derived_marker: str
    term_bounds: tuple[int, int]
    model_name_pattern: str


def language_rules(contract_dir: Path) -> LanguageRules | None:
    """Read the pinned language contract."""
    try:
        payload = json_loads((contract_dir / LANGUAGE_CONTRACT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    allowed = payload.get("allowed_languages", ["en"])
    bounds = payload.get("term_bounds", [1, 80])
    padded = [*bounds, 1, 80] if isinstance(bounds, list) else [1, 80]
    low, high = padded[:2]
    return LanguageRules(
        canonical_default=str(payload.get("canonical_default", "en")),
        allowed_languages=tuple(str(item) for item in allowed if isinstance(item, str)),
        projection_folder=str(payload.get("projection_folder", "data/translations")),
        record_folder=str(payload.get("record_folder", "data/translations/records")),
        glossary_folder=str(payload.get("glossary_folder", "data/glossary")),
        migration_folder=str(payload.get("migration_folder", "data/language")),
        plan_folder=str(payload.get("plan_folder", "var/language/plans")),
        translation_prefix=str(payload.get("translation_prefix", "tr-")),
        glossary_prefix=str(payload.get("glossary_prefix", "gl-")),
        migration_prefix=str(payload.get("migration_prefix", "ls-")),
        case_kind=str(payload.get("case_kind", "language_switch")),
        max_notes_per_plan=int(payload.get("max_notes_per_plan", 20)),
        model_required=bool(payload.get("model_required", True)),
        derived_marker=str(payload.get("derived_marker", "derived")),
        term_bounds=(int(low), int(high)),
        model_name_pattern=str(payload.get("model_name_pattern", r"^[a-z0-9][a-z0-9._-]{0,39}$")),
    )


def projection_path_for(rules: LanguageRules, language: str, path: str) -> str:
    """Where a derived rendering lives: the same note path, under the language folder."""
    return posixpath.normpath(rules.projection_folder + "/" + language + "/" + path)


def translation_id_for(rules: LanguageRules, path: str, language: str, base_hash: str) -> str:
    """Identify one projection: one note, one language, one set of bytes."""
    payload = json.dumps([path, language, base_hash], sort_keys=True)
    return rules.translation_prefix + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def glossary_id_for(rules: LanguageRules, term: str) -> str:
    """Identify one glossary entry by its canonical term."""
    return rules.glossary_prefix + hashlib.sha256(term.encode("utf-8")).hexdigest()[:16]


def migration_id_for(rules: LanguageRules, plan_id: str) -> str:
    """Identify the durable record of one applied migration."""
    return rules.migration_prefix + hashlib.sha256(plan_id.encode("utf-8")).hexdigest()[:16]


def plan_id_for(binding: Sequence[str]) -> str:
    """Bind a preview to exactly what it saw."""
    payload = json.dumps(list(binding), sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def projection_folder_for(root: Path, rules: LanguageRules, language: str) -> Path:
    """The derived renderings in one language."""
    return root / rules.projection_folder / language


def record_folder_for(root: Path, rules: LanguageRules) -> Path:
    """The durable projection ledger."""
    return root / rules.record_folder


def glossary_folder_for(root: Path, rules: LanguageRules) -> Path:
    """The durable glossary."""
    return root / rules.glossary_folder


def migration_folder_for(root: Path, rules: LanguageRules) -> Path:
    """The durable record of reviewed language migrations."""
    return root / rules.migration_folder


def plan_folder_for(root: Path, rules: LanguageRules) -> Path:
    """The disposable language consent."""
    return root / rules.plan_folder


def save_plan(folder: Path, plan_id: str, payload: Mapping[str, Any]) -> Path:
    """Write the disposable plan the apply must name."""
    folder.mkdir(parents=True, exist_ok=True)
    path = id_path(folder, plan_id)
    atomic_write_text(path, json.dumps(dict(payload), indent=2, sort_keys=True) + NL)
    return path


def load_plan(folder: Path, plan_id: str) -> dict[str, Any] | None:
    """Read one disposable plan, if it is still there."""
    path = id_path(folder, plan_id)
    if not path.is_file():
        return None
    try:
        payload = json_loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def save_record(
    folder: Path, record: Mapping[str, Any], schema: Mapping[str, Any], key: str, label: str
) -> Path:
    """Write one durable language record, refusing to write a broken one."""
    problems = validate_payload(dict(record), schema)
    if problems:
        raise ContractViolation(
            f"{label} record is invalid: " + "; ".join(str(item) for item in problems[:4]),
            hint="Report it: the language ledger is a contract failure.",
        )
    folder.mkdir(parents=True, exist_ok=True)
    path = id_path(folder, str(record[key]))
    atomic_write_text(path, json.dumps(dict(record), indent=2, sort_keys=True) + NL)
    return path


def read_records(
    folder: Path, schema: Mapping[str, Any], pattern: str
) -> tuple[tuple[dict[str, Any], ...], tuple[str, ...]]:
    """Read a language ledger and name the records that broke their contract."""
    if not folder.is_dir():
        return (), ()
    good: list[dict[str, Any]] = []
    broken: list[str] = []
    for path in sorted(folder.glob(pattern)):
        try:
            payload = json_loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            broken.append(path.name)
            continue
        if isinstance(payload, dict) and not validate_payload(payload, schema):
            good.append(payload)
        else:
            broken.append(path.name)
    return tuple(good), tuple(broken)


def glossary_fingerprint(entries: Iterable[Mapping[str, Any]]) -> str:
    """Fingerprint the glossary a projection was rendered under, so an edit invalidates it."""
    rows = sorted(
        (
            str(item.get("term", "")),
            {str(k): str(v) for k, v in dict(item.get("terms", {})).items()},
        )
        for item in entries
    )
    return hashlib.sha256(json.dumps(rows, sort_keys=True).encode("utf-8")).hexdigest()


def term_present(text: str, term: str) -> bool:
    """Whether a term appears as a whole word, ignoring case."""
    if not term:
        return False
    pattern = r"(?<!\w)" + re.escape(term) + r"(?!\w)"
    return re.search(pattern, text, re.IGNORECASE) is not None


def glossary_violations(
    entries: Iterable[Mapping[str, Any]], language: str, source: str, rendered: str
) -> tuple[str, ...]:
    """The glossary terms a rendering dropped or contradicted, in a stable order."""
    offenders: list[str] = []
    for item in entries:
        term = str(item.get("term", ""))
        terms = dict(item.get("terms", {}))
        wanted = str(terms.get(language, ""))
        if not term or not wanted or not term_present(source, term):
            continue
        if not term_present(rendered, wanted):
            offenders.append(term)
    return tuple(sorted(offenders))


def route_for(canonical: str, source_language: str) -> str:
    """How a source reaches synthesis: directly, or through the translation layer."""
    if not source_language or source_language == canonical:
        return ROUTE_DIRECT
    return ROUTE_TRANSLATE
