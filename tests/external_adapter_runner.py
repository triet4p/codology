"""Host runner for the installed reference adapter package.

This file is host wiring, not adapter code: it is copied nowhere and
executed with an interpreter whose only installed distributions are a
built ``codology`` wheel and the reference adapter wheel. The host owns
the replenishment declarations and snapshot, the grants, the link-route
authority and policies, the decision Function gate and the order
deployment. The adapter package is selected by name, touches none of
that, and is given no fallback: when the order binding refuses, the
runner records the refusal and stops.

Run as ``external_adapter_runner.py --db <path> --out <report.json>``.
The report is JSON so the calling test can compare business outcomes
against its own physical observer instead of trusting this process.
"""

from __future__ import annotations

import argparse
import importlib
import json
import sys
from pathlib import Path
from typing import Protocol, cast

import codology
from codology import (
    Deployment,
    Enlistment,
    MissingCapability,
    OrderBy,
    Principal,
    Provider,
    QueryPolicy,
    ReadGrant,
    bind_action,
    query,
)
from codology.adapter_sdk import (
    AdapterBindingRequest,
    AdapterFactory,
    AdapterResource,
    ExternalReadProvider,
    ReadCapability,
    bind_external_adapter,
)
from codology.model.snapshot import DefinitionKey
from codology.read.link_graph import BoundLink
from codology.read.link_plan import LinkRoutePlan
from codology.read.link_traversal import LinkTraversalLimits
from codology.read.query import (
    ActiveSetFilter,
    Comparison,
    QueryRequest,
    UnsupportedSecureQuery,
    VersionedRef,
)
from examples.replenishment.action import CREATE_PURCHASE_ORDER, build_order_snapshot
from examples.replenishment.decision import decide_inventory
from examples.replenishment.model import (
    PRODUCT,
    PURCHASE_ORDER,
    SUPPLIER,
    WAREHOUSE,
    Product,
    Supplier,
    Warehouse,
    build_snapshot,
)
from examples.replenishment.read import ProductReport, RelatedReport

TENANT = "north"
SCOPE = "eu-west"
READER = "reference-reader"


class _ReferenceModule(Protocol):
    """The host's view of the installed adapter package, selected by name."""

    __file__: str
    REFERENCE_MAPPING_VERSION: str

    def reference_resources(self) -> tuple[AdapterResource, ...]: ...

    def sqlite_readonly_factory(self, database: Path) -> AdapterFactory: ...


class _ProviderProbe(Protocol):
    """Counters the host reads back from the provider its factory built."""

    fetch_calls: int
    resolve_calls: int
    route_calls: int


class _AllowReplenishmentAuthority:
    """Host route authority limited to the replenishment definitions."""

    def permits_definition(self, definition: DefinitionKey) -> bool:
        return definition in (PRODUCT, WAREHOUSE, SUPPLIER)

    def permits_link(self, source: DefinitionKey, name: str, target: DefinitionKey) -> bool:
        return (source, name, target) in (
            (PRODUCT, "warehouse", WAREHOUSE),
            (PRODUCT, "supplier", SUPPLIER),
        )


def _grant(definition: DefinitionKey) -> ReadGrant:
    return ReadGrant(READER, definition, TENANT, (SCOPE,), f"{definition.identity}.read")


def _principal() -> Principal:
    return Principal(
        READER,
        TENANT,
        frozenset({f"{definition.identity}.read" for definition in (PRODUCT, WAREHOUSE, SUPPLIER)}),
    )


def _edge(name: str, target: DefinitionKey, foreign_key: str) -> BoundLink:
    return BoundLink(
        source=PRODUCT,
        name=name,
        target=target,
        cardinality="one",
        optionality="required",
        visibility="navigable",
        foreign_key=foreign_key,
        unique_target=False,
    )


