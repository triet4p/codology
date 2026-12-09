"""Host-side audit read for one pinned definition over a bound session.

The trusted parent registers one narrow audit-read tool beside the business
tools. A callback supplies at most a correlation id, a page size and the
opaque continuation cursor from a previous page; the host selects the exact
definition, tenant and scopes from its pinned contract and from the verified
session, rechecks live authority, and only then reads stored audit facts.

Admission is a distinct audit-read grant: operation ``audit``, action
``read``, the investigated definition and each contract scope must all be
present in the live grant snapshot for the session subject. A business
permission, an ``execution.read`` grant or a held correlation never
substitutes for it. Every page, including every continuation, repeats the
live check and binds the cursor to the subject, tenant, definition, scopes,
filter and the live relevant grant set, so a revocation or expiry between
pages refuses the continuation with the same uniform reply as every other
refusal.

Auditor-visible results are the allowlisted fact fields only. A caller with
live admission who asks for one correlation with no visible fact — absent,
corrupt or outside the admitted visibility — receives the single
evidence-missing class; that class is identical for a correlation that
exists in another tenant, definition or scope, so it confirms no hidden
existence. Refusals carry no rows, count or cursor. A refused read records
one best-effort denied attempt fact; a successful read records nothing.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import secrets
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from json import loads
from typing import Literal, cast, final

from codology.actions.audit import (
    AuditFact,
    AuditFactReader,
    AuditRecorder,
    AuditSinkUnavailable,
    record_denied_attempt,
)
from codology.host.authority.policy import (
    AUDIT_OPERATION,
    HostGrantSnapshot,
    HostPolicyAuthority,
    PolicyRefused,
)
from codology.host.authority.session import HostSession, SessionGrantSet
from codology.host.rpc import HostToolCall, HostToolDefinition, ToolReply
from codology.model.snapshot import DefinitionKey

AUDIT_READ_TOOL_NAME = "host_business_audit_read"
AUDIT_READ_ACTION = "read"
MAX_CORRELATION_LENGTH = 256
MAX_CURSOR_LENGTH = 4096
DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 100

_CURSOR_KEY = secrets.token_bytes(32)
_CURSOR_VERSION = 1

AuditReadRefusalReason = Literal[
    "arguments",
    "binding",
    "tool",
    "denied",
    "cursor",
    "unavailable",
]


class AuditReadRefused(Exception):
    """A uniform refusal; the reason belongs to the protected host audit only."""

    def __init__(self, reason: AuditReadRefusalReason) -> None:
        super().__init__("business audit read refused")
        self.reason = reason


@dataclass(frozen=True, slots=True)
class AuditReadContract:
    """Host-fixed wiring for one independent audit-read lookup surface."""

    definition: DefinitionKey
    scopes: tuple[str, ...]
    reader: AuditFactReader
    audit_recorder: AuditRecorder | None = None

    def __post_init__(self) -> None:
        if type(self.definition) is not DefinitionKey:
            raise TypeError("the audit-read definition must be a version-explicit DefinitionKey.")
        if not isinstance(cast(object, self.reader), AuditFactReader):
            raise TypeError("the audit-read contract needs a live audit fact reader.")
        if self.audit_recorder is not None and not isinstance(
            cast(object, self.audit_recorder), AuditRecorder
        ):
            raise TypeError("audit_recorder must implement the audit recorder seam.")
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
        object.__setattr__(self, "scopes", tuple(sorted(scopes)))


_REFUSED = ToolReply(("audit read refused",), is_error=True)


@dataclass(slots=True)
class _AuditReadState:
    """Per-call recording state shared by the dispatch wrapper and admission."""

    policy_revision: str = ""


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
        raise AuditReadRefused("arguments")
    return value


def _limit(value: object) -> int:
    if value is None:
        return DEFAULT_PAGE_SIZE
    if type(value) is not int or not 1 <= value <= MAX_PAGE_SIZE:
        raise AuditReadRefused("arguments")
    return value


def _reply(payload: dict[str, object]) -> ToolReply:
    try:
        text = _document(payload)
    except (TypeError, ValueError, UnicodeEncodeError):
        raise AuditReadRefused("unavailable") from None
    return ToolReply((text,))


def _evidence_missing(correlation_id: str | None) -> ToolReply:
    if correlation_id is None:
        return _reply({"status": "EVIDENCE_MISSING"})
    return _reply({"status": "EVIDENCE_MISSING", "correlation_id": correlation_id})


def project_audit_fact(fact: AuditFact) -> dict[str, object]:
    """The auditor-visible allowlist: exactly the recorded fact fields."""
    return {
        "event_id": fact.event_id,
        "occurred_at": fact.occurred_at,
        "actor_ref": fact.actor_ref,
        "tenant_id": fact.tenant_id,
        "scopes": list(fact.scopes),
        "operation_kind": fact.operation_kind,
        "definition_identity": fact.definition_identity,
        "definition_version": fact.definition_version,
        "decision_class": fact.decision_class,
        "outcome_class": fact.outcome_class,
        "policy_revision": fact.policy_revision,
        "correlation_id": fact.correlation_id,
        "changes": [
            {"resource": change.resource, "key": change.key, "version": change.version}
            for change in fact.changes
        ],
        "supersedes_event_id": fact.supersedes_event_id,
    }


def admission_digest(
    snapshot: HostGrantSnapshot,
    *,
    definition_identity: str,
    scopes: tuple[str, ...],
    action: str,
) -> str:
    """Digest of the live relevant audit grants for one action on one definition."""
    relevant = sorted(
        (grant.operation, grant.definition, grant.action, grant.scope)
        for grant in snapshot.permissions
        if grant.operation == AUDIT_OPERATION
        and grant.definition == definition_identity
        and grant.action == action
    )
    document = [
        snapshot.subject,
        snapshot.tenant,
        snapshot.membership_incarnation,
        relevant,
        sorted(scopes),
    ]
    return hashlib.sha256(_document(document).encode("utf-8")).hexdigest()


def _admission_digest(snapshot: HostGrantSnapshot, contract: AuditReadContract) -> str:
    return admission_digest(
        snapshot,
        definition_identity=contract.definition.identity,
        scopes=contract.scopes,
        action=AUDIT_READ_ACTION,
    )


def _issue_cursor(
    *,
    subject: str,
    tenant: str,
    definition: DefinitionKey,
    scopes: tuple[str, ...],
    correlation_id: str | None,
    digest: str,
    after: int,
) -> str:
    inner = _document(
        {
            "subject": subject,
            "tenant": tenant,
            "definition": [definition.identity, definition.version],
            "scopes": sorted(scopes),
            "correlation": correlation_id or "",
            "digest": digest,
            "after": after,
        }
    )
    payload = [_CURSOR_VERSION, inner]
    signature = hmac.new(
        _CURSOR_KEY, _document(payload).encode("utf-8"), hashlib.sha256
    ).hexdigest()
    token = (
        base64.urlsafe_b64encode(_document([payload, signature]).encode("utf-8"))
        .decode("ascii")
        .rstrip("=")
    )
    if len(token) > MAX_CURSOR_LENGTH:
        raise AuditReadRefused("unavailable")
    return token


def _read_cursor(token: object) -> dict[str, object]:
    if type(token) is not str or not token or len(token) > MAX_CURSOR_LENGTH:
        raise AuditReadRefused("cursor")
    try:
        decoded = loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))
        if not isinstance(decoded, list) or len(cast(list[object], decoded)) != 2:
            raise AuditReadRefused("cursor")
        payload, signature = cast(list[object], decoded)
        if type(signature) is not str:
            raise AuditReadRefused("cursor")
        expected = hmac.new(
            _CURSOR_KEY, _document(payload).encode("utf-8"), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(signature, expected):
            raise AuditReadRefused("cursor")
        if not isinstance(payload, list) or len(cast(list[object], payload)) != 2:
            raise AuditReadRefused("cursor")
        version, inner = cast(list[object], payload)
        if version != _CURSOR_VERSION or type(inner) is not str:
            raise AuditReadRefused("cursor")
        bound = loads(inner)
    except AuditReadRefused:
        raise
    except (binascii.Error, TypeError, ValueError, UnicodeDecodeError):
        raise AuditReadRefused("cursor") from None
    if not isinstance(bound, dict):
        raise AuditReadRefused("cursor")
    return cast(dict[str, object], bound)


@final
class HostAuditReadToolset:
    """One allowlisted audit-read tool bound to one operator session and channel."""

    def __init__(self, contract: AuditReadContract) -> None:
        if not isinstance(cast(object, contract), AuditReadContract):
            raise TypeError("a pinned audit-read contract is required.")
        self._contract = contract
        self._ticket: HostSession | None = None
        self._child = ""
        self._channel = ""
        self._policy: HostPolicyAuthority | None = None
        self._definitions: tuple[HostToolDefinition, ...] = (
            HostToolDefinition(
                name=AUDIT_READ_TOOL_NAME,
                description=(
                    "Read allowlisted business audit facts for the pinned definition "
                    "within the bound session's live audit-read grant; tenant, "
                    "definition and scope are selected by the host, and a "
                    "correlation with no visible fact is reported as missing "
                    "evidence without confirming any hidden record."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "correlation_id": {"type": "string"},
                        "cursor": {"type": "string"},
                        "limit": {"type": "integer"},
                    },
                    "required": [],
                    "additionalProperties": False,
                },
            ),
        )

    def definitions(self) -> tuple[HostToolDefinition, ...]:
        """The exact audit-read tool surface registered with the child channel."""
        return self._definitions

    def bind(
        self,
        ticket: HostSession,
        *,
        child: str,
        channel: str,
        policy: HostPolicyAuthority,
    ) -> None:
        """Bind to one live session and channel before any audit read."""
        if self._ticket is not None:
            raise RuntimeError("audit-read toolset is already bound to one session.")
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

        A refusal records one best-effort denied attempt fact under a fresh
        system correlation when the caller supplied a trustworthy session
        grant set; the refusal itself never changes.
        """
        state = _AuditReadState()
        try:
            return self._dispatch(call, grants, state)
        except (
            AuditReadRefused,
            PolicyRefused,
            AuditSinkUnavailable,
            ValueError,
            KeyError,
            TypeError,
            sqlite3.Error,
        ):
            self._record_refusal(grants, state)
            return _REFUSED
        except Exception:
            return _REFUSED

    def _record_refusal(self, grants: object, state: _AuditReadState) -> None:
        if not isinstance(grants, SessionGrantSet):
            return
        record_denied_attempt(
            self._contract.audit_recorder,
            actor_ref=grants.subject,
            tenant_id=grants.tenant,
            scopes=self._contract.scopes,
            operation_kind="audit_read",
            definition=self._contract.definition,
            policy_revision=state.policy_revision,
        )

    def _dispatch(
        self, call: object, grants: object, state: _AuditReadState | None = None
    ) -> ToolReply:
        if state is None:
            state = _AuditReadState()
        if not isinstance(call, HostToolCall) or not isinstance(grants, SessionGrantSet):
            raise AuditReadRefused("arguments")
        if self._ticket is None or self._policy is None:
            raise AuditReadRefused("binding")
        if call.tool_name != AUDIT_READ_TOOL_NAME:
            raise AuditReadRefused("tool")
        arguments: Mapping[str, object] = call.arguments
        if set(arguments) - {"correlation_id", "cursor", "limit"}:
            raise AuditReadRefused("arguments")
        correlation_id = (
            _correlation(arguments["correlation_id"]) if "correlation_id" in arguments else None
        )
        limit = _limit(arguments.get("limit"))
        cursor_token = arguments.get("cursor")

        snapshot = self._admit(grants, state)
        contract = self._contract
        digest = _admission_digest(snapshot, contract)
        after = 0
        effective_correlation = correlation_id
        if cursor_token is not None:
            bound = _read_cursor(cursor_token)
            bound_correlation = bound.get("correlation")
            if (
                bound.get("subject") != snapshot.subject
                or bound.get("tenant") != snapshot.tenant
                or bound.get("definition")
                != [contract.definition.identity, contract.definition.version]
                or bound.get("scopes") != sorted(contract.scopes)
                or bound.get("digest") != digest
                or type(bound_correlation) is not str
                or (correlation_id is not None and correlation_id != bound_correlation)
            ):
                raise AuditReadRefused("cursor")
            bound_after = bound.get("after")
            if type(bound_after) is not int or bound_after < 0:
                raise AuditReadRefused("cursor")
            after = bound_after
            effective_correlation = bound_correlation or None

        try:
            page = contract.reader.read_facts(
                tenant_id=snapshot.tenant,
                definition_identity=contract.definition.identity,
                definition_version=contract.definition.version,
                scopes=contract.scopes,
                correlation_id=effective_correlation,
                after_rowid=after,
                limit=limit,
            )
        except AuditSinkUnavailable:
            raise AuditReadRefused("unavailable") from None
        except Exception:
            raise AuditReadRefused("unavailable") from None
        if page.corrupt:
            return _evidence_missing(effective_correlation)
        facts = tuple(
            fact
            for fact in page.facts
            if fact.tenant_id == snapshot.tenant
            and fact.definition_identity == contract.definition.identity
            and fact.definition_version == contract.definition.version
            and fact.scopes
            and frozenset(fact.scopes) <= frozenset(contract.scopes)
            and (effective_correlation is None or fact.correlation_id == effective_correlation)
        )
        if effective_correlation is not None and not facts and page.next_after is None:
            return _evidence_missing(effective_correlation)
        next_cursor = (
            _issue_cursor(
                subject=snapshot.subject,
                tenant=snapshot.tenant,
                definition=contract.definition,
                scopes=contract.scopes,
                correlation_id=effective_correlation,
                digest=digest,
                after=page.next_after,
            )
            if page.next_after is not None
            else None
        )
        return _reply(
            {
                "status": "OK",
                "facts": [project_audit_fact(fact) for fact in facts],
                "next_cursor": next_cursor,
            }
        )

    def _admit(self, grants: SessionGrantSet, state: _AuditReadState) -> HostGrantSnapshot:
        assert self._ticket is not None and self._policy is not None
        try:
            snapshot = self._policy.snapshot(self._ticket, child=self._child, channel=self._channel)
        except PolicyRefused:
            raise AuditReadRefused("unavailable") from None
        state.policy_revision = str(snapshot.membership_incarnation)
        if snapshot.subject != grants.subject or snapshot.tenant != grants.tenant:
            raise AuditReadRefused("binding")
        permitted = all(
            snapshot.permits(
                AUDIT_OPERATION, self._contract.definition.identity, AUDIT_READ_ACTION, scope
            )
            for scope in self._contract.scopes
        )
        if not permitted:
            raise AuditReadRefused("denied")
        return snapshot


__all__ = [
    "AUDIT_READ_ACTION",
    "AUDIT_READ_TOOL_NAME",
    "DEFAULT_PAGE_SIZE",
    "MAX_CORRELATION_LENGTH",
    "MAX_CURSOR_LENGTH",
    "MAX_PAGE_SIZE",
    "AuditReadContract",
    "AuditReadRefused",
    "AuditReadRefusalReason",
    "HostAuditReadToolset",
    "admission_digest",
    "project_audit_fact",
]
