"""Resumed-create boundary on the lab PostgreSQL profile: refused, not wired.

Env-gated PostgreSQL cases (``REPL_LAB_PG_URL``, the lab owner connection)
run against the ``repl_lab`` schema through the product PostgreSQL adapter
with a separate owner observer session. The backend-free case drives the
shared engine resume gate on the SQLite resume rig, because the lab profile
cannot reach ``resume()`` at all: it selected no approval capability and
declares no decision/audit/outcome tables, so no approval provider or resume
unit can be opened for it. That engine case proves the gate mapping shared
with the PostgreSQL seam; it is not PostgreSQL evidence, and no case here
claims a resumed create committed.

Refused at each layer, with no order or ledger row committed outside a unit:

- profile: selecting the approval capability is refused at bind for missing
  decision/audit/outcome tables, and the approval provider refuses a binding
  that did not select approval;
- engine recompute on the real PostgreSQL provider: the handler runs, then
  its create registration is refused because a recomputed execution accepts
  no create registrations; without the live invoke permission the same
  recompute refuses before the handler runs;
- engine resume gate: after a committed approval decision, ``resume()``
  returns ``DENIED``, opens no resume unit, and leaves the execution in
  ``AWAITING_APPROVAL`` with no business row, ledger transition or outcome.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import psycopg
import pytest
from psycopg import sql

from codology import (
    Deployment,
    Enlistment,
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
from codology.actions.binding import BoundAction, Capability
from codology.actions.decision import approve
from codology.actions.engine import (
    HandlerCtx,
    InvokeDenied,
    ResolvedObject,
    invoke,
    recompute_action,
)
from codology.actions.resume import resume
from codology.adapters.postgres.adapter import BoundPostgres, bind_postgres
from codology.adapters.postgres.binding import (
    CapabilityUnavailable,
    PostgresAuxiliaries,
    PostgresBindingRequest,
    PostgresCapability,
    PostgresHost,
)
from codology.declarations import Action, CommitRequirement, Module, ObjectRef, all_of
from codology.declarations.behavior import Approval, Param
from codology.model.linking import LinkedDeclarations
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
from tests.resume_support import (
    ORDER_KEY,
    ROLE,
    HookedProvider,
    approver,
    database,
    deployment,
    grant,
    grants,
    rows,
)
from tests.resume_support import (
    PurchaseOrder as ResumePurchaseOrder,
)
from tests.resume_support import (
    principal as resume_principal,
)
from tests.resume_support import (
    sqlite as resume_sqlite,
)
from tests.test_postgres_create import (
    _counts,  # pyright: ignore[reportPrivateUsage]
    _grant_missing,  # pyright: ignore[reportPrivateUsage]
    _ledger,  # pyright: ignore[reportPrivateUsage]
    _qualified,  # pyright: ignore[reportPrivateUsage]
    _resources,  # pyright: ignore[reportPrivateUsage]
    _role_dsn,  # pyright: ignore[reportPrivateUsage]
)

_SCHEMA = "repl_lab"
_SESSION = "replenishment-write"
_PRINCIPAL = "replenishment-orderer"
_TENANT = "lab"
_SCOPE = "lab"
_RUN = uuid.uuid4().hex[:8]
APPROVED_ORDER = DefinitionKey("replenishment.approved_purchase_order", "1.0.0")
APPROVED_ORDER_PERMISSION = f"{APPROVED_ORDER.identity}.invoke"

PG_HANDLER_COUNTS = {"approved_order": 0}


class ApprovedPurchaseOrder(Action):
    """Approval-declared Action whose handler registers the purchase-order create."""

    identity = APPROVED_ORDER.identity
    version = APPROVED_ORDER.version
    product: ObjectRef[Product]
    warehouse: ObjectRef[Warehouse]
    supplier: ObjectRef[Supplier]
    quantity: int
    reason: str
    request_key: str

    reads = (Product, Warehouse, Supplier)
    writes = (PurchaseOrder,)
    permission = APPROVED_ORDER_PERMISSION
    commitRequirement = CommitRequirement.ATOMIC
    approval = Approval.conditional(
        when=all_of(Param("quantity") >= 1, Param("reason") != ""),
        role="order_approver",
        self_approval=False,
    )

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
        PG_HANDLER_COUNTS["approved_order"] += 1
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


class ApprovedOrderCatalog(Module):
    """Ownership boundary for the approval-declared replenishment Action."""

    identity = "replenishment.approved_orders"
    version = "1.0.0"
    exports = (ApprovedPurchaseOrder,)


def _linked() -> LinkedDeclarations:
    return link(
        load(
            REPLENISHMENT_GROUP,
            PURCHASE_ORDER_GROUP,
            ModuleDeclarations(ApprovedOrderCatalog, (ApprovedPurchaseOrder,)),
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
    return bind_action(snapshot(_linked()), deployment, APPROVED_ORDER)


@dataclass(slots=True)
class Lab:
    owner: psycopg.Connection[tuple[Any, ...]]
    writer_dsn: str
    reader_dsn: str
    bound: BoundPostgres
    bound_action: BoundAction


@pytest.fixture(scope="module")
def lab() -> Iterator[Lab]:
    owner_url = os.environ.get("REPL_LAB_PG_URL")
    if not owner_url:
        pytest.skip("REPL_LAB_PG_URL is not set; the lab PostgreSQL resume case is not evaluated.")
    owner = psycopg.connect(owner_url, autocommit=True)
    writer_pw = "replenishment-writer-" + uuid.uuid4().hex
    reader_pw = "replenishment-reader-" + uuid.uuid4().hex
    for role, password in (("repl_writer", writer_pw), ("repl_reader", reader_pw)):
        owner.execute(
            sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(role), sql.Literal(password))
        )
    _grant_missing(owner, "repl_reader")
    _grant_missing(owner, "repl_writer")
    writer_dsn = _role_dsn(owner_url, "repl_writer", writer_pw)
    reader_dsn = _role_dsn(owner_url, "repl_reader", reader_pw)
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
            frozenset(
                {
                    PostgresCapability.READ_REF,
                    PostgresCapability.LINK,
                    PostgresCapability.ATOMIC,
                    PostgresCapability.CREATE,
                }
            ),
            PostgresAuxiliaries(ledger=_ledger()),
        )
    )
    state = Lab(
        owner=owner,
        writer_dsn=writer_dsn,
        reader_dsn=reader_dsn,
        bound=bound,
        bound_action=_deployment_action(),
    )
    try:
        yield state
    finally:
        owner.execute(
            sql.SQL("DELETE FROM {} WHERE principal = %s AND request_key LIKE %s").format(
                _qualified("request_ledger")
            ),
            (_PRINCIPAL, f"replenishment-{_RUN}-%"),
        )
        owner.close()


@pytest.fixture(autouse=True)
def counts() -> dict[str, int]:
    """Reset the PostgreSQL handler counter for each test."""
    for name in PG_HANDLER_COUNTS:
        PG_HANDLER_COUNTS[name] = 0
    return PG_HANDLER_COUNTS


def _principal(
    *, approved_permission: bool = True
) -> tuple[Principal, dict[DefinitionKey, ReadGrant]]:
    permissions = {
        f"{definition.identity}.read"
        for definition in (PRODUCT, WAREHOUSE, SUPPLIER, PURCHASE_ORDER)
    }
    if approved_permission:
        permissions.add(APPROVED_ORDER_PERMISSION)
    principal = Principal(_PRINCIPAL, _TENANT, frozenset(permissions))
    grants = {
        definition: ReadGrant(
            _PRINCIPAL, definition, _TENANT, (_SCOPE,), f"{definition.identity}.read"
        )
        for definition in (PRODUCT, WAREHOUSE, SUPPLIER, PURCHASE_ORDER)
    }
    return principal, grants


def _refs(
    bound: BoundPostgres,
    principal: Principal,
    grants: Mapping[DefinitionKey, ReadGrant],
) -> dict[str, object]:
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


def test_profile_cannot_bind_approval_or_open_resume_provider(lab: Lab) -> None:
    tables = {
        str(row[0])
        for row in lab.owner.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = %s",
            (_SCHEMA,),
        ).fetchall()
    }
    assert {"purchase_orders", "request_ledger"} <= tables
    assert tables.isdisjoint({"approval_decisions", "approval_audit", "approval_resume_outcomes"})
    before = _counts(lab.owner)

    with pytest.raises(CapabilityUnavailable, match="decision, audit and outcome"):
        bind_postgres(
            PostgresBindingRequest(
                PostgresHost(
                    _SCHEMA,
                    lab.writer_dsn,
                    "replenishment-create-v1",
                    "repl_writer",
                    "repl_reader",
                    lab.reader_dsn,
                ),
                _resources(),
                frozenset(
                    {
                        PostgresCapability.READ_REF,
                        PostgresCapability.LINK,
                        PostgresCapability.ATOMIC,
                        PostgresCapability.CREATE,
                        PostgresCapability.APPROVAL,
                    }
                ),
                PostgresAuxiliaries(ledger=_ledger()),
            )
        )
    with pytest.raises(CapabilityUnavailable, match="does not include the requested capability"):
        lab.bound.approval_provider(_SESSION)
    assert _counts(lab.owner) == before


def test_recompute_refuses_create_registration_on_postgres_provider(lab: Lab) -> None:
    principal, grants = _principal()
    parameters = {
        **_refs(lab.bound, principal, grants),
        "quantity": 7,
        "reason": "replenishment resumed create",
        "request_key": f"replenishment-{_RUN}-resume",
    }
    before = _counts(lab.owner)
    with pytest.raises(InvokeDenied, match="does not accept create registrations"):
        recompute_action(
            linked=_linked(),
            action=APPROVED_ORDER,
            bound=lab.bound_action,
            provider=lab.bound.transaction_provider(_SESSION),
            principal=principal,
            grants=grants,
            parameters=parameters,
            allow_version_change=True,
        )
    assert PG_HANDLER_COUNTS["approved_order"] == 1
    assert _counts(lab.owner) == before


def test_recompute_refuses_without_live_permission(lab: Lab) -> None:
    principal, grants = _principal(approved_permission=False)
    parameters = {
        **_refs(lab.bound, principal, grants),
        "quantity": 7,
        "reason": "replenishment resumed create",
        "request_key": f"replenishment-{_RUN}-resume-denied",
    }
    before = _counts(lab.owner)
    with pytest.raises(InvokeDenied, match="invoke permission"):
        recompute_action(
            linked=_linked(),
            action=APPROVED_ORDER,
            bound=lab.bound_action,
            provider=lab.bound.transaction_provider(_SESSION),
            principal=principal,
            grants=grants,
            parameters=parameters,
            allow_version_change=True,
        )
    assert PG_HANDLER_COUNTS["approved_order"] == 0
    assert _counts(lab.owner) == before


# --- Backend-free engine resume gate (shared seam, not PostgreSQL evidence) ---

CREATE_APPROVED = DefinitionKey("procurement.create_approved_order", "1.0.0")
CREATE_APPROVED_PERMISSION = "purchase_order.create_approved"
RESUME_HANDLER_COUNTS = {"create_approved": 0}


class CreateApprovedOrder(Action):
    """Approval-declared Action registering a new purchase order on resume recompute."""

    identity = CREATE_APPROVED.identity
    version = CREATE_APPROVED.version
    order: ObjectRef[ResumePurchaseOrder]
    amount: int
    reason: str

    reads = (ResumePurchaseOrder,)
    writes = (ResumePurchaseOrder,)
    permission = CREATE_APPROVED_PERMISSION
    approval = Approval.conditional(
        when=all_of(Param("order").amount >= 100_000, Param("reason") != ""),
        role=ROLE,
        self_approval=False,
    )

    def handler(
        self, ctx: HandlerCtx, order: ResumePurchaseOrder, amount: int, reason: str
    ) -> None:
        RESUME_HANDLER_COUNTS["create_approved"] += 1
        resolved_order = cast(ResolvedObject[ResumePurchaseOrder], order)
        ctx.uow.register_guard(resolved_order)
        ctx.uow.register_create(
            ORDER_KEY,
            key="PO-2",
            status="PENDING",
            amount=amount,
        )


class CreateProcurement(Module):
    """Ownership boundary for the create-on-resume engine case."""

    identity = "procurement.create_on_resume"
    version = "1.0.0"
    exports = (ResumePurchaseOrder, CreateApprovedOrder)


CREATE_GRAPH = link(
    load(ModuleDeclarations(CreateProcurement, (ResumePurchaseOrder, CreateApprovedOrder)))
)


def test_resume_refuses_create_after_approval_and_opens_no_resume_unit(tmp_path: Path) -> None:
    from tests.resume_support import HostAuthority
    from tests.resume_support import provider as resume_provider

    RESUME_HANDLER_COUNTS["create_approved"] = 0
    path = database(tmp_path)
    pro = resume_provider(path)
    requester = resume_principal(CREATE_APPROVED_PERMISSION)
    bound = bind_action(snapshot(CREATE_GRAPH), deployment(), CREATE_APPROVED)
    order_ref = (
        query(
            provider=pro,
            principal=requester,
            grant=grant(ORDER_KEY),
            from_=ORDER_KEY,
            target=ResumePurchaseOrder,
            order=OrderBy("id"),
            limit=10,
        )
        .rows[0]
        .as_ref()
    )
    waiting = invoke(
        linked=CREATE_GRAPH,
        action=CREATE_APPROVED,
        bound=bound,
        provider=pro,
        principal=requester,
        grants=grants(),
        parameters={"order": order_ref, "amount": 5_000, "reason": "create after approval"},
        request_key="tenant-a:alice:create-approved:PO-2:001",
    )
    assert waiting.attempt.code == "AWAITING_APPROVAL"
    assert waiting.execution is not None and waiting.execution.required_approval is not None
    assert RESUME_HANDLER_COUNTS["create_approved"] == 1
    assert [row[0] for row in rows(path, "purchase_orders")] == ["PO-1"]

    approval = waiting.execution.required_approval
    decision = approve(
        provider=pro,
        authority_provider=HostAuthority(permissions=(CREATE_APPROVED_PERMISSION,)),
        principal=approver(),
        execution_id=waiting.execution.execution_id,
        callback_key=approval.callback_key,
        expected_intent_fingerprint=approval.intent_fingerprint,
        reason="create confirmed",
    )
    assert decision.decision is not None

    resume_unit_calls: list[int] = []
    hooked = HookedProvider(resume_sqlite(path), before_unit=lambda: resume_unit_calls.append(1))
    result = resume(
        provider=hooked,
        revisions=(CREATE_GRAPH,),
        bound=bound,
        principal=requester,
        grants=grants(),
        execution_id=waiting.execution.execution_id,
        callback_key=approval.callback_key,
        authority_provider=HostAuthority(permissions=(CREATE_APPROVED_PERMISSION,)),
    )

    assert result.attempt.code == "DENIED"
    assert "does not accept create registrations" in (result.attempt.detail or "")
    assert RESUME_HANDLER_COUNTS["create_approved"] == 2
    assert resume_unit_calls == []
    ledger = rows(path, "request_ledger")
    assert len(ledger) == 1 and ledger[0][7] == "AWAITING_APPROVAL"
    assert [row[0] for row in rows(path, "purchase_orders")] == ["PO-1"]
    assert rows(path, "approval_resume_outcomes") == []
    assert len(rows(path, "approval_decisions")) == 1
