"""Inbox approval app: a sample consumer that speaks only to the host.

The app authenticates as its own principal through the host login flow (the
host parent performs login and session binding, then hands this app a narrow
transport). Every business value it shows or sends crosses that transport:

- it lists and resolves purchase orders through the host read tools and
  renders only the fields the host projected for its session;
- it invokes the pinned approval action through the host durable budgets
  seam, passing only opaque handles/locators the host issued;
- it asks the host for the stored outcome of its own executions and resumes
  its own executions after the host records an approver outcome.

The app contains no approval policy of its own: no thresholds, no roles, no
material intent details, no direct data access. The only branching it performs
is on the status string the host returned, and it renders that string
verbatim. A refusal from the host surfaces as ``HostRefused`` carrying the
host's single refusal sentence for the surface, and nothing partial is shown.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Protocol, cast

# Wire names of the host requester tools this app is bound to. The host
# toolsets register exactly these names; discovery compares against them.
QUERY_TOOL = "host_read_query"
RESOLVE_TOOL = "host_read_resolve"
RESUME_TOOL = "host_business_resume"
RECORD_TOOL = "host_business_record"

ORDER_DEFINITION = "procurement.purchase_order"

# The only business fields this app may render, per the consumer contract
# payload allowlist. A projected row carrying anything else is refused whole.
ALLOWED_FIELDS = frozenset({"status", "amount"})


class HostRefused(Exception):
    """The host refused an operation; ``sentence`` is its refusal text."""

    def __init__(self, sentence: str) -> None:
        super().__init__(sentence)
        self.sentence = sentence


class Reply(Protocol):
    """Structural shape of a host tool reply: texts plus an error flag."""

    @property
    def texts(self) -> tuple[str, ...]: ...

    @property
    def is_error(self) -> bool: ...


class HostTransport(Protocol):
    """The narrow host boundary the app is allowed to touch.

    Implementations live on the host side: they dispatch to the real governed
    toolsets under the app session's live grants, or to the host-internal
    durable invocation seam. The app never sees tickets, grants, providers,
    connection objects, or file locations.
    """

    def tool_names(self) -> tuple[str, ...]:
        """Names of the tools bound to this app's session (discovery)."""
        ...

    def call(self, tool_name: str, arguments: Mapping[str, object]) -> Reply:
        """Dispatch one tool call under the session's live grants."""
        ...

    def invoke_with_locator(
        self, locator: str, order_handle: str, *, reason: str, request_key: str
    ) -> Reply:
        """Invoke the pinned action, resolving its budget from the locator."""
        ...

    def preflight(self, order_handle: str, locator: str) -> bool:
        """Host logic gate: live claims plus live resolve, no execution."""
        ...


@dataclass(frozen=True, slots=True)
class OrderView:
    """One purchase order exactly as the host projected it for this app."""

    id: str
    status: str
    amount: int
    definition: str

    def as_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "status": self.status,
            "amount": self.amount,
            "definition": self.definition,
        }


@dataclass(frozen=True, slots=True)
class OutcomeView:
    """The host-recorded outcome of one execution known to this app."""

    status: str
    execution_id: str | None
    request_key: str | None


