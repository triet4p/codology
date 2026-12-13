"""No partial set ever escapes a governed read: integrated counterproofs.

The same expanded fixture source is read through three governed surfaces —
the typed product query, the declared Link hops, and the pinned Interface
head set. On each surface a granted request returns the whole authorized
set (checked against an independent read-only SQL observer over the same
file), while a refused request returns no rows, count, cursor or blocked
identifiers at all:

- a predicate field or the projection operation missing from policy;
- a cursor continued after the principal permission was revoked, after
  the policy was narrowed between pages, under a different query, or
  issued by a different read surface;
- a Link hop whose target permission was revoked between traversals of
  the very same issued source rows;
- one pinned head-set member whose live permission is revoked between
  requests.

Refusals happen before the provider is called (fetch counters stay put),
and a logical dump of every table through a read-only observer connection
proves the read paths never mutate the source file.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from typing import cast

import pytest

from codology.adapters.sqlite.link_execution import LinkExecutionRejected
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.sqlite.set_read import (
    SetReadTableBinding,
    SQLiteSetReadBinding,
    SQLiteSetReadDriver,
)
from codology.errors import CodologyError, ErrorCode
from codology.host.authority.login import LoginIdentity
from codology.host.authority.policy import HostPolicyAuthority
from codology.host.authority.session import SessionRegistry
from codology.host.authority.store import AuthorityStore
from codology.host.read.authority import HostReadAuthority, HostReadResource
from codology.host.read.set_read_gate import SetReadHost
from codology.host.read.set_read_query import PinnedSetReadQuery
from codology.model.read_manifest import PinnedReadManifest, pin_read_manifest
from codology.model.snapshot import DefinitionKey
from codology.read.query import (
    AnyOf,
    Comparison,
    InvalidCursor,
    OrderBy,
    Principal,
    QueryPage,
    QueryPolicy,
    QueryPredicate,
    QueryRequest,
    QueryRow,
    ReadDenied,
    query,
)
from codology.read.set_read_compare import ExactStringComparator
from codology.read.set_read_contract import (
    AdmittedSetRead,
    SetBounds,
    SetFieldBinding,
    SetMemberBinding,
    SetReadCapability,
    SetReadDeployment,
    SetReadRequest,
)
from examples.replenishment.binding import (
    READER_IDENTITY,
    TENANT,
    FixtureWiring,
    bind,
    read_permission,
)
from examples.replenishment.expanded_fixture import create_expanded_fixture_database
from examples.replenishment.model import (
    PRODUCT,
    SUPPLIER,
    SUPPLY_HEAD,
    SUPPLY_HEADS,
    WAREHOUSE,
    Product,
    link_model,
)

SCOPE = "lab"
SUBJECT = "head-reader"
CHILD = "child-no-partial"
CHANNEL = "pipe-no-partial"
PIN_REFERENCE = "supply-heads-pin"
MEMBERS = (WAREHOUSE, SUPPLIER)
_OPERATIONS = frozenset({"projection", "predicate", "order", "count", "cursor"})
_HEAD_POLICY: Mapping[str, tuple[str, ...]] = {
    "projection": ("name",),
    "predicate": ("name",),
    "order": ("name",),
}
_ALL_CAPABILITIES = tuple(sorted(SetReadCapability, key=lambda item: item.value))


def _observed(database: Path, sql: str) -> tuple[tuple[str, ...], ...]:
    with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as conn:
        return tuple(cast("tuple[str, ...]", tuple(row)) for row in conn.execute(sql))


def _logical_dump(database: Path) -> tuple[tuple[str, tuple[tuple[object, ...], ...]], ...]:
    """Every table's rows through a read-only connection, for mutation checks."""
    with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as conn:
        tables = tuple(
            cast(str, row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
                " AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        )
        return tuple(
            (
                table,
                tuple(
                    sorted(
                        (tuple(row) for row in conn.execute(f'SELECT * FROM "{table}"')),
                        key=repr,
                    )
                ),
            )
            for table in tables
        )


class _CountingTypedProvider:
    """Delegate to the real typed provider while counting fetches."""

    def __init__(self, inner: SQLiteProvider) -> None:
        self._inner = inner
        self.calls = 0

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        self.calls += 1
        return self._inner.fetch(request)

    def codec_for(self, definition: DefinitionKey) -> object:
        method = getattr(self._inner, "codec_for", None)
        return None if method is None else method(definition)

    def query_binding_fingerprint(self, definition: DefinitionKey) -> object:
        method = getattr(self._inner, "query_binding_fingerprint", None)
        return None if method is None else method(definition)


class _CountingLinkProvider:
    """Delegate to the real provider while counting link-edge fetches."""

    def __init__(self, inner: SQLiteProvider) -> None:
        self._inner = inner
        self.calls = 0

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        self.calls += 1
        return self._inner.fetch(request)

    def storage_binding(self, definition: DefinitionKey) -> object:
        method = getattr(self._inner, "storage_binding", None)
        return None if method is None else method(definition)

    def codec_for(self, definition: DefinitionKey) -> object:
        method = getattr(self._inner, "codec_for", None)
        return None if method is None else method(definition)

    def query_binding_fingerprint(self, definition: DefinitionKey) -> object:
        method = getattr(self._inner, "query_binding_fingerprint", None)
        return None if method is None else method(definition)


def _wiring(tmp_path: Path) -> tuple[Path, FixtureWiring]:
    database = create_expanded_fixture_database(tmp_path / "inventory-expanded.sqlite")
    return database, bind(database)


def _keys(page: QueryPage[object]) -> tuple[str, ...]:
    return tuple(row.key for row in page.rows)


def _policy(
    *,
    predicate_fields: tuple[str, ...] = (),
    projection_fields: tuple[str, ...] = ("name", "on_hand", "warehouse_id", "supplier_id"),
    order_fields: tuple[str, ...] = ("id", "on_hand"),
    operations: frozenset[str] = _OPERATIONS,
    revision: str = "policy-1",
) -> QueryPolicy:
    return QueryPolicy(
        PRODUCT,
        READER_IDENTITY,
        TENANT,
        operations,
        {
            "projection": frozenset(projection_fields),
            "predicate": frozenset(predicate_fields),
            "order": frozenset(order_fields),
        },
        revision,
    )


def _typed(
    wiring: FixtureWiring,
    provider: object,
    *,
    predicate: QueryPredicate | None = None,
    order: OrderBy | None = None,
    cursor: str | None = None,
    limit: int = 20,
    count_requested: bool = False,
    policy: QueryPolicy | None = None,
    principal: Principal | None = None,
) -> QueryPage[object]:
    return query(
        provider=provider,  # type: ignore[arg-type]
        principal=wiring.principal if principal is None else principal,
        grant=wiring.grants[PRODUCT],
        from_=PRODUCT,
        target=Product,
        order=OrderBy("id") if order is None else order,
        predicate=predicate,
        cursor=cursor,
        limit=limit,
        count_requested=count_requested,
        policy=policy,
    )


def _refused_typed(call: Callable[[], object]) -> ReadDenied:
    with pytest.raises(ReadDenied) as caught:
        call()
    return caught.value


def test_revoke_between_pages_refuses_continuation_without_fetch(tmp_path: Path) -> None:
    database, wiring = _wiring(tmp_path)
    before = _logical_dump(database)
    counting = _CountingTypedProvider(wiring.provider)
    predicate = AnyOf(
        (
            Comparison("warehouse_id", "==", "warehouse-3"),
            Comparison("supplier_id", "==", "supplier-3"),
        )
    )
    policy = _policy(predicate_fields=("warehouse_id", "supplier_id"))

    page1 = _typed(
        wiring, counting, predicate=predicate, policy=policy, limit=2, count_requested=True
    )
    assert _keys(page1) == ("product-5", "product-6")
    assert page1.count == 4
    assert page1.next_cursor is not None
    assert counting.calls == 1
    # The observer over the same file sees the same complete filtered set,
    # including the other-tenant and audit-scope rows the grant excludes.
    assert _observed(
        database,
        "SELECT id FROM products WHERE tenant = 'lab' AND scope = 'lab'"
        " AND (warehouse_id = 'warehouse-3' OR supplier_id = 'supplier-3') ORDER BY id",
    ) == tuple((key,) for key in ("product-5", "product-6", "product-7", "product-9"))

    # Revoke the product read between pages: the previously issued cursor
    # authorizes nothing on its own, and no fetch happens.
    revoked = Principal(
        READER_IDENTITY,
        TENANT,
        frozenset({read_permission(WAREHOUSE), read_permission(SUPPLIER)}),
    )
    refusal = _refused_typed(
        lambda: _typed(
            wiring,
            counting,
            predicate=predicate,
            policy=policy,
            principal=revoked,
            limit=2,
            count_requested=True,
            cursor=page1.next_cursor,
        )
    )
    assert counting.calls == 1
    assert "product-7" not in str(refusal)
    assert "product-9" not in str(refusal)

    # Narrow the policy between pages under the same revision label: the
    # dropped predicate field refuses the continuation before any fetch.
    narrowed = _policy(predicate_fields=("warehouse_id",))
    refusal = _refused_typed(
        lambda: _typed(
            wiring,
            counting,
            predicate=predicate,
            policy=narrowed,
            limit=2,
            count_requested=True,
            cursor=page1.next_cursor,
        )
    )
    assert counting.calls == 1
    assert "product-7" not in str(refusal)

    # The refusals consumed nothing: the original authorized context still
    # continues to the exact second page.
    page2 = _typed(
        wiring,
        counting,
        predicate=predicate,
        policy=policy,
        limit=2,
        count_requested=True,
        cursor=page1.next_cursor,
    )
    assert _keys(page2) == ("product-7", "product-9")
    assert page2.count == 4
    assert page2.next_cursor is None
    assert counting.calls == 2
    assert _logical_dump(database) == before


def test_filter_and_projection_denials_return_no_partial_page(tmp_path: Path) -> None:
    database, wiring = _wiring(tmp_path)
    before = _logical_dump(database)
    counting = _CountingTypedProvider(wiring.provider)
    predicate = Comparison("warehouse_id", "==", "warehouse-3")
    granted = _policy(predicate_fields=("warehouse_id",))

    page = _typed(wiring, counting, predicate=predicate, policy=granted, count_requested=True)
    observed_keys = tuple(
        row[0]
        for row in _observed(
            database,
            "SELECT id FROM products WHERE tenant = 'lab' AND scope = 'lab'"
            " AND warehouse_id = 'warehouse-3' ORDER BY id",
        )
    )
    assert _keys(page) == observed_keys == ("product-5", "product-6", "product-9")
    assert page.count == 3
    assert counting.calls == 1

    # Same source, same predicate: a policy without the filter field
    # refuses the whole request before the provider is called.
    refusal = _refused_typed(
        lambda: _typed(
            wiring,
            counting,
            predicate=predicate,
            policy=_policy(predicate_fields=("on_hand",)),
            count_requested=True,
        )
    )
    assert counting.calls == 1
    assert "product-5" not in str(refusal)

    # A policy without the projection operation refuses just as wholly.
    refusal = _refused_typed(
        lambda: _typed(
            wiring,
            counting,
            predicate=predicate,
            policy=_policy(
                predicate_fields=("warehouse_id",),
                operations=_OPERATIONS - {"projection"},
            ),
            count_requested=True,
        )
    )
    assert counting.calls == 1
    assert "product-6" not in str(refusal)

    # A granted request matching nothing is a complete empty page, which
    # stays distinct from every refusal above.
    empty = _typed(
        wiring,
        counting,
        predicate=Comparison("on_hand", ">", 1000),
        policy=_policy(predicate_fields=("on_hand",)),
        count_requested=True,
    )
    assert empty.rows == ()
    assert empty.count == 0
    assert empty.next_cursor is None
    assert counting.calls == 2
    assert _logical_dump(database) == before


def _needs(wiring: FixtureWiring) -> tuple[QueryRow[Product], ...]:
    """The replenishment-needing set in oracle filter order, from issued rows."""
    page = wiring.query_products(order=OrderBy("on_hand"), limit=20)
    needs = tuple(
        row
        for row in page.rows
        if cast(int, row.values["on_hand"]) < cast(int, row.values["target_stock"])
    )
    assert tuple(row.key for row in needs) == (
        "product-6",
        "product-1",
        "product-3",
        "product-4",
    )
    return needs


def _mapping(result: object) -> tuple[tuple[str, str], ...]:
    by_product = cast(Mapping[str, QueryRow[object]], result.by_product)  # type: ignore[attr-defined]
    return tuple((key, row.key) for key, row in by_product.items())


def test_hop_revoke_between_traversals_refuses_whole_set_same_sources(tmp_path: Path) -> None:
    database, wiring = _wiring(tmp_path)
    before = _logical_dump(database)
    sources = _needs(wiring)
    warehouse_path = _observed(
        database,
        "SELECT p.id, w.id FROM products AS p"
        " JOIN warehouses AS w ON w.tenant = p.tenant AND w.id = p.warehouse_id"
        " WHERE p.tenant = 'lab' AND p.scope = 'lab' AND p.on_hand < p.target_stock"
        " ORDER BY p.on_hand ASC, p.id ASC",
    )
    supplier_path = _observed(
        database,
        "SELECT p.id, s.id FROM products AS p"
        " JOIN suppliers AS s ON s.tenant = p.tenant AND s.id = p.supplier_id"
        " WHERE p.tenant = 'lab' AND p.scope = 'lab' AND p.on_hand < p.target_stock"
        " ORDER BY p.on_hand ASC, p.id ASC",
    )

    granted = wiring.warehouses_of(sources)
    assert _mapping(granted) == warehouse_path
    assert _mapping(wiring.suppliers_of(sources)) == supplier_path

    # With a counting provider the granted hop fetches its targets; after
    # revoking only the warehouse read, the same sources refuse the whole
    # hop before any target fetch, with no blocked identifier leaked.
    link_counting = _CountingLinkProvider(wiring.provider)
    counted = replace(wiring, provider=cast(SQLiteProvider, link_counting))
    assert _mapping(counted.warehouses_of(sources)) == warehouse_path
    granted_calls = link_counting.calls
    assert granted_calls > 0

    revoked_principal = Principal(
        READER_IDENTITY,
        TENANT,
        frozenset({read_permission(PRODUCT), read_permission(SUPPLIER)}),
    )
    revoked = replace(wiring, principal=revoked_principal)
    with pytest.raises(LinkExecutionRejected) as caught:
        replace(counted, principal=revoked_principal).warehouses_of(sources)
    assert link_counting.calls == granted_calls
    assert "warehouse-3" not in str(caught.value)
    assert "North Warehouse" not in str(caught.value)

    # The revoke is hop-specific, not partial: the supplier hop over the
    # same sources still returns its whole mapping, and the original
    # wiring still traverses the same sources whole.
    assert _mapping(revoked.suppliers_of(sources)) == supplier_path
    assert _mapping(wiring.warehouses_of(sources)) == warehouse_path
    assert _logical_dump(database) == before


class _CountingSetProvider:
    """Count pinned-set fetches; a refusal must leave the count unchanged."""

    def __init__(self, inner: SQLiteSetReadDriver) -> None:
        self.inner = inner
        self.calls = 0

    def fetch(self, request: AdmittedSetRead) -> QueryPage[object]:
        self.calls += 1
        return self.inner.fetch(request)


class _Catalog:
    def __init__(self, manifest: PinnedReadManifest) -> None:
        self._manifest = manifest

    def find(self, reference: str) -> PinnedReadManifest | None:
        return self._manifest if reference == PIN_REFERENCE else None


@dataclass(slots=True)
class _SetCase:
    database: Path
    connection: sqlite3.Connection
    authority: AuthorityStore
    provider: _CountingSetProvider
    query: PinnedSetReadQuery


def _set_case(root: Path) -> _SetCase:
    root.mkdir(parents=True, exist_ok=True)
    authority = AuthorityStore(root / "authority.sqlite3")
    authority.initialize()
    authority.create_account(
        SUBJECT, SUBJECT + "@example.test", actor="operator", credential_hash="hash"
    )
    authority.create_tenant(TENANT, "Lab tenant", actor="operator")
    authority.add_membership(SUBJECT, TENANT, actor="operator")
    for definition in MEMBERS:
        authority.grant_permission(
            SUBJECT, TENANT, "query", definition.identity, "read", SCOPE, actor="operator"
        )
        for operation in ("projection", "predicate", "order"):
            authority.grant_permission(
                SUBJECT, TENANT, operation, definition.identity, operation, SCOPE, actor="operator"
            )
            for field in _HEAD_POLICY[operation]:
                authority.grant_permission(
                    SUBJECT, TENANT, operation, definition.identity, field, SCOPE, actor="operator"
                )
        authority.grant_permission(
            SUBJECT, TENANT, "count", definition.identity, "count", SCOPE, actor="operator"
        )
        authority.grant_permission(
            SUBJECT, TENANT, "cursor", definition.identity, "cursor", SCOPE, actor="operator"
        )

    registry = SessionRegistry(authority)
    ticket = registry.open(LoginIdentity(SUBJECT, 1), tenant=TENANT, child=CHILD, channel=CHANNEL)
    resources = tuple(
        HostReadResource(
            definition, f"{definition.identity}.read", (SCOPE,), _OPERATIONS, _HEAD_POLICY
        )
        for definition in MEMBERS
    )
    host = SetReadHost.bind(
        HostReadAuthority(resources, ()),
        HostPolicyAuthority(registry),
        ticket,
        child=CHILD,
        channel=CHANNEL,
    )
    linked = link_model()
    fields = {"name": SetFieldBinding("name", str, None, ExactStringComparator())}
    deployment = SetReadDeployment(
        SUPPLY_HEAD,
        tuple(
            SetMemberBinding.seal(
                definition=definition,
                contract=SUPPLY_HEAD,
                fields=fields,
                bounds=SetBounds(50),
                capabilities=_ALL_CAPABILITIES,
            )
            for definition in MEMBERS
        ),
    )
    tables = tuple(
        SetReadTableBinding.seal(
            definition=definition,
            member_binding=cast(SetMemberBinding, deployment.member(definition)),
            table="warehouses" if definition == WAREHOUSE else "suppliers",
            key_column="id",
            version_column="version",
            tenant_column="tenant",
            scope_column="scope",
        )
        for definition in MEMBERS
    )
    database = create_expanded_fixture_database(root / "inventory-expanded.sqlite")
    connection = sqlite3.connect(database, isolation_level=None)
    provider = _CountingSetProvider(
        SQLiteSetReadDriver(
            database=database,
            connection=connection,
            binding=SQLiteSetReadBinding.seal(tables, max_steps=1_000_000),
        )
    )
    pinned = PinnedSetReadQuery(
        host=host,
        reference=PIN_REFERENCE,
        expected_root=SUPPLY_HEADS,
        catalog=_Catalog(pin_read_manifest(linked, SUPPLY_HEADS)),
        deployments=linked,
        deployment=deployment,
        provider=provider,
    )
    return _SetCase(database, connection, authority, provider, pinned)


def _refused_set(call: Callable[[], object]) -> CodologyError:
    with pytest.raises(CodologyError) as caught:
        call()
    return caught.value


def test_member_revoke_and_foreign_cursors_refuse_whole_pinned_set(tmp_path: Path) -> None:
    case = _set_case(tmp_path)
    try:
        before = _logical_dump(case.database)
        request = SetReadRequest(
            projection=("name",),
            order=OrderBy("name", "asc"),
            predicate=None,
            limit=2,
            count_requested=True,
        )
        page1 = case.query.query(request)
        assert [(row.definition, row.key, row.values["name"]) for row in page1.rows] == [
            (SUPPLIER, "supplier-1", "Acme Supply Co."),
            (WAREHOUSE, "warehouse-1", "Central Warehouse"),
        ]
        assert page1.count == 6
        assert page1.next_cursor is not None
        assert case.provider.calls == 1
        # Observer over the same file: six lab/lab heads, although eight
        # rows exist before the tenant scope is applied.
        lab_heads = _observed(
            case.database,
            "SELECT id, name FROM warehouses WHERE tenant = 'lab' AND scope = 'lab'"
            " UNION ALL"
            " SELECT id, name FROM suppliers WHERE tenant = 'lab' AND scope = 'lab'"
            " ORDER BY name",
        )
        assert len(lab_heads) == 6
        assert tuple(
            int(row[0])
            for row in _observed(
                case.database,
                "SELECT count(*) FROM warehouses UNION ALL SELECT count(*) FROM suppliers",
            )
        ) == (4, 4)

        # A cursor from a differently limited request belongs to another
        # query: the whole continuation refuses before any further fetch.
        refusal = _refused_set(
            lambda: case.query.query(replace(request, limit=3, cursor=page1.next_cursor))
        )
        assert refusal.code is ErrorCode.UNAVAILABLE
        assert case.provider.calls == 1
        assert "supplier-2" not in str(refusal)

        # A cursor issued by the typed product query is foreign here.
        wiring = bind(case.database)
        typed_page = wiring.query_products(limit=2)
        assert typed_page.next_cursor is not None
        refusal = _refused_set(
            lambda: case.query.query(replace(request, cursor=typed_page.next_cursor))
        )
        assert refusal.code is ErrorCode.UNAVAILABLE
        assert case.provider.calls == 1

        # And the pinned head cursor is foreign to the typed product query.
        counting_typed = _CountingTypedProvider(wiring.provider)
        with pytest.raises(InvalidCursor):
            _typed(wiring, counting_typed, cursor=page1.next_cursor, limit=2)
        assert counting_typed.calls == 0

        # Revoke one declared member between requests: the identical fresh
        # request and the previously valid continuation both refuse whole,
        # before fetch, without naming the blocked member's rows.
        case.authority.revoke_permission(
            SUBJECT, TENANT, "query", SUPPLIER.identity, "read", SCOPE, actor="operator"
        )
        refusal = _refused_set(lambda: case.query.query(request))
        assert refusal.code is ErrorCode.DENIED
        assert case.provider.calls == 1
        assert "supplier-1" not in str(refusal)
        assert "Acme" not in str(refusal)

        refusal = _refused_set(lambda: case.query.query(replace(request, cursor=page1.next_cursor)))
        assert refusal.code is ErrorCode.DENIED
        assert case.provider.calls == 1
        assert _logical_dump(case.database) == before
    finally:
        case.connection.close()
