"""Tests for structural and wire deltas over paired structural IR definitions."""

from __future__ import annotations

import copy
import json
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import cast

import pytest

from codology.evolution import (
    DeclaredRevision,
    DeltaGroup,
    DiagnosticKind,
    DiffReport,
    Impact,
    MigrationNeed,
    ReadDirection,
    ReportStatus,
    StructuralDelta,
    diff_structure,
)

FIXTURE_ROOT = Path(__file__).resolve().parents[1] / "conformance" / "evolution" / "fixtures"
_PRODUCT = "/objectTypes/replenishment.catalog/replenishment.product"
_COMPOSITION = "/compositions/replenishment.catalog/replenishment.supply_heads"
_INTERFACE = "/interfaces/replenishment.catalog/replenishment.supply_head"

type _Object = dict[str, object]
type _Objects = list[_Object]


def _obj(value: object) -> _Object:
    return cast(_Object, value)


def _objs(value: object) -> _Objects:
    return cast(_Objects, value)


def _definition(identity: str, *, kind: str, **extra: object) -> _Object:
    return {
        "identity": identity,
        "version": "1.0.0",
        "kind": kind,
        "owner": {"identity": "replenishment.catalog", "version": "1.0.0"},
        "exported": True,
        **extra,
    }


def _base_document() -> _Object:
    """A complete /2 IR document covering all eight delta groups."""
    return {
        "irFormat": "codology.ir.minimal/2",
        "descriptorFormat": "codology.ir.descriptor/2",
        "modules": [
            {
                "identity": "replenishment.catalog",
                "version": "1.0.0",
                "exports": [
                    {"kind": "ObjectType", "identity": "replenishment.product", "version": "1.0.0"},
                    {
                        "kind": "ObjectType",
                        "identity": "replenishment.supplier",
                        "version": "1.0.0",
                    },
                    {
                        "kind": "Interface",
                        "identity": "replenishment.supply_head",
                        "version": "1.0.0",
                    },
                    {
                        "kind": "Composition",
                        "identity": "replenishment.supply_heads",
                        "version": "1.0.0",
                    },
                ],
            }
        ],
        "objectTypes": [
            _definition(
                "replenishment.product",
                kind="ObjectType",
                keyType="SKU",
                fields=[
                    {
                        "name": "amount",
                        "type": {
                            "kind": "scalar",
                            "name": "decimal",
                            "constraints": {"precision": 10, "scale": 2},
                        },
                        "required": True,
                        "nullable": False,
                        "unit": "USD",
                    },
                    {
                        "name": "status",
                        "type": {"kind": "enum", "open": False, "members": ["ready", "done"]},
                        "required": False,
                        "nullable": True,
                    },
                ],
                links=[
                    {
                        "name": "supplier",
                        "target": {
                            "identity": "replenishment.supplier",
                            "version": "1.0.0",
                            "kind": "ObjectType",
                        },
                        "cardinality": "many",
                        "required": False,
                        "navigable": True,
                        "visibility": "exported",
                    }
                ],
                implements=[{"identity": "replenishment.supply_head", "version": "1.0.0"}],
            ),
            _definition(
                "replenishment.supplier",
                kind="ObjectType",
                fields=[
                    {
                        "name": "name",
                        "type": {"kind": "scalar", "name": "str"},
                        "required": True,
                        "nullable": False,
                    }
                ],
            ),
        ],
        "values": [],
        "interfaces": [
            _definition(
                "replenishment.supply_head",
                kind="Interface",
                fields=[
                    {
                        "name": "name",
                        "type": {"kind": "scalar", "name": "str"},
                        "required": True,
                        "nullable": False,
                    }
                ],
            )
        ],
        "compositions": [
            _definition(
                "replenishment.supply_heads",
                kind="Composition",
                contract={"identity": "replenishment.supply_head", "version": "1.0.0"},
                members=[
                    {"identity": "replenishment.supplier", "version": "1.0.0"},
                    {"identity": "replenishment.warehouse", "version": "1.0.0"},
                ],
            )
        ],
    }


