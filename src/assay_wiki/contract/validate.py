"""A dependency-free validator for the practical JSON-Schema subset the bundle uses.

The chassis is stdlib-first and `jsonschema` would be a runtime dependency every project
would have to argue for, so the subset the contract bundle actually needs lives here:
type (with unions), required, properties, additionalProperties, items, enum, const,
pattern, minLength/maxLength, minimum/maximum, minItems/maxItems, uniqueItems, anyOf, oneOf, and a
local `$ref` into `$defs`. It reports every violation it finds, as a path-qualified
string, and never repairs anything.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from assay_wiki.domain.jsonio import loads as json_loads

from ..errors import ContractViolation

EMITTED_CODES: tuple[str, ...] = ()

SUPPORTED_KEYWORDS: frozenset[str] = frozenset(
    {
        "type", "required", "properties", "additionalProperties", "items", "enum", "const",
        "pattern", "minLength", "maxLength", "minimum", "maximum", "minItems", "maxItems",
        "uniqueItems", "anyOf", "oneOf", "$ref", "minProperties", "maxProperties",
        "propertyNames", "schema_version",
    }
)  # fmt: skip

_TYPES: dict[str, tuple[type, ...]] = {
    "object": (dict,),
    "array": (list,),
    "string": (str,),
    "integer": (int,),
    "number": (int, float),
    "boolean": (bool,),
    "null": (type(None),),
}


def type_name(value: Any) -> str:
    """Return the JSON type name for a Python value."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "integer" if isinstance(value, int) else "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _matches_type(value: Any, wanted: Any) -> bool:
    """Return True when *value* is one of the types the schema allows."""
    names = [wanted] if isinstance(wanted, str) else list(wanted)
    for name in names:
        allowed = _TYPES.get(name)
        if allowed is None:
            continue
        if name == "integer" and isinstance(value, bool):
            continue
        if name == "number" and isinstance(value, bool):
            continue
        if isinstance(value, allowed):
            return True
    return False


def validate_payload(
    payload: Any,
    schema: Mapping[str, Any],
    *,
    root: Mapping[str, Any] | None = None,
    path: str = "$",
) -> tuple[str, ...]:
    """Return one problem string per violation; an empty tuple means the payload is valid.

    A payload nested deeper than the interpreter can recurse is a violation, not a crash.
    """
    try:
        return _validate_payload(payload, schema, root=root, path=path)
    except RecursionError:
        return (f"{path}: nested too deeply to validate",)


