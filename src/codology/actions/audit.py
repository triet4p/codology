"""Host-owned business audit facts recorded at trusted decision boundaries.

An :class:`AuditFact` is the reduced, allowlisted projection of one gate
decision: who acted, in which tenant and scope, on which exact definition,
what was decided, and what outcome became durable. It never carries request
payloads, canonical input, field values, idempotency keys, fingerprints,
credentials, locators, physical mappings or free-text detail, so a fact is
safe to persist beside the business data and safe, later, for a separately
authorized auditor to read.

Recording is tiered. Committed, waiting, decision and resume facts are
mandatory: the recorder enlists them in the same transaction that commits
the business write, the ledger entry, the waiting record or the decision,
so a missing sink aborts the business outcome instead of leaving an
unaudited commit. Denied, rejected, stale and unknown attempt facts are
recorded separately, after the business unit has been discarded or
committed, on a short independent unit; the original refusal or rollback
stands even when that best-effort record cannot be written.

Events are append-only. When a reconcile later confirms the durable
outcome of an attempt first recorded as ``UNKNOWN``, the resolution is a
new fact superseding the unknown one; the unknown fact is never edited.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal, Protocol, runtime_checkable

from codology.actions.ports import TransactionUnavailable
from codology.model.snapshot import DefinitionKey
from codology.read.query import ReadGrant

DecisionClass = Literal["ALLOW", "DENIED", "REJECTED", "UNAVAILABLE"]
OutcomeClass = Literal[
    "COMMITTED",
    "AWAITING_APPROVAL",
    "REAPPROVAL",
    "COMPLETED",
    "DENIED",
    "REJECTED",
    "STALE",
    "UNKNOWN",
    "STARTED",
    "FAILED",
]
OperationKind = Literal[
    "action_invoke",
    "approval_decision",
    "action_resume",
    "function_call",
    "execution_record",
    "audit_read",
    "audit_export",
]

_DECISIONS = frozenset({"ALLOW", "DENIED", "REJECTED", "UNAVAILABLE"})
_OUTCOMES = frozenset(
    {
        "COMMITTED",
        "AWAITING_APPROVAL",
        "REAPPROVAL",
        "COMPLETED",
        "DENIED",
        "REJECTED",
        "STALE",
        "UNKNOWN",
        "STARTED",
        "FAILED",
    }
)
_OPERATIONS = frozenset(
    {
        "action_invoke",
        "approval_decision",
        "action_resume",
        "function_call",
        "execution_record",
        "audit_read",
        "audit_export",
    }
)


class AuditSinkUnavailable(TransactionUnavailable):
    """The mandatory audit sink could not record a fact inside its unit.

    Raised before the business commit is attempted, so the caller can roll
    the whole unit back with certainty: nothing was committed unaudited.
    """


@dataclass(frozen=True, slots=True)
class AuditChange:
    """One committed mutation identified without its field values."""

    resource: str
    key: str
    version: int


def _require_closed(value: object, allowed: frozenset[str], label: str) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise ValueError(f"{label} must be one of {sorted(allowed)!r}.")
    return value


def _require_text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string.")
    return value


@dataclass(frozen=True, slots=True)
class AuditFact:
    """One allowlisted decision fact; fields outside the list do not exist."""

    event_id: str
    occurred_at: str
    actor_ref: str
    tenant_id: str
    scopes: tuple[str, ...]
    operation_kind: OperationKind
    definition_identity: str
    definition_version: str
    decision_class: DecisionClass
    outcome_class: OutcomeClass
    policy_revision: str
    correlation_id: str
    changes: tuple[AuditChange, ...] = ()
    supersedes_event_id: str = ""

    def __post_init__(self) -> None:
        _require_text(self.event_id, "AuditFact.event_id")
        _require_text(self.occurred_at, "AuditFact.occurred_at")
        _require_text(self.actor_ref, "AuditFact.actor_ref")
        _require_text(self.tenant_id, "AuditFact.tenant_id")
        _require_text(self.correlation_id, "AuditFact.correlation_id")
        _require_closed(self.operation_kind, _OPERATIONS, "AuditFact.operation_kind")
        _require_closed(self.decision_class, _DECISIONS, "AuditFact.decision_class")
        _require_closed(self.outcome_class, _OUTCOMES, "AuditFact.outcome_class")
        if bool(self.definition_identity) != bool(self.definition_version):
            raise ValueError("definition identity and version must be given together.")
        scopes = tuple(sorted(set(self.scopes)))
        for scope in scopes:
            _require_text(scope, "AuditFact.scopes entry")
        object.__setattr__(self, "scopes", scopes)
        changes = tuple(self.changes)
        for change in changes:
            _require_text(change.resource, "AuditChange.resource")
            _require_text(change.key, "AuditChange.key")
            if type(change.version) is not int:
                raise TypeError("AuditChange.version must be an integer.")
        if changes and self.outcome_class != "COMMITTED":
            raise ValueError("only a committed fact may carry committed changes.")
        object.__setattr__(self, "changes", changes)


def new_audit_fact(
    *,
    actor_ref: str,
    tenant_id: str,
    scopes: Sequence[str],
    operation_kind: OperationKind,
    definition: DefinitionKey | None,
    decision_class: DecisionClass,
    outcome_class: OutcomeClass,
    correlation_id: str,
    policy_revision: str = "",
    changes: Sequence[AuditChange] = (),
    supersedes_event_id: str = "",
    occurred_at: str | None = None,
) -> AuditFact:
    """Mint one fact at a decision boundary with a fresh system identity."""
    identity = "" if definition is None else definition.identity
    version = "" if definition is None else definition.version
    return AuditFact(
        event_id=uuid.uuid4().hex,
        occurred_at=occurred_at or datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        actor_ref=actor_ref,
        tenant_id=tenant_id,
        scopes=tuple(scopes),
        operation_kind=operation_kind,
        definition_identity=identity,
        definition_version=version,
        decision_class=decision_class,
        outcome_class=outcome_class,
        policy_revision=policy_revision,
        correlation_id=correlation_id,
        changes=tuple(changes),
        supersedes_event_id=supersedes_event_id,
    )


@runtime_checkable
class AuditRecorder(Protocol):
    """The storage seam a host wires to its business database.

    ``record_attempt`` writes one fact on a short independent unit and
    raises :class:`AuditSinkUnavailable` when the sink cannot accept it.
    ``find_correlation`` reads back the facts already recorded under one
    system correlation id; it exists so a later reconcile can supersede an
    ``UNKNOWN`` attempt instead of duplicating a resolved fact. Auditor
    admission on reads is a separate gate and is not part of this protocol.
    """

    def record_attempt(self, fact: AuditFact) -> None: ...

    def find_correlation(self, correlation_id: str) -> tuple[AuditFact, ...]: ...


@dataclass(frozen=True, slots=True)
class AuditFactsPage:
    """One page of stored facts after tenant/definition/scope filtering.

    ``next_after`` is the storage position to resume from, or ``None`` when
    the filtered scan is exhausted. ``corrupt`` marks a stored row that
    matched the filter but could not be decoded; the page then carries no
    facts, so a reader can never present a partial result around corrupt
    evidence.
    """

    facts: tuple[AuditFact, ...]
    next_after: int | None
    corrupt: bool = False

    def __post_init__(self) -> None:
        facts = tuple(self.facts)
        object.__setattr__(self, "facts", facts)
        if self.next_after is not None and (
            type(self.next_after) is not int or self.next_after < 0
        ):
            raise ValueError("next_after must be a non-negative storage position.")
        if self.corrupt and facts:
            raise ValueError("a corrupt page must not carry facts.")


@runtime_checkable
class AuditFactReader(Protocol):
    """The read seam behind the separately authorized auditor gate.

    ``read_facts`` returns only facts whose tenant, exact definition and
    scopes all fall inside the caller-supplied visibility set, in append
    order, starting after ``after_rowid``. Scope matching is subset based:
    a fact is visible only when every scope it carries is in ``scopes``.
    Raises :class:`AuditSinkUnavailable` when the store cannot be read;
    a row that matches the filter but cannot be decoded yields a corrupt
    page instead of a partial result.
    """

    def read_facts(
        self,
        *,
        tenant_id: str,
        definition_identity: str,
        definition_version: str,
        scopes: Sequence[str],
        correlation_id: str | None,
        after_rowid: int,
        limit: int,
    ) -> AuditFactsPage: ...


def enlist_audit_fact(recorder: AuditRecorder | None, unit: object, fact: AuditFact) -> None:
    """Record one mandatory fact inside the unit that is about to commit.

    A unit without an audit port, or a sink that refuses the insert, raises
    :class:`AuditSinkUnavailable` while the transaction is still open, so
    the caller rolls the business outcome back with certainty.
    """
    if recorder is None:
        raise AuditSinkUnavailable("a mandatory audit fact has no recorder.")
    record_audit = getattr(unit, "record_audit", None)
    if not callable(record_audit):
        raise AuditSinkUnavailable("the transaction cannot record audit facts.")
    try:
        record_audit(fact)
    except AuditSinkUnavailable:
        raise
    except TransactionUnavailable as exc:
        raise AuditSinkUnavailable(f"audit fact could not be recorded: {exc}") from exc


def record_attempt_fact(recorder: AuditRecorder | None, fact: AuditFact) -> bool:
    """Best-effort Tier-2 recording; the original outcome always stands."""
    if recorder is None:
        return False
    try:
        recorder.record_attempt(fact)
    except (AuditSinkUnavailable, TransactionUnavailable):
        return False
    return True


def record_mandatory_attempt(recorder: AuditRecorder | None, fact: AuditFact) -> None:
    """Record one mandatory fact on its own unit or raise ``AuditSinkUnavailable``.

    Used for facts that must exist before a later disclosure may proceed;
    a missing recorder or a refusing sink fails closed instead of silently
    degrading to best-effort.
    """
    if recorder is None:
        raise AuditSinkUnavailable("a mandatory audit fact has no recorder.")
    try:
        recorder.record_attempt(fact)
    except AuditSinkUnavailable:
        raise
    except TransactionUnavailable as exc:
        raise AuditSinkUnavailable(f"audit fact could not be recorded: {exc}") from exc


def record_denied_attempt(
    recorder: AuditRecorder | None,
    *,
    actor_ref: str,
    tenant_id: str,
    scopes: Sequence[str],
    operation_kind: OperationKind,
    definition: DefinitionKey | None,
    policy_revision: str = "",
) -> bool:
    """Record one Tier-2 DENIED attempt under a fresh system correlation.

    The correlation is a fresh system uuid, never a caller-supplied key, so
    a refusal recorded before any system execution or call id exists cannot
    leak an idempotency or callback key into the audit sink. Recording is
    best-effort: the original refusal always stands.
    """
    if recorder is None or not actor_ref or not tenant_id:
        return False
    try:
        return record_attempt_fact(
            recorder,
            new_audit_fact(
                actor_ref=actor_ref,
                tenant_id=tenant_id,
                scopes=scopes,
                operation_kind=operation_kind,
                definition=definition,
                decision_class="DENIED",
                outcome_class="DENIED",
                correlation_id=uuid.uuid4().hex,
                policy_revision=policy_revision,
            ),
        )
    except Exception:
        return False


def record_resolution_fact(
    recorder: AuditRecorder | None,
    *,
    actor_ref: str,
    tenant_id: str,
    scopes: Sequence[str],
    operation_kind: OperationKind,
    definition: DefinitionKey | None,
    outcome_class: OutcomeClass,
    correlation_id: str,
    policy_revision: str = "",
) -> bool:
    """Append the durable outcome a reconcile confirmed, once per outcome.

    Returns ``False`` without writing when the correlation already carries
    an ``ALLOW`` fact with the same outcome, so repeated reconciles and
    replays never mint a second committed fact. An earlier ``UNKNOWN``
    attempt stays in place and is named as superseded.
    """
    if recorder is None:
        return False
    try:
        existing = recorder.find_correlation(correlation_id)
    except (AuditSinkUnavailable, TransactionUnavailable):
        return False
    if any(
        item.decision_class == "ALLOW" and item.outcome_class == outcome_class for item in existing
    ):
        return False
    supersedes = ""
    for item in existing:
        if item.outcome_class == "UNKNOWN":
            supersedes = item.event_id
    fact = new_audit_fact(
        actor_ref=actor_ref,
        tenant_id=tenant_id,
        scopes=scopes,
        operation_kind=operation_kind,
        definition=definition,
        decision_class="ALLOW",
        outcome_class=outcome_class,
        correlation_id=correlation_id,
        policy_revision=policy_revision,
        supersedes_event_id=supersedes,
    )
    return record_attempt_fact(recorder, fact)


def tenant_grant_scopes(
    grants: Mapping[DefinitionKey, ReadGrant], tenant_id: str
) -> tuple[str, ...]:
    """The scope names a principal's own-tenant grants carry at one gate."""
    return tuple(
        sorted(
            {
                name
                for grant in grants.values()
                if grant.tenant == tenant_id
                for name in grant.scopes
            }
        )
    )