def _product(document: _Object) -> _Object:
    return _objs(document["objectTypes"])[0]


def _interface(document: _Object) -> _Object:
    return _objs(document["interfaces"])[0]


def _composition(document: _Object) -> _Object:
    return _objs(document["compositions"])[0]


def _fields(definition: _Object) -> _Objects:
    return _objs(definition["fields"])


def _compare(after: _Object) -> tuple[list[StructuralDelta], DiffReport]:
    result = diff_structure(
        DeclaredRevision("before", _base_document()), DeclaredRevision("after", after)
    )
    return list(result.deltas), result.report


def _mutate(mutator: Callable[[_Object], None]) -> tuple[list[StructuralDelta], DiffReport]:
    after = _base_document()
    mutator(after)
    return _compare(after)


def _select(
    deltas: Iterable[StructuralDelta],
    *,
    group: DeltaGroup | None = None,
    delta_kind: str | None = None,
    direction: ReadDirection | None = None,
    path: str | None = None,
) -> list[StructuralDelta]:
    return [
        item
        for item in deltas
        if (group is None or item.group is group)
        and (delta_kind is None or item.delta_kind == delta_kind)
        and (direction is None or item.read_direction is direction)
        and (path is None or item.path == path)
    ]


def test_field_constraint_group_reports_exact_path_values_and_direction() -> None:
    def mutate(after: _Object) -> None:
        product = _product(after)
        product["keyType"] = "EAN"
        fields = _fields(product)
        _obj(_obj(fields[0]["type"])["constraints"])["precision"] = 8
        fields.append(
            {
                "name": "safety_stock",
                "type": {"kind": "scalar", "name": "int64"},
                "required": False,
                "nullable": False,
            }
        )

    deltas, report = _mutate(mutate)
    added = _select(
        deltas,
        group=DeltaGroup.FIELD_CONSTRAINT,
        delta_kind="field_added",
        direction=ReadDirection.NEW_TO_OLD,
        path=f"{_PRODUCT}/fields/safety_stock",
    )
    assert len(added) == 1
    assert added[0].before_value is None
    assert _obj(added[0].after_value)["name"] == "safety_stock"
    assert "no rename mapping" in added[0].reason

    precision = _select(
        deltas,
        group=DeltaGroup.FIELD_CONSTRAINT,
        delta_kind="precision_changed",
        direction=ReadDirection.NEW_TO_OLD,
        path=f"{_PRODUCT}/fields/amount/type/constraints/precision",
    )
    assert len(precision) == 1
    assert (precision[0].before_value, precision[0].after_value) == (10, 8)
    assert precision[0].undetermined is False

    key_type = _select(
        deltas,
        group=DeltaGroup.FIELD_CONSTRAINT,
        delta_kind="key_type_changed",
        path=f"{_PRODUCT}/keyType",
    )
    assert {(item.before_value, item.after_value, item.read_direction) for item in key_type} == {
        ("SKU", "EAN", ReadDirection.NEW_TO_OLD),
        ("SKU", "EAN", ReadDirection.OLD_TO_NEW),
    }
    assert report.evaluated
    assert all(
        d.diagnostic_kind is DiagnosticKind.STRUCTURAL_DELTA
        for d in report.diagnostics
        if d.to_dict().get("deltaGroup") is not None
    )


def test_field_rename_is_removed_plus_added_without_auto_merge() -> None:
    def mutate(after: _Object) -> None:
        _fields(_product(after))[0]["name"] = "reorder_target"

    deltas, _ = _mutate(mutate)
    removed = _select(
        deltas,
        group=DeltaGroup.FIELD_CONSTRAINT,
        delta_kind="field_removed",
        direction=ReadDirection.OLD_TO_NEW,
        path=f"{_PRODUCT}/fields/amount",
    )
    added = _select(
        deltas,
        group=DeltaGroup.FIELD_CONSTRAINT,
        delta_kind="field_added",
        direction=ReadDirection.NEW_TO_OLD,
        path=f"{_PRODUCT}/fields/reorder_target",
    )
    assert len(removed) == 1 and len(added) == 1
    assert _obj(removed[0].before_value)["name"] == "amount"
    assert _obj(added[0].after_value)["name"] == "reorder_target"
    assert (
        _select(deltas, group=DeltaGroup.FIELD_CONSTRAINT, delta_kind="field_type_kind_changed")
        == []
    )


