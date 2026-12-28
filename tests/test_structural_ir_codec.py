"""Focused codec tests driven by shared portable profile vectors."""

from __future__ import annotations

import json
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal, localcontext
from pathlib import Path
from typing import Any, Literal, cast

import pytest

from codology.model.structural_ir import (
    MISSING,
    UNDEFINED,
    WIRE_FORMAT,
    Cardinality,
    CodecCollectionType,
    CodecDefinition,
    CodecEnumType,
    CodecField,
    CodecFieldType,
    CodecKeyShape,
    CodecLinkType,
    CodecValueType,
    CompositeKeyShape,
    Money,
    ScalarFieldType,
    ScalarKeyShape,
    StructuralIrError,
    StructuralKind,
    StructuralReference,
    WireRef,
    codec_definition_from_structural,
    decode_payload,
    encode_payload,
    read_structural_ir,
)

_FIXTURES = Path(__file__).parent / "fixtures"
_NUMERIC: dict[str, Any] = json.loads(
    (_FIXTURES / "numeric-unit-time-vectors.json").read_text(encoding="utf-8")
)
_WIRE: dict[str, Any] = json.loads(
    (_FIXTURES / "structural-wire-vectors.json").read_text(encoding="utf-8")
)
_DESCRIPTOR: dict[str, Any] = json.loads(
    (_FIXTURES / "structural-ir-v2-descriptor.json").read_text(encoding="utf-8")
)

_SCALAR_NAMES = {
    "String": "str",
    "Boolean": "bool",
    "Int64": "int64",
    "Decimal": "decimal",
    "Money": "money",
    "Date": "date",
    "Instant": "instant",
    "Duration": "duration",
}
_DEFAULT_LINK_TARGET = StructuralReference("ObjectType", "replenishment.warehouse", "1.0.0")
_DEFAULT_KEY_SHAPE = CompositeKeyShape((("name", "str"),))


def _scalar_type(name: str, constraints: dict[str, object] | None = None) -> ScalarFieldType:
    canonical = _SCALAR_NAMES.get(name, name)
    if canonical == "decimal":
        return ScalarFieldType(
            "decimal",
            precision=cast(int | None, (constraints or {}).get("precision")),
            scale=cast(int | None, (constraints or {}).get("scale")),
        )
    if canonical == "money":
        return ScalarFieldType(
            "money",
            currency=cast(str | None, (constraints or {}).get("currency")),
            minor_unit_scale=cast(int | None, (constraints or {}).get("minor_unit_scale")),
        )
    return ScalarFieldType(cast(Any, canonical))


def _key_shape(raw: object) -> CodecKeyShape | None:
    if raw is None:
        return None
    if isinstance(raw, str):
        return ScalarKeyShape(_scalar_type(raw).name)
    if isinstance(raw, dict):
        mapping = cast(dict[str, str], raw)
        return CompositeKeyShape(
            tuple((name, _scalar_type(grammar).name) for name, grammar in mapping.items())
        )
    raise AssertionError(f"unexpected key shape: {raw!r}")


def _type_from_contract(spec: dict[str, Any]) -> CodecFieldType:
    kind = spec["type"]
    if isinstance(kind, str) and kind in _SCALAR_NAMES:
        return _scalar_type(kind, cast(dict[str, object] | None, spec.get("constraints")))
    if kind == "Enum":
        raw_open = spec.get("open")
        members = tuple(cast(list[str], spec["members"])) if "members" in spec else None
        return CodecEnumType(raw_open if isinstance(raw_open, bool) else None, members)
    if kind == "Value":
        return CodecValueType(
            tuple(
                _field_from_contract(dict(item))
                for item in cast(list[dict[str, object]], spec["valueFields"])
            )
        )
    if kind == "Collection":
        raw_element = spec["elementType"]
        element = (
            _type_from_contract(cast(dict[str, Any], raw_element))
            if isinstance(raw_element, dict)
            else _scalar_type(str(raw_element))
        )
        return CodecCollectionType(
            cast(Literal["sequence", "set"], spec.get("collectionKind")), element
        )
    if kind == "Link":
        maybe_target = spec.get("target")
        if isinstance(maybe_target, dict):
            raw_target = cast(dict[str, Any], maybe_target)
            target = StructuralReference(
                cast(StructuralKind, raw_target["kind"]),
                cast(str, raw_target["identity"]),
                cast(str, raw_target["version"]),
            )
            shape = _key_shape(raw_target.get("key"))
        else:
            target = _DEFAULT_LINK_TARGET
            shape = _DEFAULT_KEY_SHAPE
        return CodecLinkType(target, cast(Cardinality | None, spec.get("cardinality")), shape)
    raise AssertionError(f"unexpected contract type: {kind!r}")


