"""Contract tests for the internal wire seed codec."""

from __future__ import annotations

import copy
import json
from collections.abc import MutableMapping
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest

from codology.model.wire_seed import (
    BadInt64Value,
    BadRefKey,
    MissingRequired,
    NullNotAllowed,
    RefMismatch,
    SeedInstance,
    SeedRef,
    UnknownDefinition,
    UnknownField,
    UnsupportedLogicalType,
    UnsupportedWireFormat,
    WrongValueType,
    decode_payload,
    encode_payload,
)

_PRODUCT_IDENTITY = "replenishment.product"
_VERSION = "1.0.0"
_WAREHOUSE = SeedRef("ObjectType", "replenishment.warehouse", _VERSION, {"name": "WH-01"})
_SUPPLIER = SeedRef("ObjectType", "replenishment.supplier", _VERSION, {"name": "SU-01"})

# Hand-written directly from docs/dev/wire-seed-specification.md §6.
_SPEC_PAYLOAD: dict[str, object] = {
    "wireFormat": "codology.wire.seed/1",
    "identity": _PRODUCT_IDENTITY,
    "version": _VERSION,
    "fields": {
        "name": "Atlas",
        "on_hand": "9007199254740993",
        "reserved_stock": "3",
        "target_stock": "10",
        "warehouse": {
            "kind": "ObjectType",
            "identity": "replenishment.warehouse",
            "version": "1.0.0",
            "key": {"name": "WH-01"},
        },
        "supplier": {
            "kind": "ObjectType",
            "identity": "replenishment.supplier",
            "version": "1.0.0",
            "key": {"name": "SU-01"},
        },
    },
}

_IR_PATH = (
    Path(__file__).resolve().parent.parent
    / "conformance"
    / "ir-minimal"
    / "samples"
    / "valid"
    / "replenishment.ir.json"
)
_IR_DOC = cast(dict[str, object], json.loads(_IR_PATH.read_text(encoding="utf-8")))


def _values(on_hand: int = 9007199254740993) -> dict[str, object]:
    return {
        "name": "Atlas",
        "on_hand": on_hand,
        "reserved_stock": 3,
        "target_stock": 10,
        "warehouse": _WAREHOUSE,
        "supplier": _SUPPLIER,
    }


def _fields(payload: dict[str, object]) -> dict[str, object]:
    return cast(dict[str, object], payload["fields"])


def _wire_ref(payload: dict[str, object], name: str = "warehouse") -> dict[str, object]:
    return cast(dict[str, object], _fields(payload)[name])


def _object_entries(document: dict[str, object], identity: str) -> list[dict[str, object]]:
    definitions = cast(list[dict[str, object]], document["objectTypes"])
    return [definition for definition in definitions if definition["identity"] == identity]


def _product_fields(document: dict[str, object]) -> list[dict[str, object]]:
    return cast(list[dict[str, object]], _object_entries(document, _PRODUCT_IDENTITY)[0]["fields"])


def test_spec_payload_decodes_and_reencodes_exactly() -> None:
    expected = SeedInstance(
        _PRODUCT_IDENTITY,
        _VERSION,
        {
            "name": "Atlas",
            "on_hand": 9007199254740993,
            "reserved_stock": 3,
            "target_stock": 10,
            "warehouse": _WAREHOUSE,
            "supplier": _SUPPLIER,
        },
    )

    decoded = decode_payload(_IR_DOC, _SPEC_PAYLOAD)

    assert decoded == expected
    assert decoded.values["on_hand"] == 9007199254740993
    assert decoded.values["warehouse"] == _WAREHOUSE
    assert decoded.values["supplier"] == _SUPPLIER
    assert (
        encode_payload(_IR_DOC, decoded.identity, decoded.version, decoded.values) == _SPEC_PAYLOAD
    )


