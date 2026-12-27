from __future__ import annotations

from dataclasses import replace
from typing import Any, cast

import pytest

from codology.declarations import Field, Link, Module, ObjectType, Value
from codology.model.ir import (
    IrMissingFact,
    IrNotExported,
    IrUnknownDefinition,
    IrUnsupportedFact,
    IrWrongKind,
)
from codology.model.linking import LinkedDeclarations, LinkedDefinition, link
from codology.model.loading import ModuleDeclarations, load
from codology.model.object_projection import project_object_values
from codology.model.snapshot import DefinitionKey
from examples.replenishment import model as replenishment

_PRODUCT_KEY = DefinitionKey("replenishment.product", "1.0.0")
_SUPPLY_HEAD_KEY = DefinitionKey("replenishment.supply_head", "1.0.0")
_WAREHOUSE_KEY = DefinitionKey("replenishment.warehouse", "1.0.0")


def _retarget_link(
    linked: LinkedDeclarations,
    link_name: str,
    target_key: DefinitionKey,
    *,
    source_key: DefinitionKey = _PRODUCT_KEY,
    target_version: str | None = None,
) -> LinkedDeclarations:
    target = next(
        item.definition
        for item in linked.all_definitions
        if (item.definition.identity, item.definition.version)
        == (target_key.identity, target_key.version)
    )
    if target_version is not None:
        target = replace(target, version=target_version)

    definitions: list[LinkedDefinition] = []
    for item in linked.all_definitions:
        if (item.definition.identity, item.definition.version) != (
            source_key.identity,
            source_key.version,
        ):
            definitions.append(item)
            continue
        references = tuple(
            replace(reference, target=target)
            if reference.field == f"links.{link_name}"
            else reference
            for reference in item.references
        )
        definitions.append(replace(item, references=references))
    return replace(linked, all_definitions=tuple(definitions))


def test_object_projection_preserves_named_and_context_local_value_shapes() -> None:
    class Money(Value):
        identity = "projection.money"
        version = "1.0.0"
        amount = Field(int, required=True, nullable=False, unit="minor")

    class MoneyAlt(Value):
        identity = "projection.money_alt"
        version = "1.0.0"
        amount = Field(int, required=True, nullable=False, unit="minor")

    class LocalLabel(Value):
        code = Field(str, required=True, nullable=False)

    class LocalEnvelope(Value):
        label: LocalLabel

    class Product(ObjectType):
        identity = "projection.product"
        version = "2.1.0"
        keyType = "SKU"
        backup_limit: MoneyAlt
        credit_limit = Field(Money, required=True, nullable=False, unit="USD")
        optional_code = Field(str, required=False, nullable=True)
        plain_name: str
        receipt = Field(LocalEnvelope, required=False, nullable=True)
        shipping = Field(LocalEnvelope, required=True, nullable=False)

    class Catalog(Module):
        identity = "projection.catalog"
        version = "3.0.0"
        exports = (Product,)

    linked = link(
        load(ModuleDeclarations(Catalog, (Product, Money, MoneyAlt, LocalLabel, LocalEnvelope)))
    )
    result = project_object_values(linked, [DefinitionKey("projection.product", "2.1.0")])

    product = result["objectTypes"][0]
    assert product["identity"] == "projection.product"
    assert product["version"] == "2.1.0"
    assert product["owner"] == {"identity": "projection.catalog", "version": "3.0.0"}
    assert product["keyType"] == "SKU"
    assert product["links"] == []

    fields = {
        cast(str, field["name"]): field
        for field in cast(list[dict[str, object]], product["fields"])
    }
    assert fields["backup_limit"]["type"] == {
        "kind": "valueRef",
        "target": {"identity": "projection.money_alt", "version": "1.0.0"},
    }
    assert fields["credit_limit"] == {
        "name": "credit_limit",
        "type": {
            "kind": "valueRef",
            "target": {"identity": "projection.money", "version": "1.0.0"},
        },
        "required": True,
        "nullable": False,
        "unit": "USD",
    }
    assert fields["optional_code"] == {
        "name": "optional_code",
        "type": {"kind": "scalar", "name": "str"},
        "required": False,
        "nullable": True,
    }
    assert fields["plain_name"] == {
        "name": "plain_name",
        "type": {"kind": "scalar", "name": "str"},
    }

    receipt_type = fields["receipt"]["type"]
    shipping_type = fields["shipping"]["type"]
    assert receipt_type == shipping_type
    assert receipt_type == {
        "kind": "inlineValue",
        "fields": [
            {
                "name": "label",
                "type": {
                    "kind": "inlineValue",
                    "fields": [
                        {
                            "name": "code",
                            "type": {"kind": "scalar", "name": "str"},
                            "required": True,
                            "nullable": False,
                        }
                    ],
                },
            }
        ],
    }
    assert fields["receipt"]["required"] is False
    assert fields["receipt"]["nullable"] is True
    assert fields["shipping"]["required"] is True
    assert fields["shipping"]["nullable"] is False

    assert [value["identity"] for value in result["values"]] == [
        "projection.money",
        "projection.money_alt",
    ]
    assert result["values"][0]["owner"] == {
        "identity": "projection.catalog",
        "version": "3.0.0",
    }
    assert result["values"][0]["fields"] == [
        {
            "name": "amount",
            "type": {"kind": "scalar", "name": "int"},
            "required": True,
            "nullable": False,
            "unit": "minor",
        }
    ]


