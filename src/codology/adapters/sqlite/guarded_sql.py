"""Guarded write construction shared by the transaction adapters.

The builders own no connection and no authority: they turn one ``GuardedWrite``
or ``GuardedCreate`` and its resource mapping into the exact statement a driver
executes. The tenant and scope predicate is mandatory here, so every adapter
that builds writes through it refuses an unscoped write instead of narrowing
to key and revision, or to an unscoped insert.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from codology.actions.ports import CompareOp, FreshnessGuard, GuardedCreate, GuardedWrite

_COMPARE_SQL: dict[CompareOp, str] = {
    "==": "=",
    "!=": "!=",
    ">": ">",
    ">=": ">=",
    "<": "<",
    "<=": "<=",
}


class UnscopedWrite(ValueError):
    """A guarded write has no authorized tenant/scope predicate; nothing commits.

    The adapter refuses such a write instead of falling back to a key/version
    predicate: a row read under one scope must never be mutable through a
    statement that does not name that scope. The commit boundary rolls the unit
    back before anything becomes durable.
    """


@dataclass(frozen=True, slots=True)
class WriteStatement:
    """One guarded write statement exactly as the driver receives it.

    ``parameters`` are the bind values of ``statement``, including the
    authorized tenant and scope. This is an observation seam for conformance
    evidence, never authority: a consumer cannot build or replay it.
    """

    resource: str
    key: str
    transaction: str
    statement: str
    parameters: tuple[object, ...]


type WriteObserver = Callable[[WriteStatement], None]


class WriteMapping(Protocol):
    """The mapped columns the statement builder needs from a resource binding."""

    @property
    def identity(self) -> str: ...

    @property
    def table(self) -> str: ...

    @property
    def key_column(self) -> str: ...

    @property
    def version_column(self) -> str: ...

    @property
    def tenant_column(self) -> str | None: ...

    @property
    def scope_column(self) -> str | None: ...


def build_guarded_update(
    binding: WriteMapping,
    write: GuardedWrite,
    encode: Callable[[object], object],
) -> tuple[str, tuple[object, ...]]:
    """Build the one guarded ``UPDATE`` for a resource mapping.

    The predicate always names the key, the expected revision, the authorized
    tenant and the authorized scopes beside the handler's business guards, so a
    matching row cannot be reached through a stale or foreign scope.
    """
    if binding.tenant_column is None or binding.scope_column is None:
        raise UnscopedWrite(f"resource {binding.identity!r} has no tenant/scope write mapping.")
    if write.tenant is None or not write.scopes:
        raise UnscopedWrite(
            f"the guarded write to {binding.identity!r} carries no authorized tenant/scope."
        )

    assignments: list[str] = []
    parameters: list[object] = []
    for change in write.changes:
        if change.op == "add":
            assignments.append(f"{change.column} = {change.column} + ?")
        else:
            assignments.append(f"{change.column} = ?")
        parameters.append(encode(change.value))
    assignments.append(f"{binding.version_column} = {binding.version_column} + 1")

    predicates = [f"{binding.key_column} = ?", f"{binding.version_column} = ?"]
    parameters.extend([write.key, write.expected_version])
    predicates.append(f"{binding.tenant_column} = ?")
    parameters.append(write.tenant)
    placeholders = ", ".join("?" for _ in write.scopes)
    predicates.append(f"{binding.scope_column} IN ({placeholders})")
    parameters.extend(write.scopes)
    for condition in write.conditions:
        predicates.append(f"{condition.column} {_COMPARE_SQL[condition.op]} ?")
        parameters.append(encode(condition.value))

    statement = (
        f"UPDATE {binding.table} SET {', '.join(assignments)} WHERE {' AND '.join(predicates)}"
    )
    return statement, tuple(parameters)


def build_guarded_insert(
    binding: WriteMapping,
    create: GuardedCreate,
    encode: Callable[[object], object],
) -> tuple[str, tuple[object, ...]]:
    """Build the one guarded ``INSERT`` for a resource mapping.

    The row is born at version 1 under the authorized tenant and the first
    authorized scope, beside its key; there is no prior row for a predicate
    to match, so the database primary key is the existence guard and any
    constraint rejection refuses the insert before anything is applied.
    """
    if binding.tenant_column is None or binding.scope_column is None:
        raise UnscopedWrite(f"resource {binding.identity!r} has no tenant/scope write mapping.")
    if create.tenant is None or not create.scopes:
        raise UnscopedWrite(
            f"the guarded create to {binding.identity!r} carries no authorized tenant/scope."
        )
    structural = {
        binding.key_column,
        binding.version_column,
        binding.tenant_column,
        binding.scope_column,
    }
    for assignment in create.values:
        if assignment.column in structural:
            raise ValueError(
                f"column {assignment.column!r} is structural and cannot be "
                f"assigned by a create to {binding.identity!r}."
            )
    columns = [
        binding.key_column,
        binding.tenant_column,
        binding.scope_column,
        binding.version_column,
        *(assignment.column for assignment in create.values),
    ]
    parameters: list[object] = [create.key, create.tenant, create.scopes[0], 1]
    parameters.extend(encode(assignment.value) for assignment in create.values)
    placeholders = ", ".join("?" for _ in columns)
    statement = f"INSERT INTO {binding.table} ({', '.join(columns)}) VALUES ({placeholders})"
    return statement, tuple(parameters)


def build_guard_select(
    binding: WriteMapping,
    guard: FreshnessGuard,
    encode: Callable[[object], object],
) -> tuple[str, tuple[object, ...]]:
    """Build the one freshness SELECT for a resource mapping.

    The predicate always names the key, the expected revision, the
    authorized tenant and scopes beside the pinned business values, so a
    row changed by another writer after the handler decision cannot pass
    as current. An unscoped guard refuses like an unscoped write.
    """
    if binding.tenant_column is None or binding.scope_column is None:
        raise UnscopedWrite(f"resource {binding.identity!r} has no tenant/scope write mapping.")
    if guard.tenant is None or not guard.scopes:
        raise UnscopedWrite(
            f"the freshness guard to {binding.identity!r} carries no authorized tenant/scope."
        )
    predicates = [f"{binding.key_column} = ?", f"{binding.version_column} = ?"]
    parameters: list[object] = [guard.key, guard.expected_version]
    predicates.append(f"{binding.tenant_column} = ?")
    parameters.append(guard.tenant)
    placeholders = ", ".join("?" for _ in guard.scopes)
    predicates.append(f"{binding.scope_column} IN ({placeholders})")
    parameters.extend(guard.scopes)
    for condition in guard.conditions:
        predicates.append(f"{condition.column} {_COMPARE_SQL[condition.op]} ?")
        parameters.append(encode(condition.value))
    statement = f"SELECT 1 FROM {binding.table} WHERE {' AND '.join(predicates)}"
    return statement, tuple(parameters)


__all__ = [
    "UnscopedWrite",
    "WriteMapping",
    "WriteObserver",
    "WriteStatement",
    "build_guard_select",
    "build_guarded_insert",
    "build_guarded_update",
]
