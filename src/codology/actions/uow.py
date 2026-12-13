"""Engine-owned commit boundary for bound, guarded writes and one ledger entry."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import cast

from codology.actions.audit import (
    AuditFact,
    AuditRecorder,
    AuditSinkUnavailable,
    enlist_audit_fact,
)
from codology.actions.binding import BoundAction, SessionPlan
from codology.actions.ledger import DuplicateRequest, LedgerEntry, LedgerUnitOfWork
from codology.actions.outbox import (
    EffectEnvelope,
    EffectNotBound,
    OutboxUnitOfWork,
    require_envelopes_bound,
)
from codology.actions.ports import (
    ApplyResult,
    CreatingUnitOfWork,
    FreshnessGuard,
    GuardedCreate,
    GuardedWrite,
    TransactionProvider,
    TransactionUnavailable,
    UnitOfWork,
)


class UnboundWriteAttempt(ValueError):
    """A write was submitted that the bound session plan does not contain."""


def commit_guarded_writes(
    provider: TransactionProvider,
    plan: SessionPlan,
    writes: Sequence[GuardedWrite],
    *,
    entry: LedgerEntry | None = None,
    unit: UnitOfWork | None = None,
    effects: Sequence[EffectEnvelope] = (),
    bound: BoundAction | None = None,
    before_commit: Callable[[], None] | None = None,
    guards: Sequence[FreshnessGuard] = (),
    audit_recorder: AuditRecorder | None = None,
    audit_fact: AuditFact | None = None,
    creates: Sequence[GuardedCreate] = (),
) -> tuple[ApplyResult, ...]:
    """Apply business, ledger and outbox writes before one gated physical commit.

    The optional callback runs after every enlisted value has been staged in
    the unit and immediately before commit, so a caller can recheck plan
    authority against the world as staged; callers also invoke that same
    authorization before this staging boundary, so registered creates are
    judged before any mutation is staged. Freshness guards are then proven
    on the same unit; a unit without a guard port refuses the commit instead
    of accepting a claim made outside its transaction. Any failure at those
    gates rolls the complete unit back.
    """
    intents = tuple(effects)
    if intents:
        if bound is None:
            raise EffectNotBound("outbox intents need the bound action plan.")
        require_envelopes_bound(bound, intents)

    pending = tuple(writes)
    pending_creates = tuple(creates)
    if not pending and not pending_creates:
        raise ValueError("at least one guarded write is required.")
    enlisted = {resource.identity for resource in plan.writes}
    for create in pending_creates:
        if create.resource not in enlisted:
            raise UnboundWriteAttempt(
                f"create to {create.resource!r} is not in the bound write set {sorted(enlisted)!r}."
            )
    for write in pending:
        if write.resource not in enlisted:
            raise UnboundWriteAttempt(
                f"write to {write.resource!r} is not in the bound write set {sorted(enlisted)!r}."
            )

    active = provider.begin(plan) if unit is None else unit
    if pending_creates and not callable(getattr(active, "create", None)):
        try:
            active.rollback()
        finally:
            active.close()
        raise TransactionUnavailable("the transaction cannot apply guarded creates.")
    if intents and not hasattr(active, "record_effect"):
        try:
            active.rollback()
        finally:
            active.close()
        raise EffectNotBound("the bound transaction cannot record outbox intents.")
    if audit_fact is not None and not callable(getattr(active, "record_audit", None)):
        try:
            active.rollback()
        finally:
            active.close()
        raise AuditSinkUnavailable("the bound transaction cannot record audit facts.")
    try:
        ledger = cast(LedgerUnitOfWork, active)
        if entry is not None and ledger.lookup(entry.scope, entry.request_key) is not None:
            raise DuplicateRequest(f"request key {entry.request_key!r} is already committed.")
        create_results = tuple(
            cast(CreatingUnitOfWork, active).create(create) for create in pending_creates
        )
        results = create_results + tuple(active.apply(write) for write in pending)
        if entry is not None:
            ledger.record(entry)
        for intent in intents:
            cast(OutboxUnitOfWork, active).record_effect(intent)
        if before_commit is not None:
            before_commit()
        if guards:
            checker = getattr(active, "check_guard", None)
            if not callable(checker):
                raise TransactionUnavailable("the transaction cannot verify freshness guards.")
            for guard in guards:
                checker(guard)
        if audit_fact is not None:
            enlist_audit_fact(audit_recorder, active, audit_fact)
        active.commit()
        return results
    except BaseException as exc:
        try:
            active.rollback()
        except BaseException as rollback_error:
            exc.add_note(f"rollback after a failed unit also failed: {rollback_error!r}")
        raise
    finally:
        active.close()