def test_native_values_round_trip_to_instance() -> None:
    expected = SeedInstance(_PRODUCT_IDENTITY, _VERSION, _values())

    assert (
        decode_payload(_IR_DOC, encode_payload(_IR_DOC, _PRODUCT_IDENTITY, _VERSION, _values()))
        == expected
    )


@pytest.mark.parametrize("value", [0, -(2**63), 2**63 - 1])
def test_int64_boundaries_round_trip_exactly(value: int) -> None:
    values = _values(value)
    payload = encode_payload(_IR_DOC, _PRODUCT_IDENTITY, _VERSION, values)

    assert cast(dict[str, object], _fields(payload)["on_hand"]) == str(value)
    assert decode_payload(_IR_DOC, payload).values["on_hand"] == value


@pytest.mark.parametrize("value", [-(2**63) - 1, 2**63])
def test_encode_rejects_int64_overflow(value: int) -> None:
    with pytest.raises(BadInt64Value, match="fields.on_hand"):
        encode_payload(_IR_DOC, _PRODUCT_IDENTITY, _VERSION, _values(value))


@pytest.mark.parametrize("value", ["-9223372036854775809", "9223372036854775808"])
def test_decode_rejects_int64_overflow(value: str) -> None:
    payload = copy.deepcopy(_SPEC_PAYLOAD)
    _fields(payload)["on_hand"] = value

    with pytest.raises(BadInt64Value, match="fields.on_hand"):
        decode_payload(_IR_DOC, payload)


@pytest.mark.parametrize("value", ["-0", "01", "-01", "+1", "", " 1", "1.0"])
def test_decode_rejects_noncanonical_int64_strings(value: str) -> None:
    payload = copy.deepcopy(_SPEC_PAYLOAD)
    _fields(payload)["on_hand"] = value

    with pytest.raises(BadInt64Value, match="fields.on_hand"):
        decode_payload(_IR_DOC, payload)


@pytest.mark.parametrize("value", [12, True])
def test_decode_rejects_non_string_int64_wire_values(value: object) -> None:
    payload = copy.deepcopy(_SPEC_PAYLOAD)
    _fields(payload)["on_hand"] = value

    with pytest.raises(BadInt64Value, match="fields.on_hand"):
        decode_payload(_IR_DOC, payload)


def test_encode_rejects_bool_as_integer() -> None:
    values = _values()
    values["on_hand"] = True

    with pytest.raises(WrongValueType, match="fields.on_hand"):
        encode_payload(_IR_DOC, _PRODUCT_IDENTITY, _VERSION, values)


@pytest.mark.parametrize("decode", [False, True])
def test_text_rejects_integer_values(decode: bool) -> None:
    if decode:
        payload = copy.deepcopy(_SPEC_PAYLOAD)
        _fields(payload)["name"] = 7
        with pytest.raises(WrongValueType, match="fields.name"):
            decode_payload(_IR_DOC, payload)
    else:
        values = _values()
        values["name"] = 7
        with pytest.raises(WrongValueType, match="fields.name"):
            encode_payload(_IR_DOC, _PRODUCT_IDENTITY, _VERSION, values)


def test_boolean_logical_type_round_trips_exact_bool() -> None:
    document = copy.deepcopy(_IR_DOC)
    target_stock = next(
        field for field in _product_fields(document) if field["name"] == "target_stock"
    )
    target_stock["logicalType"] = "bool"
    values = _values()
    values["target_stock"] = True

    payload = encode_payload(document, _PRODUCT_IDENTITY, _VERSION, values)

    assert _fields(payload)["target_stock"] is True
    assert decode_payload(document, payload) == SeedInstance(_PRODUCT_IDENTITY, _VERSION, values)


