"""Demo-owned authority for one replenishment order attempt over one exact file.

The trusted context assembled here is the only place the order principal and
its local read grants are built: callers name a database file and a request
key, never their own authority, tenant or scopes. The composed variant binds
the coordinating root over the same file and carries the child's invoke
permission as well, so the engine can dispatch the declared child creation
inside the root's unit of work under the checked delegation.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from codology.actions.engine import invoke
from codology.actions.ports import GuardedCreate, GuardedWrite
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
from examples.replenishment.binding import ORDERER_IDENTITY, SCOPE, TENANT, read_permission
from examples.replenishment.model import (
    PRODUCT,
    PURCHASE_ORDER,
    SUPPLIER,
    WAREHOUSE,
    Product,
    Supplier,
    Warehouse,
)
from examples.replenishment.order_binding import OrderWiring, bind_composed_order, bind_order

_ORDER_DEFINITIONS = (WAREHOUSE, SUPPLIER, PRODUCT, PURCHASE_ORDER)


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
