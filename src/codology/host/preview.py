"""Host-side preview tool served over the same session-bound RPC channel.

The trusted parent may compose this one preview tool beside the read and
invoke tools. A callback supplies only business input and opaque handles an
earlier authorized read issued. The host rechecks the bound session, the
root claim, every declared child claim and each separate read grant, takes
the refs from the read toolset's live handle store — never from tool
arguments — and re-judges the planned writes by field-write claim, exactly
as an invoke stages them. It then runs the shared preview planning core
against a read-only provider view: no writer transaction, no ledger claim,
no request key and no transport surface exists in the object planning
receives, so a preview cannot commit, enqueue or send anything.

The reply is the typed planned outline — resources, changes, children and
intended-effect outlines, with no row key, tenant, scope, version handle or
execution identity. Every other outcome (wrong session or handle, revoked
authority, a refused plan, a business rejection, a stale world) is one
uniform refusal that reveals neither the object nor the reason; the reason
stays with the trusted parent. Previewing grants nothing: it does not
satisfy, replace or mint any authority an invoke still checks for itself.

This module is a host business gate, not an authentication mechanism, an
OS sandbox or a full conformance result.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Mapping
from typing import Literal, NoReturn, cast, final

from codology.actions.planning import PreviewResult, preview_result
from codology.actions.ports import (
    Assignment,
    GuardedCreate,
    GuardedWrite,
    ResourceSpec,
    ScopedEngineProvider,
)
from codology.host.authority.policy import (
    HostAuthorityDecision,
    HostPolicyAuthority,
    OperationTarget,
    PermissionClaim,
    PolicyRefused,
)
from codology.host.authority.principal import BoundaryRefused, PrincipalBoundary
from codology.host.authority.session import HostSession, SessionGrantSet
from codology.host.business import HostReadToolset, ReadRefused
from codology.host.invoke_arguments import InvokeRefused, invoke_amount, invoke_text
from codology.host.invoke_contract import InvokeContract
from codology.host.invoke_limit import (
    LimitPorts,
    ResolvedLimit,
    add_limit_grant,
    add_limit_parameter,
    limit_pair_refusal,
    limit_permissions,
    reauthorize_limit,
    resolve_limit_handle,
)
from codology.host.rpc import HostToolCall, HostToolDefinition, ToolReply
from codology.model.snapshot import DefinitionKey
from codology.money import MinorMoney
from codology.read.query import Principal, QueryRow, ReadDenied, ReadGrant, VersionedRef

PREVIEW_TOOL_NAME = "host_business_preview"

MAX_TEXT_LENGTH = 256

PreviewRefusalReason = Literal[
    "arguments",
    "binding",
    "definition",
    "grant",
    "scope",
    "authority",
    "tool",
    "unavailable",
]

_REFUSED = ToolReply(("preview refused",), is_error=True)


class PreviewRefused(Exception):
    """A uniform refusal; the reason belongs to the protected host audit only."""

    def __init__(self, reason: PreviewRefusalReason) -> None:
        super().__init__("business preview refused")
        self.reason = reason


def _refuse(reason: PreviewRefusalReason) -> NoReturn:
    raise PreviewRefused(reason)


_HOST_REFUSALS = (
    PreviewRefused,
    InvokeRefused,
    ReadRefused,
    BoundaryRefused,
    PolicyRefused,
    ReadDenied,
    ValueError,
    KeyError,
    TypeError,
    sqlite3.Error,
)


def preview_tool_definition(contract: InvokeContract) -> HostToolDefinition:
    """Build the one preview tool definition for a contract's optional fields."""
    properties: dict[str, object] = {
        "order_handle": {"type": "string"},
        "budget_handle": {"type": "string"},
        "reason": {"type": "string"},
    }
    required = ["order_handle", "budget_handle", "reason"]
    if contract.amount_parameter is not None:
        properties["amount_minor"] = {"type": "integer"}
        required.append("amount_minor")
    if contract.limit is not None:
        properties["limit_handle"] = {"type": "string"}
        required.append("limit_handle")
    return HostToolDefinition(
        name=PREVIEW_TOOL_NAME,
        description=(
            "Preview one allowlisted business action for the bound host session "
            "using handles issued by earlier authorized reads; returns the typed "
            "planned outline and writes nothing."
        ),
        parameters={
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
        },
    )