@pytest.mark.parametrize("decode", [False, True])
def test_boolean_logical_type_rejects_integer_values(decode: bool) -> None:
    document = copy.deepcopy(_IR_DOC)
    target_stock = next(
        field for field in _product_fields(document) if field["name"] == "target_stock"
    )
    target_stock["logicalType"] = "bool"
    if decode:
        payload = copy.deepcopy(_SPEC_PAYLOAD)
        _fields(payload)["target_stock"] = 1
        with pytest.raises(WrongValueType, match="target_stock"):
            decode_payload(document, payload)
    else:
        values = _values()
        values["target_stock"] = 1
        with pytest.raises(WrongValueType, match="target_stock"):
            encode_payload(document, _PRODUCT_IDENTITY, _VERSION, values)


@pytest.mark.parametrize("decode", [False, True])
def test_missing_required_field_is_rejected(decode: bool) -> None:
    if decode:
        payload = copy.deepcopy(_SPEC_PAYLOAD)
        del _fields(payload)["target_stock"]
        with pytest.raises(MissingRequired, match="target_stock"):
            decode_payload(_IR_DOC, payload)
    else:
        values = _values()
        del values["target_stock"]
        with pytest.raises(MissingRequired, match="target_stock"):
            encode_payload(_IR_DOC, _PRODUCT_IDENTITY, _VERSION, values)


@pytest.mark.parametrize("decode", [False, True])
def test_missing_required_warehouse_link_is_rejected(decode: bool) -> None:
    if decode:
        payload = copy.deepcopy(_SPEC_PAYLOAD)
        del _fields(payload)["warehouse"]
        with pytest.raises(MissingRequired, match="warehouse"):
            decode_payload(_IR_DOC, payload)
    else:
        values = _values()
        del values["warehouse"]
        with pytest.raises(MissingRequired, match="warehouse"):
            encode_payload(_IR_DOC, _PRODUCT_IDENTITY, _VERSION, values)


@pytest.mark.parametrize("decode", [False, True])
def test_required_null_is_rejected(decode: bool) -> None:
    if decode:
        payload = copy.deepcopy(_SPEC_PAYLOAD)
        _fields(payload)["target_stock"] = None
        with pytest.raises(NullNotAllowed, match="target_stock"):
            decode_payload(_IR_DOC, payload)
    else:
        values = _values()
        values["target_stock"] = None
        with pytest.raises(NullNotAllowed, match="target_stock"):
            encode_payload(_IR_DOC, _PRODUCT_IDENTITY, _VERSION, values)


@pytest.mark.parametrize(
    ("attribute", "replacement"),
    [
        ("kind", "Interface"),
        ("identity", "replenishment.supplier"),
        ("version", "1.1.0"),
    ],
)
@pytest.mark.parametrize("decode", [False, True])
def test_reference_target_must_match_exact_link(
    attribute: str, replacement: str, decode: bool
) -> None:
    if decode:
        payload = copy.deepcopy(_SPEC_PAYLOAD)
        _wire_ref(payload)[attribute] = replacement
        with pytest.raises(RefMismatch, match="fields.warehouse"):
            decode_payload(_IR_DOC, payload)
    else:
        values = _values()
        values["warehouse"] = replace(_WAREHOUSE, **{attribute: replacement})
        with pytest.raises(RefMismatch, match="fields.warehouse"):
            encode_payload(_IR_DOC, _PRODUCT_IDENTITY, _VERSION, values)


@pytest.mark.parametrize("decode", [False, True])
def test_unknown_field_is_rejected(decode: bool) -> None:
    if decode:
        payload = copy.deepcopy(_SPEC_PAYLOAD)
        _fields(payload)["unknown"] = "value"
        with pytest.raises(UnknownField, match="unknown"):
            decode_payload(_IR_DOC, payload)
    else:
        values = _values()
        values["unknown"] = "value"
        with pytest.raises(UnknownField, match="unknown"):
            encode_payload(_IR_DOC, _PRODUCT_IDENTITY, _VERSION, values)


def test_unknown_payload_top_level_member_is_rejected() -> None:
    payload = copy.deepcopy(_SPEC_PAYLOAD)
    payload["extra"] = "not part of the wire shape"

    with pytest.raises(UnknownField, match="payload.extra"):
        decode_payload(_IR_DOC, payload)