def test_domain_scalar_enum_group_covers_scalar_open_and_member_tokens() -> None:
    def mutate(after: _Object) -> None:
        fields = _fields(_product(after))
        amount_type = _obj(fields[0]["type"])
        amount_type["name"] = "int64"
        amount_type.pop("constraints")
        status_type = _obj(fields[1]["type"])
        status_type["open"] = True
        status_type["members"] = ["done", "archived"]

    deltas, _ = _mutate(mutate)
    scalar = _select(
        deltas,
        group=DeltaGroup.DOMAIN_SCALAR_ENUM,
        delta_kind="scalar_name_changed",
        path=f"{_PRODUCT}/fields/amount/type/name",
    )
    assert {(d.before_value, d.after_value, d.read_direction) for d in scalar} == {
        ("decimal", "int64", ReadDirection.NEW_TO_OLD),
        ("decimal", "int64", ReadDirection.OLD_TO_NEW),
    }
    opened = _select(
        deltas,
        group=DeltaGroup.DOMAIN_SCALAR_ENUM,
        delta_kind="enum_open_changed",
        direction=ReadDirection.OLD_TO_NEW,
        path=f"{_PRODUCT}/fields/status/type/open",
    )
    assert len(opened) == 1 and (opened[0].before_value, opened[0].after_value) == (False, True)
    removed = _select(
        deltas,
        group=DeltaGroup.DOMAIN_SCALAR_ENUM,
        delta_kind="enum_member_removed",
        direction=ReadDirection.OLD_TO_NEW,
        path=f"{_PRODUCT}/fields/status/type/members/ready",
    )
    added = _select(
        deltas,
        group=DeltaGroup.DOMAIN_SCALAR_ENUM,
        delta_kind="enum_member_added",
        direction=ReadDirection.NEW_TO_OLD,
        path=f"{_PRODUCT}/fields/status/type/members/archived",
    )
    assert len(removed) == 1 and removed[0].before_value == "ready"
    assert len(added) == 1 and added[0].after_value == "archived"


@pytest.mark.parametrize("tighten_after", [True, False])
def test_presence_group_direction_counterexample(tighten_after: bool) -> None:
    before = _base_document()
    before_status = _fields(_product(before))[1]
    before_status["required"] = not tighten_after
    before_status["nullable"] = tighten_after
    after = _base_document()
    after_status = _fields(_product(after))[1]
    after_status["required"] = tighten_after
    after_status["nullable"] = not tighten_after
    result = diff_structure(DeclaredRevision("before", before), DeclaredRevision("after", after))
    expected = ReadDirection.NEW_TO_OLD if tighten_after else ReadDirection.OLD_TO_NEW
    opposite = ReadDirection.OLD_TO_NEW if tighten_after else ReadDirection.NEW_TO_OLD
    presence = _select(result.deltas, group=DeltaGroup.PRESENCE)
    assert len(presence) == 2
    assert all(item.read_direction is expected for item in presence)
    assert _select(result.deltas, group=DeltaGroup.PRESENCE, direction=opposite) == []
    assert {
        (item.delta_kind, item.path, item.before_value, item.after_value) for item in presence
    } == {
        (
            "field_required_changed",
            f"{_PRODUCT}/fields/status/required",
            not tighten_after,
            tighten_after,
        ),
        (
            "field_nullable_changed",
            f"{_PRODUCT}/fields/status/nullable",
            tighten_after,
            not tighten_after,
        ),
    }


