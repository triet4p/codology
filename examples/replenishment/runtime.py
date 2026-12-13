"""Place a replenishment order through the engine under a demo-owned context.

The trusted context here is the only place the order principal and its local
read grants are assembled: callers name a database file and a request key,
never their own authority, tenant or scopes. The first replenishment
proposal with a positive quantity selects the product of the attempt; its
row is then re-read under the context's own grants, and the warehouse and
supplier links, quantity and reason are taken from that guarded re-read —
through the declared quantity Function over the values the guard pinned —
so the committed order always reflects the state at guard time, never the
earlier decision read. The engine receives the refs it can resolve and
guard, and the scoped request key travels into the invocation. A committed
attempt is reported from the engine result itself — the created row identity comes
from the execution the engine accepted — and any other outcome, refusal or
exception is reported as a failure, never as a placed order. The composed
variant selects and re-reads the same proposal, then invokes the
coordinating root under a composed context, so the declared child's typed
create is dispatched, plan-authorized and committed inside the root's one
unit of work.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING

from codology.actions.engine import invoke
from codology.actions.planning import PreviewResult, preview_result
from codology.actions.ports import GuardedCreate, GuardedWrite, ResourceSpec
from codology.actions.results import ActionResult
from codology.model.snapshot import DefinitionKey
from codology.read.query import (
    Comparison,
    OrderBy,
    Principal,
    QueryRow,
    ReadGrant,
    VersionedRef,
    query,
)
from examples.replenishment.action import (
    CREATE_PURCHASE_ORDER,
    CREATE_PURCHASE_ORDER_PERMISSION,
    PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
    PLACE_PURCHASE_ORDER_FROM_PROPOSAL_PERMISSION,
)
from examples.replenishment.binding import (
    ORDERER_IDENTITY,
    SCOPE,
    TENANT,
    OrderWiring,
    bind_composed_order,
    bind_order,
    read_permission,
)
from examples.replenishment.decision import (
    ReplenishmentProposal,
    decide_database,
    decide_inventory,
)
from examples.replenishment.model import (
    PRODUCT,
    PURCHASE_ORDER,
    SUPPLIER,
    WAREHOUSE,
    Product,
    PurchaseOrder,
    Supplier,
    Warehouse,
)
from examples.replenishment.read import ProductReport, PurchaseOrderReport, RelatedReport
from examples.replenishment.read_profile import PostgresOrderWiring, bind_postgres_lab_order

if TYPE_CHECKING:
    from codology.adapters.postgres.adapter import PostgresReadProvider
    from codology.adapters.sqlite.provider import SQLiteProvider

_ORDER_DEFINITIONS = (WAREHOUSE, SUPPLIER, PRODUCT, PURCHASE_ORDER)


class OrderRefused(RuntimeError):
    """The engine did not commit the order; no row was reported as placed."""

    code: str

    def __init__(self, code: str, detail: str | None) -> None:
        self.code = code
        super().__init__(f"{code}: {detail}" if detail else code)


@dataclass(frozen=True, slots=True)
class OrderContext:
    """Demo-owned authority for one order attempt over one exact file."""

    wiring: OrderWiring
    principal: Principal
    grants: Mapping[DefinitionKey, ReadGrant]

    def read_row[T](self, definition: DefinitionKey, target_type: type[T], key: str) -> QueryRow[T]:
        """Read one row under this context's grants, keeping its values."""
        page = query(
            provider=self.wiring.provider,
            principal=self.principal,
            grant=self.grants[definition],
            from_=definition,
            target=target_type,
            order=OrderBy("id"),
            predicate=Comparison("id", "==", key),
        )
        if len(page.rows) != 1:
            raise LookupError(f"row {key!r} of {definition.identity!r} is not readable.")
        return page.rows[0]

    def read_ref[T](
        self, definition: DefinitionKey, target_type: type[T], key: str
    ) -> VersionedRef[T]:
        """Read one row under this context's grants and issue its ref."""
        return self.read_row(definition, target_type, key).as_ref()


