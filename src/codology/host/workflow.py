"""Host-owned pending approval and pinned resume tools for an exact Action."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import cast, final

from codology.actions.audit import AuditRecorder
from codology.actions.binding import BoundAction
from codology.actions.decision import ExecutionSnapshot
from codology.actions.ports import (
    CommitOutcomeUnknown,
    GuardedCreate,
    GuardedWrite,
    TransactionUnavailable,
)
from codology.actions.resume import ResumeProvider
from codology.actions.resume import resume as resume_execution
from codology.actions.waiting import AwaitingExecution, decode_awaiting
from codology.host.approval import RecordedApprovalAuthority
from codology.host.authority.policy import HostPolicyAuthority
from codology.host.authority.schema import AuthorityStoreError
from codology.host.authority.session import HostSession, SessionGrantSet
from codology.host.authority.store import AuthorityStore
from codology.host.invoke import HostBusinessToolset, HostInvokeToolset, InvokeRefused
from codology.host.pending_closure import PendingClosureGate
from codology.host.pin_gate import pin_catalog
from codology.host.rpc import HostToolCall, HostToolDefinition, ToolReply
from codology.model.linking import LinkedDeclarations
from codology.model.snapshot import DefinitionKey

RESUME_TOOL_NAME = "host_business_resume"
_REFUSED = ToolReply(("resume refused",), is_error=True)


def _reply(payload: Mapping[str, object]) -> ToolReply:
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return ToolReply((text,))


def _text(value: object, maximum: int = 256) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > maximum
        or value != value.strip()
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)
    ):
        raise InvokeRefused("arguments")
    return value


@dataclass(frozen=True, slots=True)
class ResumeContract:
    """Host-fixed exact Action revisions and storage used to resume a wait."""

    invoke: HostInvokeToolset
    provider: ResumeProvider
    authority: AuthorityStore
    approval_action: str
    revisions: tuple[LinkedDeclarations, ...] = ()
    bindings: Mapping[DefinitionKey, BoundAction] | None = None
    closure_gate: PendingClosureGate | None = None
    audit_recorder: AuditRecorder | None = None

    def __post_init__(self) -> None:
        approval_action = _text(self.approval_action)
        action = self.invoke.contract
        if self.audit_recorder is not None and not isinstance(
            cast(object, self.audit_recorder), AuditRecorder
        ):
            raise TypeError("audit_recorder must implement the audit recorder seam.")
        revisions = tuple(self.revisions) or (action.linked,)
        bindings = (
            dict(self.bindings) if self.bindings is not None else {action.action: action.bound}
        )
        pin_catalog(action.action, action.bound, action.linked, revisions, bindings)
        object.__setattr__(self, "approval_action", approval_action)
        object.__setattr__(self, "revisions", revisions)
        object.__setattr__(self, "bindings", MappingProxyType(bindings))
        object.__setattr__(self, "audit_recorder", self.audit_recorder or action.audit_recorder)


@final
class HostResumeToolset:
    """Resume one exact waiting Action under the bound requester's live grants."""

    def __init__(self, contract: ResumeContract) -> None:
        self._contract = contract
        self._definition = HostToolDefinition(
            name=RESUME_TOOL_NAME,
            description=(
                "Resume the exact pinned Action execution after its stored approval; "
                "the host derives the callback and never accepts grants or pin data."
            ),
            parameters={
                "type": "object",
                "properties": {"execution_id": {"type": "string"}},
                "required": ["execution_id"],
                "additionalProperties": False,
            },
        )

    @property
    def contract(self) -> ResumeContract:
        """The immutable host-fixed Action pin and storage contract."""
        return self._contract

    def definitions(self) -> tuple[HostToolDefinition, ...]:
        return (self._definition,)

    def dispatch(self, call: HostToolCall, grants: SessionGrantSet) -> ToolReply:
        try:
            return self._dispatch(call, grants)
        except (
            InvokeRefused,
            AuthorityStoreError,
            CommitOutcomeUnknown,
            TransactionUnavailable,
            sqlite3.Error,
            ValueError,
            KeyError,
            TypeError,
        ):
            return _REFUSED
        except Exception:
            return _REFUSED

    def _dispatch(self, call: object, grants: object) -> ToolReply:
        if (
            not isinstance(call, HostToolCall)
            or not isinstance(grants, SessionGrantSet)
            or call.tool_name != RESUME_TOOL_NAME
            or set(call.arguments) != {"execution_id"}
        ):
            raise InvokeRefused("arguments")
        execution_id = _text(call.arguments["execution_id"])
        invoke = self._contract.invoke
        if invoke.contract.seal_pending is not None and self._contract.closure_gate is None:
            raise InvokeRefused("definition")
        principal, read_grants = invoke.requester_context(grants)
        invoke.authorize_display(grants, principal)
        snapshot = self._stored(execution_id)
        action = invoke.contract
        if (
            snapshot.scope.principal != principal.identity
            or snapshot.scope.tenant != principal.tenant
            or snapshot.scope.action != action.action.identity
        ):
            raise InvokeRefused("scope")
        if snapshot.status == "COMMITTED":
            return _reply({"status": "COMMITTED", "execution_id": execution_id})
        waiting = self._waiting(snapshot, execution_id)
        if (
            waiting.requester.identity != principal.identity
            or waiting.requester.tenant != principal.tenant
        ):
            raise InvokeRefused("scope")
        bindings = cast(Mapping[DefinitionKey, BoundAction], self._contract.bindings)
        if self._contract.closure_gate is not None:
            self._contract.closure_gate.verify(
                waiting.closure,
                execution_id=execution_id,
                linked=self._linked(waiting),
                bound=bindings[waiting.action],
                provider=self._contract.provider,
            )
        self._decision(waiting, execution_id)
        recorded = RecordedApprovalAuthority(
            self._contract.authority, waiting.action, self._contract.approval_action
        )

        def authorize_commit(
            writes: tuple[GuardedWrite, ...], creates: tuple[GuardedCreate, ...]
        ) -> None:
            invoke.authorize_resume_plan(grants, waiting, writes, creates)

        bindings = cast(Mapping[DefinitionKey, BoundAction], self._contract.bindings)
        result = resume_execution(
            provider=self._contract.provider,
            revisions=self._contract.revisions,
            bound=bindings[waiting.action],
            principal=principal,
            grants=read_grants,
            execution_id=execution_id,
            callback_key=waiting.required_approval.callback_key,
            authority_provider=recorded,
            authorize_commit=authorize_commit,
            audit=self._contract.audit_recorder,
        )
        invoke.authorize_display(grants, principal)
        code = result.attempt.code
        if code == "COMMITTED":
            return _reply({"status": code, "execution_id": execution_id})
        if code in ("AWAITING_APPROVAL", "REJECTED", "DENIED", "UNKNOWN", "StalePlan"):
            return _reply({"status": code, "execution_id": execution_id})
        raise InvokeRefused("authority")

    def _stored(self, execution_id: str) -> ExecutionSnapshot:
        snapshot = self._contract.provider.find_execution(execution_id)
        if snapshot is None or snapshot.status not in ("AWAITING_APPROVAL", "COMMITTED"):
            raise InvokeRefused("scope")
        return snapshot

    def _waiting(self, snapshot: ExecutionSnapshot, execution_id: str) -> AwaitingExecution:
        waiting = decode_awaiting(snapshot.payload)
        bindings = cast(Mapping[DefinitionKey, BoundAction], self._contract.bindings)
        action = self._contract.invoke.contract.action
        if (
            waiting is None
            or waiting.execution_id != execution_id
            or waiting.action.identity != action.identity
            or waiting.action not in bindings
            or waiting.action.version != snapshot.action_version
        ):
            raise InvokeRefused("definition")
        approval = waiting.required_approval
        if (
            approval.tenant != waiting.requester.tenant
            or not approval.callback_key
            or approval.intent_fingerprint != waiting.material_intent.fingerprint
            or set(approval.scope) != set(self._contract.invoke.contract.scopes)
        ):
            raise InvokeRefused("scope")
        return waiting

    def _linked(self, waiting: AwaitingExecution) -> LinkedDeclarations:
        for graph in self._contract.revisions:
            loaded = graph.definitions.get(waiting.action.identity)
            if loaded is not None and loaded.definition.version == waiting.action.version:
                return graph
        raise InvokeRefused("definition")

    def _decision(self, waiting: AwaitingExecution, execution_id: str) -> None:
        approval = waiting.required_approval
        stored = self._contract.provider.read_decision(approval.callback_key)
        if (
            stored is None
            or stored.decision != "APPROVE"
            or stored.execution_id != execution_id
            or stored.approval_id != approval.approval_id
            or stored.intent_fingerprint != approval.intent_fingerprint
        ):
            raise InvokeRefused("authority")