def test_unit_scale_group_covers_unit_and_scale() -> None:
    def mutate(after: _Object) -> None:
        fields = _fields(_product(after))
        fields[0]["unit"] = "EUR"
        _obj(_obj(fields[0]["type"])["constraints"])["scale"] = 4
        fields.append(
            {
                "name": "price",
                "type": {
                    "kind": "scalar",
                    "name": "money",
                    "constraints": {"currency": "EUR", "minor_unit_scale": 0},
                },
                "required": True,
                "nullable": False,
            }
        )

    deltas, _ = _mutate(mutate)
    unit = _select(
        deltas,
        group=DeltaGroup.UNIT_SCALE,
        delta_kind="unit_changed",
        path=f"{_PRODUCT}/fields/amount/unit",
    )
    assert {(d.before_value, d.after_value, d.read_direction) for d in unit} == {
        ("USD", "EUR", ReadDirection.NEW_TO_OLD),
        ("USD", "EUR", ReadDirection.OLD_TO_NEW),
    }
    scale = _select(
        deltas,
        group=DeltaGroup.UNIT_SCALE,
        delta_kind="scale_changed",
        direction=ReadDirection.OLD_TO_NEW,
        path=f"{_PRODUCT}/fields/amount/type/constraints/scale",
    )
    assert len(scale) == 1 and (scale[0].before_value, scale[0].after_value) == (2, 4)


def test_unit_scale_currency_change_reports_both_read_directions() -> None:
    def mutate(after: _Object) -> None:
        amount = _fields(_product(after))[0]
        amount["type"] = {
            "kind": "scalar",
            "name": "money",
            "constraints": {"currency": "EUR", "minor_unit_scale": 2},
        }
        amount.pop("unit")

    deltas, _ = _mutate(mutate)
    currency = _select(
        deltas,
        group=DeltaGroup.UNIT_SCALE,
        delta_kind="currency_changed",
        path=f"{_PRODUCT}/fields/amount/type/constraints/currency",
    )
    assert len(currency) == 2
    assert all(d.undetermined is False for d in currency)
    assert {d.read_direction for d in currency} == {
        ReadDirection.NEW_TO_OLD,
        ReadDirection.OLD_TO_NEW,
    }


def test_unit_scale_minor_unit_decrease_is_new_to_old() -> None:
    before = _base_document()
    _fields(_product(before))[0]["type"] = {
        "kind": "scalar",
        "name": "money",
        "constraints": {"currency": "USD", "minor_unit_scale": 2},
    }
    after = copy.deepcopy(before)
    _obj(_obj(_fields(_product(after))[0]["type"])["constraints"])["minor_unit_scale"] = 0
    result = diff_structure(DeclaredRevision("before", before), DeclaredRevision("after", after))
    minor = _select(
        result.deltas,
        group=DeltaGroup.UNIT_SCALE,
        delta_kind="minor_unit_scale_changed",
        direction=ReadDirection.NEW_TO_OLD,
        path=f"{_PRODUCT}/fields/amount/type/constraints/minor_unit_scale",
    )
    assert len(minor) == 1 and (minor[0].before_value, minor[0].after_value) == (2, 0)
    assert (
        _select(
            result.deltas,
            group=DeltaGroup.UNIT_SCALE,
            delta_kind="minor_unit_scale_changed",
            direction=ReadDirection.OLD_TO_NEW,
        )
        == []
    )


def test_link_group_reports_cardinality_decrease_as_ambiguous_without_selection() -> None:
    def mutate(after: _Object) -> None:
        link = _objs(_product(after)["links"])[0]
        link["cardinality"] = "one"
        link["required"] = True
        link["navigable"] = False
        link["visibility"] = "internal"

    deltas, _ = _mutate(mutate)
    card = _select(
        deltas,
        group=DeltaGroup.LINK,
        delta_kind="link_cardinality_changed",
        direction=ReadDirection.NEW_TO_OLD,
        path=f"{_PRODUCT}/links/supplier/cardinality",
    )
    assert len(card) == 1
    assert (card[0].before_value, card[0].after_value) == ("many", "one")
    assert card[0].undetermined is True
    assert "no element is selected" in card[0].reason
    assert _select(deltas, group=DeltaGroup.LINK, direction=ReadDirection.OLD_TO_NEW) == []
    assert (
        len(
            _select(
                deltas,
                group=DeltaGroup.LINK,
                delta_kind="link_required_changed",
                direction=ReadDirection.NEW_TO_OLD,
            )
        )
        == 1
    )
    assert all(
        d.read_direction is ReadDirection.NOT_APPLICABLE
        for d in _select(deltas, group=DeltaGroup.LINK, path=f"{_PRODUCT}/links/supplier/navigable")
        + _select(deltas, group=DeltaGroup.LINK, path=f"{_PRODUCT}/links/supplier/visibility")
    )


