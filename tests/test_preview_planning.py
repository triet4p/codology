"""Preview planning: shared plan core, read port only, no commit surface.

A preview must plan exactly what an invoke of the same inputs would commit
(same handler rules, same guard registration), while touching nothing
durable: no writer transaction, no ledger claim, no approval record.
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest

from codology import (
    Capability,
    DefinitionKey,
    Deployment,
    Enlistment,
    ModuleDeclarations,
    Principal,
    Provider,
    bind_action,
    link,
    load,
    snapshot,
)
from codology.actions.binding import SessionPlan
from codology.actions.engine import BusinessRejected, HandlerCtx, InvokeDenied
from codology.actions.ledger import LedgerEntry, RequestScope
from codology.actions.planning import (
    PlannedCreate,
    PlannedEffect,
    PreviewResult,
    preview_action,
    preview_result,
)
from codology.actions.ports import Assignment, GuardedCreate, GuardedWrite, ResourceSpec
from codology.actions.results import ActionResult
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.declarations import (
    Action,
    Effect,
    Module,
    ObjectRef,
    ObjectType,
    Param,
    Value,
)
from codology.declarations.behavior import Approval
from codology.model.linking import LinkedDeclarations
from codology.read.query import QueryRow, ReadGrant, VersionedRef
from examples.replenishment.action import (
    CREATE_PURCHASE_ORDER,
    CREATE_PURCHASE_ORDER_PERMISSION,
)
from examples.replenishment.fixture import create_fixture_database
from examples.replenishment.model import (
    PRODUCT,
    PURCHASE_ORDER,
    SUPPLIER,
    WAREHOUSE,
    Product,
    Supplier,
    Warehouse,
)
from examples.replenishment.runtime import OrderContext, create_order_context, invoke_create_order

_PRODUCT_ID = "product-1"


class _ReadOnlyProvider:
    """Delegates reads; any writer or ledger entry point fails the test."""

    def __init__(self, inner: SQLiteProvider) -> None:
        self._inner = inner
        self.resolve_calls = 0

    @property
    def resources(self) -> Mapping[str, ResourceSpec]:
        return self._inner.resources

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None:
        self.resolve_calls += 1
        return self._inner.resolve(ref, grant)

    def begin(self, plan: SessionPlan) -> None:
        raise AssertionError("preview must not open a writer transaction")

    def lookup(self, scope: RequestScope, request_key: str) -> LedgerEntry | None:
        raise AssertionError("preview must not claim or look up a ledger key")


def _context(tmp_path: Path, name: str = "orders.sqlite") -> tuple[OrderContext, Path]:
    database = create_fixture_database(tmp_path / name)
    return create_order_context(database), database


def _parameters(
    context: OrderContext, *, quantity: int, request_key: str = "attempt-1"
) -> dict[str, object]:
    product = context.read_row(PRODUCT, Product, _PRODUCT_ID)
    return {
        "product": product.as_ref(),
        "warehouse": context.read_ref(
            WAREHOUSE, Warehouse, cast(str, product.values["warehouse_id"])
        ),
        "supplier": context.read_ref(SUPPLIER, Supplier, cast(str, product.values["supplier_id"])),
        "quantity": quantity,
        "reason": "shortage",
        "request_key": request_key,
    }


def _preview(context: OrderContext, parameters: Mapping[str, object]):
    return preview_action(
        linked=context.wiring.linked,
        action=CREATE_PURCHASE_ORDER,
        bound=context.wiring.bound,
        provider=_ReadOnlyProvider(context.wiring.provider),
        principal=context.principal,
        grants=context.grants,
        parameters=parameters,
    )


def _create_values(create: GuardedCreate) -> dict[str, object]:
    return {assignment.column: assignment.value for assignment in create.values}


def _orders(database: Path) -> list[tuple[str, str, str, str, int, str]]:
    connection = sqlite3.connect(database)
    try:
        rows = connection.execute(
            "SELECT id, product_id, warehouse_id, supplier_id, quantity, request_key "
            "FROM purchase_orders ORDER BY id"
        ).fetchall()
        return [(str(r[0]), str(r[1]), str(r[2]), str(r[3]), int(r[4]), str(r[5])) for r in rows]
    finally:
        connection.close()


def _ledger_count(database: Path) -> int:
    connection = sqlite3.connect(database)
    try:
        found = connection.execute("SELECT COUNT(*) FROM request_ledger").fetchone()
        assert found is not None
        return int(found[0])
    finally:
        connection.close()


def _digest(database: Path) -> str:
    return hashlib.sha256(database.read_bytes()).hexdigest()


def test_preview_plans_the_create_invoke_commits_and_leaves_no_trace(tmp_path: Path) -> None:
    context, database = _context(tmp_path)
    parameters = _parameters(context, quantity=5)
    before = _digest(database)

    plan = _preview(context, parameters)

    assert len(plan.creates) == 1
    planned = _create_values(plan.creates[0])
    assert planned == {
        "product_id": "product-1",
        "warehouse_id": "warehouse-1",
        "supplier_id": "supplier-1",
        "quantity": 5,
        "request_key": "attempt-1",
    }
    # The handler pins all three proposal rows for the commit-time recheck.
    assert {guard.resource for guard in plan.guards} == {
        "replenishment.product",
        "replenishment.warehouse",
        "replenishment.supplier",
    }
    assert _orders(database) == []
    assert _ledger_count(database) == 0
    assert _digest(database) == before

    result = invoke_create_order(
        context,
        product=cast(VersionedRef[Product], parameters["product"]),
        warehouse=cast(VersionedRef[Warehouse], parameters["warehouse"]),
        supplier=cast(VersionedRef[Supplier], parameters["supplier"]),
        quantity=5,
        reason="shortage",
        request_key="attempt-1",
    )

    assert result.attempt.code == "COMMITTED"
    committed = _orders(database)
    assert len(committed) == 1
    order_id, product_id, warehouse_id, supplier_id, quantity, request_key = committed[0]
    assert (product_id, warehouse_id, supplier_id, quantity, request_key) == (
        "product-1",
        "warehouse-1",
        "supplier-1",
        5,
        "attempt-1",
    )
    # The preview's derived identity is domain-separated from the commit's:
    # a preview never reveals the official order identity.
    assert plan.creates[0].key != order_id


def test_shared_rule_moves_preview_and_invoke_together(tmp_path: Path) -> None:
    context, database = _context(tmp_path)

    rejected_params = _parameters(context, quantity=0, request_key="zero-attempt")
    with pytest.raises(BusinessRejected, match="quantity_must_be_positive"):
        _preview(context, rejected_params)
    rejected = invoke_create_order(
        context,
        product=cast(VersionedRef[Product], rejected_params["product"]),
        warehouse=cast(VersionedRef[Warehouse], rejected_params["warehouse"]),
        supplier=cast(VersionedRef[Supplier], rejected_params["supplier"]),
        quantity=0,
        reason="shortage",
        request_key="zero-attempt",
    )
    assert rejected.attempt.code == "REJECTED"
    assert _orders(database) == []

    seven_params = _parameters(context, quantity=7, request_key="seven-attempt")
    plan = _preview(context, seven_params)
    assert _create_values(plan.creates[0])["quantity"] == 7
    result = invoke_create_order(
        context,
        product=cast(VersionedRef[Product], seven_params["product"]),
        warehouse=cast(VersionedRef[Warehouse], seven_params["warehouse"]),
        supplier=cast(VersionedRef[Supplier], seven_params["supplier"]),
        quantity=7,
        reason="shortage",
        request_key="seven-attempt",
    )
    assert result.attempt.code == "COMMITTED"
    assert _orders(database)[0][4] == 7


def test_preview_runs_when_the_data_file_is_read_only(tmp_path: Path) -> None:
    context, database = _context(tmp_path)
    parameters = _parameters(context, quantity=5)
    database.chmod(0o444)
    try:
        plan = preview_action(
            linked=context.wiring.linked,
            action=CREATE_PURCHASE_ORDER,
            bound=context.wiring.bound,
            provider=context.wiring.provider,
            principal=context.principal,
            grants=context.grants,
            parameters=parameters,
        )
    finally:
        database.chmod(0o644)

    assert _create_values(plan.creates[0])["quantity"] == 5
    assert _orders(database) == []
    assert _ledger_count(database) == 0


def test_preview_without_invoke_permission_is_refused(tmp_path: Path) -> None:
    context, _database = _context(tmp_path)
    provider = _ReadOnlyProvider(context.wiring.provider)
    stranger = Principal(
        context.principal.identity,
        context.principal.tenant,
        frozenset(
            permission
            for permission in context.principal.permissions
            if permission != CREATE_PURCHASE_ORDER_PERMISSION
        ),
    )
    with pytest.raises(InvokeDenied):
        preview_action(
            linked=context.wiring.linked,
            action=CREATE_PURCHASE_ORDER,
            bound=context.wiring.bound,
            provider=provider,
            principal=stranger,
            grants=context.grants,
            parameters=_parameters(context, quantity=5),
        )
    assert provider.resolve_calls == 0


def _preview_with(
    context: OrderContext,
    parameters: Mapping[str, object],
    *,
    principal: Principal,
    grants: Mapping[DefinitionKey, ReadGrant],
    provider: _ReadOnlyProvider,
    authorize_plan: Callable[[tuple[GuardedWrite, ...], tuple[GuardedCreate, ...]], None]
    | None = None,
):
    return preview_action(
        linked=context.wiring.linked,
        action=CREATE_PURCHASE_ORDER,
        bound=context.wiring.bound,
        provider=provider,
        principal=principal,
        grants=grants,
        parameters=parameters,
        authorize_plan=authorize_plan,
    )


def test_preview_consults_plan_authority_before_returning_the_plan(tmp_path: Path) -> None:
    context, database = _context(tmp_path)
    parameters = _parameters(context, quantity=5)
    before = _digest(database)
    observed: list[tuple[tuple[GuardedWrite, ...], tuple[GuardedCreate, ...]]] = []

    def deny(writes: tuple[GuardedWrite, ...], creates: tuple[GuardedCreate, ...]) -> None:
        observed.append((writes, creates))
        raise PermissionError("field write denied.")

    with pytest.raises(InvokeDenied) as refused:
        _preview_with(
            context,
            parameters,
            principal=context.principal,
            grants=context.grants,
            provider=_ReadOnlyProvider(context.wiring.provider),
            authorize_plan=deny,
        )
    assert "product-1" not in str(refused.value)
    assert len(observed) == 1
    denied_writes, denied_creates = observed[0]
    assert denied_writes == ()
    assert len(denied_creates) == 1
    assert _create_values(denied_creates[0])["quantity"] == 5
    assert _orders(database) == []
    assert _ledger_count(database) == 0
    assert _digest(database) == before

    def allow(writes: tuple[GuardedWrite, ...], creates: tuple[GuardedCreate, ...]) -> None:
        observed.append((writes, creates))

    plan = _preview_with(
        context,
        parameters,
        principal=context.principal,
        grants=context.grants,
        provider=_ReadOnlyProvider(context.wiring.provider),
        authorize_plan=allow,
    )
    assert _create_values(plan.creates[0]) == _create_values(denied_creates[0])
    assert plan.creates[0].key == denied_creates[0].key
    assert _digest(database) == before


def test_preview_refuses_when_a_read_grant_is_not_live(tmp_path: Path) -> None:
    context, database = _context(tmp_path)
    parameters = _parameters(context, quantity=5)
    before = _digest(database)
    product_grant = context.grants[PRODUCT]
    wrong_tenant_grants = {
        **context.grants,
        PRODUCT: ReadGrant(
            product_grant.principal,
            product_grant.definition,
            "other-tenant",
            product_grant.scopes,
            product_grant.permission,
        ),
    }
    revoked_grants = {
        **context.grants,
        PRODUCT: ReadGrant(
            product_grant.principal,
            product_grant.definition,
            product_grant.tenant,
            product_grant.scopes,
            product_grant.permission + ".revoked",
        ),
    }
    cases = (
        (context.principal, wrong_tenant_grants),
        (
            Principal(
                context.principal.identity,
                "other-tenant",
                context.principal.permissions,
            ),
            context.grants,
        ),
        (context.principal, revoked_grants),
    )
    for principal, grants in cases:
        provider = _ReadOnlyProvider(context.wiring.provider)
        with pytest.raises(InvokeDenied) as refused:
            _preview_with(
                context,
                parameters,
                principal=principal,
                grants=grants,
                provider=provider,
            )
        assert "other-tenant" not in str(refused.value)
        assert provider.resolve_calls == 0
    assert _orders(database) == []
    assert _ledger_count(database) == 0
    assert _digest(database) == before


def test_preview_refuses_without_a_grant_for_a_ref_or_the_create_target(
    tmp_path: Path,
) -> None:
    context, database = _context(tmp_path)
    parameters = _parameters(context, quantity=5)
    before = _digest(database)

    provider = _ReadOnlyProvider(context.wiring.provider)
    without_ref_grant = {key: grant for key, grant in context.grants.items() if key != PRODUCT}
    with pytest.raises(InvokeDenied):
        _preview_with(
            context,
            parameters,
            principal=context.principal,
            grants=without_ref_grant,
            provider=provider,
        )
    assert provider.resolve_calls == 0

    provider = _ReadOnlyProvider(context.wiring.provider)
    without_create_grant = {
        key: grant for key, grant in context.grants.items() if key != PURCHASE_ORDER
    }
    with pytest.raises(InvokeDenied):
        _preview_with(
            context,
            parameters,
            principal=context.principal,
            grants=without_create_grant,
            provider=provider,
        )
    assert _orders(database) == []
    assert _ledger_count(database) == 0
    assert _digest(database) == before


_NOTE = DefinitionKey("previewplan.note", "1.0.0")
_APPROVE_NOTE = DefinitionKey("previewplan.approve_note", "1.0.0")
_NOTIFY_NOTE = DefinitionKey("previewplan.notify_note", "1.0.0")
_PERM = "previewplan.invoke"


class _Note(ObjectType):
    identity = _NOTE.identity
    version = _NOTE.version
    keyType = "N"

    status: str
    amount: int


class _Notice(Value):
    identity = "previewplan.notice"
    version = "1.0.0"

    note: str


class _Notify(Effect):
    identity = "previewplan.notify"
    version = "1.0.0"
    payload = _Notice
    dedupKey = ("note",)


class _ApproveNote(Action):
    identity = _APPROVE_NOTE.identity
    version = _APPROVE_NOTE.version

    note: ObjectRef[_Note]

    reads = (_Note,)
    writes = (_Note,)
    permission = _PERM
    approval = Approval.conditional(
        when=Param("note").amount >= 100,
        role="previewplan.director",
        self_approval=False,
    )

    def handler(self, ctx: HandlerCtx, note: _Note) -> None:
        raise AssertionError("an approval action must never be planned by preview")


class _NotifyNote(Action):
    identity = _NOTIFY_NOTE.identity
    version = _NOTIFY_NOTE.version

    note: ObjectRef[_Note]

    reads = (_Note,)
    writes = (_Note,)
    permission = _PERM
    effects = (_Notify,)

    def handler(self, ctx: HandlerCtx, note: _Note) -> None:
        raise AssertionError("an effect action must not run without a suitable outbox binding")


class _PreviewLab(Module):
    identity = "previewplan.lab"
    version = "1.0.0"
    exports = (_Note, _ApproveNote, _NotifyNote, _Notice, _Notify)


def _lab_linked() -> LinkedDeclarations:
    return link(
        load(ModuleDeclarations(_PreviewLab, (_Note, _ApproveNote, _NotifyNote, _Notice, _Notify)))
    )


def _lab_deployment() -> Deployment:
    return Deployment(
        providers=(
            Provider(
                "lab-db",
                "sqlite",
                frozenset({Capability.ATOMIC_TRANSACTION, Capability.OUTBOX}),
                "sqlite:outbox",
            ),
        ),
        enlistments=(
            Enlistment(_NOTE.identity, "lab-db", "sqlite:main"),
            Enlistment("codology.outbox", "lab-db", "sqlite:main"),
        ),
    )


def test_preview_refuses_approval_action_before_any_resolution(tmp_path: Path) -> None:
    context, database = _context(tmp_path)
    before = _digest(database)
    provider = _ReadOnlyProvider(context.wiring.provider)
    linked = _lab_linked()
    deployment = _lab_deployment()
    principal = Principal("alice", "lab", frozenset({_PERM}))
    with pytest.raises(InvokeDenied):
        preview_action(
            linked=linked,
            action=_APPROVE_NOTE,
            bound=bind_action(snapshot(linked), deployment, _APPROVE_NOTE),
            provider=provider,
            principal=principal,
            grants={},
            parameters={},
        )
    # The prerequisite refusal resolved no object and touched no durable
    # state: no row was read toward a handler, no workflow or ledger
    # record was made.
    assert provider.resolve_calls == 0
    assert _ledger_count(database) == 0
    assert _digest(database) == before

    # A caller without the invoke permission learns nothing about the
    # approval prerequisite: the permission refusal comes first.
    outsider = Principal("mallory", "lab", frozenset())
    with pytest.raises(InvokeDenied) as refused:
        preview_action(
            linked=linked,
            action=_APPROVE_NOTE,
            bound=bind_action(snapshot(linked), deployment, _APPROVE_NOTE),
            provider=provider,
            principal=outsider,
            grants={},
            parameters={},
        )
    assert "approval" not in str(refused.value)
    assert provider.resolve_calls == 0


def test_preview_denies_effect_action_when_outbox_binding_is_unsuitable(
    tmp_path: Path,
) -> None:
    context, database = _context(tmp_path)
    before = _digest(database)
    provider = _ReadOnlyProvider(context.wiring.provider)
    linked = _lab_linked()
    bound = bind_action(snapshot(linked), _lab_deployment(), _NOTIFY_NOTE)
    principal = Principal("alice", "lab", frozenset({_PERM}))

    # A bound without the effect's outbox binding must refuse before the
    # handler runs — previewing an outline of an intent nothing could
    # publish would promise a send the integration cannot deliver.
    with pytest.raises(InvokeDenied) as refused:
        preview_action(
            linked=linked,
            action=_NOTIFY_NOTE,
            bound=replace(bound, effects=()),
            provider=provider,
            principal=principal,
            grants={},
            parameters={},
        )

    assert str(refused.value) == "the declared effect integration is not bound for this preview."
    assert provider.resolve_calls == 0
    assert _ledger_count(database) == 0
    assert _digest(database) == before


def _typed_preview(
    context: OrderContext,
    parameters: Mapping[str, object],
    *,
    principal: Principal | None = None,
    provider: _ReadOnlyProvider | None = None,
    authorize_plan: Callable[[tuple[GuardedWrite, ...], tuple[GuardedCreate, ...]], None]
    | None = None,
) -> PreviewResult:
    return preview_result(
        linked=context.wiring.linked,
        action=CREATE_PURCHASE_ORDER,
        bound=context.wiring.bound,
        provider=provider or _ReadOnlyProvider(context.wiring.provider),
        principal=principal or context.principal,
        grants=context.grants,
        parameters=parameters,
        authorize_plan=authorize_plan,
    )


def _planned_fields(create: PlannedCreate) -> dict[str, object]:
    return {assignment.column: assignment.value for assignment in create.values}


def test_typed_preview_would_create_matches_the_committed_create(tmp_path: Path) -> None:
    context, database = _context(tmp_path)
    parameters = _parameters(context, quantity=5)
    before = _digest(database)
    preview_key = _preview(context, parameters).creates[0].key

    result = _typed_preview(context, parameters)

    assert result.kind == "planned"
    assert result.would_create
    assert result.detail is None
    assert result.writes == ()
    assert len(result.creates) == 1
    planned = result.creates[0]
    assert planned.resource == PURCHASE_ORDER.identity
    fields = _planned_fields(planned)
    assert fields == {
        "product_id": "product-1",
        "warehouse_id": "warehouse-1",
        "supplier_id": "supplier-1",
        "quantity": 5,
        "request_key": "attempt-1",
    }
    # The consumer view is separate from a committed result and carries no
    # writer-facing handle: no key (preview-derived or committed), tenant,
    # scopes, execution or request identity to feed a writer.
    assert not isinstance(result, ActionResult)
    for owner in (result, planned):
        for attr in ("key", "tenant", "scopes", "version", "execution", "attempt"):
            assert not hasattr(owner, attr)
    assert preview_key not in repr(result)
    assert _orders(database) == []
    assert _ledger_count(database) == 0
    assert _digest(database) == before

    committed = invoke_create_order(
        context,
        product=cast(VersionedRef[Product], parameters["product"]),
        warehouse=cast(VersionedRef[Warehouse], parameters["warehouse"]),
        supplier=cast(VersionedRef[Supplier], parameters["supplier"]),
        quantity=5,
        reason="shortage",
        request_key="attempt-1",
    )
    assert committed.attempt.code == "COMMITTED"
    # Independent observer: the committed row carries the planned destination
    # and quantity, while its official order id stays out of the preview.
    observed = _orders(database)
    assert len(observed) == 1
    order_id, product_id, warehouse_id, supplier_id, quantity, request_key = observed[0]
    assert (product_id, warehouse_id, supplier_id, quantity, request_key) == (
        fields["product_id"],
        fields["warehouse_id"],
        fields["supplier_id"],
        fields["quantity"],
        fields["request_key"],
    )
    assert order_id not in repr(result)


def test_typed_preview_reports_a_business_violation_for_non_positive_quantity(
    tmp_path: Path,
) -> None:
    context, database = _context(tmp_path)
    before = _digest(database)
    for quantity in (0, -3):
        result = _typed_preview(
            context,
            _parameters(context, quantity=quantity, request_key=f"bad-{quantity}"),
        )
        assert result.kind == "rejected"
        assert not result.would_create
        assert result.detail == "quantity_must_be_positive"
        assert result.creates == () and result.writes == ()
        assert not isinstance(result, ActionResult)
    assert _orders(database) == []
    assert _ledger_count(database) == 0
    assert _digest(database) == before


def test_typed_preview_reports_stale_when_the_world_moves(tmp_path: Path) -> None:
    context, database = _context(tmp_path)
    parameters = _parameters(context, quantity=5)
    connection = sqlite3.connect(database)
    try:
        connection.execute("UPDATE products SET version = version + 1 WHERE id = ?", (_PRODUCT_ID,))
        connection.commit()
    finally:
        connection.close()
    before = _digest(database)

    result = _typed_preview(context, parameters)

    assert result.kind == "stale"
    assert not result.would_create
    assert result.detail == "the resolved world changed during planning; re-read and recompute."
    assert result.creates == () and result.writes == ()
    assert _PRODUCT_ID not in repr(result)
    assert _orders(database) == []
    assert _ledger_count(database) == 0
    assert _digest(database) == before


def test_typed_preview_reports_denied_without_a_plan(tmp_path: Path) -> None:
    context, database = _context(tmp_path)
    parameters = _parameters(context, quantity=5)
    before = _digest(database)
    stranger = Principal(
        context.principal.identity,
        context.principal.tenant,
        frozenset(
            permission
            for permission in context.principal.permissions
            if permission != CREATE_PURCHASE_ORDER_PERMISSION
        ),
    )
    provider = _ReadOnlyProvider(context.wiring.provider)
    refused = _typed_preview(context, parameters, principal=stranger, provider=provider)
    assert refused.kind == "denied"
    assert not refused.would_create
    assert refused.detail == "the requester lacks the action's invoke permission."
    assert refused.creates == () and refused.writes == ()
    assert provider.resolve_calls == 0

    def deny(writes: tuple[GuardedWrite, ...], creates: tuple[GuardedCreate, ...]) -> None:
        raise PermissionError("field write denied.")

    denied_plan = _typed_preview(context, parameters, authorize_plan=deny)
    assert denied_plan.kind == "denied"
    assert denied_plan.detail == "the plan authority refused this plan."
    assert denied_plan.creates == () and denied_plan.writes == ()
    assert _PRODUCT_ID not in repr(denied_plan)
    assert _orders(database) == []
    assert _ledger_count(database) == 0
    assert _digest(database) == before


def test_a_refused_preview_result_cannot_carry_a_plan() -> None:
    create = PlannedCreate("replenishment.purchase_order", (Assignment("quantity", "set", 5),))
    effect = PlannedEffect(DefinitionKey("previewplan.notify", "1.0.0"))
    with pytest.raises(ValueError, match="no planned mutations"):
        PreviewResult(kind="denied", creates=(create,), detail="refused.")
    with pytest.raises(ValueError, match="no planned mutations"):
        PreviewResult(kind="denied", effects=(effect,), detail="refused.")
    with pytest.raises(ValueError, match="no refusal detail"):
        PreviewResult(kind="planned", creates=(create,), detail="refused.")