def _assemble_order_context(wiring: OrderWiring, permissions: frozenset[str]) -> OrderContext:
    """Assemble the trusted context over one bound wiring.

    The principal, its permissions and every read grant are owned here;
    nothing about authority is accepted from the caller.
    """
    principal = Principal(ORDERER_IDENTITY, TENANT, permissions)
    grants = MappingProxyType(
        {
            definition: ReadGrant(
                ORDERER_IDENTITY,
                definition,
                TENANT,
                (SCOPE,),
                read_permission(definition),
            )
            for definition in _ORDER_DEFINITIONS
        }
    )
    return OrderContext(wiring=wiring, principal=principal, grants=grants)


def create_order_context(database: Path) -> OrderContext:
    """Assemble the trusted order context over one preflighted file.

    Raises:
        BindingRefused: If ``database`` does not carry the bound schema.
    """
    return _assemble_order_context(
        bind_order(Path(database)),
        frozenset(
            {
                *(read_permission(definition) for definition in _ORDER_DEFINITIONS),
                CREATE_PURCHASE_ORDER_PERMISSION,
            }
        ),
    )


def create_composed_order_context(database: Path) -> OrderContext:
    """Assemble the trusted context for the composed coordinating root.

    The wiring binds the root over the same preflighted file, and the
    principal carries both the root's invoke permission and the child's —
    the live child permission the engine requires at dispatch under the
    checked delegation. The read grants are the order context's own.

    Raises:
        BindingRefused: If ``database`` does not carry the bound schema.
    """
    return _assemble_order_context(
        bind_composed_order(Path(database)),
        frozenset(
            {
                *(read_permission(definition) for definition in _ORDER_DEFINITIONS),
                CREATE_PURCHASE_ORDER_PERMISSION,
                PLACE_PURCHASE_ORDER_FROM_PROPOSAL_PERMISSION,
            }
        ),
    )


def invoke_create_order(
    context: OrderContext,
    *,
    product: VersionedRef[Product],
    warehouse: VersionedRef[Warehouse],
    supplier: VersionedRef[Supplier],
    quantity: int,
    reason: str,
    request_key: str,
) -> ActionResult:
    """Invoke the declared order Action once under the trusted context."""
    return invoke(
        linked=context.wiring.linked,
        action=CREATE_PURCHASE_ORDER,
        bound=context.wiring.bound,
        provider=context.wiring.provider,
        principal=context.principal,
        grants=context.grants,
        parameters={
            "product": product,
            "warehouse": warehouse,
            "supplier": supplier,
            "quantity": quantity,
            "reason": reason,
            "request_key": request_key,
        },
        request_key=request_key,
    )


def invoke_composed_order(
    context: OrderContext,
    *,
    product: VersionedRef[Product],
    warehouse: VersionedRef[Warehouse],
    supplier: VersionedRef[Supplier],
    quantity: int,
    reason: str,
    request_key: str,
    authorize_plan: Callable[[tuple[GuardedWrite, ...], tuple[GuardedCreate, ...]], None]
    | None = None,
) -> ActionResult:
    """Invoke the composed root once under the trusted composed context.

    The root dispatches the declared child creation through the engine, so
    the child's guarded create is planned inside the root's unit of work;
    ``authorize_plan``, when given, judges that plan — the child's create
    included — before staging and again at commit.
    """
    return invoke(
        linked=context.wiring.linked,
        action=PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
        bound=context.wiring.bound,
        provider=context.wiring.provider,
        principal=context.principal,
        grants=context.grants,
        parameters={
            "product": product,
            "warehouse": warehouse,
            "supplier": supplier,
            "quantity": quantity,
            "reason": reason,
            "request_key": request_key,
        },
        request_key=request_key,
        authorize_plan=authorize_plan,
    )


def _required_text(values: Mapping[str, object], field: str, owner: str) -> str:
    value = values.get(field)
    if not isinstance(value, str) or not value:
        raise ValueError(f"{owner} has no readable {field!r} value.")
    return value


def _required_int(values: Mapping[str, object], field: str, owner: str) -> int:
    value = values.get(field)
    if type(value) is not int:
        raise ValueError(f"{owner} has no readable {field!r} value.")
    return value


