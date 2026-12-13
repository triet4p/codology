"""External read-adapter binding surface: bind, drift and capability refusals.

The fake provider below is written against the SDK surface only, the way an
out-of-package adapter author would write it: it receives the host's
explicit binding request from its factory and reads a physical layout whose
table and column names differ from the logical model.
"""

from __future__ import annotations

import sqlite3
import subprocess
import sys
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Protocol, cast

import pytest

from codology import (
    DefinitionKey,
    Deployment,
    Enlistment,
    MissingCapability,
    ModuleDeclarations,
    OrderBy,
    Principal,
    Provider,
    QueryPolicy,
    ReadGrant,
    Snapshot,
    bind_action,
    link,
    load,
    query,
    snapshot,
)
from codology.adapter_sdk import (
    AdapterBindingError,
    AdapterBindingRequest,
    AdapterCapabilityRefused,
    AdapterMappingRefused,
    AdapterResource,
    BoundExternalAdapter,
    InvalidAdapterRequest,
    ReadCapability,
    bind_external_adapter,
)
from codology.adapters.value_codec import CODEC_REVISION, FieldCodec, StorageProfile, ValueCodec
from codology.declarations import Action, CommitRequirement, Module, ObjectRef, ObjectType
from codology.model.value_types import LogicalType
from codology.read.link_graph import BoundLink
from codology.read.link_plan import LinkRoutePlan
from codology.read.link_traversal import LinkTraversalLimits, LinkTraversalObserver
from codology.read.query import (
    Comparison,
    LinkBinding,
    QueryPage,
    QueryRequest,
    QueryRow,
    UnsupportedSecureQuery,
    VersionedRef,
    issue_provenance,
    issued_provenance,
)

PRODUCT = DefinitionKey("catalog.product", "1.0.0")
SUPPLIER = DefinitionKey("catalog.supplier", "1.0.0")
WAREHOUSE = DefinitionKey("catalog.warehouse", "1.0.0")
PLACE_ORDER = DefinitionKey("catalog.place_order", "1.0.0")
TENANT = "tenant-a"
SCOPE = "replenishment"


class Product(ObjectType):
    identity = PRODUCT.identity
    version = PRODUCT.version
    keyType = "P"

    name: str
    quantity: int


class Supplier(ObjectType):
    identity = SUPPLIER.identity
    version = SUPPLIER.version
    keyType = "S"

    name: str


class Warehouse(ObjectType):
    identity = WAREHOUSE.identity
    version = WAREHOUSE.version
    keyType = "W"

    name: str


class PlaceOrder(Action):
    identity = PLACE_ORDER.identity
    version = PLACE_ORDER.version

    product: ObjectRef[PRODUCT.identity]

    reads = (Product,)
    writes = (Product,)
    permission = "catalog.place_order"
    commitRequirement = CommitRequirement.ATOMIC

    def handler(self, ctx: object, product: Product) -> None:
        raise AssertionError("binding must never execute a handler")


class Catalog(Module):
    identity = "catalog"
    version = "1.0.0"
    exports = (Product, Supplier, Warehouse, PlaceOrder)


def _is_text(value: object) -> bool:
    return isinstance(value, str)


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _published_snapshot() -> Snapshot:
    return snapshot(
        link(load(ModuleDeclarations(Catalog, (Product, Supplier, Warehouse, PlaceOrder))))
    )


def _product_resource(definition: DefinitionKey = PRODUCT) -> AdapterResource:
    codec = ValueCodec(
        definition,
        CODEC_REVISION,
        StorageProfile.SQLITE,
        "dim_product_v2",
        {
            "name": FieldCodec("name", LogicalType.TEXT, _is_text, True, False),
            "quantity": FieldCodec("quantity", LogicalType.INTEGER, _is_int, True, False),
        },
        {"name": "display_name", "quantity": "qty_on_hand"},
    )
    return AdapterResource(
        codec,
        "product_key",
        "tenant_ref",
        "scope_ref",
        "row_rev",
        (LinkBinding("supplier", SUPPLIER, "navigable", "supplier_ref"),),
    )


