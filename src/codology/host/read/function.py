"""Host-owned Function call tool bound to one verified session.

A callback names only one host-registered Function and its declared arguments.
The host rechecks the bound session, the Function's own live call grant and
every declared dependency read grant through one live snapshot, builds the
existing narrow `FunctionReads` boundary, and runs the public typed call gate.
Inside the call the read authority is asked again for each operation, so a
revocation between reads stops the handler.

The tool returns one validated JSON-safe result and a value-free call id.
Handler exceptions, refused authority, wrong tenant, spoofed identity keys and
unavailable authority all produce one uniform refusal. A handler is trusted
Python; this gate is not a sandbox or an OS isolation claim.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import cast, final

from codology.actions.audit import (
    AuditRecorder,
    new_audit_fact,
    record_attempt_fact,
)
from codology.host.authority.policy import (
    HostPolicyAuthority,
    OperationTarget,
    PermissionClaim,
    PolicyRefused,
)
from codology.host.authority.principal import BoundaryRefused, PrincipalBoundary
from codology.host.authority.session import HostSession, SessionGrantSet
from codology.host.read.authority import (
    FUNCTION_ACTION,
    FUNCTION_OPERATION,
    HostFunctionReadAuthority,
    HostReadAuthority,
)
from codology.host.read.function_call import (
    BoundFunction,
    FunctionCallDenied,
    FunctionContract,
    FunctionUnavailable,
    call_function,
)
from codology.host.read.function_set_read import FunctionSetPage, FunctionSetReads
from codology.host.rpc import HostToolCall, HostToolDefinition, ToolReply
from codology.model.linking import LinkedDeclarations
from codology.model.snapshot import Snapshot
from codology.read.function_read import (
    FunctionReadObserver,
    FunctionReadProvider,
    FunctionReadRejected,
    FunctionReads,
)
from codology.read.link_graph import BoundLinkGraph
from codology.read.link_traversal import LinkTraversalAdapter, LinkTraversalLimits
from codology.read.query import Principal, ReadDenied
from codology.read.schema import FieldValueRejected
from codology.read.typed_object import KeyAuthority

FUNCTION_TOOL_NAME = "host_function_call"
MAX_ARGUMENT_BYTES = 64 * 1024


class FunctionToolRefused(Exception):
    """A uniform refusal; the reason stays on the protected host side."""

    def __init__(self, reason: str = "refused") -> None:
        super().__init__("function call refused")
        self.reason = reason


@dataclass(frozen=True, slots=True)
class HostFunctionReadContract:
    """Host-fixed Function wiring; a callback cannot replace any of it."""

    published: Snapshot
    linked: LinkedDeclarations
    bound: BoundFunction
    contract: FunctionContract
    authority: HostReadAuthority
    provider: FunctionReadProvider
    graph: BoundLinkGraph | None = None
    adapter: LinkTraversalAdapter | None = None
    limits: LinkTraversalLimits | None = None
    observer: FunctionReadObserver | None = None
    set_reads: FunctionSetReads | None = None
    keys: KeyAuthority | None = None

    audit_recorder: AuditRecorder | None = None

    def __post_init__(self) -> None:
        if not isinstance(cast(object, self.published), Snapshot):
            raise TypeError("published must be a Snapshot.")
        if not isinstance(cast(object, self.linked), LinkedDeclarations):
            raise TypeError("linked must be LinkedDeclarations.")
        if not isinstance(cast(object, self.bound), BoundFunction):
            raise TypeError("bound must be a BoundFunction.")
        if not isinstance(cast(object, self.contract), FunctionContract):
            raise TypeError("contract must be a FunctionContract.")
        if self.contract.definition != self.bound.function:
            raise ValueError("contract does not match the bound Function.")
        if not isinstance(cast(object, self.authority), HostReadAuthority):
            raise TypeError("authority must be a HostReadAuthority.")
        if not callable(getattr(self.provider, "fetch", None)) or not callable(
            getattr(self.provider, "resolve", None)
        ):
            raise TypeError("provider must implement fetch and resolve.")
        traversal = (self.graph, self.adapter, self.limits)
        if any(part is not None for part in traversal) and not all(
            part is not None for part in traversal
        ):
            raise ValueError("graph, adapter and limits must be supplied together.")
        if self.graph is not None and not isinstance(cast(object, self.graph), BoundLinkGraph):
            raise TypeError("graph must be a BoundLinkGraph or None.")
        if self.adapter is not None and not callable(getattr(self.adapter, "execute_route", None)):
            raise TypeError("adapter must implement execute_route().")
        if self.limits is not None and not isinstance(
            cast(object, self.limits), LinkTraversalLimits
        ):
            raise TypeError("limits must be LinkTraversalLimits or None.")
        if self.set_reads is not None:
            if self.set_reads.function != self.bound.function:
                raise ValueError("set read binding names another Function.")
            if (
                self.set_reads.dependency not in self.bound.dependencies
                or self.set_reads.permission != self.bound.permission
            ):
                raise ValueError("set read binding does not match the declared dependency.")
            if self.set_reads.authority is not self.authority:
                raise ValueError("set read binding uses another host authority.")
        if self.keys is not None and not callable(getattr(self.keys, "permits", None)):
            raise TypeError("keys must implement permits().")
        if self.audit_recorder is not None and not isinstance(
            cast(object, self.audit_recorder), AuditRecorder
        ):
            raise TypeError("audit_recorder must implement the audit recorder seam.")


_REFUSED = ToolReply(("function call refused",), is_error=True)


def _json_text(payload: Mapping[str, object]) -> str:
    try:
        text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    except (TypeError, ValueError, UnicodeEncodeError):
        raise FunctionToolRefused("result") from None
    if len(text.encode("utf-8")) > MAX_ARGUMENT_BYTES:
        raise FunctionToolRefused("result")
    return text


def _page_payload(page: FunctionSetPage) -> dict[str, object]:
    """Redact one validated typed page into a JSON-safe transport shape."""
    rows: list[dict[str, object]] = []
    for row in page.rows:
        values: dict[str, object] = {}
        for name, value in row.values.items():
            values[name] = value.isoformat() if isinstance(value, datetime) else value
        rows.append(
            {
                "definition": [row.definition.identity, row.definition.version],
                "key": row.key,
                "revision": row.instance_version,
                "values": values,
            }
        )
    return {
        "dependency": [page.dependency.identity, page.dependency.version],
        "rows": rows,
        "count": page.count,
        "next_cursor": page.next_cursor,
        "admission": page.admission,
    }


def _result_payload(contract: HostFunctionReadContract, value: object) -> object:
    if contract.set_reads is not None and type(value) is FunctionSetPage:
        return _page_payload(value)
    return value


@final
class HostFunctionToolset:
    """One allowlisted Function call surface bound to one host session."""

    def __init__(self, contract: HostFunctionReadContract) -> None:
        if not isinstance(cast(object, contract), HostFunctionReadContract):
            raise TypeError("a HostFunctionReadContract is required.")
        self._contract = contract
        self._definitions = (
            HostToolDefinition(
                name=FUNCTION_TOOL_NAME,
                description=(
                    "Call one allowlisted, exported Function for the bound host "
                    "session with its declared arguments."
                ),
                parameters={
                    "type": "object",
                    "properties": {"arguments": {"type": "object"}},
                    "required": ["arguments"],
                    "additionalProperties": False,
                },
            ),
        )
        self._ticket: HostSession | None = None
        self._policy: HostPolicyAuthority | None = None
        self._boundary: PrincipalBoundary | None = None
        self._child = ""
        self._channel = ""

    def definitions(self) -> tuple[HostToolDefinition, ...]:
        """The exact Function tool surface this host may register."""
        return self._definitions

    def bind(
        self,
        ticket: HostSession,
        *,
        child: str,
        channel: str,
        policy: HostPolicyAuthority,
    ) -> None:
        """Bind to one live session and channel before any Function call."""
        if self._ticket is not None:
            raise RuntimeError("Function toolset is already bound to one session.")
        if not isinstance(cast(object, ticket), HostSession):
            raise TypeError("a host session ticket is required.")
        if (
            not isinstance(cast(object, child), str)
            or not child
            or not isinstance(cast(object, channel), str)
            or not channel
        ):
            raise ValueError("child and channel ids are required.")
        if not isinstance(cast(object, policy), HostPolicyAuthority):
            raise TypeError("a host policy authority is required.")
        self._ticket = ticket
        self._child = child
        self._channel = channel
        self._policy = policy
        self._boundary = PrincipalBoundary(policy)

    def close(self) -> None:
        """Forget the binding; repeated close is harmless."""
        self._ticket = None
        self._child = ""
        self._channel = ""
        self._policy = None
        self._boundary = None

    def dispatch(self, call: HostToolCall, grants: SessionGrantSet) -> ToolReply:
        """Answer one accepted callback without leaking detail on refusal."""
        try:
            return self._dispatch(call, grants)
        except FunctionToolRefused as exc:
            if exc.reason != "result":
                record_attempt_fact(
                    self._contract.audit_recorder,
                    new_audit_fact(
                        actor_ref=grants.subject,
                        tenant_id=grants.tenant,
                        scopes=(),
                        operation_kind="function_call",
                        definition=self._contract.bound.function,
                        decision_class="DENIED",
                        outcome_class="DENIED",
                        correlation_id=uuid.uuid4().hex,
                    ),
                )
            return _REFUSED
        except Exception:
            return _REFUSED

    def _dispatch(self, call: object, grants: object) -> ToolReply:
        if not isinstance(call, HostToolCall) or not isinstance(grants, SessionGrantSet):
            raise FunctionToolRefused("arguments")
        if self._ticket is None or self._policy is None or self._boundary is None:
            raise FunctionToolRefused("binding")
        if call.tool_name != FUNCTION_TOOL_NAME:
            raise FunctionToolRefused("tool")
        if set(call.arguments) != {"arguments"}:
            raise FunctionToolRefused("arguments")
        arguments = call.arguments["arguments"]
        if not isinstance(arguments, Mapping):
            raise FunctionToolRefused("arguments")
        typed_arguments = cast(Mapping[str, object], arguments)
        try:
            self._boundary.check_declared(call.arguments)
            self._boundary.check_declared(typed_arguments)
        except BoundaryRefused:
            raise FunctionToolRefused("self_declared") from None

        contract = self._contract
        try:
            snapshot = contract.authority.snapshot(
                self._policy,
                self._ticket,
                child=self._child,
                channel=self._channel,
                declared=call.arguments,
                boundary=self._boundary,
            )
        except (PolicyRefused, TypeError, ValueError):
            raise FunctionToolRefused("authority") from None
        if snapshot.live.subject != grants.subject or snapshot.live.tenant != grants.tenant:
            raise FunctionToolRefused("binding")
        function_grant = contract.authority.function(contract.bound.function)
        if function_grant is None or function_grant.permission != contract.bound.permission:
            raise FunctionToolRefused("authority")
        try:
            root = self._boundary.decide(
                self._ticket,
                child=self._child,
                channel=self._channel,
                target=OperationTarget(
                    operation=FUNCTION_OPERATION,
                    definition=contract.bound.function,
                    claims=(
                        PermissionClaim(
                            contract.bound.function.identity,
                            FUNCTION_ACTION,
                            function_grant.permission,
                        ),
                    ),
                    scopes=function_grant.scopes,
                ),
                declared=call.arguments,
                grants=grants,
            )
            permissions = {function_grant.permission}
            for dependency in contract.bound.dependencies:
                resource = contract.authority.resource(dependency)
                if resource is None:
                    raise FunctionToolRefused("authority")
                decision = self._boundary.decide(
                    self._ticket,
                    child=self._child,
                    channel=self._channel,
                    target=OperationTarget(
                        operation="query",
                        definition=dependency,
                        claims=(
                            PermissionClaim(dependency.identity, "read", resource.read_permission),
                        ),
                        scopes=resource.scopes,
                    ),
                    declared=call.arguments,
                    grants=grants,
                )
                permissions.update(decision.authority.principal.permissions)
            principal = Principal(
                identity=root.authority.principal.identity,
                tenant=root.authority.principal.tenant,
                permissions=frozenset(permissions),
            )
        except (BoundaryRefused, PolicyRefused, TypeError, ValueError):
            raise FunctionToolRefused("authority") from None
        if contract.set_reads is not None:
            set_principal = contract.set_reads.principal(snapshot)
            if set_principal is None:
                raise FunctionToolRefused("authority")
            principal = Principal(
                identity=principal.identity,
                tenant=principal.tenant,
                permissions=principal.permissions | set_principal.permissions,
            )
        if function_grant.permission not in principal.permissions:
            raise FunctionToolRefused("authority")

        authority = HostFunctionReadAuthority(
            self._policy,
            self._ticket,
            child=self._child,
            channel=self._channel,
            config=contract.authority,
            dependencies=contract.bound.dependencies,
        )
        reads = FunctionReads(
            provider=contract.provider,
            authority=authority,
            graph=contract.graph,
            adapter=contract.adapter,
            limits=contract.limits,
            observer=contract.observer,
            keys=contract.keys,
        )
        try:
            result = call_function(
                published=contract.published,
                bound=contract.bound,
                linked=contract.linked,
                principal=principal,
                contract=contract.contract,
                parameters=dict(typed_arguments),
                reads=reads,
                set_reads=contract.set_reads,
                audit=contract.audit_recorder,
                audit_scope=function_grant.scopes,
            )
        except (
            FunctionCallDenied,
            FunctionUnavailable,
            FunctionReadRejected,
            FieldValueRejected,
            ReadDenied,
            PolicyRefused,
            sqlite3.Error,
            KeyError,
            TypeError,
            ValueError,
        ):
            raise FunctionToolRefused("result") from None
        return ToolReply(
            (
                _json_text(
                    {
                        "function": contract.bound.function.identity,
                        "result": _result_payload(contract, result.value),
                        "call_id": result.provenance.call_id,
                    }
                ),
            )
        )


__all__ = [
    "FUNCTION_TOOL_NAME",
    "FunctionToolRefused",
    "HostFunctionReadContract",
    "HostFunctionToolset",
    "MAX_ARGUMENT_BYTES",
]
