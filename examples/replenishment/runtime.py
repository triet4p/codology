"""Place a replenishment order through the engine under a demo-owned context.

The trusted context here is the only place the order principal and its local
read grants are assembled: callers name a database file and a request key,
never their own authority, tenant or scopes. The first replenishment
proposal with a positive quantity supplies the product, warehouse, supplier,
quantity and reason of the attempt; its rows are re-read under the context's
own grants so the engine receives refs it can resolve and guard, and the
scoped request key travels into the engine invocation. A committed attempt
is reported from the engine result itself — the created row identity comes
from the execution the engine accepted — and any other outcome, refusal or
exception is reported as a failure, never as a placed order.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from codology.actions.engine import invoke
from codology.actions.results import ActionResult
from codology.model.snapshot import DefinitionKey
from codology.read.query import (
    Comparison,
    OrderBy,
    Principal,
    ReadGrant,
    VersionedRef,
    query,
)
from examples.replenishment.action import (
    CREATE_PURCHASE_ORDER,
    CREATE_PURCHASE_ORDER_PERMISSION,
)
from examples.replenishment.binding import (
    SCOPE,
    TENANT,
    BindingRefused,
    OrderWiring,
    bind_order,
    read_permission,
)
from examples.replenishment.decision import decide_database
from examples.replenishment.model import (
    PRODUCT,
    PURCHASE_ORDER,
    SUPPLIER,
    WAREHOUSE,
    Product,
    Supplier,
    Warehouse,
)

ORDERER_IDENTITY = "lab-orderer"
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

    def read_ref[T](
        self, definition: DefinitionKey, target_type: type[T], key: str
    ) -> VersionedRef[T]:
        """Read one row under this context's grants and issue its ref."""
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
        return page.rows[0].as_ref()


def create_order_context(database: Path) -> OrderContext:
    """Assemble the trusted order context over one preflighted file.

    The principal, its permissions and every read grant are owned here;
    nothing about authority is accepted from the caller.

    Raises:
        BindingRefused: If ``database`` does not carry the bound schema.
    """
    wiring = bind_order(Path(database))
    principal = Principal(
        ORDERER_IDENTITY,
        TENANT,
        frozenset(
            {
                *(read_permission(definition) for definition in _ORDER_DEFINITIONS),
                CREATE_PURCHASE_ORDER_PERMISSION,
            }
        ),
    )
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


@dataclass(frozen=True, slots=True)
class OrderReport:
    """The committed order identity reported from the engine execution."""

    order_id: str
    request_key: str
    product_id: str
    quantity: int


def place_order(database: Path, request_key: str) -> OrderReport:
    """Create the first shortage proposal's order under one request key.

    Raises:
        ValueError: If ``request_key`` is empty.
        BindingRefused: If ``database`` does not carry the bound schema.
        LookupError: If no proposal needs an order, or a proposal row is
            not readable under the context's grants.
        OrderRefused: If the engine did not commit the attempt.
    """
    if not request_key.strip():
        raise ValueError("request_key must be a non-empty string.")
    proposal = next(
        (item for item in decide_database(Path(database)) if item.quantity > 0),
        None,
    )
    if proposal is None:
        raise LookupError("no product needs a replenishment order.")
    context = create_order_context(database)
    result = invoke_create_order(
        context,
        product=context.read_ref(PRODUCT, Product, proposal.product.id),
        warehouse=context.read_ref(WAREHOUSE, Warehouse, proposal.warehouse.id),
        supplier=context.read_ref(SUPPLIER, Supplier, proposal.supplier.id),
        quantity=proposal.quantity,
        reason=proposal.reason,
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
        product_id=proposal.product.id,
        quantity=proposal.quantity,
    )


def render_order(report: OrderReport) -> str:
    """Render one committed order as one JSON object."""
    return json.dumps(
        {
            "order_id": report.order_id,
            "request_key": report.request_key,
            "product_id": report.product_id,
            "quantity": report.quantity,
            "outcome": "COMMITTED",
        },
        indent=2,
    )


def run_order(database: Path, request_key: str) -> int:
    """Run the ``order`` command over one existing database file.

    Returns 0 only when the engine committed the attempt, 2 when the file
    is missing or is not a regular file, and 1 when the binding refuses the
    file, no proposal needs an order, or the engine does not commit. This
    command never writes outside the engine's guarded transaction.
    """
    target = Path(database)
    if not target.exists():
        print(f"error: database file does not exist: {target}", file=sys.stderr)
        print(
            "hint: create it first with python -m examples.replenishment.fixture --db <path>",
            file=sys.stderr,
        )
        return 2
    if not target.is_file():
        print(f"error: database path is not a file: {target}", file=sys.stderr)
        return 2
    try:
        report = place_order(target, request_key)
    except (BindingRefused, LookupError, OrderRefused, ValueError) as exc:
        print(f"error: order refused for {target}: {exc}", file=sys.stderr)
        return 1
    print(render_order(report))
    return 0


__all__ = [
    "ORDERER_IDENTITY",
    "OrderContext",
    "OrderRefused",
    "OrderReport",
    "create_order_context",
    "invoke_create_order",
    "place_order",
    "render_order",
    "run_order",
]
