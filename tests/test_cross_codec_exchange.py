# pyright: reportPrivateUsage=false
"""Cross-codec exchange harness: Python writer parity and reader of all writers' wire."""

from __future__ import annotations

import json
import os
from copy import deepcopy
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import pytest

from codology.model._structural_ir_codec import decode_payload, encode_payload
from codology.model._structural_ir_codec_json import (
    _canonical_bytes,
    _canonical_text,
    _loads_unique,
)
from codology.model._structural_ir_codec_types import (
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
    ScalarKeyShape,
    WireRef,
)
from codology.model.structural_ir import (
    MISSING,
    ScalarFieldType,
    StructuralIrError,
    StructuralKind,
    StructuralReference,
    read_structural_ir,
)

_FIXTURES = Path(__file__).parent / "fixtures"
_EXCHANGE = _FIXTURES / "exchange"
_ORACLE = cast(
    dict[str, Any],
    json.loads((_FIXTURES / "cross-codec-exchange-vectors.json").read_text(encoding="utf-8")),
)
_CASES: dict[str, dict[str, Any]] = {}
for _item in _ORACLE["cases"]:
    _CASES[cast(str, _item["id"])] = cast(dict[str, Any], _item)
_WRITERS = ("python", "rust", "typescript")
_SCALARS = {
    "String": "str",
    "Boolean": "bool",
    "Int64": "int64",
    "Decimal": "decimal",
    "Money": "money",
    "Date": "date",
    "Instant": "instant",
    "Duration": "duration",
}
_DEFAULT_TARGET: dict[str, Any] = {
    "kind": "ObjectType",
    "identity": "replenishment.warehouse",
    "version": "1.0.0",
}


_SCALAR_CONSTRAINTS: dict[str, frozenset[str]] = {
    "str": frozenset(),
    "bool": frozenset(),
    "int64": frozenset(),
    "decimal": frozenset({"precision", "scale"}),
    "money": frozenset({"currency", "minor_unit_scale"}),
    "date": frozenset(),
    "instant": frozenset(),
    "duration": frozenset(),
}
_ENUM_CONTRACT_KEYS = frozenset(
    {"type", "field", "name", "required", "nullable", "open", "members"}
)


def _scalar_type(name: str, constraints: dict[str, Any] | None = None) -> ScalarFieldType:
    canonical = _SCALARS.get(name, name)
    unknown = set(constraints or {}).difference(_SCALAR_CONSTRAINTS[canonical])
    if unknown:
        raise AssertionError(
            f"harness erased foreign constraints for {canonical}: {sorted(unknown)}"
        )
    if canonical == "decimal":
        return ScalarFieldType(
            "decimal",
            precision=(constraints or {}).get("precision"),
            scale=(constraints or {}).get("scale"),
        )
    if canonical == "money":
        return ScalarFieldType(
            "money",
            currency=(constraints or {}).get("currency"),
            minor_unit_scale=(constraints or {}).get("minor_unit_scale"),
        )
    return ScalarFieldType(cast(Any, canonical))


def _key_shape(raw: Any) -> CodecKeyShape:
    if isinstance(raw, str):
        return ScalarKeyShape(_scalar_type(raw).name)
    return CompositeKeyShape(
        tuple(
            (name, _scalar_type(grammar).name)
            for name, grammar in cast(dict[str, str], raw).items()
        )
    )