def _field_from_contract(spec: dict[str, Any]) -> CodecField:
    name = cast(str, spec.get("field") or spec.get("name") or "value")
    required = spec.get("required", False)
    nullable = spec.get("nullable", False)
    assert isinstance(required, bool) and isinstance(nullable, bool)
    return CodecField(
        name,
        _type_from_contract(spec),
        required,
        nullable,
        cast(str | None, spec.get("unit")),
    )


def _definition_from_contract(contract: dict[str, Any], version: str = "1.0.0") -> CodecDefinition:
    identity = cast(str, _WIRE["definition"]["identity"])
    maybe_fields = contract.get("fields")
    if isinstance(maybe_fields, list):
        fields = tuple(
            _field_from_contract(dict(item)) for item in cast(list[dict[str, Any]], maybe_fields)
        )
    elif "field" in contract:
        fields = (_field_from_contract(contract),)
    else:
        fields = ()
    return CodecDefinition(identity, version, fields)


def _wire_payload(vector: dict[str, Any], definition: CodecDefinition) -> object:
    if "rawPayload" in vector:
        return cast(str, vector["rawPayload"])
    payload: dict[str, object] = {
        "wireFormat": vector.get("wireFormat", WIRE_FORMAT),
        "identity": definition.identity,
        "version": vector.get("definitionVersion", definition.version),
        "fields": deepcopy(vector.get("fields", {})),
    }
    for key in cast(list[str], vector.get("envelopeFieldsOmitted", [])):
        payload.pop(key, None)
    payload.update(cast(dict[str, object], vector.get("extraTopLevel", {})))
    return payload


def _native_key(wire: object, shape: CodecKeyShape | None) -> object:
    if isinstance(shape, ScalarKeyShape):
        return _native_scalar(_scalar_type(shape.name), wire)
    if isinstance(shape, CompositeKeyShape):
        raw = cast(dict[str, object], wire)
        return {
            name: _native_scalar(_scalar_type(grammar), raw[name])
            for name, grammar in shape.members
        }
    raise AssertionError("missing key shape")


def _native_scalar(field_type: ScalarFieldType, wire: object) -> object:
    name = field_type.name
    if name in ("str", "bool"):
        return wire
    if name == "int64":
        return int(cast(str, wire))
    if name == "decimal":
        return Decimal(cast(str, wire))
    if name == "money":
        raw = cast(dict[str, object], wire)
        return Money(
            int(str(raw["minor_units"])),
            cast(str, raw["currency"]),
            int(str(raw["minor_unit_scale"])),
        )
    if name == "date":
        return date.fromisoformat(cast(str, wire))
    if name == "instant":
        return datetime.fromisoformat(cast(str, wire).replace("Z", "+00:00")).astimezone(UTC)
    if name == "duration":
        return int(str(cast(dict[str, object], wire)["value"]))
    raise AssertionError(f"unexpected scalar: {name}")


def _wire_fields(payload: dict[str, object]) -> dict[str, Any]:
    return cast(dict[str, Any], payload["fields"])


def _native_record(fields_wire: dict[str, Any], definition: CodecDefinition) -> dict[str, object]:
    result: dict[str, object] = {}
    for name, value in fields_wire.items():
        field = next((item for item in definition.fields if item.name == name), None)
        if field is None:
            result[name] = value
            continue
        ftype = field.type
        if value is None:
            result[name] = None
        elif isinstance(ftype, (ScalarFieldType, CodecEnumType)):
            result[name] = (
                _native_scalar(ftype, value) if isinstance(ftype, ScalarFieldType) else value
            )
        elif isinstance(ftype, CodecValueType):
            result[name] = _native_record(
                cast(dict[str, object], value), CodecDefinition("", "", ftype.fields)
            )
        elif isinstance(ftype, CodecCollectionType):
            element = ftype.element
            result[name] = tuple(
                _native_scalar(element, item) if isinstance(element, ScalarFieldType) else item
                for item in cast(list[object], value)
            )
        else:
            key_shape = ftype.key_shape

            def ref_native(raw: object, shape: CodecKeyShape | None = key_shape) -> WireRef:
                item = cast(dict[str, object], raw)
                return WireRef(
                    cast(str, item["kind"]),
                    cast(str, item["identity"]),
                    cast(str, item["version"]),
                    _native_key(item["key"], shape),
                )

            if ftype.cardinality == "many":
                result[name] = tuple(ref_native(item) for item in cast(list[object], value))
            else:
                result[name] = ref_native(value)
    return result


