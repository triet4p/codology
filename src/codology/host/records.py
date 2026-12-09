"""Host-side record lookup for independent reconciliation over the session channel.

The trusted parent registers one narrow record tool beside the business tools.
A callback emitted by a real child turn supplies only a request key. The host
selects the original action, the ``execution.read`` claim and the scope from a
pinned contract, rechecks the bound session and live authority, and asks the
engine to reconcile the stored execution. Tenant, requester and scope come only
from the verified session; no identity, permission, grant or storage value
crosses the wire.

Reconciliation is read-only. It never runs a handler, commits a write or infers
a rollback: a key with no trustworthy stored result is reported as ``UNKNOWN``.
Every authority failure is one uniform refusal without backend detail.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, cast, final

from codology.actions.audit import (
    AuditFact,
    AuditRecorder,
    attempt_fact,
    record_attempt_fact,
    record_denied_attempt,
)
from codology.actions.ledger import EXECUTION_READ_PERMISSION, LedgerProvider
from codology.actions.results import ActionResult, reconcile
from codology.host.authority.policy import (
    HostAuthorityDecision,
    HostPolicyAuthority,
    OperationTarget,
    PermissionClaim,
    PolicyRefused,
)
from codology.host.authority.principal import BoundaryRefused, PrincipalBoundary
from codology.host.authority.session import HostSession, SessionGrantSet
from codology.host.rpc import HostToolCall, HostToolDefinition, ToolReply
from codology.model.snapshot import DefinitionKey

RECORD_TOOL_NAME = "host_business_record"

MAX_REQUEST_KEY_LENGTH = 128

RecordRefusalReason = Literal[
    "arguments",
    "binding",
    "definition",
    "grant",
    "scope",
    "authority",
    "tool",
    "unavailable",
]


class RecordRefused(Exception):
    """A uniform refusal; the reason belongs to the protected host audit only."""

    def __init__(self, reason: RecordRefusalReason) -> None:
        super().__init__("business record lookup refused")
        self.reason = reason


@dataclass(frozen=True, slots=True)
class RecordContract:
    """Host-fixed wiring for one independent execution-record lookup."""

    action: DefinitionKey
    provider: LedgerProvider
    claim: PermissionClaim
    scopes: tuple[str, ...]
    audit_recorder: AuditRecorder | None = None

    def __post_init__(self) -> None:
        if type(self.action) is not DefinitionKey:
            raise TypeError("the record action must be a version-explicit DefinitionKey.")
        if type(self.claim) is not PermissionClaim:
            raise TypeError("the record claim must be a PermissionClaim.")
        if self.claim.permission != EXECUTION_READ_PERMISSION:
            raise ValueError("record lookup needs the separate execution.read permission.")
        if self.claim.definition != self.action.identity:
            raise ValueError("the record claim must name the original action identity.")
        if not callable(getattr(self.provider, "lookup", None)):
            raise TypeError("the record contract needs a live ledger provider with lookup.")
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


_REFUSED = ToolReply(("record refused",), is_error=True)


@dataclass(slots=True)
class _RecordLookupState:
    """Per-call recording state shared by the dispatch wrapper and reconcile."""

    reconcile_recorded: bool = False
    policy_revision: str = ""


class _TrackingRecorder:
    """Delegate that notes when reconcile records a fact for this lookup."""

    def __init__(self, inner: AuditRecorder, state: _RecordLookupState) -> None:
        self._inner = inner
        self._state = state

    def record_attempt(self, fact: AuditFact) -> None:
        self._inner.record_attempt(fact)
        self._state.reconcile_recorded = True

    def find_correlation(self, correlation_id: str) -> tuple[AuditFact, ...]:
        return self._inner.find_correlation(correlation_id)


def _request_key(value: object) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > MAX_REQUEST_KEY_LENGTH
        or value != value.strip()
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)
    ):
        raise RecordRefused("arguments")
    return value


def _reply(payload: dict[str, object]) -> ToolReply:
    try:
        text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    except (TypeError, ValueError, UnicodeEncodeError):
        raise RecordRefused("authority") from None
    return ToolReply((text,))


@final
class HostRecordToolset:
    """One allowlisted record tool bound to one operator session and channel."""

    def __init__(self, contract: RecordContract) -> None:
        if not isinstance(cast(object, contract), RecordContract):
            raise TypeError("a pinned record contract is required.")
        self._contract = contract
        self._ticket: HostSession | None = None
        self._policy: HostPolicyAuthority | None = None
        self._boundary: PrincipalBoundary | None = None
        self._child = ""
        self._channel = ""
        self._definitions: tuple[HostToolDefinition, ...] = (
            HostToolDefinition(
                name=RECORD_TOOL_NAME,
                description=(
                    "Reconcile one stored business execution for the bound host "
                    "session using the original request key; the host selects the "
                    "action, requester, tenant and scope, and a missing record is "
                    "reported without running any handler."
                ),
                parameters={
                    "type": "object",
                    "properties": {"request_key": {"type": "string"}},
                    "required": ["request_key"],
                    "additionalProperties": False,
                },
            ),
        )

    def definitions(self) -> tuple[HostToolDefinition, ...]:
        """The exact record tool surface registered with the child channel."""
        return self._definitions

    def bind(
        self,
        ticket: HostSession,
        *,
        child: str,
        channel: str,
        policy: HostPolicyAuthority,
    ) -> None:
        """Bind to one live session and channel before any record lookup."""
        if self._ticket is not None:
            raise RuntimeError("record toolset is already bound to one session.")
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
        """Answer one accepted callback without leaking detail on refusal.

        A refusal raised before reconcile records anything for this lookup
        is recorded as one DENIED attempt under a fresh system correlation.
        """
        state = _RecordLookupState()
        try:
            return self._dispatch(call, grants, state)
        except (
            RecordRefused,
            BoundaryRefused,
            PolicyRefused,
            ValueError,
            KeyError,
            TypeError,
            sqlite3.Error,
        ):
            if not state.reconcile_recorded:
                self._record_refusal(grants, state)
            return _REFUSED
        except Exception:
            return _REFUSED

    def _record_refusal(self, grants: object, state: _RecordLookupState) -> None:
        if not isinstance(grants, SessionGrantSet):
            return
        record_denied_attempt(
            self._contract.audit_recorder,
            actor_ref=grants.subject,
            tenant_id=grants.tenant,
            scopes=self._contract.scopes,
            operation_kind="execution_record",
            definition=self._contract.action,
            policy_revision=state.policy_revision,
        )

    def _dispatch(
        self, call: object, grants: object, state: _RecordLookupState | None = None
    ) -> ToolReply:
        if state is None:
            state = _RecordLookupState()
        if not isinstance(call, HostToolCall) or not isinstance(grants, SessionGrantSet):
            raise RecordRefused("arguments")
        if self._ticket is None or self._policy is None or self._boundary is None:
            raise RecordRefused("binding")
        if call.tool_name != RECORD_TOOL_NAME:
            raise RecordRefused("tool")
        if set(call.arguments) != {"request_key"}:
            raise RecordRefused("arguments")
        request_key = _request_key(call.arguments["request_key"])

        authority = self._authorize(call.arguments, grants)
        state.policy_revision = authority.revision
        self._check_binding(authority, grants)
        recorder = self._contract.audit_recorder
        result = reconcile(
            provider=self._contract.provider,
            principal=authority.principal,
            action=self._contract.action,
            request_key=request_key,
            audit=_TrackingRecorder(recorder, state) if recorder is not None else None,
            audit_scope=self._contract.scopes,
        )
        if result.execution is not None:
            state.reconcile_recorded = True
        elif not state.reconcile_recorded and result.attempt.code in ("DENIED", "UNKNOWN"):
            fact = attempt_fact(
                code=result.attempt.code,
                actor_ref=authority.principal.identity,
                tenant_id=authority.principal.tenant,
                scopes=self._contract.scopes,
                operation_kind="execution_record",
                definition=self._contract.action,
                correlation_id=uuid.uuid4().hex,
                policy_revision=authority.revision,
            )
            if fact is not None:
                record_attempt_fact(recorder, fact)
            state.reconcile_recorded = True
        return self._project(result, authority, request_key)

    def _authorize(
        self, arguments: Mapping[str, object], grants: SessionGrantSet
    ) -> HostAuthorityDecision:
        assert self._ticket is not None and self._boundary is not None
        contract = self._contract
        target = OperationTarget(
            operation="record",
            definition=contract.action,
            claims=(contract.claim,),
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

    def _check_binding(self, authority: HostAuthorityDecision, grants: SessionGrantSet) -> None:
        if (
            authority.principal.identity != grants.subject
            or authority.principal.tenant != grants.tenant
            or EXECUTION_READ_PERMISSION not in authority.principal.permissions
        ):
            raise RecordRefused("scope")

    def _project(
        self, result: ActionResult, authority: HostAuthorityDecision, request_key: str
    ) -> ToolReply:
        code = result.attempt.code
        if code == "UNKNOWN":
            return _reply({"status": "UNKNOWN", "request_key": request_key})
        execution = result.execution
        if execution is None or code not in ("COMMITTED", "AWAITING_APPROVAL", "REJECTED"):
            raise RecordRefused("authority")
        principal = authority.principal
        if execution.requester.identity != principal.identity:
            raise RecordRefused("scope")
        if code != "COMMITTED":
            return _reply(
                {
                    "status": code,
                    "request_key": request_key,
                    "execution_id": execution.execution_id,
                }
            )
        return _reply(
            {
                "status": "COMMITTED",
                "request_key": request_key,
                "execution_id": execution.execution_id,
                "action": execution.action.identity,
                "requester": principal.identity,
                "tenant": principal.tenant,
                "replayed": execution.deduplicated,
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


__all__ = [
    "MAX_REQUEST_KEY_LENGTH",
    "RECORD_TOOL_NAME",
    "HostRecordToolset",
    "RecordContract",
    "RecordRefused",
    "RecordRefusalReason",
]