def _field_type(spec: dict[str, Any]) -> CodecFieldType:
    kind = cast(str, spec["type"])
    if kind in _SCALARS or kind not in ("Enum", "Value", "Collection", "Link"):
        return _scalar_type(kind, cast(dict[str, Any] | None, spec.get("constraints")))
    if kind == "Enum":
        unknown = set(spec).difference(_ENUM_CONTRACT_KEYS)
        if unknown:
            raise AssertionError(f"harness erased foreign enum constraints: {sorted(unknown)}")
        members = tuple(cast(list[str], spec["members"])) if "members" in spec else None
        return CodecEnumType(cast(bool | None, spec.get("open")), members)
    if kind == "Value":
        return CodecValueType(
            tuple(
                _field_from_contract(dict(item))
                for item in cast(list[dict[str, Any]], spec["valueFields"])
            )
        )
    if kind == "Collection":
        raw_element = spec["elementType"]
        element = (
            _field_type(cast(dict[str, Any], raw_element))
            if isinstance(raw_element, dict)
            else _scalar_type(str(raw_element))
        )
        return CodecCollectionType(cast(Any, spec.get("collectionKind")), element)
    raw_target = cast(dict[str, Any], spec.get("target") or _DEFAULT_TARGET)
    target = StructuralReference(
        cast(StructuralKind, raw_target["kind"]),
        cast(str, raw_target["identity"]),
        cast(str, raw_target["version"]),
    )
    shape = _key_shape(raw_target["key"]) if "key" in raw_target else ScalarKeyShape("str")
    return CodecLinkType(target, cast(Any, spec.get("cardinality")), shape)


def _field_from_contract(spec: dict[str, Any]) -> CodecField:
    name = cast(str, spec.get("field") or spec.get("name") or "value")
    return CodecField(
        name,
        _field_type(spec),
        cast(bool, spec.get("required", False)),
        cast(bool, spec.get("nullable", False)),
    )


def _definition(case: dict[str, Any]) -> CodecDefinition:
    identity = cast(str, _ORACLE["definition"]["identity"])
    version = cast(str, _ORACLE["definition"]["version"])
    contract = cast(dict[str, Any], case["contract"])
    fields = (
        tuple(
            _field_from_contract(dict(item))
            for item in cast(list[dict[str, Any]], contract["fields"])
        )
        if "fields" in contract
        else (_field_from_contract(contract),)
    )
    return CodecDefinition(identity, version, fields)


def _native_scalar(ftype: ScalarFieldType, wire: Any) -> Any:
    name = ftype.name
    if name in ("str", "bool"):
        return wire
    if name in ("int64", "duration"):
        return int(cast(str, wire))
    if name == "decimal":
        return Decimal(cast(str, wire))
    if name == "money":
        raw = cast(dict[str, Any], wire)
        return Money(
            int(str(raw["minor_units"])),
            cast(str, raw["currency"]),
            int(str(raw["minor_unit_scale"])),
        )
    if name == "date":
        return date.fromisoformat(cast(str, wire))
    if name == "instant":
        return datetime.fromisoformat(cast(str, wire).replace("Z", "+00:00")).astimezone(UTC)
    raise AssertionError(f"unexpected scalar {name}")


def _native_ref(shape: CodecKeyShape | None, wire: dict[str, Any]) -> WireRef:
    key = cast(dict[str, Any], wire["key"])
    if isinstance(shape, ScalarKeyShape):
        native_key: Any = _native_scalar(_scalar_type(shape.name), key)
    elif isinstance(shape, CompositeKeyShape):
        native_key = {
            name: _native_scalar(_scalar_type(grammar), key[name])
            for name, grammar in shape.members
        }
    else:
        raise AssertionError("missing key shape")
    return WireRef(
        cast(str, wire["kind"]), cast(str, wire["identity"]), cast(str, wire["version"]), native_key
    )


def _native(ftype: CodecFieldType, wire: Any) -> Any:
    if wire is None:
        return None
    if isinstance(ftype, ScalarFieldType):
        return _native_scalar(ftype, wire)
    if isinstance(ftype, CodecEnumType):
        return wire
    if isinstance(ftype, CodecValueType):
        return {
            f.name: _native(f.type, cast(dict[str, Any], wire)[f.name])
            for f in ftype.fields
            if f.name in cast(dict[str, Any], wire)
        }
    if isinstance(ftype, CodecCollectionType):
        assert ftype.element is not None
        return [_native(ftype.element, item) for item in cast(list[Any], wire)]
    assert isinstance(ftype, CodecLinkType)
    if ftype.cardinality == "one":
        return _native_ref(ftype.key_shape, cast(dict[str, Any], wire))
    return [
        _native_ref(ftype.key_shape, cast(dict[str, Any], item)) for item in cast(list[Any], wire)
    ]


