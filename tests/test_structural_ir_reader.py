from __future__ import annotations

import json
from pathlib import Path
from typing import cast

import pytest

from codology.model.structural_ir import (
    DESCRIPTOR_FORMAT_V2,
    EnumFieldType,
    InlineValueType,
    ScalarFieldType,
    StructuralField,
    StructuralIrError,
    StructuralKey,
    ValueReferenceType,
    read_structural_ir,
    validate_scalar_payload,
)

_FIXTURE = Path(__file__).parent / "fixtures" / "structural-ir-v2-reader.json"
_DESCRIPTOR_FIXTURE = Path(__file__).parent / "fixtures" / "structural-ir-v2-descriptor.json"


def _raw_document() -> dict[str, object]:
    decoded = json.loads(_FIXTURE.read_text(encoding="utf-8"))
    assert isinstance(decoded, dict)
    return cast(dict[str, object], decoded)


def _mapping(value: object) -> dict[str, object]:
    assert isinstance(value, dict)
    return cast(dict[str, object], value)


def _array(value: object) -> list[object]:
    assert isinstance(value, list)
    return cast(list[object], value)


def _payload(document: dict[str, object]) -> str:
    return json.dumps(document, ensure_ascii=False)


def test_hand_authored_document_exposes_all_typed_structural_metadata() -> None:
    document = read_structural_ir(_FIXTURE.read_bytes())

    catalog = document.module("inventory.catalog", "1.0.0")
    assert catalog is not None
    assert {item.identity for item in catalog.exports} == {
        "inventory.product",
        "inventory.supplier",
        "inventory.money",
        "inventory.money_alt",
        "inventory.tree_node",
    }

    product = document.object_type("inventory.product", "1.0.0")
    assert product is not None
    assert product.key_type == "SKU"
    assert product.owner == StructuralKey("inventory.catalog", "1.0.0")
    fields = {item.name: item for item in product.fields}
    assert fields["credit_limit"].type == ValueReferenceType(
        StructuralKey("inventory.money", "1.0.0")
    )
    receipt_type = fields["receipt_label"].type
    assert isinstance(receipt_type, InlineValueType)
    assert receipt_type.fields == (StructuralField("code", ScalarFieldType("str"), True, False),)
    shipping_type = fields["shipping_label"].type
    assert isinstance(shipping_type, InlineValueType)
    assert shipping_type.fields == (StructuralField("code", ScalarFieldType("str"), False, True),)
    assert receipt_type != shipping_type
    assert fields["receipt_label"].required is False
    assert fields["receipt_label"].nullable is True
    assert fields["tree"].type == ValueReferenceType(StructuralKey("inventory.tree_node", "1.0.0"))

    links = {item.name: item for item in product.links}
    assert (links["warehouse"].target.identity, links["warehouse"].target.version) == (
        "inventory.warehouse",
        "1.0.0",
    )
    assert links["warehouse"].cardinality == "one"
    assert links["warehouse"].required is True
    assert links["warehouse"].navigable is True
    assert links["warehouse"].visibility == "exported"
    assert links["audit"].visibility == "internal"
    assert links["audit"].cardinality == "many"
    assert links["audit"].navigable is False

    supplier = document.object_type("inventory.supplier", "1.0.0")
    assert supplier is not None
    assert supplier.fields[0].name == "name"
    assert supplier.fields[0].required is True
    assert supplier.fields[0].nullable is False
    assert supplier.implements == (StructuralKey("inventory.supply_head", "1.0.0"),)

    warehouse = document.object_type("inventory.warehouse", "1.0.0")
    assert warehouse is not None
    assert warehouse.key_type == "WH"
    assert warehouse.owner == StructuralKey("inventory.supply", "1.0.0")
    assert warehouse.implements == supplier.implements
    assert warehouse.fields[0].name == supplier.fields[0].name
    assert warehouse.key != supplier.key
    assert warehouse.owner != supplier.owner

    lookalike = document.object_type("inventory.lookalike", "1.0.0")
    assert lookalike is not None
    assert lookalike.fields[0].name == supplier.fields[0].name
    assert lookalike.fields[0].type == supplier.fields[0].type
    assert lookalike.implements == ()
    private_note = document.object_type("inventory.private_note", "1.0.0")
    assert private_note is not None
    assert private_note.fields[0].required is None
    assert private_note.fields[0].nullable is None

    money = document.value("inventory.money", "1.0.0")
    assert money is not None
    amount = next(item for item in money.fields if item.name == "amount")
    assert amount.type == ScalarFieldType("int")
    assert amount.unit == "cents"
    assert document.value("inventory.money_alt", "1.0.0") is not None
    tree = document.value("inventory.tree_node", "1.0.0")
    assert tree is not None
    next_field = next(item for item in tree.fields if item.name == "next")
    assert next_field.type == ValueReferenceType(tree.key)

    interface = document.interface("inventory.supply_head", "1.0.0")
    assert interface is not None
    assert interface.fields[0].name == "name"
    composition = document.composition("inventory.supply_heads", "1.0.0")
    assert composition is not None
    assert composition.contract == interface.key
    assert composition.members == (supplier.key, warehouse.key)

    assert document.lookup("inventory.product", "1.1.0") is None
    assert document.object_type("inventory.money", "1.0.0") is None
    assert document.module("inventory.catalog", "1.1.0") is None