def _guarded_snapshot(
    context: OrderContext, product_id: str
) -> tuple[
    ProductReport,
    VersionedRef[Product],
    VersionedRef[Warehouse],
    VersionedRef[Supplier],
]:
    """Re-read the chosen product and its links under the order grants.

    Returns the typed product report built from those rows together with
    the refs issued from the very same rows, so the stock values and
    warehouse/supplier links behind the recomputed decision are exactly
    the rows handed to the engine to guard — one read per row, no second
    read for the refs to drift from.
    """
    product = context.read_row(PRODUCT, Product, product_id)
    owner = f"product {product.key!r}"
    warehouse = context.read_row(
        WAREHOUSE,
        Warehouse,
        _required_text(product.values, "warehouse_id", owner),
    )
    supplier = context.read_row(
        SUPPLIER,
        Supplier,
        _required_text(product.values, "supplier_id", owner),
    )
    report = ProductReport(
        id=product.key,
        name=_required_text(product.values, "name", owner),
        on_hand=_required_int(product.values, "on_hand", owner),
        target_stock=_required_int(product.values, "target_stock", owner),
        warehouse=RelatedReport(
            id=warehouse.key,
            name=_required_text(warehouse.values, "name", "warehouse"),
        ),
        supplier=RelatedReport(
            id=supplier.key,
            name=_required_text(supplier.values, "name", "supplier"),
        ),
    )
    return report, product.as_ref(), warehouse.as_ref(), supplier.as_ref()


@dataclass(frozen=True, slots=True)
class OrderReport:
    """The committed order identity reported from the engine execution."""

    order_id: str
    request_key: str
    product_id: str
    quantity: int


def _guarded_shortage(
    database: Path,
    context: OrderContext | None = None,
) -> tuple[
    OrderContext,
    ProductReport,
    VersionedRef[Product],
    VersionedRef[Warehouse],
    VersionedRef[Supplier],
    ReplenishmentProposal,
]:
    """Select the first shortage and re-read it under the order grants.

    Shared by the committing invoke and the read-only preview so both plan
    the same proposal: the decision read only selects the product, and the
    quantity/reason plus the guarded refs come from the re-read rows.
    """
    proposal = next(
        (item for item in decide_database(Path(database)) if item.quantity > 0),
        None,
    )
    if proposal is None:
        raise LookupError("no product needs a replenishment order.")
    if context is None:
        context = create_order_context(database)
    guarded_product, product_ref, warehouse_ref, supplier_ref = _guarded_snapshot(
        context, proposal.product.id
    )
    guarded = decide_inventory((guarded_product,))[0]
    return context, guarded_product, product_ref, warehouse_ref, supplier_ref, guarded


class _ReadOnlyOrderProvider:
    """Read-port view of the order provider handed to preview planning.

    Exposes only mapped resources and scoped resolution, so a preview
    structurally cannot open a writer transaction or claim a ledger key
    through the object it receives.
    """

    def __init__(self, inner: SQLiteProvider) -> None:
        self._inner = inner

    @property
    def resources(self) -> Mapping[str, ResourceSpec]:
        return self._inner.resources

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None:
        return self._inner.resolve(ref, grant)


def preview_order(database: Path, request_key: str) -> PreviewResult:
    """Preview the first shortage proposal's order without committing it.

    Plans the same proposal :func:`place_order` would invoke — same guarded
    snapshot, quantity and reason — through the read-only preview planner
    over a read-port view of the order provider. ``request_key`` names the
    intent a separate invoke would use; the preview claims no ledger key,
    writes no row and mints no committed identity, so the same key stays
    usable for the real invoke afterwards.

    Raises:
        ValueError: If ``request_key`` is empty, or a guarded row carries a
            field with an unexpected type.
        BindingRefused: If ``database`` does not carry the bound schema.
        LookupError: If no proposal needs an order, or a proposal row is
            not readable under the context's grants.
    """
    if not request_key.strip():
        raise ValueError("request_key must be a non-empty string.")
    context, _guarded_product, product_ref, warehouse_ref, supplier_ref, guarded = (
        _guarded_shortage(Path(database))
    )
    return preview_result(
        linked=context.wiring.linked,
        action=CREATE_PURCHASE_ORDER,
        bound=context.wiring.bound,
        provider=_ReadOnlyOrderProvider(context.wiring.provider),
        principal=context.principal,
        grants=context.grants,
        parameters={
            "product": product_ref,
            "warehouse": warehouse_ref,
            "supplier": supplier_ref,
            "quantity": guarded.quantity,
            "reason": guarded.reason,
            "request_key": request_key,
        },
    )