def test_v2_projection_preserves_distinct_replenishment_product_links() -> None:
    result = project_object_values(replenishment.link_model(), [_PRODUCT_KEY])
    product = next(
        item for item in result["objectTypes"] if item["identity"] == _PRODUCT_KEY.identity
    )

    assert product["links"] == [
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
    ]
    assert {item["identity"] for item in result["objectTypes"]} >= {
        "replenishment.product",
        "replenishment.supplier",
        "replenishment.warehouse",
    }


@pytest.mark.parametrize("target_reference", ("projection.string_warehouse", "StringWarehouse"))
def test_v2_link_projection_accepts_linker_resolved_string_targets(
    target_reference: str,
) -> None:
    class StringWarehouse(ObjectType):
        identity = "projection.string_warehouse"
        version = "1.0.0"

    class Product(ObjectType):
        identity = "projection.string_product"
        version = "1.0.0"
        warehouse = Link[target_reference, "one", "navigable", "required"]

    class Catalog(Module):
        identity = "projection.string_catalog"
        version = "1.0.0"
        exports = (Product, StringWarehouse)

    linked = link(load(ModuleDeclarations(Catalog, (Product, StringWarehouse))))
    result = project_object_values(linked, [DefinitionKey("projection.string_product", "1.0.0")])
    product = next(
        item for item in result["objectTypes"] if item["identity"] == "projection.string_product"
    )

    assert product["links"] == [
        {
            "name": "warehouse",
            "target": {
                "kind": "ObjectType",
                "identity": "projection.string_warehouse",
                "version": "1.0.0",
            },
            "cardinality": "one",
            "required": True,
            "navigable": True,
            "visibility": "exported",
        }
    ]


@pytest.mark.parametrize("target_reference", ("projection.string_warehouse", "StringWarehouse"))
def test_v2_link_projection_rejects_string_target_retargeted_to_another_object_type(
    target_reference: str,
) -> None:
    class StringWarehouse(ObjectType):
        identity = "projection.string_warehouse"
        version = "1.0.0"

    class OtherWarehouse(ObjectType):
        identity = "projection.other_warehouse"
        version = "1.0.0"

    class Product(ObjectType):
        identity = "projection.string_product"
        version = "1.0.0"
        warehouse = Link[target_reference, "one", "navigable", "required"]

    class Catalog(Module):
        identity = "projection.string_catalog"
        version = "1.0.0"
        exports = (Product, StringWarehouse, OtherWarehouse)

    linked = link(load(ModuleDeclarations(Catalog, (Product, StringWarehouse, OtherWarehouse))))
    corrupted = _retarget_link(
        linked,
        "warehouse",
        DefinitionKey("projection.other_warehouse", "1.0.0"),
        source_key=DefinitionKey("projection.string_product", "1.0.0"),
    )

    with pytest.raises(IrUnsupportedFact) as raised:
        project_object_values(corrupted, [DefinitionKey("projection.string_product", "1.0.0")])

    assert raised.value.path == "objectTypes[projection.string_product@1.0.0].links.warehouse"
    assert raised.value.identity == "projection.string_product"
    assert raised.value.version == "1.0.0"
    assert raised.value.expected == OtherWarehouse.__qualname__
    assert raised.value.actual == target_reference


