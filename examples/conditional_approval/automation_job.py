"""Scheduled automation job: a sample consumer that speaks only to the host.

The job runs as its own principal through the host login flow (the host
parent performs login and session binding, then hands this job a narrow
transport). One scheduled run is one fresh session plus one call to
:meth:`AutomationJob.run_once`; the job object itself carries no durable
state between runs. The only identity a run relies on across restarts is
the configured ``request_key`` for its scheduled intent.

Recovery rules are built into the run shape:

- A run first reads the stored outcome under its configured request key.
  Only when the host answers ``UNKNOWN`` (no execution exists for that
  key under this principal) may the run invoke, and it invokes with that
  same configured key — the job never derives, rotates, or mints a key.
- If the invoke reply is lost (the transport raises :class:`AckLostError`
  after dispatch), the run reports ``UNKNOWN`` and stops. It never retries
  the business call in the same run; the next scheduled run recovers the
  outcome by reconciling the original key.
- A stored ``AWAITING_APPROVAL`` outcome is resumed only under the job's
  own session. When the host gate refuses that resume — no decision has
  been recorded yet, or the decision was a rejection — the run reads the
  stored record once more and reports that status without invoking.
- Terminal outcomes (``COMMITTED`` / ``REJECTED`` / ``FAILED``) end the
  run immediately: later scheduled runs reconcile and stop, so a repeated
  schedule cannot duplicate the business effect.

The job contains no approval policy of its own: no thresholds, no roles,
no material intent details, no direct data access. The only branching it
performs is on the status string the host returned. A gate refusal
surfaces as ``HostRefused`` carrying the host's single refusal sentence
for the surface, and nothing partial is reported as success.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Protocol, cast

# Wire names of the host requester tools this job is bound to. The host
# toolsets register exactly these names; discovery compares against them.
QUERY_TOOL = "host_read_query"
RESOLVE_TOOL = "host_read_resolve"
RESUME_TOOL = "host_business_resume"
RECORD_TOOL = "host_business_record"

ORDER_DEFINITION = "procurement.purchase_order"

# The only business fields this job may read, per the consumer contract
# payload allowlist. A projected row carrying anything else is refused whole.
ALLOWED_FIELDS = frozenset({"status", "amount"})

TERMINAL_STATUSES = frozenset({"COMMITTED", "REJECTED", "FAILED"})


class HostRefused(Exception):
    """The host refused an operation; ``sentence`` is its refusal text."""

    def __init__(self, sentence: str) -> None:
        super().__init__(sentence)
        self.sentence = sentence


class AckLostError(Exception):
    """The invoke reply was lost after dispatch; the outcome is unknown.

    A transport raises this when the call may already have reached the
    host but no reply came back. The job treats it as an ambiguous
    outcome: it reports ``UNKNOWN`` and waits for the next scheduled run
    to reconcile the original request key instead of retrying blindly.
    """


class Reply(Protocol):
    """Structural shape of a host tool reply: texts plus an error flag."""

    @property
    def texts(self) -> tuple[str, ...]: ...

    @property
    def is_error(self) -> bool: ...


class HostTransport(Protocol):
    """The narrow host boundary the job is allowed to touch.

    Implementations live on the host side: they dispatch to the real
    governed toolsets under the job session's live grants, or to the
    host-internal durable invocation seam. The job never sees tickets,
    grants, providers, connection objects, or file locations. A lost
    invoke reply is signalled by raising :class:`AckLostError`.
    """

    def tool_names(self) -> tuple[str, ...]:
        """Names of the tools bound to this job's session (discovery)."""
        ...

    def call(self, tool_name: str, arguments: Mapping[str, object]) -> Reply:
        """Dispatch one tool call under the session's live grants."""
        ...

    def invoke_with_locator(
        self, locator: str, order_handle: str, *, reason: str, request_key: str
    ) -> Reply:
        """Invoke the pinned action, resolving its budget from the locator."""
        ...


@dataclass(frozen=True, slots=True)
class JobConfig:
    """Stable configuration of one scheduled intent.

    ``request_key`` is configured once for the intent and stays fixed
    across runs, restarts, and lost replies. ``budget_locator`` is an
    opaque host-issued value handed to the job by its operator; the job
    never constructs one.
    """

    order_id: str
    budget_locator: str
    request_key: str
    reason: str

    def __post_init__(self) -> None:
        for name, value in (
            ("order_id", self.order_id),
            ("budget_locator", self.budget_locator),
            ("request_key", self.request_key),
            ("reason", self.reason),
        ):
            if not isinstance(cast(object, value), str) or not value.strip():
                raise ValueError(f"{name} must be a non-empty string")


@dataclass(frozen=True, slots=True)
class OrderView:
    """One purchase order exactly as the host projected it for this job."""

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
    """The host-recorded outcome of one execution known to this job."""

    status: str
    execution_id: str | None
    request_key: str | None


