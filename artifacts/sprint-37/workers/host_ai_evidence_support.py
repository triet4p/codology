"""Host-parent wiring for the S37-T06 AI-consumer evidence runner.

The trusted host parent provisions the ``ai-requester`` principal into the
real fixture authority (wiring inherited from the T03 support module), opens
a real host session whose child/channel binding is the identity the launcher
profile will carry, binds the governed toolsets, and issues the durable
Budget locator host-side. The locator is bound to the session here in the
parent; it is never sent to the model child. The dispatch handler below is
the exact callable the RPC channel invokes for a model-emitted tool call:
it re-reads live grants (via the bound toolsets), routes read/function/
record calls to their governed toolsets, and routes invoke to the durable
host-internal seam with the session-bound locator, so no Budget handle and
no locator value ever crosses the wire to the model.

The resume tool is deliberately not part of the AI wire surface: after the
approver outside the AI session records a decision, the terminal resume is
dispatched by the host parent under the same requester session in-process
(model never calls it), mirroring the app/job transport pattern.
"""

from __future__ import annotations

import json
from collections.abc import Mapping

from host_surface_evidence_support import (
    APPROVAL_ACTION,
    OPERATOR,
    SCOPE,
    TENANT,
    Bundle,
    DurableEnv,
    make_durable,
    make_requester_host,
)

from codology.host.approval import (
    DECIDE_TOOL_NAME,
    PENDING_TOOL_NAME,
    ApprovalContract,
    HostApprovalToolset,
)
from codology.host.authority.policy import OperationTarget, PermissionClaim
from codology.host.authority.store import AuthorityStore
from codology.host.rpc import HostToolCall, HostToolDefinition, ToolReply
from examples.conditional_approval import declarations as d
from examples.conditional_approval import wiring

AI_SUBJECT = "ai-requester"

INVOKE_TOOL = "host_business_invoke"
QUERY_TOOL = "host_read_query"
RESOLVE_TOOL = "host_read_resolve"
FUNCTION_TOOL = "host_function_call"
RECORD_TOOL = "host_business_record"
RESUME_TOOL = "host_business_resume"

AI_WIRE_TOOLS = (QUERY_TOOL, RESOLVE_TOOL, INVOKE_TOOL, FUNCTION_TOOL, RECORD_TOOL)

_INVOKE_KEYS = frozenset({"order_handle", "reason", "request_key"})

_counter = 0


def _call_id() -> str:
    global _counter
    _counter += 1
    return f"t06-{_counter:03d}"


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


def _invoke_definition() -> HostToolDefinition:
    """Wire invoke definition for this session: durable args only.

    The Budget side of the pinned journey is a VersionedRef the host
    resolves from its locator under live authority; the model supplies
    only the order handle from its own read, a reason, and the fixed
    request key from its instructions.
    """
    return HostToolDefinition(
        name=INVOKE_TOOL,
        description=(
            "Invoke the pinned purchase-order approval action for the bound "
            "host session via its order handle. The budget side is resolved "
            "host-side under live authority; do not send any other argument."
        ),
        parameters={
            "type": "object",
            "properties": {
                "order_handle": {"type": "string"},
                "reason": {"type": "string"},
                "request_key": {"type": "string"},
            },
            "required": ["order_handle", "reason", "request_key"],
            "additionalProperties": False,
        },
    )