@pytest.mark.parametrize("vector", _NUMERIC["vectors"], ids=lambda item: cast(str, item["id"]))
def test_numeric_vectors_decode_and_encode(vector: dict[str, Any]) -> None:
    """Every numeric/unit/time boundary vector runs through decode and encode."""
    field_type = _scalar_type(cast(str, vector["type"]))
    definition = CodecDefinition(
        "fixture.numeric",
        "1.0.0",
        (CodecField("value", field_type, True, False, "microsecond"),),
    )
    payload = {
        "wireFormat": WIRE_FORMAT,
        "identity": definition.identity,
        "version": definition.version,
        "fields": {"value": vector["wire"]},
    }
    expected = cast(dict[str, object], vector["expected"])
    if expected["decision"] == "reject":
        with pytest.raises(StructuralIrError) as raised:
            decode_payload(payload, definition)
        error = raised.value
        expected_code = "null_not_allowed" if vector["wire"] is None else "invalid_value"
        assert error.code == expected_code
        assert error.path == "/fields/value" or error.path.startswith("/fields/value/")
        assert isinstance(error.expected, str) and error.expected
        return

    native = decode_payload(payload, definition)
    encoded = encode_payload(native, definition)
    assert _wire_fields(encoded)["value"] == expected["exact"]
    assert encode_payload(decode_payload(encoded, definition), definition) == encoded
    if cast(str, vector["type"]) == "Decimal":
        value = native["value"]
        assert isinstance(value, Decimal)
        digits, exponent = value.as_tuple().digits, value.as_tuple().exponent
        assert isinstance(exponent, int)
        coefficient = "".join(str(digit) for digit in digits).lstrip("0") or "0"
        assert len(coefficient) == expected["precision"]
        assert -exponent == expected["scale"]
    elif cast(str, vector["type"]) == "Int64":
        assert type(native["value"]) is int
    elif cast(str, vector["type"]) == "Money":
        assert isinstance(native["value"], Money)
    elif cast(str, vector["type"]) == "Date":
        assert isinstance(native["value"], date)
    elif cast(str, vector["type"]) == "Instant":
        assert isinstance(native["value"], datetime) and native["value"].tzinfo == UTC
    elif cast(str, vector["type"]) == "Duration":
        assert type(native["value"]) is int


@pytest.mark.parametrize("vector", _WIRE["vectors"], ids=lambda item: cast(str, item["id"]))
def test_structural_wire_vectors(vector: dict[str, Any]) -> None:
    """Every structural wire vector checks decision, path/code and round-trip."""
    contract = cast(dict[str, object], vector["contract"])
    definition = _definition_from_contract(contract)
    payload = _wire_payload(vector, definition)
    expected = cast(dict[str, object], vector["expected"])

    if vector.get("operation") == "encode":
        record = _native_record(cast(dict[str, object], vector.get("fields", {})), definition)
        if vector.get("hostState") == "undefined":
            record[cast(str, contract["field"])] = UNDEFINED
        if expected["decision"] == "reject":
            with pytest.raises(StructuralIrError) as raised:
                encode_payload(record, definition)
            assert raised.value.code == expected["code"]
            assert raised.value.path == expected["path"]
            return
        encoded = encode_payload(record, definition)
        assert encoded["fields"] == expected["reencodedFields"]
        return

    if expected["decision"] == "reject":
        with pytest.raises(StructuralIrError) as raised:
            decode_payload(payload, definition)
        assert raised.value.code == expected["code"]
        assert raised.value.path == expected["path"]
        return

    native = decode_payload(payload, definition)
    encoded = encode_payload(native, definition)
    assert encoded["fields"] == expected["exactFields"]
    assert encoded["fields"] == expected["reencodedFields"]
    assert decode_payload(encode_payload(native, definition), definition) == native