def _supplier_resource() -> AdapterResource:
    codec = ValueCodec(
        SUPPLIER,
        CODEC_REVISION,
        StorageProfile.SQLITE,
        "dim_supplier_v2",
        {"name": FieldCodec("name", LogicalType.TEXT, _is_text, True, False)},
        {"name": "supplier_name"},
    )
    return AdapterResource(codec, "supplier_key", "tenant_ref", "scope_ref", "row_rev")


def _request(
    resources: tuple[AdapterResource, ...] = (_product_resource(), _supplier_resource()),
    capabilities: frozenset[ReadCapability] = frozenset(
        {ReadCapability.QUERY, ReadCapability.LINK}
    ),
) -> AdapterBindingRequest:
    return AdapterBindingRequest(
        _published_snapshot(), resources, capabilities, "renamed-layout-v1"
    )


class _AuthorizedRouteRequest(Protocol):
    plan: LinkRoutePlan
    grants: Mapping[DefinitionKey, ReadGrant]


class _AllowAllAuthority:
    def permits_definition(self, definition: DefinitionKey) -> bool:
        return True

    def permits_link(self, source: DefinitionKey, name: str, target: DefinitionKey) -> bool:
        return True


class _RenamedLayoutProvider:
    """Test fake: reads the renamed layout through the SDK mapping only."""

    def __init__(self, request: AdapterBindingRequest, connection: sqlite3.Connection) -> None:
        self._by_definition = {resource.definition: resource for resource in request.resources}
        self._connection = connection
        self.fetch_calls = 0
        self.resolve_calls = 0
        self.route_calls = 0
        self.close_calls = 0

    def _row(
        self, resource: AdapterResource, raw: Mapping[str, object], tenant: str, scope: str
    ) -> QueryRow[object]:
        logical = {name: raw[physical] for name, physical in resource.codec.columns.items()}
        decoded = resource.codec.decode_values(logical)
        return QueryRow.issue(
            resource.definition,
            str(raw[resource.key_column]),
            int(cast(int, raw[resource.revision_column])),
            decoded,
            provenance=issue_provenance(tenant, (scope,)),
        )

    def _select(
        self, resource: AdapterResource, tenant: str, scopes: tuple[str, ...]
    ) -> list[dict[str, object]]:
        placeholders = ", ".join("?" for _ in scopes)
        cursor = self._connection.execute(
            f'SELECT * FROM "{resource.table}" WHERE "{resource.tenant_column}" = ? '
            f'AND "{resource.scope_column}" IN ({placeholders})',
            (tenant, *scopes),
        )
        columns = [str(description[0]) for description in cursor.description]
        return [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        self.fetch_calls += 1
        resource = self._by_definition[request.definition]
        rows = self._select(resource, request.grant.tenant, request.grant.scopes)
        if request.predicate is not None:
            if not isinstance(request.predicate, Comparison) or request.predicate.op != "==":
                raise UnsupportedSecureQuery("the fake supports equality predicates only.")
            field = request.predicate.field
            if field not in resource.codec.fields:
                raise UnsupportedSecureQuery("the fake predicate field is not mapped.")
            expected = resource.codec.encode_value(field, request.predicate.value)
            physical = resource.codec.columns[field]
            rows = [row for row in rows if row[physical] == expected]
        order_physical = resource.codec.columns[request.order.field]
        rows.sort(
            key=lambda row: (str(row[order_physical]), str(row[resource.key_column])),
            reverse=request.order.direction == "desc",
        )
        page = rows[: request.limit]
        return QueryPage(
            tuple(
                self._row(resource, row, request.grant.tenant, str(row[resource.scope_column]))
                for row in page
            ),
            len(rows) if request.count_requested else None,
            None,
        )

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None:
        self.resolve_calls += 1
        provenance = issued_provenance(ref)
        if provenance is None or grant.tenant != provenance.tenant:
            return None
        if not set(provenance.scopes) <= set(grant.scopes):
            return None
        resource = self._by_definition.get(ref.definition)
        if resource is None:
            return None
        for row in self._select(resource, provenance.tenant, provenance.scopes):
            if str(row[resource.key_column]) == ref.key:
                return self._row(resource, row, provenance.tenant, str(row[resource.scope_column]))
        return None

    def supports_route(self, plan: LinkRoutePlan) -> bool:
        if len(plan.edges) != 1:
            return False
        edge = plan.edges[0]
        source = self._by_definition.get(edge.source)
        if source is None or edge.target not in self._by_definition:
            return False
        return any(link.name == edge.name and link.target == edge.target for link in source.links)

    def execute_route(
        self, request: object, observer: LinkTraversalObserver | None
    ) -> tuple[QueryRow[object], ...]:
        self.route_calls += 1
        authorized = cast(_AuthorizedRouteRequest, request)
        edge = authorized.plan.edges[0]
        source = self._by_definition[edge.source]
        target = self._by_definition[edge.target]
        link = next(item for item in source.links if item.name == edge.name)
        source_grant = authorized.grants[edge.source]
        target_grant = authorized.grants[edge.target]
        keys = {
            str(row[link.foreign_key])
            for row in self._select(source, source_grant.tenant, source_grant.scopes)
            if row[link.foreign_key] is not None
        }
        return tuple(
            self._row(target, row, target_grant.tenant, str(row[target.scope_column]))
            for row in self._select(target, target_grant.tenant, target_grant.scopes)
            if str(row[target.key_column]) in keys
        )

    def close(self) -> None:
        self.close_calls += 1


class _QueryOnlyProvider:
    """Provider without the link port, for capability mismatch checks."""

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        raise AssertionError("fetch must not run in this case")

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None:
        raise AssertionError("resolve must not run in this case")


@pytest.fixture()
def layout(tmp_path: Path) -> Iterator[tuple[sqlite3.Connection, list[_RenamedLayoutProvider]]]:
    connection = sqlite3.connect(tmp_path / "renamed-layout.sqlite3")
    connection.execute(
        "CREATE TABLE dim_product_v2 (product_key TEXT, tenant_ref TEXT, scope_ref TEXT,"
        " row_rev INTEGER, supplier_ref TEXT, display_name TEXT, qty_on_hand INTEGER)"
    )
    connection.execute(
        "CREATE TABLE dim_supplier_v2 (supplier_key TEXT, tenant_ref TEXT, scope_ref TEXT,"
        " row_rev INTEGER, supplier_name TEXT)"
    )
    connection.executemany(
        "INSERT INTO dim_product_v2 VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            ("P-1", TENANT, SCOPE, 3, "S-1", "Widget", 7),
            ("P-2", TENANT, SCOPE, 1, "S-1", "Gadget", 2),
            ("P-3", "tenant-b", SCOPE, 1, "S-9", "Widget", 99),
            ("P-4", TENANT, "other-scope", 1, "S-1", "Widget", 5),
        ],
    )
    connection.executemany(
        "INSERT INTO dim_supplier_v2 VALUES (?, ?, ?, ?, ?)",
        [
            ("S-1", TENANT, SCOPE, 2, "Acme Supply"),
            ("S-1", "tenant-b", SCOPE, 1, "Wrong Tenant Supply"),
        ],
    )
    connection.commit()
    providers: list[_RenamedLayoutProvider] = []
    yield connection, providers
    connection.close()


