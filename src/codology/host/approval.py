"""Host-side break-glass approval callback served over the session channel.

The trusted parent registers two narrow approval tools for a separately
authenticated approver. ``host_approval_pending`` discloses the material intent
of one stored execution only after the bound approver session, the live
``approval`` grant, the declared role, every approval scope, the tenant, the
deadline and the self-approval rule all pass. ``host_approval_decide`` then
records an approve or reject decision through the existing
``ApprovalAuthorityProvider`` boundary; the engine still owns callback key and
intent checks, and a recorded decision never commits business state.

The callback unit and its attempt audit are separate from the business unit.
This module opens no business write, exposes no ref, callback key or backend
detail, and reads the approver policy freshly for every call. Nothing here is
an authentication mechanism, an OS sandbox or a complete conformance result.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal, Protocol, cast, final

from codology.actions.audit import AuditFact, AuditRecorder, new_audit_fact, record_attempt_fact
from codology.actions.decision import (
    ApprovalAuthority,
    DecisionRecord,
    DecisionUnitOfWork,
    ExecutionSnapshot,
    approve,
    authority_verdict,
    reject,
)
from codology.actions.ports import CommitOutcomeUnknown, TransactionUnavailable
from codology.actions.waiting import AwaitingExecution, RequiredApproval, decode_awaiting
from codology.host.authority.policy import (
    APPROVAL_OPERATION,
    HostAuthorityDecision,
    HostPolicyAuthority,
    OperationTarget,
    PermissionClaim,
    PolicyRefused,
)
from codology.host.authority.schema import AuthorityStoreError
from codology.host.authority.session import HostSession, SessionGrantSet, SessionRefused
from codology.host.authority.store import AuthorityStore
from codology.host.rpc import HostToolCall, HostToolDefinition, ToolReply
from codology.model.snapshot import DefinitionKey
from codology.read.query import Principal

PENDING_TOOL_NAME = "host_approval_pending"
DECIDE_TOOL_NAME = "host_approval_decide"

MAX_TEXT_LENGTH = 256
MAX_REASON_LENGTH = 512

DECISIONS = ("approve", "reject")

ApprovalRefusalReason = Literal[
    "arguments",
    "binding",
    "definition",
    "grant",
    "scope",
    "tenant",
    "deadline",
    "revoked",
    "intent",
    "authority",
    "state",
    "tool",
    "unavailable",
]


class ApprovalRefused(Exception):
    """A uniform refusal; the reason belongs to the protected host audit only."""

    def __init__(self, reason: ApprovalRefusalReason) -> None:
        super().__init__("approval callback refused")
        self.reason = reason


class ApprovalStore(Protocol):
    """The durable waiting/decision surface the approval gate reads and records."""

    def find_execution(self, execution_id: str) -> ExecutionSnapshot | None: ...

    def read_decision(self, callback_key: str) -> DecisionRecord | None: ...

    def decision_unit(self) -> DecisionUnitOfWork: ...


@dataclass(frozen=True, slots=True)
class ApprovalContract:
    """Host-fixed wiring for one approval action and its scopes."""

    action: DefinitionKey
    action_name: str
    provider: ApprovalStore
    scopes: tuple[str, ...]
    audit_recorder: AuditRecorder | None = None

    def __post_init__(self) -> None:
        if type(self.action) is not DefinitionKey:
            raise TypeError("the approval action must be a version-explicit DefinitionKey.")
        if (
            not isinstance(cast(object, self.action_name), str)
            or not self.action_name
            or self.action_name != self.action_name.strip()
            or len(self.action_name) > MAX_TEXT_LENGTH
        ):
            raise ValueError("the approval action name must be one bounded value.")
        for method in ("find_execution", "read_decision", "decision_unit"):
            if not callable(getattr(self.provider, method, None)):
                raise TypeError("the approval store must implement its waiting and decision ports.")
        if self.audit_recorder is not None and not isinstance(
            cast(object, self.audit_recorder), AuditRecorder
        ):
            raise TypeError("audit_recorder must implement the audit recorder seam.")
        scopes = tuple(self.scopes)
        if not scopes or len(set(scopes)) != len(scopes):
            raise ValueError("scopes must hold distinct, explicit scope names.")
        if any(not scope.strip() for scope in scopes):
            raise ValueError("scopes must hold distinct, explicit scope names.")
        object.__setattr__(self, "scopes", scopes)


_REFUSED = ToolReply(("approval refused",), is_error=True)


def _text(value: object, label: str, maximum: int = MAX_TEXT_LENGTH) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > maximum
        or value != value.strip()
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)
    ):
        raise ApprovalRefused("arguments")
    return value


def _revoked(tenant: object) -> ApprovalAuthority:
    checked = tenant if isinstance(tenant, str) and tenant else "unavailable"
    return ApprovalAuthority(
        roles=frozenset(),
        permissions=frozenset(),
        tenant=checked,
        scopes=(),
        revoked=True,
        revision=None,
    )


@final
class RecordedApprovalAuthority:
    """Rechecks the live policy of the approver recorded on a stored decision.

    A resume runs after the approver's own session may have closed, so the
    recorded principal is the trusted identity to look up. The authority store
    is read again on every call; a missing, inactive or narrower grant yields a
    revoked result and the engine never treats it as approval authority.
    """

    def __init__(self, authority: object, action: DefinitionKey, action_name: str) -> None:
        if not isinstance(authority, AuthorityStore):
            raise TypeError("a live host authority store is required.")
        if type(action) is not DefinitionKey:
            raise TypeError("the approval action must be a version-explicit DefinitionKey.")
        self._authority = authority
        self._action = action
        self._action_name = _text(action_name, "action_name")

    def authorize(self, principal: Principal, approval: RequiredApproval) -> ApprovalAuthority:
        """Return the recorded approver's current authority, or a revoked result."""
        try:
            live = self._authority.authority_for(principal.identity, principal.tenant)
        except (AuthorityStoreError, sqlite3.Error, ValueError, TypeError):
            return _revoked(principal.tenant)
        if (
            live is None
            or live.account.status != "active"
            or live.tenant.status != "active"
            or live.membership.status != "active"
        ):
            return _revoked(principal.tenant)
        required = tuple(approval.scope)
        if not required:
            return _revoked(principal.tenant)
        granted = {
            (grant.operation, grant.definition, grant.action, grant.scope)
            for grant in live.permissions
        }
        permitted = all(
            (APPROVAL_OPERATION, self._action.identity, self._action_name, scope) in granted
            for scope in required
        )
        scope_set = set(required)
        roles = frozenset(grant.role_code for grant in live.roles if grant.scope in scope_set)
        return ApprovalAuthority(
            roles=roles,
            permissions=frozenset({approval.permission}) if permitted else frozenset(),
            tenant=live.tenant.tenant_id,
            scopes=required,
            revoked=False,
            revision=str(live.membership.incarnation),
        )


