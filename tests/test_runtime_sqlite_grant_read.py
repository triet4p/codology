"""Grant and scope read protection on the file-backed SQLite profile.

One Replenishment declaration set, binding and SQLite file is read through the
governed query and Link traversal paths while host policy authority mints
narrow principals and read grants from live sessions. A caller holding the
right grant and scope reads and traverses records; a caller with a missing
grant or another scope is refused without record data in the result or the
exception rendering. A refusal is a distinct outcome from a genuinely absent
key, declaration and mapping metadata never substitute for a live grant, and
traversal from an in-scope row never exposes an out-of-scope target.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from types import MappingProxyType

import pytest

from codology.adapters.sqlite.link_execution import LinkExecutionRejected, LinkStateCorruption
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.host.authority.login import LoginIdentity
from codology.host.authority.policy import (
    HostPolicyAuthority,
    OperationTarget,
    PermissionClaim,
    PolicyRefused,
)
from codology.host.authority.session import HostSession, SessionRegistry
from codology.host.authority.store import AuthorityStore
from codology.model.snapshot import DefinitionKey
from codology.read.query import (
    Comparison,
    OrderBy,
    Principal,
    QueryPage,
    QueryRequest,
    ReadDenied,
    ReadGrant,
    query,
)
from codology.read.query_policy import QueryPolicy
from examples.replenishment.binding import (
    SCOPE,
    TENANT,
    FixtureWiring,
    LabAuthority,
    bind,
    read_permission,
)
from examples.replenishment.fixture import create_fixture_database
from examples.replenishment.model import (
    PRODUCT,
    SUPPLIER,
    WAREHOUSE,
    Product,
    Warehouse,
)
from examples.replenishment.read import read_inventory_from_wiring

SUBJECT = "grant-reader"
MISSING_SUBJECT = "grantless-reader"
WRONG_SCOPE_SUBJECT = "other-scope-reader"
OTHER_SCOPE = "other-scope"
CHILD = "child-grant-read"
CHANNEL = "pipe-grant-read"
UNIFORM_POLICY_REFUSAL = "host policy did not authorize this operation"
IN_SCOPE_LINK_PRODUCT = "In Scope Link Product"
OUT_OF_SCOPE_WAREHOUSE = "CANARY-OUT-OF-SCOPE-WAREHOUSE"
OUT_OF_SCOPE_SUPPLIER = "CANARY-OUT-OF-SCOPE-SUPPLIER"
OUT_OF_SCOPE_PRODUCT = "CANARY-OUT-OF-SCOPE-PRODUCT"
_RECORD_CANARIES = (
    "Sample Widget",
    "Sample Gadget",
    IN_SCOPE_LINK_PRODUCT,
    "Central Warehouse",
    "Acme Supply Co.",
    "product-1",
    "product-2",
    "product-3",
    "product-4",
    "warehouse-1",
    "warehouse-2",
    "supplier-1",
    "supplier-2",
    OUT_OF_SCOPE_WAREHOUSE,
    OUT_OF_SCOPE_SUPPLIER,
    OUT_OF_SCOPE_PRODUCT,
)
_GRANTED_DEFINITIONS = (PRODUCT, WAREHOUSE, SUPPLIER)


@dataclass(frozen=True, slots=True)
class _HostWorld:
    """Authority store, sessions and live policy authority for one test."""

    store: AuthorityStore
    sessions: SessionRegistry
    policy: HostPolicyAuthority


class _ProbeProvider(SQLiteProvider):
    """SQLite provider that counts every fetch request it receives."""

    def __init__(self, inner: SQLiteProvider) -> None:
        super().__init__(
            inner.database,
            inner.session,
            tuple(inner.resources.values()),
            timeout=inner.timeout,
        )
        self.fetches = 0

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        self.fetches += 1
        return super().fetch(request)


def _assert_no_record_data(rendered: object) -> None:
    """A refusal or empty result must never render record or key data."""
    text = f"{rendered!r} {rendered}"
    for canary in _RECORD_CANARIES:
        assert canary not in text, f"refusal rendered record data {canary!r}"


def _database(root: Path) -> Path:
    """Seed the lab fixture plus one out-of-scope target set and product."""
    database = create_fixture_database(root / "replenishment.sqlite")
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(
            "INSERT INTO warehouses (id, tenant, scope, name, version) VALUES (?, ?, ?, ?, ?)",
            ("warehouse-2", TENANT, OTHER_SCOPE, OUT_OF_SCOPE_WAREHOUSE, 1),
        )
        connection.execute(
            "INSERT INTO suppliers (id, tenant, scope, name, version) VALUES (?, ?, ?, ?, ?)",
            ("supplier-2", TENANT, OTHER_SCOPE, OUT_OF_SCOPE_SUPPLIER, 1),
        )
        connection.executemany(
            "INSERT INTO products "
            "(id, tenant, scope, name, warehouse_id, supplier_id, on_hand, "
            "reserved_stock, target_stock, version) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    "product-3",
                    TENANT,
                    SCOPE,
                    IN_SCOPE_LINK_PRODUCT,
                    "warehouse-2",
                    "supplier-2",
                    1,
                    0,
                    5,
                    1,
                ),
                (
                    "product-4",
                    TENANT,
                    OTHER_SCOPE,
                    OUT_OF_SCOPE_PRODUCT,
                    "warehouse-2",
                    "supplier-2",
                    7,
                    0,
                    10,
                    1,
                ),
            ],
        )
        connection.commit()
    return database


def _host_world(root: Path) -> _HostWorld:
    """Provision three subjects: fully granted, grantless and other-scope only."""
    store = AuthorityStore(root / "authority.sqlite3")
    store.initialize()
    store.create_tenant(TENANT, "Lab", actor="operator")
    for subject, login in (
        (SUBJECT, "grant-reader@example.test"),
        (MISSING_SUBJECT, "grantless-reader@example.test"),
        (WRONG_SCOPE_SUBJECT, "wrong-scope-reader@example.test"),
    ):
        store.create_account(subject, login, actor="operator", credential_hash="hash-v1")
        store.add_membership(subject, TENANT, actor="operator")
    for definition in _GRANTED_DEFINITIONS:
        store.grant_permission(
            SUBJECT, TENANT, "query", definition.identity, "read", SCOPE, actor="operator"
        )
        store.grant_permission(
            WRONG_SCOPE_SUBJECT,
            TENANT,
            "query",
            definition.identity,
            "read",
            OTHER_SCOPE,
            actor="operator",
        )
    sessions = SessionRegistry(store)
    return _HostWorld(store, sessions, HostPolicyAuthority(sessions))


def _open(sessions: SessionRegistry, subject: str) -> HostSession:
    return sessions.open(LoginIdentity(subject, 1), tenant=TENANT, child=CHILD, channel=CHANNEL)


def _read_target(
    definition: DefinitionKey, *, scopes: tuple[str, ...] = (SCOPE,)
) -> OperationTarget:
    return OperationTarget(
        operation="query",
        definition=definition,
        claims=(PermissionClaim(definition.identity, "read", read_permission(definition)),),
        scopes=scopes,
    )


def _authorized_access(
    policy: HostPolicyAuthority,
    ticket: HostSession,
    definitions: tuple[DefinitionKey, ...],
    *,
    scopes: tuple[str, ...] = (SCOPE,),
) -> tuple[Principal, dict[DefinitionKey, ReadGrant]]:
    decisions = tuple(
        policy.authorize(
            ticket,
            child=CHILD,
            channel=CHANNEL,
            target=_read_target(definition, scopes=scopes),
        )
        for definition in definitions
    )
    first = decisions[0]
    permissions = frozenset(
        permission for decision in decisions for permission in decision.principal.permissions
    )
    principal = Principal(first.principal.identity, first.principal.tenant, permissions)
    grants = {decision.read_grant.definition: decision.read_grant for decision in decisions}
    return principal, grants


def _scoped_wiring(
    wiring: FixtureWiring,
    principal: Principal,
    grants: Mapping[DefinitionKey, ReadGrant],
) -> FixtureWiring:
    return replace(wiring, principal=principal, grants=MappingProxyType(dict(grants)))


def _query_product(
    provider: SQLiteProvider,
    principal: Principal,
    grant: ReadGrant,
    key: str,
    *,
    policy: QueryPolicy | None = None,
) -> QueryPage[Product]:
    return query(
        provider=provider,
        principal=principal,
        grant=grant,
        from_=PRODUCT,
        target=Product,
        order=OrderBy("id"),
        predicate=Comparison("id", "==", key),
        policy=policy,
    )


def test_in_scope_session_reads_and_traverses_bound_records(tmp_path: Path) -> None:
    database = _database(tmp_path)
    wiring = bind(database)
    world = _host_world(tmp_path)
    ticket = _open(world.sessions, SUBJECT)
    principal, grants = _authorized_access(world.policy, ticket, _GRANTED_DEFINITIONS)

    assert principal.identity == SUBJECT
    assert principal.tenant == TENANT
    assert principal.permissions == frozenset(
        read_permission(definition) for definition in _GRANTED_DEFINITIONS
    )
    assert {definition: grant.scopes for definition, grant in grants.items()} == {
        PRODUCT: (SCOPE,),
        WAREHOUSE: (SCOPE,),
        SUPPLIER: (SCOPE,),
    }

    scoped = _scoped_wiring(wiring, principal, grants)
    page = scoped.read_products()
    assert tuple(row.key for row in page.rows) == ("product-1", "product-2", "product-3")
    assert OUT_OF_SCOPE_PRODUCT not in repr(page)

    product = scoped.read_product("product-1")
    assert product.values["name"] == "Sample Widget"
    assert product.values["on_hand"] == 3
    assert product.values["target_stock"] == 10
    warehouse = scoped.warehouse_of(product)
    supplier = scoped.supplier_of(product)
    assert (warehouse.key, warehouse.values["name"]) == ("warehouse-1", "Central Warehouse")
    assert (supplier.key, supplier.values["name"]) == ("supplier-1", "Acme Supply Co.")

    direct = _query_product(wiring.provider, principal, grants[PRODUCT], "product-1")
    assert tuple(row.key for row in direct.rows) == ("product-1",)
    assert direct.rows[0].values["name"] == "Sample Widget"


def test_missing_grant_session_is_denied_without_record_data(tmp_path: Path) -> None:
    database = _database(tmp_path)
    wiring = bind(database)
    world = _host_world(tmp_path)
    ticket = _open(world.sessions, MISSING_SUBJECT)

    snapshot = world.policy.snapshot(ticket, child=CHILD, channel=CHANNEL)
    assert snapshot.permissions == ()
    assert snapshot.permits("query", PRODUCT.identity, "read", SCOPE) is False
    with pytest.raises(PolicyRefused) as host_refused:
        world.policy.authorize(ticket, child=CHILD, channel=CHANNEL, target=_read_target(PRODUCT))
    assert str(host_refused.value) == UNIFORM_POLICY_REFUSAL
    assert host_refused.value.reason == "denied"
    _assert_no_record_data(host_refused.value)

    grant = ReadGrant(MISSING_SUBJECT, PRODUCT, TENANT, (SCOPE,), read_permission(PRODUCT))
    principal = Principal(MISSING_SUBJECT, TENANT, frozenset())
    probe = _ProbeProvider(wiring.provider)
    with pytest.raises(ReadDenied) as core_refused:
        _query_product(probe, principal, grant, "product-1")
    assert isinstance(core_refused.value, PermissionError)
    assert not isinstance(core_refused.value, LookupError)
    assert probe.fetches == 0
    _assert_no_record_data(core_refused.value)


def test_wrong_scope_session_is_denied_for_another_scope_record(tmp_path: Path) -> None:
    database = _database(tmp_path)
    wiring = bind(database)
    world = _host_world(tmp_path)
    ticket = _open(world.sessions, WRONG_SCOPE_SUBJECT)

    snapshot = world.policy.snapshot(ticket, child=CHILD, channel=CHANNEL)
    assert snapshot.permits("query", PRODUCT.identity, "read", SCOPE) is False
    assert snapshot.permits("query", PRODUCT.identity, "read", OTHER_SCOPE) is True
    with pytest.raises(PolicyRefused) as host_refused:
        world.policy.authorize(ticket, child=CHILD, channel=CHANNEL, target=_read_target(PRODUCT))
    assert str(host_refused.value) == UNIFORM_POLICY_REFUSAL
    _assert_no_record_data(host_refused.value)

    principal, grants = _authorized_access(
        world.policy, ticket, _GRANTED_DEFINITIONS, scopes=(OTHER_SCOPE,)
    )
    scoped = _scoped_wiring(wiring, principal, grants)
    probe = _ProbeProvider(wiring.provider)
    cross_scope = _query_product(probe, principal, grants[PRODUCT], "product-1")
    assert probe.fetches == 1
    assert cross_scope.rows == ()
    assert cross_scope.count is None
    _assert_no_record_data(cross_scope)

    own = scoped.query_products(predicate=Comparison("id", "==", "product-4"))
    assert tuple(row.key for row in own.rows) == ("product-4",)


def test_denial_is_distinguishable_from_an_absent_record(tmp_path: Path) -> None:
    database = _database(tmp_path)
    wiring = bind(database)
    world = _host_world(tmp_path)
    ticket = _open(world.sessions, SUBJECT)
    principal, grants = _authorized_access(world.policy, ticket, (PRODUCT,))
    scoped = _scoped_wiring(wiring, principal, grants)

    absent_page = scoped.query_products(predicate=Comparison("id", "==", "no-such-product"))
    assert absent_page.rows == ()
    assert absent_page.count is None
    with pytest.raises(LookupError) as absent:
        scoped.read_product("no-such-product")
    assert isinstance(absent.value, LookupError)

    denied_principal = Principal(MISSING_SUBJECT, TENANT, frozenset())
    denied_grant = ReadGrant(MISSING_SUBJECT, PRODUCT, TENANT, (SCOPE,), read_permission(PRODUCT))

    def denied_for(key: str) -> ReadDenied:
        with pytest.raises(ReadDenied) as caught:
            _query_product(wiring.provider, denied_principal, denied_grant, key)
        return caught.value

    existing = denied_for("product-1")
    absent_key = denied_for("no-such-product")
    assert type(existing) is ReadDenied
    assert type(absent_key) is ReadDenied
    assert str(existing) == str(absent_key)
    assert isinstance(existing, PermissionError)
    assert not isinstance(existing, LookupError)
    assert type(existing) is not type(absent.value)
    assert str(existing) != str(absent.value)
    _assert_no_record_data(existing)

    wrong_ticket = _open(world.sessions, WRONG_SCOPE_SUBJECT)
    with pytest.raises(PolicyRefused) as wrong_scope:
        world.policy.authorize(
            wrong_ticket, child=CHILD, channel=CHANNEL, target=_read_target(PRODUCT)
        )
    assert not isinstance(wrong_scope.value, LookupError)
    assert not isinstance(wrong_scope.value, ReadDenied)


def test_declaration_and_mapping_metadata_do_not_grant_a_read(tmp_path: Path) -> None:
    database = _database(tmp_path)
    wiring = bind(database)
    declaration = Product.links["warehouse"]
    assert declaration.traversal == "navigable"
    assert declaration.cardinality == "one"
    bound = next(edge for edge in wiring.graph.outgoing(PRODUCT) if edge.name == "warehouse")
    assert bound.visibility == "navigable"
    authority = LabAuthority()
    assert authority.permits_definition(PRODUCT) is True
    assert authority.permits_link(PRODUCT, "warehouse", WAREHOUSE) is True
    assert authority.permits_definition(WAREHOUSE) is True
    assert wiring.proof.proves(bound) is True
    assert wiring.proof.binds(wiring.provider, bound) is True

    world = _host_world(tmp_path)
    ticket = _open(world.sessions, MISSING_SUBJECT)
    with pytest.raises(PolicyRefused) as host_refused:
        world.policy.authorize(ticket, child=CHILD, channel=CHANNEL, target=_read_target(WAREHOUSE))
    assert str(host_refused.value) == UNIFORM_POLICY_REFUSAL
    _assert_no_record_data(host_refused.value)

    principal = Principal(MISSING_SUBJECT, TENANT, frozenset())
    grant = ReadGrant(MISSING_SUBJECT, PRODUCT, TENANT, (SCOPE,), read_permission(PRODUCT))
    policy = QueryPolicy(
        PRODUCT,
        MISSING_SUBJECT,
        TENANT,
        frozenset({"projection", "predicate", "order"}),
        MappingProxyType(
            {
                "projection": frozenset({"name", "on_hand", "reserved_stock", "target_stock"}),
                "predicate": frozenset({"id"}),
                "order": frozenset({"id"}),
            }
        ),
        "declared-metadata",
    )
    probe = _ProbeProvider(wiring.provider)
    with pytest.raises(ReadDenied) as core_refused:
        _query_product(probe, principal, grant, "product-1", policy=policy)
    assert probe.fetches == 0
    _assert_no_record_data(core_refused.value)

    source_principal = Principal(SUBJECT, TENANT, frozenset({read_permission(PRODUCT)}))
    source_grant = ReadGrant(SUBJECT, PRODUCT, TENANT, (SCOPE,), read_permission(PRODUCT))
    target_grant = ReadGrant(SUBJECT, WAREHOUSE, TENANT, (SCOPE,), read_permission(WAREHOUSE))
    scoped = replace(
        wiring,
        principal=source_principal,
        grants=MappingProxyType({PRODUCT: source_grant, WAREHOUSE: target_grant}),
    )
    product = scoped.read_product("product-1")
    traversal_probe = _ProbeProvider(wiring.provider)
    with pytest.raises(LinkExecutionRejected) as traversed:
        replace(scoped, provider=traversal_probe).warehouse_of(product)
    assert traversal_probe.fetches == 0
    _assert_no_record_data(traversed.value)


def test_traversal_does_not_leak_out_of_scope_target_data(tmp_path: Path) -> None:
    database = _database(tmp_path)
    wiring = bind(database)
    world = _host_world(tmp_path)
    ticket = _open(world.sessions, SUBJECT)
    principal, grants = _authorized_access(world.policy, ticket, _GRANTED_DEFINITIONS)
    scoped = _scoped_wiring(wiring, principal, grants)

    out_product = scoped.query_products(predicate=Comparison("id", "==", "product-4"))
    assert out_product.rows == ()
    _assert_no_record_data(out_product)

    probe = _ProbeProvider(wiring.provider)
    out_target = query(
        provider=probe,
        principal=principal,
        grant=grants[WAREHOUSE],
        from_=WAREHOUSE,
        target=Warehouse,
        order=OrderBy("id"),
        predicate=Comparison("id", "==", "warehouse-2"),
    )
    assert probe.fetches == 1
    assert out_target.rows == ()
    _assert_no_record_data(out_target)

    source = scoped.read_product("product-3")
    fetch_probe = _ProbeProvider(wiring.provider)
    with pytest.raises(LinkStateCorruption) as warehouse_refused:
        replace(scoped, provider=fetch_probe).warehouse_of(source)
    assert fetch_probe.fetches == 1
    _assert_no_record_data(warehouse_refused.value)

    with pytest.raises(LinkStateCorruption) as supplier_refused:
        scoped.supplier_of(source)
    _assert_no_record_data(supplier_refused.value)

    with pytest.raises(LinkStateCorruption) as set_refused:
        scoped.warehouses_of([scoped.read_product("product-2"), source])
    _assert_no_record_data(set_refused.value)

    with pytest.raises(LinkStateCorruption) as inventory_refused:
        read_inventory_from_wiring(scoped)
    _assert_no_record_data(inventory_refused.value)

    wrong_principal = Principal(
        SUBJECT,
        TENANT,
        frozenset(read_permission(definition) for definition in _GRANTED_DEFINITIONS),
    )
    wrong_grants = {
        PRODUCT: ReadGrant(SUBJECT, PRODUCT, TENANT, (SCOPE,), read_permission(PRODUCT)),
        WAREHOUSE: ReadGrant(
            SUBJECT, WAREHOUSE, TENANT, (OTHER_SCOPE,), read_permission(WAREHOUSE)
        ),
        SUPPLIER: ReadGrant(SUBJECT, SUPPLIER, TENANT, (OTHER_SCOPE,), read_permission(SUPPLIER)),
    }
    wrong_scoped = _scoped_wiring(wiring, wrong_principal, wrong_grants)
    in_scope = wrong_scoped.read_product("product-1")
    refused_probe = _ProbeProvider(wiring.provider)
    with pytest.raises(LinkExecutionRejected) as scope_refused:
        replace(wrong_scoped, provider=refused_probe).warehouse_of(in_scope)
    assert refused_probe.fetches == 0
    _assert_no_record_data(scope_refused.value)