def _bind(
    layout: tuple[sqlite3.Connection, list[_RenamedLayoutProvider]],
    request: AdapterBindingRequest,
) -> BoundExternalAdapter:
    connection, providers = layout

    def factory(req: AdapterBindingRequest) -> _RenamedLayoutProvider:
        provider = _RenamedLayoutProvider(req, connection)
        providers.append(provider)
        return provider

    return bind_external_adapter(request, factory)


def _edge() -> BoundLink:
    return BoundLink(
        source=PRODUCT,
        name="supplier",
        target=SUPPLIER,
        cardinality="one",
        optionality="required",
        visibility="navigable",
        foreign_key="supplier_ref",
        unique_target=False,
    )


def _principal() -> Principal:
    return Principal(
        "buyer-1",
        TENANT,
        frozenset({f"{PRODUCT.identity}.read", f"{SUPPLIER.identity}.read"}),
    )


def _grant(definition: DefinitionKey) -> ReadGrant:
    return ReadGrant("buyer-1", definition, TENANT, (SCOPE,), f"{definition.identity}.read")


def test_bind_query_and_link_over_renamed_layout(
    layout: tuple[sqlite3.Connection, list[_RenamedLayoutProvider]],
) -> None:
    bound = _bind(layout, _request())
    provider = layout[1][0]
    page = query(
        provider=bound,
        principal=_principal(),
        grant=_grant(PRODUCT),
        from_=PRODUCT,
        target=Product,
        order=OrderBy("name"),
        predicate=Comparison("name", "==", "Widget"),
        limit=10,
        count_requested=True,
    )
    assert [(row.key, dict(row.values)) for row in page.rows] == [
        ("P-1", {"name": "Widget", "quantity": 7})
    ]
    assert page.count == 1
    resolved = bound.resolve(cast(VersionedRef[object], page.rows[0].as_ref()), _grant(PRODUCT))
    assert resolved is not None
    assert dict(resolved.values) == {"name": "Widget", "quantity": 7}
    assert provider.fetch_calls == 1
    assert provider.resolve_calls == 1