def _policies(principal: Principal) -> dict[DefinitionKey, QueryPolicy]:
    return {
        definition: QueryPolicy(
            definition=definition,
            principal=principal.identity,
            tenant=principal.tenant,
            operations=frozenset({"projection"}),
            fields={"projection": frozenset({"name"})},
            revision=f"reference-route-{definition.identity}",
        )
        for definition in (PRODUCT, WAREHOUSE, SUPPLIER)
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Host-run the installed reference adapter.")
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)

    module = cast(_ReferenceModule, importlib.import_module("replenishment_reference_adapter"))
    captured: list[_ProviderProbe] = []

    def factory(request: AdapterBindingRequest) -> ExternalReadProvider:
        provider = module.sqlite_readonly_factory(args.db)(request)
        captured.append(cast(_ProviderProbe, provider))
        return provider

    request = AdapterBindingRequest(
        build_snapshot(),
        module.reference_resources(),
        frozenset({ReadCapability.QUERY, ReadCapability.LINK}),
        module.REFERENCE_MAPPING_VERSION,
    )
    bound = bind_external_adapter(request, factory)
    provider = captured[0]
    principal = _principal()
    grants = {definition: _grant(definition) for definition in (PRODUCT, WAREHOUSE, SUPPLIER)}

    page = query(
        provider=bound,
        principal=principal,
        grant=grants[PRODUCT],
        from_=PRODUCT,
        target=Product,
        order=OrderBy("name"),
        limit=50,
        count_requested=True,
    )
    rows = page.rows
    filtered = query(
        provider=bound,
        principal=principal,
        grant=grants[PRODUCT],
        from_=PRODUCT,
        target=Product,
        order=OrderBy("name"),
        predicate=Comparison("name", "==", "Sample Widget"),
        limit=50,
        count_requested=True,
    )
    resolved = bound.resolve(cast(VersionedRef[object], rows[0].as_ref()), grants[PRODUCT])

    policies = _policies(principal)
    warehouse_route = bound.execute_link_route(
        plan=LinkRoutePlan(PRODUCT, (_edge("warehouse", WAREHOUSE, "wh_ref"),), 1),
        principal=principal,
        grants={PRODUCT: grants[PRODUCT], WAREHOUSE: grants[WAREHOUSE]},
        policies={PRODUCT: policies[PRODUCT], WAREHOUSE: policies[WAREHOUSE]},
        target_type=Warehouse,
        authority=_AllowReplenishmentAuthority(),
        limits=LinkTraversalLimits(1, 8, 16, 100_000, 10),
    )
    supplier_route = bound.execute_link_route(
        plan=LinkRoutePlan(PRODUCT, (_edge("supplier", SUPPLIER, "sup_ref"),), 1),
        principal=principal,
        grants={PRODUCT: grants[PRODUCT], SUPPLIER: grants[SUPPLIER]},
        policies={PRODUCT: policies[PRODUCT], SUPPLIER: policies[SUPPLIER]},
        target_type=Supplier,
        authority=_AllowReplenishmentAuthority(),
        limits=LinkTraversalLimits(1, 8, 16, 100_000, 10),
    )
    # The host fixture shares one warehouse and one supplier across the
    # granted products. A required ``one`` link over the set must resolve
    # to exactly one distinct target; anything else fails closed here
    # instead of guessing a per-product mapping the SDK route cannot see.
    if len(warehouse_route.rows) != 1 or len(supplier_route.rows) != 1:
        raise AssertionError("link routes must resolve to one distinct shared target each.")
    warehouse = warehouse_route.rows[0]
    supplier = supplier_route.rows[0]

    # A warehouse ref must not resolve under a product grant, and a
    # one-row page must continue through its issued cursor to the next
    # row instead of repeating the first row or truncating silently.
    cross_resolved = bound.resolve(cast(VersionedRef[object], warehouse.as_ref()), grants[PRODUCT])
    first_page = query(
        provider=bound,
        principal=principal,
        grant=grants[PRODUCT],
        from_=PRODUCT,
        target=Product,
        order=OrderBy("name"),
        limit=1,
        count_requested=True,
    )
    second_page = query(
        provider=bound,
        principal=principal,
        grant=grants[PRODUCT],
        from_=PRODUCT,
        target=Product,
        order=OrderBy("name"),
        cursor=first_page.next_cursor,
        limit=1,
        count_requested=True,
    )
    # Integer fields must order numerically (3 before 12), in both
    # directions and across cursor pages — never lexicographically.
    int_order = query(
        provider=bound,
        principal=principal,
        grant=grants[PRODUCT],
        from_=PRODUCT,
        target=Product,
        order=OrderBy("on_hand"),
        limit=50,
        count_requested=True,
    )
    int_order_desc = query(
        provider=bound,
        principal=principal,
        grant=grants[PRODUCT],
        from_=PRODUCT,
        target=Product,
        order=OrderBy("on_hand", "desc"),
        limit=50,
        count_requested=True,
    )
    int_first_page = query(
        provider=bound,
        principal=principal,
        grant=grants[PRODUCT],
        from_=PRODUCT,
        target=Product,
        order=OrderBy("on_hand"),
        limit=1,
        count_requested=True,
    )
    int_second_page = query(
        provider=bound,
        principal=principal,
        grant=grants[PRODUCT],
        from_=PRODUCT,
        target=Product,
        order=OrderBy("on_hand"),
        cursor=int_first_page.next_cursor,
        limit=1,
        count_requested=True,
    )
    active_claim = ActiveSetFilter(
        definition_identity=PRODUCT.identity,
        state_table="lifecycle_state",
        definition_column="definition_identity",
        tenant_column="tenant",
        key_column="canonical_key",
        state_column="state",
        active_state="active",
        known_states=("active", "retired", "purged"),
        storage=module.REFERENCE_MAPPING_VERSION,
    )
    active_refusal = "accepted"
    try:
        bound.fetch(
            QueryRequest(
                definition=PRODUCT,
                grant=grants[PRODUCT],
                predicate=None,
                order=OrderBy("name"),
                after=None,
                limit=5,
                count_requested=False,
                traverse=None,
                cursor_scope="reference-probe",
                active=active_claim,
            )
        )
    except UnsupportedSecureQuery:
        active_refusal = "UnsupportedSecureQuery"

    reports: list[ProductReport] = []
    for row in rows:
        values = row.values
        reports.append(
            ProductReport(
                id=row.key,
                name=str(values["name"]),
                on_hand=int(cast(int, values["on_hand"])),
                target_stock=int(cast(int, values["target_stock"])),
                warehouse=RelatedReport(id=warehouse.key, name=str(warehouse.values["name"])),
                supplier=RelatedReport(id=supplier.key, name=str(supplier.values["name"])),
            )
        )
    proposals = decide_inventory(reports)

    counters_before_order = {
        "fetch": provider.fetch_calls,
        "resolve": provider.resolve_calls,
        "route": provider.route_calls,
    }
    view = bound.read_engine_provider()
    deployment = Deployment(
        providers=(Provider("reference-external", "external_read"),),
        enlistments=(
            Enlistment(PURCHASE_ORDER.identity, "reference-external", "reference-session"),
        ),
    )
    order_refusal = "bound"
    try:
        bind_action(build_order_snapshot(), deployment, CREATE_PURCHASE_ORDER)
    except MissingCapability:
        order_refusal = "MissingCapability"
    counters_after_order = {
        "fetch": provider.fetch_calls,
        "resolve": provider.resolve_calls,
        "route": provider.route_calls,
    }
    bound.close()

    report: dict[str, object] = {
        "adapter_file": str(module.__file__),
        "codology_file": str(codology.__file__),
        "mapping_version": module.REFERENCE_MAPPING_VERSION,
        "capabilities": sorted(capability.value for capability in bound.capabilities),
        "products": [
            {
                "key": row.key,
                "name": str(row.values["name"]),
                "on_hand": int(cast(int, row.values["on_hand"])),
                "reserved_stock": int(cast(int, row.values["reserved_stock"])),
                "target_stock": int(cast(int, row.values["target_stock"])),
            }
            for row in rows
        ],
        "product_count": page.count,
        "filtered_count": filtered.count,
        "filtered_keys": [row.key for row in filtered.rows],
        "resolved": None if resolved is None else dict(resolved.values),
        "cross_definition_resolve": (
            None if cross_resolved is None else dict(cross_resolved.values)
        ),
        "page1_keys": [row.key for row in first_page.rows],
        "page1_has_cursor": first_page.next_cursor is not None,
        "page1_count": first_page.count,
        "page2_keys": [row.key for row in second_page.rows],
        "page2_has_cursor": second_page.next_cursor is not None,
        "page2_count": second_page.count,
        "active_refusal": active_refusal,
        "int_order_keys": [row.key for row in int_order.rows],
        "int_order_values": [int(cast(int, row.values["on_hand"])) for row in int_order.rows],
        "int_order_desc_keys": [row.key for row in int_order_desc.rows],
        "int_page1_keys": [row.key for row in int_first_page.rows],
        "int_page1_has_cursor": int_first_page.next_cursor is not None,
        "int_page2_keys": [row.key for row in int_second_page.rows],
        "warehouse": {"key": warehouse.key, "name": str(warehouse.values["name"])},
        "supplier": {"key": supplier.key, "name": str(supplier.values["name"])},
        "proposals": [
            {
                "product": proposal.product.name,
                "warehouse": proposal.warehouse.name,
                "supplier": proposal.supplier.name,
                "on_hand": proposal.on_hand,
                "target_stock": proposal.target_stock,
                "quantity": proposal.quantity,
            }
            for proposal in proposals
        ],
        "order_refusal": order_refusal,
        "counters_before_order": counters_before_order,
        "counters_after_order": counters_after_order,
        "view_has_begin": hasattr(view, "begin"),
        "view_has_fetch": hasattr(view, "fetch"),
        "bound_has_begin": hasattr(bound, "begin"),
        "package_has_place_order": hasattr(module, "place_order"),
        "grants_used": {key.identity: grant.tenant for key, grant in grants.items()},
    }
    args.out.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
