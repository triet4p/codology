"""Physical layout owned by this reference adapter.

The host publishes the replenishment snapshot; this module pins that exact
snapshot onto this adapter's own physical layout. Table and column names
here belong to the adapter's source layout and differ from the in-tree lab
fixture on purpose: the same declarations, links and decisions must come
out of a differently named schema. Nothing here edits a declaration, and
the binding refuses this mapping unless the host snapshot carries each
pinned definition version exactly.
"""

from __future__ import annotations

from codology import DefinitionKey
from codology.adapter_sdk import AdapterResource
from codology.adapters.value_codec import CODEC_REVISION, FieldCodec, StorageProfile, ValueCodec
from codology.model.value_types import LogicalType
from codology.read.query import LinkBinding

WAREHOUSE = DefinitionKey("replenishment.warehouse", "1.0.0")
SUPPLIER = DefinitionKey("replenishment.supplier", "1.0.0")
PRODUCT = DefinitionKey("replenishment.product", "1.0.0")

#: Version of the physical layout below. A host selects it explicitly when
#: it builds the binding request; it is a claim about this layout only,
#: never a conformance result or a runtime proof.
REFERENCE_MAPPING_VERSION = "reference-layout-v1"


def _is_text(value: object) -> bool:
    return isinstance(value, str)


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _text_field(logical: str) -> FieldCodec:
    return FieldCodec(logical, LogicalType.TEXT, _is_text, True, False)


def _int_field(logical: str) -> FieldCodec:
    return FieldCodec(logical, LogicalType.INTEGER, _is_int, True, False)


def reference_resources() -> tuple[AdapterResource, ...]:
    """The resources this adapter maps, for one exact published snapshot.

    Each resource pins its codec (definition version, codec revision, field
    types and validators, physical columns), its four system columns and
    its declared links. The product links travel along this layout's own
    foreign-key columns; they are declared here, never inferred.
    """
    warehouse = AdapterResource(
        ValueCodec(
            WAREHOUSE,
            CODEC_REVISION,
            StorageProfile.SQLITE,
            "dim_warehouse_v3",
            {"name": _text_field("name")},
            {"name": "wh_label"},
        ),
        "wh_pk",
        "tenant_ref",
        "scope_ref",
        "rev",
    )
    supplier = AdapterResource(
        ValueCodec(
            SUPPLIER,
            CODEC_REVISION,
            StorageProfile.SQLITE,
            "dim_supplier_v3",
            {"name": _text_field("name")},
            {"name": "sup_label"},
        ),
        "sup_pk",
        "tenant_ref",
        "scope_ref",
        "rev",
    )
    product = AdapterResource(
        ValueCodec(
            PRODUCT,
            CODEC_REVISION,
            StorageProfile.SQLITE,
            "fact_product_v3",
            {
                "name": _text_field("name"),
                "on_hand": _int_field("on_hand"),
                "reserved_stock": _int_field("reserved_stock"),
                "target_stock": _int_field("target_stock"),
            },
            {
                "name": "prod_label",
                "on_hand": "qty_available",
                "reserved_stock": "qty_reserved",
                "target_stock": "qty_target",
            },
        ),
        "prod_pk",
        "tenant_ref",
        "scope_ref",
        "rev",
        (
            LinkBinding("warehouse", WAREHOUSE, "navigable", "wh_ref"),
            LinkBinding("supplier", SUPPLIER, "navigable", "sup_ref"),
        ),
    )
    return (warehouse, supplier, product)


__all__ = [
    "PRODUCT",
    "REFERENCE_MAPPING_VERSION",
    "SUPPLIER",
    "WAREHOUSE",
    "reference_resources",
]
