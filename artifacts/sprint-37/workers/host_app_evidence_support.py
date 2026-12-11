"""Host-parent wiring for the S37-T04 inbox-app evidence runner.

This module plays the trusted host parent: it provisions principals into the
real fixture authority (see the T03 support module), opens real sessions via
HostLogin + SessionRegistry, binds the governed toolsets, and adapts them to
the narrow transport the inbox app is allowed to touch. The app object never
receives a ticket, a grant set, a provider, or a file location; every call it
makes is dispatched here under freshly authorized live grants.
"""

from __future__ import annotations

import json
from collections.abc import Mapping

from codology.host.approval import (
    DECIDE_TOOL_NAME,
    PENDING_TOOL_NAME,
    ApprovalContract,
    HostApprovalToolset,
)
from codology.host.authority.policy import OperationTarget, PermissionClaim
from codology.host.business import RESOLVE_TOOL_NAME
from codology.host.records import RECORD_TOOL_NAME
from codology.host.rpc import HostToolCall, ToolReply
from examples.conditional_approval import declarations as d
from examples.conditional_approval import wiring
from host_surface_evidence_support import (
    APPROVAL_ACTION,
    OPERATOR,
    SCOPE,
    TENANT,
    Bundle,
    DurableEnv,
    make_approver_host,
    make_durable,
    make_requester_host,
)
from inbox_app import InboxApp

_counter = 0


def _call_id() -> str:
    global _counter
    _counter += 1
    return f"t04-{_counter:03d}"