_ATTEMPT_CLASSES: dict[str, tuple[DecisionClass, OutcomeClass]] = {
    "DENIED": ("DENIED", "DENIED"),
    "REJECTED": ("REJECTED", "REJECTED"),
    "StalePlan": ("ALLOW", "STALE"),
    "UNKNOWN": ("UNAVAILABLE", "UNKNOWN"),
}


def attempt_fact(
    *,
    code: str,
    actor_ref: str,
    tenant_id: str,
    scopes: Sequence[str],
    operation_kind: OperationKind,
    definition: DefinitionKey | None,
    correlation_id: str,
    policy_revision: str = "",
) -> AuditFact | None:
    """Build the Tier-2 fact for an attempt code, or ``None`` when not Tier-2."""
    classes = _ATTEMPT_CLASSES.get(code)
    if classes is None:
        return None
    decision_class, outcome_class = classes
    return new_audit_fact(
        actor_ref=actor_ref,
        tenant_id=tenant_id,
        scopes=scopes,
        operation_kind=operation_kind,
        definition=definition,
        decision_class=decision_class,
        outcome_class=outcome_class,
        correlation_id=correlation_id,
        policy_revision=policy_revision,
    )


def outcome_fact(
    recorder: AuditRecorder | None,
    *,
    actor_ref: str,
    tenant_id: str,
    scopes: Sequence[str],
    operation_kind: OperationKind,
    definition: DefinitionKey | None,
    outcome_class: OutcomeClass,
    correlation_id: str,
    policy_revision: str = "",
    changes: Sequence[AuditChange] = (),
    decision_class: DecisionClass = "ALLOW",
) -> AuditFact | None:
    """Build a mandatory fact when recording is wired, else ``None``."""
    if recorder is None:
        return None
    return new_audit_fact(
        actor_ref=actor_ref,
        tenant_id=tenant_id,
        scopes=scopes,
        operation_kind=operation_kind,
        definition=definition,
        decision_class=decision_class,
        outcome_class=outcome_class,
        correlation_id=correlation_id,
        policy_revision=policy_revision,
        changes=changes,
    )