def test_unsupported_wire_format_is_rejected() -> None:
    payload = copy.deepcopy(_SPEC_PAYLOAD)
    payload["wireFormat"] = "codology.ir.minimal/1"

    with pytest.raises(UnsupportedWireFormat, match="wireFormat"):
        decode_payload(_IR_DOC, payload)


@pytest.mark.parametrize("decode", [False, True])
def test_unsupported_used_logical_type_fails_closed(decode: bool) -> None:
    document = copy.deepcopy(_IR_DOC)
    target_stock = next(
        field for field in _product_fields(document) if field["name"] == "target_stock"
    )
    target_stock["logicalType"] = "decimal"

    if decode:
        with pytest.raises(UnsupportedLogicalType, match="target_stock"):
            decode_payload(document, _SPEC_PAYLOAD)
    else:
        with pytest.raises(UnsupportedLogicalType, match="target_stock"):
            encode_payload(document, _PRODUCT_IDENTITY, _VERSION, _values())


@pytest.mark.parametrize("decode", [False, True])
def test_unknown_reference_key_field_is_rejected(decode: bool) -> None:
    if decode:
        payload = copy.deepcopy(_SPEC_PAYLOAD)
        _wire_ref(payload)["key"] = {"unknown": "WH-01"}
        with pytest.raises(BadRefKey, match="fields.warehouse.key.unknown"):
            decode_payload(_IR_DOC, payload)
    else:
        values = _values()
        values["warehouse"] = SeedRef(
            "ObjectType", "replenishment.warehouse", _VERSION, {"unknown": "WH-01"}
        )
        with pytest.raises(BadRefKey, match="fields.warehouse.key.unknown"):
            encode_payload(_IR_DOC, _PRODUCT_IDENTITY, _VERSION, values)


@pytest.mark.parametrize("decode", [False, True])
def test_required_reference_key_field_is_rejected_when_absent(decode: bool) -> None:
    if decode:
        payload = copy.deepcopy(_SPEC_PAYLOAD)
        _wire_ref(payload)["key"] = {}
        with pytest.raises(BadRefKey, match="fields.warehouse.key.name"):
            decode_payload(_IR_DOC, payload)
    else:
        values = _values()
        values["warehouse"] = SeedRef("ObjectType", "replenishment.warehouse", _VERSION, {})
        with pytest.raises(BadRefKey, match="fields.warehouse.key.name"):
            encode_payload(_IR_DOC, _PRODUCT_IDENTITY, _VERSION, values)


def test_unknown_definition_is_rejected() -> None:
    with pytest.raises(UnknownDefinition, match="missing.definition"):
        encode_payload(_IR_DOC, "missing.definition", _VERSION, {})


def test_optional_values_stay_absent_and_nullable_values_round_trip() -> None:
    document = copy.deepcopy(_IR_DOC)
    name_field = next(field for field in _product_fields(document) if field["name"] == "name")
    name_field["required"] = False
    name_field["nullable"] = True
    values = _values()
    del values["name"]

    omitted = encode_payload(document, _PRODUCT_IDENTITY, _VERSION, values)
    assert "name" not in _fields(omitted)
    assert "name" not in decode_payload(document, omitted).values

    values["name"] = None
    with_null = encode_payload(document, _PRODUCT_IDENTITY, _VERSION, values)
    assert _fields(with_null)["name"] is None
    assert decode_payload(document, with_null).values["name"] is None


def test_seed_instance_and_reference_mappings_are_read_only() -> None:
    instance = SeedInstance(_PRODUCT_IDENTITY, _VERSION, _values())
    reference = _WAREHOUSE

    with pytest.raises(TypeError):
        cast(MutableMapping[str, object], instance.values)["name"] = "changed"
    with pytest.raises(TypeError):
        cast(MutableMapping[str, object], reference.key)["name"] = "changed"
