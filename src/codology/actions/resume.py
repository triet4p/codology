"""Resume gate: recompute pinned logic on a fresh UoW and finish atomically.

A stored approve decision is only an input. Before anything is written, resume
resolves the manifest pinned with the waiting execution, runs the root and its
children again on the current world, rechecks both authorities and compares the
material intent. A valid decision commits business writes, the ledger transition
and the decision outcome in one guarded transaction. Expiry, revocation and a
changed intent mint a new approval instead of authorizing the old one.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Protocol

from codology.actions.audit import (
    AuditChange,
    AuditRecorder,
    AuditSinkUnavailable,
    attempt_fact,
    enlist_outcome,
    finish_attempt,
    record_attempt_fact,
    record_resolution_fact,
    tenant_grant_scopes,
)
from codology.actions.binding import BoundAction
from codology.actions.decision import (
    ApprovalAuthorityProvider,
    AuthorityUnavailable,
    AuthorityVerdict,
    DecisionRecord,
    ExecutionSnapshot,
    authority_verdict,
    live_authority,
)
from codology.actions.engine import (
    BusinessRejected,
    InvokeDenied,
    RecomputedPlan,
    ResolvedObject,
    ScopedEngineProvider,
    guard_recomputed,
    recompute_action,
)
from codology.actions.freshness import freshness_guards, verify_freshness_guards
from codology.actions.ledger import (
    EXECUTION_READ_PERMISSION,
    encode_result,
)
from codology.actions.outbox import EffectEnvelope, OutboxError
from codology.actions.outbox import envelope as effect_envelope
from codology.actions.ports import (
    ApplyResult,
    CommitOutcomeUnknown,
    GuardedCreate,
    GuardedWrite,
    StalePlan,
    TransactionUnavailable,
)
from codology.actions.results import (
    UNKNOWN_DETAIL,
    ActionResult,
    AttemptOutcome,
    CommittedChange,
    ExecutionRecord,
    outcome,
    replay,
    stored_result,
)
from codology.actions.resume_replay import (
    ResumeOutcome,
    ResumeOutcomeCode,
    ResumeRace,
    denied_result,
    finished_result,
    ledger_entry,
    recorded_result,
    stored_outcome,
    unavailable_result,
    waiting_result,
)
from codology.actions.waiting import (
    AwaitingExecution,
    ComparisonValue,
    MaterialIntent,
    ObjectVersion,
    approval_deadline,
    build_material_intent,
    decode_awaiting,
    encode_awaiting,
    evaluate_predicate,
    new_approval,
)
from codology.declarations import Action
from codology.model.linking import LinkedDeclarations
from codology.model.manifest import (
    ManifestError,
    ResolvedManifest,
    decode_manifest,
    manifest_digest,
    resolve_manifest,
)
from codology.model.snapshot import DefinitionKey
from codology.read.query import Principal, ReadGrant

_DENIED_DETAIL = "the resume attempt was refused by the engine gate."
_MISUSE_DETAIL = "the callback key and intent do not authorize this resume."
_STALE_DETAIL = "the resolved world changed; re-read and recompute before retrying."


class ResumeUnitOfWork(Protocol):
    """The one transaction that owns resume guards, ledger and decision outcome."""

    def find_execution(self, execution_id: str) -> ExecutionSnapshot | None: ...

    def find_decision(self, callback_key: str) -> DecisionRecord | None: ...

    def find_outcome(self, callback_key: str) -> ResumeOutcome | None: ...

    def apply(self, write: GuardedWrite) -> ApplyResult: ...

    def record_effect(self, envelope: EffectEnvelope) -> bool: ...

    def transition_committed(
        self, execution_id: str, fingerprint: str, action_version: str, payload: str
    ) -> bool: ...

    def transition_reapproval(self, execution_id: str, fingerprint: str, payload: str) -> bool: ...

    def transition_rejected(self, execution_id: str) -> bool: ...

    def record_outcome(self, record: ResumeOutcome) -> bool: ...

    def commit(self) -> None: ...

    def rollback(self) -> None: ...

    def close(self) -> None: ...


class ResumeProvider(ScopedEngineProvider, Protocol):
    """Adapter ports: durable lookups plus the single resume transaction."""

    def find_execution(self, execution_id: str) -> ExecutionSnapshot | None: ...

    def read_decision(self, callback_key: str) -> DecisionRecord | None: ...

    def resume_unit(self) -> ResumeUnitOfWork: ...


@dataclass(frozen=True, slots=True)
class _Context:
    """Verified inputs for one resume attempt; never caller-supplied business state."""

    provider: ResumeProvider
    bound: BoundAction
    principal: Principal
    grants: Mapping[DefinitionKey, ReadGrant]
    authority_provider: ApprovalAuthorityProvider
    approval_expires_at: str | None
    execution_id: str
    callback_key: str
    snapshot: ExecutionSnapshot
    waiting: AwaitingExecution
    decision: DecisionRecord
    resolved: ResolvedManifest
    plan: RecomputedPlan
    comparisons: tuple[ComparisonValue, ...]
    versions: tuple[ObjectVersion, ...]
    intent: MaterialIntent
    verdict: AuthorityVerdict
    moment: datetime
    clock: Callable[[], datetime] | None
    fixed_moment: datetime | None
    authorize_commit: (
        Callable[[tuple[GuardedWrite, ...], tuple[GuardedCreate, ...]], None] | None
    ) = None
    audit: AuditRecorder | None = None

    @property
    def action(self) -> DefinitionKey:
        return self.resolved.manifest.root.key


@dataclass(slots=True)
class _UnitState:
    committed: bool = False


def _stale() -> ActionResult:
    return outcome("StalePlan", _STALE_DETAIL)


def _timestamp(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _commit_body(ctx: _Context, unit: ResumeUnitOfWork, state: _UnitState) -> ActionResult:
    snapshot = unit.find_execution(ctx.execution_id)
    decision = unit.find_decision(ctx.callback_key)
    stored = unit.find_outcome(ctx.callback_key)
    if stored is not None:
        return recorded_result(ctx.principal, stored, snapshot, decision)
    if (
        snapshot is None
        or decision is None
        or snapshot.status != "AWAITING_APPROVAL"
        or decision.decision != "APPROVE"
    ):
        raise ResumeRace()
    ctx = replace(
        ctx,
        moment=ctx.fixed_moment
        if ctx.fixed_moment is not None
        else (ctx.clock() if ctx.clock is not None else datetime.now(UTC)).astimezone(UTC),
    )
    try:
        authority = live_authority(
            ctx.authority_provider, ctx.decision.principal, ctx.decision.approval
        )
    except AuthorityUnavailable:
        return unavailable_result()
    verdict = authority_verdict(
        authority, ctx.decision.principal, ctx.decision.approval, now=ctx.moment
    )
    if isinstance(verdict, ActionResult):
        return verdict
    if verdict.expired or verdict.revoked:
        detail = verdict.detail or (
            "the approval has expired." if verdict.expired else "the approval was revoked."
        )
        return _reapprove_body(ctx, unit, state, detail)
    if verdict.detail is not None:
        return denied_result(verdict.detail)
    writes = guard_recomputed(
        ctx.plan.registrations, ctx.bound, ctx.provider, ctx.principal, ctx.grants
    )
    if ctx.authorize_commit is not None:
        ctx.authorize_commit(writes, ())  # recomputed plans carry no creates
    guard_pairs = freshness_guards(
        ctx.plan.guards, ctx.bound, ctx.provider, ctx.principal, ctx.grants
    )
    verify_freshness_guards(guard_pairs, unit)
    changes = tuple(
        CommittedChange(
            item.target.definition.identity,
            item.target.key,
            item.target.version,
            item.changes,
        )
        for item in ctx.plan.registrations
    )
    record = ExecutionRecord(
        ctx.execution_id,
        "COMMITTED",
        ctx.action,
        ctx.waiting.requester,
        changes,
        ctx.plan.children,
        False,
        ctx.waiting.pinned_manifest,
        ctx.intent,
        ctx.decision.approval,
        ctx.waiting.canonical_input,
    )
    payload = encode_result(stored_result(record))
    applied: list[ApplyResult] = []
    for write in writes:
        applied.append(unit.apply(write))
    envelopes = tuple(
        effect_envelope(
            item,
            execution_id=ctx.execution_id,
            action=ctx.action,
            approver=ctx.decision.principal,
        )
        for item in ctx.plan.effects
    )
    for intent in envelopes:
        unit.record_effect(intent)

    if not unit.transition_committed(
        ctx.execution_id, ctx.snapshot.intent_fingerprint, ctx.action.version, payload
    ):
        raise ResumeRace()
    if not unit.record_outcome(
        ResumeOutcome(ctx.callback_key, ctx.execution_id, "COMMITTED", None, _timestamp(ctx.moment))
    ):
        raise ResumeRace()
    enlist_outcome(
        ctx.audit,
        unit,
        actor_ref=ctx.principal.identity,
        tenant_id=ctx.principal.tenant,
        scopes=ctx.decision.approval.scope,
        operation_kind="action_resume",
        definition=ctx.action,
        outcome_class="COMMITTED",
        correlation_id=ctx.execution_id,
        policy_revision=ctx.decision.authority_revision or "",
        changes=tuple(AuditChange(c.resource, c.key, c.version) for c in changes),
    )
    unit.commit()
    state.committed = True
    return ActionResult(
        AttemptOutcome(
            "COMMITTED", None, ctx.snapshot.request_key, ctx.snapshot.intent_fingerprint
        ),
        record,
        tuple(applied),
    )


@dataclass(frozen=True, slots=True)
class _RejectInput:
    """The verified inputs a business rejection needs to become terminal."""

    provider: ResumeProvider
    principal: Principal
    execution_id: str
    callback_key: str
    snapshot: ExecutionSnapshot
    waiting: AwaitingExecution
    moment: datetime
    reason: str
    audit: AuditRecorder | None = None


def _reject_body(
    rejection: _RejectInput, unit: ResumeUnitOfWork, state: _UnitState
) -> ActionResult:
    snapshot = unit.find_execution(rejection.execution_id)
    decision = unit.find_decision(rejection.callback_key)
    stored = unit.find_outcome(rejection.callback_key)
    if stored is not None:
        return recorded_result(rejection.principal, stored, snapshot, decision)
    if snapshot is None or snapshot.status != "AWAITING_APPROVAL":
        raise ResumeRace()
    if not unit.transition_rejected(rejection.execution_id):
        raise ResumeRace()
    if not unit.record_outcome(
        ResumeOutcome(
            rejection.callback_key,
            rejection.execution_id,
            "REJECTED",
            rejection.reason,
            _timestamp(rejection.moment),
        )
    ):
        raise ResumeRace()
    enlist_outcome(
        rejection.audit,
        unit,
        actor_ref=rejection.principal.identity,
        tenant_id=rejection.principal.tenant,
        scopes=rejection.waiting.required_approval.scope,
        operation_kind="action_resume",
        definition=rejection.waiting.action,
        outcome_class="REJECTED",
        correlation_id=rejection.execution_id,
        decision_class="REJECTED",
    )
    unit.commit()
    state.committed = True
    return waiting_result(
        rejection.waiting,
        "REJECTED",
        request_key=snapshot.request_key,
        fingerprint=snapshot.intent_fingerprint,
        deduplicated=False,
        detail=rejection.reason,
    )


def _reapprove_body(
    ctx: _Context, unit: ResumeUnitOfWork, state: _UnitState, detail: str
) -> ActionResult:
    snapshot = unit.find_execution(ctx.execution_id)
    decision = unit.find_decision(ctx.callback_key)
    stored = unit.find_outcome(ctx.callback_key)
    if stored is not None:
        return recorded_result(ctx.principal, stored, snapshot, decision)
    if snapshot is None or snapshot.status != "AWAITING_APPROVAL":
        raise ResumeRace()
    intent = build_material_intent(
        canonical_input=ctx.waiting.canonical_input,
        comparisons=ctx.comparisons,
        object_versions=ctx.versions,
        pinned=ctx.resolved.manifest,
        cycle=ctx.waiting.material_intent.cycle + 1,
    )
    approval = new_approval(
        role=ctx.waiting.required_approval.role,
        tenant=ctx.waiting.required_approval.tenant,
        scope=ctx.waiting.required_approval.scope,
        requester=ctx.waiting.required_approval.requester,
        expires_at=approval_deadline(ctx.approval_expires_at, now=ctx.moment),
        self_approval=ctx.waiting.required_approval.self_approval,
        intent_fingerprint=intent.fingerprint,
        execution_id=ctx.execution_id,
        permission=ctx.waiting.required_approval.permission,
    )
    updated = replace(ctx.waiting, material_intent=intent, required_approval=approval)
    if not unit.transition_reapproval(
        ctx.execution_id, ctx.snapshot.intent_fingerprint, encode_awaiting(updated)
    ):
        raise ResumeRace()
    if not unit.record_outcome(
        ResumeOutcome(
            ctx.callback_key, ctx.execution_id, "REAPPROVAL", detail, _timestamp(ctx.moment)
        )
    ):
        raise ResumeRace()
    enlist_outcome(
        ctx.audit,
        unit,
        actor_ref=ctx.principal.identity,
        tenant_id=ctx.principal.tenant,
        scopes=ctx.decision.approval.scope,
        operation_kind="action_resume",
        definition=ctx.action,
        outcome_class="REAPPROVAL",
        correlation_id=ctx.execution_id,
        policy_revision=ctx.decision.authority_revision or "",
    )
    unit.commit()
    state.committed = True
    return waiting_result(
        updated,
        "AWAITING_APPROVAL",
        request_key=snapshot.request_key,
        fingerprint=snapshot.intent_fingerprint,
        deduplicated=False,
        detail=detail,
        reason="REAPPROVAL_REQUIRED",
    )


def _transact(
    provider: ResumeProvider,
    principal: Principal,
    execution_id: str,
    callback_key: str,
    body: Callable[[ResumeUnitOfWork, _UnitState], ActionResult],
) -> ActionResult:
    """Own the unit lifecycle so no denied or raced attempt leaves a claim behind."""
    try:
        unit = provider.resume_unit()
    except (TransactionUnavailable, CommitOutcomeUnknown):
        return unavailable_result()
    state = _UnitState()
    try:
        return body(unit, state)
    except StalePlan:
        return _stale()
    except AuditSinkUnavailable:
        return denied_result("the audit sink is unavailable.")
    except OutboxError as exc:
        return denied_result(str(exc))
    except PermissionError:
        return denied_result(_DENIED_DETAIL)

    except ResumeRace:
        snapshot = provider.find_execution(execution_id)
        decision = provider.read_decision(callback_key)
        if snapshot is None or decision is None:
            return unavailable_result()
        return finished_result(snapshot, principal, decision)
    except (TransactionUnavailable, CommitOutcomeUnknown, AuthorityUnavailable):
        return unavailable_result()
    finally:
        if not state.committed:
            unit.rollback()
        unit.close()


def _preflight(
    *,
    provider: ResumeProvider,
    revisions: LinkedDeclarations | Sequence[LinkedDeclarations],
    bound: BoundAction,
    principal: Principal,
    grants: Mapping[DefinitionKey, ReadGrant],
    execution_id: str,
    callback_key: str,
    authority_provider: ApprovalAuthorityProvider,
    now: datetime | None,
    clock: Callable[[], datetime] | None,
    approval_expires_at: str | None,
    authorize_commit: Callable[[tuple[GuardedWrite, ...], tuple[GuardedCreate, ...]], None] | None,
    audit: AuditRecorder | None = None,
) -> _Context | ActionResult:
    moment = (now or (clock() if clock is not None else datetime.now(UTC))).astimezone(UTC)
    snapshot = provider.find_execution(execution_id)
    if snapshot is None:
        return denied_result("no execution matches this callback.")
    decision = provider.read_decision(callback_key)
    if decision is None:
        return denied_result("no approval decision matches this resume.")
    if decision.execution_id != execution_id or decision.decision != "APPROVE":
        return denied_result("this callback did not approve this execution.")
    if snapshot.status in ("COMMITTED", "REJECTED"):
        return finished_result(snapshot, principal, decision)
    if snapshot.status != "AWAITING_APPROVAL":
        return denied_result("the execution is not awaiting a decision.")

    waiting = decode_awaiting(snapshot.payload)
    if waiting is None or waiting.execution_id != execution_id:
        return denied_result("the waiting execution cannot be verified.")
    approval = waiting.required_approval
    if (
        approval.callback_key != callback_key
        or approval.approval_id != decision.approval_id
        or decision.intent_fingerprint != approval.intent_fingerprint
    ):
        return denied_result(_MISUSE_DETAIL, reason="KEY_MISUSE")
    if (
        principal.identity != waiting.requester.identity
        or principal.tenant != waiting.requester.tenant
    ):
        return denied_result("the resume caller is not the requester of this execution.")
    scopes = {
        name
        for grant in grants.values()
        if grant.tenant == principal.tenant
        for name in grant.scopes
    }
    if not approval.scope or not set(approval.scope) <= scopes:
        return denied_result("the resume has no live read grant in the approval scope.")

    try:
        manifest = decode_manifest(waiting.pinned_manifest)
        if manifest_digest(manifest) != waiting.material_intent.manifest_digest:
            return denied_result("the pinned manifest digest does not match its bytes.")
        resolved = resolve_manifest(manifest, revisions)
    except (ManifestError, ValueError):
        return denied_result("the pinned artifact set cannot be resolved safely.")

    if bound.action != resolved.manifest.root.key or waiting.action != bound.action:
        return denied_result("the bound plan is not the pinned root revision.")
    pinned_effects = {entry.key for entry in resolved.manifest.effects}
    if pinned_effects != {item.definition for item in bound.effects}:
        return denied_result("the bound effect revisions are not the pinned effect set.")
    declaration = resolved.root.definition.declaration
    if not issubclass(declaration, Action):
        return denied_result("the pinned root is not an Action.")
    if declaration.approval is None:
        return denied_result("the pinned root has no approval declaration.")

    if declaration.permission not in principal.permissions:
        return denied_result("the requester lacks the action's live invoke permission.")

    try:
        authority = live_authority(authority_provider, decision.principal, decision.approval)
    except AuthorityUnavailable:
        return unavailable_result()
    verdict = authority_verdict(authority, decision.principal, decision.approval, now=moment)
    if verdict.detail is not None:
        return denied_result(verdict.detail)

    try:
        plan = recompute_action(
            linked=resolved.source,
            action=bound.action,
            bound=bound,
            provider=provider,
            principal=principal,
            grants=grants,
            parameters=waiting.canonical_input,
            allow_version_change=True,
            execution_id=execution_id,
        )
    except BusinessRejected as exc:
        rejection = _RejectInput(
            provider,
            principal,
            execution_id,
            callback_key,
            snapshot,
            waiting,
            moment,
            str(exc),
            audit=audit,
        )
        return _transact(
            provider,
            principal,
            execution_id,
            callback_key,
            lambda unit, state: _reject_body(rejection, unit, state),
        )
    except StalePlan:
        return _stale()
    except (InvokeDenied, ValueError, PermissionError) as exc:
        return denied_result(str(exc) if isinstance(exc, InvokeDenied) else _DENIED_DETAIL)
    except (TransactionUnavailable, CommitOutcomeUnknown):
        return unavailable_result()

    rule = plan.declaration.approval
    if rule is None:
        return denied_result("the pinned root has no approval declaration.")
    comparisons = evaluate_predicate(rule.when, plan.arguments).comparisons
    versions = tuple(
        ObjectVersion(item.definition.identity, item.key, item.version)
        for item in plan.arguments.values()
        if isinstance(item, ResolvedObject)
    )
    intent = build_material_intent(
        canonical_input=waiting.canonical_input,
        comparisons=comparisons,
        object_versions=versions,
        pinned=resolved.manifest,
        cycle=waiting.material_intent.cycle,
    )
    return _Context(
        provider=provider,
        bound=bound,
        principal=principal,
        grants=grants,
        authority_provider=authority_provider,
        approval_expires_at=approval_expires_at,
        execution_id=execution_id,
        callback_key=callback_key,
        snapshot=snapshot,
        waiting=waiting,
        decision=decision,
        resolved=resolved,
        plan=plan,
        comparisons=comparisons,
        versions=versions,
        intent=intent,
        verdict=verdict,
        moment=moment,
        clock=clock,
        fixed_moment=moment if now is not None else None,
        authorize_commit=authorize_commit,
        audit=audit,
    )


def resume(
    *,
    provider: ResumeProvider,
    revisions: LinkedDeclarations | Sequence[LinkedDeclarations],
    bound: BoundAction,
    principal: Principal,
    grants: Mapping[DefinitionKey, ReadGrant],
    execution_id: str,
    callback_key: str,
    authority_provider: ApprovalAuthorityProvider,
    now: datetime | None = None,
    clock: Callable[[], datetime] | None = None,
    approval_expires_at: str | None = None,
    authorize_commit: Callable[[tuple[GuardedWrite, ...], tuple[GuardedCreate, ...]], None]
    | None = None,
    audit: AuditRecorder | None = None,
) -> ActionResult:
    """Finish one approved execution on current data, or return a safe retry outcome.

    ``COMMITTED`` means one transaction applied the recomputed guarded writes,
    the ledger transition and the decision outcome. ``AWAITING_APPROVAL`` means a
    new approval was minted because the old intent or its validity window no
    longer holds. ``DENIED``, ``StalePlan`` and ``UNKNOWN`` never claim a decision.
    """
    audit_scopes = tenant_grant_scopes(grants, principal.tenant)

    def _finish(result: ActionResult) -> ActionResult:
        """Record one Tier-2 resume attempt; Tier-1 facts are enlisted in the bodies."""
        finish_attempt(
            audit,
            result.attempt.code,
            deduplicated=False,
            actor_ref=principal.identity,
            tenant_id=principal.tenant,
            scopes=audit_scopes,
            operation_kind="action_resume",
            definition=bound.action,
            correlation_id=execution_id,
        )
        return result

    result = _preflight(
        provider=provider,
        revisions=revisions,
        bound=bound,
        principal=principal,
        grants=grants,
        execution_id=execution_id,
        callback_key=callback_key,
        authority_provider=authority_provider,
        clock=clock,
        now=now,
        approval_expires_at=approval_expires_at,
        authorize_commit=authorize_commit,
        audit=audit,
    )
    if isinstance(result, ActionResult):
        return _finish(result)
    ctx = result

    if ctx.verdict.expired or ctx.verdict.revoked:
        detail = "the approval has expired." if ctx.verdict.expired else "the approval was revoked."

        def reapprove(unit: ResumeUnitOfWork, state: _UnitState) -> ActionResult:
            return _reapprove_body(ctx, unit, state, detail)

        return _finish(
            _transact(ctx.provider, ctx.principal, ctx.execution_id, ctx.callback_key, reapprove)
        )
    if ctx.intent.fingerprint != ctx.waiting.material_intent.fingerprint:

        def changed(unit: ResumeUnitOfWork, state: _UnitState) -> ActionResult:
            return _reapprove_body(ctx, unit, state, "the material intent changed before commit.")

        return _finish(
            _transact(ctx.provider, ctx.principal, ctx.execution_id, ctx.callback_key, changed)
        )

    def commit(unit: ResumeUnitOfWork, state: _UnitState) -> ActionResult:
        return _commit_body(ctx, unit, state)

    return _finish(
        _transact(ctx.provider, ctx.principal, ctx.execution_id, ctx.callback_key, commit)
    )


def _reconcile_attempt(
    audit: AuditRecorder | None,
    principal: Principal,
    definition: DefinitionKey | None,
    execution_id: str,
    code: str,
) -> None:
    """Record one Tier-2 fact for a record lookup that found no durable outcome."""
    fact = attempt_fact(
        code=code,
        actor_ref=principal.identity,
        tenant_id=principal.tenant,
        scopes=(),
        operation_kind="execution_record",
        definition=definition,
        correlation_id=execution_id,
    )
    if fact is not None:
        record_attempt_fact(audit, fact)


def reconcile_execution(
    *,
    provider: ResumeProvider,
    principal: Principal,
    execution_id: str,
    audit: AuditRecorder | None = None,
) -> ActionResult:
    """Read an authoritative result by execution id under record authority."""
    if EXECUTION_READ_PERMISSION not in principal.permissions:
        _reconcile_attempt(audit, principal, None, execution_id, "DENIED")
        return outcome("DENIED", "the caller has no execution read authority.")
    snapshot = provider.find_execution(execution_id)
    if snapshot is None:
        _reconcile_attempt(audit, principal, None, execution_id, "UNKNOWN")
        return outcome("UNKNOWN", UNKNOWN_DETAIL)
    replayed = replay(ledger_entry(snapshot))
    definition = DefinitionKey(snapshot.scope.action, snapshot.action_version)
    if replayed is None:
        _reconcile_attempt(audit, principal, definition, execution_id, "UNKNOWN")
        return outcome("UNKNOWN", UNKNOWN_DETAIL)
    outcome_class = {
        "COMMITTED": "COMMITTED",
        "AWAITING_APPROVAL": "AWAITING_APPROVAL",
        "REJECTED": "REJECTED",
    }.get(replayed.attempt.code)
    if outcome_class is not None:
        record_resolution_fact(
            audit,
            actor_ref=principal.identity,
            tenant_id=principal.tenant,
            scopes=(),
            operation_kind="execution_record",
            definition=definition,
            outcome_class=outcome_class,  # type: ignore[arg-type]
            correlation_id=execution_id,
        )
    return replayed


__all__ = [
    "AuthorityVerdict",
    "ResumeOutcome",
    "ResumeOutcomeCode",
    "ResumeProvider",
    "ResumeUnitOfWork",
    "reconcile_execution",
    "resume",
    "stored_outcome",
]
