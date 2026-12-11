"""Host-parent wiring for the automation-job evidence runner.

This module plays the trusted host parent: it provisions principals into
the real fixture authority (see the T03 support module), opens real
sessions via HostLogin + SessionRegistry for the automation principal,
binds the governed toolsets, and adapts them to the narrow transport the
job is allowed to touch. The job object never receives a ticket, a grant
set, a provider, or a file location; every call it makes is dispatched
here under freshly authorized live grants.

Two transport wrappers exist only to observe and disturb the wire the
way a real deployment could: a counting wrapper records how many times a
run actually invoked, and a dropping wrapper delivers the invoke to the
host but loses the reply, producing the ambiguous outcome the job must
settle by reconciliation rather than by retrying.
"""

from __future__ import annotations

from collections.abc import Mapping

from automation_job import AckLostError, AutomationJob, JobConfig
from host_app_evidence_support import SessionTransport
from host_surface_evidence_support import Bundle, make_durable, make_requester_host

from codology.host.rpc import ToolReply


class CountingTransport:
    """Delegate to a real session transport while counting invokes."""

    def __init__(self, inner: SessionTransport) -> None:
        self.inner = inner
        self.invoke_calls = 0

    @property
    def durable(self) -> object:
        return self.inner.durable

    def tool_names(self) -> tuple[str, ...]:
        return self.inner.tool_names()

    def call(self, tool_name: str, arguments: Mapping[str, object]) -> ToolReply:
        return self.inner.call(tool_name, arguments)

    def invoke_with_locator(
        self, locator: str, order_handle: str, *, reason: str, request_key: str
    ) -> ToolReply:
        self.invoke_calls += 1
        return self.inner.invoke_with_locator(
            locator, order_handle, reason=reason, request_key=request_key
        )


class AckDroppingTransport(CountingTransport):
    """Deliver the invoke to the host, then lose the reply (timeout shape)."""

    def invoke_with_locator(
        self, locator: str, order_handle: str, *, reason: str, request_key: str
    ) -> ToolReply:
        self.invoke_calls += 1
        self.inner.invoke_with_locator(
            locator, order_handle, reason=reason, request_key=request_key
        )
        raise AckLostError("invoke reply lost in transit")


def open_job_transport(
    fixture: object,
    passwords: dict[str, str],
    *,
    suffix: str = "",
    pin_version: str = "2.0.0",
    resolver_pin_version: str | None = None,
    dropping: bool = False,
) -> tuple[Bundle, CountingTransport]:
    """Open a fresh automation-reconciler session (real login) + transport."""
    bundle = make_requester_host(fixture, "automation", passwords, suffix=suffix)  # type: ignore[arg-type]
    durable = make_durable(
        fixture,
        bundle,
        pin_version=pin_version,
        resolver_pin_version=resolver_pin_version,  # type: ignore[arg-type]
    )
    inner = SessionTransport(bundle, durable)
    transport = AckDroppingTransport(inner) if dropping else CountingTransport(inner)
    return bundle, transport


def issue_locator(transport: CountingTransport, reference: str) -> str:
    """Host-internal issuance: the operator-selected exact Budget row."""
    return str(transport.durable.issuer.issue(reference))  # type: ignore[attr-defined]


def make_job(
    transport: CountingTransport,
    locator: str,
    request_key: str,
    *,
    order_id: str = "PO-1",
    reason: str = "automation approval requested",
) -> AutomationJob:
    """Build the job for one scheduled intent on an open job session."""
    return AutomationJob(
        transport,
        JobConfig(
            order_id=order_id,
            budget_locator=locator,
            request_key=request_key,
            reason=reason,
        ),
    )


__all__ = [
    "AckDroppingTransport",
    "CountingTransport",
    "issue_locator",
    "make_job",
    "open_job_transport",
]