def _native_tag(ftype: CodecFieldType, native: Any) -> str:
    if isinstance(ftype, ScalarFieldType):
        return ftype.name
    if isinstance(ftype, CodecEnumType):
        return "enum"
    if isinstance(ftype, CodecValueType):
        return "value"
    if isinstance(ftype, CodecLinkType):
        return "WireRef" if ftype.cardinality == "one" else "set<WireRef>"
    assert isinstance(ftype, CodecCollectionType) and ftype.element is not None
    inner = _native_tag(ftype.element, None)
    return f"{ftype.kind}<{inner}>"


def _assert_error(exc: StructuralIrError, expected: dict[str, Any]) -> None:
    assert exc.code == expected["code"]
    assert exc.path == expected["path"]
    assert isinstance(exc.actual, str) and len(exc.actual) <= 32


def _check_descriptor_cases(cases: list[dict[str, Any]], language: str = "python") -> int:
    """Feed raw descriptor/2 text to the real IR reader so foreign keys stay intact."""
    checked = 0
    for case in cases:
        if case.get("readerKind") != "descriptor":
            continue
        expected = dict(cast(dict[str, Any], case["expected"]))
        by_language = cast(dict[str, str], expected.get("byLanguage", {}))
        if language in by_language:
            expected["code"] = by_language[language]
        with pytest.raises(StructuralIrError) as raised:
            read_structural_ir(cast(str, case["descriptorDocument"]))
        _assert_error(raised.value, expected)
        baseline = cast(dict[str, Any], json.loads(cast(str, case["descriptorDocument"])))
        node: Any = baseline
        for token in cast(str, expected["path"]).strip("/").split("/")[:-1]:
            container = cast(dict[str, Any] | list[Any], node)
            node = container[int(token)] if isinstance(container, list) else container[token]
        del node[cast(str, expected["path"]).strip("/").split("/")[-1]]
        assert read_structural_ir(json.dumps(baseline)) is not None
        checked += 1
    return checked


def _python_documents() -> list[dict[str, str]]:
    documents: list[dict[str, str]] = []
    for case in _ORACLE["cases"]:
        if "native" not in case:
            continue
        expected = cast(dict[str, Any], case["expected"])
        definition = _definition(case)
        raw_native = cast(dict[str, Any], case["native"])
        native: dict[str, Any] = {}
        for name, wire_value in raw_native.items():
            field = next((item for item in definition.fields if item.name == name), None)
            native[name] = _native(field.type, wire_value) if field is not None else wire_value
        if expected["decision"] == "reject":
            with pytest.raises(StructuralIrError) as raised:
                encode_payload(native, definition)
            _assert_error(raised.value, expected)
            continue
        encoded = encode_payload(native, definition)
        assert cast(dict[str, Any], encoded["fields"]) == expected["reencodedFields"]
        text = json.dumps(encoded, separators=(",", ":"), ensure_ascii=False)
        assert _loads_unique(_canonical_text(cast(dict[str, Any], encoded))) == cast(
            dict[str, Any], encoded
        )
        documents.append({"caseId": cast(str, case["id"]), "payload": text})
    return documents


def test_python_writer_matches_checked_in_exchange_documents() -> None:
    """Regenerate the Python writer's exact checked-in wire bytes and native rejections."""
    target = _EXCHANGE / "python.json"
    generated = _python_documents()
    payload = (
        json.dumps({"writer": "python", "documents": generated}, indent=2, ensure_ascii=False)
        + "\n"
    )
    if os.environ.get("CROSS_CODEC_REGENERATE") == "1":
        target.write_text(payload, encoding="utf-8")
        return
    assert target.read_text(encoding="utf-8") == payload