def test_link_cardinality_increase_is_old_to_new_and_determined() -> None:
    before = _base_document()
    _objs(_product(before)["links"])[0]["cardinality"] = "one"
    after = copy.deepcopy(before)
    _objs(_product(after)["links"])[0]["cardinality"] = "many"
    result = diff_structure(DeclaredRevision("before", before), DeclaredRevision("after", after))
    card = _select(result.deltas, group=DeltaGroup.LINK, delta_kind="link_cardinality_changed")
    assert len(card) == 1
    assert card[0].read_direction is ReadDirection.OLD_TO_NEW
    assert card[0].undetermined is False


def test_export_group_covers_definition_flag_and_module_export_pins() -> None:
    def mutate(after: _Object) -> None:
        _product(after)["exported"] = False
        exports = _objs(_objs(after["modules"])[0]["exports"])
        exports[0]["version"] = "2.0.0"
        exports.pop(1)
        exports.append({"kind": "Value", "identity": "replenishment.money", "version": "1.0.0"})

    deltas, _ = _mutate(mutate)
    flag = _select(
        deltas,
        group=DeltaGroup.EXPORT,
        delta_kind="definition_export_changed",
        path=f"{_PRODUCT}/exported",
    )
    assert len(flag) == 1
    assert (flag[0].before_value, flag[0].after_value, flag[0].read_direction) == (
        True,
        False,
        ReadDirection.NOT_APPLICABLE,
    )
    pin = _select(
        deltas,
        group=DeltaGroup.EXPORT,
        delta_kind="module_export_pin_changed",
        path="/modules/replenishment.catalog/exports/ObjectType/replenishment.product",
    )
    assert len(pin) == 1 and pin[0].read_direction is ReadDirection.NOT_APPLICABLE
    assert (
        len(
            _select(
                deltas,
                group=DeltaGroup.EXPORT,
                delta_kind="module_export_removed",
                path="/modules/replenishment.catalog/exports/ObjectType/replenishment.supplier",
            )
        )
        == 1
    )
    added = _select(deltas, group=DeltaGroup.EXPORT, delta_kind="module_export_added")
    assert len(added) == 1 and added[0].identity == "replenishment.money"


def test_interface_group_covers_implements_edges_without_duplicating_interface_fields() -> None:
    def mutate(after: _Object) -> None:
        _product(after)["implements"] = [
            {"identity": "replenishment.supply_head", "version": "2.0.0"}
        ]
        _fields(_interface(after))[0]["required"] = False

    deltas, _ = _mutate(mutate)
    implements = _select(
        deltas,
        group=DeltaGroup.INTERFACE,
        delta_kind="implements_version_changed",
        path=f"{_PRODUCT}/implements/replenishment.supply_head",
    )
    assert len(implements) == 1
    assert implements[0].read_direction is ReadDirection.NOT_APPLICABLE
    assert (implements[0].before_value, implements[0].after_value) == (
        {"identity": "replenishment.supply_head", "version": "1.0.0"},
        {"identity": "replenishment.supply_head", "version": "2.0.0"},
    )
    interface_fields = [item for item in deltas if item.path.startswith(f"{_INTERFACE}/")]
    assert len(interface_fields) == 1
    assert interface_fields[0].group is DeltaGroup.PRESENCE
    assert _select(deltas, group=DeltaGroup.INTERFACE) == implements


