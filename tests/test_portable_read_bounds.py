"""Portable Function read bounds over real SQLite and PostgreSQL backends.

One declared-dependency scenario runs unchanged over both bindings: a
typed read under a live grant returns exactly the granted rows, while a
whole-set request, a page read whose grant is absent or revoked mid-call,
and a read of an undeclared dependency are all refused by the portable
gate with the same static denial and no partial result — no rows, count,
page or cursor reaches the caller. A raw-SQL observer on an independent
connection proves each fixture actually holds rows outside the granted
tenant/scope before and after the calls, so the refusals are exercised
against data that exists but must stay invisible.

The PostgreSQL case is env-gated: it runs only when ``REPL_LAB_PG_URL``
names the lab owner connection, and it skips otherwise. The lane that
selects it is opt-in and treats a skip as a failure, never as a pass.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import LiteralString, cast

import pytest

from codology import (
    DefinitionKey,
    FunctionCallDenied,
    FunctionReadProvider,
    FunctionReads,
    LinkedDeclarations,
    LogicalType,
    ModuleDeclarations,
    OrderBy,
    Principal,
    QueryPolicy,
    ReadGrant,
    Snapshot,
    bind_function,
    bind_function_contract,
    call_function,
    link,
    load,
    snapshot,
)
from codology.actions.function_call import FunctionContext
from codology.adapters.value_codec import FieldCodec
from codology.declarations import Function, Module
from examples.replenishment.binding import FixtureWiring, bind
from examples.replenishment.fixture import create_fixture_database
from examples.replenishment.model import (
    PRODUCT,
    REPLENISHMENT_GROUP,
    SUPPLIER,
    WAREHOUSE,
    Product,
    Warehouse,
)
from examples.replenishment.read_profile import PostgresReadWiring, bind_read_profile

_INVOKE = "read_bounds.probes.invoke"
_SHORTAGE_KEY = DefinitionKey("read_bounds.shortage_total", "1.0.0")
_WHOLE_SET_KEY = DefinitionKey("read_bounds.whole_set_probe", "1.0.0")
_PAGED_KEY = DefinitionKey("read_bounds.paged_shortage", "1.0.0")
_UNDECLARED_KEY = DefinitionKey("read_bounds.undeclared_probe", "1.0.0")
_DENIED_MESSAGE = "the function call was refused by the read gate."
_EVENTS: list[tuple[str, object]] = []


class ShortageTotal(Function):
    """Sum of typed shortages over one granted Product page."""

    identity = "read_bounds.shortage_total"
    version = "1.0.0"
    permission = _INVOKE
    reads = (Product,)
    result = int

    def handler(self, ctx: FunctionContext) -> int:
        page = ctx.query(Product, order=OrderBy("id"), count_requested=True)
        _EVENTS.append(("typed-page", (len(page.rows), page.count)))
        return sum(
            max(0, cast(int, row.values["target_stock"]) - cast(int, row.values["on_hand"]))
            for row in page.rows
        )


class WholeSetProbe(Function):
    """Ask the context for a whole-set read, which the portable gate never serves."""

    identity = "read_bounds.whole_set_probe"
    version = "1.0.0"
    permission = _INVOKE
    reads = (Product,)
    result = int

    def handler(self, ctx: FunctionContext) -> int:
        _EVENTS.append(("whole-set-attempted", None))
        ctx.read_set(object())
        return 0


class PagedShortage(Function):
    """Walk two typed pages; a mid-call revocation must refuse the whole call."""

    identity = "read_bounds.paged_shortage"
    version = "1.0.0"
    permission = _INVOKE
    reads = (Product,)
    result = int

    def handler(self, ctx: FunctionContext) -> int:
        first = ctx.query(Product, order=OrderBy("id"), limit=1, count_requested=True)
        _EVENTS.append(("first-page", (len(first.rows), first.count)))
        second = ctx.query(
            Product,
            order=OrderBy("id"),
            cursor=first.next_cursor,
            limit=1,
            count_requested=True,
        )
        _EVENTS.append(("second-page", (len(second.rows), second.count)))
        return sum(
            max(0, cast(int, row.values["target_stock"]) - cast(int, row.values["on_hand"]))
            for row in (*first.rows, *second.rows)
        )


class UndeclaredProbe(Function):
    """Query Warehouse although only Product is a declared dependency."""

    identity = "read_bounds.undeclared_probe"
    version = "1.0.0"
    permission = _INVOKE
    reads = (Product,)
    result = int

    def handler(self, ctx: FunctionContext) -> int:
        page = ctx.query(Warehouse, order=OrderBy("id"))
        _EVENTS.append(("undeclared-page", len(page.rows)))
        return len(page.rows)


class BoundsModule(Module):
    """Catalog boundary for the read-bounds probe Functions."""

    identity = "read_bounds.catalog"
    version = "1.0.0"
    exports = (ShortageTotal, WholeSetProbe, PagedShortage, UndeclaredProbe)


@dataclass
class _Authority:
    """Live per-call authority; optionally revokes grants after N asks."""

    grants: dict[DefinitionKey, ReadGrant]
    policies: dict[DefinitionKey, QueryPolicy]
    revoke_after: int | None = None
    grant_asks: int = field(default=0)

    def read_grant(self, definition: DefinitionKey) -> ReadGrant | None:
        self.grant_asks += 1
        if self.revoke_after is not None and self.grant_asks > self.revoke_after:
            return None
        return self.grants.get(definition)

    def query_policy(self, definition: DefinitionKey) -> QueryPolicy | None:
        return self.policies.get(definition)

    def permits_definition(self, definition: DefinitionKey) -> bool:
        return definition in self.grants

    def permits_link(self, source: DefinitionKey, name: str, target: DefinitionKey) -> bool:
        del source, name, target
        return False


def _published() -> tuple[Snapshot, LinkedDeclarations]:
    linked = link(
        load(
            REPLENISHMENT_GROUP,
            ModuleDeclarations(
                BoundsModule, (ShortageTotal, WholeSetProbe, PagedShortage, UndeclaredProbe)
            ),
        )
    )
    return snapshot(linked), linked


def _int_codec(name: str) -> FieldCodec:
    return FieldCodec(name, LogicalType.INTEGER, lambda value: type(value) is int, True, False)


def _policy(definition: DefinitionKey, principal: Principal) -> QueryPolicy:
    fields = (
        frozenset({"name", "on_hand", "target_stock"})
        if definition == PRODUCT
        else frozenset({"name"})
    )
    return QueryPolicy(
        definition=definition,
        principal=principal.identity,
        tenant=principal.tenant,
        operations=frozenset({"projection", "predicate", "order", "cursor", "count"}),
        fields={
            "projection": fields,
            "predicate": fields | {"id"},
            "order": frozenset({"id"}),
            "count": frozenset(),
        },
        revision=f"read-bounds-{definition.identity}",
    )


@dataclass(frozen=True, slots=True)
class _Backend:
    """One bound real backend plus the observer snapshot shape it must keep."""

    principal: Principal
    grants: Mapping[DefinitionKey, ReadGrant]
    provider: FunctionReadProvider
    expected_shortage: int
    expected_granted_rows: int


def _exercise(backend: _Backend) -> None:
    """Run every bound case over one backend; refusals release nothing."""
    published, linked = _published()
    principal = backend.principal
    policies = {
        definition: _policy(definition, principal) for definition in (PRODUCT, WAREHOUSE, SUPPLIER)
    }

    def authority(*, revoke_after: int | None = None, with_grants: bool = True) -> _Authority:
        grants = dict(backend.grants) if with_grants else {}
        return _Authority(grants, policies, revoke_after=revoke_after)

    def reads(auth: _Authority) -> FunctionReads:
        return FunctionReads(provider=backend.provider, authority=auth)

    def call(key: DefinitionKey, auth: _Authority, who: Principal = principal) -> object:
        bound = bind_function(published, key)
        contract = bind_function_contract(linked, bound, {}, _int_codec("result"))
        return call_function(
            published=published,
            bound=bound,
            linked=linked,
            principal=who,
            contract=contract,
            parameters={},
            reads=reads(auth),
        ).value

    shortage_key = _SHORTAGE_KEY
    whole_set_key = _WHOLE_SET_KEY
    paged_key = _PAGED_KEY
    undeclared_key = _UNDECLARED_KEY

    _EVENTS.clear()

    # Typed read under a live grant: exactly the granted rows, nothing else.
    result = call(shortage_key, authority())
    assert result == backend.expected_shortage
    assert [
        ("typed-page", (backend.expected_granted_rows, backend.expected_granted_rows))
    ] == _EVENTS

    # Whole-set read: refused even with invoke permission and a live grant.
    _EVENTS.clear()
    with pytest.raises(FunctionCallDenied) as whole_set_denied:
        call(whole_set_key, authority())
    assert str(whole_set_denied.value) == _DENIED_MESSAGE
    assert _EVENTS == [("whole-set-attempted", None)]

    # Page read with no grant at all: refused before any row is produced.
    _EVENTS.clear()
    with pytest.raises(FunctionCallDenied) as page_denied:
        call(shortage_key, authority(with_grants=False))
    assert str(page_denied.value) == _DENIED_MESSAGE
    assert _EVENTS == []

    # Page walk revoked between pages: the first page stays internal and
    # no partial total, count or cursor is released to the caller.
    _EVENTS.clear()
    with pytest.raises(FunctionCallDenied) as revoked_denied:
        call(paged_key, authority(revoke_after=1))
    assert str(revoked_denied.value) == _DENIED_MESSAGE
    assert [("first-page", (1, backend.expected_granted_rows))] == _EVENTS

    # Declared-dependency bound: a full grant for Warehouse cannot make an
    # undeclared query readable.
    _EVENTS.clear()
    with pytest.raises(FunctionCallDenied) as undeclared_denied:
        call(undeclared_key, authority())
    assert str(undeclared_denied.value) == _DENIED_MESSAGE
    assert _EVENTS == []

    # Missing invoke permission: refused before the handler runs.
    _EVENTS.clear()
    outsider = Principal(
        principal.identity,
        principal.tenant,
        frozenset(p for p in principal.permissions if p != _INVOKE),
    )
    with pytest.raises(FunctionCallDenied) as invoke_denied:
        call(shortage_key, authority(), who=outsider)
    assert str(invoke_denied.value) == _DENIED_MESSAGE
    assert _EVENTS == []


def _principal_for(wiring_principal: Principal) -> Principal:
    return Principal(
        wiring_principal.identity,
        wiring_principal.tenant,
        frozenset({*wiring_principal.permissions, _INVOKE}),
    )


def _sqlite_count(connection: sqlite3.Connection, sql: str) -> int:
    row = connection.execute(sql).fetchone()
    assert row is not None
    return int(cast(int, row[0]))


def _sqlite_observer(database: Path) -> tuple[int, int, int, int]:
    """Raw-SQL counts: granted products, constrained products, orders, ledger."""
    with closing(sqlite3.connect(f"file:{database}?mode=ro", uri=True)) as connection:
        granted = _sqlite_count(
            connection,
            "SELECT COUNT(*) FROM products WHERE tenant = 'lab' AND scope = 'lab'",
        )
        constrained = _sqlite_count(
            connection,
            "SELECT COUNT(*) FROM products WHERE NOT (tenant = 'lab' AND scope = 'lab')",
        )
        orders = _sqlite_count(connection, "SELECT COUNT(*) FROM purchase_orders")
        ledger = _sqlite_count(connection, "SELECT COUNT(*) FROM request_ledger")
    return granted, constrained, orders, ledger


def _seed_constrained_sqlite_rows(database: Path) -> None:
    """Add one other-tenant and one other-scope product tree to the fixture."""
    with closing(sqlite3.connect(database)) as connection:
        connection.executescript(
            """
            INSERT INTO warehouses (id, tenant, scope, name, version) VALUES
                ('warehouse-other-tenant', 'other', 'lab', 'Other Tenant Warehouse', 1),
                ('warehouse-other-scope', 'lab', 'other', 'Other Scope Warehouse', 1);
            INSERT INTO suppliers (id, tenant, scope, name, version) VALUES
                ('supplier-other-tenant', 'other', 'lab', 'Other Tenant Supplier', 1),
                ('supplier-other-scope', 'lab', 'other', 'Other Scope Supplier', 1);
            INSERT INTO products
                (id, tenant, scope, name, warehouse_id, supplier_id, on_hand,
                 target_stock, version)
            VALUES
                ('product-other-tenant', 'other', 'lab', 'Out Of Scope Widget',
                 'warehouse-other-tenant', 'supplier-other-tenant', 99, 10, 1),
                ('product-other-scope', 'lab', 'other', 'Out Of Scope Widget',
                 'warehouse-other-scope', 'supplier-other-scope', 88, 10, 1);
            """
        )
        connection.commit()


def test_sqlite_portable_function_read_bounds(tmp_path: Path) -> None:
    database = create_fixture_database(tmp_path / "read-bounds.sqlite")
    _seed_constrained_sqlite_rows(database)
    before = _sqlite_observer(database)
    assert before == (2, 2, 0, 0)

    wiring: FixtureWiring = bind(database)
    backend = _Backend(
        principal=_principal_for(wiring.principal),
        grants=wiring.grants,
        provider=wiring.provider,
        expected_shortage=7,
        expected_granted_rows=2,
    )
    _exercise(backend)

    # The typed read saw only the granted rows although constrained rows
    # exist, and exercising the bounds mutated nothing.
    assert _sqlite_observer(database) == before


def _postgres_observer(owner_url: str) -> dict[str, int]:
    """Raw-SQL snapshot over a separate read-only owner connection."""
    import psycopg

    counts: dict[str, int] = {}
    with psycopg.connect(owner_url) as connection:
        with connection.cursor() as cursor:

            def count(sql: str) -> int:
                cursor.execute(cast(LiteralString, sql))
                row = cursor.fetchone()
                assert row is not None
                return int(cast(int, row[0]))

            cursor.execute("BEGIN TRANSACTION READ ONLY")
            counts["granted"] = count(
                "SELECT COUNT(*) FROM repl_lab.products WHERE tenant = 'lab' AND scope = 'lab'"
            )
            counts["other_tenant"] = count(
                "SELECT COUNT(*) FROM repl_lab.products WHERE tenant = 'other'"
            )
            counts["other_scope"] = count(
                "SELECT COUNT(*) FROM repl_lab.products WHERE tenant = 'lab' AND scope = 'other'"
            )
            counts["products_total"] = count("SELECT COUNT(*) FROM repl_lab.products")
            counts["orders"] = count("SELECT COUNT(*) FROM repl_lab.purchase_orders")
            counts["ledger"] = count("SELECT COUNT(*) FROM repl_lab.request_ledger")
        connection.rollback()
    return counts


def test_postgres_lab_portable_function_read_bounds() -> None:
    owner_url = os.environ.get("REPL_LAB_PG_URL")
    if not owner_url:
        pytest.skip("REPL_LAB_PG_URL is not set; the lab lane is opt-in and a skip is not a pass")
    before = _postgres_observer(owner_url)
    assert before["granted"] == 2
    assert before["other_tenant"] >= 1
    assert before["other_scope"] >= 1
    assert before["orders"] == 0
    assert before["ledger"] == 0

    wiring: PostgresReadWiring = bind_read_profile("postgres-lab")
    try:
        backend = _Backend(
            principal=_principal_for(wiring.principal),
            grants=wiring.grants,
            provider=wiring.provider,
            expected_shortage=7,
            expected_granted_rows=2,
        )
        _exercise(backend)
    finally:
        wiring.close()

    assert _postgres_observer(owner_url) == before
