"""Guarded typed creates on the lab PostgreSQL typed provider.

Env-gated on ``REPL_LAB_PG_URL`` (the lab owner connection): the test binds
the replenishment declarations to the ``repl_lab`` schema through the
product PostgreSQL adapter, runs ``CreatePurchaseOrder`` through
``engine.invoke`` on the real typed provider, and observes committed rows
from the separate owner session. It skips when the env is absent; a skip is
never evidence.

Committed: the created purchase order and its scoped ledger entry become
visible together, only after the invoke commits. Stale guard input and a
denied confirmation recheck roll the staged create and ledger back. A
binding that did not select the create capability still reads, but its
create is refused with no row and no ledger entry beside it.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, urlparse, urlunparse

import psycopg
import pytest
from psycopg import sql

from codology import (
    Deployment,
    Enlistment,
    OrderBy,
    Principal,
    ReadGrant,
    bind_action,
    query,
    snapshot,
)
from codology import (
    Provider as DeploymentProvider,
)
from codology.actions.binding import BoundAction, Capability
from codology.actions.engine import invoke
from codology.actions.ports import Assignment, GuardedCreate, GuardedWrite
from codology.adapters.postgres.adapter import BoundPostgres, bind_postgres
from codology.adapters.postgres.binding import (
    CapabilityUnavailable,
    CreateConflict,
    PostgresAuxiliaries,
    PostgresAuxTable,
    PostgresBindingRequest,
    PostgresCapability,
    PostgresHost,
    PostgresLink,
    PostgresResource,
)
from codology.adapters.value_codec import CODEC_REVISION, FieldCodec, StorageProfile, ValueCodec
from codology.model.snapshot import DefinitionKey
from codology.model.value_types import LogicalType
from examples.replenishment.action import (
    CREATE_PURCHASE_ORDER,
    CREATE_PURCHASE_ORDER_PERMISSION,
    link_order_model,
)
from examples.replenishment.model import (
    PRODUCT,
    PURCHASE_ORDER,
    SUPPLIER,
    WAREHOUSE,
    Product,
    Supplier,
    Warehouse,
)

pytestmark = pytest.mark.skipif(
    not os.environ.get("REPL_LAB_PG_URL"),
    reason="REPL_LAB_PG_URL is not set; the lab PostgreSQL create case is not evaluated.",
)

_SCHEMA = "repl_lab"
_SESSION = "replenishment-write"
_PRINCIPAL = "replenishment-orderer"
_TENANT = "lab"
_SCOPE = "lab"
_RUN = uuid.uuid4().hex[:8]
Verifier = Callable[[tuple[GuardedWrite, ...], tuple[GuardedCreate, ...]], None]


def _role_dsn(owner_url: str, role: str, password: str) -> str:
    parsed = urlparse(owner_url)
    host = parsed.hostname or ""
    port = f":{parsed.port}" if parsed.port else ""
    netloc = f"{quote(role, safe='')}:{quote(password, safe='')}@{host}{port}"
    return urlunparse(parsed._replace(netloc=netloc))


def _text_field(name: str) -> FieldCodec:
    return FieldCodec(name, LogicalType.TEXT, lambda value: isinstance(value, str), True, False)


def _int_field(name: str) -> FieldCodec:
    return FieldCodec(name, LogicalType.INTEGER, lambda value: type(value) is int, True, False)


def _resource(
    definition: DefinitionKey,
    table: str,
    fields: Mapping[str, FieldCodec],
    links: tuple[PostgresLink, ...] = (),
) -> PostgresResource:
    return PostgresResource(
        ValueCodec(
            definition,
            CODEC_REVISION,
            StorageProfile.POSTGRESQL,
            table,
            dict(fields),
            {name: name for name in fields},
        ),
        "id",
        "tenant",
        "scope",
        "version",
        links,
    )


def _link(name: str, target: DefinitionKey) -> PostgresLink:
    return PostgresLink(
        name, target, "one", False, "source", ("tenant", f"{name}_id"), ("tenant", "id"), False
    )


def _resources() -> tuple[PostgresResource, ...]:
    return (
        _resource(WAREHOUSE, "warehouses", {"name": _text_field("name")}),
        _resource(SUPPLIER, "suppliers", {"name": _text_field("name")}),
        _resource(
            PRODUCT,
            "products",
            {
                "name": _text_field("name"),
                "on_hand": _int_field("on_hand"),
                "target_stock": _int_field("target_stock"),
                "warehouse_id": _text_field("warehouse_id"),
                "supplier_id": _text_field("supplier_id"),
            },
            (_link("warehouse", WAREHOUSE), _link("supplier", SUPPLIER)),
        ),
        _resource(
            PURCHASE_ORDER,
            "purchase_orders",
            {
                "product_id": _text_field("product_id"),
                "warehouse_id": _text_field("warehouse_id"),
                "supplier_id": _text_field("supplier_id"),
                "quantity": _int_field("quantity"),
                "request_key": _text_field("request_key"),
            },
            (_link("product", PRODUCT), _link("warehouse", WAREHOUSE), _link("supplier", SUPPLIER)),
        ),
    )


def _ledger() -> PostgresAuxTable:
    return PostgresAuxTable(
        "request_ledger",
        "tenant",
        (
            "tenant",
            "principal",
            "action",
            "request_key",
            "intent_fingerprint",
            "execution_id",
            "action_version",
            "status",
            "payload",
        ),
        unique_columns=(("tenant", "principal", "action", "request_key"),),
    )


@dataclass(slots=True)
class Lab:
    owner: psycopg.Connection[tuple[Any, ...]]
    writer_dsn: str
    reader_dsn: str
    bound: BoundPostgres
    bound_without_create: BoundPostgres
    product: tuple[str, str, str, int, int]
    bound_action: BoundAction
    created_keys: list[str] = field(default_factory=lambda: list[str]())


def _request(
    lab: Lab, capabilities: frozenset[PostgresCapability], *, ledger: bool = True
) -> PostgresBindingRequest:
    return PostgresBindingRequest(
        PostgresHost(
            _SCHEMA,
            lab.writer_dsn,
            "replenishment-create-v1",
            "repl_writer",
            "repl_reader",
            lab.reader_dsn,
        ),
        _resources(),
        capabilities,
        PostgresAuxiliaries(ledger=_ledger() if ledger else None),
    )


def _qualified(table: str) -> sql.Composed:
    return sql.SQL("{}.{}").format(sql.Identifier(_SCHEMA), sql.Identifier(table))


def _counts(owner: psycopg.Connection[tuple[Any, ...]]) -> tuple[int, int]:
    orders = owner.execute(
        sql.SQL("SELECT count(*) FROM {}").format(_qualified("purchase_orders"))
    ).fetchone()
    ledger = owner.execute(
        sql.SQL("SELECT count(*) FROM {}").format(_qualified("request_ledger"))
    ).fetchone()
    assert orders is not None and ledger is not None
    return int(orders[0]), int(ledger[0])


def _grant_missing(owner: psycopg.Connection[tuple[Any, ...]], role: str) -> None:
    have = {
        (str(row[0]), str(row[1]))
        for row in owner.execute(
            "SELECT table_name, privilege_type FROM information_schema.role_table_grants "
            "WHERE grantee = %s AND table_schema = %s",
            (role, _SCHEMA),
        ).fetchall()
    }
    wanted: list[tuple[str, str]] = [
        *(("products", "SELECT"), ("warehouses", "SELECT"), ("suppliers", "SELECT")),
        ("purchase_orders", "SELECT"),
        ("purchase_orders", "INSERT"),
        ("request_ledger", "SELECT"),
        ("request_ledger", "INSERT"),
    ]
    for table, privilege in wanted:
        if (table, privilege) not in have:
            owner.execute(
                sql.SQL("GRANT {} ON {}.{} TO {}").format(
                    sql.SQL("SELECT") if privilege == "SELECT" else sql.SQL("INSERT"),
                    sql.Identifier(_SCHEMA),
                    sql.Identifier(table),
                    sql.Identifier(role),
                )
            )


def _deployment_action() -> BoundAction:
    deployment = Deployment(
        providers=(
            DeploymentProvider(
                "codology.postgres",
                "codology.postgres",
                frozenset({Capability.ATOMIC_TRANSACTION}),
            ),
        ),
        enlistments=(Enlistment(PURCHASE_ORDER.identity, "codology.postgres", _SESSION),),
    )
    return bind_action(snapshot(link_order_model()), deployment, CREATE_PURCHASE_ORDER)


@pytest.fixture(scope="module")
def lab() -> Iterator[Lab]:
    owner_url = os.environ["REPL_LAB_PG_URL"]
    owner = psycopg.connect(owner_url, autocommit=True)
    writer_pw = "replenishment-writer-" + uuid.uuid4().hex
    reader_pw = "replenishment-reader-" + uuid.uuid4().hex
    for role, password in (("repl_writer", writer_pw), ("repl_reader", reader_pw)):
        owner.execute(
            sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(role), sql.Literal(password))
        )
    _grant_missing(owner, "repl_reader")
    _grant_missing(owner, "repl_writer")
    row = owner.execute(
        sql.SQL(
            "SELECT id, warehouse_id, supplier_id, on_hand, version FROM {} "
            "WHERE tenant = %s ORDER BY id LIMIT 1"
        ).format(_qualified("products")),
        (_TENANT,),
    ).fetchone()
    assert row is not None, "the lab product fixture is missing."
    product = (
        str(row[0]),
        str(row[1]),
        str(row[2]),
        int(row[3]),
        int(row[4]),
    )
    writer_dsn = _role_dsn(owner_url, "repl_writer", writer_pw)
    reader_dsn = _role_dsn(owner_url, "repl_reader", reader_pw)
    create_caps = frozenset(
        {
            PostgresCapability.READ_REF,
            PostgresCapability.LINK,
            PostgresCapability.ATOMIC,
            PostgresCapability.CREATE,
        }
    )
    bound = bind_postgres(
        PostgresBindingRequest(
            PostgresHost(
                _SCHEMA,
                writer_dsn,
                "replenishment-create-v1",
                "repl_writer",
                "repl_reader",
                reader_dsn,
            ),
            _resources(),
            create_caps,
            PostgresAuxiliaries(ledger=_ledger()),
        )
    )
    refused_caps = frozenset(
        {PostgresCapability.READ_REF, PostgresCapability.LINK, PostgresCapability.ATOMIC}
    )
    bound_without_create = bind_postgres(
        PostgresBindingRequest(
            PostgresHost(
                _SCHEMA,
                writer_dsn,
                "replenishment-create-v1",
                "repl_writer",
                "repl_reader",
                reader_dsn,
            ),
            _resources(),
            refused_caps,
            PostgresAuxiliaries(ledger=_ledger()),
        )
    )
    state = Lab(
        owner=owner,
        writer_dsn=writer_dsn,
        reader_dsn=reader_dsn,
        bound=bound,
        bound_without_create=bound_without_create,
        product=product,
        bound_action=_deployment_action(),
    )
    try:
        yield state
    finally:
        product_id, _, _, on_hand, version = state.product
        owner.execute(
            sql.SQL(
                "UPDATE {} SET on_hand = %s, version = %s WHERE tenant = %s AND id = %s"
            ).format(_qualified("products")),
            (on_hand, version, _TENANT, product_id),
        )
        if state.created_keys:
            owner.execute(
                sql.SQL("DELETE FROM {} WHERE id = ANY(%s)").format(_qualified("purchase_orders")),
                (state.created_keys,),
            )
        owner.execute(
            sql.SQL("DELETE FROM {} WHERE principal = %s AND request_key LIKE %s").format(
                _qualified("request_ledger")
            ),
            (_PRINCIPAL, f"replenishment-{_RUN}-%"),
        )
        owner.close()


def _principal() -> tuple[Principal, dict[DefinitionKey, ReadGrant]]:
    def read(definition: DefinitionKey) -> str:
        return f"{definition.identity}.read"

    principal = Principal(
        _PRINCIPAL,
        _TENANT,
        frozenset(
            {read(d) for d in (PRODUCT, WAREHOUSE, SUPPLIER, PURCHASE_ORDER)}
            | {CREATE_PURCHASE_ORDER_PERMISSION}
        ),
    )
    grants = {
        d: ReadGrant(_PRINCIPAL, d, _TENANT, (_SCOPE,), read(d))
        for d in (PRODUCT, WAREHOUSE, SUPPLIER, PURCHASE_ORDER)
    }
    return principal, grants


def _refs(bound: BoundPostgres) -> dict[str, object]:
    principal, grants = _principal()
    session = bound.open_session(writable=False)
    try:
        reader = session.reader()
        product_row = query(
            provider=reader,
            principal=principal,
            grant=grants[PRODUCT],
            from_=PRODUCT,
            target=Product,
            order=OrderBy("id"),
            limit=10,
        ).rows[0]
        warehouse_row = query(
            provider=reader,
            principal=principal,
            grant=grants[WAREHOUSE],
            from_=WAREHOUSE,
            target=Warehouse,
            order=OrderBy("id"),
            limit=10,
        ).rows[0]
        supplier_row = query(
            provider=reader,
            principal=principal,
            grant=grants[SUPPLIER],
            from_=SUPPLIER,
            target=Supplier,
            order=OrderBy("id"),
            limit=10,
        ).rows[0]
    finally:
        session.close()
    return {
        "product": product_row.as_ref(),
        "warehouse": warehouse_row.as_ref(),
        "supplier": supplier_row.as_ref(),
    }


@dataclass(slots=True)
class Recorder:
    """Verifier snapshots: creates seen and observer counts at each call."""

    calls: list[tuple[tuple[str, ...], tuple[int, int]]] = field(
        default_factory=lambda: list[tuple[tuple[str, ...], tuple[int, int]]]()
    )
    behavior: str = "allow"

    def verifier(self, lab: Lab) -> Verifier:
        def verify(writes: tuple[GuardedWrite, ...], creates: tuple[GuardedCreate, ...]) -> None:
            seen = tuple(
                f"{c.resource}|{c.tenant}|{','.join(c.scopes)}|"
                f"{','.join(sorted(a.column for a in c.values))}"
                for c in creates
            )
            self.calls.append((seen, _counts(lab.owner)))
            if self.behavior == "mutate" and len(self.calls) == 1:
                product_id = lab.product[0]
                row = lab.owner.execute(
                    sql.SQL("SELECT on_hand, version FROM {} WHERE tenant = %s AND id = %s").format(
                        _qualified("products")
                    ),
                    (_TENANT, product_id),
                ).fetchone()
                assert row is not None
                lab.owner.execute(
                    sql.SQL(
                        "UPDATE {} SET on_hand = %s, version = %s WHERE tenant = %s AND id = %s"
                    ).format(_qualified("products")),
                    (
                        int(row[0]) + 1,
                        int(row[1]) + 1,
                        _TENANT,
                        product_id,
                    ),
                )
            elif self.behavior == "deny_second" and len(self.calls) == 2:
                raise PermissionError("replenishment confirmation denied")

        return verify


def _invoke(lab: Lab, *, request_key: str, bound: BoundPostgres, recorder: Recorder) -> object:
    principal, grants = _principal()
    session_plan = lab.bound_action.session
    assert session_plan is not None
    return invoke(
        linked=link_order_model(),
        action=CREATE_PURCHASE_ORDER,
        bound=lab.bound_action,
        provider=bound.transaction_provider(_SESSION),
        principal=principal,
        grants=grants,
        parameters={
            **_refs(bound),
            "quantity": 7,
            "reason": "replenishment lab create",
            "request_key": request_key,
        },
        request_key=request_key,
        authorize_plan=recorder.verifier(lab),
    )


def _order_row(
    owner: psycopg.Connection[tuple[Any, ...]], request_key: str
) -> tuple[Any, ...] | None:
    return owner.execute(
        sql.SQL(
            "SELECT id, tenant, scope, version, quantity, product_id FROM {} WHERE request_key = %s"
        ).format(_qualified("purchase_orders")),
        (request_key,),
    ).fetchone()


def _ledger_row(
    owner: psycopg.Connection[tuple[Any, ...]], request_key: str
) -> tuple[Any, ...] | None:
    return owner.execute(
        sql.SQL(
            "SELECT principal, action, request_key FROM {} "
            "WHERE principal = %s AND request_key = %s"
        ).format(_qualified("request_ledger")),
        (_PRINCIPAL, request_key),
    ).fetchone()


def test_create_commits_row_and_scoped_ledger_together(lab: Lab) -> None:
    request_key = f"replenishment-{_RUN}-commit"
    before = _counts(lab.owner)
    recorder = Recorder()
    result = _invoke(lab, request_key=request_key, bound=lab.bound, recorder=recorder)
    assert result.attempt.code == "COMMITTED"  # type: ignore[attr-defined]
    assert len(recorder.calls) == 2
    for seen, observed in recorder.calls:
        assert len(seen) == 1
        assert seen[0].startswith(f"{PURCHASE_ORDER.identity}|{_TENANT}|{_SCOPE}|")
        assert observed == before
    after = _counts(lab.owner)
    assert after == (before[0] + 1, before[1] + 1)
    row = _order_row(lab.owner, request_key)
    assert row is not None
    assert (row[1], row[2], int(row[3]), int(row[4])) == (
        _TENANT,
        _SCOPE,
        1,
        7,
    )
    assert str(row[5]) == lab.product[0]
    lab.created_keys.append(str(row[0]))
    ledger = _ledger_row(lab.owner, request_key)
    assert ledger is not None
    assert str(ledger[1]) == CREATE_PURCHASE_ORDER.identity

    replay = _invoke(lab, request_key=request_key, bound=lab.bound, recorder=Recorder())
    assert replay.attempt.code == "COMMITTED"  # type: ignore[attr-defined]
    assert replay.execution.deduplicated is True  # type: ignore[attr-defined]
    assert _counts(lab.owner) == after


def test_stale_guard_input_rolls_back_create_and_ledger(lab: Lab) -> None:
    request_key = f"replenishment-{_RUN}-stale"
    before = _counts(lab.owner)
    recorder = Recorder(behavior="mutate")
    result = _invoke(lab, request_key=request_key, bound=lab.bound, recorder=recorder)
    assert result.attempt.code == "StalePlan"  # type: ignore[attr-defined]
    assert len(recorder.calls) >= 1
    assert _counts(lab.owner) == before
    assert _order_row(lab.owner, request_key) is None
    assert _ledger_row(lab.owner, request_key) is None


def test_denied_confirmation_rolls_back_staged_create_and_ledger(lab: Lab) -> None:
    request_key = f"replenishment-{_RUN}-confirm-deny"
    before = _counts(lab.owner)
    recorder = Recorder(behavior="deny_second")
    result = _invoke(lab, request_key=request_key, bound=lab.bound, recorder=recorder)
    assert result.attempt.code == "DENIED"  # type: ignore[attr-defined]
    assert len(recorder.calls) == 2
    assert _counts(lab.owner) == before
    assert _order_row(lab.owner, request_key) is None
    assert _ledger_row(lab.owner, request_key) is None


def test_create_capability_refused_binding_still_reads_and_writes_nothing(lab: Lab) -> None:
    # The governed read still works on the binding that refused create.
    refs = _refs(lab.bound_without_create)
    assert refs["product"] is not None
    request_key = f"replenishment-{_RUN}-refused"
    before = _counts(lab.owner)
    recorder = Recorder()
    result = _invoke(
        lab, request_key=request_key, bound=lab.bound_without_create, recorder=recorder
    )
    assert result.attempt.code == "DENIED"  # type: ignore[attr-defined]
    assert len(recorder.calls) >= 1
    assert PURCHASE_ORDER.identity in recorder.calls[0][0][0]
    assert _counts(lab.owner) == before
    assert _order_row(lab.owner, request_key) is None
    assert _ledger_row(lab.owner, request_key) is None


def test_create_selection_needs_atomic_and_ledger_at_bind(lab: Lab) -> None:
    without_atomic = _request(
        lab, frozenset({PostgresCapability.CREATE, PostgresCapability.READ_REF})
    )
    with pytest.raises(CapabilityUnavailable):
        bind_postgres(without_atomic)
    without_ledger = _request(
        lab,
        frozenset({PostgresCapability.CREATE, PostgresCapability.ATOMIC}),
        ledger=False,
    )
    with pytest.raises(CapabilityUnavailable):
        bind_postgres(without_ledger)


def test_unit_create_conflict_refuses_without_upsert(lab: Lab) -> None:
    provider = lab.bound.transaction_provider(_SESSION)
    session_plan = lab.bound_action.session
    assert session_plan is not None
    product_id, warehouse_id, supplier_id, _, _ = lab.product
    key = f"replenishment-{_RUN}-unit-key"
    values = (
        Assignment("product_id", "set", product_id),
        Assignment("warehouse_id", "set", warehouse_id),
        Assignment("supplier_id", "set", supplier_id),
        Assignment("quantity", "set", 3),
        Assignment("request_key", "set", f"replenishment-{_RUN}-unit"),
    )
    create = GuardedCreate(PURCHASE_ORDER.identity, key, values, tenant=_TENANT, scopes=(_SCOPE,))
    unit = provider.begin(session_plan)
    try:
        result = unit.create(create)  # type: ignore[attr-defined]
        assert (result.resource, result.key, result.rowcount) == (
            PURCHASE_ORDER.identity,
            key,
            1,
        )
        unit.commit()
    finally:
        unit.close()
    lab.created_keys.append(key)
    row = lab.owner.execute(
        sql.SQL("SELECT quantity, version FROM {} WHERE id = %s").format(
            _qualified("purchase_orders")
        ),
        (key,),
    ).fetchone()
    assert row is not None
    assert (int(row[0]), int(row[1])) == (3, 1)

    before = _counts(lab.owner)
    duplicate = provider.begin(session_plan)
    try:
        with pytest.raises(CreateConflict):
            duplicate.create(create)  # type: ignore[attr-defined]
    finally:
        duplicate.rollback()
        duplicate.close()
    bogus = GuardedCreate(
        PURCHASE_ORDER.identity,
        f"replenishment-{_RUN}-unit-bogus",
        (
            Assignment("product_id", "set", "missing-product"),
            Assignment("warehouse_id", "set", warehouse_id),
            Assignment("supplier_id", "set", supplier_id),
            Assignment("quantity", "set", 1),
            Assignment("request_key", "set", f"replenishment-{_RUN}-unit"),
        ),
        tenant=_TENANT,
        scopes=(_SCOPE,),
    )
    fk_unit = provider.begin(session_plan)
    try:
        with pytest.raises(CreateConflict):
            fk_unit.create(bogus)  # type: ignore[attr-defined]
    finally:
        fk_unit.rollback()
        fk_unit.close()
    assert _counts(lab.owner) == before
    row_after = lab.owner.execute(
        sql.SQL("SELECT quantity, version FROM {} WHERE id = %s").format(
            _qualified("purchase_orders")
        ),
        (key,),
    ).fetchone()
    assert row_after == row
