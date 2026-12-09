"""Commit-time freshness guards for handler read dependencies.

A handler may pin a resolved read dependency whose revision, tenant,
scopes and mapped values its decision used. The engine converts each pin
to a ``FreshnessGuard`` under the live read grant and proves it on the
committing transaction's own connection, beside the business writes, the
ledger entry and any outbox intents. A source changed after the handler
decision, a missing or mismapped source, or a source proven in a different
file than the bound writes refuses the whole commit; no partial mutation
is applied.

There is no resolve-based fallback: re-resolving through a separate
connection before commit would leave a window in which a concurrent
writer could still change the source unobserved, so it is never treated
as freshness proof. A unit without a ``check_guard`` port cannot enlist
the guard in its transaction and refuses the commit outright.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import cast

from codology.actions.binding import BoundAction
from codology.actions.gate_support import InvokeDenied, bound_session
from codology.actions.ports import FreshnessGuard, TransactionUnavailable
from codology.actions.uow_context import _GuardRegistration  # pyright: ignore[reportPrivateUsage]
from codology.actions.write_scope import scoped_tenant_scope
from codology.model.snapshot import DefinitionKey
from codology.read.query import Principal, ReadGrant, authorize_read

type GuardRegistrationList = list[_GuardRegistration]
type GuardRegistrations = tuple[_GuardRegistration, ...]


def freshness_guards(
    registrations: tuple[_GuardRegistration, ...],
    bound: BoundAction,
    provider: object,
    principal: Principal,
    grants: Mapping[DefinitionKey, ReadGrant],
) -> tuple[tuple[_GuardRegistration, FreshnessGuard], ...]:
    """Convert guard registrations to scoped guards under the live grants.

    Every pinned row must still be readable under the principal's current
    grant, present in the provider's resource mapping, and — when the
    provider proves a storage binding — proven in the same file as every
    bound write. Anything else refuses before the transaction commits.
    """
    pairs: list[tuple[_GuardRegistration, FreshnessGuard]] = []
    session_writes = bound_session(bound).writes if registrations else ()
    resources = getattr(provider, "resources", None)
    storage_lookup = getattr(provider, "storage_binding", None)
    write_identities: list[object] = []
    if callable(storage_lookup):
        for write_definition in session_writes:
            binding = storage_lookup(write_definition)
            write_identities.append(getattr(binding, "identity", None))
    for registration in registrations:
        target = registration.target
        grant = grants.get(target.definition)
        if grant is None:
            raise InvokeDenied("no current read grant covers a freshness guard.")
        authorize_read(principal, grant, target.definition)
        if resources is not None and target.definition.identity not in resources:
            raise InvokeDenied("a freshness guard source has no adapter mapping.")
        tenant, scopes = scoped_tenant_scope(target.ref, grant)
        if callable(storage_lookup):
            binding = storage_lookup(target.definition)
            identity = getattr(binding, "identity", None)
            if identity is None:
                raise InvokeDenied("a freshness guard source has no proven storage binding.")
            if any(written is not None and written != identity for written in write_identities):
                raise InvokeDenied("a freshness guard source is not in the bound file.")
        guard = FreshnessGuard(
            target.definition.identity,
            target.key,
            target.version,
            registration.guards,
            tenant=tenant,
            scopes=scopes,
        )
        pairs.append((registration, guard))
    return tuple(pairs)


def verify_freshness_guards(
    pairs: tuple[tuple[_GuardRegistration, FreshnessGuard], ...],
    unit: object,
) -> None:
    """Prove every guard on the committing unit's own transaction.

    A unit without a ``check_guard`` port cannot enlist the guard in the
    transaction that will commit, so the commit refuses outright instead
    of accepting a freshness claim made outside that transaction.
    """
    if not pairs:
        return
    checker = getattr(unit, "check_guard", None)
    if not callable(checker):
        raise TransactionUnavailable("the transaction cannot verify freshness guards.")
    prove = cast(Callable[[FreshnessGuard], None], checker)
    for _, guard in pairs:
        prove(guard)


__all__ = ["freshness_guards", "verify_freshness_guards"]
