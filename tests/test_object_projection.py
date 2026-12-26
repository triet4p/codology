from __future__ import annotations

from typing import Any, cast

import pytest

from codology.declarations import Field, Module, ObjectType, Value
from codology.model.ir import IrUnknownDefinition, IrUnsupportedFact
from codology.model.linking import link
from codology.model.loading import ModuleDeclarations, load
from codology.model.object_projection import project_object_values
from codology.model.snapshot import DefinitionKey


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