def test_composition_group_covers_contract_members_and_cardinality_ambiguity() -> None:
    def mutate(after: _Object) -> None:
        composition = _composition(after)
        _obj(composition["contract"])["version"] = "2.0.0"
        composition["members"] = [{"identity": "replenishment.factory", "version": "1.0.0"}]

    deltas, _ = _mutate(mutate)
    contract = _select(
        deltas,
        group=DeltaGroup.COMPOSITION,
        delta_kind="contract_changed",
        path=f"{_COMPOSITION}/contract",
    )
    assert len(contract) == 1 and contract[0].read_direction is ReadDirection.NOT_APPLICABLE
    removed = _select(
        deltas,
        group=DeltaGroup.COMPOSITION,
        delta_kind="member_removed",
        direction=ReadDirection.OLD_TO_NEW,
        path=f"{_COMPOSITION}/members/replenishment.supplier",
    )
    added = _select(
        deltas,
        group=DeltaGroup.COMPOSITION,
        delta_kind="member_added",
        direction=ReadDirection.NEW_TO_OLD,
        path=f"{_COMPOSITION}/members/replenishment.factory",
    )
    assert len(removed) == 1 and len(added) == 1
    assert (
        len(
            _select(
                deltas,
                group=DeltaGroup.COMPOSITION,
                delta_kind="member_removed",
                direction=ReadDirection.OLD_TO_NEW,
                path=f"{_COMPOSITION}/members/replenishment.warehouse",
            )
        )
        == 1
    )
    ambiguous = _select(
        deltas,
        group=DeltaGroup.COMPOSITION,
        delta_kind="member_cardinality_decreased_ambiguous",
    )
    assert len(ambiguous) == 1 and ambiguous[0].undetermined is True
    assert "no element is selected" in ambiguous[0].reason


def test_legacy_ir_field_specs_and_logical_type_are_normalized() -> None:
    before = _base_document()
    del before["descriptorFormat"]
    before["irFormat"] = "codology.ir.minimal/1"
    for definition in _objs(before["objectTypes"]):
        for field_entry in _fields(definition):
            field_entry["logicalType"] = "int"
            field_entry.pop("type")
    interface = _interface(before)
    interface["fieldSpecs"] = interface.pop("fields")
    _objs(interface["fieldSpecs"])[0]["logicalType"] = "int"
    _objs(interface["fieldSpecs"])[0].pop("type")

    after = copy.deepcopy(before)
    _fields(_product(after))[0]["logicalType"] = "int64"
    _objs(_interface(after)["fieldSpecs"])[0]["logicalType"] = "str"
    result = diff_structure(DeclaredRevision("before", before), DeclaredRevision("after", after))
    scalar = _select(result.deltas, group=DeltaGroup.DOMAIN_SCALAR_ENUM)
    assert {(d.path, d.before_value, d.after_value) for d in scalar} == {
        (f"{_PRODUCT}/fields/amount/type/name", "int", "int64"),
        (f"{_INTERFACE}/fields/name/type/name", "int", "str"),
    }


def test_set_and_array_order_do_not_change_canonical_report_bytes() -> None:
    def mutate(after: _Object) -> None:
        product = _product(after)
        fields = _fields(product)
        _obj(fields[1]["type"])["members"] = ["done", "archived", "ready"]
        fields.append(
            {
                "name": "safety_stock",
                "type": {"kind": "scalar", "name": "int64"},
                "required": False,
                "nullable": False,
            }
        )
        _objs(product["links"]).append(
            {
                "name": "warehouse",
                "target": {
                    "identity": "replenishment.supplier",
                    "version": "1.0.0",
                    "kind": "ObjectType",
                },
                "cardinality": "one",
                "required": True,
                "navigable": True,
                "visibility": "exported",
            }
        )

    before = _base_document()
    after = _base_document()
    mutate(after)
    reordered = copy.deepcopy(after)
    module = _objs(reordered["modules"])[0]
    module["exports"] = list(reversed(_objs(module["exports"])))
    reordered["objectTypes"] = list(reversed(_objs(reordered["objectTypes"])))
    product = next(
        item
        for item in _objs(reordered["objectTypes"])
        if item["identity"] == "replenishment.product"
    )
    product["fields"] = list(reversed(_fields(product)))
    product["links"] = list(reversed(_objs(product["links"])))
    composition = _composition(reordered)
    composition["members"] = list(reversed(_objs(composition["members"])))
    for field_entry in _fields(product):
        if field_entry["name"] == "status":
            _obj(field_entry["type"])["members"] = ["ready", "done", "archived"]

    first = diff_structure(DeclaredRevision("before", before), DeclaredRevision("after", after))
    second = diff_structure(
        DeclaredRevision("before", before), DeclaredRevision("after", reordered)
    )
    assert first.report.canonical_bytes() == second.report.canonical_bytes()
    assert first.deltas == second.deltas


