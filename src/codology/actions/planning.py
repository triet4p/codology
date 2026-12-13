"""Read-only preview planning: the shared plan core without any commit surface.

``preview_action`` runs the same planning core as a committing invoke —
scoped resolution, declared-write enforcement, and every mutation, guard,
create and child registration — but against the read port only (mapped
resources plus scoped resolution) and into an in-memory collector. It
receives no writer transaction, no ledger claim, no approval store and no
sending adapter, and it mints no request key, token or committed identity:
the returned ``PlannedAction`` describes what a commit of the same inputs
would attempt, and nothing in it can be submitted to a writer. A handler's
``ctx.require`` failure surfaces as ``BusinessRejected``, exactly as the
rule reads during invoke. When the caller supplies a plan authority — the
same verifier an invoke consults before staging — it judges the pinned
writes and creates before the plan is returned; a refusal returns no plan.

Only actions that meet the planning contract are previewable: the
requester must hold the action's invoke permission and the declaration
must carry no approval (previewing one must neither bypass nor mint an
approval wait). An effect-declaring action is previewable as an outline
only: the handler runs into the same in-memory collector an invoke plans
with, but the result carries each intended effect's type and visible
payload part — never its dedup identity, execution identity or any
receipt/delivery token — and the outbox binding must already suit the
declared effects, because an unsuitable integration is denied before the
handler rather than described as sendable. Child calls keep the engine's
own restrictions during planning.

``preview_result`` presents the same outcome as consumer data — planned
creates/writes and intended-effect outlines stripped of keys, tenant
scopes and every other writer-facing handle, or a typed refusal carrying
a safe detail and no plan — so a consumer can tell a would-create from a
business rejection, a stale world and a denial without catching exceptions
or mistaking a preview for a committed ``ActionResult``.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Literal, cast

from codology.actions.binding import BoundAction
from codology.actions.engine import (
    BusinessRejected,
    _effects_for,  # pyright: ignore[reportPrivateUsage]
    _plan_execution,  # pyright: ignore[reportPrivateUsage]
)
from codology.actions.freshness import freshness_guards
from codology.actions.gate_support import InvokeDenied, linked_action
from codology.actions.ledger import canonicalize
from codology.actions.outbox import OutboxError
from codology.actions.ports import (
    Assignment,
    FreshnessGuard,
    GuardedCreate,
    GuardedWrite,
    ReadEngineProvider,
    StalePlan,
)
from codology.actions.uow_context import _CreateBatch, _Stale  # pyright: ignore[reportPrivateUsage]
from codology.actions.write_scope import guarded_writes, plan_creates
from codology.declarations import Action
from codology.model.linking import LinkedDeclarations
from codology.model.snapshot import DefinitionKey
from codology.read.query import Principal, ReadDenied, ReadGrant


@dataclass(frozen=True, slots=True)
class PlannedAction:
    """An in-memory plan: pinned writes/creates/guards and the child calls made.

    Carries no commit authority, no committed identity and no token; it is
    evidence of what the shared planning core collected for these inputs.
    """

    writes: tuple[GuardedWrite, ...]
    creates: tuple[GuardedCreate, ...]
    guards: tuple[FreshnessGuard, ...]
    children: tuple[DefinitionKey, ...]
    arguments: Mapping[str, object]
    declaration: type[Action]
    effects: tuple[PlannedEffect, ...] = ()


PreviewKind = Literal["planned", "rejected", "stale", "denied"]

_STALE_DETAIL = "the resolved world changed during planning; re-read and recompute."
_EFFECT_BINDING_DETAIL = "the declared effect integration is not bound for this preview."


@dataclass(frozen=True, slots=True)
class PlannedCreate:
    """Consumer view of one planned creation: its destination and field values.

    Carries no key, tenant or scopes, so nothing here names the row a commit
    would create or can be submitted to a writer; it describes the business
    values the commit would insert.
    """

    resource: str
    values: tuple[Assignment, ...]


@dataclass(frozen=True, slots=True)
class PlannedWrite:
    """Consumer view of one planned mutation of an existing row.

    Carries no key, expected version, tenant or scopes: the changes a commit
    would apply, without any handle a writer could accept.
    """

    resource: str
    changes: tuple[Assignment, ...]


@dataclass(frozen=True, slots=True)
class PlannedEffect:
    """Consumer view of one intended effect: its type and visible payload part.

    The effect identity is the logical destination — it names the outbox
    intent a commit would enqueue, never a transport endpoint or a bound
    provider/session handle. Payload assignments exclude every field the
    effect dedups on, and carry no dedup id, execution id, envelope id,
    receipt or delivery token: nothing here can be submitted anywhere or
    promised to be delivered, because publication completes only at a
    separate commit and delivery only after that, neither of which a
    preview performs or guarantees.
    """

    effect: DefinitionKey
    payload: tuple[Assignment, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", tuple(self.payload))


@dataclass(frozen=True, slots=True)
class PreviewResult:
    """Typed preview outcome for a consumer, separate from a committed result.

    ``kind="planned"`` carries the mutations a commit of the same inputs
    would attempt (``would_create`` when it holds creates), any intended
    effect outlines, and no detail.
    Every other kind is a refusal with a safe ``detail`` and no plan data:
    ``rejected`` for a handler business rule, ``stale`` when the resolved
    world moved during planning, and ``denied`` when authority or the
    planning contract refused the preview. A preview result is never an
    ``ActionResult``: it has no execution, request key, fingerprint or
    committed identity, and nothing in it authorizes or addresses a commit.
    """

    kind: PreviewKind
    creates: tuple[PlannedCreate, ...] = ()
    writes: tuple[PlannedWrite, ...] = ()
    children: tuple[DefinitionKey, ...] = ()
    effects: tuple[PlannedEffect, ...] = ()
    detail: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in ("planned", "rejected", "stale", "denied"):
            raise ValueError(f"unknown preview kind {self.kind!r}.")
        object.__setattr__(self, "creates", tuple(self.creates))
        object.__setattr__(self, "writes", tuple(self.writes))
        object.__setattr__(self, "children", tuple(self.children))
        object.__setattr__(self, "effects", tuple(self.effects))
        if self.kind == "planned":
            if self.detail is not None:
                raise ValueError("a planned preview carries no refusal detail.")
        else:
            if self.creates or self.writes or self.children or self.effects:
                raise ValueError("a refused preview carries no planned mutations.")
            if self.detail is None or not self.detail.strip():
                raise ValueError("a refused preview needs a detail.")

    @property
    def would_create(self) -> bool:
        """Whether a commit of the previewed inputs would create a row."""
        return self.kind == "planned" and bool(self.creates)


def _preview_seed(
    action: DefinitionKey,
    principal: Principal,
    parameters: Mapping[str, object],
) -> str:
    """Seed keyless creates for preview only, outside any request identity.

    The material is domain-separated from the committing seed (which binds
    scope, request key and intent fingerprint), so a preview-derived create
    identity can never coincide with the identity a real commit derives.
    """
    try:
        material: object = canonicalize(dict(parameters))
    except Exception:  # seed material only; any stable rendering is safe here
        material = repr(parameters)
    return "\x00".join(
        (
            "preview",
            principal.tenant,
            principal.identity,
            action.identity,
            action.version,
            repr(material),
        )
    )


def preview_action(
    *,
    linked: LinkedDeclarations,
    action: DefinitionKey,
    bound: BoundAction,
    provider: ReadEngineProvider,
    principal: Principal,
    grants: Mapping[DefinitionKey, ReadGrant],
    parameters: Mapping[str, object],
    authorize_plan: Callable[[tuple[GuardedWrite, ...], tuple[GuardedCreate, ...]], None]
    | None = None,
) -> PlannedAction:
    """Plan one previewable Action against the read port; never write.

    Runs the shared planning core, then pins its registrations exactly as a
    commit would (re-resolved guarded writes, freshness guards and scoped
    creates) without applying any of them. Raises ``InvokeDenied`` for a
    missing permission or an action outside the planning contract, and
    ``StalePlan`` when the world moved during planning. A read grant that is
    not live for this principal and a plan-authority refusal both surface as
    the same generic ``InvokeDenied``, so a refused preview reveals neither
    the grant detail nor any resolved object.
    """
    entry = linked_action(linked, action, bound)
    declaration = cast(type[Action], entry.definition.declaration)
    if declaration.permission not in principal.permissions:
        raise InvokeDenied("the requester lacks the action's invoke permission.")
    if declaration.approval is not None:
        raise InvokeDenied("an approval-declared action is outside the preview planning contract.")
    try:
        effects = _effects_for(declaration, linked, bound)
    except OutboxError:
        raise InvokeDenied(_EFFECT_BINDING_DETAIL) from None
    try:
        execution, arguments = _plan_execution(
            entry=entry,
            declaration=declaration,
            linked=linked,
            bound=bound,
            provider=provider,
            principal=principal,
            grants=grants,
            parameters=parameters,
            execution_id=uuid.uuid4().hex,
            effects=effects,
            create_batch=_CreateBatch(seed=_preview_seed(action, principal, parameters)),
            action=action,
        )
        writes = guarded_writes(tuple(execution.registrations), bound, provider, principal, grants)
        guard_pairs = freshness_guards(tuple(execution.guards), bound, provider, principal, grants)
        creates = plan_creates(execution.create_batch, bound, provider, principal, grants)
    except _Stale as exc:
        raise StalePlan("resolved", "", -1, 0, "preview") from exc
    except ReadDenied:
        raise InvokeDenied("a required read grant is not live for this preview.") from None
    except OutboxError:
        raise InvokeDenied(_EFFECT_BINDING_DETAIL) from None
    if authorize_plan is not None:
        try:
            authorize_plan(writes, creates)
        except PermissionError:
            raise InvokeDenied("the plan authority refused this plan.") from None
    dedup_fields = {spec.key: frozenset(spec.dedup_key) for spec in effects}
    planned_effects = tuple(
        PlannedEffect(
            intent.effect,
            tuple(
                Assignment(name, "set", value)
                for name, value in intent.payload.items()
                if name not in dedup_fields[intent.effect]
            ),
        )
        for intent in execution.pending_effects
    )
    return PlannedAction(
        writes=writes,
        creates=creates,
        guards=tuple(guard for _, guard in guard_pairs),
        children=tuple(execution.children),
        arguments=arguments,
        declaration=declaration,
        effects=planned_effects,
    )


def preview_result(
    *,
    linked: LinkedDeclarations,
    action: DefinitionKey,
    bound: BoundAction,
    provider: ReadEngineProvider,
    principal: Principal,
    grants: Mapping[DefinitionKey, ReadGrant],
    parameters: Mapping[str, object],
    authorize_plan: Callable[[tuple[GuardedWrite, ...], tuple[GuardedCreate, ...]], None]
    | None = None,
) -> PreviewResult:
    """Preview one Action as consumer data; never write and never raise for a refusal.

    Runs :func:`preview_action` and maps its outcome onto :class:`PreviewResult`:
    a handler business rule becomes ``rejected`` with the rule's detail, an
    authority or planning-contract refusal becomes ``denied``, and a world
    that moved during planning becomes ``stale`` with a generic detail (the
    underlying stale error names rows and transactions, which a preview must
    not leak). A successful plan is stripped to planned creates/writes with
    no key, tenant, scopes or version handle. Programming errors still raise.
    """
    try:
        plan = preview_action(
            linked=linked,
            action=action,
            bound=bound,
            provider=provider,
            principal=principal,
            grants=grants,
            parameters=parameters,
            authorize_plan=authorize_plan,
        )
    except BusinessRejected as exc:
        return PreviewResult(kind="rejected", detail=str(exc))
    except InvokeDenied as exc:
        return PreviewResult(kind="denied", detail=str(exc))
    except StalePlan:
        return PreviewResult(kind="stale", detail=_STALE_DETAIL)
    return PreviewResult(
        kind="planned",
        creates=tuple(PlannedCreate(create.resource, create.values) for create in plan.creates),
        writes=tuple(PlannedWrite(write.resource, write.changes) for write in plan.writes),
        children=plan.children,
        effects=plan.effects,
    )


__all__ = [
    "PlannedAction",
    "PlannedCreate",
    "PlannedEffect",
    "PlannedWrite",
    "PreviewKind",
    "PreviewResult",
    "preview_action",
    "preview_result",
]
