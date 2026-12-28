"""Diagnostic privacy probes for untrusted nested values in scalar mismatches."""

from __future__ import annotations

from typing import Any, cast

import pytest

from codology.model.structural_ir import (
    WIRE_FORMAT,
    CodecCollectionType,
    CodecDefinition,
    CodecEnumType,
    CodecField,
    CodecFieldType,
    CodecLinkType,
    CompositeKeyShape,
    Money,
    ObjectTypeDefinition,
    ScalarFieldType,
    StructuralField,
    StructuralIrError,
    StructuralKey,
    StructuralReference,
    StructuralScalarName,
    WireRef,
    codec_definition_from_structural,
    decode_payload,
    encode_payload,
)

_SECRET = "SECRET-NESTED-VALUE"
_NESTED = {"sensitive": _SECRET}


def _definition(name: str, scalar: str) -> CodecDefinition:
    return CodecDefinition(
        "fixture.privacy",
        "1.0.0",
        (CodecField(name, ScalarFieldType(cast(StructuralScalarName, scalar)), True, False),),
    )


def _payload(name: str, value: object) -> dict[str, object]:
    return {
        "wireFormat": WIRE_FORMAT,
        "identity": "fixture.privacy",
        "version": "1.0.0",
        "fields": {name: value},
    }


@pytest.mark.parametrize(
    ("scalar", "wire", "path"),
    [
        ("duration", {"value": "1", "unit": _NESTED}, "/fields/x/unit"),
        ("duration", {"value": _NESTED, "unit": "microsecond"}, "/fields/x/value"),
        (
            "money",
            {"minor_units": "1250", "currency": _NESTED, "minor_unit_scale": "2"},
            "/fields/x/currency",
        ),
        (
            "money",
            {"minor_units": _NESTED, "currency": "USD", "minor_unit_scale": "2"},
            "/fields/x/minor_units",
        ),
        ("int64", _NESTED, "/fields/x"),
        ("decimal", _NESTED, "/fields/x"),
        ("date", _NESTED, "/fields/x"),
        ("instant", _NESTED, "/fields/x"),
        ("bool", _NESTED, "/fields/x"),
        ("str", _NESTED, "/fields/x"),
    ],
)
def test_scalar_decode_diagnostics_never_embed_nested_input(
    scalar: str, wire: object, path: str
) -> None:
    """Untrusted nested objects stay out of both message and actual."""
    definition = _definition("x", scalar)
    with pytest.raises(StructuralIrError) as raised:
        decode_payload(_payload("x", wire), definition)
    error = raised.value
    assert error.code == "invalid_value"
    assert error.path == path
    assert _SECRET not in str(error)
    assert error.actual == type(_NESTED).__name__
    assert isinstance(error.actual, str)


@pytest.mark.parametrize(
    ("scalar", "native", "path"),
    [
        ("money", Money(1250, cast(Any, _NESTED), 2), "/fields/x/currency"),
        ("money", Money(cast(Any, _NESTED), "USD", 2), "/fields/x/minor_units"),
        ("int64", _NESTED, "/fields/x"),
        ("decimal", _NESTED, "/fields/x"),
        ("bool", _NESTED, "/fields/x"),
    ],
)
def test_scalar_encode_diagnostics_never_embed_nested_input(
    scalar: str, native: object, path: str
) -> None:
    """Native encode diagnostics also sanitize untrusted nested values."""
    with pytest.raises(StructuralIrError) as raised:
        encode_payload({"x": native}, _definition("x", scalar))
    error = raised.value
    assert error.code == "invalid_value"
    assert error.path == path
    assert _SECRET not in str(error)
    assert error.actual == type(_NESTED).__name__


