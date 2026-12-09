"""Host-side audit export for one pinned definition over a bound session.

The trusted parent registers one narrow audit-export tool beside the separate
audit-read tool. A caller may choose at most one system correlation id and/or
one bounded occurred-at window; the host selects the tenant from the verified
session and the exact definition and scopes from its pinned contract, and
caps both the window span and the number of exported facts. Admission is a
distinct audit-export grant: operation ``audit``, action ``export``, the
investigated definition and each contract scope must all be present in the
live grant snapshot for the session subject. An audit-read grant, a business
permission, an ``execution.read`` grant, a held correlation or a read
continuation cursor never substitutes for it, and no cursor argument is
accepted here at all.

Export is a single atomic disclosure. After admission the host records a
mandatory export-started fact under a fresh system export id before any fact
is collected or released; it then rechecks live authority before every
internal scan page, collects the whole bounded set, rechecks authority again
immediately before disclosure, and records a mandatory completed fact before
the reply is released. Any refusal -- denied or revoked authority, an
unavailable recorder or reader, a corrupt candidate row, or a set larger
than the host cap -- releases no facts at all, so no partial export exists;
a started export that aborts records a failed final fact instead. The
allowlisted fact fields are exactly those of the audit-read surface.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal, cast, final

from codology.actions.audit import (
    AuditFact,
    AuditFactReader,
    AuditRecorder,
    AuditSinkUnavailable,
    DecisionClass,
    OutcomeClass,
    new_audit_fact,
    record_attempt_fact,
    record_denied_attempt,
    record_mandatory_attempt,
)
from codology.host.audit_read import MAX_CORRELATION_LENGTH, admission_digest, project_audit_fact
from codology.host.authority.policy import (
    AUDIT_OPERATION,
    HostGrantSnapshot,
    HostPolicyAuthority,
    PolicyRefused,
)
from codology.host.authority.session import HostSession, SessionGrantSet
from codology.host.rpc import HostToolCall, HostToolDefinition, ToolReply
from codology.model.snapshot import DefinitionKey

AUDIT_EXPORT_TOOL_NAME = "host_business_audit_export"
AUDIT_EXPORT_ACTION = "export"
MAX_TIME_TEXT_LENGTH = 64
DEFAULT_MAX_EXPORT_FACTS = 500
HARD_MAX_EXPORT_FACTS = 10_000
DEFAULT_MAX_WINDOW_SECONDS = 2_592_000

_EXPORT_PAGE_SIZE = 100

AuditExportRefusalReason = Literal[
    "arguments",
    "binding",
    "tool",
    "denied",
    "unavailable",
    "corrupt",
    "bounded",
]


class AuditExportRefused(Exception):
    """A uniform refusal; the reason belongs to the protected host audit only."""

    def __init__(self, reason: AuditExportRefusalReason) -> None:
        super().__init__("business audit export refused")
        self.reason = reason


@dataclass(frozen=True, slots=True)
class AuditExportContract:
    """Host-fixed wiring for one independent audit-export lookup surface.

    The recorder is mandatory: the export-started and export-completed facts
    are Tier-1 traces, so an export surface without a live recorder cannot
    be wired at all.
    """

    definition: DefinitionKey
    scopes: tuple[str, ...]
    reader: AuditFactReader
    audit_recorder: AuditRecorder
    max_facts: int = DEFAULT_MAX_EXPORT_FACTS
    max_window_seconds: int = DEFAULT_MAX_WINDOW_SECONDS

    def __post_init__(self) -> None:
        if type(self.definition) is not DefinitionKey:
            raise TypeError("the audit-export definition must be a version-explicit DefinitionKey.")
        if not isinstance(cast(object, self.reader), AuditFactReader):
            raise TypeError("the audit-export contract needs a live audit fact reader.")
        if not isinstance(cast(object, self.audit_recorder), AuditRecorder):
            raise TypeError("the audit-export contract needs a mandatory audit recorder.")
        scopes = tuple(self.scopes)
        if not scopes or len(set(scopes)) != len(scopes):
            raise ValueError("scopes must hold distinct, explicit scope names.")
        for scope in scopes:
            if (
                not scope.strip()
                or len(scope) > 256
                or any(ord(character) < 0x20 or ord(character) == 0x7F for character in scope)
            ):
                raise ValueError("scopes must hold distinct, explicit scope names.")
        if type(self.max_facts) is not int or not 1 <= self.max_facts <= HARD_MAX_EXPORT_FACTS:
            raise ValueError("max_facts must be a bounded positive integer.")
        if type(self.max_window_seconds) is not int or self.max_window_seconds < 1:
            raise ValueError("max_window_seconds must be a positive integer.")
        object.__setattr__(self, "scopes", tuple(sorted(scopes)))


_REFUSED = ToolReply(("audit export refused",), is_error=True)


@dataclass(slots=True)
class _AuditExportState:
    """Per-call recording state shared by the dispatch wrapper and admission."""

    policy_revision: str = ""
    actor_ref: str = ""
    tenant_id: str = ""
    export_correlation: str = ""
    started_event_id: str = ""
    started: bool = False


@dataclass(frozen=True, slots=True)
class _Selector:
    correlation_id: str | None
    occurred_from: datetime | None
    occurred_to: datetime | None


def _document(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _correlation(value: object) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > MAX_CORRELATION_LENGTH
        or value != value.strip()
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)
    ):
        raise AuditExportRefused("arguments")
    return value


def _parse_time(value: object) -> datetime:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > MAX_TIME_TEXT_LENGTH
        or value != value.strip()
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)
    ):
        raise AuditExportRefused("arguments")
    return _time_value(value)


def _time_value(text: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00") if text.endswith("Z") else text)
    except ValueError:
        raise AuditExportRefused("arguments") from None
    if parsed.tzinfo is None:
        raise AuditExportRefused("arguments")
    return parsed.astimezone(UTC)


def _fact_time(text: str) -> datetime | None:
    try:
        return _time_value(text)
    except AuditExportRefused:
        return None


def _selector(arguments: Mapping[str, object], contract: AuditExportContract) -> _Selector:
    correlation_id = (
        _correlation(arguments["correlation_id"]) if "correlation_id" in arguments else None
    )
    has_from = "occurred_from" in arguments
    has_to = "occurred_to" in arguments
    if has_from != has_to:
        raise AuditExportRefused("arguments")
    occurred_from: datetime | None = None
    occurred_to: datetime | None = None
    if has_from and has_to:
        occurred_from = _parse_time(arguments["occurred_from"])
        occurred_to = _parse_time(arguments["occurred_to"])
        if occurred_to < occurred_from:
            raise AuditExportRefused("arguments")
        if (occurred_to - occurred_from).total_seconds() > contract.max_window_seconds:
            raise AuditExportRefused("bounded")
    if correlation_id is None and occurred_from is None:
        raise AuditExportRefused("arguments")
    return _Selector(
        correlation_id=correlation_id,
        occurred_from=occurred_from,
        occurred_to=occurred_to,
    )


@final
class HostAuditExportToolset:
    """One allowlisted audit-export tool bound to one operator session and channel."""

    def __init__(self, contract: AuditExportContract) -> None:
        if not isinstance(cast(object, contract), AuditExportContract):
            raise TypeError("a pinned audit-export contract is required.")
        self._contract = contract
        self._ticket: HostSession | None = None
        self._child = ""
        self._channel = ""
        self._policy: HostPolicyAuthority | None = None
        self._definitions: tuple[HostToolDefinition, ...] = (
            HostToolDefinition(
                name=AUDIT_EXPORT_TOOL_NAME,
                description=(
                    "Export the allowlisted business audit facts for the pinned "
                    "definition within the bound session's live audit-export "
                    "grant. The host selects tenant, definition and scopes and "
                    "caps the time window and fact count; the caller may choose "
                    "at most one correlation id and/or one bounded occurred-at "
                    "window. The whole bounded set is released at once or not "
                    "at all, and a read cursor never authorizes an export."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "correlation_id": {"type": "string"},
                        "occurred_from": {"type": "string"},
                        "occurred_to": {"type": "string"},
                    },
                    "required": [],
                    "additionalProperties": False,
                },
            ),
        )

    def definitions(self) -> tuple[HostToolDefinition, ...]:
        """The exact audit-export tool surface registered with the child channel."""
        return self._definitions

    def bind(
        self,
        ticket: HostSession,
        *,
        child: str,
        channel: str,
        policy: HostPolicyAuthority,
    ) -> None:
        """Bind to one live session and channel before any audit export."""
        if self._ticket is not None:
            raise RuntimeError("audit-export toolset is already bound to one session.")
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
        """Answer one accepted callback without leaking detail on refusal.

        A refusal before an export has started records one best-effort denied
        attempt fact under a fresh system correlation when the caller supplied
        a trustworthy session grant set; a refusal after the mandatory started
        fact records a failed final fact for that export instead. The refusal
        itself never changes and never carries facts.
        """
        state = _AuditExportState()
        try:
            return self._dispatch(call, grants, state)
        except (
            AuditExportRefused,
            PolicyRefused,
            AuditSinkUnavailable,
            ValueError,
            KeyError,
            TypeError,
            sqlite3.Error,
        ):
            if not state.started:
                self._record_refusal(grants, state)
            return _REFUSED
        except Exception:
            return _REFUSED

    def _record_refusal(self, grants: object, state: _AuditExportState) -> None:
        if not isinstance(grants, SessionGrantSet):
            return
        record_denied_attempt(
            self._contract.audit_recorder,
            actor_ref=grants.subject,
            tenant_id=grants.tenant,
            scopes=self._contract.scopes,
            operation_kind="audit_export",
            definition=self._contract.definition,
            policy_revision=state.policy_revision,
        )

    def _trace_fact(
        self,
        state: _AuditExportState,
        *,
        decision_class: DecisionClass,
        outcome_class: OutcomeClass,
    ) -> AuditFact:
        return new_audit_fact(
            actor_ref=state.actor_ref,
            tenant_id=state.tenant_id,
            scopes=self._contract.scopes,
            operation_kind="audit_export",
            definition=self._contract.definition,
            decision_class=decision_class,
            outcome_class=outcome_class,
            correlation_id=state.export_correlation,
            policy_revision=state.policy_revision,
        )

    def _record_final_failure(self, state: _AuditExportState, reason: str) -> None:
        if not state.actor_ref or not state.tenant_id or not state.export_correlation:
            return
        decision: DecisionClass = "DENIED" if reason in ("denied", "binding") else "UNAVAILABLE"
        try:
            record_attempt_fact(
                self._contract.audit_recorder,
                self._trace_fact(state, decision_class=decision, outcome_class="FAILED"),
            )
        except Exception:
            return

    def _dispatch(
        self, call: object, grants: object, state: _AuditExportState | None = None
    ) -> ToolReply:
        if state is None:
            state = _AuditExportState()
        if not isinstance(call, HostToolCall) or not isinstance(grants, SessionGrantSet):
            raise AuditExportRefused("arguments")
        if self._ticket is None or self._policy is None:
            raise AuditExportRefused("binding")
        if call.tool_name != AUDIT_EXPORT_TOOL_NAME:
            raise AuditExportRefused("tool")
        arguments: Mapping[str, object] = call.arguments
        if set(arguments) - {"correlation_id", "occurred_from", "occurred_to"}:
            raise AuditExportRefused("arguments")
        selector = _selector(arguments, self._contract)

        _snapshot, digest = self._admit(grants, state)
        state.export_correlation = uuid.uuid4().hex
        started_fact = self._trace_fact(state, decision_class="ALLOW", outcome_class="STARTED")
        try:
            record_mandatory_attempt(self._contract.audit_recorder, started_fact)
        except Exception:
            raise AuditExportRefused("unavailable") from None
        state.started = True
        state.started_event_id = started_fact.event_id

        try:
            facts = self._collect(grants, state, selector, digest)
            self._admit(grants, state, expected_digest=digest)
            try:
                text = _document(
                    {
                        "status": "OK",
                        "export_id": state.export_correlation,
                        "facts": [project_audit_fact(fact) for fact in facts],
                    }
                )
            except (TypeError, ValueError, UnicodeEncodeError):
                raise AuditExportRefused("unavailable") from None
            completed_fact = self._trace_fact(
                state, decision_class="ALLOW", outcome_class="COMPLETED"
            )
            try:
                record_mandatory_attempt(self._contract.audit_recorder, completed_fact)
            except Exception:
                raise AuditExportRefused("unavailable") from None
        except AuditExportRefused as exc:
            self._record_final_failure(state, exc.reason)
            raise
        except Exception:
            self._record_final_failure(state, "unavailable")
            raise AuditExportRefused("unavailable") from None
        return ToolReply((text,))

    def _collect(
        self,
        grants: SessionGrantSet,
        state: _AuditExportState,
        selector: _Selector,
        digest: str,
    ) -> tuple[AuditFact, ...]:
        contract = self._contract
        collected: list[AuditFact] = []
        after = 0
        page_limit = min(_EXPORT_PAGE_SIZE, contract.max_facts + 1)
        while True:
            snapshot, _digest = self._admit(grants, state, expected_digest=digest)
            try:
                page = contract.reader.read_facts(
                    tenant_id=snapshot.tenant,
                    definition_identity=contract.definition.identity,
                    definition_version=contract.definition.version,
                    scopes=contract.scopes,
                    correlation_id=selector.correlation_id,
                    after_rowid=after,
                    limit=page_limit,
                )
            except AuditSinkUnavailable:
                raise AuditExportRefused("unavailable") from None
            except Exception:
                raise AuditExportRefused("unavailable") from None
            if page.corrupt:
                raise AuditExportRefused("corrupt")
            for fact in page.facts:
                if fact.event_id == state.started_event_id:
                    continue
                if (
                    fact.tenant_id != snapshot.tenant
                    or fact.definition_identity != contract.definition.identity
                    or fact.definition_version != contract.definition.version
                    or not fact.scopes
                    or not frozenset(fact.scopes) <= frozenset(contract.scopes)
                    or (
                        selector.correlation_id is not None
                        and fact.correlation_id != selector.correlation_id
                    )
                ):
                    continue
                if selector.occurred_from is not None and selector.occurred_to is not None:
                    occurred = _fact_time(fact.occurred_at)
                    if occurred is None:
                        raise AuditExportRefused("corrupt")
                    if not selector.occurred_from <= occurred <= selector.occurred_to:
                        continue
                collected.append(fact)
                if len(collected) > contract.max_facts:
                    raise AuditExportRefused("bounded")
            if page.next_after is None:
                break
            if page.next_after <= after:
                raise AuditExportRefused("unavailable")
            after = page.next_after
        return tuple(collected)

    def _admit(
        self,
        grants: SessionGrantSet,
        state: _AuditExportState,
        expected_digest: str | None = None,
    ) -> tuple[HostGrantSnapshot, str]:
        assert self._ticket is not None and self._policy is not None
        try:
            snapshot = self._policy.snapshot(self._ticket, child=self._child, channel=self._channel)
        except PolicyRefused:
            raise AuditExportRefused("unavailable") from None
        state.policy_revision = str(snapshot.membership_incarnation)
        if snapshot.subject != grants.subject or snapshot.tenant != grants.tenant:
            raise AuditExportRefused("binding")
        state.actor_ref = snapshot.subject
        state.tenant_id = snapshot.tenant
        permitted = all(
            snapshot.permits(
                AUDIT_OPERATION, self._contract.definition.identity, AUDIT_EXPORT_ACTION, scope
            )
            for scope in self._contract.scopes
        )
        if not permitted:
            raise AuditExportRefused("denied")
        digest = admission_digest(
            snapshot,
            definition_identity=self._contract.definition.identity,
            scopes=self._contract.scopes,
            action=AUDIT_EXPORT_ACTION,
        )
        if expected_digest is not None and digest != expected_digest:
            raise AuditExportRefused("denied")
        return snapshot, digest


__all__ = [
    "AUDIT_EXPORT_ACTION",
    "AUDIT_EXPORT_TOOL_NAME",
    "DEFAULT_MAX_EXPORT_FACTS",
    "DEFAULT_MAX_WINDOW_SECONDS",
    "HARD_MAX_EXPORT_FACTS",
    "MAX_TIME_TEXT_LENGTH",
    "AuditExportContract",
    "AuditExportRefused",
    "AuditExportRefusalReason",
    "HostAuditExportToolset",
]