def body_of(reply: object) -> dict[str, object] | None:
    texts = getattr(reply, "texts", ())
    if not texts:
        return None
    try:
        value = json.loads(str(texts[0]))
    except (TypeError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def refused(reply: object, sentence: str) -> bool:
    return getattr(reply, "is_error", False) is True and tuple(getattr(reply, "texts", ())) == (
        sentence,
    )


class SessionTransport:
    """Adapt one bound requester session to the app's transport protocol."""

    def __init__(self, bundle: Bundle, durable: DurableEnv) -> None:
        self.bundle = bundle
        self.durable = durable

    def tool_names(self) -> tuple[str, ...]:
        names = {definition.name for definition in self.bundle.workflow.definitions()}
        names |= {definition.name for definition in self.bundle.function.definitions()}
        names |= {definition.name for definition in self.bundle.record.definitions()}
        return tuple(sorted(names))

    def call(self, tool_name: str, arguments: Mapping[str, object]) -> ToolReply:
        cid = _call_id()
        call = HostToolCall(cid, cid + "-use", tool_name, dict(arguments))
        grants = self.bundle.grants()
        if tool_name == RECORD_TOOL_NAME:
            return self.bundle.record.dispatch(call, grants)  # type: ignore[arg-type]
        return self.bundle.workflow.dispatch(call, grants)  # type: ignore[arg-type]

    def invoke_with_locator(
        self, locator: str, order_handle: str, *, reason: str, request_key: str
    ) -> ToolReply:
        return self.durable.invoker.invoke(
            locator,
            order_handle,
            reason=reason,
            request_key=request_key,
            grants=self.bundle.grants(),
        )

    def preflight(self, order_handle: str, locator: str) -> bool:
        """Logic gate: live invoke claims + live order resolve; no execution."""
        if not isinstance(locator, str) or not locator:
            return False
        try:
            self.bundle.policy.authorize(
                self.bundle.ticket,  # type: ignore[arg-type]
                child=self.bundle.child,
                channel=self.bundle.channel,
                target=OperationTarget(
                    "invoke",
                    wiring.ROOT_KEY,
                    (
                        PermissionClaim(d.ROOT, APPROVAL_ACTION, d.APPROVE_PERMISSION),
                        PermissionClaim(d.RESERVE, "reserve", d.RESERVE_PERMISSION),
                    ),
                    (SCOPE,),
                ),
            )
        except Exception:
            return False
        reply = self.call(RESOLVE_TOOL_NAME, {"definition": d.ORDER, "handle": order_handle})
        return getattr(reply, "is_error", True) is False


def open_app_session(
    fixture: object,
    passwords: dict[str, str],
    *,
    suffix: str = "",
    pin_version: str = "2.0.0",
    resolver_pin_version: str | None = None,
) -> tuple[Bundle, SessionTransport, InboxApp]:
    """Open a fresh app-inbox session (real login) and build the app on it."""
    bundle = make_requester_host(fixture, "app", passwords, suffix=suffix)  # type: ignore[arg-type]
    durable = make_durable(
        fixture,
        bundle,
        pin_version=pin_version,
        resolver_pin_version=resolver_pin_version,  # type: ignore[arg-type]
    )
    transport = SessionTransport(bundle, durable)
    return bundle, transport, InboxApp(transport)


def issue_locator(transport: SessionTransport, reference: str) -> str:
    """Host-internal issuance: the operator-selected exact Budget row."""
    return str(transport.durable.issuer.issue(reference))


def approval_attempt_as_app(
    bundle: Bundle, execution_id: str, fingerprint: str
) -> tuple[object, object]:
    """Dispatch pending/decide under the app's own session grants."""
    toolset = HostApprovalToolset(
        ApprovalContract(
            action=wiring.ROOT_KEY,
            action_name=APPROVAL_ACTION,
            provider=bundle.resume_provider,
            scopes=(SCOPE,),
        )
    )
    toolset.bind(bundle.ticket, child=bundle.child, channel=bundle.channel, policy=bundle.policy)  # type: ignore[arg-type]
    try:
        cid = _call_id()
        pending = toolset.dispatch(
            HostToolCall(cid, cid + "-use", PENDING_TOOL_NAME, {"execution_id": execution_id}),
            bundle.grants(),  # type: ignore[arg-type]
        )
        cid = _call_id()
        decided = toolset.dispatch(
            HostToolCall(
                cid,
                cid + "-use",
                DECIDE_TOOL_NAME,
                {
                    "execution_id": execution_id,
                    "intent_fingerprint": fingerprint,
                    "decision": "approve",
                    "reason": "app trying to decide its own execution",
                },
            ),
            bundle.grants(),  # type: ignore[arg-type]
        )
        return pending, decided
    finally:
        toolset.close()


def approver_decide(
    fixture: object,
    passwords: dict[str, str],
    provider: object,
    execution_id: str,
    *,
    decision: str,
) -> tuple[object, dict[str, object] | None]:
    """Real approver session: read pending material, then record a decision."""
    approver = make_approver_host(fixture, "approver", passwords, provider)  # type: ignore[arg-type]
    try:
        cid = _call_id()
        pending = approver.toolset.dispatch(
            HostToolCall(cid, cid + "-use", PENDING_TOOL_NAME, {"execution_id": execution_id}),
            approver.grants(),  # type: ignore[arg-type]
        )
        pbody = body_of(pending) or {}
        cid = _call_id()
        decided = approver.toolset.dispatch(
            HostToolCall(
                cid,
                cid + "-use",
                DECIDE_TOOL_NAME,
                {
                    "execution_id": execution_id,
                    "intent_fingerprint": pbody.get("intent_fingerprint", ""),
                    "decision": decision,
                    "reason": "finance reviewed the material",
                },
            ),
            approver.grants(),  # type: ignore[arg-type]
        )
        return decided, pbody
    finally:
        approver.close()


def approver_pending_fingerprint(
    fixture: object, passwords: dict[str, str], provider: object, execution_id: str
) -> str:
    """Read the pending fingerprint via a real approver session (no decision)."""
    approver = make_approver_host(fixture, "approver", passwords, provider)  # type: ignore[arg-type]
    try:
        cid = _call_id()
        pending = approver.toolset.dispatch(
            HostToolCall(cid, cid + "-use", PENDING_TOOL_NAME, {"execution_id": execution_id}),
            approver.grants(),  # type: ignore[arg-type]
        )
        return str((body_of(pending) or {}).get("intent_fingerprint", ""))
    finally:
        approver.close()


__all__ = [
    "OPERATOR",
    "SCOPE",
    "TENANT",
    "SessionTransport",
    "approval_attempt_as_app",
    "approver_decide",
    "approver_pending_fingerprint",
    "body_of",
    "issue_locator",
    "open_app_session",
    "refused",
]