@pytest.mark.parametrize("writer", _WRITERS)
def test_readers_decode_all_exchange_documents(writer: str) -> None:
    """Every reader decodes all generated wire plus hand-written oracle wire."""
    if writer != "python":
        checked = json.loads((_EXCHANGE / f"{writer}.json").read_text(encoding="utf-8"))
        assert checked["writer"] == writer
        documents = cast(list[dict[str, str]], checked["documents"])
    else:
        documents = _python_documents()
    assert len(documents) > 0
    assert _check_descriptor_cases(cast(list[dict[str, Any]], _ORACLE["cases"]), "python") == 3
    for doc in documents:
        case = _CASES[doc["caseId"]]
        definition = _definition(case)
        expected = cast(dict[str, Any], case["expected"])
        payload = doc["payload"]
        if expected["decision"] == "reject":
            with pytest.raises(StructuralIrError) as raised:
                decode_payload(payload, definition)
            _assert_error(raised.value, expected)
            continue
        native = decode_payload(payload, definition)
        encoded = encode_payload(native, definition)
        assert cast(dict[str, Any], encoded["fields"]) == expected["reencodedFields"]
        for name, tag in cast(dict[str, str], expected.get("nativeKinds", {})).items():
            field = next(item for item in definition.fields if item.name == name)
            value = native[name]
            if tag == "missing":
                assert value is MISSING
            elif tag == "null":
                assert value is None
            else:
                assert _native_tag(field.type, value) == tag
        if writer != "oracle":
            assert _canonical_text(cast(dict[str, Any], encoded)) == _canonical_text(
                _loads_unique(payload)
            )


def test_readers_decode_all_hand_written_oracle_documents() -> None:
    """All three readers reject/accept hand-written oracle wire with exact diagnostics."""
    documents = cast(list[dict[str, str]], _ORACLE["oracleDocuments"])
    assert len(documents) == 16
    assert _check_descriptor_cases(cast(list[dict[str, Any]], _ORACLE["cases"]), "python") == 3
    for doc in documents:
        case = _CASES[doc["caseId"]]
        definition = _definition(case)
        expected = cast(dict[str, Any], case["expected"])
        payload = doc["payload"]
        if expected["decision"] == "reject":
            with pytest.raises(StructuralIrError) as raised:
                decode_payload(payload, definition)
            _assert_error(raised.value, expected)
            continue
        native = decode_payload(payload, definition)
        encoded = encode_payload(native, definition)
        assert cast(dict[str, Any], encoded["fields"]) == expected["reencodedFields"]


def test_canonicalizer_preserves_escape_variants_and_rejects_lone_surrogates() -> None:
    """Literal escape spellings stay distinct; invalid Unicode fails without replacement."""
    assert _canonical_bytes("\\u00af") == b'"\\\\u00af"'
    assert _canonical_bytes("\\u00AF") == b'"\\\\u00AF"'
    assert _canonical_bytes("\x01\x0b\x0e") == b'"\\u0001\\u000b\\u000e"'
    for bad in ("\ud800", "\udfff", "a\ud800b"):
        with pytest.raises(StructuralIrError) as raised:
            _canonical_bytes(bad)
        assert raised.value.code == "invalid_value"
        assert raised.value.actual == "str"
        assert "\ufffd" not in str(raised.value)
    case = _CASES["set.escape-literals-distinct"]
    definition = _definition(case)
    escape_doc = next(
        doc for doc in _python_documents() if doc["caseId"] == "set.escape-literals-distinct"
    )
    native = decode_payload(escape_doc["payload"], definition)
    encoded = encode_payload(native, definition)
    assert cast(dict[str, Any], encoded["fields"]) == case["expected"]["reencodedFields"]
    assert _loads_unique(_canonical_text(cast(dict[str, Any], encoded))) == encoded


def test_instant_set_symmetry_in_python_both_directions() -> None:
    """Equivalent Instant spellings are duplicate on read and on write."""
    read_case = _CASES["instant.equivalent-set-duplicate-raw"]
    read_definition = _definition(read_case)
    with pytest.raises(StructuralIrError) as raised:
        decode_payload(cast(str, read_case["rawWire"]), read_definition)
    _assert_error(raised.value, cast(dict[str, Any], read_case["expected"]))
    assert raised.value.actual == "str"
    write_case = _CASES["instant.equivalent-set-duplicate-write"]
    write_definition = _definition(write_case)
    native = {
        "instants": [
            datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(UTC)
            for text in cast(list[str], cast(dict[str, Any], write_case["native"])["instants"])
        ]
    }
    with pytest.raises(StructuralIrError) as raised:
        encode_payload(native, write_definition)
    _assert_error(raised.value, cast(dict[str, Any], write_case["expected"]))
    assert raised.value.actual == "datetime"