@dataclass(slots=True)
class InboxApp:
    """Purchase-order inbox backed solely by the host transport."""

    transport: HostTransport
    _handles: dict[str, str] = field(default_factory=dict[str, str], init=False)
    _orders: dict[str, OrderView] = field(default_factory=dict[str, OrderView], init=False)
    _outcomes: dict[str, OutcomeView] = field(default_factory=dict[str, OutcomeView], init=False)

    # -- discovery ---------------------------------------------------------

    def discover(self) -> tuple[str, ...]:
        """Return the tool names the host bound to this app's session."""
        return tuple(sorted(self.transport.tool_names()))

    # -- read side ---------------------------------------------------------

    def list_orders(self) -> tuple[OrderView, ...]:
        """List the purchase orders visible to this app's principal."""
        reply = self.transport.call(
            QUERY_TOOL,
            {"definition": ORDER_DEFINITION, "limit": 10, "count": True},
        )
        body = self._body(reply)
        rows = body.get("rows")
        if not isinstance(rows, list):
            raise HostRefused("read refused")
        rows = cast(list[object], rows)
        views: list[OrderView] = []
        for row in rows:
            view, handle = self._view_of(row)
            views.append(view)
            self._orders[view.id] = view
            self._handles[view.id] = handle
        return tuple(views)

    def resolve_order(self, order_id: str) -> OrderView:
        """Resolve one listed order by its host-issued handle, live."""
        handle = self._handle(order_id)
        reply = self.transport.call(
            RESOLVE_TOOL, {"definition": ORDER_DEFINITION, "handle": handle}
        )
        body = self._body(reply)
        row = cast(
            dict[str, object], body.get("row") if isinstance(body.get("row"), dict) else body
        )
        if not row.get("handle"):
            row = {**row, "handle": handle}
        view, _issued = self._view_of(row)
        self._orders[view.id] = view
        return view

    # -- invoke side -------------------------------------------------------

    def preflight_approval(self, order_id: str, budget_locator: str) -> bool:
        """Ask the host logic gate whether an invocation is currently valid.

        A passing preflight grants nothing: the real invocation re-checks
        every claim live at execution time.
        """
        return self.transport.preflight(self._handle(order_id), budget_locator)

    def request_approval(
        self,
        order_id: str,
        budget_locator: str,
        *,
        reason: str,
        request_key: str,
    ) -> OutcomeView:
        """Invoke the pinned approval action for one listed order.

        The locator and the order handle are opaque host-issued values; the
        host derives tenant, scope, pins, and every permission from the live
        session. The returned status is the host's gate status, rendered
        verbatim by :meth:`render_inbox`.
        """
        reply = self.transport.invoke_with_locator(
            budget_locator,
            self._handle(order_id),
            reason=reason,
            request_key=request_key,
        )
        outcome = self._outcome_of(self._body(reply), request_key, "invoke refused")
        self._store(outcome, request_key)
        return outcome

    # -- outcome side ------------------------------------------------------

    def resume_execution(self, execution_id: str) -> OutcomeView:
        """Resume one of this app's executions under its own session."""
        reply = self.transport.call(RESUME_TOOL, {"execution_id": execution_id})
        outcome = self._outcome_of(self._body(reply), None, "resume refused")
        known_key = next(
            (key for key, known in self._outcomes.items() if known.execution_id == execution_id),
            None,
        )
        display_key = outcome.request_key or known_key or outcome.execution_id
        if display_key is not None:
            self._store(outcome, display_key)
        return outcome

    def reconcile(self, request_key: str) -> OutcomeView:
        """Read the stored outcome for ``request_key`` without executing."""
        reply = self.transport.call(RECORD_TOOL, {"request_key": request_key})
        outcome = self._outcome_of(self._body(reply), request_key, "record refused")
        self._store(outcome, request_key)
        return outcome

    # -- display -----------------------------------------------------------

    def render_inbox(self) -> str:
        """Render the inbox as plain text from host-projected values only."""
        lines: list[str] = []
        for order_id in sorted(self._orders):
            order = self._orders[order_id]
            lines.append(f"{order.id} {order.status} amount={order.amount} [{order.definition}]")
        for request_key in sorted(self._outcomes):
            outcome = self._outcomes[request_key]
            lines.append(f"execution {request_key}: {outcome.status}")
        return "\n".join(lines)

    # -- helpers -----------------------------------------------------------

    def _handle(self, order_id: str) -> str:
        handle = self._handles.get(order_id)
        if not handle:
            raise HostRefused("read refused")
        return handle

    def _store(self, outcome: OutcomeView, key: str) -> None:
        """Keep one display entry per execution, keyed by the request key."""
        if outcome.execution_id is not None:
            for existing_key, known in list(self._outcomes.items()):
                if existing_key != key and known.execution_id == outcome.execution_id:
                    del self._outcomes[existing_key]
        self._outcomes[key] = outcome

    def _body(self, reply: Reply) -> dict[str, object]:
        if reply.is_error:
            raise HostRefused(reply.texts[0] if reply.texts else "read refused")
        if not reply.texts:
            raise HostRefused("read refused")
        try:
            value = json.loads(reply.texts[0])
        except (TypeError, json.JSONDecodeError) as exc:
            raise HostRefused("read refused") from exc
        if not isinstance(value, dict):
            raise HostRefused("read refused")
        return cast(dict[str, object], value)

    def _view_of(self, row: object) -> tuple[OrderView, str]:
        if not isinstance(row, dict):
            raise HostRefused("read refused")
        row = cast(dict[str, object], row)
        fields_value = row.get("fields")
        if not isinstance(fields_value, dict):
            raise HostRefused("read refused")
        fields = cast(dict[str, object], fields_value)
        if not set(fields) <= ALLOWED_FIELDS:
            raise HostRefused("read refused")
        status = fields.get("status")
        amount = fields.get("amount")
        key = row.get("key")
        handle = row.get("handle")
        if (
            not isinstance(key, str)
            or not key
            or not isinstance(handle, str)
            or not handle
            or not isinstance(status, str)
            or not status
            or not isinstance(amount, int)
            or isinstance(amount, bool)
        ):
            raise HostRefused("read refused")
        return (
            OrderView(id=key, status=status, amount=amount, definition=ORDER_DEFINITION),
            handle,
        )

    def _outcome_of(
        self, body: dict[str, object], request_key: str | None, refusal: str
    ) -> OutcomeView:
        status = body.get("status")
        execution_id = body.get("execution_id")
        if not isinstance(status, str) or not status:
            raise HostRefused(refusal)
        return OutcomeView(
            status=status,
            execution_id=execution_id if isinstance(execution_id, str) and execution_id else None,
            request_key=request_key,
        )


__all__ = [
    "ALLOWED_FIELDS",
    "ORDER_DEFINITION",
    "HostRefused",
    "HostTransport",
    "InboxApp",
    "OrderView",
    "OutcomeView",
    "Reply",
]