def test_presence_matrix_and_falsy_native_values() -> None:
    """Missing, explicit null and falsy values round-trip without aliasing."""
    for required in (True, False):
        for nullable in (True, False):
            definition = CodecDefinition(
                "fixture.presence",
                "1.0.0",
                (CodecField("cost", _scalar_type("Decimal"), required, nullable),),
            )
            states: list[tuple[dict[str, object], object, dict[str, object]]] = [
                ({}, MISSING, {}),
                ({"cost": None}, None, {"cost": None}),
                ({"cost": "12.50"}, Decimal("12.50"), {"cost": "12.50"}),
            ]
            for wire_fields, native_expected, wire_expected in states:
                payload = {
                    "wireFormat": WIRE_FORMAT,
                    "identity": definition.identity,
                    "version": "1.0.0",
                    "fields": wire_fields,
                }
                accept = (
                    (wire_fields == {} and not required)
                    or (wire_fields == {"cost": None} and nullable)
                    or wire_fields == {"cost": "12.50"}
                )
                if accept:
                    native = decode_payload(payload, definition)
                    assert native["cost"] == native_expected
                    assert (native["cost"] is MISSING) == (native_expected is MISSING)
                    assert encode_payload(native, definition)["fields"] == wire_expected
                    continue
                with pytest.raises(StructuralIrError):
                    decode_payload(payload, definition)
                with pytest.raises(StructuralIrError) as raised:
                    encode_payload(
                        {
                            "cost": MISSING
                            if not wire_fields
                            else None
                            if "cost" in wire_fields and wire_fields["cost"] is None
                            else Decimal("12.50"),
                        },
                        definition,
                    )
                assert raised.value.code in ("missing_required", "null_not_allowed")
                assert raised.value.path == "/fields/cost"

    falsy_def = CodecDefinition(
        "fixture.falsy",
        "1.0.0",
        (
            CodecField("cost", _scalar_type("Int64"), False, False),
            CodecField("enabled", _scalar_type("Boolean"), False, False),
            CodecField("label", _scalar_type("String"), False, False),
        ),
    )
    payload = {
        "wireFormat": WIRE_FORMAT,
        "identity": "fixture.falsy",
        "version": "1.0.0",
        "fields": {"cost": "0", "enabled": False, "label": ""},
    }
    native = decode_payload(payload, falsy_def)
    assert native == {"cost": 0, "enabled": False, "label": ""}
    assert encode_payload(native, falsy_def) == payload

    with pytest.raises(StructuralIrError) as raised:
        encode_payload({"cost": UNDEFINED}, falsy_def)
    assert raised.value.code == "undefined_not_json"
    assert raised.value.path == "/fields/cost"


def test_boolean_and_string_strictness() -> None:
    """Booleans reject 0/1/'false' and strings reject numeric/boolean coercion."""
    definition = CodecDefinition(
        "fixture.strict",
        "1.0.0",
        (
            CodecField("enabled", _scalar_type("Boolean"), True, False),
            CodecField("label", _scalar_type("String"), True, False),
        ),
    )
    valid_wire = {
        "wireFormat": WIRE_FORMAT,
        "identity": "fixture.strict",
        "version": "1.0.0",
        "fields": {"enabled": False, "label": ""},
    }
    assert decode_payload(valid_wire, definition) == {"enabled": False, "label": ""}
    assert encode_payload({"enabled": False, "label": ""}, definition) == valid_wire
    for bad in (0, 1, "false", "true", None):
        for side in ("decode", "encode"):
            with pytest.raises(StructuralIrError) as raised:
                if side == "decode":
                    decode_payload(
                        {**valid_wire, "fields": {"enabled": bad, "label": ""}}, definition
                    )
                else:
                    encode_payload({"enabled": bad, "label": ""}, definition)
            assert raised.value.code == ("null_not_allowed" if bad is None else "invalid_value")
            assert raised.value.path == "/fields/enabled"
    for bad in (0, 1, False, 12.5, None):
        with pytest.raises(StructuralIrError) as raised:
            encode_payload({"enabled": True, "label": bad}, definition)
        assert raised.value.code == ("null_not_allowed" if bad is None else "invalid_value")
        assert raised.value.path == "/fields/label"