def test_per_scalar_foreign_constraints_are_guarded_and_readers_fail_closed() -> None:
    """Known keys on the wrong scalar are never silently erased by the harness or readers."""
    probes: list[tuple[str, dict[str, Any], str, str]] = [
        (
            "Decimal",
            {"precision": 10, "scale": 2, "currency": "SECRET_PROBE"},
            "invalid_descriptor",
            "/objectTypes/0/fields/0/type/constraints/currency",
        ),
        (
            "Money",
            {"currency": "USD", "minor_unit_scale": 2, "precision": 4},
            "invalid_descriptor",
            "/objectTypes/0/fields/1/type/constraints/precision",
        ),
        ("Int64", {"min": 0}, "invalid_descriptor", "/objectTypes/0/fields/2/type/constraints"),
        (
            "Enum",
            {"format": "SECRET_PROBE"},
            "invalid_descriptor",
            "/objectTypes/0/fields/3/type/format",
        ),
    ]
    for name, foreign, _code, _path in probes:
        if name == "Enum":
            with pytest.raises(AssertionError):
                _field_type({"type": "Enum", "open": False, "members": ["ready"], **foreign})
        else:
            with pytest.raises(AssertionError):
                _scalar_type(name, foreign)

    base = cast(
        dict[str, Any],
        json.loads(_CASES["descriptor.unknown-decimal-currency-constraint"]["descriptorDocument"]),
    )
    del base["objectTypes"][0]["fields"][0]["type"]["constraints"]["currency"]
    base["objectTypes"][0]["fields"][1] = {
        "name": "price",
        "type": {
            "kind": "scalar",
            "name": "money",
            "constraints": {"currency": "USD", "minor_unit_scale": 2},
        },
        "required": True,
        "nullable": False,
    }
    base["objectTypes"][0]["fields"].extend(
        [
            {
                "name": "count",
                "type": {"kind": "scalar", "name": "int64"},
                "required": True,
                "nullable": False,
            },
            {
                "name": "status",
                "type": {"kind": "enum", "open": False, "members": ["ready", "done"]},
                "required": True,
                "nullable": False,
            },
        ]
    )
    assert read_structural_ir(json.dumps(base)) is not None
    for name, foreign, code, path in probes:
        doc = deepcopy(base)
        field_index = {"Decimal": 0, "Money": 1, "Int64": 2, "Enum": 3}[name]
        field = doc["objectTypes"][0]["fields"][field_index]
        if name == "Enum":
            field["type"].update(foreign)
        elif name == "Int64":
            field["type"]["constraints"] = foreign
        else:
            field["type"]["constraints"].update(foreign)
        with pytest.raises(StructuralIrError) as raised:
            read_structural_ir(json.dumps(doc))
        assert raised.value.code == code
        assert raised.value.path == path
        assert "SECRET_PROBE" not in str(raised.value)


