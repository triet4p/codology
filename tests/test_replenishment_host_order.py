"""Replenishment order through the host authority with a plugin provider.

The pinned composed root is invoked under live host authorization instead
of the local demo context: the host mints the invoke, read, write and
record decisions, and a security provider plugin activated through the
host registry is consulted on every check. An allowing session commits
the same business rows as the local journey over an equivalent fixture;
a missing or revoked root, child or write permission, a revoked provider
source, an inactive plugin, or a provider error refuses before the
handler runs, and an independent read-only observer sees no order, ledger
or outbox delta. Without the result-read permission the attempt still
commits, but the returned outcome carries no order identity or details.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import pytest

from codology.host.authority.login import LoginIdentity
from codology.host.authority.policy import (
    HostPolicyAuthority,
    SecurityProviderRequest,
)
from codology.host.authority.session import HostSession, SessionRegistry
from codology.host.authority.store import AuthorityStore
from codology.plugins import PluginDescriptor, PluginRegistry, PluginSelection
from examples.replenishment.action import (
    CREATE_PURCHASE_ORDER,
    PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
)
from examples.replenishment.binding import SCOPE, TENANT
from examples.replenishment.fixture import create_fixture_database
from examples.replenishment.host_order import (
    HostOrderRefused,
    place_composed_order_via_host,
)
from examples.replenishment.model import PRODUCT, PURCHASE_ORDER, SUPPLIER, WAREHOUSE
from examples.replenishment.runtime import place_composed_order

CHILD = "child-1"
CHANNEL = "pipe-1"
SUBJECT = "host-orderer"
PROVIDER_ID = "replenishment.security-provider"
REQUEST_KEY = "host-attempt-1"
_WRITE_FIELDS = ("product_id", "warehouse_id", "supplier_id", "quantity", "request_key")
_READ_DEFINITIONS = (PRODUCT, WAREHOUSE, SUPPLIER, PURCHASE_ORDER)
UNIFORM_TEXT = "host policy did not authorize this operation"


class LiveProvider:
    """Provider plugin handle whose backing source the test flips live."""

    def __init__(self) -> None:
        self.allowed_subjects = {SUBJECT}
        self.failure = False
        self.requests: list[SecurityProviderRequest] = []

    def decide(self, request: SecurityProviderRequest) -> bool:
        self.requests.append(request)
        if self.failure:
            raise RuntimeError("provider backend unavailable: sensitive-detail")
        return request.subject in self.allowed_subjects


@dataclass(frozen=True)
class World:
    authority: AuthorityStore
    sessions: SessionRegistry
    ticket: HostSession
    provider: LiveProvider
    registry: PluginRegistry
    factory_calls: list[Mapping[str, object]]
    policy: HostPolicyAuthority


_GRANT_TUPLES = (
    ("invoke", PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity, "invoke", SCOPE),
    ("invoke", CREATE_PURCHASE_ORDER.identity, "invoke", SCOPE),
    *(("query", definition.identity, "read", SCOPE) for definition in _READ_DEFINITIONS),
    *(("write", PURCHASE_ORDER.identity, field, SCOPE) for field in _WRITE_FIELDS),
    ("record", PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity, "invoke", SCOPE),
)


def _grant_all(
    authority: AuthorityStore, omit: frozenset[tuple[str, str, str, str]] = frozenset()
) -> None:
    for operation, definition, action, scope in _GRANT_TUPLES:
        if (operation, definition, action, scope) in omit:
            continue
        authority.grant_permission(
            SUBJECT, TENANT, operation, definition, action, scope, actor="operator"
        )


def make_world(
    root: Path,
    *,
    activate: bool = True,
    omit: frozenset[tuple[str, str, str, str]] = frozenset(),
) -> World:
    authority = AuthorityStore(root / "authority.sqlite3")
    authority.initialize()
    authority.create_account(
        SUBJECT, "host-orderer@example.test", actor="operator", credential_hash="hash-v1"
    )
    authority.create_tenant(TENANT, "Lab", actor="operator")
    authority.add_membership(SUBJECT, TENANT, actor="operator")
    _grant_all(authority, omit)
    sessions = SessionRegistry(authority)
    ticket = sessions.open(LoginIdentity(SUBJECT, 1), tenant=TENANT, child=CHILD, channel=CHANNEL)
    provider = LiveProvider()
    factory_calls: list[Mapping[str, object]] = []

    def factory(config: Mapping[str, object]) -> object:
        factory_calls.append(config)
        return provider

    registry = PluginRegistry(
        supported_api_versions=("1",),
        selections=(PluginSelection(PROVIDER_ID, "1.0.0"),),
    )
    registry.register(
        PluginDescriptor(plugin_id=PROVIDER_ID, version="1.0.0", api_version="1", factory=factory)
    )
    if activate:
        registry.activate(PROVIDER_ID, {})
    policy = HostPolicyAuthority(sessions, provider_registry=registry, provider_id=PROVIDER_ID)
    return World(authority, sessions, ticket, provider, registry, factory_calls, policy)


@pytest.fixture
def root() -> Iterator[Path]:
    import shutil

    path = Path(__file__).resolve().parents[1] / ".tmp" / "host-order" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def _database(root: Path, name: str) -> Path:
    return create_fixture_database(root / name)


def _observed(database: Path) -> tuple[tuple[object, ...], tuple[object, ...], int]:
    with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as connection:
        orders = tuple(
            connection.execute(
                "SELECT tenant, scope, product_id, warehouse_id, supplier_id, quantity, "
                "request_key, version FROM purchase_orders ORDER BY request_key"
            ).fetchall()
        )
        ledger = tuple(
            connection.execute(
                "SELECT tenant, principal, action, action_version, request_key "
                "FROM request_ledger ORDER BY request_key"
            ).fetchall()
        )
        tables = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        outbox = (
            int(connection.execute("SELECT count(*) FROM outbox").fetchone()[0])
            if "outbox" in tables
            else 0
        )
    return orders, ledger, outbox


def _place(world: World, database: Path, request_key: str = REQUEST_KEY):
    return place_composed_order_via_host(
        database,
        request_key,
        authority=world.policy,
        ticket=world.ticket,
        child=CHILD,
        channel=CHANNEL,
    )


def test_host_allow_commits_the_same_business_outcome_as_local(root: Path) -> None:
    host_db = _database(root, "host.sqlite3")
    local_db = _database(root, "local.sqlite3")
    world = make_world(root)

    report = place_composed_order(local_db, REQUEST_KEY)
    outcome = _place(world, host_db)

    assert outcome.status == "COMMITTED"
    assert outcome.result_visible is True
    assert outcome.request_key == REQUEST_KEY
    assert outcome.product_id == report.product_id == "product-1"
    assert outcome.quantity == report.quantity == 7
    assert outcome.order_id is not None
    host_orders, host_ledger, host_outbox = _observed(host_db)
    local_orders, local_ledger, local_outbox = _observed(local_db)
    assert (
        host_orders
        == local_orders
        == ((TENANT, SCOPE, "product-1", "warehouse-1", "supplier-1", 7, REQUEST_KEY, 1),)
    )
    # Same committed rows; only the accountable principal differs, and it
    # is the live host subject, never the local demo orderer.
    assert host_ledger == (
        (TENANT, SUBJECT, PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity, "1.0.0", REQUEST_KEY),
    )
    assert local_ledger != host_ledger
    assert host_outbox == local_outbox == 1
    with closing(sqlite3.connect(f"file:{host_db.as_posix()}?mode=ro", uri=True)) as connection:
        assert [row[0] for row in connection.execute("SELECT id FROM purchase_orders")] == [
            outcome.order_id
        ]
    operations = [request.operation for request in world.provider.requests]
    assert operations[0] == "invoke"
    assert set(operations) >= {"invoke", "query", "write", "record"}
    invoke_request = world.provider.requests[0]
    assert invoke_request.definition == PLACE_PURCHASE_ORDER_FROM_PROPOSAL
    assert {claim.permission for claim in invoke_request.claims} == {
        PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity + ".invoke",
        CREATE_PURCHASE_ORDER.identity + ".invoke",
    }


def test_missing_root_permission_refuses_before_the_handler(root: Path) -> None:
    world = make_world(
        root,
        omit=frozenset({("invoke", PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity, "invoke", SCOPE)}),
    )
    database = _database(root, "db.sqlite3")
    before = _observed(database)

    with pytest.raises(HostOrderRefused) as caught:
        _place(world, database)

    assert str(caught.value) == UNIFORM_TEXT
    assert world.provider.requests == []
    assert _observed(database) == before


def test_missing_child_permission_refuses_before_the_handler(root: Path) -> None:
    world = make_world(
        root, omit=frozenset({("invoke", CREATE_PURCHASE_ORDER.identity, "invoke", SCOPE)})
    )
    database = _database(root, "db.sqlite3")
    before = _observed(database)

    with pytest.raises(HostOrderRefused) as caught:
        _place(world, database)

    assert str(caught.value) == UNIFORM_TEXT
    assert world.provider.requests == []
    assert _observed(database) == before


def test_missing_write_permission_refuses_before_the_handler(root: Path) -> None:
    world = make_world(
        root, omit=frozenset({("write", PURCHASE_ORDER.identity, "quantity", SCOPE)})
    )
    database = _database(root, "db.sqlite3")
    before = _observed(database)

    with pytest.raises(HostOrderRefused) as caught:
        _place(world, database)

    assert str(caught.value) == UNIFORM_TEXT
    operations = [request.operation for request in world.provider.requests]
    assert operations[0] == "invoke"
    assert "query" in operations
    assert _observed(database) == before


def test_grant_revoked_at_the_source_refuses_the_next_attempt(root: Path) -> None:
    world = make_world(root)
    database = _database(root, "db.sqlite3")
    before = _observed(database)
    world.authority.revoke_permission(
        SUBJECT, TENANT, "invoke", CREATE_PURCHASE_ORDER.identity, "invoke", SCOPE, actor="operator"
    )

    with pytest.raises(HostOrderRefused):
        _place(world, database)

    assert _observed(database) == before


def test_provider_source_revocation_refuses_then_recovers(root: Path) -> None:
    world = make_world(root)
    database = _database(root, "db.sqlite3")
    before = _observed(database)
    world.provider.allowed_subjects.discard(SUBJECT)

    with pytest.raises(HostOrderRefused) as caught:
        _place(world, database)

    assert str(caught.value) == UNIFORM_TEXT
    assert _observed(database) == before

    world.provider.allowed_subjects.add(SUBJECT)
    outcome = _place(world, database)
    assert outcome.result_visible is True
    assert _observed(database)[0] != ()


def test_inactive_provider_plugin_refuses_before_the_handler(root: Path) -> None:
    world = make_world(root, activate=False)
    database = _database(root, "db.sqlite3")
    before = _observed(database)

    with pytest.raises(HostOrderRefused):
        _place(world, database)

    assert world.factory_calls == []
    assert world.provider.requests == []
    assert _observed(database) == before


def test_deactivated_provider_plugin_refuses_the_next_attempt(root: Path) -> None:
    world = make_world(root)
    database = _database(root, "db.sqlite3")
    before = _observed(database)
    world.registry.deactivate(PROVIDER_ID)

    with pytest.raises(HostOrderRefused):
        _place(world, database)

    assert _observed(database) == before


def test_provider_error_refuses_before_the_handler_zero_delta(root: Path) -> None:
    world = make_world(root)
    world.provider.failure = True
    database = _database(root, "db.sqlite3")
    before = _observed(database)

    with pytest.raises(HostOrderRefused) as caught:
        _place(world, database)

    assert str(caught.value) == UNIFORM_TEXT
    assert "sensitive-detail" not in str(caught.value)
    assert _observed(database) == before


def test_missing_result_read_permission_hides_the_committed_result(root: Path) -> None:
    world = make_world(
        root,
        omit=frozenset({("record", PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity, "invoke", SCOPE)}),
    )
    database = _database(root, "db.sqlite3")

    outcome = _place(world, database)

    assert outcome.status == "COMMITTED"
    assert outcome.result_visible is False
    assert outcome.order_id is None
    assert outcome.product_id is None
    assert outcome.quantity is None
    assert outcome.request_key == REQUEST_KEY
    # The attempt committed; only its presentation is withheld, so the
    # independent observer still sees the order, ledger and outbox intent.
    orders, ledger, outbox = _observed(database)
    assert orders == ((TENANT, SCOPE, "product-1", "warehouse-1", "supplier-1", 7, REQUEST_KEY, 1),)
    assert ledger == (
        (TENANT, SUBJECT, PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity, "1.0.0", REQUEST_KEY),
    )
    assert outbox == 1
