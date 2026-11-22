"""Phase 5.1: the schema validator enforces what the bundle's schemas say (S-01..S-03, D2-18)."""

from __future__ import annotations

import json
from typing import Any

from assay_wiki.contract.validate import SUPPORTED_KEYWORDS, validate_payload
from tests.conftest import REPO_ROOT


def keywords_of(node: Any, found: set[str]) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            if key in ("properties", "$defs", "definitions", "patternProperties"):
                for child in value.values():
                    keywords_of(child, found)
                continue
            if key in ("enum", "const", "required", "default", "examples"):
                found.add(key)
                continue
            found.add(key)
            keywords_of(value, found)
    elif isinstance(node, list):
        for child in node:
            keywords_of(child, found)


def test_every_keyword_the_bundle_uses_is_enforced() -> None:
    """S-01: a schema keyword the validator ignores is a silent hole."""
    found: set[str] = set()
    for path in (REPO_ROOT / "contracts" / "schemas").glob("*.json"):
        keywords_of(json.loads(path.read_text(encoding="utf-8")), found)
    informational = {"$schema", "$id", "title", "description", "$comment", "examples", "default"}
    assert found - SUPPORTED_KEYWORDS - informational <= set(), sorted(
        found - SUPPORTED_KEYWORDS - informational
    )


def test_min_properties_and_property_names() -> None:
    schema = {"type": "object", "minProperties": 2, "propertyNames": {"pattern": "^[a-z]+$"}}
    assert validate_payload({"a": 1}, schema)
    assert validate_payload({"a": 1, "B": 2}, schema)
    assert not validate_payload({"a": 1, "b": 2}, schema)


def test_additional_properties_may_be_a_schema_next_to_properties() -> None:
    schema = {
        "type": "object",
        "properties": {"known": {"type": "string"}},
        "additionalProperties": {"type": "integer"},
    }
    assert not validate_payload({"known": "x", "other": 3}, schema)
    assert validate_payload({"known": "x", "other": "not a number"}, schema)


def test_enum_does_not_confuse_booleans_and_integers() -> None:
    assert validate_payload(True, {"enum": [1, 2]})
    assert validate_payload(1, {"enum": [True]})
    assert not validate_payload(1, {"enum": [1, 2]})