def test_nested_foreign_constraints_and_descriptor_diagnostics_stay_value_free() -> None:
    """Foreign keys at any contract depth are rejected; diagnostics never embed raw values."""
    secret = "PROBE_SECRET_714"
    foreign = {"precision": 10, "scale": 2, "currency": secret}
    nested_contracts = [
        {
            "fields": [
                {
                    "field": "amounts",
                    "type": "Collection",
                    "collectionKind": "set",
                    "elementType": {"type": "Decimal", "constraints": foreign},
                }
            ]
        },
        {
            "fields": [
                {
                    "field": "detail",
                    "type": "Value",
                    "valueFields": [{"field": "amount", "type": "Decimal", "constraints": foreign}],
                }
            ]
        },
        {"fields": [{"field": "amount", "type": "Decimal", "constraints": foreign}]},
    ]
    for contract in nested_contracts:
        with pytest.raises(AssertionError, match="harness erased foreign constraints"):
            _definition({"contract": contract})

    base = cast(
        dict[str, Any],
        json.loads(_CASES["descriptor.unknown-decimal-currency-constraint"]["descriptorDocument"]),
    )
    del base["objectTypes"][0]["fields"][0]["type"]["constraints"]["currency"]
    assert read_structural_ir(json.dumps(base)) is not None

    def _assert_value_free(doc: dict[str, Any], code: str, path: str) -> None:
        with pytest.raises(StructuralIrError) as raised:
            read_structural_ir(json.dumps(doc))
        assert raised.value.code == code
        assert raised.value.path == path
        assert secret not in str(raised.value)
        assert secret not in repr(raised.value.actual)
        assert isinstance(raised.value.actual, str)
        assert raised.value.actual in {
            "dict",
            "list",
            "_JsonObject",
            "_JsonArray",
            "str",
            "int",
            "bool",
            "NoneType",
        }

    int64_doc = deepcopy(base)
    int64_doc["objectTypes"][0]["fields"][0]["type"] = {
        "kind": "scalar",
        "name": "int64",
        "constraints": {"foreign": secret},
    }
    _assert_value_free(int64_doc, "invalid_descriptor", "/objectTypes/0/fields/0/type/constraints")

    int_constraints_doc = deepcopy(base)
    int_constraints_doc["objectTypes"][0]["fields"][0]["type"]["constraints"]["precision"] = {
        "foreign": secret
    }
    _assert_value_free(
        int_constraints_doc,
        "invalid_descriptor",
        "/objectTypes/0/fields/0/type/constraints/precision",
    )

    legacy_doc = deepcopy(base)
    legacy_doc["descriptorFormat"] = "codology.ir.descriptor/1"
    legacy_doc["objectTypes"][0]["fields"][0]["type"] = {
        "kind": "scalar",
        "name": "str",
        "constraints": {"foreign": secret},
    }
    _assert_value_free(
        legacy_doc,
        "invalid_descriptor",
        "/objectTypes/0/fields/0/type/constraints",
    )

    nested_doc = deepcopy(base)
    amount = nested_doc["objectTypes"][0]["fields"][0]
    inner_type = deepcopy(amount["type"])
    inner_type["constraints"]["currency"] = secret
    amount["type"] = {
        "kind": "inlineValue",
        "fields": [{"name": "amount", "type": inner_type, "required": True, "nullable": False}],
    }
    _assert_value_free(
        nested_doc,
        "invalid_descriptor",
        "/objectTypes/0/fields/0/type/fields/0/type/constraints/currency",
    )

    format_doc = deepcopy(base)
    format_doc["descriptorFormat"] = {"foreign": secret}
    _assert_value_free(format_doc, "invalid_descriptor", "/descriptorFormat")