def test_v2_link_projection_observes_cardinality_direction_and_requiredness() -> None:
    def project_link(cardinality: str, traversal: str, optionality: str) -> dict[str, object]:
        class Target(ObjectType):
            identity = "projection.link_target"
            version = "1.0.0"

        class Product(ObjectType):
            identity = "projection.link_product"
            version = "1.0.0"
            target = Link[Target, cardinality, traversal, optionality]

        class Catalog(Module):
            identity = "projection.link_catalog"
            version = "1.0.0"
            exports = (Product,)

        linked = link(load(ModuleDeclarations(Catalog, (Product, Target))))
        result = project_object_values(linked, [DefinitionKey("projection.link_product", "1.0.0")])
        return cast(list[dict[str, object]], result["objectTypes"][0]["links"])[0]

    baseline = project_link("one", "navigable", "required")
    many = project_link("many", "navigable", "required")
    internal_optional = project_link("one", "internal", "optional")

    assert baseline == {
        "name": "target",
        "target": {
            "kind": "ObjectType",
            "identity": "projection.link_target",
            "version": "1.0.0",
        },
        "cardinality": "one",
        "required": True,
        "navigable": True,
        "visibility": "internal",
    }
    assert many["cardinality"] == "many"
    assert many != baseline
    assert internal_optional["navigable"] is False
    assert internal_optional["required"] is False
    assert internal_optional != baseline


def test_v2_link_projection_rejects_wrong_kind_and_revision_with_context() -> None:
    linked = replenishment.link_model()

    wrong_kind = _retarget_link(linked, "warehouse", _SUPPLY_HEAD_KEY)
    with pytest.raises(IrWrongKind) as kind_error:
        project_object_values(wrong_kind, [_PRODUCT_KEY])
    assert kind_error.value.path.endswith(".links.warehouse")
    assert kind_error.value.identity == _SUPPLY_HEAD_KEY.identity
    assert kind_error.value.version == _SUPPLY_HEAD_KEY.version
    assert kind_error.value.expected == "ObjectType"
    assert kind_error.value.actual == "Interface"

    wrong_revision = _retarget_link(linked, "warehouse", _WAREHOUSE_KEY, target_version="9.9.9")
    with pytest.raises(IrUnknownDefinition) as version_error:
        project_object_values(wrong_revision, [_PRODUCT_KEY])
    assert version_error.value.path.endswith(".links.warehouse")
    assert version_error.value.identity == _WAREHOUSE_KEY.identity
    assert version_error.value.version == "9.9.9"


def test_v2_link_projection_requires_explicit_requiredness() -> None:
    class Target(ObjectType):
        identity = "projection.legacy_link_target"
        version = "1.0.0"

    class Product(ObjectType):
        identity = "projection.legacy_link_product"
        version = "1.0.0"
        target = Link[Target, "one", "navigable"]

    class Catalog(Module):
        identity = "projection.legacy_link_catalog"
        version = "1.0.0"
        exports = (Product,)

    linked = link(load(ModuleDeclarations(Catalog, (Product, Target))))
    with pytest.raises(IrMissingFact) as raised:
        project_object_values(linked, [DefinitionKey("projection.legacy_link_product", "1.0.0")])
    assert raised.value.path.endswith(".links.target")
    assert raised.value.identity == "projection.legacy_link_product"
    assert raised.value.version == "1.0.0"


def test_v2_link_projection_rejects_cross_module_target_without_export_context() -> None:
    class Warehouse(ObjectType):
        identity = "projection.remote_warehouse"
        version = "2.3.0"

    class Product(ObjectType):
        identity = "projection.remote_product"
        version = "1.0.0"
        warehouse = Link[Warehouse, "one", "navigable", "required"]

    class Catalog(Module):
        identity = "projection.remote_catalog"
        version = "1.0.0"
        exports = (Product,)

    class Supply(Module):
        identity = "projection.remote_supply"
        version = "4.1.0"
        exports = (Warehouse,)

    linked = link(
        load(
            ModuleDeclarations(Catalog, (Product,)),
            ModuleDeclarations(Supply, (Warehouse,)),
        )
    )
    product = project_object_values(linked, [DefinitionKey("projection.remote_product", "1.0.0")])[
        "objectTypes"
    ][0]
    assert cast(list[dict[str, object]], product["links"])[0]["visibility"] == "exported"

    hidden_supply = replace(linked.source.modules["projection.remote_supply"], exports=())
    hidden_source = replace(
        linked.source,
        modules={**linked.source.modules, "projection.remote_supply": hidden_supply},
    )
    hidden = replace(linked, source=hidden_source)

    with pytest.raises(IrNotExported) as raised:
        project_object_values(hidden, [DefinitionKey("projection.remote_product", "1.0.0")])
    assert raised.value.path.endswith(".links.warehouse")
    assert raised.value.identity == "projection.remote_warehouse"
    assert raised.value.version == "2.3.0"