def place_order(database: Path, request_key: str) -> OrderReport:
    """Create the first shortage proposal's order under one request key.

    The decision read only selects the product. The warehouse and supplier
    links and the quantity/reason are recomputed from the product row
    re-read under the order context's grants — the same rows handed to the
    engine as guarded refs — so a stock or link change between the decision
    read and the guarded re-read is reflected in the order (or, when the
    guarded quantity is no longer positive, refused by the Action) instead
    of committing the earlier decision against newer refs.

    Raises:
        ValueError: If ``request_key`` is empty, or a guarded row carries a
            field with an unexpected type.
        BindingRefused: If ``database`` does not carry the bound schema.
        LookupError: If no proposal needs an order, or a proposal row is
            not readable under the context's grants.
        OrderRefused: If the engine did not commit the attempt.
    """
    if not request_key.strip():
        raise ValueError("request_key must be a non-empty string.")
    context, _guarded_product, product_ref, warehouse_ref, supplier_ref, guarded = (
        _guarded_shortage(Path(database))
    )
    result = invoke_create_order(
        context,
        product=product_ref,
        warehouse=warehouse_ref,
        supplier=supplier_ref,
        quantity=guarded.quantity,
        reason=guarded.reason,
        request_key=request_key,
    )
    execution = result.execution
    if result.attempt.code != "COMMITTED" or execution is None:
        raise OrderRefused(result.attempt.code, result.attempt.detail)
    created = next(
        (
            change.key
            for change in execution.committed
            if change.resource == PURCHASE_ORDER.identity
        ),
        None,
    )
    if created is None:
        raise OrderRefused("COMMITTED", "the committed execution created no purchase order.")
    return OrderReport(
        order_id=created,
        request_key=request_key,
        product_id=guarded.product.id,
        quantity=guarded.quantity,
    )


def place_composed_order(
    database: Path,
    request_key: str,
    *,
    authorize_plan: Callable[[tuple[GuardedWrite, ...], tuple[GuardedCreate, ...]], None]
    | None = None,
) -> OrderReport:
    """Place the first shortage proposal's order through the composed root.

    The proposal selection and guarded re-read are the ones :func:`place_order`
    uses; the invoke then goes to the coordinating root, which dispatches the
    declared child creation inside its own unit of work. The child's guarded
    create therefore appears in the one plan the host authorization judges —
    before any staging and again at commit — pinned to the writer scope of
    the live grant for the purchase-order definition, and it commits with
    the root's ledger entry or not at all: a refusal at either judgment, or
    any failure before commit, leaves no order row and no ledger entry,
    because the child create has no transaction of its own to survive in.

    Raises:
        ValueError: If ``request_key`` is empty, or a guarded row carries a
            field with an unexpected type.
        BindingRefused: If ``database`` does not carry the bound schema.
        LookupError: If no proposal needs an order, or a proposal row is
            not readable under the context's grants.
        OrderRefused: If the engine did not commit the attempt.
    """
    if not request_key.strip():
        raise ValueError("request_key must be a non-empty string.")
    context, _guarded_product, product_ref, warehouse_ref, supplier_ref, guarded = (
        _guarded_shortage(Path(database), create_composed_order_context(Path(database)))
    )
    result = invoke_composed_order(
        context,
        product=product_ref,
        warehouse=warehouse_ref,
        supplier=supplier_ref,
        quantity=guarded.quantity,
        reason=guarded.reason,
        request_key=request_key,
        authorize_plan=authorize_plan,
    )
    execution = result.execution
    if result.attempt.code != "COMMITTED" or execution is None:
        raise OrderRefused(result.attempt.code, result.attempt.detail)
    created = next(
        (
            change.key
            for change in execution.committed
            if change.resource == PURCHASE_ORDER.identity
        ),
        None,
    )
    if created is None:
        raise OrderRefused("COMMITTED", "the committed execution created no purchase order.")
    return OrderReport(
        order_id=created,
        request_key=request_key,
        product_id=guarded.product.id,
        quantity=guarded.quantity,
    )


