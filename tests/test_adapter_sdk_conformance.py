"""Conformance harness over an author-supplied fake adapter.

The provider below is written by the test author against the published
SDK surface over a renamed physical layout; it does not import, wrap or
otherwise depend on any reference adapter package. The same harness entry
point evaluates a valid mapping, a drifted mapping, a provider missing a
selected capability port, and a profile that simply does not select a
capability — and keeps verified, refused, not evaluated and failed apart.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Protocol, cast

from codology import (
    DefinitionKey,
    ModuleDeclarations,
    Principal,
    ReadGrant,
    link,
    load,
    query,
    snapshot,
)
from codology.adapter_sdk import (
    AdapterBindingRequest,
    AdapterCapabilityRefused,
    AdapterResource,
    BoundExternalAdapter,
    ReadCapability,
)
from codology.adapter_sdk.conformance import (
    CaseResult,
    ConformanceCase,
    ConformanceProfile,
    ConformanceReport,
    ConformanceStatus,
    evaluate_profile,
    run_conformance,
)
from codology.adapters.value_codec import CODEC_REVISION, FieldCodec, StorageProfile, ValueCodec
from codology.declarations import Action, CommitRequirement, Module, ObjectRef, ObjectType
from codology.model.snapshot import Snapshot
from codology.model.value_types import LogicalType
from codology.read.link_graph import BoundLink
from codology.read.link_plan import LinkRoutePlan
from codology.read.link_traversal import LinkTraversalLimits, LinkTraversalObserver
from codology.read.query import (
    Comparison,
    LinkBinding,
    OrderBy,
    QueryPage,
    QueryRequest,
    QueryRow,
    UnsupportedSecureQuery,
    VersionedRef,
    issue_provenance,
    issued_provenance,
)
from codology.read.query_policy import QueryPolicy

PRODUCT = DefinitionKey("catalog.product", "1.0.0")
SUPPLIER = DefinitionKey("catalog.supplier", "1.0.0")
PLACE_ORDER = DefinitionKey("catalog.place_order", "1.0.0")
TENANT = "tenant-a"
SCOPE = "replenishment"
ORACLE = "author physical fixture observer over the renamed layout tables"


class Product(ObjectType):
    identity = PRODUCT.identity
    version = PRODUCT.version
    keyType = "S"

    name: str
    quantity: int


class Supplier(ObjectType):
    identity = SUPPLIER.identity
    version = SUPPLIER.version
    keyType = "S"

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
    exports = (Product, Supplier, PlaceOrder)


def _is_text(value: object) -> bool:
    return isinstance(value, str)


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _snapshot() -> Snapshot:
    return snapshot(link(load(ModuleDeclarations(Catalog, (Product, Supplier, PlaceOrder)))))


def _product_resource(definition: DefinitionKey = PRODUCT) -> AdapterResource:
    codec = ValueCodec(
        definition,
        CODEC_REVISION,
        StorageProfile.SQLITE,
        "stock_item_phys",
        {
            "name": FieldCodec("name", LogicalType.TEXT, _is_text, True, False),
            "quantity": FieldCodec("quantity", LogicalType.INTEGER, _is_int, True, False),
        },
        {"name": "item_label", "quantity": "qty_phys"},
    )
    return AdapterResource(
        codec,
        "item_pk",
        "tnt",
        "scp",
        "rev_no",
        (LinkBinding("supplier", SUPPLIER, "navigable", "supplier_ref_phys"),),
    )


def _supplier_resource() -> AdapterResource:
    codec = ValueCodec(
        SUPPLIER,
        CODEC_REVISION,
        StorageProfile.SQLITE,
        "supplier_phys",
        {"name": FieldCodec("name", LogicalType.TEXT, _is_text, True, False)},
        {"name": "supplier_label"},
    )
    return AdapterResource(codec, "supplier_pk", "tnt", "scp", "rev_no")


def _request(
    resources: tuple[AdapterResource, ...] | None = None,
    capabilities: frozenset[ReadCapability] = frozenset(
        {ReadCapability.QUERY, ReadCapability.LINK}
    ),
) -> AdapterBindingRequest:
    return AdapterBindingRequest(
        _snapshot(),
        resources if resources is not None else (_product_resource(), _supplier_resource()),
        capabilities,
        "author-renamed-layout-v1",
    )


class _AuthorizedRouteRequest(Protocol):
    plan: LinkRoutePlan
    grants: Mapping[DefinitionKey, ReadGrant]


class _AllowAllAuthority:
    def permits_definition(self, definition: DefinitionKey) -> bool:
        return True

    def permits_link(self, source: DefinitionKey, name: str, target: DefinitionKey) -> bool:
        return True


class _AuthorProvider:
    """Author fake: typed reads and one-hop links over the renamed layout."""

    def __init__(self, request: AdapterBindingRequest, connection: sqlite3.Connection) -> None:
        self._by_definition = {resource.definition: resource for resource in request.resources}
        self._connection = connection
        self.fetch_calls = 0
        self.resolve_calls = 0
        self.route_calls = 0
        self.close_calls = 0

    def _row(self, resource: AdapterResource, raw: Mapping[str, object]) -> QueryRow[object]:
        logical = {name: raw[physical] for name, physical in resource.codec.columns.items()}
        return QueryRow.issue(
            resource.definition,
            str(raw[resource.key_column]),
            int(cast(int, raw[resource.revision_column])),
            resource.codec.decode_values(logical),
            provenance=issue_provenance(
                str(raw[resource.tenant_column]), (str(raw[resource.scope_column]),)
            ),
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
                raise UnsupportedSecureQuery("the author fake supports equality predicates only.")
            if request.predicate.field not in resource.codec.fields:
                raise UnsupportedSecureQuery("the fake predicate field is not mapped.")
            expected = resource.codec.encode_value(request.predicate.field, request.predicate.value)
            physical = resource.codec.columns[request.predicate.field]
            rows = [row for row in rows if row[physical] == expected]
        order_physical = resource.codec.columns[request.order.field]
        rows.sort(
            key=lambda row: (str(row[order_physical]), str(row[resource.key_column])),
            reverse=request.order.direction == "desc",
        )
        page = rows[: request.limit]
        return QueryPage(
            tuple(self._row(resource, row) for row in page),
            len(rows) if request.count_requested else None,
            None,
        )

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None:
        self.resolve_calls += 1
        if grant.definition != ref.definition:
            return None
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
                return self._row(resource, row)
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
            self._row(target, row)
            for row in self._select(target, target_grant.tenant, target_grant.scopes)
            if str(row[target.key_column]) in keys
        )

    def close(self) -> None:
        self.close_calls += 1


class _QueryOnlyProvider:
    """Author provider without the link port, for capability mismatch."""

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        raise AssertionError("fetch must not run in this case")

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None:
        raise AssertionError("resolve must not run in this case")


def _layout(tmp_path: Path) -> tuple[sqlite3.Connection, list[_AuthorProvider]]:
    connection = sqlite3.connect(tmp_path / "author-layout.sqlite3")
    connection.execute(
        "CREATE TABLE stock_item_phys (item_pk TEXT, tnt TEXT, scp TEXT, rev_no INTEGER,"
        " supplier_ref_phys TEXT, item_label TEXT, qty_phys INTEGER)"
    )
    connection.execute(
        "CREATE TABLE supplier_phys (supplier_pk TEXT, tnt TEXT, scp TEXT, rev_no INTEGER,"
        " supplier_label TEXT)"
    )
    connection.executemany(
        "INSERT INTO stock_item_phys VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            ("P-1", TENANT, SCOPE, 3, "S-1", "Widget", 7),
            ("P-2", TENANT, SCOPE, 1, "S-1", "Gadget", 2),
            ("P-3", "tenant-b", SCOPE, 1, "S-9", "Widget", 99),
            ("P-4", TENANT, "other-scope", 1, "S-1", "Widget", 5),
        ],
    )
    connection.executemany(
        "INSERT INTO supplier_phys VALUES (?, ?, ?, ?, ?)",
        [
            ("S-1", TENANT, SCOPE, 2, "Acme Supply"),
            ("S-1", "tenant-b", SCOPE, 1, "Wrong Tenant Supply"),
        ],
    )
    connection.commit()
    return connection, []


def _factory(connection: sqlite3.Connection, created: list[_AuthorProvider]):
    def factory(request: AdapterBindingRequest) -> _AuthorProvider:
        provider = _AuthorProvider(request, connection)
        created.append(provider)
        return provider

    return factory


def _principal() -> Principal:
    return Principal(
        "buyer-1",
        TENANT,
        frozenset({f"{PRODUCT.identity}.read", f"{SUPPLIER.identity}.read"}),
    )


def _grant(definition: DefinitionKey, tenant: str = TENANT) -> ReadGrant:
    return ReadGrant("buyer-1", definition, tenant, (SCOPE,), f"{definition.identity}.read")


def _edge() -> BoundLink:
    return BoundLink(
        source=PRODUCT,
        name="supplier",
        target=SUPPLIER,
        cardinality="one",
        optionality="required",
        visibility="navigable",
        foreign_key="supplier_ref_phys",
        unique_target=False,
    )


def _widget_page(bound: BoundExternalAdapter) -> QueryPage[object]:
    return query(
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


def _author_cases(fetch_expected: object = None) -> tuple[ConformanceCase, ...]:
    def fetch_probe(bound: BoundExternalAdapter) -> object:
        page = _widget_page(bound)
        return [(row.key, dict(row.values)) for row in page.rows]

    def resolve_probe(bound: BoundExternalAdapter) -> object:
        page = _widget_page(bound)
        resolved = bound.resolve(page.rows[0].as_ref(), _grant(PRODUCT))
        return None if resolved is None else (resolved.key, dict(resolved.values))

    def resolve_wrong_tenant(bound: BoundExternalAdapter) -> object:
        page = _widget_page(bound)
        return bound.resolve(page.rows[0].as_ref(), _grant(PRODUCT, tenant="tenant-b"))

    def link_probe(bound: BoundExternalAdapter) -> object:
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
        return [(row.key, dict(row.values)) for row in result.rows]

    return (
        ConformanceCase(
            "fetch-widgets",
            ReadCapability.QUERY,
            fetch_probe,
            ORACLE,
            expected=fetch_expected
            if fetch_expected is not None
            else [("P-1", {"name": "Widget", "quantity": 7})],
        ),
        ConformanceCase(
            "resolve-issued-ref",
            ReadCapability.QUERY,
            resolve_probe,
            ORACLE,
            expected=("P-1", {"name": "Widget", "quantity": 7}),
        ),
        ConformanceCase(
            "resolve-wrong-tenant",
            ReadCapability.QUERY,
            resolve_wrong_tenant,
            ORACLE,
            expected=None,
        ),
        ConformanceCase(
            "link-supplier",
            ReadCapability.LINK,
            link_probe,
            ORACLE,
            expected=[("S-1", {"name": "Acme Supply"})],
        ),
    )


def _result(report: ConformanceReport, case: str) -> CaseResult:
    return next(result for result in report.results if result.case == case)


def test_valid_profile_verifies_both_capability_cells(tmp_path: Path) -> None:
    connection, created = _layout(tmp_path)
    # Independent observer anchor: raw physical rows the oracle literals
    # above were chosen from, read without any adapter code.
    observed = connection.execute(
        "SELECT item_pk, item_label, qty_phys FROM stock_item_phys"
        " WHERE tnt = ? AND scp = ? AND item_label = 'Widget'",
        (TENANT, SCOPE),
    ).fetchall()
    assert observed == [("P-1", "Widget", 7)]

    profile = ConformanceProfile(
        "valid-author-layout",
        _request(),
        _factory(connection, created),
        _author_cases(),
    )
    report = evaluate_profile(profile)

    assert report.cell(ReadCapability.QUERY) is ConformanceStatus.VERIFIED
    assert report.cell(ReadCapability.LINK) is ConformanceStatus.VERIFIED
    for name in ("fetch-widgets", "resolve-issued-ref", "resolve-wrong-tenant", "link-supplier"):
        result = _result(report, name)
        assert result.status is ConformanceStatus.VERIFIED
        assert result.oracle == ORACLE
    # Built-in binding probes verified their expected refusals.
    for name in ("bind/mapping-drift", "bind/capability-prerequisite", "bind/provider-capability"):
        result = _result(report, name)
        assert result.status is ConformanceStatus.VERIFIED
        assert "factory_calls=" in result.observed
    assert created, "the valid binding must run the author factory"
    connection.close()


def test_drifted_profile_refuses_bind_and_cases_are_not_evaluated(tmp_path: Path) -> None:
    connection, created = _layout(tmp_path)
    drifted = _request(
        resources=(
            _product_resource(DefinitionKey(PRODUCT.identity, "9.9.9")),
            _supplier_resource(),
        )
    )
    profile = ConformanceProfile(
        "drifted-author-layout",
        drifted,
        _factory(connection, created),
        _author_cases(),
    )
    report = evaluate_profile(profile)

    assert report.cell(ReadCapability.QUERY) is ConformanceStatus.REFUSED
    assert report.cell(ReadCapability.LINK) is ConformanceStatus.REFUSED
    bind_result = _result(report, "bind")
    assert bind_result.status is ConformanceStatus.REFUSED
    assert "AdapterMappingRefused" in bind_result.observed
    assert "factory_calls=0" in bind_result.observed
    for case in _author_cases():
        result = _result(report, case.name)
        assert result.status is ConformanceStatus.NOT_EVALUATED
        assert "not run" in result.observed
    # No probe may call the factory in this run: the main bind, the drift
    # probe and the prerequisite probe all refuse in preflight, and the
    # provider-capability probe is not evaluated because the mapping
    # preflight refuses before its provider check can run.
    assert created == []
    provider_probe = _result(report, "bind/provider-capability")
    assert provider_probe.status is ConformanceStatus.NOT_EVALUATED
    assert "not evaluated" in provider_probe.observed
    # The capability-prerequisite probe is short-circuited the same way:
    # the mapping preflight refuses its (drifted) resources before the
    # LINK-without-QUERY prerequisite is ever checked, so that check was
    # not evaluated — not failed.
    prerequisite_probe = _result(report, "bind/capability-prerequisite")
    assert prerequisite_probe.status is ConformanceStatus.NOT_EVALUATED
    assert "not evaluated" in prerequisite_probe.observed
    assert "AdapterMappingRefused" in prerequisite_probe.observed
    connection.close()


class _ClosableQueryOnlyProvider(_QueryOnlyProvider):
    """Query-only provider recording close, for the bind-failure leak check."""

    def __init__(self) -> None:
        self.close_calls = 0

    def close(self) -> None:
        self.close_calls += 1


def test_provider_missing_link_port_refuses_the_bound_cells(tmp_path: Path) -> None:
    created: list[_ClosableQueryOnlyProvider] = []

    def factory(request: AdapterBindingRequest) -> _ClosableQueryOnlyProvider:
        provider = _ClosableQueryOnlyProvider()
        created.append(provider)
        return provider

    profile = ConformanceProfile(
        "query-only-provider",
        _request(),
        factory,
        _author_cases(),
    )
    report = evaluate_profile(profile)

    assert report.cell(ReadCapability.QUERY) is ConformanceStatus.REFUSED
    assert report.cell(ReadCapability.LINK) is ConformanceStatus.REFUSED
    bind_result = _result(report, "bind")
    assert "AdapterCapabilityRefused" in bind_result.observed
    assert "supports_route" in bind_result.observed
    for case in _author_cases():
        assert _result(report, case.name).status is ConformanceStatus.NOT_EVALUATED
    # The built-in provider probe wraps the same query-only provider and
    # verifies the same refusal at bind level.
    assert _result(report, "bind/provider-capability").status is ConformanceStatus.VERIFIED
    assert created, "bind must run the factory before the port check refuses"
    # Every provider built by a bind that refused after the factory ran —
    # the main bind and the provider probe — is closed by the harness;
    # no bound adapter exists to own them on the failure path.
    assert [provider.close_calls for provider in created] == [1, 1]


def test_query_only_profile_leaves_link_cell_not_evaluated(tmp_path: Path) -> None:
    connection, created = _layout(tmp_path)
    cases = tuple(case for case in _author_cases() if case.capability is ReadCapability.QUERY)
    profile = ConformanceProfile(
        "query-only-author-layout",
        _request(capabilities=frozenset({ReadCapability.QUERY})),
        _factory(connection, created),
        cases,
    )
    report = evaluate_profile(profile)

    assert report.cell(ReadCapability.QUERY) is ConformanceStatus.VERIFIED
    assert report.cell(ReadCapability.LINK) is ConformanceStatus.NOT_EVALUATED
    provider_probe = _result(report, "bind/provider-capability")
    assert provider_probe.status is ConformanceStatus.NOT_EVALUATED
    assert "not run" in provider_probe.observed
    connection.close()


def test_unselected_link_refusal_case_is_verified_not_not_evaluated(tmp_path: Path) -> None:
    connection, created = _layout(tmp_path)

    def require_link(bound: BoundExternalAdapter) -> object:
        return bound.require(ReadCapability.LINK)

    cases = (
        ConformanceCase(
            "link-requires-selection",
            ReadCapability.LINK,
            require_link,
            ORACLE,
            expect_refusal=AdapterCapabilityRefused,
        ),
    )
    profile = ConformanceProfile(
        "query-only-with-link-refusal-case",
        _request(capabilities=frozenset({ReadCapability.QUERY})),
        _factory(connection, created),
        cases,
    )
    report = evaluate_profile(profile)

    result = _result(report, "link-requires-selection")
    assert result.status is ConformanceStatus.VERIFIED
    assert "AdapterCapabilityRefused" in result.observed
    assert report.cell(ReadCapability.LINK) is ConformanceStatus.VERIFIED
    connection.close()


def test_wrong_oracle_expectation_fails_instead_of_verifying(tmp_path: Path) -> None:
    connection, created = _layout(tmp_path)
    profile = ConformanceProfile(
        "valid-layout-wrong-expectation",
        _request(),
        _factory(connection, created),
        _author_cases(fetch_expected=[("P-9", {"name": "Nope", "quantity": 0})]),
    )
    report = evaluate_profile(profile)

    fetch_result = _result(report, "fetch-widgets")
    assert fetch_result.status is ConformanceStatus.FAILED
    assert "P-1" in fetch_result.observed
    assert report.cell(ReadCapability.QUERY) is ConformanceStatus.FAILED
    assert report.cell(ReadCapability.LINK) is ConformanceStatus.VERIFIED
    connection.close()


def test_same_harness_distinguishes_profiles_in_one_matrix(tmp_path: Path) -> None:
    connection, created = _layout(tmp_path)
    query_cases = tuple(case for case in _author_cases() if case.capability is ReadCapability.QUERY)
    profiles = (
        ConformanceProfile(
            "matrix-valid", _request(), _factory(connection, created), _author_cases()
        ),
        ConformanceProfile(
            "matrix-drifted",
            _request(
                resources=(
                    _product_resource(DefinitionKey(PRODUCT.identity, "9.9.9")),
                    _supplier_resource(),
                )
            ),
            _factory(connection, created),
            _author_cases(),
        ),
        ConformanceProfile(
            "matrix-query-only",
            _request(capabilities=frozenset({ReadCapability.QUERY})),
            _factory(connection, created),
            query_cases,
        ),
    )
    reports = run_conformance(profiles)

    assert [
        (report.profile, report.cell(ReadCapability.QUERY), report.cell(ReadCapability.LINK))
        for report in reports
    ] == [
        ("matrix-valid", ConformanceStatus.VERIFIED, ConformanceStatus.VERIFIED),
        ("matrix-drifted", ConformanceStatus.REFUSED, ConformanceStatus.REFUSED),
        ("matrix-query-only", ConformanceStatus.VERIFIED, ConformanceStatus.NOT_EVALUATED),
    ]
    as_json = json.dumps([report.to_dict() for report in reports])
    assert '"query": "verified"' in as_json
    assert '"link": "not evaluated"' in as_json
    assert '"link": "refused"' in as_json
    connection.close()


def test_importing_harness_pulls_no_backend_or_reference_adapter() -> None:
    code = (
        "import sys; import codology.adapter_sdk.conformance; "
        "loaded = [m for m in sys.modules if m.startswith("
        "('codology.adapters.postgres', 'codology.adapters.databricks', "
        "'codology.adapters.sqlite', 'replenishment_reference_adapter', 'examples'))]; "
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
