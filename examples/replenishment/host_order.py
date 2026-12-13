"""Place a replenishment order through the host policy authority.

The same pinned coordinating root and child creation the local journey runs
are invoked here under authority the host mints itself: every check goes
through the live policy authority bound to the caller's host session, so the
root invoke claim, the child invoke claim, each guarded read, each
purchase-order field write and the result-read are separate live checks
before the engine ever runs a handler. When the host has selected a
security provider plugin through its plugin registry, the authority also
consults that plugin's active handle on every check; this module neither
registers nor activates plugins — selection and activation stay host acts
on the registry the authority was built with.

The same separation applies to how the identified call reaches execution.
With no strategy selection the call runs inline, as before. When the host
names a strategy selection in a plugin registry it owns, the call crosses
dispatch carrying only its pinned action, parameters, request key and
caller names — no grant minted above crosses with it — and the execution
place re-authorizes every claim live and rebuilds the principal and read
grants there before the engine runs. A selection that does not resolve, or
a strategy that refuses the handoff, raises ``DispatchRefused`` and never
falls back to inline. The separate result-read check after a commit is
unchanged.

No demo principal is assembled anywhere on this path. The product whose
shortage selects the attempt is listed under the host-minted product read
grant, and the quantity, links and refs the engine receives are re-read
under the host-minted grants, exactly as the local journey re-reads under
its own context; the declared root and child handlers then apply their own
rules unchanged. A missing or revoked root, child or write permission
refuses before any handler runs, so no order row, ledger entry or outbox
intent is written. Reading the committed result back is its own check: a
session without the record permission still committed, but the outcome
returned here carries no order identity or business details, and never
claims the commit was rolled back.

The host owns the authority store, the session registry, the ticket and
the plugin registry; callers of this profile name only the database file
and the attempt's request key.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from codology.actions.engine import invoke
from codology.actions.ledger import EXECUTION_READ_PERMISSION
from codology.actions.results import ActionResult
from codology.host.authority.policy import (
    HostAuthorityDecision,
    HostPolicyAuthority,
    OperationTarget,
    PermissionClaim,
    PolicyRefused,
)
from codology.host.authority.session import HostSession
from codology.host.dispatch import DispatchCall, dispatch_identified_call
from codology.model.snapshot import DefinitionKey
from codology.plugins.registry import PluginRegistry, PluginSelection
from codology.read.query import OrderBy, Principal, ReadGrant, query
from examples.replenishment.action import (
    CREATE_PURCHASE_ORDER,
    CREATE_PURCHASE_ORDER_PERMISSION,
    PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
    PLACE_PURCHASE_ORDER_FROM_PROPOSAL_PERMISSION,
)
from examples.replenishment.binding import SCOPE, read_permission
from examples.replenishment.model import (
    PRODUCT,
    PURCHASE_ORDER,
    SUPPLIER,
    WAREHOUSE,
    Product,
)
from examples.replenishment.order_binding import bind_composed_order
from examples.replenishment.order_context import OrderContext
from examples.replenishment.runtime import (
    OrderRefused,
    guarded_quantity,
    guarded_snapshot,
)

HOST_ORDER_SCOPES = (SCOPE,)

_INVOKE_CLAIMS = (
    PermissionClaim(
        PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity,
        "invoke",
        PLACE_PURCHASE_ORDER_FROM_PROPOSAL_PERMISSION,
    ),
    PermissionClaim(
        CREATE_PURCHASE_ORDER.identity,
        "invoke",
        CREATE_PURCHASE_ORDER_PERMISSION,
    ),
)
_WRITE_FIELDS = ("product_id", "warehouse_id", "supplier_id", "quantity", "request_key")
_READ_DEFINITIONS = (PRODUCT, WAREHOUSE, SUPPLIER, PURCHASE_ORDER)
_RECORD_CLAIM = PermissionClaim(
    PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity, "invoke", EXECUTION_READ_PERMISSION
)


@dataclass(frozen=True, slots=True)
class HostOrderOutcome:
    """One host-authorized order attempt, with the result-read applied.

    ``result_visible`` is false exactly when the session held no live
    permission to read the committed result back: the attempt still
    committed (``status`` is the engine's committed code), only the order
    identity and business details are withheld.
    """

    status: str
    request_key: str
    order_id: str | None
    product_id: str | None
    quantity: int | None
    result_visible: bool


class HostOrderRefused(RuntimeError):
    """Host authorization refused the attempt before the engine ran."""

    def __init__(self) -> None:
        super().__init__("host policy did not authorize this operation")


def _read_claim(definition: DefinitionKey) -> PermissionClaim:
    return PermissionClaim(definition.identity, "read", read_permission(definition))


def _write_claim(field: str) -> PermissionClaim:
    return PermissionClaim(PURCHASE_ORDER.identity, field, "field.write")


def place_composed_order_via_host(
    database: Path,
    request_key: str,
    *,
    authority: HostPolicyAuthority,
    ticket: HostSession,
    child: str,
    channel: str,
    strategy_registry: PluginRegistry | None = None,
    strategy_selection: PluginSelection | None = None,
) -> HostOrderOutcome:
    """Invoke the pinned root through host authority over one exact file.

    The root and child invoke claims, the guarded reads (the purchase-order
    read grant is what pins the child's create to its writer scope) and one
    write claim per purchase-order field are all authorized
    live, in that order, before the engine runs; the engine's own write
    callback re-authorizes each field at staging. After a commit, the
    outcome is presented only if the same session still holds the record
    permission for the pinned root.

    Raises:
        ValueError: If ``request_key`` is empty.
        HostOrderRefused: If any live check refuses before the handler tree
            runs; nothing is written.
        DispatchRefused: If a named execution strategy selection does not
            resolve, or the strategy refuses the handoff, before execution
            starts; nothing is written and there is no inline fallback.
        OrderRefused: If the engine ran but did not commit the attempt.
        LookupError: If no product needs an order under the host grants.
    """
    if not request_key.strip():
        raise ValueError("request_key must be a non-empty string.")
    wiring = bind_composed_order(Path(database))

    def authorize(target: OperationTarget) -> HostAuthorityDecision:
        try:
            return authority.authorize(ticket, child=child, channel=channel, target=target)
        except PolicyRefused:
            raise HostOrderRefused() from None

    def authorize_all() -> tuple[HostAuthorityDecision, Principal, dict[DefinitionKey, ReadGrant]]:
        """Authorize every claim live and build the caller's principal and grants."""
        invoke_decision = authorize(
            OperationTarget(
                operation="invoke",
                definition=PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
                claims=_INVOKE_CLAIMS,
                scopes=HOST_ORDER_SCOPES,
            )
        )
        read_decisions = {
            definition: authorize(
                OperationTarget(
                    operation="query",
                    definition=definition,
                    claims=(_read_claim(definition),),
                    scopes=HOST_ORDER_SCOPES,
                )
            )
            for definition in _READ_DEFINITIONS
        }
        for field in _WRITE_FIELDS:
            authorize(
                OperationTarget(
                    operation="write",
                    definition=PURCHASE_ORDER,
                    claims=(_write_claim(field),),
                    scopes=HOST_ORDER_SCOPES,
                )
            )
        identity = invoke_decision.principal.identity
        tenant = invoke_decision.principal.tenant
        permissions = set(invoke_decision.principal.permissions)
        grants: dict[DefinitionKey, ReadGrant] = {}
        for definition, decision in read_decisions.items():
            if decision.principal.identity != identity or decision.principal.tenant != tenant:
                raise HostOrderRefused()
            permissions |= decision.principal.permissions
            grants[definition] = decision.read_grant
        return invoke_decision, Principal(identity, tenant, frozenset(permissions)), grants

    _invoke_decision, principal, grants = authorize_all()
    identity = principal.identity
    tenant = principal.tenant
    context = OrderContext(wiring=wiring, principal=principal, grants=MappingProxyType(grants))

    products = query(
        provider=wiring.provider,
        principal=principal,
        grant=grants[PRODUCT],
        from_=PRODUCT,
        target=Product,
        order=OrderBy("id"),
    )
    product_id = next(
        (row.key for row in products.rows if guarded_quantity(row) > 0),
        None,
    )
    if product_id is None:
        raise LookupError("no product needs a replenishment order.")
    _report, product_ref, warehouse_ref, supplier_ref, quantity = guarded_snapshot(
        context, product_id
    )
    reason = "thiếu hàng" if quantity > 0 else "đã đủ"

    def authorize_write(definition: DefinitionKey, fields: frozenset[str]) -> None:
        if definition != PURCHASE_ORDER or not fields or not fields <= frozenset(_WRITE_FIELDS):
            raise PermissionError("field write denied.")
        for field in sorted(fields):
            try:
                authority.authorize(
                    ticket,
                    child=child,
                    channel=channel,
                    target=OperationTarget(
                        operation="write",
                        definition=PURCHASE_ORDER,
                        claims=(_write_claim(field),),
                        scopes=HOST_ORDER_SCOPES,
                    ),
                )
            except PolicyRefused:
                raise PermissionError("field write denied.") from None

    parameters: dict[str, object] = {
        "product": product_ref,
        "warehouse": warehouse_ref,
        "supplier": supplier_ref,
        "quantity": quantity,
        "reason": reason,
        "request_key": request_key,
    }
    # The identified call crosses dispatch without any grant minted above;
    # the execution callback re-authorizes live and rebuilds authority there.
    call = DispatchCall(
        action=PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
        parameters=parameters,
        request_key=request_key,
        principal_id=principal.identity,
        tenant_id=principal.tenant,
    )

    def execute() -> ActionResult:
        live_decision, live_principal, live_grants = authorize_all()
        if live_principal.identity != call.principal_id or live_principal.tenant != call.tenant_id:
            raise HostOrderRefused()
        return invoke(
            linked=wiring.linked,
            action=PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
            bound=wiring.bound,
            provider=wiring.provider,
            principal=live_principal,
            grants=live_grants,
            parameters=parameters,
            request_key=request_key,
            write_authorizer=authorize_write,
            policy_revision=live_decision.revision,
        )

    result = dispatch_identified_call(
        call,
        execute=execute,
        strategy_registry=strategy_registry,
        strategy_selection=strategy_selection,
    )
    execution = result.execution
    if result.attempt.code != "COMMITTED" or execution is None:
        raise OrderRefused(result.attempt.code, result.attempt.detail, result.attempt.reason)

    try:
        record_decision = authority.authorize(
            ticket,
            child=child,
            channel=channel,
            target=OperationTarget(
                operation="record",
                definition=PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
                claims=(_RECORD_CLAIM,),
                scopes=HOST_ORDER_SCOPES,
            ),
        )
    except PolicyRefused:
        return HostOrderOutcome(
            status=result.attempt.code,
            request_key=request_key,
            order_id=None,
            product_id=None,
            quantity=None,
            result_visible=False,
        )
    if (
        record_decision.principal.identity != identity
        or record_decision.principal.tenant != tenant
        or EXECUTION_READ_PERMISSION not in record_decision.principal.permissions
    ):
        return HostOrderOutcome(
            status=result.attempt.code,
            request_key=request_key,
            order_id=None,
            product_id=None,
            quantity=None,
            result_visible=False,
        )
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
    return HostOrderOutcome(
        status=result.attempt.code,
        request_key=request_key,
        order_id=created,
        product_id=product_id,
        quantity=quantity,
        result_visible=True,
    )


__all__ = [
    "HOST_ORDER_SCOPES",
    "HostOrderOutcome",
    "HostOrderRefused",
    "place_composed_order_via_host",
]