def test_not_evaluated_pairing_produces_no_structural_delta() -> None:
    after = _base_document()
    _product(after)["identity"] = "replenishment.renamed_product"
    result = diff_structure(
        DeclaredRevision("before", _base_document()), DeclaredRevision("after", after)
    )
    assert result.report.status is ReportStatus.NOT_EVALUATED
    assert result.deltas == ()
    assert any(
        d.diagnostic_kind is DiagnosticKind.PAIRING_REFUSED for d in result.report.diagnostics
    )
    assert not any(
        d.diagnostic_kind is DiagnosticKind.STRUCTURAL_DELTA for d in result.report.diagnostics
    )


def test_report_keeps_canonical_shape_and_undetermined_impact_fields() -> None:
    unchanged = diff_structure(
        DeclaredRevision("before", _base_document()), DeclaredRevision("after", _base_document())
    )
    assert unchanged.deltas == ()
    assert unchanged.report.canonical_bytes() == json.dumps(
        unchanged.report.to_dict(), ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")

    def mutate(after: _Object) -> None:
        _product(after)["exported"] = False

    _, report = _mutate(mutate)
    payload = json.loads(report.canonical_bytes())
    assert list(payload) == sorted(payload, key=lambda key: key.encode("utf-16-be"))
    delta_entry = _obj(payload["diagnostics"][0])
    assert list(delta_entry) == sorted(delta_entry, key=lambda key: key.encode("utf-16-be"))
    assert delta_entry["diagnosticKind"] == DiagnosticKind.STRUCTURAL_DELTA.value
    assert delta_entry["deltaGroup"] == DeltaGroup.EXPORT.value
    assert delta_entry["deltaKind"] == "definition_export_changed"
    assert delta_entry["readDirection"] == ReadDirection.NOT_APPLICABLE.value
    assert delta_entry["readImpact"] == Impact.UNDETERMINED.value
    assert delta_entry["sourceImpact"] == Impact.UNDETERMINED.value
    assert delta_entry["migrationNeed"] == MigrationNeed.UNDETERMINED.value
    assert delta_entry["knownDependencies"] == []
    assert delta_entry["knownConsumers"] == []


def test_real_ir_fixture_b_to_c_yields_only_observed_field_and_export_deltas() -> None:
    before = json.loads((FIXTURE_ROOT / "b" / "ir.json").read_text(encoding="utf-8"))
    after = json.loads((FIXTURE_ROOT / "c" / "ir.json").read_text(encoding="utf-8"))
    result = diff_structure(DeclaredRevision("b", before), DeclaredRevision("c", after))
    assert result.report.evaluated
    assert {item.group for item in result.deltas} == {
        DeltaGroup.FIELD_CONSTRAINT,
        DeltaGroup.EXPORT,
    }
    prefix = "/objectTypes/replenishment.catalog/replenishment.product/fields/"
    added = _select(
        result.deltas,
        delta_kind="field_added",
        direction=ReadDirection.NEW_TO_OLD,
        path=f"{prefix}reorder_target",
    )
    removed_target = _select(
        result.deltas,
        delta_kind="field_removed",
        direction=ReadDirection.OLD_TO_NEW,
        path=f"{prefix}target_stock",
    )
    removed_safety = _select(
        result.deltas,
        delta_kind="field_removed",
        direction=ReadDirection.OLD_TO_NEW,
        path=f"{prefix}safety_stock",
    )
    assert len(added) == len(removed_target) == len(removed_safety) == 1
    assert len(_select(result.deltas, group=DeltaGroup.EXPORT)) == 1
