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
requester must hold the action's invoke permission, the declaration must
carry no approval (previewing one must neither bypass nor mint an approval
wait) and no effects (an effect's meaning is completed by publication at
commit, which a preview cannot represent). Child calls keep the engine's
own restrictions during planning.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import cast

from codology.actions.binding import BoundAction
from codology.actions.engine import _effects_for, _plan_execution  # pyright: ignore[reportPrivateUsage]
from codology.actions.freshness import freshness_guards
from codology.actions.gate_support import InvokeDenied, linked_action
from codology.actions.ledger import canonicalize
from codology.actions.ports import (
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
    if declaration.effects:
        raise InvokeDenied("an effect-declaring action is outside the preview planning contract.")
    effects = _effects_for(declaration, linked, bound)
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
    if authorize_plan is not None:
        try:
            authorize_plan(writes, creates)
        except PermissionError:
            raise InvokeDenied("the plan authority refused this plan.") from None
    return PlannedAction(
        writes=writes,
        creates=creates,
        guards=tuple(guard for _, guard in guard_pairs),
        children=tuple(execution.children),
        arguments=arguments,
        declaration=declaration,
    )


__all__ = [
    "PlannedAction",
    "preview_action",
]
