"""Authorized write scope pinned from an issued row and the live read grant.

A guarded write names the tenant and scopes of the read that produced the row it
mutates, so the ``UPDATE`` predicate carries that scope instead of trusting an
earlier filtered read. When the live grant no longer covers the row's scope the
write is refused before any statement is built. A guarded create has no issued
row to take provenance from, so its tenant and scopes are pinned from the live
grant for the definition being created instead.
"""

from __future__ import annotations

from collections.abc import Mapping

from codology.actions.binding import BoundAction
from codology.actions.gate_support import InvokeDenied, WriteNotDeclared, bound_session
from codology.actions.ledger import RequestScope
from codology.actions.ports import (
    Assignment,
    Condition,
    GuardedCreate,
    GuardedWrite,
    ScopedEngineProvider,
)
from codology.actions.uow_context import (
    _SEAL,  # pyright: ignore[reportPrivateUsage]
    ResolvedObject,
    _CreateBatch,  # pyright: ignore[reportPrivateUsage]
    _Registration,  # pyright: ignore[reportPrivateUsage]
    _Stale,  # pyright: ignore[reportPrivateUsage]
)
from codology.model.snapshot import DefinitionKey
from codology.read.query import (
    Principal,
    ReadGrant,
    VersionedRef,
    authorize_read,
    issued_provenance,
)


def scoped_tenant_scope(
    handle: VersionedRef[object], grant: ReadGrant
) -> tuple[str, tuple[str, ...]]:
    """Return the authorized tenant and scopes a handle may act under.

    The intersection is taken against the live grant, so a row whose scope
    the grant no longer covers refuses before any statement is built.
    """
    origin = issued_provenance(handle)
    if origin is None or not origin.tenant or not origin.scopes:
        raise InvokeDenied("a guarded write needs a row issued under a tenant and scope.")
    allowed = tuple(scope for scope in origin.scopes if scope in grant.scopes)
    if not allowed:
        raise InvokeDenied("the row's tenant or scope is no longer authorized.")
    return origin.tenant, allowed


def scoped_write(
    resource: str,
    key: str,
    version: int,
    changes: tuple[Assignment, ...],
    guards: tuple[Condition, ...],
    handle: VersionedRef[object],
    grant: ReadGrant,
) -> GuardedWrite:
    """Build one guarded write pinned to the handle's authorized tenant/scope."""
    tenant, allowed = scoped_tenant_scope(handle, grant)
    return GuardedWrite(resource, key, version, changes, guards, tenant=tenant, scopes=allowed)


def scoped_create(
    definition: DefinitionKey,
    key: str,
    values: tuple[Assignment, ...],
    grant: ReadGrant,
) -> GuardedCreate:
    """Build one guarded create pinned to the live grant's tenant and scopes.

    A new row has no issued handle to take provenance from, so the live
    grant itself is the authority: its tenant and scopes name the row, with
    the first scope in sorted order as the inserted row's scope.
    """
    return GuardedCreate(
        definition.identity,
        key,
        values,
        tenant=grant.tenant,
        scopes=tuple(sorted(grant.scopes)),
    )


def create_batch_for(
    scope: RequestScope | None,
    request_key: str | None,
    fingerprint: str | None,
    action_version: str,
) -> _CreateBatch:
    """Seed one execution's create batch from its scoped request identity.

    Without a scoped request key and intent fingerprint there is no stable
    seed, so derived create identities are unavailable and a handler must
    name its keys explicitly.
    """
    if scope is None or request_key is None or fingerprint is None:
        return _CreateBatch()
    seed = "\x00".join(
        (scope.tenant, scope.principal, scope.action, action_version, request_key, fingerprint)
    )
    return _CreateBatch(seed=seed)


def plan_creates(
    batch: _CreateBatch | None,
    bound: BoundAction,
    provider: ScopedEngineProvider,
    principal: Principal,
    grants: Mapping[DefinitionKey, ReadGrant],
) -> tuple[GuardedCreate, ...]:
    """Pin each registered create to the live grant for its definition, or refuse it."""
    if batch is None:
        return ()
    bound_writes = {item.identity for item in bound_session(bound).writes}
    writes: list[GuardedCreate] = []
    for create in batch.items:
        grant = grants.get(create.definition)
        if grant is None:
            raise InvokeDenied("no current read grant covers a create target.")
        authorize_read(principal, grant, create.definition)
        if create.definition.identity not in provider.resources:
            raise InvokeDenied("a create target has no adapter mapping.")
        if create.definition.identity not in bound_writes:
            raise WriteNotDeclared("the create is not enlisted in the bound session.")
        writes.append(scoped_create(create.definition, create.key, create.values, grant))
    return tuple(writes)


def resolve_scoped(
    provider: ScopedEngineProvider,
    principal: Principal,
    grants: Mapping[DefinitionKey, ReadGrant],
    ref: VersionedRef[object],
    *,
    allow_version_change: bool = False,
) -> ResolvedObject[object]:
    """Resolve one issued ref under the live grants, or refuse the invoke."""
    grant = grants.get(ref.definition)
    if grant is None:
        raise InvokeDenied("no current read grant covers this ref's definition.")
    authorize_read(principal, grant, ref.definition)
    row = provider.resolve(ref, grant)
    if row is None:
        raise InvokeDenied("the ref is outside the current tenant or scope.")
    if row.instance_version != ref.instance_version and not allow_version_change:
        raise _Stale()
    return ResolvedObject(
        row.definition,
        row.key,
        row.instance_version,
        row.values,
        _SEAL,
        issued_provenance(row),
    )


def guarded_writes(
    registrations: tuple[_Registration, ...],
    bound: BoundAction,
    provider: ScopedEngineProvider,
    principal: Principal,
    grants: Mapping[DefinitionKey, ReadGrant],
) -> tuple[GuardedWrite, ...]:
    """Re-resolve each registration and turn it into a scoped guarded write."""
    bound_writes = {item.identity for item in bound_session(bound).writes}
    writes: list[GuardedWrite] = []
    for registration in registrations:
        target = registration.target
        _ = resolve_scoped(provider, principal, grants, target.ref)
        if target.definition.identity not in bound_writes:
            raise WriteNotDeclared("the write is not enlisted in the bound session.")
        writes.append(
            scoped_write(
                target.definition.identity,
                target.key,
                target.version,
                registration.changes,
                registration.guards,
                target.ref,
                grants[target.definition],
            )
        )
    return tuple(writes)


__all__ = [
    "create_batch_for",
    "guarded_writes",
    "plan_creates",
    "resolve_scoped",
    "scoped_create",
    "scoped_tenant_scope",
    "scoped_write",
]