__all__ = [
    "AuditChange",
    "AuditFact",
    "AuditFactReader",
    "AuditFactsPage",
    "AuditRecorder",
    "AuditSinkUnavailable",
    "DecisionClass",
    "OperationKind",
    "OutcomeClass",
    "enlist_audit_fact",
    "enlist_outcome",
    "finish_attempt",
    "new_audit_fact",
    "record_attempt_fact",
    "record_denied_attempt",
    "record_mandatory_attempt",
    "attempt_fact",
    "outcome_fact",
    "record_resolution_fact",
    "tenant_grant_scopes",
]


def enlist_outcome(
    recorder: AuditRecorder | None,
    unit: object,
    *,
    actor_ref: str,
    tenant_id: str,
    scopes: Sequence[str],
    operation_kind: OperationKind,
    definition: DefinitionKey | None,
    outcome_class: OutcomeClass,
    correlation_id: str,
    policy_revision: str = "",
    changes: Sequence[AuditChange] = (),
    decision_class: DecisionClass = "ALLOW",
) -> None:
    """Enlist one outcome fact in ``unit``; a no-op without a recorder."""
    fact = outcome_fact(
        recorder,
        actor_ref=actor_ref,
        tenant_id=tenant_id,
        scopes=scopes,
        operation_kind=operation_kind,
        definition=definition,
        outcome_class=outcome_class,
        correlation_id=correlation_id,
        policy_revision=policy_revision,
        changes=changes,
        decision_class=decision_class,
    )
    if fact is not None:
        enlist_audit_fact(recorder, unit, fact)