class OrderReadbackError(RuntimeError):
    """The engine committed the order, but the readback reader could not present it."""

    order_id: str

    def __init__(self, order_id: str) -> None:
        self.order_id = order_id
        super().__init__(f"committed order {order_id!r} could not be read back.")


@dataclass(frozen=True, slots=True)
class PostgresOrderOutcome:
    """One committed PostgreSQL order attempt plus its fresh-reader readback."""

    order_id: str
    request_key: str
    product_id: str
    quantity: int
    deduplicated: bool
    order: PurchaseOrderReport


def _pg_read_row[T](
    provider: PostgresReadProvider,
    wiring: PostgresOrderWiring,
    definition: DefinitionKey,
    target_type: type[T],
    key: str,
) -> QueryRow[T]:
    """Read one row under the PostgreSQL order grants, keeping its values."""
    page = query(
        provider=provider,
        principal=wiring.principal,
        grant=wiring.grants[definition],
        from_=definition,
        target=target_type,
        order=OrderBy("id"),
        predicate=Comparison("id", "==", key),
    )
    if len(page.rows) != 1:
        raise LookupError(f"row {key!r} of {definition.identity!r} is not readable.")
    return page.rows[0]


def _pg_guarded_snapshot(
    provider: PostgresReadProvider,
    wiring: PostgresOrderWiring,
    product_id: str,
) -> tuple[ProductReport, QueryRow[Product], QueryRow[Warehouse], QueryRow[Supplier]]:
    """Re-read one product and its links under the PostgreSQL order grants.

    Mirrors the SQLite guarded snapshot: the report and the refs handed to
    the engine come from these very rows, so the decision the Action
    guards is taken over the state at guard time.
    """
    product = _pg_read_row(provider, wiring, PRODUCT, Product, product_id)
    owner = f"product {product.key!r}"
    warehouse = _pg_read_row(
        provider,
        wiring,
        WAREHOUSE,
        Warehouse,
        _required_text(product.values, "warehouse_id", owner),
    )
    supplier = _pg_read_row(
        provider,
        wiring,
        SUPPLIER,
        Supplier,
        _required_text(product.values, "supplier_id", owner),
    )
    report = ProductReport(
        id=product.key,
        name=_required_text(product.values, "name", owner),
        on_hand=_required_int(product.values, "on_hand", owner),
        target_stock=_required_int(product.values, "target_stock", owner),
        warehouse=RelatedReport(
            id=warehouse.key,
            name=_required_text(warehouse.values, "name", "warehouse"),
        ),
        supplier=RelatedReport(
            id=supplier.key,
            name=_required_text(supplier.values, "name", "supplier"),
        ),
    )
    return report, product, warehouse, supplier