def test_valid_changes_are_visible_and_set_order_has_no_meaning() -> None:
    raw = _raw_document()
    products = _array(raw["objectTypes"])
    product = _mapping(products[0])
    links = _array(product["links"])
    warehouse_link = _mapping(links[2])
    warehouse_link["required"] = False
    changed = read_structural_ir(_payload(raw))
    changed_product = changed.object_type("inventory.product", "1.0.0")
    assert changed_product is not None
    changed_link = next(item for item in changed_product.links if item.name == "warehouse")
    assert changed_link.required is False

    reordered = _raw_document()
    _array(reordered["modules"]).reverse()
    _array(reordered["objectTypes"]).reverse()
    _array(reordered["values"]).reverse()
    for module_raw in _array(reordered["modules"]):
        _array(_mapping(module_raw)["exports"]).reverse()
    for object_raw in _array(reordered["objectTypes"]):
        object_item = _mapping(object_raw)
        _array(object_item["fields"]).reverse()
        _array(object_item["links"]).reverse()
        _array(object_item["implements"]).reverse()
    for value_raw in _array(reordered["values"]):
        _array(_mapping(value_raw)["fields"]).reverse()
    for composition_raw in _array(reordered["compositions"]):
        _array(_mapping(composition_raw)["members"]).reverse()
    assert read_structural_ir(_payload(reordered)) == read_structural_ir(
        _FIXTURE.read_text(encoding="utf-8")
    )


def test_unknown_profile_is_rejected_without_v1_reinterpretation() -> None:
    raw = _raw_document()
    raw["irFormat"] = "codology.ir.minimal/1"
    with pytest.raises(StructuralIrError) as raised:
        read_structural_ir(_payload(raw))
    assert raised.value.code == "unsupported_ir_format"
    assert raised.value.path == "/irFormat"
    assert raised.value.expected == "codology.ir.minimal/2"
    assert raised.value.actual == "str"


def test_duplicate_definition_identity_is_rejected_before_query() -> None:
    raw = _raw_document()
    objects = _array(raw["objectTypes"])
    objects.append(objects[0])
    with pytest.raises(StructuralIrError) as raised:
        read_structural_ir(_payload(raw))
    assert raised.value.code == "duplicate_identity"
    assert raised.value.path.endswith("/identity")


def test_missing_required_property_is_rejected_before_query() -> None:
    raw = _raw_document()
    product = _mapping(_array(raw["objectTypes"])[0])
    product.pop("implements")
    with pytest.raises(StructuralIrError) as raised:
        read_structural_ir(_payload(raw))
    assert raised.value.code == "invalid_document"
    assert raised.value.path == "/objectTypes/0/implements"


def test_missing_exact_dependency_is_rejected_without_nearest_version_fallback() -> None:
    raw = _raw_document()
    links = _array(_mapping(_array(raw["objectTypes"])[0])["links"])
    target = _mapping(_mapping(links[2])["target"])
    target["version"] = "9.9.9"
    with pytest.raises(StructuralIrError) as raised:
        read_structural_ir(_payload(raw))
    assert raised.value.code == "missing_target"
    assert raised.value.path == "/objectTypes/0/links/2/target/version"
    assert raised.value.identity == "inventory.warehouse"
    assert raised.value.version == "9.9.9"
    assert raised.value.expected == "ObjectType"
    assert raised.value.actual == "missing definition"