def finish_attempt(
    recorder: AuditRecorder | None,
    code: str,
    *,
    deduplicated: bool,
    actor_ref: str,
    tenant_id: str,
    scopes: Sequence[str],
    operation_kind: OperationKind,
    definition: DefinitionKey | None,
    correlation_id: str,
    policy_revision: str = "",
) -> None:
    """Record the Tier-2 fact for one attempt code unless it is a replay."""
    if recorder is None or deduplicated:
        return
    fact = attempt_fact(
        code=code,
        actor_ref=actor_ref,
        tenant_id=tenant_id,
        scopes=scopes,
        operation_kind=operation_kind,
        definition=definition,
        correlation_id=correlation_id,
        policy_revision=policy_revision,
    )
    if fact is not None:
        record_attempt_fact(recorder, fact)


def waiting_outcome_fact(
    recorder: AuditRecorder | None,
    *,
    actor_ref: str,
    tenant_id: str,
    scopes: Sequence[str],
    definition: DefinitionKey,
    correlation_id: str,
    policy_revision: str = "",
) -> AuditFact | None:
    """The mandatory fact for one execution entering ``AWAITING_APPROVAL``."""
    return outcome_fact(
        recorder,
        actor_ref=actor_ref,
        tenant_id=tenant_id,
        scopes=scopes,
        operation_kind="action_invoke",
        definition=definition,
        outcome_class="AWAITING_APPROVAL",
        correlation_id=correlation_id,
        policy_revision=policy_revision,
    )


def committed_outcome_fact(
    recorder: AuditRecorder | None,
    *,
    actor_ref: str,
    tenant_id: str,
    scopes: Sequence[str],
    definition: DefinitionKey,
    correlation_id: str,
    policy_revision: str = "",
    changes: Sequence[AuditChange] = (),
) -> AuditFact | None:
    """The mandatory fact for one committed invoke execution."""
    return outcome_fact(
        recorder,
        actor_ref=actor_ref,
        tenant_id=tenant_id,
        scopes=scopes,
        operation_kind="action_invoke",
        definition=definition,
        outcome_class="COMMITTED",
        correlation_id=correlation_id,
        policy_revision=policy_revision,
        changes=changes,
    )