def place_postgres_order(request_key: str) -> PostgresOrderOutcome:
    """Create the first shortage proposal's order on the PostgreSQL lab profile.

    Binds the ``postgres-lab`` order profile (guarded-create capability with
    atomicity and the scoped request ledger selected, or binding refused),
    selects the first positive proposal from a typed read, re-reads the
    chosen product and its links under the order grants, and invokes the
    same ``CreatePurchaseOrder`` Action through the engine on the typed
    PostgreSQL transaction provider. After a commit, a fresh reader session
    reads the purchase order back by identity; the returned report carries
    only fields read back from storage, never the action result.

    Raises:
        ProfileRefused: If the profile cannot bind for order. No handler or
            write unit is reachable before that refusal, and no other
            backend is tried.
        ValueError: If ``request_key`` is empty, or a guarded row carries a
            field with an unexpected type before writing.
        LookupError: If no proposal needs an order, or a proposal row is
            not readable under the order grants.
        OrderRefused: If the engine did not commit the attempt.
        OrderReadbackError: If the order committed but the fresh reader
            could not present it.
    """
    if not request_key.strip():
        raise ValueError("request_key must be a non-empty string.")
    wiring = bind_postgres_lab_order()
    try:
        page = query(
            provider=wiring.provider,
            principal=wiring.principal,
            grant=wiring.grants[PRODUCT],
            from_=PRODUCT,
            target=Product,
            order=OrderBy("id"),
        )
        reports = [_pg_guarded_snapshot(wiring.provider, wiring, row.key)[0] for row in page.rows]
        proposal = next(
            (item for item in decide_inventory(reports) if item.quantity > 0),
            None,
        )
        if proposal is None:
            raise LookupError("no product needs a replenishment order.")
        guarded_product, product_row, warehouse_row, supplier_row = _pg_guarded_snapshot(
            wiring.provider, wiring, proposal.product.id
        )
        guarded = decide_inventory((guarded_product,))[0]
        result = invoke(
            linked=wiring.linked,
            action=CREATE_PURCHASE_ORDER,
            bound=wiring.bound_action,
            provider=wiring.bound.transaction_provider(wiring.session_name),
            principal=wiring.principal,
            grants=wiring.grants,
            parameters={
                "product": product_row.as_ref(),
                "warehouse": warehouse_row.as_ref(),
                "supplier": supplier_row.as_ref(),
                "quantity": guarded.quantity,
                "reason": guarded.reason,
                "request_key": request_key,
            },
            request_key=request_key,
        )
        execution = result.execution
        if result.attempt.code != "COMMITTED" or execution is None:
            raise OrderRefused(result.attempt.code, result.attempt.detail)
        created = next(
            (
                change.key
                for change in execution.committed
                if change.resource == PURCHASE_ORDER.identity
            ),
            None,
        )
        if created is None:
            raise OrderRefused("COMMITTED", "the committed execution created no purchase order.")
        deduplicated = bool(execution.deduplicated)
        session, provider = wiring.open_fresh_reader()
        try:
            order_row = _pg_read_row(provider, wiring, PURCHASE_ORDER, PurchaseOrder, created)
            owner = f"purchase order {order_row.key!r}"
            product = _pg_read_row(
                provider,
                wiring,
                PRODUCT,
                Product,
                _required_text(order_row.values, "product_id", owner),
            )
            warehouse = _pg_read_row(
                provider,
                wiring,
                WAREHOUSE,
                Warehouse,
                _required_text(order_row.values, "warehouse_id", owner),
            )
            supplier = _pg_read_row(
                provider,
                wiring,
                SUPPLIER,
                Supplier,
                _required_text(order_row.values, "supplier_id", owner),
            )
            report = PurchaseOrderReport(
                id=order_row.key,
                quantity=_required_int(order_row.values, "quantity", owner),
                request_key=_required_text(order_row.values, "request_key", owner),
                product=RelatedReport(
                    id=product.key,
                    name=_required_text(product.values, "name", "product"),
                ),
                warehouse=RelatedReport(
                    id=warehouse.key,
                    name=_required_text(warehouse.values, "name", "warehouse"),
                ),
                supplier=RelatedReport(
                    id=supplier.key,
                    name=_required_text(supplier.values, "name", "supplier"),
                ),
            )
        except (LookupError, ValueError) as exc:
            raise OrderReadbackError(created) from exc
        finally:
            session.close()
        return PostgresOrderOutcome(
            order_id=created,
            request_key=request_key,
            product_id=guarded.product.id,
            quantity=guarded.quantity,
            deduplicated=deduplicated,
            order=report,
        )
    finally:
        wiring.close()


__all__ = [
    "ORDERER_IDENTITY",
    "OrderContext",
    "OrderReadbackError",
    "OrderRefused",
    "OrderReport",
    "PostgresOrderOutcome",
    "create_composed_order_context",
    "create_order_context",
    "invoke_composed_order",
    "invoke_create_order",
    "place_composed_order",
    "place_order",
    "place_postgres_order",
    "preview_order",
]
