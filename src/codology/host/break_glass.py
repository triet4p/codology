"""Host-side break-glass request and resume tools over one session channel.

The requester surface registers two narrow tools beside the business read
tools. ``host_break_glass_invoke`` accepts only opaque handles issued by an
authorized read, a reason and a request key; the host rechecks the root
``access.grant`` claim, the declared child ``session.record`` claim and both
separate read grants before the engine parks the request at its declared
approval gate. ``host_break_glass_resume`` accepts only an execution id; the
host derives the callback key and pinned approval from the trusted stored
record, rechecks the requester's live scope, root/child/read claims and
``execution.read`` authority, and re-reads the recorded approver's current
policy before the engine resumes the pinned manifest.

No principal, tenant, permission, grant, scope or callback key comes from tool
arguments. Every refusal is one uniform text. This module is a host business
gate, not an authentication mechanism, an OS sandbox or a complete
conformance result.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Literal, cast, final

from codology.actions.binding import BoundAction
from codology.actions.decision import DecisionRecord, ExecutionSnapshot
from codology.actions.engine import TransactionUnavailable, invoke
from codology.actions.ledger import EXECUTION_READ_PERMISSION, decode_result
from codology.actions.ports import CommitOutcomeUnknown, GuardedWrite
from codology.actions.ports import GuardedCreate as _GC
from codology.actions.resume import ResumeProvider
from codology.actions.resume import resume as resume_execution
from codology.actions.waiting import AwaitingExecution, RequiredApproval, decode_awaiting
from codology.host.approval import RecordedApprovalAuthority as _Recorded
from codology.host.authority.policy import (
    HostAuthorityDecision,
    HostPolicyAuthority,
    OperationTarget,
    PermissionClaim,
    PolicyRefused,
)
from codology.host.authority.principal import BoundaryRefused, PrincipalBoundary
from codology.host.authority.schema import AuthorityStoreError
from codology.host.authority.session import HostSession, SessionGrantSet, SessionRefused
from codology.host.authority.store import AuthorityStore
from codology.host.business import HostReadToolset, ReadRefused
from codology.host.pin_gate import pin_catalog
from codology.host.rpc import HostToolCall, HostToolDefinition, ToolReply
from codology.host.write_gate import authorize_approval_wait, authorize_resume_plan
from codology.model.linking import LinkedDeclarations
from codology.model.snapshot import DefinitionKey
from codology.read.query import Principal, ReadDenied, ReadGrant

INVOKE_TOOL_NAME = "host_break_glass_invoke"
RESUME_TOOL_NAME = "host_break_glass_resume"

MAX_TEXT_LENGTH = 256
MAX_REQUEST_KEY_LENGTH = 128

BreakGlassRefusalReason = Literal[
    "arguments",
    "binding",
    "definition",
    "grant",
    "scope",
    "tenant",
    "intent",
    "authority",
    "state",
    "tool",
    "unavailable",
]


class BreakGlassRefused(Exception):
    """A uniform refusal; the reason belongs to the protected host audit only."""

    def __init__(self, reason: BreakGlassRefusalReason) -> None:
        super().__init__("break-glass request refused")
        self.reason = reason


@dataclass(frozen=True, slots=True)
class BreakGlassSurface:
    """Host-fixed wiring for the break-glass request, read set and resume."""

    action: DefinitionKey
    request: DefinitionKey
    session: DefinitionKey
    linked: LinkedDeclarations
    bound: BoundAction
    provider: ResumeProvider
    claims: tuple[PermissionClaim, ...]
    read_claims: Mapping[DefinitionKey, PermissionClaim]
    write_claims: Mapping[DefinitionKey, tuple[PermissionClaim, ...]]
    record_claim: PermissionClaim
    scopes: tuple[str, ...]
    action_name: str = "approve"
    pinned_revisions: tuple[LinkedDeclarations, ...] = ()
    pinned_bindings: Mapping[DefinitionKey, BoundAction] = field(
        default_factory=dict[DefinitionKey, BoundAction]
    )

    def __post_init__(self) -> None:
        for key in (self.action, self.request, self.session):
            if type(key) is not DefinitionKey:
                raise TypeError("break-glass keys must be version-explicit.")
        if not isinstance(cast(object, self.bound), BoundAction):
            raise TypeError("bound must be the pinned break-glass action binding.")
        for method in ("find_execution", "read_decision"):
            if not callable(getattr(self.provider, method, None)):
                raise TypeError("the resume provider must expose its stored records.")
        claims = tuple(self.claims)
        if not claims or any(type(claim) is not PermissionClaim for claim in claims):
            raise ValueError("claims must hold at least one PermissionClaim.")
        primaries = tuple(claim for claim in claims if claim.definition == self.action.identity)
        if len(primaries) != 1:
            raise ValueError("the request action needs exactly one primary claim.")
        if any(claim.permission == EXECUTION_READ_PERMISSION for claim in claims):
            raise ValueError("display authority must not be an invoke or read claim.")
        if type(self.record_claim) is not PermissionClaim:
            raise TypeError("record_claim must be a PermissionClaim.")
        if (
            self.record_claim.definition != self.action.identity
            or self.record_claim.permission != EXECUTION_READ_PERMISSION
        ):
            raise ValueError("display authority must name the original action and execution.read.")
        reads = dict(self.read_claims)
        if set(reads) != {self.request, self.session}:
            raise ValueError("read grants must cover exactly the break-glass read set.")
        for key, claim in reads.items():
            if type(key) is not DefinitionKey or type(claim) is not PermissionClaim:
                raise TypeError("read claims must be keyed by pinned definitions.")
            if claim.definition != key.identity or claim.action != "read":
                raise ValueError("a read claim must name its own definition and read action.")
        writes = {key: tuple(items) for key, items in self.write_claims.items()}
        session = self.bound.session
        if session is None or set(writes) != set(session.writes):
            raise ValueError("field-write claims must cover exactly the enlisted write set.")
        for key, claims_for_resource in writes.items():
            resource = self.provider.resources.get(key.identity)
            if (
                type(key) is not DefinitionKey
                or not claims_for_resource
                or len(set(claims_for_resource)) != len(claims_for_resource)
                or any(type(claim) is not PermissionClaim for claim in claims_for_resource)
                or any(claim.definition != key.identity for claim in claims_for_resource)
                or resource is None
                or any(claim.action not in resource.columns for claim in claims_for_resource)
            ):
                raise ValueError("field-write claims must name mapped logical fields.")
        revisions, bindings = pin_catalog(
            self.action,
            self.bound,
            self.linked,
            self.pinned_revisions,
            self.pinned_bindings,
        )
        scopes = tuple(self.scopes)
        if not scopes or len(set(scopes)) != len(scopes):
            raise ValueError("scopes must hold distinct, explicit scope names.")
        if any(not scope.strip() for scope in scopes):
            raise ValueError("scopes must hold distinct, explicit scope names.")
        if (
            not isinstance(cast(object, self.action_name), str)
            or not self.action_name
            or len(self.action_name) > MAX_TEXT_LENGTH
        ):
            raise ValueError("action_name must be one bounded value.")
        object.__setattr__(self, "claims", claims)
        object.__setattr__(self, "read_claims", reads)
        object.__setattr__(self, "pinned_revisions", revisions)
        object.__setattr__(self, "pinned_bindings", bindings)
        object.__setattr__(self, "write_claims", MappingProxyType(writes))
        object.__setattr__(self, "scopes", scopes)


@dataclass(frozen=True, slots=True)
class BreakGlassResumeContract:
    """The request surface plus the live authority source used at resume."""

    surface: BreakGlassSurface
    authority: AuthorityStore

    def __post_init__(self) -> None:
        if not isinstance(cast(object, self.surface), BreakGlassSurface):
            raise TypeError("a break-glass surface is required.")
        if not isinstance(cast(object, self.authority), AuthorityStore):
            raise TypeError("a live host authority store is required.")


_REFUSED = ToolReply(("break-glass refused",), is_error=True)


def _text(value: object, label: str, maximum: int = MAX_TEXT_LENGTH) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > maximum
        or value != value.strip()
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)
    ):
        raise BreakGlassRefused("arguments")
    return value


def _reply(payload: Mapping[str, object]) -> ToolReply:
    try:
        text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    except (TypeError, ValueError, UnicodeEncodeError):
        raise BreakGlassRefused("authority") from None
    return ToolReply((text,))


def _union(*decisions: HostAuthorityDecision) -> Principal:
    identity: str | None = None
    tenant: str | None = None
    permissions: set[str] = set()
    for decision in decisions:
        if identity is None:
            identity = decision.principal.identity
            tenant = decision.principal.tenant
        elif decision.principal.identity != identity or decision.principal.tenant != tenant:
            raise BreakGlassRefused("binding")
        permissions.update(decision.principal.permissions)
    assert identity is not None and tenant is not None
    return Principal(identity=identity, tenant=tenant, permissions=frozenset(permissions))


def _checked_grant(
    definition: DefinitionKey, decision: HostAuthorityDecision, scopes: tuple[str, ...]
) -> ReadGrant:
    grant = decision.read_grant
    if (
        grant.definition != definition
        or grant.tenant != decision.principal.tenant
        or set(grant.scopes) != set(scopes)
        or grant.principal != decision.principal.identity
    ):
        raise BreakGlassRefused("scope")
    return grant


class _RequesterGate:
    """Shared live authorization for the requester tools."""

    def __init__(self, surface: BreakGlassSurface) -> None:
        self._surface = surface
        self._ticket: HostSession | None = None
        self._policy: HostPolicyAuthority | None = None
        self._boundary: PrincipalBoundary | None = None
        self._child = ""
        self._channel = ""

    def bind(
        self, ticket: HostSession, *, child: str, channel: str, policy: HostPolicyAuthority
    ) -> None:
        if self._ticket is not None:
            raise RuntimeError("break-glass toolset is already bound to one session.")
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
        self._ticket = None
        self._child = ""
        self._channel = ""
        self._policy = None
        self._boundary = None

    def _decide(self, target: OperationTarget, grants: SessionGrantSet) -> HostAuthorityDecision:
        if self._ticket is None or self._boundary is None:
            raise BreakGlassRefused("binding")
        decision = self._boundary.decide(
            self._ticket,
            child=self._child,
            channel=self._channel,
            target=target,
            declared={},
            grants=grants,
        )
        return decision.authority

    def invoke_decision(self, grants: SessionGrantSet) -> HostAuthorityDecision:
        surface = self._surface
        return self._decide(
            OperationTarget(
                operation="invoke",
                definition=surface.action,
                claims=surface.claims,
                scopes=surface.scopes,
            ),
            grants,
        )

    def read_decision(
        self, definition: DefinitionKey, claim: PermissionClaim, grants: SessionGrantSet
    ) -> HostAuthorityDecision:
        return self._decide(
            OperationTarget(
                operation="query",
                definition=definition,
                claims=(claim,),
                scopes=self._surface.scopes,
            ),
            grants,
        )

    def record_decision(self, grants: SessionGrantSet) -> HostAuthorityDecision:
        surface = self._surface
        return self._decide(
            OperationTarget(
                operation="record",
                definition=surface.action,
                claims=(surface.record_claim,),
                scopes=surface.scopes,
            ),
            grants,
        )

    def authorize_result(self, principal: Principal, grants: SessionGrantSet) -> None:
        current = self.record_decision(grants).principal
        if current.identity != principal.identity or current.tenant != principal.tenant:
            raise BreakGlassRefused("scope")

    def requester_authority(
        self, grants: SessionGrantSet
    ) -> tuple[Principal, dict[DefinitionKey, ReadGrant]]:
        surface = self._surface
        root = self.invoke_decision(grants)
        request = self.read_decision(surface.request, surface.read_claims[surface.request], grants)
        session = self.read_decision(surface.session, surface.read_claims[surface.session], grants)
        record = self.record_decision(grants)
        principal = _union(root, request, session, record)
        read_grants = {
            surface.request: _checked_grant(surface.request, request, surface.scopes),
            surface.session: _checked_grant(surface.session, session, surface.scopes),
        }
        return principal, read_grants


@final
class HostBreakGlassInvokeToolset(_RequesterGate):
    """One allowlisted break-glass request tool bound to one session and channel."""

    def __init__(self, read: HostReadToolset, surface: BreakGlassSurface) -> None:
        if not isinstance(cast(object, read), HostReadToolset) or not isinstance(
            cast(object, surface), BreakGlassSurface
        ):
            raise TypeError("an authorized read toolset and a break-glass surface are required.")
        super().__init__(surface)
        self._read = read
        self._definitions: tuple[HostToolDefinition, ...] = (
            HostToolDefinition(
                name=INVOKE_TOOL_NAME,
                description=(
                    "Request the allowlisted break-glass access action for the bound "
                    "host session using handles issued by earlier authorized reads; an "
                    "approval-parked result reports the host-owned approval gate."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "request_handle": {"type": "string"},
                        "session_handle": {"type": "string"},
                        "reason": {"type": "string"},
                        "request_key": {"type": "string"},
                    },
                    "required": [
                        "request_handle",
                        "session_handle",
                        "reason",
                        "request_key",
                    ],
                    "additionalProperties": False,
                },
            ),
        )

    def definitions(self) -> tuple[HostToolDefinition, ...]:
        """The exact request tool surface registered with the child channel."""
        return self._definitions

    def dispatch(self, call: HostToolCall, grants: SessionGrantSet) -> ToolReply:
        """Answer one accepted callback without leaking detail on refusal."""
        try:
            return self._dispatch(call, grants)
        except (
            BreakGlassRefused,
            ReadRefused,
            BoundaryRefused,
            PolicyRefused,
            SessionRefused,
            ReadDenied,
            TransactionUnavailable,
            CommitOutcomeUnknown,
            AuthorityStoreError,
            sqlite3.Error,
            ValueError,
            KeyError,
            TypeError,
        ):
            return _REFUSED
        except Exception:
            return _REFUSED

    def _dispatch(self, call: object, grants: object) -> ToolReply:
        if not isinstance(call, HostToolCall) or not isinstance(grants, SessionGrantSet):
            raise BreakGlassRefused("arguments")
        if self._ticket is None or self._policy is None:
            raise BreakGlassRefused("binding")
        if call.tool_name != INVOKE_TOOL_NAME:
            raise BreakGlassRefused("tool")
        if set(call.arguments) != {
            "request_handle",
            "session_handle",
            "reason",
            "request_key",
        }:
            raise BreakGlassRefused("arguments")
        request_handle = _text(call.arguments["request_handle"], "request_handle")
        session_handle = _text(call.arguments["session_handle"], "session_handle")
        reason = _text(call.arguments["reason"], "reason")
        request_key = _text(call.arguments["request_key"], "request_key", MAX_REQUEST_KEY_LENGTH)

        surface = self._surface
        principal, read_grants = self.requester_authority(grants)
        request_ref = self._read.ref_for(request_handle, surface.request, grants)
        session_ref = self._read.ref_for(session_handle, surface.session, grants)

        def authorize_pending(waiting: AwaitingExecution) -> None:
            authorize_approval_wait(
                waiting=waiting,
                action=surface.action,
                requester=principal,
                scopes=surface.scopes,
                reauthorize=lambda: self.requester_authority(grants)[0],
            )

        result = invoke(
            linked=surface.linked,
            action=surface.action,
            bound=surface.bound,
            provider=surface.provider,
            principal=principal,
            grants=read_grants,
            parameters={
                "request": request_ref,
                "session": session_ref,
                "reason": reason,
            },
            request_key=request_key,
            authorize_pending=authorize_pending,
        )
        self.authorize_result(principal, grants)
        if result.attempt.code == "UNKNOWN":
            return _reply({"status": "UNKNOWN", "request_key": request_key})
        execution = result.execution
        if execution is None:
            raise BreakGlassRefused("authority")
        if result.attempt.code == "AWAITING_APPROVAL":
            approval = execution.required_approval
            if approval is None:
                raise BreakGlassRefused("state")
            return _reply(
                {
                    "status": "AWAITING_APPROVAL",
                    "execution_id": execution.execution_id,
                    "request_key": request_key,
                    "deduplicated": execution.deduplicated,
                    "approval": {
                        "role": approval.role,
                        "tenant": approval.tenant,
                        "scope": list(approval.scope),
                        "expires_at": approval.expires_at,
                    },
                }
            )
        if result.attempt.code == "COMMITTED":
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
        raise BreakGlassRefused("authority")


@final
class HostBreakGlassResumeToolset(_RequesterGate):
    """One allowlisted break-glass resume tool bound to one session and channel."""

    def __init__(self, contract: BreakGlassResumeContract) -> None:
        if not isinstance(cast(object, contract), BreakGlassResumeContract):
            raise TypeError("a pinned resume contract is required.")
        super().__init__(contract.surface)
        self._contract = contract
        self._definitions: tuple[HostToolDefinition, ...] = (
            HostToolDefinition(
                name=RESUME_TOOL_NAME,
                description=(
                    "Finish the approved break-glass execution of the bound requester "
                    "session; the host derives the callback from the stored approval "
                    "and rechecks the requester and recorded approver authority."
                ),
                parameters={
                    "type": "object",
                    "properties": {"execution_id": {"type": "string"}},
                    "required": ["execution_id"],
                    "additionalProperties": False,
                },
            ),
        )

    def definitions(self) -> tuple[HostToolDefinition, ...]:
        """The exact resume tool surface registered with the child channel."""
        return self._definitions

    def dispatch(self, call: HostToolCall, grants: SessionGrantSet) -> ToolReply:
        """Answer one accepted callback without leaking detail on refusal."""
        try:
            return self._dispatch(call, grants)
        except (
            BreakGlassRefused,
            ReadRefused,
            BoundaryRefused,
            PolicyRefused,
            SessionRefused,
            ReadDenied,
            TransactionUnavailable,
            CommitOutcomeUnknown,
            AuthorityStoreError,
            sqlite3.Error,
            ValueError,
            KeyError,
            TypeError,
        ):
            return _REFUSED
        except Exception:
            return _REFUSED

    def _dispatch(self, call: object, grants: object) -> ToolReply:
        if not isinstance(call, HostToolCall) or not isinstance(grants, SessionGrantSet):
            raise BreakGlassRefused("arguments")
        if self._ticket is None or self._policy is None:
            raise BreakGlassRefused("binding")
        if call.tool_name != RESUME_TOOL_NAME:
            raise BreakGlassRefused("tool")
        if set(call.arguments) != {"execution_id"}:
            raise BreakGlassRefused("arguments")
        execution_id = _text(call.arguments["execution_id"], "execution_id")
        surface = self._surface
        snapshot = self._stored(execution_id)
        principal, read_grants = self.requester_authority(grants)
        if (
            principal.identity != snapshot.scope.principal
            or principal.tenant != snapshot.scope.tenant
            or snapshot.scope.action != surface.action.identity
        ):
            raise BreakGlassRefused("scope")
        if snapshot.status == "COMMITTED":
            self.authorize_result(principal, grants)
            return self._replayed(snapshot, principal)
        waiting = self._waiting(snapshot.payload, execution_id)
        resume_bound = surface.pinned_bindings.get(waiting.action)
        if resume_bound is None:
            raise BreakGlassRefused("definition")
        approval = waiting.required_approval
        if set(approval.scope) != set(surface.scopes):
            raise BreakGlassRefused("scope")
        decision = self._decision(approval, execution_id)
        if (
            principal.identity != waiting.requester.identity
            or principal.tenant != waiting.requester.tenant
            or principal.tenant != approval.tenant
        ):
            raise BreakGlassRefused("scope")
        if principal.identity != decision.approval.requester.identity:
            raise BreakGlassRefused("scope")
        rec = _Recorded(self._contract.authority, waiting.action, surface.action_name)

        def authorize_commit(writes: tuple[GuardedWrite, ...], creates: tuple[_GC, ...]) -> None:
            if self._boundary is None or self._ticket is None or creates:
                raise PermissionError("resume authority denied.")
            authorize_resume_plan(
                boundary=self._boundary,
                ticket=self._ticket,
                child=self._child,
                channel=self._channel,
                grants=grants,
                claims=surface.write_claims,
                writes=writes,
                scopes=surface.scopes,
                waiting=waiting,
                reauthorize=lambda: self.requester_authority(grants)[0],
            )

        result = resume_execution(
            provider=surface.provider,
            revisions=surface.pinned_revisions,
            bound=resume_bound,
            principal=principal,
            grants=read_grants,
            execution_id=execution_id,
            callback_key=approval.callback_key,
            authority_provider=rec,
            authorize_commit=authorize_commit,
        )
        self.authorize_result(principal, grants)
        code = result.attempt.code
        if code == "COMMITTED" and result.execution is not None:
            execution = result.execution
            return _reply(
                {
                    "status": "COMMITTED",
                    "execution_id": execution.execution_id,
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
        if code == "AWAITING_APPROVAL":
            return _reply({"status": "AWAITING_APPROVAL", "execution_id": execution_id})
        if code in ("REJECTED", "DENIED", "UNKNOWN", "StalePlan"):
            return _reply({"status": code, "execution_id": execution_id})
        raise BreakGlassRefused("authority")

    def _replayed(self, snapshot: ExecutionSnapshot, principal: Principal) -> ToolReply:
        stored = decode_result(snapshot.payload)
        if (
            stored is None
            or stored.execution_id != snapshot.execution_id
            or stored.status != "COMMITTED"
            or stored.action != self._surface.action
            or stored.requester.identity != principal.identity
            or stored.requester.tenant != principal.tenant
        ):
            raise BreakGlassRefused("state")
        return _reply(
            {
                "status": "COMMITTED",
                "execution_id": stored.execution_id,
                "deduplicated": True,
                "committed": [
                    {
                        "resource": change.resource,
                        "key": change.key,
                        "version": change.version,
                    }
                    for change in stored.committed
                ],
                "children": [child.identity for child in stored.children],
            }
        )

    def _stored(self, execution_id: str) -> ExecutionSnapshot:
        try:
            snapshot = self._surface.provider.find_execution(execution_id)
        except (TransactionUnavailable, CommitOutcomeUnknown, sqlite3.Error):
            raise BreakGlassRefused("unavailable") from None
        if snapshot is None or snapshot.status not in ("AWAITING_APPROVAL", "COMMITTED"):
            raise BreakGlassRefused("state")
        return snapshot

    def _waiting(self, payload: str, execution_id: str) -> AwaitingExecution:
        waiting = decode_awaiting(payload)
        if waiting is None or waiting.execution_id != execution_id:
            raise BreakGlassRefused("state")
        if (
            waiting.action.identity != self._surface.action.identity
            or waiting.action not in self._surface.pinned_bindings
        ):
            raise BreakGlassRefused("definition")
        approval = waiting.required_approval
        if (
            not approval.tenant
            or not approval.callback_key
            or approval.intent_fingerprint != waiting.material_intent.fingerprint
            or waiting.requester.tenant != approval.tenant
        ):
            raise BreakGlassRefused("state")
        return waiting

    def _decision(self, approval: RequiredApproval, execution_id: str) -> DecisionRecord:
        try:
            stored = self._surface.provider.read_decision(approval.callback_key)
        except (TransactionUnavailable, CommitOutcomeUnknown, sqlite3.Error):
            raise BreakGlassRefused("unavailable") from None
        if (
            stored is None
            or stored.decision != "APPROVE"
            or stored.execution_id != execution_id
            or stored.approval_id != approval.approval_id
            or stored.intent_fingerprint != approval.intent_fingerprint
        ):
            raise BreakGlassRefused("state")
        return stored


@final
class HostBreakGlassToolset:
    """The read, request and resume surface bound to one requester session."""

    def __init__(
        self,
        read: HostReadToolset,
        invoke_toolset: HostBreakGlassInvokeToolset,
        resume_toolset: HostBreakGlassResumeToolset,
    ) -> None:
        if (
            not isinstance(cast(object, read), HostReadToolset)
            or not isinstance(cast(object, invoke_toolset), HostBreakGlassInvokeToolset)
            or not isinstance(cast(object, resume_toolset), HostBreakGlassResumeToolset)
        ):
            raise TypeError("a read, request and resume toolset are required.")
        names = (
            {definition.name for definition in read.definitions()}
            | {definition.name for definition in invoke_toolset.definitions()}
            | {definition.name for definition in resume_toolset.definitions()}
        )
        if len(names) != sum(
            len(toolset.definitions()) for toolset in (read, invoke_toolset, resume_toolset)
        ):
            raise ValueError("tool names must be distinct across the break-glass surface.")
        self._read = read
        self._invoke = invoke_toolset
        self._resume = resume_toolset
        self._definitions = (
            read.definitions() + invoke_toolset.definitions() + resume_toolset.definitions()
        )

    def definitions(self) -> tuple[HostToolDefinition, ...]:
        """The exact break-glass tool surface registered with the child channel."""
        return self._definitions

    def bind(
        self,
        ticket: HostSession,
        *,
        child: str,
        channel: str,
        policy: HostPolicyAuthority,
    ) -> None:
        """Bind all three toolsets to the same live session and channel."""
        self._read.bind(ticket, child=child, channel=channel, policy=policy)
        self._invoke.bind(ticket, child=child, channel=channel, policy=policy)
        self._resume.bind(ticket, child=child, channel=channel, policy=policy)

    def dispatch(self, call: HostToolCall, grants: SessionGrantSet) -> ToolReply:
        """Route one accepted callback to its allowlisted toolset."""
        if call.tool_name == INVOKE_TOOL_NAME:
            return self._invoke.dispatch(call, grants)
        if call.tool_name == RESUME_TOOL_NAME:
            return self._resume.dispatch(call, grants)
        return self._read.dispatch(call, grants)

    def close(self) -> None:
        """Release every toolset; repeated close is harmless."""
        self._invoke.close()
        self._resume.close()
        self._read.close()


__all__ = [
    "INVOKE_TOOL_NAME",
    "MAX_REQUEST_KEY_LENGTH",
    "MAX_TEXT_LENGTH",
    "RESUME_TOOL_NAME",
    "BreakGlassRefused",
    "BreakGlassRefusalReason",
    "BreakGlassResumeContract",
    "BreakGlassSurface",
    "HostBreakGlassInvokeToolset",
    "HostBreakGlassResumeToolset",
    "HostBreakGlassToolset",
]