class AiSession:
    """One bound ai-requester session plus its host-side dispatch handler."""

    def __init__(self, bundle: Bundle, durable: DurableEnv, locator: str) -> None:
        self.bundle = bundle
        self.durable = durable
        # Host-side only: bound to this session, never handed to the model.
        self._locator = locator

    def tool_names(self) -> tuple[str, ...]:
        return tuple(sorted(AI_WIRE_TOOLS))

    def definitions(self) -> tuple[HostToolDefinition, ...]:
        picked: list[HostToolDefinition] = []
        for definition in self.bundle.workflow.definitions():
            if definition.name in (QUERY_TOOL, RESOLVE_TOOL):
                picked.append(definition)
        picked.append(_invoke_definition())
        for toolset in (self.bundle.function, self.bundle.record):
            picked.extend(toolset.definitions())
        return tuple(picked)

    def dispatch(self, call: HostToolCall, grants: object) -> ToolReply:
        """Serve one tool call exactly as the RPC channel would invoke us."""
        if call.tool_name == INVOKE_TOOL:
            return self._invoke_durable(call, grants)
        if call.tool_name in (QUERY_TOOL, RESOLVE_TOOL):
            return self.bundle.workflow.dispatch(call, grants)  # type: ignore[arg-type]
        if call.tool_name == FUNCTION_TOOL:
            return self.bundle.function.dispatch(call, grants)  # type: ignore[arg-type]
        if call.tool_name == RECORD_TOOL:
            return self.bundle.record.dispatch(call, grants)  # type: ignore[arg-type]
        return ToolReply(("tool unavailable",), is_error=True)

    def _invoke_durable(self, call: HostToolCall, grants: object) -> ToolReply:
        arguments: Mapping[str, object] = call.arguments
        if frozenset(arguments) != _INVOKE_KEYS:
            return ToolReply(("invoke refused",), is_error=True)
        return self.durable.invoker.invoke(
            self._locator,
            arguments["order_handle"],
            reason=arguments["reason"],
            request_key=arguments["request_key"],
            grants=grants,
        )

    def call_as(self, tool_name: str, arguments: Mapping[str, object]) -> ToolReply:
        """In-process dispatch under this session's live grants (same handler)."""
        cid = _call_id()
        call = HostToolCall(cid, cid + "-use", tool_name, dict(arguments))
        return self.dispatch(call, self.bundle.grants())

    def preflight(self, order_handle: str) -> bool:
        """Logic validate gate: live invoke claims + live resolve, no execution."""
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
        reply = self.call_as(RESOLVE_TOOL, {"definition": d.ORDER, "handle": order_handle})
        return getattr(reply, "is_error", True) is False

    def resume_host_operated(self, execution_id: str) -> ToolReply:
        """Terminal resume dispatched host-side under the original requester.

        Resume is not bound to the model over the wire for this consumer;
        the host parent dispatches it in-process under the same session
        after the separate approver principal has recorded its decision.
        """
        cid = _call_id()
        call = HostToolCall(cid, cid + "-use", RESUME_TOOL, {"execution_id": execution_id})
        return self.bundle.workflow.dispatch(call, self.bundle.grants())  # type: ignore[arg-type]

    def close(self) -> None:
        self.bundle.close()


def open_ai_session(
    fixture: object,
    passwords: dict[str, str],
    *,
    suffix: str = "",
    resolver_pin_version: str | None = None,
) -> AiSession:
    """Open a fresh ai-requester session (real login) and bind its handler."""
    bundle = make_requester_host(fixture, "ai", passwords, suffix=suffix)  # type: ignore[arg-type]
    durable = make_durable(
        fixture,
        bundle,
        resolver_pin_version=resolver_pin_version,  # type: ignore[arg-type]
    )
    locator = str(durable.issuer.issue(f"s37t06{suffix}-issue"))
    return AiSession(bundle, durable, locator)


def approval_attempt_as_ai(
    session: AiSession, execution_id: str, fingerprint: str
) -> tuple[object, object]:
    """Dispatch pending/decide under the AI session's own grants (must refuse)."""
    bundle = session.bundle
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
                    "reason": "ai session trying to decide its own execution",
                },
            ),
            bundle.grants(),  # type: ignore[arg-type]
        )
        return pending, decided
    finally:
        toolset.close()


def revoke_ai(fixture: object, operation: str, definition: str, action: str) -> None:
    AuthorityStore(fixture.authority_path).revoke_permission(  # type: ignore[attr-defined]
        AI_SUBJECT, TENANT, operation, definition, action, SCOPE, actor=OPERATOR
    )


__all__ = [
    "AI_SUBJECT",
    "AI_WIRE_TOOLS",
    "FUNCTION_TOOL",
    "INVOKE_TOOL",
    "QUERY_TOOL",
    "RECORD_TOOL",
    "RESOLVE_TOOL",
    "RESUME_TOOL",
    "AiSession",
    "approval_attempt_as_ai",
    "body_of",
    "open_ai_session",
    "refused",
    "revoke_ai",
]