def _approval_authority(authority: HostAuthorityDecision) -> ApprovalAuthority:
    return ApprovalAuthority(
        roles=authority.roles,
        permissions=authority.principal.permissions,
        tenant=authority.principal.tenant,
        scopes=authority.scopes,
        revoked=False,
        revision=authority.revision,
    )


@final
class HostApprovalToolset:
    """Pending-intent discovery and callback decisions for one approver session."""

    def __init__(self, contract: ApprovalContract) -> None:
        if not isinstance(cast(object, contract), ApprovalContract):
            raise TypeError("a pinned approval contract is required.")
        self._contract = contract
        self._ticket: HostSession | None = None
        self._policy: HostPolicyAuthority | None = None
        self._child = ""
        self._channel = ""
        self._definitions: tuple[HostToolDefinition, ...] = (
            HostToolDefinition(
                name=PENDING_TOOL_NAME,
                description=(
                    "Read the material intent of one stored break-glass approval "
                    "for the bound approver session; the host checks the live "
                    "approval grant, role, scope, tenant and deadline before "
                    "returning anything."
                ),
                parameters={
                    "type": "object",
                    "properties": {"execution_id": {"type": "string"}},
                    "required": ["execution_id"],
                    "additionalProperties": False,
                },
            ),
            HostToolDefinition(
                name=DECIDE_TOOL_NAME,
                description=(
                    "Record one approve or reject callback for the stored break-glass "
                    "approval of the bound approver session; the host owns the "
                    "callback key and rechecks live authority before the engine "
                    "records the decision."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "execution_id": {"type": "string"},
                        "intent_fingerprint": {"type": "string"},
                        "decision": {"type": "string", "enum": list(DECISIONS)},
                        "reason": {"type": "string"},
                    },
                    "required": [
                        "execution_id",
                        "intent_fingerprint",
                        "decision",
                        "reason",
                    ],
                    "additionalProperties": False,
                },
            ),
        )

    def definitions(self) -> tuple[HostToolDefinition, ...]:
        """The exact approval tool surface registered with the child channel."""
        return self._definitions

    def bind(
        self,
        ticket: HostSession,
        *,
        child: str,
        channel: str,
        policy: HostPolicyAuthority,
    ) -> None:
        """Bind to one live approver session and channel before any callback."""
        if self._ticket is not None:
            raise RuntimeError("approval toolset is already bound to one session.")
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

    def close(self) -> None:
        """Forget the binding; repeated close is harmless."""
        self._ticket = None
        self._child = ""
        self._channel = ""
        self._policy = None

    def dispatch(self, call: HostToolCall, grants: SessionGrantSet) -> ToolReply:
        """Answer one accepted callback without leaking detail on refusal."""
        try:
            return self._dispatch(call, grants)
        except (
            ApprovalRefused,
            PolicyRefused,
            SessionRefused,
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
            raise ApprovalRefused("arguments")
        if self._ticket is None or self._policy is None:
            raise ApprovalRefused("binding")
        if call.tool_name == PENDING_TOOL_NAME:
            return self._pending(call.arguments, grants)
        if call.tool_name == DECIDE_TOOL_NAME:
            return self._decide(call.arguments, grants)
        raise ApprovalRefused("tool")

    def _authorize(
        self, approval: RequiredApproval, grants: SessionGrantSet
    ) -> tuple[Principal, ApprovalAuthority]:
        assert self._ticket is not None and self._policy is not None
        contract = self._contract
        claim = PermissionClaim(contract.action.identity, contract.action_name, approval.permission)
        target = OperationTarget(
            operation=APPROVAL_OPERATION,
            definition=contract.action,
            claims=(claim,),
            scopes=contract.scopes,
        )
        decision = self._policy.authorize(
            self._ticket, child=self._child, channel=self._channel, target=target
        )
        if (
            decision.principal.identity != grants.subject
            or decision.principal.tenant != grants.tenant
        ):
            raise ApprovalRefused("binding")
        authority = _approval_authority(decision)
        verdict = authority_verdict(authority, decision.principal, approval, now=datetime.now(UTC))
        if verdict.detail is not None:
            raise ApprovalRefused("grant")
        if verdict.revoked:
            raise ApprovalRefused("revoked")
        if verdict.expired:
            raise ApprovalRefused("deadline")
        if decision.principal.tenant != approval.tenant:
            raise ApprovalRefused("tenant")
        return decision.principal, authority

    def _stored(self, execution_id: str) -> tuple[ExecutionSnapshot, AwaitingExecution]:
        try:
            snapshot = self._contract.provider.find_execution(execution_id)
        except (TransactionUnavailable, CommitOutcomeUnknown, sqlite3.Error):
            raise ApprovalRefused("unavailable") from None
        if snapshot is None:
            raise ApprovalRefused("state")
        if snapshot.status != "AWAITING_APPROVAL":
            raise ApprovalRefused("state")
        waiting = decode_awaiting(snapshot.payload)
        if waiting is None or waiting.execution_id != execution_id:
            raise ApprovalRefused("state")
        contract = self._contract
        if waiting.action != contract.action or snapshot.action_version != contract.action.version:
            raise ApprovalRefused("definition")
        approval = waiting.required_approval
        if set(approval.scope) != set(contract.scopes):
            raise ApprovalRefused("scope")
        if (
            snapshot.scope.tenant != approval.tenant
            or snapshot.scope.principal != approval.requester.identity
            or snapshot.scope.action != contract.action.identity
        ):
            raise ApprovalRefused("scope")
        return snapshot, waiting

    def _pending(self, arguments: Mapping[str, object], grants: SessionGrantSet) -> ToolReply:
        if set(arguments) != {"execution_id"}:
            raise ApprovalRefused("arguments")
        execution_id = _text(arguments["execution_id"], "execution_id")
        snapshot, waiting = self._stored(execution_id)
        approval = waiting.required_approval
        principal, _ = self._authorize(approval, grants)
        if principal.identity == approval.requester.identity and not approval.self_approval:
            raise ApprovalRefused("authority")
        material = waiting.material_intent
        return _reply(
            {
                "status": "AWAITING_APPROVAL",
                "execution_id": snapshot.execution_id,
                "request_key": snapshot.request_key,
                "action": {"identity": waiting.action.identity, "version": waiting.action.version},
                "requester": approval.requester.identity,
                "tenant": approval.tenant,
                "role": approval.role,
                "scope": list(approval.scope),
                "expires_at": approval.expires_at,
                "self_approval": approval.self_approval,
                "intent_fingerprint": approval.intent_fingerprint,
                "material": {
                    "objects": [item.document() for item in material.object_versions],
                    "comparisons": [item.document() for item in material.comparisons],
                    "manifest_digest": material.manifest_digest,
                },
            }
        )

    def _decide_inner(self, arguments: Mapping[str, object], grants: SessionGrantSet) -> ToolReply:
        if set(arguments) != {"execution_id", "intent_fingerprint", "decision", "reason"}:
            raise ApprovalRefused("arguments")
        execution_id = _text(arguments["execution_id"], "execution_id")
        fingerprint = _text(arguments["intent_fingerprint"], "intent_fingerprint")
        decision = _text(arguments["decision"], "decision")
        if decision not in DECISIONS:
            raise ApprovalRefused("arguments")
        reason = _text(arguments["reason"], "reason", MAX_REASON_LENGTH)
        snapshot, waiting = self._stored(execution_id)
        approval = waiting.required_approval
        if fingerprint != approval.intent_fingerprint:
            raise ApprovalRefused("intent")
        principal, _ = self._authorize(approval, grants)
        assert self._ticket is not None and self._policy is not None
        provider = self._policy.approval_provider(
            self._ticket,
            child=self._child,
            channel=self._channel,
            definition=self._contract.action,
            action=self._contract.action_name,
        )
        result = (approve if decision == "approve" else reject)(
            provider=self._contract.provider,
            authority_provider=provider,
            principal=principal,
            execution_id=execution_id,
            callback_key=approval.callback_key,
            expected_intent_fingerprint=approval.intent_fingerprint,
            reason=reason,
            audit=self._contract.audit_recorder,
            audit_definition=self._contract.action,
        )
        if result.decision is None or result.decision.principal.identity != principal.identity:
            raise ApprovalRefused("authority")
        if result.attempt.code == "AWAITING_APPROVAL":
            status = "AWAITING_APPROVAL"
        elif result.attempt.code == "REJECTED":
            status = "REJECTED"
        else:
            raise ApprovalRefused("authority")
        execution = result.execution
        return _reply(
            {
                "status": status,
                "execution_id": snapshot.execution_id,
                "request_key": snapshot.request_key,
                "decision": "APPROVE" if decision == "approve" else "REJECT",
                "deduplicated": bool(execution is not None and execution.deduplicated),
                "role": approval.role,
                "scope": list(approval.scope),
            }
        )

    def _decide(self, arguments: Mapping[str, object], grants: SessionGrantSet) -> ToolReply:
        """Record one Tier-2 fact when this gate refuses before the core records."""
        try:
            return self._decide_inner(arguments, grants)
        except ApprovalRefused:
            recorder = self._contract.audit_recorder
            execution_id = arguments.get("execution_id")
            if (
                recorder is not None
                and isinstance(execution_id, str)
                and execution_id
                and not any(
                    item.decision_class == "DENIED" and item.outcome_class == "DENIED"
                    for item in _existing_denials(recorder, execution_id)
                )
            ):
                record_attempt_fact(
                    recorder,
                    new_audit_fact(
                        actor_ref=grants.subject,
                        tenant_id=grants.tenant,
                        scopes=self._contract.scopes,
                        operation_kind="approval_decision",
                        definition=self._contract.action,
                        decision_class="DENIED",
                        outcome_class="DENIED",
                        correlation_id=execution_id,
                    ),
                )
            raise


def _reply(payload: Mapping[str, object]) -> ToolReply:
    try:
        text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    except (TypeError, ValueError, UnicodeEncodeError):
        raise ApprovalRefused("authority") from None
    return ToolReply((text,))


def _existing_denials(recorder: AuditRecorder, execution_id: str) -> tuple[AuditFact, ...]:
    """Facts already recorded for this execution; unreadable sink means none."""
    try:
        return recorder.find_correlation(execution_id)
    except Exception:
        return ()


__all__ = [
    "DECIDE_TOOL_NAME",
    "DECISIONS",
    "MAX_REASON_LENGTH",
    "MAX_TEXT_LENGTH",
    "PENDING_TOOL_NAME",
    "ApprovalContract",
    "ApprovalRefused",
    "ApprovalRefusalReason",
    "ApprovalStore",
    "HostApprovalToolset",
    "RecordedApprovalAuthority",
]