def test_python_native_int64_bounds_and_decimal_context_no_rounding() -> None:
    """Native encode checks Int64 domain and never rounds Decimal values."""
    definition = CodecDefinition(
        "fixture.native",
        "1.0.0",
        (
            CodecField("count", _scalar_type("Int64"), True, False),
            CodecField(
                "amount", _scalar_type("Decimal", {"precision": 38, "scale": 2}), True, False
            ),
        ),
    )
    valid = {"count": 9007199254740993, "amount": Decimal("12.50")}
    with localcontext() as ctx:
        ctx.prec = 3
        encoded = encode_payload(valid, definition)
        assert encoded["fields"] == {"count": "9007199254740993", "amount": "12.50"}
        assert decode_payload(encoded, definition) == valid
        for bad in (-(2**63) - 1, 2**63, True, 1.0, "1"):
            with pytest.raises(StructuralIrError) as raised:
                encode_payload({**valid, "count": bad}, definition)
            assert raised.value.code == "invalid_value"
            assert raised.value.path == "/fields/count"
            if type(bad) is int:
                assert "-9223372036854775808" in str(raised.value.expected)
            else:
                assert "signed 64-bit integer" in str(raised.value.expected)
        for bad_amount in (
            Decimal("12.500"),
            Decimal("-0.00"),
            Decimal("NaN"),
            Decimal("1E+2"),
            12.5,
        ):
            with pytest.raises(StructuralIrError) as raised:
                encode_payload({**valid, "amount": bad_amount}, definition)
            assert raised.value.code == "invalid_value"
            assert raised.value.path == "/fields/amount"
        big = Decimal("123456789012345678901234567890123456.78")
        assert _wire_fields(encode_payload({**valid, "amount": big}, definition))["amount"] == str(
            big
        )


def test_python_native_money_date_instant_duration() -> None:
    """Native types map exactly to canonical wire grammar and reject coercion."""
    definition = CodecDefinition(
        "fixture.native_time",
        "1.0.0",
        (
            CodecField(
                "money",
                _scalar_type("Money", {"currency": "USD", "minor_unit_scale": 2}),
                True,
                False,
            ),
            CodecField("day", _scalar_type("Date"), True, False),
            CodecField("occurred", _scalar_type("Instant"), True, False),
            CodecField("elapsed", _scalar_type("Duration"), True, False, "microsecond"),
        ),
    )
    valid = {
        "money": Money(1250, "USD", 2),
        "day": date(2024, 2, 29),
        "occurred": datetime(2026, 1, 1, 0, 30, tzinfo=timezone(timedelta(hours=7))),
        "elapsed": -(2**63),
    }
    encoded = encode_payload(valid, definition)
    assert encoded["fields"] == {
        "money": {"minor_units": "1250", "currency": "USD", "minor_unit_scale": "2"},
        "day": "2024-02-29",
        "occurred": "2025-12-31T17:30:00.000000Z",
        "elapsed": {"value": "-9223372036854775808", "unit": "microsecond"},
    }
    assert decode_payload(encoded, definition) == {
        **valid,
        "occurred": datetime(2025, 12, 31, 17, 30, tzinfo=UTC),
    }

    for field_name, bad, path in (
        ("money", Money(1250, "EUR", 2), "/fields/money"),
        ("money", Money(2**63, "USD", 2), "/fields/money/minor_units"),
        ("money", Money(1250, "USD", 39), "/fields/money/minor_unit_scale"),
        ("day", datetime(2024, 2, 29, tzinfo=UTC), "/fields/day"),
        ("occurred", datetime(2026, 1, 1, 0, 0), "/fields/occurred"),
        ("elapsed", timedelta(seconds=1), "/fields/elapsed"),
        ("elapsed", 2**63, "/fields/elapsed"),
    ):
        with pytest.raises(StructuralIrError) as raised:
            encode_payload({**valid, field_name: bad}, definition)
        assert raised.value.code == "invalid_value"
        assert raised.value.path == path