def _preview_argument_keys(contract: InvokeContract) -> set[str]:
    keys = {"order_handle", "budget_handle", "reason"}
    if contract.amount_parameter is not None:
        keys.add("amount_minor")
    if contract.limit is not None:
        keys.add("limit_handle")
    return keys


class _ReadOnlyProvider:
    """Read-port view of the contract provider handed to preview planning.

    Exposes only mapped resources and scoped resolution, so planning
    structurally cannot open a writer transaction, claim a ledger key or
    reach a transport adapter through the object it receives.
    """

    def __init__(self, inner: ScopedEngineProvider) -> None:
        self._inner = inner

    @property
    def resources(self) -> Mapping[str, ResourceSpec]:
        return self._inner.resources

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None:
        return self._inner.resolve(ref, grant)


def _render_value(value: object) -> object:
    """Render one planned value as JSON data, refusing any other shape."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, MinorMoney):
        return {"currency": value.currency, "minor": value.minor}
    if isinstance(value, DefinitionKey):
        return {"identity": value.identity, "version": value.version}
    _refuse("authority")


def _render_assignments(values: tuple[Assignment, ...]) -> dict[str, object]:
    rendered: dict[str, object] = {}
    for assignment in values:
        if assignment.op == "set":
            rendered[assignment.column] = _render_value(assignment.value)
        else:
            rendered[assignment.column] = {
                "op": assignment.op,
                "value": _render_value(assignment.value),
            }
    return rendered


def _outline_reply(result: PreviewResult) -> ToolReply:
    """Serialize the planned outline; it carries no commit identity at all."""
    payload: dict[str, object] = {
        "status": "planned",
        "would_create": result.would_create,
        "creates": [
            {"resource": create.resource, "values": _render_assignments(create.values)}
            for create in result.creates
        ],
        "writes": [
            {"resource": write.resource, "changes": _render_assignments(write.changes)}
            for write in result.writes
        ],
        "children": [child.identity for child in result.children],
        "effects": [
            {
                "effect": effect.effect.identity,
                "version": effect.effect.version,
                "payload": _render_assignments(effect.payload),
            }
            for effect in result.effects
        ],
    }
    try:
        text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    except (TypeError, ValueError, UnicodeEncodeError):
        raise PreviewRefused("authority") from None
    return ToolReply((text,))


@final
class HostPreviewToolset:
    """One allowlisted preview tool bound to one operator session and channel."""

    def __init__(self, read: HostReadToolset, contract: InvokeContract) -> None:
        if not isinstance(cast(object, read), HostReadToolset) or not isinstance(
            cast(object, contract), InvokeContract
        ):
            raise TypeError("an authorized read toolset and a preview contract are required.")
        self._read = read
        self._contract = contract
        self._ticket: HostSession | None = None
        self._policy: HostPolicyAuthority | None = None
        self._boundary: PrincipalBoundary | None = None
        self._child = ""
        self._channel = ""
        self._limit_ports = LimitPorts(
            self._authorize_read, read.ref_for, invoke_text, MAX_TEXT_LENGTH
        )
        self._definitions: tuple[HostToolDefinition, ...] = (preview_tool_definition(contract),)

    def definitions(self) -> tuple[HostToolDefinition, ...]:
        """The exact preview tool surface registered with the child channel."""
        return self._definitions

    def bind(
        self,
        ticket: HostSession,
        *,
        child: str,
        channel: str,
        policy: HostPolicyAuthority,
    ) -> None:
        """Bind to one live session and channel before any preview."""
        if self._ticket is not None:
            raise RuntimeError("preview toolset is already bound to one session.")
        if not isinstance(cast(object, ticket), HostSession) or not isinstance(
            cast(object, policy), HostPolicyAuthority
        ):
            raise TypeError("a host session and a host policy authority are required.")
        if (
            not isinstance(cast(object, child), str)
            or not child
            or not isinstance(cast(object, channel), str)
            or not channel
        ):
            raise ValueError("child and channel ids are required.")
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
        except _HOST_REFUSALS:
            return _REFUSED
        except Exception:
            return _REFUSED

    def _dispatch(self, call: object, grants: object) -> ToolReply:
        if not isinstance(call, HostToolCall) or not isinstance(grants, SessionGrantSet):
            raise PreviewRefused("arguments")
        if self._ticket is None or self._policy is None or self._boundary is None:
            raise PreviewRefused("binding")
        if call.tool_name != PREVIEW_TOOL_NAME:
            raise PreviewRefused("tool")
        contract = self._contract
        if set(call.arguments) != _preview_argument_keys(contract):
            raise PreviewRefused("arguments")
        order_handle = invoke_text(call.arguments["order_handle"], MAX_TEXT_LENGTH)
        budget_handle = invoke_text(call.arguments["budget_handle"], MAX_TEXT_LENGTH)
        reason = invoke_text(call.arguments["reason"], MAX_TEXT_LENGTH)
        root = self._authorize_invoke(call.arguments, grants)
        order = self._authorize_read(contract.order, contract.read_claims[contract.order], grants)
        budget = self._authorize_read(
            contract.budget, contract.read_claims[contract.budget], grants
        )
        limit = resolve_limit_handle(contract, call.arguments, grants, self._limit_ports)
        order_ref = self._read.ref_for(order_handle, contract.order, grants)
        budget_ref = self._read.ref_for(budget_handle, contract.budget, grants)
        amount_minor = (
            invoke_amount(call.arguments["amount_minor"])
            if contract.amount_parameter is not None
            else None
        )
        return self._preview_refs(
            root,
            order,
            budget,
            order_ref,
            budget_ref,
            reason=reason,
            amount_minor=amount_minor,
            declared=call.arguments,
            grants=grants,
            limit=limit,
        )

    def _preview_refs(
        self,
        root: HostAuthorityDecision,
        order: HostAuthorityDecision,
        budget: HostAuthorityDecision,
        order_ref: VersionedRef[object],
        budget_ref: VersionedRef[object],
        *,
        reason: str,
        amount_minor: int | None,
        declared: Mapping[str, object],
        grants: SessionGrantSet,
        limit: ResolvedLimit | None = None,
    ) -> ToolReply:
        contract = self._contract
        if order_ref.definition != contract.order or budget_ref.definition != contract.budget:
            raise PreviewRefused("definition")
        pair_refusal = limit_pair_refusal(contract.limit, limit)
        if pair_refusal is not None:
            raise PreviewRefused(pair_refusal)
        permissions = frozenset(
            root.principal.permissions
            | order.principal.permissions
            | budget.principal.permissions
            | limit_permissions(limit)
        )
        principal = Principal(
            identity=root.principal.identity,
            tenant=root.principal.tenant,
            permissions=permissions,
        )
        read_grants = {
            contract.order: self._checked_grant(contract.order, order),
            contract.budget: self._checked_grant(contract.budget, budget),
        }
        add_limit_grant(read_grants, limit, self._checked_grant)
        parameters: dict[str, object] = {
            "order": order_ref,
            "budget": budget_ref,
            "reason": reason,
        }
        add_limit_parameter(parameters, limit)
        if contract.amount_parameter is not None:
            if amount_minor is None:
                raise PreviewRefused("arguments")
            parameters[contract.amount_parameter] = MinorMoney(contract.currency, amount_minor)
        result = preview_result(
            linked=contract.linked,
            action=contract.action,
            bound=contract.bound,
            provider=_ReadOnlyProvider(contract.provider),
            principal=principal,
            grants=read_grants,
            parameters=parameters,
            authorize_plan=self._plan_authorizer(
                principal, order_ref, budget_ref, declared, grants, limit
            ),
        )
        if result.kind != "planned":
            raise PreviewRefused("authority")
        return _outline_reply(result)

    def _plan_authorizer(
        self,
        principal: Principal,
        order_ref: VersionedRef[object],
        budget_ref: VersionedRef[object],
        declared: Mapping[str, object],
        grants: SessionGrantSet,
        limit: ResolvedLimit | None,
    ) -> Callable[[tuple[GuardedWrite, ...], tuple[GuardedCreate, ...]], None]:
        contract = self._contract

        def authorize_plan(
            writes: tuple[GuardedWrite, ...], creates: tuple[GuardedCreate, ...]
        ) -> None:
            # The previewed host plan is exactly the two guarded writes an
            # invoke would stage; a create is never part of it.
            if creates:
                raise PermissionError("field write denied.")
            expected = {
                contract.order.identity: (
                    contract.order,
                    order_ref.key,
                    order_ref.instance_version,
                ),
                contract.budget.identity: (
                    contract.budget,
                    budget_ref.key,
                    budget_ref.instance_version,
                ),
            }
            if len(writes) != len(expected):
                raise PermissionError("field write denied.")
            observed: set[str] = set()
            try:
                self._authorize_invoke(declared, grants)
                self._authorize_read(contract.order, contract.read_claims[contract.order], grants)
                self._authorize_read(contract.budget, contract.read_claims[contract.budget], grants)
                reauthorize_limit(limit, contract, grants, self._limit_ports)
                for write in writes:
                    target = expected.get(write.resource)
                    if (
                        target is None
                        or write.resource in observed
                        or (write.key, write.expected_version) != target[1:]
                        or write.tenant != principal.tenant
                        or set(write.scopes) != set(contract.scopes)
                    ):
                        raise PermissionError("field write denied.")
                    observed.add(write.resource)
                    by_field = {claim.action: claim for claim in contract.write_claims[target[0]]}
                    fields = {assignment.column for assignment in write.changes}
                    if not fields or not fields <= by_field.keys():
                        raise PermissionError("field write denied.")
                    for field_name in fields:
                        self._authorize_write(target[0], by_field[field_name], grants)
            except (BoundaryRefused, PolicyRefused):
                raise PermissionError("field write denied.") from None

        return authorize_plan

    def _authorize_invoke(
        self, arguments: Mapping[str, object], grants: SessionGrantSet
    ) -> HostAuthorityDecision:
        assert self._ticket is not None and self._boundary is not None
        contract = self._contract
        target = OperationTarget(
            operation="invoke",
            definition=contract.action,
            claims=contract.claims,
            scopes=contract.scopes,
        )
        decision = self._boundary.decide(
            self._ticket,
            child=self._child,
            channel=self._channel,
            target=target,
            declared=arguments,
            grants=grants,
        )
        return decision.authority

    def _authorize_read(
        self, definition: DefinitionKey, claim: PermissionClaim, grants: SessionGrantSet
    ) -> HostAuthorityDecision:
        assert self._ticket is not None and self._boundary is not None
        target = OperationTarget(
            operation="query",
            definition=definition,
            claims=(claim,),
            scopes=self._contract.scopes,
        )
        decision = self._boundary.decide(
            self._ticket,
            child=self._child,
            channel=self._channel,
            target=target,
            declared={},
            grants=grants,
        )
        return decision.authority

    def _authorize_write(
        self, definition: DefinitionKey, claim: PermissionClaim, grants: SessionGrantSet
    ) -> None:
        assert self._ticket is not None and self._boundary is not None
        target = OperationTarget(
            operation="write",
            definition=definition,
            claims=(claim,),
            scopes=self._contract.scopes,
        )
        try:
            self._boundary.decide(
                self._ticket,
                child=self._child,
                channel=self._channel,
                target=target,
                declared={},
                grants=grants,
            )
        except (BoundaryRefused, PolicyRefused):
            raise PermissionError("field write denied.") from None

    def _checked_grant(
        self, definition: DefinitionKey, decision: HostAuthorityDecision
    ) -> ReadGrant:
        grant = decision.read_grant
        if (
            grant.definition != definition
            or grant.tenant != decision.principal.tenant
            or set(grant.scopes) != set(self._contract.scopes)
        ):
            raise PreviewRefused("scope")
        return grant

    @property
    def contract(self) -> InvokeContract:
        """The immutable host-fixed Action and authority contract."""
        return self._contract

    @property
    def read_toolset(self) -> HostReadToolset:
        """The read surface this preview resolves its handles through."""
        return self._read


__all__ = [
    "PREVIEW_TOOL_NAME",
    "HostPreviewToolset",
    "PreviewRefused",
    "PreviewRefusalReason",
    "preview_tool_definition",
]