def test_link_route_executes_through_bound_adapter(
    layout: tuple[sqlite3.Connection, list[_RenamedLayoutProvider]],
) -> None:
    bound = _bind(layout, _request())
    principal = _principal()
    grants = {PRODUCT: _grant(PRODUCT), SUPPLIER: _grant(SUPPLIER)}
    policies = {
        definition: QueryPolicy(
            definition=definition,
            principal=principal.identity,
            tenant=principal.tenant,
            operations=frozenset({"projection"}),
            fields={"projection": frozenset({"name"})},
            revision=f"route-policy-{definition.identity}",
        )
        for definition in (PRODUCT, SUPPLIER)
    }
    result = bound.execute_link_route(
        plan=LinkRoutePlan(PRODUCT, (_edge(),), 1),
        principal=principal,
        grants=grants,
        policies=policies,
        target_type=Supplier,
        authority=_AllowAllAuthority(),
        limits=LinkTraversalLimits(1, 8, 16, 100_000, 10),
    )
    assert [(row.key, dict(row.values)) for row in result.rows] == [
        ("S-1", {"name": "Acme Supply"})
    ]
    assert layout[1][0].route_calls == 1


def test_mapping_drift_refuses_at_bind_before_factory() -> None:
    calls: list[AdapterBindingRequest] = []

    def factory(request: AdapterBindingRequest) -> _QueryOnlyProvider:
        calls.append(request)
        return _QueryOnlyProvider()

    unknown_version = _request(
        resources=(
            _product_resource(DefinitionKey(PRODUCT.identity, "9.9.9")),
            _supplier_resource(),
        )
    )
    with pytest.raises(AdapterMappingRefused):
        bind_external_adapter(unknown_version, factory)

    unmapped_target = _request(resources=(_product_resource(),))
    with pytest.raises(AdapterMappingRefused):
        bind_external_adapter(unmapped_target, factory)
    assert calls == []


def test_capability_selection_refuses_at_bind_before_tasks() -> None:
    calls: list[AdapterBindingRequest] = []

    def factory(request: AdapterBindingRequest) -> _QueryOnlyProvider:
        calls.append(request)
        return _QueryOnlyProvider()

    with pytest.raises(AdapterCapabilityRefused):
        bind_external_adapter(_request(), factory)
    assert len(calls) == 1
    calls.clear()

    link_without_query = _request(capabilities=frozenset({ReadCapability.LINK}))
    with pytest.raises(AdapterCapabilityRefused):
        bind_external_adapter(link_without_query, factory)

    link_without_links = _request(
        resources=(_supplier_resource(),),
        capabilities=frozenset({ReadCapability.QUERY, ReadCapability.LINK}),
    )
    with pytest.raises(AdapterCapabilityRefused):
        bind_external_adapter(link_without_links, factory)
    assert calls == []


