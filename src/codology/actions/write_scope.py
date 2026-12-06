"""Authorized write scope pinned from an issued row and the live read grant.

A guarded write names the tenant and scopes of the read that produced the row it
mutates, so the ``UPDATE`` predicate carries that scope instead of trusting an
earlier filtered read. When the live grant no longer covers the row's scope the
write is refused before any statement is built.
"""

from __future__ import annotations

from codology.actions.gate_support import InvokeDenied
from codology.actions.ports import Assignment, Condition, GuardedWrite
from codology.read.query import ReadGrant, VersionedRef, issued_provenance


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
    origin = issued_provenance(handle)
    if origin is None or not origin.tenant or not origin.scopes:
        raise InvokeDenied("a guarded write needs a row issued under a tenant and scope.")
    allowed = tuple(scope for scope in origin.scopes if scope in grant.scopes)
    if not allowed:
        raise InvokeDenied("the row's tenant or scope is no longer authorized.")
    return GuardedWrite(
        resource, key, version, changes, guards, tenant=origin.tenant, scopes=allowed
    )


__all__ = ["scoped_write"]
