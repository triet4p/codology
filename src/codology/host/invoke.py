"""Host-side invoke tools served over the same session-bound RPC channel.

The trusted parent registers one narrow invoke tool beside the read tools. A
callback emitted by a real child turn supplies only business input and opaque
handles issued by an earlier authorized read. The host rechecks the bound
session, the root claim, every declared child claim and each separate read
grant at the current scope before it asks the engine to invoke. Issued refs are
obtained from the read toolset's live handle store; none is built from tool
arguments, and no principal, tenant, permission or storage value crosses the
wire.

The engine runs the declared handler tree, applies guarded cross-module writes
and claims the scoped request key in one transaction. A repeat of the same key
replays the stored execution instead of running handlers again. Nothing is
returned to the child unless a separate live ``execution.read`` grant is also
present, and every refusal is one uniform text without backend detail.

This module is a host business gate, not an authentication mechanism, an OS
sandbox or a full conformance result.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import cast, final

from codology.actions.audit import AuditRecorder, record_denied_attempt
from codology.actions.binding import BoundAction
from codology.actions.engine import ScopedEngineProvider, invoke
from codology.actions.ports import GuardedCreate, GuardedWrite
from codology.actions.waiting import AwaitingExecution
from codology.host import write_gate as _write_gate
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
from codology.host.invoke_arguments import (
    MAX_AMOUNT_MINOR,
    InvokeRefusalReason,
    InvokeRefused,
)
from codology.host.invoke_arguments import (
    REFUSED_REPLY as _REFUSED,
)
from codology.host.invoke_arguments import (
    invoke_amount as _amount,
)
from codology.host.invoke_arguments import (
    invoke_reply as _reply,
)
from codology.host.invoke_arguments import (
    invoke_text as _text,
)
from codology.host.invoke_limit import (
    LimitPorts,
    ResolvedLimit,
    add_limit_grant,
    add_limit_parameter,
    dependency_context,
    expected_read_definitions,
    invoke_argument_keys,
    invoke_tool_definition,
    issued_scope_refusal,
    limit_pair_refusal,
    limit_permissions,
    reauthorize_limit,
    resolve_issued_limit,
    resolve_limit_handle,
)
from codology.host.rpc import HostToolCall, HostToolDefinition, ToolReply
from codology.model.linking import LinkedDeclarations
from codology.model.snapshot import DefinitionKey
from codology.money import MinorMoney
from codology.read.query import Principal, ReadDenied, ReadGrant, VersionedRef, is_issued_ref

INVOKE_TOOL_NAME = "host_business_invoke"

MAX_TEXT_LENGTH = 256
MAX_REQUEST_KEY_LENGTH = 128

_HOST_REFUSALS = (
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


@dataclass(frozen=True, slots=True)
class InvokeContract:
    """Host-fixed wiring for one invoke action, its claims and its read set."""

    action: DefinitionKey
    order: DefinitionKey
    budget: DefinitionKey
    linked: LinkedDeclarations
    bound: BoundAction
    provider: ScopedEngineProvider
    claims: tuple[PermissionClaim, ...]
    read_claims: Mapping[DefinitionKey, PermissionClaim]
    write_claims: Mapping[DefinitionKey, tuple[PermissionClaim, ...]]
    record_claim: PermissionClaim
    scopes: tuple[str, ...]
    currency: str
    amount_parameter: str | None = "amount"
    limit: DefinitionKey | None = None
    seal_pending: Callable[[AwaitingExecution], str] | None = None
    audit_recorder: AuditRecorder | None = None

    def __post_init__(self) -> None:
        if self.audit_recorder is not None and not isinstance(
            cast(object, self.audit_recorder), AuditRecorder
        ):
            raise TypeError("audit_recorder must implement the audit recorder seam.")
        for key in (self.action, self.order, self.budget, self.limit):
            if key is not None and type(key) is not DefinitionKey:
                raise TypeError("invoke contract keys must be version-explicit.")
        claims = tuple(self.claims)
        if not claims or any(type(claim) is not PermissionClaim for claim in claims):
            raise ValueError("claims must hold at least one PermissionClaim.")
        primaries = tuple(claim for claim in claims if claim.definition == self.action.identity)
        if len(primaries) != 1:
            raise ValueError("the invoke action needs exactly one primary claim.")
        if any(claim.permission == self.record_claim.permission for claim in claims):
            raise ValueError("record display authority must not be an invoke claim.")
        if type(self.record_claim) is not PermissionClaim:
            raise TypeError("record_claim must be a PermissionClaim.")
        if self.record_claim.definition != self.action.identity:
            raise ValueError("record display must name the original action.")
        reads = dict(self.read_claims)
        expected_reads = expected_read_definitions(self.order, self.budget, self.limit)
        if set(reads) != expected_reads:
            raise ValueError("read grants must cover exactly the invoke read set.")
        for key, claim in reads.items():
            if type(key) is not DefinitionKey or type(claim) is not PermissionClaim:
                raise TypeError("read claims must be keyed by pinned definitions.")
            if claim.definition != key.identity or claim.action != "read":
                raise ValueError("a read claim must name its own definition and read action.")
        write_claims = {
            key: tuple(resource_claims) for key, resource_claims in self.write_claims.items()
        }
        if not self.bound.session or set(write_claims) != set(self.bound.session.writes):
            raise ValueError("write claims must cover exactly the enlisted write set.")
        for key, claims_for_resource in write_claims.items():
            if type(key) is not DefinitionKey or not claims_for_resource:
                raise ValueError("each enlisted resource needs explicit field-write claims.")
            if (
                len(set(claims_for_resource)) != len(claims_for_resource)
                or any(type(claim) is not PermissionClaim for claim in claims_for_resource)
                or any(claim.definition != key.identity for claim in claims_for_resource)
            ):
                raise ValueError("field-write claims must be distinct and name their resource.")
            resource = self.provider.resources.get(key.identity)
            codec_lookup = getattr(self.provider, "codec_for", None)
            codec = codec_lookup(key) if callable(codec_lookup) else None
            mapped_fields = getattr(codec, "fields", None)
            columns: set[str] = (
                set(cast(Mapping[str, object], mapped_fields))
                if isinstance(mapped_fields, Mapping)
                else set(resource.columns)
                if resource is not None
                else set()
            )
            if resource is None or any(
                claim.action not in columns for claim in claims_for_resource
            ):
                raise ValueError("field-write claims must name mapped logical fields.")
        money_parameter = self.amount_parameter
        if money_parameter is not None and (
            not isinstance(cast(object, money_parameter), str)
            or not money_parameter.strip()
            or money_parameter in {"order", "budget", "limit", "reason"}
        ):
            raise ValueError("amount_parameter must name a distinct Action input or be None.")
        scopes = tuple(self.scopes)
        if not scopes or len(set(scopes)) != len(scopes):
            raise ValueError("scopes must hold distinct, explicit scope names.")
        if not isinstance(cast(object, self.currency), str) or not self.currency.strip():
            raise ValueError("currency must be a pinned, non-empty string.")
        object.__setattr__(self, "claims", claims)
        object.__setattr__(self, "read_claims", MappingProxyType(reads))
        object.__setattr__(self, "write_claims", MappingProxyType(write_claims))
        object.__setattr__(self, "scopes", scopes)


@final
class HostInvokeToolset:
    """One allowlisted invoke tool bound to one operator session and channel."""

    def __init__(self, read: HostReadToolset, contract: InvokeContract) -> None:
        if not isinstance(cast(object, read), HostReadToolset) or not isinstance(
            cast(object, contract), InvokeContract
        ):
            raise TypeError("an authorized read toolset and an invoke contract are required.")
        self._read = read
        self._contract = contract
        self._ticket: HostSession | None = None
        self._policy: HostPolicyAuthority | None = None
        self._boundary: PrincipalBoundary | None = None
        self._child = ""
        self._channel = ""
        self._limit_ports = LimitPorts(self._authorize_read, read.ref_for, _text, MAX_TEXT_LENGTH)
        self._definitions: tuple[HostToolDefinition, ...] = (
            invoke_tool_definition(contract, INVOKE_TOOL_NAME),
        )

    def definitions(self) -> tuple[HostToolDefinition, ...]:
        """The exact invoke tool surface registered with the child channel."""
        return self._definitions

    def bind(
        self,
        ticket: HostSession,
        *,
        child: str,
        channel: str,
        policy: HostPolicyAuthority,
    ) -> None:
        """Bind to one live session and channel before any invoke."""
        if self._ticket is not None:
            raise RuntimeError("invoke toolset is already bound to one session.")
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

    def _record_denied(self, actor: tuple[str, str, str] | None, grants: SessionGrantSet) -> None:
        """Record one pre-engine DENIED attempt; the refusal always stands."""
        record_denied_attempt(
            self._contract.audit_recorder,
            actor_ref=actor[0] if actor is not None else grants.subject,
            tenant_id=actor[1] if actor is not None else grants.tenant,
            scopes=self._contract.scopes,
            operation_kind="action_invoke",
            definition=self._contract.action,
            policy_revision=actor[2] if actor is not None else "",
        )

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
            raise InvokeRefused("arguments")
        if self._ticket is None or self._policy is None or self._boundary is None:
            raise InvokeRefused("binding")
        if call.tool_name != INVOKE_TOOL_NAME:
            raise InvokeRefused("tool")
        contract = self._contract
        keys = set(call.arguments)
        expected_keys = invoke_argument_keys(contract.amount_parameter, contract.limit)
        if keys != expected_keys:
            raise InvokeRefused("arguments")
        order_handle = _text(call.arguments["order_handle"], MAX_TEXT_LENGTH)
        budget_handle = _text(call.arguments["budget_handle"], MAX_TEXT_LENGTH)
        reason = _text(call.arguments["reason"], MAX_TEXT_LENGTH)
        request_key = _text(call.arguments["request_key"], MAX_REQUEST_KEY_LENGTH)

        root_actor: tuple[str, str, str] | None = None
        try:
            root = self._authorize_invoke(call.arguments, grants)
            root_actor = (root.principal.identity, root.principal.tenant, root.revision)
            order = self._authorize_read(
                contract.order, contract.read_claims[contract.order], grants
            )
            budget = self._authorize_read(
                contract.budget, contract.read_claims[contract.budget], grants
            )
            limit = resolve_limit_handle(contract, call.arguments, grants, self._limit_ports)
            order_ref = self._read.ref_for(order_handle, contract.order, grants)
            budget_ref = self._read.ref_for(budget_handle, contract.budget, grants)
            amount_minor = (
                _amount(call.arguments["amount_minor"])
                if contract.amount_parameter is not None
                else None
            )
        except _HOST_REFUSALS:
            self._record_denied(root_actor, grants)
            raise
        return self._invoke_refs(
            root,
            order,
            budget,
            order_ref,
            budget_ref,
            reason=reason,
            request_key=request_key,
            amount_minor=amount_minor,
            declared=call.arguments,
            grants=grants,
            limit=limit,
        )

    def invoke_durable(
        self,
        order_handle: object,
        budget_ref: object,
        *,
        reason: object,
        request_key: object,
        grants: object,
        amount_minor: object = None,
        limit_ref: object = None,
    ) -> ToolReply:
        """Invoke the Action with a resolver-issued Budget ref, never a Budget handle.

        This is a host-internal Python entry, not another child tool. The ref
        must come from a durable resolution issued under live read authority;
        the regular invoke claims, dependency read gates, write authorizer,
        final re-authorization and commit guard all still apply.
        """
        try:
            return self._invoke_durable(
                order_handle,
                budget_ref,
                reason=reason,
                request_key=request_key,
                grants=grants,
                amount_minor=amount_minor,
                limit_ref=limit_ref,
            )
        except _HOST_REFUSALS:
            return _REFUSED
        except Exception:
            return _REFUSED

    def _invoke_durable(
        self,
        order_handle: object,
        budget_ref: object,
        *,
        reason: object,
        request_key: object,
        grants: object,
        amount_minor: object,
        limit_ref: object = None,
    ) -> ToolReply:
        if not isinstance(grants, SessionGrantSet):
            raise InvokeRefused("arguments")
        if self._ticket is None or self._policy is None or self._boundary is None:
            raise InvokeRefused("binding")
        contract = self._contract
        order_token = _text(order_handle, MAX_TEXT_LENGTH)
        reason_text = _text(reason, MAX_TEXT_LENGTH)
        request = _text(request_key, MAX_REQUEST_KEY_LENGTH)
        if not is_issued_ref(budget_ref):
            raise InvokeRefused("definition")
        typed = cast(VersionedRef[object], budget_ref)
        if typed.definition != contract.budget:
            raise InvokeRefused("definition")
        if contract.amount_parameter is None:
            if amount_minor is not None:
                raise InvokeRefused("arguments")
            amount: int | None = None
        else:
            amount = _amount(amount_minor)
        declared: dict[str, object] = {"reason": reason_text, "request_key": request}
        if amount is not None:
            declared["amount_minor"] = amount
        root_actor: tuple[str, str, str] | None = None
        try:
            root = self._authorize_invoke(declared, grants)
            root_actor = (root.principal.identity, root.principal.tenant, root.revision)
            order = self._authorize_read(
                contract.order, contract.read_claims[contract.order], grants
            )
            budget = self._authorize_read(
                contract.budget, contract.read_claims[contract.budget], grants
            )
            if issued_scope_refusal(typed, budget.principal.tenant, contract.scopes) is not None:
                raise InvokeRefused("scope")
            limit = resolve_issued_limit(contract, limit_ref, grants, self._limit_ports)
            if isinstance(limit, str):
                raise InvokeRefused(limit)
            order_ref = self._read.ref_for(order_token, contract.order, grants)
        except _HOST_REFUSALS:
            self._record_denied(root_actor, grants)
            raise
        return self._invoke_refs(
            root,
            order,
            budget,
            order_ref,
            typed,
            reason=reason_text,
            request_key=request,
            amount_minor=amount,
            declared=declared,
            grants=grants,
            limit=limit,
        )

    def _invoke_refs(
        self,
        root: HostAuthorityDecision,
        order: HostAuthorityDecision,
        budget: HostAuthorityDecision,
        order_ref: VersionedRef[object],
        budget_ref: VersionedRef[object],
        *,
        reason: str,
        request_key: str,
        amount_minor: int | None,
        declared: Mapping[str, object],
        grants: SessionGrantSet,
        limit: ResolvedLimit | None = None,
    ) -> ToolReply:
        contract = self._contract
        try:
            if order_ref.definition != contract.order or budget_ref.definition != contract.budget:
                raise InvokeRefused("definition")
            pair_refusal = limit_pair_refusal(contract.limit, limit)
            if pair_refusal is not None:
                raise InvokeRefused(pair_refusal)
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
                    raise InvokeRefused("arguments")
                parameters[contract.amount_parameter] = MinorMoney(contract.currency, amount_minor)
        except _HOST_REFUSALS:
            self._record_denied(
                (root.principal.identity, root.principal.tenant, root.revision), grants
            )
            raise

        def authorize_write(definition: DefinitionKey, fields: frozenset[str]) -> None:
            claims = contract.write_claims.get(definition)
            by_field = {claim.action: claim for claim in claims or ()}
            if not fields or not fields <= by_field.keys():
                raise PermissionError("field write denied.")
            for field_name in fields:
                self._authorize_write(definition, by_field[field_name], grants)

        def authorize_plan(
            writes: tuple[GuardedWrite, ...], creates: tuple[GuardedCreate, ...]
        ) -> None:
            # This host plan is exactly the two guarded writes below; a create
            # is never part of it and must not slip through on table presence.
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

        result = invoke(
            linked=contract.linked,
            action=contract.action,
            bound=contract.bound,
            provider=contract.provider,
            principal=principal,
            grants=read_grants,
            parameters=parameters,
            request_key=request_key,
            write_authorizer=authorize_write,
            authorize_plan=authorize_plan,
            seal_pending=contract.seal_pending,
            audit=contract.audit_recorder,
            policy_revision=root.revision,
            authorize_pending=lambda waiting: _write_gate.authorize_pending_wait(
                waiting=waiting, invoke=self, principal=principal, grants=grants
            ),
        )
        self._authorize_display(grants, principal)
        if result.attempt.code == "UNKNOWN":
            return _reply({"status": "UNKNOWN", "request_key": request_key})
        if result.attempt.code == "AWAITING_APPROVAL":
            if result.execution is None or result.execution.required_approval is None:
                raise InvokeRefused("authority")
            return _reply(
                {
                    "status": "AWAITING_APPROVAL",
                    "execution_id": result.execution.execution_id,
                    "request_key": request_key,
                }
            )
        if result.attempt.code != "COMMITTED" or result.execution is None:
            raise InvokeRefused("authority")
        execution = result.execution
        return _reply(
            {
                "status": "COMMITTED",
                "execution_id": execution.execution_id,
                "request_key": request_key,
                "deduplicated": execution.deduplicated,
                "committed": [
                    {
                        "resource": change.resource,
                        "key": change.key,
                        "version": change.version,
                    }
                    for change in execution.committed
                ],
                "children": [child.identity for child in execution.children],
            }
        )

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
            raise InvokeRefused("scope")
        return grant

    def _authorize_display(self, grants: SessionGrantSet, principal: Principal) -> None:
        assert self._ticket is not None and self._boundary is not None
        contract = self._contract
        target = OperationTarget(
            operation="record",
            definition=contract.action,
            claims=(contract.record_claim,),
            scopes=contract.scopes,
        )
        decision = self._boundary.decide(
            self._ticket,
            child=self._child,
            channel=self._channel,
            target=target,
            declared={},
            grants=grants,
        )
        if (
            decision.authority.principal.identity != principal.identity
            or decision.authority.principal.tenant != principal.tenant
        ):
            raise InvokeRefused("scope")

    @property
    def contract(self) -> InvokeContract:
        """The immutable host-fixed Action and authority contract."""
        return self._contract

    def requester_context(
        self, grants: SessionGrantSet
    ) -> tuple[Principal, dict[DefinitionKey, ReadGrant]]:
        """Resolve the requester's current action and dependency-read grants."""
        return dependency_context(
            self._contract, self._authorize_invoke, self._limit_ports, self._checked_grant, grants
        )

    def authorize_display(self, grants: SessionGrantSet, principal: Principal) -> None:
        """Check live record permission before returning a stored Action outcome."""
        self._authorize_display(grants, principal)

    def authorize_resume_plan(
        self,
        grants: SessionGrantSet,
        waiting: AwaitingExecution,
        writes: tuple[GuardedWrite, ...],
        creates: tuple[GuardedCreate, ...],
    ) -> None:
        """Apply requester and field-write gates to the recomputed pinned plan."""
        if self._ticket is None or self._boundary is None or self._policy is None:
            raise PermissionError("resume authority denied.")
        _write_gate.authorize_resume_plan(
            boundary=self._boundary,
            ticket=self._ticket,
            child=self._child,
            channel=self._channel,
            grants=grants,
            claims=self._contract.write_claims,
            writes=writes,
            creates=creates,
            scopes=self._contract.scopes,
            waiting=waiting,
            reauthorize=lambda: self.requester_context(grants)[0],
        )