def test_unselected_capability_and_unmapped_read_refuse_before_provider(
    layout: tuple[sqlite3.Connection, list[_RenamedLayoutProvider]],
) -> None:
    bound = _bind(layout, _request(capabilities=frozenset({ReadCapability.QUERY})))
    provider = layout[1][0]
    with pytest.raises(AdapterCapabilityRefused):
        bound.execute_link_route(
            plan=LinkRoutePlan(PRODUCT, (_edge(),), 1),
            principal=_principal(),
            grants={PRODUCT: _grant(PRODUCT), SUPPLIER: _grant(SUPPLIER)},
            policies={},
            target_type=Supplier,
            authority=_AllowAllAuthority(),
            limits=LinkTraversalLimits(1, 8, 16, 100_000, 10),
        )
    with pytest.raises(AdapterMappingRefused):
        bound.fetch(
            QueryRequest(
                definition=WAREHOUSE,
                grant=ReadGrant("buyer-1", WAREHOUSE, TENANT, (SCOPE,), "catalog.warehouse.read"),
                predicate=None,
                order=OrderBy("name"),
                after=None,
                limit=5,
                count_requested=False,
                traverse=None,
                cursor_scope="probe",
            )
        )
    assert provider.fetch_calls == 0
    assert provider.route_calls == 0


def test_read_engine_view_exposes_no_writer_surface(
    layout: tuple[sqlite3.Connection, list[_RenamedLayoutProvider]],
) -> None:
    bound = _bind(layout, _request())
    view = bound.read_engine_provider()
    assert set(view.resources) == {PRODUCT.identity, SUPPLIER.identity}
    assert view.resources[PRODUCT.identity].columns == ("name", "quantity")
    assert not hasattr(view, "begin")
    assert not hasattr(view, "fetch")
    assert not hasattr(bound, "begin")
    assert {capability.value for capability in ReadCapability} == {"query", "link"}


def test_read_binding_claims_no_atomic_capability_for_order() -> None:
    deployment = Deployment(
        providers=(Provider("external", "external_read"),),
        enlistments=(Enlistment(PRODUCT.identity, "external", "external-session"),),
    )
    with pytest.raises(MissingCapability):
        bind_action(_published_snapshot(), deployment, PLACE_ORDER)


def test_request_shape_refuses_empty_and_unknown_capabilities() -> None:
    with pytest.raises(InvalidAdapterRequest):
        _request(capabilities=frozenset())
    with pytest.raises(InvalidAdapterRequest):
        _request(
            resources=(_product_resource(), _product_resource()),
            capabilities=frozenset({ReadCapability.QUERY}),
        )


def test_close_is_idempotent_and_refuses_after(
    layout: tuple[sqlite3.Connection, list[_RenamedLayoutProvider]],
) -> None:
    bound = _bind(layout, _request(capabilities=frozenset({ReadCapability.QUERY})))
    provider = layout[1][0]
    bound.close()
    bound.close()
    assert provider.close_calls == 1
    with pytest.raises(AdapterBindingError):
        bound.require(ReadCapability.QUERY)


def test_importing_sdk_pulls_no_optional_driver() -> None:
    code = (
        "import sys; import codology.adapter_sdk; "
        "loaded = [m for m in sys.modules if m.startswith("
        "('codology.adapters.postgres', 'codology.adapters.databricks', "
        "'codology.adapters.sqlite'))]; "
        "assert not loaded, loaded; "
        "assert 'psycopg' not in sys.modules; "
        "assert 'databricks' not in sys.modules"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