@pytest.mark.parametrize(
    ("definition", "wire", "forbidden", "code", "path"),
    [
        (
            CodecDefinition(
                "fixture.privacy",
                "1.0.0",
                (CodecField("x", CodecEnumType(False, ("ready", "done")), True, False),),
            ),
            "SECRET",
            "SECRET",
            "closed_enum_unknown_member",
            "/fields/x",
        ),
        (
            _definition("x", "duration"),
            {"value": "1", "unit": "SECRET"},
            "SECRET",
            "invalid_value",
            "/fields/x/unit",
        ),
        (
            _definition("x", "int64"),
            "9223372036854775808",
            "9223372036854775808",
            "invalid_value",
            "/fields/x",
        ),
        (_definition("x", "decimal"), "1e5", "1e5", "invalid_value", "/fields/x"),
        (
            _definition("x", "money"),
            {"minor_units": "1", "currency": "usd", "minor_unit_scale": "2"},
            "usd",
            "invalid_value",
            "/fields/x/currency",
        ),
    ],
)
def test_diagnostic_messages_never_embed_short_input_values(
    definition: CodecDefinition, wire: object, forbidden: str, code: str, path: str
) -> None:
    """Short unvalidated scalar strings never appear in message or actual."""
    with pytest.raises(StructuralIrError) as raised:
        decode_payload(_payload("x", wire), definition)
    error = raised.value
    assert error.code == code
    assert error.path == path
    assert forbidden not in str(error)
    assert error.actual == "str"
    assert isinstance(error.expected, str) and error.expected


@pytest.mark.parametrize(
    ("definition", "record", "expected_actual"),
    [
        (
            CodecDefinition(
                "fixture.privacy",
                "1.0.0",
                (CodecField("x", CodecCollectionType("set", ScalarFieldType("str")), True, False),),
            ),
            {"x": ("a", "a")},
            "str",
        ),
        (
            CodecDefinition(
                "fixture.privacy",
                "1.0.0",
                (
                    CodecField(
                        "x",
                        CodecLinkType(
                            StructuralReference("ObjectType", "replenishment.warehouse", "1.0.0"),
                            "many",
                            CompositeKeyShape((("name", "str"),)),
                        ),
                        True,
                        False,
                    ),
                ),
            ),
            {
                "x": (
                    WireRef("ObjectType", "replenishment.warehouse", "1.0.0", {"name": "WH-01"}),
                    WireRef("ObjectType", "replenishment.warehouse", "1.0.0", {"name": "WH-01"}),
                )
            },
            "WireRef",
        ),
    ],
)
def test_duplicate_write_diagnostics_report_duplicate_value_type(
    definition: CodecDefinition, record: dict[str, object], expected_actual: str
) -> None:
    """Duplicate collection/Link writes report the rejected item's type, not the index."""
    with pytest.raises(StructuralIrError) as raised:
        encode_payload(record, definition)
    error = raised.value
    assert error.code == "duplicate_collection_item"
    assert error.path == "/fields/x/1"
    assert error.actual == expected_actual


@pytest.mark.parametrize(
    ("field_type", "wire", "expected_actual"),
    [
        (
            CodecCollectionType("set", ScalarFieldType("str")),
            ["a", "a"],
            "str",
        ),
        (
            CodecLinkType(
                StructuralReference("ObjectType", "replenishment.warehouse", "1.0.0"),
                "many",
                CompositeKeyShape((("name", "str"),)),
            ),
            [
                {
                    "kind": "ObjectType",
                    "identity": "replenishment.warehouse",
                    "version": "1.0.0",
                    "key": {"name": "WH-01"},
                },
                {
                    "kind": "ObjectType",
                    "identity": "replenishment.warehouse",
                    "version": "1.0.0",
                    "key": {"name": "WH-01"},
                },
            ],
            "dict",
        ),
    ],
)
def test_duplicate_read_diagnostics_report_duplicate_value_type(
    field_type: CodecFieldType, wire: object, expected_actual: str
) -> None:
    """Duplicate set/Link reads report the offending element's type, not the index."""
    definition = CodecDefinition(
        "fixture.privacy", "1.0.0", (CodecField("x", field_type, True, False),)
    )
    with pytest.raises(StructuralIrError) as raised:
        decode_payload(_payload("x", wire), definition)
    error = raised.value
    assert error.code == "duplicate_collection_item"
    assert error.path == "/fields/x/1"
    assert error.actual == expected_actual
    assert "WH-01" not in str(error)


def test_descriptor_projection_diagnostic_is_type_only() -> None:
    """Unsupported descriptor names never appear verbatim in diagnostics."""
    definition = ObjectTypeDefinition(
        "fixture.privacy",
        "1.0.0",
        StructuralKey("fixture.privacy", "1.0.0"),
        (StructuralField("x", ScalarFieldType(cast(StructuralScalarName, "SECRET")), True, False),),
        (),
        (),
    )
    with pytest.raises(StructuralIrError) as raised:
        codec_definition_from_structural(definition)
    error = raised.value
    assert error.code == "unsupported_descriptor"
    assert error.path == "/fields/x"
    assert "SECRET" not in str(error)
    assert error.actual == "str"