@final
class HostActionWorkflowToolset:
    """Compose one requester's reads, invoke and exact pinned resume."""

    def __init__(
        self,
        business: HostBusinessToolset,
        resume: HostResumeToolset,
    ) -> None:
        if resume.contract.invoke is not business.invoke_toolset:
            raise ValueError("resume and invoke must share one host Action contract.")
        names = [definition.name for definition in business.definitions()]
        names.extend(definition.name for definition in resume.definitions())
        if len(names) != len(set(names)):
            raise ValueError("tool names must be distinct across the Action workflow.")
        self._business = business
        self._resume = resume
        self._definitions = business.definitions() + resume.definitions()

    def definitions(self) -> tuple[HostToolDefinition, ...]:
        return self._definitions

    def bind(
        self,
        ticket: HostSession,
        *,
        child: str,
        channel: str,
        policy: HostPolicyAuthority,
    ) -> None:
        self._business.bind(ticket, child=child, channel=channel, policy=policy)

    def dispatch(self, call: HostToolCall, grants: SessionGrantSet) -> ToolReply:
        business_names = {item.name for item in self._business.definitions()}
        if call.tool_name in business_names:
            return self._business.dispatch(call, grants)
        return self._resume.dispatch(call, grants)

    def close(self) -> None:
        self._business.close()


__all__ = ["HostActionWorkflowToolset", "HostResumeToolset", "RESUME_TOOL_NAME", "ResumeContract"]