def test_wrong_link_target_kind_is_rejected_before_query() -> None:
    raw = _raw_document()
    links = _array(_mapping(_array(raw["objectTypes"])[0])["links"])
    target = _mapping(_mapping(links[2])["target"])
    target["kind"] = "Value"
    with pytest.raises(StructuralIrError) as raised:
        read_structural_ir(_payload(raw))
    assert raised.value.code == "wrong_kind"
    assert raised.value.path == "/objectTypes/0/links/2/target/kind"
    assert raised.value.expected == "ObjectType"
    assert raised.value.actual == "Value"


def test_illegal_visibility_value_is_rejected_before_query() -> None:
    raw = _raw_document()
    links = _array(_mapping(_array(raw["objectTypes"])[0])["links"])
    _mapping(links[0])["visibility"] = "public"
    with pytest.raises(StructuralIrError) as raised:
        read_structural_ir(_payload(raw))
    assert raised.value.code == "invalid_document"
    assert raised.value.path == "/objectTypes/0/links/0/visibility"


def test_hidden_cross_module_target_is_rejected_even_when_present() -> None:
    raw = _raw_document()
    modules = _array(raw["modules"])
    supply = next(item for item in modules if _mapping(item)["identity"] == "inventory.supply")
    exports = _array(_mapping(supply)["exports"])
    exports[:] = [item for item in exports if _mapping(item)["identity"] != "inventory.warehouse"]
    with pytest.raises(StructuralIrError) as raised:
        read_structural_ir(_payload(raw))
    assert raised.value.code == "not_exported"
    assert raised.value.path == "/objectTypes/0/links/2/target/version"
    assert raised.value.identity == "inventory.warehouse"
    assert raised.value.owner == StructuralKey("inventory.supply", "1.0.0")


def test_missing_dependency_and_unknown_core_fields_fail_closed() -> None:
    raw = _raw_document()
    _mapping(_array(raw["modules"])[0])["extra"] = True
    with pytest.raises(StructuralIrError) as raised:
        read_structural_ir(_payload(raw))
    assert raised.value.code == "invalid_document"
    assert raised.value.path == "/modules/0/extra"


def test_invalid_extensions_and_null_extensions_are_rejected() -> None:
    raw = _raw_document()
    raw["extensions"] = {"note": {"purpose": "not namespaced"}}
    with pytest.raises(StructuralIrError) as raised:
        read_structural_ir(_payload(raw))
    assert raised.value.code == "invalid_document"
    assert raised.value.path == "/extensions/note"

    raw = _raw_document()
    raw["extensions"] = None
    with pytest.raises(StructuralIrError) as raised:
        read_structural_ir(_payload(raw))
    assert raised.value.code == "invalid_document"
    assert raised.value.path == "/extensions"


def test_duplicate_json_properties_report_the_exact_escaped_pointer() -> None:
    with pytest.raises(StructuralIrError) as raised:
        read_structural_ir(r'{"document":{"a/b":{"~identity":1,"~identity":2}}}')
    assert raised.value.code == "invalid_json"
    assert raised.value.path == "/document/a~1b/~0identity"
    assert raised.value.actual == "str"


def test_deep_inline_value_nesting_is_rejected_with_context() -> None:
    raw = _raw_document()
    product = _mapping(_array(raw["objectTypes"])[0])
    receipt = _mapping(_array(product["fields"])[2])
    source = _payload(raw)
    nested = '{"kind":"scalar","name":"str"}'
    for _ in range(200):
        nested = (
            '{"kind":"inlineValue","fields":[{"name":"child","type":' + nested + "}]} "
        ).strip()
    original_type = json.dumps(receipt["type"], ensure_ascii=False)
    source = source.replace(
        f'"type": {original_type}, "required": false, "nullable": true',
        f'"type": {nested}, "required": false, "nullable": true',
        1,
    )

    with pytest.raises(StructuralIrError) as raised:
        read_structural_ir(source)
    assert raised.value.code == "invalid_document"
    assert raised.value.path.startswith("/objectTypes/0/fields/2/type/fields")
    assert raised.value.identity == "inventory.product"
    assert raised.value.version == "1.0.0"
    assert raised.value.expected == "at most 128 inlineValue levels"


