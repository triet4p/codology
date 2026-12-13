"""Composed replenishment root: exact child pin, delegation and capability.

The coordinating root dispatches the declared child order creation through
the engine handler context into the same unit of work. Binding must pin the
exact child revision, reach the child's write transitively in one ATOMIC
session and carry a delegation grant that repeats the child's permission
under the requester; dispatch must still refuse a missing delegation, a
missing child permission, a cross-scope grant or a mismatched revision pin.
Every refusal writes nothing: an independent observer connection sees the
same purchase orders and ledger before and after.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping
from contextlib import closing
from pathlib import Path
from typing import cast

import pytest

from codology import (
    Capability,
    DefinitionKey,
    DelegationGrant,
    DelegationPrincipal,
    Deployment,
    Enlistment,
    ModuleDeclarations,
    Principal,
    Provider,
    ReadGrant,
    bind_action,
    link,
    load,
    snapshot,
)
from codology.actions.binding import (
    OUTBOX_RESOURCE,
    AmbientServiceIdentity,
    BoundAction,
    MissingCapability,
    PermissionBroadened,
    UnboundWrite,
    UndeclaredCall,
)
from codology.actions.engine import HandlerCtx, invoke
from codology.actions.ports import GuardedCreate, GuardedWrite
from codology.actions.results import ActionResult
from codology.declarations import Action, CommitRequirement, Module, ObjectRef
from codology.model.linking import LinkedDeclarations
from examples.replenishment.action import (
    CREATE_PURCHASE_ORDER,
    CREATE_PURCHASE_ORDER_PERMISSION,
    PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
    PLACE_PURCHASE_ORDER_FROM_PROPOSAL_PERMISSION,
    PURCHASE_ORDER_SUBMISSION,
    CreatePurchaseOrder,
    PlacePurchaseOrderFromProposal,
    PurchaseOrderSubmission,
    PurchaseOrderSubmissionPayload,
    link_order_model,
)
from examples.replenishment.binding import (
    PROVIDER_NAME,
    SCOPE,
    SESSION,
    TENANT,
    read_permission,
)
from examples.replenishment.fixture import create_fixture_database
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
from examples.replenishment.order_binding import (
    EFFECT_DEDUP,
    OrderWiring,
    bind_composed_order,
    composed_order_deployment,
)
from examples.replenishment.runtime import OrderContext, create_order_context

_PRODUCT_ID = "product-1"
_REQUEST_KEY = "attempt-1"
_DECOY_CALLS: list[str] = []

AuthorizePlan = Callable[[tuple[GuardedWrite, ...], tuple[GuardedCreate, ...]], None]


class NextCreatePurchaseOrder(Action):
    """A decoy child at the next revision; proves the root pin is exact."""

    identity = CREATE_PURCHASE_ORDER.identity
    version = "1.1.0"

    product: ObjectRef[Product]
    warehouse: ObjectRef[Warehouse]
    supplier: ObjectRef[Supplier]
    quantity: int
    reason: str
    request_key: str

    reads = (Product, Warehouse, Supplier)
    writes = (PurchaseOrder,)
    permission = CREATE_PURCHASE_ORDER_PERMISSION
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
    ) -> None:
        _DECOY_CALLS.append("ran")
        ctx.require(False, reason="decoy_child_must_not_run")


class UndeclaredCallRoot(Action):
    """A root-shaped action that calls the child without declaring the call."""

    identity = PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity
    version = PLACE_PURCHASE_ORDER_FROM_PROPOSAL.version

    product: ObjectRef[Product]
    warehouse: ObjectRef[Warehouse]
    supplier: ObjectRef[Supplier]
    quantity: int
    reason: str
    request_key: str

    reads = (Product, Warehouse, Supplier)
    writes = ()
    calls = ()
    permission = PLACE_PURCHASE_ORDER_FROM_PROPOSAL_PERMISSION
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
    ) -> None:
        ctx.call(
            CREATE_PURCHASE_ORDER.identity,
            product=product,
            warehouse=warehouse,
            supplier=supplier,
            quantity=quantity,
            reason=reason,
            request_key=request_key,
        )


class DecoyOrderActions(Module):
    """Ownership boundary for the decoy-revision composed graph."""

    identity = "replenishment.order_actions"
    version = "1.0.0"
    exports = (
        PlacePurchaseOrderFromProposal,
        NextCreatePurchaseOrder,
        PurchaseOrderSubmissionPayload,
        PurchaseOrderSubmission,
    )


class UndeclaredOrderActions(Module):
    """Ownership boundary for the undeclared-call composed graph."""

    identity = "replenishment.order_actions"
    version = "1.0.0"
    exports = (
        UndeclaredCallRoot,
        CreatePurchaseOrder,
        PurchaseOrderSubmissionPayload,
        PurchaseOrderSubmission,
    )


def _setup(
    tmp_path: Path, name: str = "composed.sqlite3"
) -> tuple[Path, OrderContext, OrderWiring]:
    database = create_fixture_database(tmp_path / name)
    context = create_order_context(database)
    wiring = bind_composed_order(database)
    return database, context, wiring


def _principal(context: OrderContext, *, child_permission: bool = True) -> Principal:
    permissions = set(context.principal.permissions) | {
        PLACE_PURCHASE_ORDER_FROM_PROPOSAL_PERMISSION
    }
    if not child_permission:
        permissions.discard(CREATE_PURCHASE_ORDER_PERMISSION)
    return Principal(context.principal.identity, TENANT, frozenset(permissions))


def _parameters(context: OrderContext, *, quantity: int = 7) -> dict[str, object]:
    product = context.read_row(PRODUCT, Product, _PRODUCT_ID)
    return {
        "product": product.as_ref(),
        "warehouse": context.read_ref(
            WAREHOUSE, Warehouse, cast(str, product.values["warehouse_id"])
        ),
        "supplier": context.read_ref(SUPPLIER, Supplier, cast(str, product.values["supplier_id"])),
        "quantity": quantity,
        "reason": "shortage",
        "request_key": _REQUEST_KEY,
    }


def _deployment(
    *,
    capabilities: frozenset[Capability] = frozenset(
        {Capability.ATOMIC_TRANSACTION, Capability.OUTBOX}
    ),
    enlist: bool = True,
    delegations: tuple[DelegationGrant, ...] | None = None,
) -> Deployment:
    if delegations is None:
        delegations = (
            DelegationGrant(
                PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity,
                CREATE_PURCHASE_ORDER.identity,
                CREATE_PURCHASE_ORDER_PERMISSION,
                DelegationPrincipal.REQUESTER,
            ),
        )
    return Deployment(
        providers=(Provider(PROVIDER_NAME, "sqlite", capabilities, EFFECT_DEDUP),),
        enlistments=(
            (
                Enlistment(PURCHASE_ORDER.identity, PROVIDER_NAME, SESSION),
                Enlistment(OUTBOX_RESOURCE, PROVIDER_NAME, SESSION),
            )
            if enlist
            else ()
        ),
        delegations=delegations,
    )


def _invoke_root(
    *,
    wiring: OrderWiring,
    context: OrderContext,
    linked: LinkedDeclarations | None = None,
    bound: BoundAction | None = None,
    principal: Principal | None = None,
    grants: Mapping[DefinitionKey, ReadGrant] | None = None,
    authorize_plan: AuthorizePlan | None = None,
    quantity: int = 7,
) -> ActionResult:
    return invoke(
        linked=linked if linked is not None else wiring.linked,
        action=PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
        bound=bound if bound is not None else wiring.bound,
        provider=wiring.provider,
        principal=principal if principal is not None else _principal(context),
        grants=grants if grants is not None else context.grants,
        parameters=_parameters(context, quantity=quantity),
        request_key=_REQUEST_KEY,
        authorize_plan=authorize_plan,
    )


def _observed(
    database: Path,
) -> tuple[tuple[tuple[object, ...], ...], tuple[tuple[object, ...], ...]]:
    with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as connection:
        orders = tuple(
            connection.execute(
                "SELECT tenant, scope, product_id, warehouse_id, supplier_id, "
                "quantity, request_key, version FROM purchase_orders ORDER BY id"
            ).fetchall()
        )
        ledger = tuple(
            connection.execute(
                "SELECT tenant, principal, action, action_version, request_key "
                "FROM request_ledger ORDER BY request_key"
            ).fetchall()
        )
    return orders, ledger


def _linked_decoy() -> LinkedDeclarations:
    return link(
        load(
            REPLENISHMENT_GROUP,
            PURCHASE_ORDER_GROUP,
            ModuleDeclarations(
                DecoyOrderActions,
                (
                    PlacePurchaseOrderFromProposal,
                    NextCreatePurchaseOrder,
                    PurchaseOrderSubmissionPayload,
                    PurchaseOrderSubmission,
                ),
            ),
        )
    )


def _linked_undeclared() -> LinkedDeclarations:
    return link(
        load(
            REPLENISHMENT_GROUP,
            PURCHASE_ORDER_GROUP,
            ModuleDeclarations(
                UndeclaredOrderActions,
                (
                    UndeclaredCallRoot,
                    CreatePurchaseOrder,
                    PurchaseOrderSubmissionPayload,
                    PurchaseOrderSubmission,
                ),
            ),
        )
    )


def test_bound_root_pins_child_and_commits_one_order_and_ledger(tmp_path: Path) -> None:
    database, context, wiring = _setup(tmp_path)
    bound = wiring.bound
    assert bound.action == PLACE_PURCHASE_ORDER_FROM_PROPOSAL
    assert [(call.caller, call.callee) for call in bound.calls] == [
        (PLACE_PURCHASE_ORDER_FROM_PROPOSAL, CREATE_PURCHASE_ORDER)
    ]
    assert [(grant.caller, grant.callee, grant.permission) for grant in bound.delegations] == [
        (
            PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
            CREATE_PURCHASE_ORDER,
            CREATE_PURCHASE_ORDER_PERMISSION,
        )
    ]
    assert [(write.resource, write.session, write.via) for write in bound.writes] == [
        (
            PURCHASE_ORDER,
            SESSION,
            (PLACE_PURCHASE_ORDER_FROM_PROPOSAL, CREATE_PURCHASE_ORDER),
        )
    ]
    assert bound.session is not None
    assert bound.session.capabilities == frozenset(
        {Capability.ATOMIC_TRANSACTION, Capability.OUTBOX}
    )
    assert [
        (effect.definition, effect.provider, effect.session, effect.dedup)
        for effect in bound.effects
    ] == [(PURCHASE_ORDER_SUBMISSION, PROVIDER_NAME, SESSION, EFFECT_DEDUP)]

    seen: list[tuple[tuple[GuardedWrite, ...], tuple[GuardedCreate, ...]]] = []
    observed_at_authorize: list[tuple[tuple[object, ...], ...]] = []

    def allow_and_record(
        writes: tuple[GuardedWrite, ...], creates: tuple[GuardedCreate, ...]
    ) -> None:
        seen.append((writes, creates))
        observed_at_authorize.append(_observed(database)[0])

    before = _observed(database)
    result = _invoke_root(wiring=wiring, context=context, authorize_plan=allow_and_record)

    assert result.attempt.code == "COMMITTED"
    assert result.execution is not None
    assert result.execution.action == PLACE_PURCHASE_ORDER_FROM_PROPOSAL
    assert result.execution.children == (CREATE_PURCHASE_ORDER,)
    # The host plan gate sees exactly the child's create, twice (pre-staging
    # judgment and commit-phase recheck), while nothing is durable yet.
    assert len(seen) == 2
    for writes, creates in seen:
        assert writes == ()
        assert len(creates) == 1
        create = creates[0]
        assert create.resource == PURCHASE_ORDER.identity
        assert (create.tenant, create.scopes) == (TENANT, (SCOPE,))
        values = {assignment.column: assignment.value for assignment in create.values}
        assert values["product_id"] == _PRODUCT_ID
        assert values["warehouse_id"] == "warehouse-1"
        assert values["supplier_id"] == "supplier-1"
        assert values["quantity"] == 7
        assert values["request_key"] == _REQUEST_KEY
    assert observed_at_authorize == [(), ()]
    orders, ledger = _observed(database)
    assert orders == (
        (TENANT, SCOPE, _PRODUCT_ID, "warehouse-1", "supplier-1", 7, _REQUEST_KEY, 1),
    )
    assert ledger == (
        (
            TENANT,
            context.principal.identity,
            PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity,
            PLACE_PURCHASE_ORDER_FROM_PROPOSAL.version,
            _REQUEST_KEY,
        ),
    )
    assert before == ((), ())


def test_missing_delegation_is_denied_at_dispatch_without_writes(tmp_path: Path) -> None:
    database, context, wiring = _setup(tmp_path)
    bound = bind_action(
        snapshot(link_order_model()),
        _deployment(delegations=()),
        PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
    )
    before = _observed(database)

    result = _invoke_root(wiring=wiring, context=context, bound=bound)

    assert result.attempt.code == "DENIED"
    assert result.execution is None
    assert _observed(database) == before


def test_missing_child_permission_is_denied_at_dispatch_without_writes(
    tmp_path: Path,
) -> None:
    database, context, wiring = _setup(tmp_path)
    before = _observed(database)

    result = _invoke_root(
        wiring=wiring, context=context, principal=_principal(context, child_permission=False)
    )

    assert result.attempt.code == "DENIED"
    assert result.execution is None
    assert _observed(database) == before


def test_cross_scope_grant_is_denied_without_writes(tmp_path: Path) -> None:
    database, context, wiring = _setup(tmp_path)
    grants = dict(context.grants)
    grants[SUPPLIER] = ReadGrant(
        context.principal.identity,
        SUPPLIER,
        TENANT,
        ("other-scope",),
        read_permission(SUPPLIER),
    )
    before = _observed(database)

    result = _invoke_root(wiring=wiring, context=context, grants=grants)

    assert result.attempt.code == "DENIED"
    assert result.execution is None
    assert _observed(database) == before


def test_wrong_revision_pin_is_denied_and_decoy_child_never_runs(tmp_path: Path) -> None:
    database, context, wiring = _setup(tmp_path)
    _DECOY_CALLS.clear()
    before = _observed(database)

    result = _invoke_root(wiring=wiring, context=context, linked=_linked_decoy())

    assert result.attempt.code == "DENIED"
    assert result.execution is None
    assert _DECOY_CALLS == []
    assert _observed(database) == before


def test_undeclared_call_is_denied_at_dispatch_without_writes(tmp_path: Path) -> None:
    database, context, wiring = _setup(tmp_path)
    linked = _linked_undeclared()
    bound = bind_action(
        snapshot(linked), _deployment(delegations=()), PLACE_PURCHASE_ORDER_FROM_PROPOSAL
    )
    before = _observed(database)

    result = _invoke_root(wiring=wiring, context=context, linked=linked, bound=bound)

    assert result.attempt.code == "DENIED"
    assert result.execution is None
    assert _observed(database) == before


def test_authorize_plan_denial_of_child_create_writes_nothing(tmp_path: Path) -> None:
    database, context, wiring = _setup(tmp_path)
    seen: list[tuple[GuardedCreate, ...]] = []

    def deny_child_create(
        writes: tuple[GuardedWrite, ...], creates: tuple[GuardedCreate, ...]
    ) -> None:
        seen.append(creates)
        if creates:
            raise PermissionError("child create is not authorized by this plan.")

    before = _observed(database)
    result = _invoke_root(wiring=wiring, context=context, authorize_plan=deny_child_create)

    assert result.attempt.code == "DENIED"
    assert result.execution is None
    assert len(seen) == 1
    assert len(seen[0]) == 1
    assert seen[0][0].resource == PURCHASE_ORDER.identity
    assert _observed(database) == before


def test_bind_refuses_missing_capability(tmp_path: Path) -> None:
    database, _, _ = _setup(tmp_path, "capability.sqlite3")
    before = _observed(database)

    with pytest.raises(MissingCapability):
        bind_action(
            snapshot(link_order_model()),
            _deployment(capabilities=frozenset()),
            PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
        )
    assert _observed(database) == before


def test_bind_refuses_missing_child_write_enlistment(tmp_path: Path) -> None:
    database, _, _ = _setup(tmp_path, "enlistment.sqlite3")
    before = _observed(database)

    with pytest.raises(UnboundWrite):
        bind_action(
            snapshot(link_order_model()),
            _deployment(enlist=False),
            PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
        )
    assert _observed(database) == before


def test_bind_refuses_broadened_delegation_permission(tmp_path: Path) -> None:
    database, _, _ = _setup(tmp_path, "broadened.sqlite3")
    before = _observed(database)

    with pytest.raises(PermissionBroadened):
        bind_action(
            snapshot(link_order_model()),
            _deployment(
                delegations=(
                    DelegationGrant(
                        PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity,
                        CREATE_PURCHASE_ORDER.identity,
                        "replenishment.create_purchase_order.admin",
                        DelegationPrincipal.REQUESTER,
                    ),
                )
            ),
            PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
        )
    assert _observed(database) == before


def test_bind_refuses_delegation_for_undeclared_call(tmp_path: Path) -> None:
    database, _, _ = _setup(tmp_path, "undeclared-grant.sqlite3")
    before = _observed(database)

    with pytest.raises(UndeclaredCall):
        bind_action(
            snapshot(link_order_model()),
            _deployment(
                delegations=(
                    DelegationGrant(
                        PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity,
                        "replenishment.reserve_other",
                        CREATE_PURCHASE_ORDER_PERMISSION,
                        DelegationPrincipal.REQUESTER,
                    ),
                )
            ),
            PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
        )
    assert _observed(database) == before


def test_bind_refuses_service_principal_delegation(tmp_path: Path) -> None:
    database, _, _ = _setup(tmp_path, "service.sqlite3")
    before = _observed(database)

    with pytest.raises(AmbientServiceIdentity):
        bind_action(
            snapshot(link_order_model()),
            _deployment(
                delegations=(
                    DelegationGrant(
                        PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity,
                        CREATE_PURCHASE_ORDER.identity,
                        CREATE_PURCHASE_ORDER_PERMISSION,
                        DelegationPrincipal.SERVICE,
                    ),
                )
            ),
            PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
        )
    assert _observed(database) == before


def test_composed_deployment_declaration_is_the_bound_one(tmp_path: Path) -> None:
    database, _, wiring = _setup(tmp_path, "declaration.sqlite3")

    rebound = bind_action(
        snapshot(link_order_model()),
        composed_order_deployment(),
        PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
    )

    assert rebound == wiring.bound
    assert _observed(database) == ((), ())