def test_descriptor_v2_document_integration() -> None:
    """Descriptor /2 IR drives decode/encode with exact constraints and diagnostics."""
    document = read_structural_ir(json.dumps(_DESCRIPTOR).encode("utf-8"))
    record = document.object_type("descriptor.record", "1.0.0")
    assert record is not None
    definition = codec_definition_from_structural(record, document)
    fields = {
        "amount": "12.30",
        "count": "9007199254740993",
        "money": {"minor_units": "1250", "currency": "USD", "minor_unit_scale": "2"},
        "day": "2024-02-29",
        "occurred": "2026-01-01T00:30:00+07:00",
        "elapsed": {"value": "-1", "unit": "microsecond"},
        "status": "done",
        "legacy_status": "future",
    }
    payload = {
        "wireFormat": WIRE_FORMAT,
        "identity": "descriptor.record",
        "version": "1.0.0",
        "fields": fields,
    }
    native = decode_payload(payload, definition)
    assert native["amount"] == Decimal("12.30")
    assert native["count"] == 9007199254740993
    assert native["money"] == Money(1250, "USD", 2)
    assert native["day"] == date(2024, 2, 29)
    assert native["occurred"] == datetime(2025, 12, 31, 17, 30, tzinfo=UTC)
    assert native["elapsed"] == -1
    assert native["legacy_status"] == "future"
    assert native["money"] is not None
    encoded = encode_payload(native, definition)
    assert _wire_fields(encoded)["occurred"] == "2025-12-31T17:30:00.000000Z"
    assert _wire_fields(encoded)["amount"] == "12.30"
    assert decode_payload(encoded, definition) == native

    for missing_fields, expected_native in (
        ({}, MISSING),
        ({"money": None}, None),
        (
            {"money": {"minor_units": "1250", "currency": "USD", "minor_unit_scale": "2"}},
            Money(1250, "USD", 2),
        ),
    ):
        partial = {**fields, **{key: value for key, value in missing_fields.items()}}
        if not missing_fields:
            partial.pop("money")
        decoded = decode_payload({**payload, "fields": partial}, definition)
        assert decoded["money"] == expected_native
        assert (decoded["money"] is MISSING) == (expected_native is MISSING)
        reencoded = _wire_fields(encode_payload(decoded, definition))
        assert ("money" in reencoded) == ("money" in missing_fields)
        if "money" in missing_fields:
            assert reencoded["money"] == missing_fields["money"]

    for mutated, code, path in (
        ({"amount": "12.3"}, "invalid_value", "/fields/amount"),
        ({"status": "legacy"}, "closed_enum_unknown_member", "/fields/status"),
        (
            {"money": {"minor_units": "1250", "currency": "EUR", "minor_unit_scale": "2"}},
            "invalid_value",
            "/fields/money",
        ),
        ({"elapsed": {"value": "1", "unit": "second"}}, "invalid_value", "/fields/elapsed/unit"),
        ({"surprise": True}, "unknown_field", "/fields/surprise"),
    ):
        with pytest.raises(StructuralIrError) as raised:
            decode_payload({**payload, "fields": {**fields, **mutated}}, definition)
        assert raised.value.code == code
        assert raised.value.path == path
        assert "9007199254740993" not in str(raised.value)


def test_native_refs_collections_and_canonical_ordering() -> None:
    """Native WireRef and collections preserve exact typed identity and order."""
    target = StructuralReference("ObjectType", "replenishment.warehouse", "1.0.0")
    link_def = CodecDefinition(
        "fixture.links",
        "1.0.0",
        (
            CodecField("one", CodecLinkType(target, "one", _DEFAULT_KEY_SHAPE), True, False),
            CodecField("many", CodecLinkType(target, "many", _DEFAULT_KEY_SHAPE), True, False),
            CodecField(
                "tags",
                CodecCollectionType("sequence", _scalar_type("String")),
                True,
                False,
            ),
            CodecField(
                "amounts",
                CodecCollectionType("set", _scalar_type("Decimal")),
                True,
                False,
            ),
        ),
    )
    ref_a = WireRef("ObjectType", "replenishment.warehouse", "1.0.0", {"name": "WH-01"})
    ref_b = WireRef("ObjectType", "replenishment.warehouse", "1.0.0", {"name": "WH-02"})
    record = {
        "one": ref_a,
        "many": (ref_b, ref_a),
        "tags": ("b", "a", "b"),
        "amounts": (Decimal("12.5"), Decimal("12.50")),
    }
    encoded = encode_payload(record, link_def)
    assert _wire_fields(encoded)["one"] == {
        "kind": "ObjectType",
        "identity": "replenishment.warehouse",
        "version": "1.0.0",
        "key": {"name": "WH-01"},
    }
    assert [item["key"]["name"] for item in _wire_fields(encoded)["many"]] == ["WH-01", "WH-02"]
    assert _wire_fields(encoded)["tags"] == ["b", "a", "b"]
    assert _wire_fields(encoded)["amounts"] == ["12.5", "12.50"]
    assert decode_payload(encoded, link_def) == {**record, "many": (ref_a, ref_b)}

    bad_cases = [
        (
            {
                **record,
                "one": WireRef("Interface", target.identity, target.version, {"name": "WH-01"}),
            },
            "wrong_ref_kind",
            "/fields/one/kind",
        ),
        (
            {
                **record,
                "one": WireRef(
                    target.kind, "replenishment.supplier", target.version, {"name": "WH-01"}
                ),
            },
            "wrong_ref_identity",
            "/fields/one/identity",
        ),
        (
            {**record, "one": WireRef(target.kind, target.identity, "1.1.0", {"name": "WH-01"})},
            "wrong_ref_version",
            "/fields/one/version",
        ),
        (
            {
                **record,
                "one": WireRef(target.kind, target.identity, target.version, {"code": "WH-01"}),
            },
            "invalid_key_shape",
            "/fields/one/key",
        ),
        ({**record, "many": (ref_a, ref_a)}, "duplicate_collection_item", "/fields/many/1"),
        (
            {**record, "amounts": (Decimal("12.5"), Decimal("12.5"))},
            "duplicate_collection_item",
            "/fields/amounts/1",
        ),
    ]
    for bad_record, code, path in bad_cases:
        with pytest.raises(StructuralIrError) as raised:
            encode_payload(bad_record, link_def)
        assert raised.value.code == code
        assert raised.value.path == path