def test_payload_types_are_restricted_and_bytes_are_utf8_only() -> None:
    invalid_payloads: tuple[object, ...] = (None, 1, {}, bytearray(b"{}"), memoryview(b"{}"))
    for payload in invalid_payloads:
        with pytest.raises(TypeError, match="expects str or UTF-8 bytes"):
            read_structural_ir(cast(str | bytes, payload))

    with pytest.raises(StructuralIrError) as raised:
        read_structural_ir(b'{"irFormat":"codology.ir.minimal/2"}'.decode("ascii").encode("utf-16"))
    assert raised.value.code == "invalid_json"


def test_non_jcs_extension_numbers_and_lone_surrogates_are_rejected() -> None:
    overflow = _FIXTURE.read_text(encoding="utf-8").replace('"documentation-only"', "1e999", 1)
    with pytest.raises(StructuralIrError) as raised:
        read_structural_ir(overflow)
    assert raised.value.code == "invalid_json"
    assert raised.value.path == "/extensions/org.example.note~11/purpose"

    with pytest.raises(StructuralIrError) as raised:
        read_structural_ir(r'{"identity":"\ud800"}')
    assert raised.value.code == "invalid_json"
    assert raised.value.path == "/identity"


def test_empty_composition_members_are_rejected_before_query() -> None:
    raw = _raw_document()
    composition = _mapping(_array(raw["compositions"])[0])
    composition["members"] = []
    with pytest.raises(StructuralIrError) as raised:
        read_structural_ir(_payload(raw))
    assert raised.value.code == "invalid_document"
    assert raised.value.path == "/compositions/0/members"


def test_composition_member_requires_explicit_implements_edge() -> None:
    raw = _raw_document()
    composition = _mapping(_array(raw["compositions"])[0])
    _array(composition["members"]).append({"identity": "inventory.lookalike", "version": "1.0.0"})
    with pytest.raises(StructuralIrError) as raised:
        read_structural_ir(_payload(raw))
    assert raised.value.code == "invalid_document"
    assert raised.value.path == "/compositions/0/members/2/version"
    assert raised.value.identity == "inventory.lookalike"


def test_implemented_interface_fields_must_match_exact_metadata() -> None:
    raw = _raw_document()
    objects = _array(raw["objectTypes"])
    supplier_index = next(
        index
        for index, item in enumerate(objects)
        if _mapping(item)["identity"] == "inventory.supplier"
    )
    supplier = _mapping(objects[supplier_index])
    _mapping(_array(supplier["fields"])[0])["nullable"] = True
    with pytest.raises(StructuralIrError) as raised:
        read_structural_ir(_payload(raw))
    assert raised.value.code == "invalid_document"
    assert raised.value.path == f"/objectTypes/{supplier_index}/fields/0"
    assert raised.value.identity == "inventory.supplier"


def test_duplicate_json_properties_and_invalid_utf8_are_rejected() -> None:
    with pytest.raises(StructuralIrError) as raised:
        read_structural_ir(b"\\xff")
    assert raised.value.code == "invalid_json"


@pytest.mark.parametrize(
    ("shape", "depth", "accepted"),
    [
        ("array", 1023, True),
        ("array", 1024, True),
        ("array", 1025, False),
        ("object", 1023, True),
        ("object", 1024, True),
        ("object", 1025, False),
    ],
)
def test_extension_json_depth_matches_shared_reader_boundary(
    shape: str, depth: int, accepted: bool
) -> None:
    fixture = Path(__file__).parent / "fixtures" / f"structural-ir-v2-depth-{shape}-{depth}.json"
    payload = fixture.read_bytes()
    if accepted:
        read_structural_ir(payload)
        return

    with pytest.raises(StructuralIrError) as raised:
        read_structural_ir(payload)
    expected_path = "/extensions/org.example.depth~11"
    expected_path += ("/0" if shape == "array" else "/next") * (depth - 3)
    assert raised.value.code == "invalid_json"
    assert raised.value.path == expected_path
    assert raised.value.expected == "at most 1024 JSON container levels"
    assert raised.value.actual == "1025"


def test_extreme_mixed_extension_depth_keeps_context_and_ignores_string_delimiters() -> None:
    source = (
        Path(__file__).parent / "fixtures" / "structural-ir-v2-depth-mixed-4999.json"
    ).read_bytes()

    with pytest.raises(StructuralIrError) as raised:
        read_structural_ir(source)
    assert raised.value.code == "invalid_json"
    assert raised.value.path == "/extensions/org.example.depth~11" + "/0/next" * 511
    assert raised.value.expected == "at most 1024 JSON container levels"
    assert raised.value.actual == "1025"