@final
class HostBusinessToolset:
    """The read and invoke surface bound to one operator session and child."""

    def __init__(self, read: HostReadToolset, invoke_toolset: HostInvokeToolset) -> None:
        if not isinstance(cast(object, read), HostReadToolset) or not isinstance(
            cast(object, invoke_toolset), HostInvokeToolset
        ):
            raise TypeError("a read and an invoke toolset are required.")
        read_names = {definition.name for definition in read.definitions()}
        invoke_names = {definition.name for definition in invoke_toolset.definitions()}
        if read_names & invoke_names:
            raise ValueError("tool names must be distinct across the business surface.")
        self._read = read
        self._invoke = invoke_toolset
        self._definitions = read.definitions() + invoke_toolset.definitions()

    def definitions(self) -> tuple[HostToolDefinition, ...]:
        """The exact business tool surface registered with the child channel."""
        return self._definitions

    def bind(
        self,
        ticket: HostSession,
        *,
        child: str,
        channel: str,
        policy: HostPolicyAuthority,
    ) -> None:
        """Bind both toolsets to the same live session and channel."""
        self._read.bind(ticket, child=child, channel=channel, policy=policy)
        self._invoke.bind(ticket, child=child, channel=channel, policy=policy)

    def dispatch(self, call: HostToolCall, grants: SessionGrantSet) -> ToolReply:
        """Route one accepted callback to its allowlisted toolset."""
        if call.tool_name == INVOKE_TOOL_NAME:
            return self._invoke.dispatch(call, grants)
        return self._read.dispatch(call, grants)

    def close(self) -> None:
        """Release both toolsets; repeated close is harmless."""
        self._invoke.close()
        self._read.close()

    @property
    def read_toolset(self) -> HostReadToolset:
        """The read surface paired with this invoke surface."""
        return self._read

    @property
    def invoke_toolset(self) -> HostInvokeToolset:
        """The Action invoke surface paired with this read surface."""
        return self._invoke


__all__ = [
    "INVOKE_TOOL_NAME",
    "MAX_AMOUNT_MINOR",
    "MAX_REQUEST_KEY_LENGTH",
    "MAX_TEXT_LENGTH",
    "HostBusinessToolset",
    "HostInvokeToolset",
    "InvokeContract",
    "InvokeRefused",
    "InvokeRefusalReason",
]