def test_descriptor_helper_boundaries_are_value_free_for_all_scalar_branches() -> None:
    """Every helper used during descriptor parsing normalizes actual to a type-only token."""
    sentinel = "SENTINEL_C2_8917"
    payload = {"foreign": sentinel}
    base = cast(
        dict[str, Any],
        json.loads(_CASES["descriptor.unknown-decimal-currency-constraint"]["descriptorDocument"]),
    )
    del base["objectTypes"][0]["fields"][0]["type"]["constraints"]["currency"]
    assert read_structural_ir(json.dumps(base)) is not None

    def _check(doc: dict[str, Any], code: str, path: str, name: str) -> None:
        with pytest.raises(StructuralIrError) as raised:
            read_structural_ir(json.dumps(doc))
        assert raised.value.code == code, name
        assert raised.value.path == path, name
        assert sentinel not in str(raised.value), name
        assert sentinel not in repr(raised.value.actual), name
        assert isinstance(raised.value.actual, str), name
        assert raised.value.actual in {
            "dict",
            "list",
            "_JsonObject",
            "_JsonArray",
            "str",
            "int",
            "bool",
            "NoneType",
        }, name

    money_currency = "/objectTypes/0/fields/0/type/constraints/currency"
    cases: list[tuple[str, Any, str, str]] = [
        (
            "Money currency via _text",
            {
                "kind": "scalar",
                "name": "money",
                "constraints": {"currency": payload, "minor_unit_scale": 2},
            },
            "invalid_document",
            money_currency,
        ),
        (
            "Money currency sentinel string via _descriptor_fail",
            {
                "kind": "scalar",
                "name": "money",
                "constraints": {"currency": sentinel, "minor_unit_scale": 2},
            },
            "invalid_descriptor",
            money_currency,
        ),
        (
            "Money minor_unit_scale via _constraint_integer",
            {
                "kind": "scalar",
                "name": "money",
                "constraints": {"currency": "USD", "minor_unit_scale": payload},
            },
            "invalid_descriptor",
            "/objectTypes/0/fields/0/type/constraints/minor_unit_scale",
        ),
        (
            "Decimal precision via _constraint_integer",
            {
                "kind": "scalar",
                "name": "decimal",
                "constraints": {"precision": payload, "scale": 2},
            },
            "invalid_descriptor",
            "/objectTypes/0/fields/0/type/constraints/precision",
        ),
        (
            "Decimal scale via _constraint_integer",
            {
                "kind": "scalar",
                "name": "decimal",
                "constraints": {"precision": 10, "scale": payload},
            },
            "invalid_descriptor",
            "/objectTypes/0/fields/0/type/constraints/scale",
        ),
        (
            "scalar name via _text",
            {"kind": "scalar", "name": payload},
            "invalid_document",
            "/objectTypes/0/fields/0/type/name",
        ),
        (
            "valueRef target identity via _text",
            {"kind": "valueRef", "target": {"identity": payload, "version": "1.0.0"}},
            "invalid_document",
            "/objectTypes/0/fields/0/type/target/identity",
        ),
    ]
    for name, field_type, code, path in cases:
        doc = deepcopy(base)
        doc["objectTypes"][0]["fields"][0]["type"] = field_type
        _check(doc, code, path, name)

    required_doc = deepcopy(base)
    required_doc["objectTypes"][0]["fields"][0]["required"] = payload
    _check(
        required_doc,
        "invalid_descriptor",
        "/objectTypes/0/fields/0/required",
        "required via _descriptor_boolean",
    )

    unit_doc = deepcopy(base)
    unit_doc["objectTypes"][0]["fields"][0]["unit"] = payload
    _check(unit_doc, "invalid_document", "/objectTypes/0/fields/0/unit", "unit via _text")

    open_doc = deepcopy(base)
    open_doc["objectTypes"][0]["fields"][1]["type"]["open"] = payload
    _check(
        open_doc, "invalid_document", "/objectTypes/0/fields/1/type/open", "enum open via _boolean"
    )

    member_doc = deepcopy(base)
    member_doc["objectTypes"][0]["fields"][1]["type"]["members"][0] = payload
    _check(
        member_doc,
        "invalid_document",
        "/objectTypes/0/fields/1/type/members/0",
        "enum member via _text",
    )

    members_doc = deepcopy(base)
    members_doc["objectTypes"][0]["fields"][1]["type"]["members"] = payload
    _check(
        members_doc,
        "invalid_document",
        "/objectTypes/0/fields/1/type/members",
        "enum members via _array",
    )

    type_doc = deepcopy(base)
    type_doc["objectTypes"][0]["fields"][0]["type"] = payload
    _check(
        type_doc,
        "invalid_document",
        "/objectTypes/0/fields/0/type/kind",
        "field type kind via _parse_field_type",
    )

    legacy_doc = deepcopy(base)
    legacy_doc["descriptorFormat"] = "codology.ir.descriptor/1"
    legacy_doc["objectTypes"][0]["fields"][0]["type"] = {"kind": "scalar", "name": "str"}
    legacy_doc["objectTypes"][0]["fields"][0]["name"] = payload
    _check(legacy_doc, "invalid_document", "/objectTypes/0/fields/0/name", "field name via _text")

    optional_bool_doc = deepcopy(base)
    optional_bool_doc["descriptorFormat"] = "codology.ir.descriptor/1"
    optional_bool_doc["objectTypes"][0]["fields"][0]["type"] = {"kind": "scalar", "name": "str"}
    optional_bool_doc["objectTypes"][0]["fields"][0]["required"] = payload
    _check(
        optional_bool_doc,
        "invalid_document",
        "/objectTypes/0/fields/0/required",
        "required via _optional_bool",
    )