def _descriptor_raw_document() -> dict[str, object]:
    decoded = json.loads(_DESCRIPTOR_FIXTURE.read_text(encoding="utf-8"))
    assert isinstance(decoded, dict)
    return cast(dict[str, object], decoded)


def _attach_descriptor_interface(raw: dict[str, object], fields: list[dict[str, object]]) -> None:
    key = {"identity": "descriptor.contract", "version": "1.0.0"}
    module = _mapping(_array(raw["modules"])[0])
    _array(module["exports"]).append({"kind": "Interface", **key})
    object_type = _mapping(_array(raw["objectTypes"])[0])
    _array(object_type["implements"]).append(key)
    _array(raw["interfaces"]).append(
        {
            **key,
            "kind": "Interface",
            "owner": {"identity": "descriptor.example", "version": "1.0.0"},
            "fields": fields,
        }
    )


def _inline_enum_field(members: list[str], is_open: bool) -> dict[str, object]:
    return {
        "name": "package",
        "type": {
            "kind": "inlineValue",
            "fields": [
                {
                    "name": "state",
                    "type": {"kind": "enum", "open": is_open, "members": members},
                    "required": True,
                    "nullable": False,
                }
            ],
        },
        "required": True,
        "nullable": False,
    }


def test_descriptor_v2_preserves_numeric_and_enum_metadata() -> None:
    document = read_structural_ir(_DESCRIPTOR_FIXTURE.read_bytes())
    assert document.descriptor_format == DESCRIPTOR_FORMAT_V2
    record = document.object_type("descriptor.record", "1.0.0")
    assert record is not None
    fields = {field.name: field for field in record.fields}

    decimal = fields["amount"]
    assert decimal.required is True
    assert decimal.nullable is False
    assert decimal.unit == "USD"
    assert isinstance(decimal.type, ScalarFieldType)
    assert decimal.type.name == "decimal"
    assert (decimal.type.precision, decimal.type.scale) == (10, 2)

    money = fields["money"].type
    assert isinstance(money, ScalarFieldType)
    assert (money.currency, money.minor_unit_scale) == ("USD", 2)

    closed = fields["status"].type
    opened = fields["legacy_status"].type
    assert isinstance(closed, EnumFieldType) and closed.open is False
    assert closed.members == ("ready", "done")
    assert isinstance(opened, EnumFieldType) and opened.open is True


def test_descriptor_v2_missing_required_metadata_is_ir_invalid_at_its_path() -> None:
    cases = (
        ("descriptorFormat", "/descriptorFormat"),
        ("precision-scale", "/objectTypes/0/fields/0/type/constraints/scale"),
        ("presence", "/objectTypes/0/fields/0/required"),
        ("duration-unit", "/objectTypes/0/fields/5/unit"),
        ("enum-policy", "/objectTypes/0/fields/6/type/open"),
    )
    for missing, expected_path in cases:
        raw = _descriptor_raw_document()
        if missing == "descriptorFormat":
            del raw["descriptorFormat"]
        else:
            fields = _array(_mapping(_array(raw["objectTypes"])[0])["fields"])
            if missing == "precision-scale":
                del _mapping(_mapping(_mapping(fields[0])["type"])["constraints"])["scale"]
            elif missing == "presence":
                del _mapping(fields[0])["required"]
            elif missing == "duration-unit":
                del _mapping(fields[5])["unit"]
            else:
                del _mapping(_mapping(fields[6])["type"])["open"]
        with pytest.raises(StructuralIrError) as raised:
            read_structural_ir(_payload(raw))
        assert raised.value.code == "invalid_descriptor"
        assert raised.value.path == expected_path


def test_interface_conformance_compares_constraints_and_enum_member_sets() -> None:
    reordered_enum = _descriptor_raw_document()
    _attach_descriptor_interface(
        reordered_enum,
        [
            {
                "name": "status",
                "type": {"kind": "enum", "open": False, "members": ["done", "ready"]},
                "required": True,
                "nullable": False,
            }
        ],
    )
    read_structural_ir(_payload(reordered_enum))

    decimal_mismatch = _descriptor_raw_document()
    _attach_descriptor_interface(
        decimal_mismatch,
        [
            {
                "name": "amount",
                "type": {
                    "kind": "scalar",
                    "name": "decimal",
                    "constraints": {"precision": 10, "scale": 3},
                },
                "required": True,
                "nullable": False,
                "unit": "USD",
            }
        ],
    )
    with pytest.raises(StructuralIrError) as raised:
        read_structural_ir(_payload(decimal_mismatch))
    assert raised.value.code == "invalid_document"