def test_duplicate_json_member_and_diagnostic_privacy() -> None:
    """Duplicate JSON keys and field diagnostics never leak other field values."""
    definition = CodecDefinition(
        "fixture.private",
        "1.0.0",
        (
            CodecField("secret", _scalar_type("Int64"), True, False),
            CodecField(
                "price",
                CodecValueType(
                    (
                        CodecField(
                            "amount",
                            _scalar_type("Decimal", {"precision": 10, "scale": 2}),
                            True,
                            False,
                        ),
                    )
                ),
                True,
                False,
            ),
        ),
    )
    raw = (
        '{"wireFormat":"codology.wire.structural/1","identity":"fixture.private",'
        '"version":"1.0.0","fields":{"secret":"9007199254740993",'
        '"price":{"amount":"12.50","amount":"12.50"}}}'
    )
    with pytest.raises(StructuralIrError) as raised:
        decode_payload(raw, definition)
    assert raised.value.code == "duplicate_json_member"
    assert raised.value.path == "/fields/price/amount"

    payload = {
        "wireFormat": WIRE_FORMAT,
        "identity": "fixture.private",
        "version": "1.0.0",
        "fields": {"secret": "9007199254740993", "price": {"amount": "12.5"}},
    }
    with pytest.raises(StructuralIrError) as raised:
        decode_payload(payload, definition)
    assert raised.value.path == "/fields/price/amount"
    assert "9007199254740993" not in str(raised.value)
    assert "secret" not in str(raised.value)

    nested = {"sensitive": "SECRET-VALUE"}
    for mutated, path in (
        ({"identity": nested}, "/identity"),
        ({"wireFormat": nested}, "/wireFormat"),
        ({"version": nested}, "/version"),
    ):
        with pytest.raises(StructuralIrError) as raised:
            decode_payload({**payload, **mutated}, definition)
        assert raised.value.path == path
        assert "SECRET-VALUE" not in str(raised.value)

    link_type = CodecLinkType(_DEFAULT_LINK_TARGET, "one", _DEFAULT_KEY_SHAPE)
    link_def = CodecDefinition(
        "fixture.private", "1.0.0", (CodecField("one", link_type, True, False),)
    )
    bad_ref = {
        "kind": "ObjectType",
        "identity": nested,
        "version": "1.0.0",
        "key": {"name": "WH-01"},
    }
    with pytest.raises(StructuralIrError) as raised:
        decode_payload({**payload, "fields": {"one": bad_ref}}, link_def)
    assert raised.value.path == "/fields/one/identity"
    assert "SECRET-VALUE" not in str(raised.value)


def test_sequence_encode_rejects_unordered_sets() -> None:
    """Sequence encoding requires an ordered list or tuple, never a Python set."""
    definition = CodecDefinition(
        "fixture.ordered",
        "1.0.0",
        (CodecField("tags", CodecCollectionType("sequence", _scalar_type("String")), True, False),),
    )
    for bad in ({"b", "a"}, frozenset({"b", "a"})):
        with pytest.raises(StructuralIrError) as raised:
            encode_payload({"tags": bad}, definition)
        assert raised.value.code == "invalid_cardinality"
        assert raised.value.path == "/fields/tags"
