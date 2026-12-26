"""Tests for the internal minimal-IR projection (S62 T02).

The positive expectation below is transcribed by hand from
``examples/replenishment/model.py`` and spec §5.1, not captured from the
exporter. Negative fixtures tamper with an actually linked graph or declare
alternate authoring shapes so the projection's fail-closed gates are exercised
directly; no handler is ever executed.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import cast

import pytest

from codology import (
    DefinitionKey,
    ModuleDeclarations,
    link,
    load,
)
from codology.declarations import (
    Field,
    Interface,
    Link,
    Module,
    ObjectType,
    Value,
)
from codology.model.ir import (
    IR_FORMAT,
    IrDuplicateIdentity,
    IrMissingFact,
    IrNotExported,
    IrTargetMismatch,
    IrUnknownDefinition,
    IrUnsupportedFact,
    IrWrongKind,
    project_ir,
)
from codology.model.linking import LinkedDeclarations, LinkedDefinition
from codology.model.module_projection import IrInvalidExport, project_module_boundaries
from examples.replenishment import model as replenishment

_CATALOG = {"identity": "replenishment.catalog", "version": "1.0.0"}
_PRODUCT_KEY = DefinitionKey("replenishment.product", "1.0.0")
_WAREHOUSE_KEY = DefinitionKey("replenishment.warehouse", "1.0.0")
_SUPPLIER_KEY = DefinitionKey("replenishment.supplier", "1.0.0")
_SUPPLY_HEAD_KEY = DefinitionKey("replenishment.supply_head", "1.0.0")
_SUPPLY_HEADS_KEY = DefinitionKey("replenishment.supply_heads", "1.0.0")

# Hand-written from examples/replenishment/model.py declarations and spec §5.1.
# Collections are sorted lexicographically by (identity, version) / field name
# so the projection is deterministic independent of input mapping order.
_EXPECTED_IR: dict[str, object] = {
    "irFormat": "codology.ir.minimal/1",
    "modules": [
        {
            "identity": "replenishment.catalog",
            "version": "1.0.0",
            "exports": [
                {"identity": "replenishment.product", "version": "1.0.0", "kind": "ObjectType"},
                {"identity": "replenishment.supplier", "version": "1.0.0", "kind": "ObjectType"},
                {"identity": "replenishment.supply_head", "version": "1.0.0", "kind": "Interface"},
                {
                    "identity": "replenishment.supply_heads",
                    "version": "1.0.0",
                    "kind": "Composition",
                },
                {"identity": "replenishment.warehouse", "version": "1.0.0", "kind": "ObjectType"},
            ],
        }
    ],
    "objectTypes": [
        {
            "identity": "replenishment.product",
            "version": "1.0.0",
            "kind": "ObjectType",
            "owner": _CATALOG,
            "exported": True,
            "fields": [
                {"name": "name", "logicalType": "str"},
                {"name": "on_hand", "logicalType": "int"},
                {"name": "reserved_stock", "logicalType": "int"},
                {"name": "target_stock", "logicalType": "int"},
            ],
            "links": [
                {
                    "name": "supplier",
                    "target": {
                        "kind": "ObjectType",
                        "identity": "replenishment.supplier",
                        "version": "1.0.0",
                    },
                    "cardinality": "one",
                    "required": True,
                    "navigable": True,
                    "visibility": "exported",
                },
                {
                    "name": "warehouse",
                    "target": {
                        "kind": "ObjectType",
                        "identity": "replenishment.warehouse",
                        "version": "1.0.0",
                    },
                    "cardinality": "one",
                    "required": True,
                    "navigable": True,
                    "visibility": "exported",
                },
            ],
        },
        {
            "identity": "replenishment.supplier",
            "version": "1.0.0",
            "kind": "ObjectType",
            "owner": _CATALOG,
            "exported": True,
            "fields": [{"name": "name", "logicalType": "str", "required": True, "nullable": False}],
            "implements": [{"identity": "replenishment.supply_head", "version": "1.0.0"}],
        },
        {
            "identity": "replenishment.warehouse",
            "version": "1.0.0",
            "kind": "ObjectType",
            "owner": _CATALOG,
            "exported": True,
            "fields": [{"name": "name", "logicalType": "str", "required": True, "nullable": False}],
            "implements": [{"identity": "replenishment.supply_head", "version": "1.0.0"}],
        },
    ],
    "interfaces": [
        {
            "identity": "replenishment.supply_head",
            "version": "1.0.0",
            "kind": "Interface",
            "owner": _CATALOG,
            "exported": True,
            "fieldSpecs": [
                {"name": "name", "logicalType": "str", "required": True, "nullable": False}
            ],
        }
    ],
    "compositions": [
        {
            "identity": "replenishment.supply_heads",
            "version": "1.0.0",
            "kind": "Composition",
            "owner": _CATALOG,
            "exported": True,
            "contract": {"identity": "replenishment.supply_head", "version": "1.0.0"},
            "members": [
                {"identity": "replenishment.supplier", "version": "1.0.0"},
                {"identity": "replenishment.warehouse", "version": "1.0.0"},
            ],
        }
    ],
}


def _linked_replenishment() -> LinkedDeclarations:
    return replenishment.link_model()


def _without_definition(linked: LinkedDeclarations, key: DefinitionKey) -> LinkedDeclarations:
    """Remove one definition and its edges to simulate a missing graph target."""
    remaining = tuple(
        item
        for item in linked.all_definitions
        if (item.definition.identity, item.definition.version) != (key.identity, key.version)
    )
    references = tuple(
        ref
        for ref in linked.references
        if (
            ref.owner,
            ref.identity,
            ref.target.identity,
            ref.target.version,
        )
        != (
            replenishment.Replenishment.identity,
            _PRODUCT_KEY.identity,
            key.identity,
            key.version,
        )
    )
    return replace(linked, all_definitions=remaining, references=references)


def _with_link_target(
    linked: LinkedDeclarations, link_name: str, target_key: DefinitionKey
) -> LinkedDeclarations:
    """Retarget one resolved link edge while keeping the declaration unchanged."""
    target = next(
        item.definition
        for item in linked.all_definitions
        if (item.definition.identity, item.definition.version)
        == (target_key.identity, target_key.version)
    )
    items: list[LinkedDefinition] = []
    for item in linked.all_definitions:
        if item.definition.declaration is replenishment.Product:
            refs = tuple(
                replace(ref, target=target) if ref.field == f"links.{link_name}" else ref
                for ref in item.references
            )
            items.append(replace(item, references=refs))
        else:
            items.append(item)
    return replace(linked, all_definitions=tuple(items))


def test_c1_product_root_projects_exact_replenishment_slice() -> None:
    assert IR_FORMAT == "codology.ir.minimal/1"
    document = project_ir(_linked_replenishment(), [_PRODUCT_KEY])
    assert document == _EXPECTED_IR
    assert json.loads(json.dumps(document)) == _EXPECTED_IR


def test_c2_unknown_root_version_fails_closed() -> None:
    with pytest.raises(IrUnknownDefinition) as raised:
        project_ir(_linked_replenishment(), [DefinitionKey("replenishment.warehouse", "1.1.0")])
    assert "1.1.0" in str(raised.value)


def test_c2_missing_link_target_in_graph_fails_closed() -> None:
    broken = _without_definition(_linked_replenishment(), _WAREHOUSE_KEY)
    with pytest.raises(IrUnknownDefinition) as raised:
        project_ir(broken, [_PRODUCT_KEY])
    assert "links.warehouse" in raised.value.path


def test_c2_wrong_kind_link_target_fails_closed() -> None:
    broken = _with_link_target(_linked_replenishment(), "warehouse", _SUPPLY_HEAD_KEY)
    with pytest.raises(IrWrongKind) as raised:
        project_ir(broken, [_PRODUCT_KEY])
    assert raised.value.expected == "ObjectType"
    assert raised.value.actual == "Interface"


def test_c2_hidden_cross_module_target_fails_closed() -> None:
    class HiddenWarehouse(ObjectType):
        identity = "hidden.warehouse"
        version = "1.0.0"
        name: str

    class HiddenExporter(Module):
        identity = "hidden.catalog"
        version = "1.0.0"
        exports = (HiddenWarehouse,)

    class HiddenNoExport(Module):
        identity = "hidden.catalog"
        version = "1.0.0"
        exports = ()

    class MainProduct(ObjectType):
        identity = "main.product"
        version = "1.0.0"
        warehouse = Link["hidden.warehouse", "one", "navigable", "required"]

    class MainCatalog(Module):
        identity = "main.catalog"
        version = "1.0.0"
        exports = (MainProduct,)

    loaded = load(
        ModuleDeclarations(MainCatalog, (MainProduct,)),
        ModuleDeclarations(HiddenExporter, (HiddenWarehouse,)),
    )
    linked = link(loaded)
    hidden_module = replace(loaded.modules["hidden.catalog"], declaration=HiddenNoExport)
    hidden_source = replace(loaded, modules={**loaded.modules, "hidden.catalog": hidden_module})
    tampered = replace(linked, source=hidden_source)

    with pytest.raises(IrNotExported) as raised:
        project_ir(tampered, [DefinitionKey("main.product", "1.0.0")])
    assert "hidden.warehouse" in str(raised.value)


def test_c2_duplicate_identity_in_closure_fails_closed() -> None:
    linked = _linked_replenishment()
    duplicated = replace(
        linked, all_definitions=linked.all_definitions + (linked.all_definitions[0],)
    )
    with pytest.raises(IrDuplicateIdentity) as raised:
        project_ir(duplicated, [_PRODUCT_KEY])
    assert raised.value.identity == replenishment.WAREHOUSE.identity


def test_c2_retargeted_link_same_shape_never_passes_as_declared() -> None:
    class SameShapeHead(Interface):
        identity = "retarget.head"
        version = "1.0.0"
        name = Field(str, required=True, nullable=False)

    class SameShapeWarehouse(ObjectType):
        identity = "retarget.warehouse"
        version = "1.0.0"
        implements = (SameShapeHead,)
        name = Field(str, required=True, nullable=False)

    class SameShapeSupplier(ObjectType):
        identity = "retarget.supplier"
        version = "1.0.0"
        implements = ("retarget.head@1.0.0",)
        name = Field(str, required=True, nullable=False)

    class SameShapeProduct(ObjectType):
        identity = "retarget.product"
        version = "1.0.0"
        name: str
        warehouse = Link[SameShapeSupplier, "one", "navigable", "required"]
        supplier = Link[SameShapeSupplier, "one", "navigable", "required"]

    class SameShapeModule(Module):
        identity = "retarget.catalog"
        version = "1.0.0"
        exports = (SameShapeHead, SameShapeWarehouse, SameShapeSupplier, SameShapeProduct)

    key = DefinitionKey("retarget.product", "1.0.0")
    warehouse_key = DefinitionKey("retarget.warehouse", "1.0.0")
    supplier_key = DefinitionKey("retarget.supplier", "1.0.0")
    linked = link(
        load(
            ModuleDeclarations(
                SameShapeModule,
                (SameShapeHead, SameShapeWarehouse, SameShapeSupplier, SameShapeProduct),
            )
        )
    )

    with pytest.raises(IrTargetMismatch) as raised:
        project_ir(linked, [key], expected_links={(key, "warehouse"): warehouse_key})
    assert raised.value.expected == f"{warehouse_key.identity}@{warehouse_key.version}"
    assert raised.value.actual == f"{supplier_key.identity}@{supplier_key.version}"
    assert raised.value.path.endswith("links.warehouse")

    # Even without a caller expectation, the exact target is projected verbatim:
    # a shared shape/name never silently substitutes the declared warehouse.
    document = project_ir(linked, [key])
    object_types = cast(list[dict[str, object]], document["objectTypes"])
    product = next(item for item in object_types if item["identity"] == key.identity)
    links = {entry["name"]: entry for entry in cast(list[dict[str, object]], product["links"])}
    warehouse_target = cast(dict[str, object], links["warehouse"]["target"])
    assert warehouse_target["identity"] == supplier_key.identity
    assert warehouse_target != {
        "kind": "ObjectType",
        "identity": warehouse_key.identity,
        "version": warehouse_key.version,
    }


def test_c3_anonymous_value_field_type_fails_closed() -> None:
    class AnonymousAmount(Value):
        units: int

    class PricedProduct(ObjectType):
        identity = "pricing.product"
        version = "1.0.0"
        price = Field(AnonymousAmount, required=True, nullable=False)

    class PricingModule(Module):
        identity = "pricing.catalog"
        version = "1.0.0"
        exports = (PricedProduct,)

    linked = link(load(ModuleDeclarations(PricingModule, (PricedProduct,))))
    with pytest.raises(IrUnsupportedFact) as raised:
        project_ir(linked, [DefinitionKey("pricing.product", "1.0.0")])
    assert "fields.price.logicalType" in raised.value.path


def test_c3_unsupported_kind_in_closure_fails_closed() -> None:
    with pytest.raises(IrUnsupportedFact) as raised:
        project_ir(_linked_replenishment(), [replenishment.REPLENISHMENT_QUANTITY])
    assert raised.value.actual == "Function"


def test_c3_missing_link_optionality_fails_closed() -> None:
    class NoOptionality(ObjectType):
        identity = "optionality.product"
        version = "1.0.0"
        warehouse = Link[replenishment.Warehouse, "one", "navigable"]

    class NoOptionalityModule(Module):
        identity = "optionality.catalog"
        version = "1.0.0"
        exports = (NoOptionality,)

    linked = link(
        load(
            replenishment.REPLENISHMENT_GROUP,
            ModuleDeclarations(NoOptionalityModule, (NoOptionality,)),
        )
    )
    with pytest.raises(IrMissingFact) as raised:
        project_ir(linked, [DefinitionKey("optionality.product", "1.0.0")])
    assert "links.warehouse" in raised.value.path


def test_c4_output_is_stable_under_input_order_changes() -> None:
    baseline = project_ir(_linked_replenishment(), [_PRODUCT_KEY])
    reversed_group = ModuleDeclarations(
        replenishment.Replenishment, tuple(reversed(replenishment.DEFINITIONS))
    )
    reversed_linked = link(load(reversed_group))
    reversed_items = replace(
        reversed_linked, all_definitions=tuple(reversed(reversed_linked.all_definitions))
    )
    reordered = replace(reversed_items, references=tuple(reversed(reversed_items.references)))

    assert project_ir(reversed_linked, [_PRODUCT_KEY]) == baseline
    assert project_ir(reordered, [_PRODUCT_KEY]) == baseline
    assert project_ir(reordered, [_PRODUCT_KEY, _PRODUCT_KEY]) == baseline
    assert json.dumps(project_ir(reversed_linked, [_PRODUCT_KEY])) == json.dumps(baseline)


def test_v2_module_projection_uses_export_membership_and_keeps_internal_closure_private() -> None:
    class PrivateDetail(ObjectType):
        identity = "boundary.private_detail"
        version = "1.0.0"
        text: str

    class RemoteWarehouse(ObjectType):
        identity = "boundary.remote_warehouse"
        version = "2.1.0"
        name: str

    class Product(ObjectType):
        identity = "boundary.product"
        version = "1.2.0"
        detail = Link[PrivateDetail, "one", "navigable", "required"]
        warehouse = Link[RemoteWarehouse, "one", "navigable", "required"]

    class Catalog(Module):
        identity = "boundary.catalog"
        version = "3.0.0"
        exports = (Product,)

    class Supply(Module):
        identity = "boundary.supply"
        version = "4.0.0"
        exports = (RemoteWarehouse,)

    linked = link(
        load(
            ModuleDeclarations(Catalog, (Product, PrivateDetail)),
            ModuleDeclarations(Supply, (RemoteWarehouse,)),
        )
    )

    assert project_module_boundaries(linked, [DefinitionKey("boundary.product", "1.2.0")]) == [
        {
            "identity": "boundary.catalog",
            "version": "3.0.0",
            "exports": [{"kind": "ObjectType", "identity": "boundary.product", "version": "1.2.0"}],
        },
        {
            "identity": "boundary.supply",
            "version": "4.0.0",
            "exports": [
                {
                    "kind": "ObjectType",
                    "identity": "boundary.remote_warehouse",
                    "version": "2.1.0",
                }
            ],
        },
    ]

    with pytest.raises(IrNotExported) as raised:
        project_module_boundaries(linked, [DefinitionKey("boundary.private_detail", "1.0.0")])
    assert raised.value.identity == "boundary.private_detail"
    assert raised.value.version == "1.0.0"

    hidden_supply = replace(linked.source.modules["boundary.supply"], exports=())
    hidden_source = replace(
        linked.source,
        modules={**linked.source.modules, "boundary.supply": hidden_supply},
    )
    hidden_target = replace(linked, source=hidden_source)
    with pytest.raises(IrNotExported) as raised:
        project_module_boundaries(hidden_target, [DefinitionKey("boundary.product", "1.2.0")])
    assert raised.value.identity == "boundary.remote_warehouse"
    assert "links.warehouse" in raised.value.path


def test_v2_module_projection_distinguishes_equal_source_names_across_owners() -> None:
    def left_record_type() -> type[ObjectType]:
        class Record(ObjectType):
            identity = "namespace.left_record"
            version = "1.0.0"

        return Record

    def right_record_type() -> type[ObjectType]:
        class Record(ObjectType):
            identity = "namespace.right_record"
            version = "1.0.0"

        return Record

    left_record = left_record_type()
    right_record = right_record_type()

    class LeftOwner(Module):
        identity = "namespace.left"
        version = "1.0.0"
        exports = (left_record,)

    class RightOwner(Module):
        identity = "namespace.right"
        version = "2.0.0"
        exports = (right_record,)

    linked = link(
        load(
            ModuleDeclarations(LeftOwner, (left_record,)),
            ModuleDeclarations(RightOwner, (right_record,)),
        )
    )

    assert left_record.__name__ == right_record.__name__ == "Record"
    assert project_module_boundaries(
        linked,
        [
            DefinitionKey("namespace.left_record", "1.0.0"),
            DefinitionKey("namespace.right_record", "1.0.0"),
        ],
    ) == [
        {
            "identity": "namespace.left",
            "version": "1.0.0",
            "exports": [
                {"kind": "ObjectType", "identity": "namespace.left_record", "version": "1.0.0"}
            ],
        },
        {
            "identity": "namespace.right",
            "version": "2.0.0",
            "exports": [
                {"kind": "ObjectType", "identity": "namespace.right_record", "version": "1.0.0"}
            ],
        },
    ]


def test_v2_module_projection_reports_missing_dependency_context() -> None:
    class RemoteRecord(ObjectType):
        identity = "boundary.remote_record"
        version = "1.0.0"
        name: str

    class Product(ObjectType):
        identity = "boundary.product_missing"
        version = "1.0.0"
        remote = Link[RemoteRecord, "one", "navigable", "required"]

    class Catalog(Module):
        identity = "boundary.missing_catalog"
        version = "1.0.0"
        exports = (Product,)

    class Supply(Module):
        identity = "boundary.missing_supply"
        version = "1.0.0"
        exports = (RemoteRecord,)

    linked = link(
        load(
            ModuleDeclarations(Catalog, (Product,)),
            ModuleDeclarations(Supply, (RemoteRecord,)),
        )
    )
    broken = replace(
        linked,
        all_definitions=tuple(
            item
            for item in linked.all_definitions
            if item.definition.identity != "boundary.remote_record"
        ),
    )

    with pytest.raises(IrUnknownDefinition) as raised:
        project_module_boundaries(broken, [DefinitionKey("boundary.product_missing", "1.0.0")])
    assert raised.value.identity == "boundary.remote_record"
    assert "links.remote" in raised.value.path
    assert isinstance(raised.value.actual, str)
    assert raised.value.actual.endswith("RemoteRecord")


def test_v2_module_projection_rejects_duplicate_definition_identity_namespace() -> None:
    linked = _linked_replenishment()
    original = linked.all_definitions[0]
    duplicate = replace(original, definition=replace(original.definition, version="9.9.9"))
    duplicated = replace(linked, all_definitions=linked.all_definitions + (duplicate,))

    with pytest.raises(IrDuplicateIdentity) as raised:
        project_module_boundaries(duplicated, [_PRODUCT_KEY])
    assert raised.value.identity == original.definition.identity
    assert raised.value.version == "9.9.9"
    assert raised.value.path == "definitions"


def test_v2_module_projection_rejects_export_owned_by_another_module() -> None:
    class ForeignRecord(ObjectType):
        identity = "boundary.foreign_record"
        version = "1.0.0"
        name: str

    class Product(ObjectType):
        identity = "boundary.product_bad_export"
        version = "1.0.0"
        name: str

    class Catalog(Module):
        identity = "boundary.bad_catalog"
        version = "1.0.0"
        exports = (Product, ForeignRecord)

    class ForeignOwner(Module):
        identity = "boundary.foreign_owner"
        version = "1.0.0"
        exports = (ForeignRecord,)

    linked = link(
        load(
            ModuleDeclarations(Catalog, (Product,)),
            ModuleDeclarations(ForeignOwner, (ForeignRecord,)),
        )
    )

    with pytest.raises(IrInvalidExport) as raised:
        project_module_boundaries(linked, [DefinitionKey("boundary.product_bad_export", "1.0.0")])
    assert raised.value.identity == "boundary.foreign_record"
    assert raised.value.version == "1.0.0"
    assert raised.value.actual == "boundary.foreign_owner"
    assert "boundary.bad_catalog" in raised.value.path


def test_v2_module_projection_rejects_export_target_absent_from_linked_model() -> None:
    class Ghost(ObjectType):
        identity = "boundary.ghost_missing"
        version = "7.2.0"
        name: str

    class Product(ObjectType):
        identity = "boundary.product_ghost_export"
        version = "1.0.0"
        name: str

    class Catalog(Module):
        identity = "boundary.ghost_catalog"
        version = "1.0.0"
        exports = (Product, Ghost)

    linked = link(load(ModuleDeclarations(Catalog, (Product,))))

    with pytest.raises(IrInvalidExport) as raised:
        project_module_boundaries(linked, [DefinitionKey("boundary.product_ghost_export", "1.0.0")])
    assert raised.value.identity == "boundary.ghost_missing"
    assert raised.value.version == "7.2.0"
    assert raised.value.expected == "definition present in linked model"
    assert isinstance(raised.value.actual, str)
    assert raised.value.actual.endswith("Ghost")
    assert raised.value.path == "modules[boundary.ghost_catalog@1.0.0].exports[1]"


def test_v2_module_projection_duplicate_export_message_has_complete_context() -> None:
    class Product(ObjectType):
        identity = "boundary.product_duplicate_export"
        version = "1.0.0"
        name: str

    class Catalog(Module):
        identity = "boundary.duplicate_export_catalog"
        version = "1.0.0"
        exports = (Product, Product)

    linked = link(load(ModuleDeclarations(Catalog, (Product,))))

    with pytest.raises(IrDuplicateIdentity) as raised:
        project_module_boundaries(
            linked, [DefinitionKey("boundary.product_duplicate_export", "1.0.0")]
        )
    assert raised.value.expected == "one export entry per definition identity"
    assert isinstance(raised.value.actual, str)
    assert raised.value.actual.endswith("Product")
    assert "<object object at" not in str(raised.value)


def test_v2_module_projection_orders_exports_by_profile_semantic_key() -> None:
    class AObject(ObjectType):
        identity = "ordering.a_object"
        version = "1.0.0"
        name: str

    class ZInterface(Interface):
        identity = "ordering.z_interface"
        version = "1.0.0"

    class Catalog(Module):
        identity = "ordering.catalog"
        version = "1.0.0"
        exports = (AObject, ZInterface)

    linked = link(
        load(
            ModuleDeclarations(Catalog, (AObject, ZInterface)),
        )
    )

    assert project_module_boundaries(
        linked,
        [
            DefinitionKey("ordering.a_object", "1.0.0"),
            DefinitionKey("ordering.z_interface", "1.0.0"),
        ],
    ) == [
        {
            "identity": "ordering.catalog",
            "version": "1.0.0",
            "exports": [
                {"kind": "Interface", "identity": "ordering.z_interface", "version": "1.0.0"},
                {"kind": "ObjectType", "identity": "ordering.a_object", "version": "1.0.0"},
            ],
        }
    ]