def test_nested_inline_enum_conformance_uses_member_sets_and_policy() -> None:
    reordered_members = _descriptor_raw_document()
    _array(_mapping(_array(reordered_members["objectTypes"])[0])["fields"]).append(
        _inline_enum_field(["ready", "done"], is_open=False)
    )
    _attach_descriptor_interface(
        reordered_members,
        [_inline_enum_field(["done", "ready"], is_open=False)],
    )
    read_structural_ir(_payload(reordered_members))

    for interface_field in (
        _inline_enum_field(["ready", "other"], is_open=False),
        _inline_enum_field(["ready", "done"], is_open=True),
    ):
        mismatched = _descriptor_raw_document()
        _array(_mapping(_array(mismatched["objectTypes"])[0])["fields"]).append(
            _inline_enum_field(["ready", "done"], is_open=False)
        )
        _attach_descriptor_interface(mismatched, [interface_field])
        with pytest.raises(StructuralIrError) as raised:
            read_structural_ir(_payload(mismatched))
        assert raised.value.code == "invalid_document"


def test_instant_rejects_offset_minutes_outside_profile_range() -> None:
    document = read_structural_ir(_DESCRIPTOR_FIXTURE.read_bytes())
    record = document.object_type("descriptor.record", "1.0.0")
    assert record is not None
    instant = {field.name: field.type for field in record.fields}["occurred"]
    assert isinstance(instant, ScalarFieldType)
    for value in (
        "2026-01-01T00:00:00+01:60",
        "2026-01-01T00:00:00-00:60",
    ):
        with pytest.raises(StructuralIrError) as raised:
            validate_scalar_payload(instant, value, path="/fields/occurred")
        assert raised.value.code == "payload_invalid"
        assert raised.value.path == "/fields/occurred"


def test_valid_descriptor_payload_violations_are_distinct_and_path_located() -> None:
    document = read_structural_ir(_DESCRIPTOR_FIXTURE.read_bytes())
    record = document.object_type("descriptor.record", "1.0.0")
    assert record is not None
    fields = {field.name: field for field in record.fields}

    amount = fields["amount"].type
    assert isinstance(amount, ScalarFieldType)
    validate_scalar_payload(amount, "12.30", path="/fields/amount")
    with pytest.raises(StructuralIrError) as raised:
        validate_scalar_payload(amount, "12.3", path="/fields/amount")
    assert raised.value.code == "payload_invalid"
    assert raised.value.path == "/fields/amount"

    money = fields["money"].type
    assert isinstance(money, ScalarFieldType)
    with pytest.raises(StructuralIrError) as raised:
        validate_scalar_payload(
            money,
            {"minor_units": "1250", "currency": "EUR", "minor_unit_scale": "2"},
            path="/fields/money",
        )
    assert raised.value.code == "payload_invalid"
    assert raised.value.path == "/fields/money"

    closed = fields["status"].type
    opened = fields["legacy_status"].type
    assert isinstance(closed, EnumFieldType) and isinstance(opened, EnumFieldType)
    with pytest.raises(StructuralIrError) as raised:
        validate_scalar_payload(closed, "legacy", path="/fields/status")
    assert raised.value.code == "payload_invalid"
    assert raised.value.path == "/fields/status"
    validate_scalar_payload(opened, "legacy", path="/fields/legacy_status")


def test_descriptor_format_diagnostics_never_embed_untrusted_values() -> None:
    secrets = ("SECRET-DESCRIPTOR-999", "SECRET-NESTED-OBJ", "SECRET-NESTED-ARR")
    cases: list[tuple[object, str, str]] = [
        ("SECRET-DESCRIPTOR-999", "unsupported_descriptor_format", "str"),
        ({"token": "SECRET-NESTED-OBJ"}, "invalid_descriptor", "_JsonObject"),
        (["SECRET-NESTED-ARR"], "invalid_descriptor", "list"),
    ]
    for raw_format, expected_code, expected_actual in cases:
        raw = _raw_document()
        raw["descriptorFormat"] = raw_format
        with pytest.raises(StructuralIrError) as raised:
            read_structural_ir(_payload(raw))
        error = raised.value
        assert error.code == expected_code
        assert error.path == "/descriptorFormat"
        assert error.actual == expected_actual
        rendered = str(error)
        for secret in secrets:
            assert secret not in rendered
            assert secret not in error.args[0]