def test_projection_preserves_named_value_owner_across_module_boundary() -> None:
    class Currency(Value):
        identity = "projection.currency"
        version = "4.0.0"
        code: str

    class Product(ObjectType):
        identity = "projection.cross_owner_product"
        version = "1.0.0"
        currency: Currency

    class Catalog(Module):
        identity = "projection.cross_owner_catalog"
        version = "1.0.0"
        exports = (Product,)

    class Finance(Module):
        identity = "projection.finance"
        version = "2.0.0"
        exports = (Currency,)

    linked = link(
        load(
            ModuleDeclarations(Catalog, (Product,)),
            ModuleDeclarations(Finance, (Currency,)),
        )
    )
    result = project_object_values(
        linked, [DefinitionKey("projection.cross_owner_product", "1.0.0")]
    )

    product_field = cast(list[dict[str, object]], result["objectTypes"][0]["fields"])[0]
    assert product_field["type"] == {
        "kind": "valueRef",
        "target": {"identity": "projection.currency", "version": "4.0.0"},
    }
    assert result["values"][0]["owner"] == {
        "identity": "projection.finance",
        "version": "2.0.0",
    }


def test_projection_uses_identity_not_class_name_and_requires_exact_revision() -> None:
    class BeforeRename(ObjectType):
        identity = "projection.stable"
        version = "1.0.0"
        name: str

    class CatalogBefore(Module):
        identity = "projection.rename_catalog"
        version = "1.0.0"
        exports = (BeforeRename,)

    class AfterRename(ObjectType):
        identity = "projection.stable"
        version = "1.0.0"
        name: str

    class CatalogAfter(Module):
        identity = "projection.rename_catalog"
        version = "1.0.0"
        exports = (AfterRename,)

    before = project_object_values(
        link(load(ModuleDeclarations(CatalogBefore, (BeforeRename,)))),
        [DefinitionKey("projection.stable", "1.0.0")],
    )
    after = project_object_values(
        link(load(ModuleDeclarations(CatalogAfter, (AfterRename,)))),
        [DefinitionKey("projection.stable", "1.0.0")],
    )
    assert before == after

    class NewIdentity(ObjectType):
        identity = "projection.renamed_identity"
        version = "1.0.0"
        name: str

    class NewCatalog(Module):
        identity = "projection.rename_catalog"
        version = "1.0.0"
        exports = (NewIdentity,)

    new_linked = link(load(ModuleDeclarations(NewCatalog, (NewIdentity,))))
    changed = project_object_values(
        new_linked,
        [DefinitionKey("projection.renamed_identity", "1.0.0")],
    )
    assert changed["objectTypes"][0]["identity"] == "projection.renamed_identity"
    with pytest.raises(IrUnknownDefinition) as raised:
        project_object_values(new_linked, [DefinitionKey("projection.renamed_identity", "9.9.9")])
    assert raised.value.path == "roots"
    assert raised.value.version == "9.9.9"


def test_projection_observes_changed_field_metadata() -> None:
    class Original(ObjectType):
        identity = "projection.metadata"
        version = "1.0.0"
        measure = Field(float, required=True, nullable=False, unit="kg")

    class OriginalCatalog(Module):
        identity = "projection.metadata_catalog"
        version = "1.0.0"
        exports = (Original,)

    class Changed(ObjectType):
        identity = "projection.metadata"
        version = "1.0.0"
        measure = Field(float, required=False, nullable=True, unit="lb")

    class ChangedCatalog(Module):
        identity = "projection.metadata_catalog"
        version = "1.0.0"
        exports = (Changed,)

    root = DefinitionKey("projection.metadata", "1.0.0")
    original = project_object_values(
        link(load(ModuleDeclarations(OriginalCatalog, (Original,)))), [root]
    )
    changed = project_object_values(
        link(load(ModuleDeclarations(ChangedCatalog, (Changed,)))), [root]
    )
    assert original != changed
    original_field = cast(list[dict[str, object]], original["objectTypes"][0]["fields"])[0]
    changed_field = cast(list[dict[str, object]], changed["objectTypes"][0]["fields"])[0]
    assert original_field == {
        "name": "measure",
        "type": {"kind": "scalar", "name": "float"},
        "required": True,
        "nullable": False,
        "unit": "kg",
    }
    assert changed_field == {
        "name": "measure",
        "type": {"kind": "scalar", "name": "float"},
        "required": False,
        "nullable": True,
        "unit": "lb",
    }


def test_projection_rejects_unsupported_field_annotation_without_widening() -> None:
    class Unsupported(ObjectType):
        identity = "projection.unsupported"
        version = "1.0.0"
        opaque: Any

    class Catalog(Module):
        identity = "projection.unsupported_catalog"
        version = "1.0.0"
        exports = (Unsupported,)

    linked = link(load(ModuleDeclarations(Catalog, (Unsupported,))))
    with pytest.raises(IrUnsupportedFact) as raised:
        project_object_values(linked, [DefinitionKey("projection.unsupported", "1.0.0")])
    assert raised.value.path == "objectTypes[projection.unsupported@1.0.0].fields.opaque.type"