def _validate_payload(
    payload: Any,
    schema: Mapping[str, Any],
    *,
    root: Mapping[str, Any] | None = None,
    path: str = "$",
) -> tuple[str, ...]:
    origin = root if root is not None else schema
    ref = schema.get("$ref")
    if isinstance(ref, str):
        target = _resolve_ref(ref, origin)
        if target is None:
            return (f"{path}: unresolved $ref {ref!r}",)
        return validate_payload(payload, target, root=origin, path=path)
    problems: list[str] = []
    wanted = schema.get("type")
    if wanted is not None and not _matches_type(payload, wanted):
        names = wanted if isinstance(wanted, str) else ", ".join(str(item) for item in wanted)
        problems.append(f"{path}: expected type {names}, got {type_name(payload)}")
        return tuple(problems)
    if "enum" in schema and not any(_same(payload, item) for item in schema["enum"]):
        problems.append(f"{path}: {payload!r} is not one of {schema['enum']}")
    if "const" in schema and not _same(payload, schema["const"]):
        problems.append(f"{path}: must equal {schema['const']!r}")
    if isinstance(payload, str):
        minimum = schema.get("minLength")
        if isinstance(minimum, int) and len(payload) < minimum:
            problems.append(f"{path}: shorter than {minimum} characters")
        maximum = schema.get("maxLength")
        if isinstance(maximum, int) and len(payload) > maximum:
            problems.append(f"{path}: longer than {maximum} characters")
        pattern = schema.get("pattern")
        if isinstance(pattern, str) and re.search(pattern, payload) is None:
            problems.append(f"{path}: {payload!r} does not match {pattern!r}")
    if isinstance(payload, (int, float)) and not isinstance(payload, bool):
        minimum = schema.get("minimum")
        if isinstance(minimum, (int, float)) and payload < minimum:
            problems.append(f"{path}: {payload} is below the minimum {minimum}")
        maximum = schema.get("maximum")
        if isinstance(maximum, (int, float)) and payload > maximum:
            problems.append(f"{path}: {payload} is above the maximum {maximum}")
    if isinstance(payload, list):
        minimum = schema.get("minItems")
        if isinstance(minimum, int) and len(payload) < minimum:
            problems.append(f"{path}: fewer than {minimum} items")
        maximum = schema.get("maxItems")
        if isinstance(maximum, int) and len(payload) > maximum:
            problems.append(f"{path}: more than {maximum} items")
        if schema.get("uniqueItems") is True:
            seen: set[str] = set()
            for index, item in enumerate(payload):
                key = json.dumps(item, sort_keys=True)
                if key in seen:
                    problems.append(f"{path}[{index}]: duplicate item, uniqueItems is required")
                seen.add(key)
        item_schema = schema.get("items")
        if isinstance(item_schema, Mapping):
            for index, item in enumerate(payload):
                problems.extend(
                    validate_payload(item, item_schema, root=origin, path=f"{path}[{index}]")
                )
    if isinstance(payload, dict):
        minimum_props = schema.get("minProperties")
        if isinstance(minimum_props, int) and len(payload) < minimum_props:
            problems.append(f"{path}: fewer than {minimum_props} properties")
        maximum_props = schema.get("maxProperties")
        if isinstance(maximum_props, int) and len(payload) > maximum_props:
            problems.append(f"{path}: more than {maximum_props} properties")
        key_schema = schema.get("propertyNames")
        if isinstance(key_schema, Mapping):
            for key in payload:
                problems.extend(
                    f"{path}.{key} (property name): {item}"
                    for item in validate_payload(key, key_schema, root=origin, path="$")
                )
        required = schema.get("required")
        if isinstance(required, Sequence):
            for key in required:
                if key not in payload:
                    problems.append(f"{path}.{key}: required and missing")
        properties = schema.get("properties")
        declared = properties if isinstance(properties, Mapping) else {}
        extra = schema.get("additionalProperties")
        for key, value in payload.items():
            child = declared.get(key)
            if isinstance(child, Mapping):
                problems.extend(validate_payload(value, child, root=origin, path=f"{path}.{key}"))
            elif extra is False and isinstance(properties, Mapping):
                problems.append(f"{path}.{key}: not declared by the schema")
            elif isinstance(extra, Mapping):
                problems.extend(validate_payload(value, extra, root=origin, path=f"{path}.{key}"))
    for keyword in ("anyOf", "oneOf"):
        branch = schema.get(keyword)
        if isinstance(branch, list):
            matches = sum(
                1
                for item in branch
                if isinstance(item, Mapping)
                and not validate_payload(payload, item, root=origin, path=path)
            )
            if matches == 0:
                problems.append(f"{path}: matches no branch of {keyword}")
            if keyword == "oneOf" and matches != 1:
                problems.append(f"{path}: matches {matches} branches of oneOf")
    return tuple(problems)


def _same(left: Any, right: Any) -> bool:
    """JSON equality: True is not 1, and 1 is not 1.0's boolean twin."""
    if isinstance(left, bool) != isinstance(right, bool):
        return False
    return bool(left == right)


def _resolve_ref(ref: str, origin: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """Follow a local '#/$defs/name' reference."""
    if not ref.startswith("#/"):
        return None
    cursor: Any = origin
    for part in ref[2:].split("/"):
        if not isinstance(cursor, Mapping) or part not in cursor:
            return None
        cursor = cursor[part]
    return cursor if isinstance(cursor, Mapping) else None


def load_schema(contract_dir: Path, name: str) -> Mapping[str, Any]:
    """Read a pinned schema from the contract directory."""
    path = contract_dir / name
    if not path.is_file():
        raise ContractViolation(
            f"the schema {path} is declared by the bundle and missing",
            hint="Restore the schema file; the system never accepts a payload it cannot check.",
        )
    try:
        payload = json_loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ContractViolation(f"the schema {path} is not readable JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise ContractViolation(f"the schema {path} must hold a JSON object")
    return payload