def _detail_without_path(error: StructuralIrError) -> str:
    prefix = f"{error.code} at JSON Pointer {error.path!r}: "
    detail = str(error)
    assert detail.startswith(prefix)
    return detail[len(prefix) :]


def test_root_json_validation_diagnostics_never_embed_rejected_values() -> None:
    sentinel_dup = "SECRET_DUP_438"
    raw = json.dumps(_raw_document(), ensure_ascii=False)
    duplicated = raw[:-1] + f',"{sentinel_dup}":1,"{sentinel_dup}":2}}'
    with pytest.raises(StructuralIrError) as raised:
        read_structural_ir(duplicated)
    error = raised.value
    assert error.code == "invalid_json"
    assert error.path == f"/{sentinel_dup}"
    assert error.actual == "str"
    assert sentinel_dup not in _detail_without_path(error)

    for sentinel, payload_text, expected_path in (
        (
            "SECRET_SURROGATE_438",
            _payload({**_raw_document(), "descriptorFormat": "SECRET_SURROGATE_438\ud800"}),
            "/descriptorFormat",
        ),
        (
            "SECRET_KEY_SURROGATE_438",
            '{"SECRET_KEY_SURROGATE_438\ud800":1}',
            "/SECRET_KEY_SURROGATE_438\ud800",
        ),
    ):
        with pytest.raises(StructuralIrError) as raised:
            read_structural_ir(payload_text)
        error = raised.value
        assert error.code == "invalid_json"
        assert error.path == expected_path
        assert error.actual == "str"
        assert sentinel not in _detail_without_path(error)

    with pytest.raises(StructuralIrError) as raised:
        read_structural_ir('{"huge":' + "9" * 400 + "}")
    error = raised.value
    assert error.code == "invalid_json"
    assert error.path == "/huge"
    assert error.actual == "int"
    assert "9" * 400 not in str(error)


def _assert_root_helper_error(doc: dict[str, object], expected_path: str, forbidden: str) -> None:
    with pytest.raises(StructuralIrError) as raised:
        read_structural_ir(_payload(doc))
    error = raised.value
    assert error.code == "invalid_document"
    assert error.path == expected_path
    assert error.actual in {"_JsonObject", "str"}
    assert forbidden not in str(error)


def test_root_helper_diagnostics_never_embed_rejected_values() -> None:
    sentinel_dup = "SECRET_PROP_438"
    unknown = _raw_document()
    unknown[sentinel_dup] = {"secret": "VALUE_438"}
    with pytest.raises(StructuralIrError) as raised:
        read_structural_ir(_payload(unknown))
    assert raised.value.code == "invalid_document"
    assert raised.value.path == f"/{sentinel_dup}"
    assert raised.value.actual == "str"
    assert sentinel_dup not in _detail_without_path(raised.value)

    module_identity = _raw_document()
    _array(module_identity["modules"])[0]["identity"] = {"secret": "VALUE_875"}  # type: ignore[index]
    _assert_root_helper_error(module_identity, "/modules/0/identity", "VALUE_875")

    link_dict = _raw_document()
    link = _array(_mapping(_array(link_dict["objectTypes"])[0])["links"])[0]
    _mapping(link)["required"] = {"secret": "BOOL_875"}
    _assert_root_helper_error(link_dict, "/objectTypes/0/links/0/required", "BOOL_875")

    link_text = _raw_document()
    link = _array(_mapping(_array(link_text["objectTypes"])[0])["links"])[0]
    _mapping(link)["required"] = "BOOLEAN_875"
    _assert_root_helper_error(link_text, "/objectTypes/0/links/0/required", "BOOLEAN_875")

    whitespace = _raw_document()
    _mapping(_mapping(_array(whitespace["objectTypes"])[0])["owner"])["version"] = "   "
    with pytest.raises(StructuralIrError) as raised:
        read_structural_ir(_payload(whitespace))
    assert raised.value.code == "invalid_document"
    assert raised.value.path == "/objectTypes/0/owner/version"
    assert raised.value.actual == "str"