@dataclass(frozen=True, slots=True)
class JobRun:
    """What one scheduled run learned and did, in host status terms."""

    status: str
    execution_id: str | None
    request_key: str
    invoked: bool
    resumed: bool
    terminal: bool
    outcome_unknown: bool = False


@dataclass(slots=True)
class AutomationJob:
    """Purchase-order approval job backed solely by the host transport."""

    transport: HostTransport
    config: JobConfig
    _handles: dict[str, str] = field(default_factory=dict[str, str], init=False)
    _orders: dict[str, OrderView] = field(default_factory=dict[str, OrderView], init=False)

    # -- discovery ---------------------------------------------------------

    def discover(self) -> tuple[str, ...]:
        """Return the tool names the host bound to this job's session."""
        return tuple(sorted(self.transport.tool_names()))

    # -- read side ---------------------------------------------------------

    def list_orders(self) -> tuple[OrderView, ...]:
        """List the purchase orders visible to this job's principal."""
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

    def submit(self) -> OutcomeView:
        """Invoke the pinned action once with the configured request key.

        This is the job's only business-call primitive. A lost reply is
        reported as ``UNKNOWN`` rather than retried: the outcome can only
        be settled by reconciling the same key on a later run.
        """
        self.list_orders()
        try:
            reply = self.transport.invoke_with_locator(
                self.config.budget_locator,
                self._handle(self.config.order_id),
                reason=self.config.reason,
                request_key=self.config.request_key,
            )
        except AckLostError:
            return OutcomeView(
                status="UNKNOWN",
                execution_id=None,
                request_key=self.config.request_key,
            )
        return self._outcome_of(self._body(reply), self.config.request_key, "invoke refused")

    # -- outcome side ------------------------------------------------------

    def reconcile(self) -> OutcomeView:
        """Read the stored outcome for the configured key; never executes."""
        reply = self.transport.call(RECORD_TOOL, {"request_key": self.config.request_key})
        return self._outcome_of(self._body(reply), self.config.request_key, "record refused")

    def resume(self, execution_id: str) -> OutcomeView:
        """Resume one of this job's executions under its own session."""
        reply = self.transport.call(RESUME_TOOL, {"execution_id": execution_id})
        return self._outcome_of(self._body(reply), None, "resume refused")

    # -- scheduled run -----------------------------------------------------

    def run_once(self) -> JobRun:
        """Execute one scheduled run: reconcile first, invoke only if absent.

        The run lists orders under live grants, then reads the stored
        outcome for its configured key. An existing execution is resumed
        (when still awaiting) or reported terminal; it is never invoked
        again. Only an ``UNKNOWN`` record — no execution for this key —
        leads to :meth:`submit`, exactly once, with the same key.
        """
        self.list_orders()
        known = self.reconcile()
        if known.status != "UNKNOWN":
            return self._continue_known(known)
        submitted = self.submit()
        return JobRun(
            status=submitted.status,
            execution_id=submitted.execution_id,
            request_key=self.config.request_key,
            invoked=True,
            resumed=False,
            terminal=submitted.status in TERMINAL_STATUSES,
            outcome_unknown=submitted.status == "UNKNOWN",
        )

    def describe(self, run: JobRun) -> str:
        """Render one run as a single log line from host-returned values."""
        execution = run.execution_id or "-"
        return (
            f"job {run.request_key}: {run.status} execution={execution} "
            f"invoked={run.invoked} resumed={run.resumed}"
        )

    # -- helpers -----------------------------------------------------------

    def _continue_known(self, known: OutcomeView) -> JobRun:
        """Finish a run whose configured key already has a stored outcome."""
        if known.status == "AWAITING_APPROVAL" and known.execution_id:
            try:
                resumed = self.resume(known.execution_id)
            except HostRefused:
                again = self.reconcile()
                return JobRun(
                    status=again.status,
                    execution_id=again.execution_id or known.execution_id,
                    request_key=self.config.request_key,
                    invoked=False,
                    resumed=False,
                    terminal=again.status in TERMINAL_STATUSES,
                )
            return JobRun(
                status=resumed.status,
                execution_id=resumed.execution_id or known.execution_id,
                request_key=self.config.request_key,
                invoked=False,
                resumed=True,
                terminal=resumed.status in TERMINAL_STATUSES,
            )
        return JobRun(
            status=known.status,
            execution_id=known.execution_id,
            request_key=self.config.request_key,
            invoked=False,
            resumed=False,
            terminal=known.status in TERMINAL_STATUSES,
        )

    def _handle(self, order_id: str) -> str:
        handle = self._handles.get(order_id)
        if not handle:
            raise HostRefused("read refused")
        return handle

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
    "TERMINAL_STATUSES",
    "AckLostError",
    "AutomationJob",
    "HostRefused",
    "HostTransport",
    "JobConfig",
    "JobRun",
    "OrderView",
    "OutcomeView",
    "Reply",
]
