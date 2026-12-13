"""Child-registered guarded creates on the lab PostgreSQL typed provider.

Env-gated on ``REPL_LAB_PG_URL`` (the lab owner connection): a parent Action
calls a declared child Action through the real engine, and the child
registers the purchase-order create on the shared execution. The bound
deployment, delegation grant, requester permissions and the child's own
declared write set each gate that registration; the typed provider then
inserts the row inside the committing transaction beside the scoped ledger
entry, observed from the separate owner session. It skips when the env is
absent; a skip is never evidence.

Granted: the child create commits one row and one ledger entry together,
its freshness guards still refuse a stale decision, and a plan denial
before or after staging rolls the child create back with nothing partial.
Refused: a requester without the child's permission, a deployment without
the delegation grant, a child registering outside its own write set, a
parent refusing after the child registered, and a binding that did not
select the create capability each leave no row and no ledger entry, even
though the parent itself was authorized.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, cast

import psycopg
import pytest
from psycopg import sql

from codology import (
    Deployment,
    Enlistment,
    LinkedDeclarations,
    ModuleDeclarations,
    OrderBy,
    Principal,
    ReadGrant,
    bind_action,
    link,
    load,
    query,
    snapshot,
)
from codology import (
    Provider as DeploymentProvider,
)
from codology.actions.binding import BoundAction, Capability, DelegationGrant
from codology.actions.engine import HandlerCtx, ResolvedObject, invoke
from codology.actions.ports import GuardedCreate, GuardedWrite
from codology.actions.results import ActionResult
from codology.adapters.postgres.adapter import BoundPostgres, bind_postgres
from codology.adapters.postgres.binding import (
    PostgresAuxiliaries,
    PostgresBindingRequest,
    PostgresCapability,
    PostgresHost,
)
from codology.declarations import Action, CommitRequirement, Module, ObjectRef
from codology.model.snapshot import DefinitionKey
from examples.replenishment.model import (
    PRODUCT,
    PURCHASE_ORDER,
    PURCHASE_ORDER_GROUP,
    REPLENISHMENT_GROUP,
    SUPPLIER,
    WAREHOUSE,
    Product,
    PurchaseOrder,
    Supplier,
    Warehouse,
)
from tests.test_postgres_create import (
    _counts,  # pyright: ignore[reportPrivateUsage]
    _grant_missing,  # pyright: ignore[reportPrivateUsage]
    _ledger,  # pyright: ignore[reportPrivateUsage]
    _qualified,  # pyright: ignore[reportPrivateUsage]
    _resources,  # pyright: ignore[reportPrivateUsage]
    _role_dsn,  # pyright: ignore[reportPrivateUsage]
)

pytestmark = pytest.mark.skipif(
    not os.environ.get("REPL_LAB_PG_URL"),
    reason="REPL_LAB_PG_URL is not set; the lab PostgreSQL child-create case is not evaluated.",
)

_SCHEMA = "repl_lab"
_SESSION = "replenishment-write"
_PRINCIPAL = "replenishment-orderer"
_TENANT = "lab"
_SCOPE = "lab"
_RUN = uuid.uuid4().hex[:8]
REQUEST_PURCHASE_ORDER = DefinitionKey("replenishment.request_purchase_order", "1.0.0")
PLACE_PURCHASE_ORDER = DefinitionKey("replenishment.place_purchase_order", "1.0.0")
MISDECLARED_PLACE_ORDER = DefinitionKey("replenishment.misdeclared_place_order", "1.0.0")
REQUEST_PERMISSION = f"{REQUEST_PURCHASE_ORDER.identity}.invoke"
PLACE_PERMISSION = f"{PLACE_PURCHASE_ORDER.identity}.invoke"
MISDECLARED_PERMISSION = f"{MISDECLARED_PLACE_ORDER.identity}.invoke"
Verifier = Callable[[tuple[GuardedWrite, ...], tuple[GuardedCreate, ...]], None]

HANDLER_COUNTS = {"parent": 0, "child": 0, "misdeclared": 0}


class PlacePurchaseOrder(Action):
    """Child Action registering the purchase-order create and its guards."""

    identity = PLACE_PURCHASE_ORDER.identity
    version = PLACE_PURCHASE_ORDER.version
    product: ObjectRef[Product]
    warehouse: ObjectRef[Warehouse]
    supplier: ObjectRef[Supplier]
    quantity: int
    request_key: str

    reads = (Product, Warehouse, Supplier)
    writes = (PurchaseOrder,)
    permission = PLACE_PERMISSION
    commitRequirement = CommitRequirement.ATOMIC

    def handler(
        self,
        ctx: HandlerCtx,
        product: Product,
        warehouse: Warehouse,
        supplier: Supplier,
        quantity: int,
        request_key: str,
    ) -> None:
        HANDLER_COUNTS["child"] += 1
        resolved_product = cast(ResolvedObject[Product], product)
        resolved_warehouse = cast(ResolvedObject[Warehouse], warehouse)
        resolved_supplier = cast(ResolvedObject[Supplier], supplier)
        ctx.require(quantity > 0, reason="quantity_must_be_positive")
        ctx.uow.register_guard(resolved_product)
        ctx.uow.register_guard(resolved_warehouse)
        ctx.uow.register_guard(resolved_supplier)
        ctx.uow.register_create(
            PURCHASE_ORDER,
            product_id=resolved_product.key,
            warehouse_id=resolved_warehouse.key,
            supplier_id=resolved_supplier.key,
            quantity=quantity,
            request_key=request_key,
        )


class MisdeclaredPlaceOrder(Action):
    """Child Action whose declared writes exclude the row it tries to create."""

    identity = MISDECLARED_PLACE_ORDER.identity
    version = MISDECLARED_PLACE_ORDER.version
    product: ObjectRef[Product]
    warehouse: ObjectRef[Warehouse]
    supplier: ObjectRef[Supplier]
    quantity: int
    request_key: str

    reads = (Product, Warehouse, Supplier)
    writes = (Warehouse,)
    permission = MISDECLARED_PERMISSION
    commitRequirement = CommitRequirement.ATOMIC

    def handler(
        self,
        ctx: HandlerCtx,
        product: Product,
        warehouse: Warehouse,
        supplier: Supplier,
        quantity: int,
        request_key: str,
    ) -> None:
        HANDLER_COUNTS["misdeclared"] += 1
        resolved_product = cast(ResolvedObject[Product], product)
        resolved_warehouse = cast(ResolvedObject[Warehouse], warehouse)
        resolved_supplier = cast(ResolvedObject[Supplier], supplier)
        ctx.uow.register_create(
            PURCHASE_ORDER,
            product_id=resolved_product.key,
            warehouse_id=resolved_warehouse.key,
            supplier_id=resolved_supplier.key,
            quantity=quantity,
            request_key=request_key,
        )


class RequestPurchaseOrder(Action):
    """Parent Action delegating the purchase-order create to a declared child."""

    identity = REQUEST_PURCHASE_ORDER.identity
    version = REQUEST_PURCHASE_ORDER.version
    product: ObjectRef[Product]
    warehouse: ObjectRef[Warehouse]
    supplier: ObjectRef[Supplier]
    quantity: int
    reason: str
    request_key: str
    fail_after_child: bool
    misdirect: bool

    reads = (Product, Warehouse, Supplier)
    writes = (PurchaseOrder,)
    calls = (PLACE_PURCHASE_ORDER.identity, MISDECLARED_PLACE_ORDER.identity)
    permission = REQUEST_PERMISSION
    commitRequirement = CommitRequirement.ATOMIC

    def handler(
        self,
        ctx: HandlerCtx,
        product: Product,
        warehouse: Warehouse,
        supplier: Supplier,
        quantity: int,
        reason: str,
        request_key: str,
        fail_after_child: bool,
        misdirect: bool,
    ) -> None:
        HANDLER_COUNTS["parent"] += 1
        target = MISDECLARED_PLACE_ORDER if misdirect else PLACE_PURCHASE_ORDER
        ctx.call(
            target.identity,
            product=product,
            warehouse=warehouse,
            supplier=supplier,
            quantity=quantity,
            request_key=request_key,
        )
        ctx.require(not fail_after_child, reason="parent_refused_after_child")


class OrderRequestCatalog(Module):
    """Ownership boundary for the parent/child order-request Actions."""

    identity = "replenishment.order_requests"
    version = "1.0.0"
    exports = (RequestPurchaseOrder, PlacePurchaseOrder, MisdeclaredPlaceOrder)


def _linked() -> LinkedDeclarations:
    return link(
        load(
            REPLENISHMENT_GROUP,
            PURCHASE_ORDER_GROUP,
            ModuleDeclarations(
                OrderRequestCatalog,
                (RequestPurchaseOrder, PlacePurchaseOrder, MisdeclaredPlaceOrder),
            ),
        )
    )


@pytest.fixture(autouse=True)
def counts() -> dict[str, int]:
    """Reset the handler counters for each test."""
    for name in HANDLER_COUNTS:
        HANDLER_COUNTS[name] = 0
    return HANDLER_COUNTS


@dataclass(slots=True)
class Lab:
    owner: psycopg.Connection[tuple[Any, ...]]
    bound: BoundPostgres
    bound_without_create: BoundPostgres
    bound_action: BoundAction
    bound_action_no_delegation: BoundAction
    product: tuple[str, str, str, int, int]
    created_keys: list[str] = field(default_factory=lambda: list[str]())


def _deployment_action(*, with_delegations: bool) -> BoundAction:
    delegations: tuple[DelegationGrant, ...] = ()
    if with_delegations:
        delegations = (
            DelegationGrant(
                REQUEST_PURCHASE_ORDER.identity, PLACE_PURCHASE_ORDER.identity, PLACE_PERMISSION
            ),
            DelegationGrant(
                REQUEST_PURCHASE_ORDER.identity,
                MISDECLARED_PLACE_ORDER.identity,
                MISDECLARED_PERMISSION,
            ),
        )
    deployment = Deployment(
        providers=(
            DeploymentProvider(
                "codology.postgres",
                "codology.postgres",
                frozenset({Capability.ATOMIC_TRANSACTION}),
            ),
        ),
        enlistments=(
            Enlistment(PURCHASE_ORDER.identity, "codology.postgres", _SESSION),
            Enlistment(WAREHOUSE.identity, "codology.postgres", _SESSION),
        ),
        delegations=delegations,
    )
    return bind_action(snapshot(_linked()), deployment, REQUEST_PURCHASE_ORDER)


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

    def bind(capabilities: frozenset[PostgresCapability]) -> BoundPostgres:
        return bind_postgres(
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
                capabilities,
                PostgresAuxiliaries(ledger=_ledger()),
            )
        )

    create_caps = frozenset(
        {
            PostgresCapability.READ_REF,
            PostgresCapability.LINK,
            PostgresCapability.ATOMIC,
            PostgresCapability.CREATE,
        }
    )
    refused_caps = frozenset(
        {PostgresCapability.READ_REF, PostgresCapability.LINK, PostgresCapability.ATOMIC}
    )
    state = Lab(
        owner=owner,
        bound=bind(create_caps),
        bound_without_create=bind(refused_caps),
        bound_action=_deployment_action(with_delegations=True),
        bound_action_no_delegation=_deployment_action(with_delegations=False),
        product=product,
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
            (_PRINCIPAL, f"place-order-{_RUN}-%"),
        )
        owner.close()


def _principal(
    *, child_permission: bool = True
) -> tuple[Principal, dict[DefinitionKey, ReadGrant]]:
    permissions = {
        f"{definition.identity}.read"
        for definition in (PRODUCT, WAREHOUSE, SUPPLIER, PURCHASE_ORDER)
    } | {REQUEST_PERMISSION, MISDECLARED_PERMISSION}
    if child_permission:
        permissions.add(PLACE_PERMISSION)
    principal = Principal(_PRINCIPAL, _TENANT, frozenset(permissions))
    grants = {
        definition: ReadGrant(
            _PRINCIPAL, definition, _TENANT, (_SCOPE,), f"{definition.identity}.read"
        )
        for definition in (PRODUCT, WAREHOUSE, SUPPLIER, PURCHASE_ORDER)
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
    """Verifier snapshots: child creates seen and observer counts at each call."""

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
            if self.behavior == "mutate_first" and len(self.calls) == 1:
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
                    (int(row[0]) + 1, int(row[1]) + 1, _TENANT, product_id),
                )
            elif self.behavior == "deny_first" and len(self.calls) == 1:
                raise PermissionError("child create plan denied")
            elif self.behavior == "deny_second" and len(self.calls) == 2:
                raise PermissionError("child create confirmation denied")

        return verify


def _invoke(
    lab: Lab,
    *,
    request_key: str,
    bound: BoundPostgres,
    bound_action: BoundAction,
    principal: Principal | None = None,
    grants: Mapping[DefinitionKey, ReadGrant] | None = None,
    recorder: Recorder | None = None,
    fail_after_child: bool = False,
    misdirect: bool = False,
) -> ActionResult:
    if principal is None or grants is None:
        principal, grants = _principal()
    recorder = recorder if recorder is not None else Recorder()
    return invoke(
        linked=_linked(),
        action=REQUEST_PURCHASE_ORDER,
        bound=bound_action,
        provider=bound.transaction_provider(_SESSION),
        principal=principal,
        grants=grants,
        parameters={
            **_refs(bound),
            "quantity": 7,
            "reason": "child order request",
            "request_key": request_key,
            "fail_after_child": fail_after_child,
            "misdirect": misdirect,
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


def _assert_nothing_written(lab: Lab, request_key: str, before: tuple[int, int]) -> None:
    assert _counts(lab.owner) == before
    assert _order_row(lab.owner, request_key) is None
    assert _ledger_row(lab.owner, request_key) is None


def _assert_create_seen(recorder: Recorder, before: tuple[int, int]) -> None:
    assert recorder.calls
    for seen, observed in recorder.calls:
        assert len(seen) == 1
        assert seen[0].startswith(f"{PURCHASE_ORDER.identity}|{_TENANT}|{_SCOPE}|")
        assert observed == before


def test_child_create_commits_row_and_scoped_ledger_together(lab: Lab) -> None:
    request_key = f"place-order-{_RUN}-commit"
    before = _counts(lab.owner)
    recorder = Recorder()
    result = _invoke(
        lab,
        request_key=request_key,
        bound=lab.bound,
        bound_action=lab.bound_action,
        recorder=recorder,
    )
    assert result.attempt.code == "COMMITTED"
    assert HANDLER_COUNTS == {"parent": 1, "child": 1, "misdeclared": 0}
    assert len(recorder.calls) == 2
    _assert_create_seen(recorder, before)
    after = _counts(lab.owner)
    assert after == (before[0] + 1, before[1] + 1)
    row = _order_row(lab.owner, request_key)
    assert row is not None
    assert (row[1], row[2], int(row[3]), int(row[4])) == (_TENANT, _SCOPE, 1, 7)
    assert str(row[5]) == lab.product[0]
    lab.created_keys.append(str(row[0]))
    ledger = _ledger_row(lab.owner, request_key)
    assert ledger is not None
    assert str(ledger[1]) == REQUEST_PURCHASE_ORDER.identity

    replay = _invoke(lab, request_key=request_key, bound=lab.bound, bound_action=lab.bound_action)
    assert replay.attempt.code == "COMMITTED"
    assert replay.execution is not None
    assert replay.execution.deduplicated is True
    assert HANDLER_COUNTS == {"parent": 1, "child": 1, "misdeclared": 0}
    assert _counts(lab.owner) == after


def test_child_without_permission_is_refused_despite_parent_permission(lab: Lab) -> None:
    principal, grants = _principal(child_permission=False)
    request_key = f"place-order-{_RUN}-no-child-permission"
    before = _counts(lab.owner)
    recorder = Recorder()
    result = _invoke(
        lab,
        request_key=request_key,
        bound=lab.bound,
        bound_action=lab.bound_action,
        principal=principal,
        grants=grants,
        recorder=recorder,
    )
    assert result.attempt.code == "DENIED"
    assert HANDLER_COUNTS == {"parent": 1, "child": 0, "misdeclared": 0}
    assert recorder.calls == []
    _assert_nothing_written(lab, request_key, before)


def test_child_without_delegation_grant_is_refused(lab: Lab) -> None:
    request_key = f"place-order-{_RUN}-no-delegation"
    before = _counts(lab.owner)
    recorder = Recorder()
    result = _invoke(
        lab,
        request_key=request_key,
        bound=lab.bound,
        bound_action=lab.bound_action_no_delegation,
        recorder=recorder,
    )
    assert result.attempt.code == "DENIED"
    assert HANDLER_COUNTS == {"parent": 1, "child": 0, "misdeclared": 0}
    assert recorder.calls == []
    _assert_nothing_written(lab, request_key, before)


def test_child_create_outside_its_write_set_is_refused(lab: Lab) -> None:
    request_key = f"place-order-{_RUN}-outside-writes"
    before = _counts(lab.owner)
    recorder = Recorder()
    result = _invoke(
        lab,
        request_key=request_key,
        bound=lab.bound,
        bound_action=lab.bound_action,
        recorder=recorder,
        misdirect=True,
    )
    assert result.attempt.code == "DENIED"
    assert HANDLER_COUNTS == {"parent": 1, "child": 0, "misdeclared": 1}
    assert recorder.calls == []
    _assert_nothing_written(lab, request_key, before)


def test_parent_refusal_after_child_create_leaves_no_partial(lab: Lab) -> None:
    request_key = f"place-order-{_RUN}-parent-refused"
    before = _counts(lab.owner)
    recorder = Recorder()
    result = _invoke(
        lab,
        request_key=request_key,
        bound=lab.bound,
        bound_action=lab.bound_action,
        recorder=recorder,
        fail_after_child=True,
    )
    assert result.attempt.code == "REJECTED"
    assert HANDLER_COUNTS == {"parent": 1, "child": 1, "misdeclared": 0}
    assert result.execution is not None
    assert result.execution.children == (PLACE_PURCHASE_ORDER,)
    assert recorder.calls == []
    _assert_nothing_written(lab, request_key, before)


def test_stale_child_guard_rolls_back_create_and_ledger(lab: Lab) -> None:
    request_key = f"place-order-{_RUN}-stale"
    before = _counts(lab.owner)
    recorder = Recorder(behavior="mutate_first")
    result = _invoke(
        lab,
        request_key=request_key,
        bound=lab.bound,
        bound_action=lab.bound_action,
        recorder=recorder,
    )
    assert result.attempt.code == "StalePlan"
    _assert_create_seen(recorder, before)
    _assert_nothing_written(lab, request_key, before)


def test_plan_denial_of_child_create_writes_nothing(lab: Lab) -> None:
    request_key = f"place-order-{_RUN}-plan-deny"
    before = _counts(lab.owner)
    recorder = Recorder(behavior="deny_first")
    result = _invoke(
        lab,
        request_key=request_key,
        bound=lab.bound,
        bound_action=lab.bound_action,
        recorder=recorder,
    )
    assert result.attempt.code == "DENIED"
    assert len(recorder.calls) == 1
    _assert_create_seen(recorder, before)
    _assert_nothing_written(lab, request_key, before)


def test_commit_recheck_denial_rolls_back_child_create(lab: Lab) -> None:
    request_key = f"place-order-{_RUN}-recheck-deny"
    before = _counts(lab.owner)
    recorder = Recorder(behavior="deny_second")
    result = _invoke(
        lab,
        request_key=request_key,
        bound=lab.bound,
        bound_action=lab.bound_action,
        recorder=recorder,
    )
    assert result.attempt.code == "DENIED"
    assert len(recorder.calls) == 2
    _assert_create_seen(recorder, before)
    _assert_nothing_written(lab, request_key, before)


def test_child_create_refused_when_binding_did_not_select_create(lab: Lab) -> None:
    refs = _refs(lab.bound_without_create)
    assert refs["product"] is not None
    request_key = f"place-order-{_RUN}-capability-refused"
    before = _counts(lab.owner)
    recorder = Recorder()
    result = _invoke(
        lab,
        request_key=request_key,
        bound=lab.bound_without_create,
        bound_action=lab.bound_action,
        recorder=recorder,
    )
    assert result.attempt.code == "DENIED"
    assert HANDLER_COUNTS == {"parent": 1, "child": 1, "misdeclared": 0}
    assert recorder.calls
    assert PURCHASE_ORDER.identity in recorder.calls[0][0][0]
    _assert_nothing_written(lab, request_key, before)
