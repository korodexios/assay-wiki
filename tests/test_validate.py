"""The stdlib JSON-Schema-subset validator that makes the pinned schemas enforceable."""

from __future__ import annotations

from typing import Any

import pytest
from korodexios_core.kernel.contracts import sha256_file

from assay_wiki.contract.validate import load_schema, type_name, validate_payload
from assay_wiki.errors import ContractViolation

SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["id", "hash"],
    "additionalProperties": False,
    "properties": {
        "id": {"type": "string", "pattern": "^x-[0-9a-f]{4}$"},
        "hash": {"type": "string", "minLength": 3, "maxLength": 6},
        "count": {"type": "integer", "minimum": 1, "maximum": 3},
        "flag": {"type": "boolean"},
        "kind": {"enum": ["a", "b"]},
        "tags": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 2},
        "note": {"type": ["string", "null"]},
        "either": {"anyOf": [{"type": "string"}, {"type": "integer"}]},
        "exactly": {"oneOf": [{"type": "string"}, {"type": "integer"}]},
        "chain": {"$ref": "#/$defs/chain"},
    },
    "$defs": {
        "chain": {
            "type": "object",
            "required": ["next"],
            "properties": {"next": {"type": "string"}},
        }
    },
}


def test_a_valid_payload_reports_nothing() -> None:
    payload = {
        "id": "x-ab12",
        "hash": "abc",
        "count": 2,
        "flag": True,
        "kind": "a",
        "tags": ["one"],
        "note": None,
        "either": 3,
        "exactly": "s",
        "chain": {"next": "on"},
    }
    assert validate_payload(payload, SCHEMA) == ()


def test_a_wrong_type_names_the_path_and_stops_descending() -> None:
    problems = validate_payload({"id": 7, "hash": "abc"}, SCHEMA)
    assert problems == ("$.id: expected type string, got integer",)


def test_a_type_union_accepts_null() -> None:
    assert validate_payload({"id": "x-ab12", "hash": "abc", "note": None}, SCHEMA) == ()
    assert "expected" in validate_payload({"id": "x-ab12", "hash": "abc", "note": 5}, SCHEMA)[0]


def test_a_missing_required_field_is_named() -> None:
    assert validate_payload({"id": "x-ab12"}, SCHEMA) == ("$.hash: required and missing",)


def test_an_undeclared_field_is_refused_when_additional_properties_are_off() -> None:
    problems = validate_payload({"id": "x-ab12", "hash": "abc", "extra": 1}, SCHEMA)
    assert problems == ("$.extra: not declared by the schema",)


def test_a_pattern_and_a_length_bound_are_both_enforced() -> None:
    assert (
        "$.id: 'nope' does not match" in validate_payload({"id": "nope", "hash": "abc"}, SCHEMA)[0]
    )
    assert (
        "$.hash: shorter than 3 characters"
        in validate_payload({"id": "x-ab12", "hash": "ab"}, SCHEMA)[0]
    )
    assert "longer than 6" in validate_payload({"id": "x-ab12", "hash": "abcdefg"}, SCHEMA)[0]


def test_numeric_bounds_are_enforced() -> None:
    problems = validate_payload({"id": "x-ab12", "hash": "abc", "count": 9}, SCHEMA)
    assert problems == ("$.count: 9 is above the maximum 3",)
    assert (
        "below the minimum"
        in validate_payload({"id": "x-ab12", "hash": "abc", "count": 0}, SCHEMA)[0]
    )


def test_a_boolean_is_not_an_integer() -> None:
    assert (
        "expected type integer"
        in validate_payload({"id": "x-ab12", "hash": "abc", "count": True}, SCHEMA)[0]
    )


def test_an_enum_refuses_a_value_outside_it() -> None:
    assert (
        "is not one of" in validate_payload({"id": "x-ab12", "hash": "abc", "kind": "c"}, SCHEMA)[0]
    )


def test_array_items_and_bounds_are_checked() -> None:
    assert (
        "fewer than 1 items"
        in validate_payload({"id": "x-ab12", "hash": "abc", "tags": []}, SCHEMA)[0]
    )
    assert (
        "$.tags[1]: expected type string"
        in validate_payload({"id": "x-ab12", "hash": "abc", "tags": ["a", 2]}, SCHEMA)[0]
    )
    assert (
        "more than 2 items"
        in validate_payload({"id": "x-ab12", "hash": "abc", "tags": ["a", "b", "c"]}, SCHEMA)[0]
    )


def test_anyOf_and_oneOf_are_both_reported() -> None:
    assert (
        "matches no branch of anyOf"
        in validate_payload({"id": "x-ab12", "hash": "abc", "either": True}, SCHEMA)[0]
    )
    assert (
        "matches no branch of oneOf"
        in validate_payload({"id": "x-ab12", "hash": "abc", "exactly": True}, SCHEMA)[0]
    )


def test_unique_items_are_enforced_when_required() -> None:
    schema: dict[str, Any] = {"type": "array", "items": {"type": "string"}, "uniqueItems": True}
    assert "duplicate item, uniqueItems is required" in validate_payload(["a", "a"], schema)[0]
    assert validate_payload(["a", "b"], schema) == ()
    objects: dict[str, Any] = {"type": "array", "items": {"type": "object"}, "uniqueItems": True}
    assert "duplicate item" in validate_payload([{"k": 1}, {"k": 1}], objects)[0]


def test_a_local_ref_is_followed_and_its_path_is_reported() -> None:
    problems = validate_payload({"id": "x-ab12", "hash": "abc", "chain": {}}, SCHEMA)
    assert problems == ("$.chain.next: required and missing",)


def test_an_unresolved_ref_is_a_problem_of_its_own() -> None:
    assert "unresolved $ref" in validate_payload(5, {"$ref": "#/$defs/missing"})[0]


def test_type_name_names_json_types_not_python_ones() -> None:
    values: list[Any] = [None, True, 1, 1.5, "s", [], {}]
    assert [type_name(value) for value in values] == [
        "null",
        "boolean",
        "integer",
        "number",
        "string",
        "array",
        "object",
    ]


def test_load_schema_reads_a_pinned_file(tmp_path: Any) -> None:
    path = tmp_path / "s.json"
    path.write_text('{"type": "object"}', encoding="utf-8")
    assert load_schema(tmp_path, "s.json") == {"type": "object"}


def test_a_missing_schema_is_fatal(tmp_path: Any) -> None:
    with pytest.raises(ContractViolation):
        load_schema(tmp_path, "gone.json")


def test_a_malformed_schema_is_fatal(tmp_path: Any) -> None:
    (tmp_path / "bad.json").write_text("{nope", encoding="utf-8")
    with pytest.raises(ContractViolation):
        load_schema(tmp_path, "bad.json")
    (tmp_path / "scalar.json").write_text("7", encoding="utf-8")
    with pytest.raises(ContractViolation):
        load_schema(tmp_path, "scalar.json")


def test_the_pinned_source_schema_is_itself_valid_json() -> None:
    from assay_wiki.domain.sources import SOURCE_SCHEMA
    from assay_wiki.version import stamps

    schema = load_schema(_contract_root(), SOURCE_SCHEMA)
    assert schema["title"] == "assay-wiki source record"
    assert stamps()["schema"] == "1"
    assert sha256_file(_contract_root() / SOURCE_SCHEMA)


def _contract_root() -> Any:
    from pathlib import Path

    return Path(__file__).resolve().parents[1] / "contracts"
