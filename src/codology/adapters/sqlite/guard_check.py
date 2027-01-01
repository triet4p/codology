"""In-transaction freshness guard checks shared by the SQLite units.

The engine proves a handler's pinned read dependencies on the connection
that will commit. These helpers run that proof for the plain SQLite unit
and for the codec-typed wrapper: both execute the guard predicate on the
open transaction and raise ``StalePlan`` when the guarded row no longer
matches its pinned key, revision, tenant, scopes and values.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Protocol, cast

from codology.actions.ledger import DuplicateRequest
from codology.actions.ports import (
    ApplyResult,
    Assignment,
    Condition,
    FreshnessGuard,
    GuardedCreate,
    StalePlan,
    TransactionUnavailable,
    UnitOfWork,
)
from codology.adapters.sqlite.guarded_sql import (
    WriteObserver,
    WriteStatement,
    build_guard_select,
    build_guarded_insert,
)
from codology.adapters.value_codec import (
    _UNKNOWN_FIELD,  # pyright: ignore[reportPrivateUsage]
    ValueCodec,
)
from codology.read.mapping import ResourceBinding
from codology.read.schema import FieldValueRejected


class UnknownResource(ValueError):
    """No adapter mapping exists for a required resource."""


class InvalidColumn(ValueError):
    """A write names a column the resource mapping did not declare."""


class ConstraintViolation(ValueError):
    """A database constraint rejected a guarded write; the unit changes nothing.

    Foreign-key, unique, not-null or check constraints owned by the host DDL are
    enforced by the database. The engine commit boundary rolls the whole unit
    back before any ledger or outbox record can commit, so this error never
    reports a partial write.
    """


_LEDGER_KEY_VIOLATIONS = frozenset(
    {sqlite3.SQLITE_CONSTRAINT_PRIMARYKEY, sqlite3.SQLITE_CONSTRAINT_UNIQUE}
)


def ledger_claim_failure(exc: sqlite3.Error, request_key: str) -> Exception:
    """Classify one rejected ledger claim by what the database actually rejected.

    Only a real primary-key or unique violation on the scoped claim is a
    duplicate request key; a host trigger, check or foreign-key rejection is a
    constraint violation, and an operational failure stays a transaction
    failure.
    """
    if isinstance(exc, sqlite3.IntegrityError):
        if exc.sqlite_errorcode in _LEDGER_KEY_VIOLATIONS:
            return DuplicateRequest(f"request key {request_key!r} is already claimed.")
        return ConstraintViolation("a database constraint rejected the ledger claim.")
    return TransactionUnavailable(f"ledger claim failed before commit: {exc}")


def verify_sqlite_guard(
    connection: sqlite3.Connection,
    resources: Mapping[str, ResourceBinding],
    guard: FreshnessGuard,
    encode: Callable[[object, ResourceBinding], object],
    transaction: str,
) -> None:
    """Run one guard predicate on an open SQLite transaction."""
    binding = resources.get(guard.resource)
    if binding is None:
        raise TransactionUnavailable(f"no adapter mapping for resource {guard.resource!r}.")
    allowed = set(binding.columns)
    for condition in guard.conditions:
        if condition.column not in allowed:
            raise TransactionUnavailable(
                f"column {condition.column!r} is not mapped for resource {binding.identity!r}."
            )
    statement, bound = build_guard_select(binding, guard, lambda value: encode(value, binding))
    try:
        found = connection.execute(statement, bound).fetchone()
    except sqlite3.OperationalError as exc:
        raise TransactionUnavailable(f"guard check failed before commit: {exc}") from exc
    if found is None:
        raise StalePlan(guard.resource, guard.key, guard.expected_version, 0, transaction)


class SQLiteGuardCheck(Protocol):
    """The unit surface the in-transaction guard check executes against."""

    _connection: sqlite3.Connection
    _resources: Mapping[str, ResourceBinding]
    _transaction: str
    _guard_encode: Callable[[object, ResourceBinding], object]
    _observer: WriteObserver | None

    def _require_open(self) -> None: ...

    def create(self, create: GuardedCreate) -> ApplyResult:
        """Run one guarded ``INSERT`` at version 1; a conflict changes nothing."""
        self._require_open()
        binding = self._resources.get(create.resource)
        if binding is None:
            raise UnknownResource(f"no adapter mapping for resource {create.resource!r}.")
        allowed = set(binding.columns)
        for column in (item.column for item in create.values):
            if column not in allowed:
                raise InvalidColumn(
                    f"column {column!r} is not mapped for resource {binding.identity!r}."
                )
        statement, bound = build_guarded_insert(
            binding, create, lambda value: self._guard_encode(value, binding)
        )
        if self._observer is not None:
            self._observer(
                WriteStatement(create.resource, create.key, self._transaction, statement, bound)
            )
        try:
            cursor = self._connection.execute(statement, bound)
        except sqlite3.IntegrityError as exc:
            raise ConstraintViolation(
                f"a database constraint rejected the guarded create to {binding.identity!r}."
            ) from exc
        except sqlite3.OperationalError as exc:
            raise TransactionUnavailable(f"guarded create failed before commit: {exc}") from exc
        result = ApplyResult(
            resource=create.resource,
            key=create.key,
            rowcount=cursor.rowcount,
            transaction=self._transaction,
        )
        if cursor.rowcount != 1:
            raise StalePlan(create.resource, create.key, 0, cursor.rowcount, self._transaction)
        return result

    def check_guard(self, guard: FreshnessGuard) -> None:
        """Prove one guarded row still matches on this transaction."""
        self._require_open()
        verify_sqlite_guard(
            self._connection, self._resources, guard, self._guard_encode, self._transaction
        )


def verify_typed_guard(
    inner: object,
    codecs: Mapping[str, ValueCodec],
    physical_fields: frozenset[str],
    guard: FreshnessGuard,
    physical_column: Callable[[ValueCodec, str], str],
) -> None:
    """Encode one guard through the bound codecs and delegate the check."""
    codec = codecs.get(guard.resource)
    if codec is None:
        raise FieldValueRejected(_UNKNOWN_FIELD)
    conditions: list[Condition] = []
    for condition in guard.conditions:
        if condition.column in codec.fields:
            encoded = Condition(
                condition.column,
                condition.op,
                codec.encode_value(condition.column, condition.value),
            )
        elif condition.column in codec.passthrough:
            encoded = condition
        else:
            raise FieldValueRejected(_UNKNOWN_FIELD)
        if guard.resource in physical_fields:
            encoded = replace(encoded, column=physical_column(codec, encoded.column))
        conditions.append(encoded)
    checker = getattr(inner, "check_guard", None)
    if not callable(checker):
        raise TransactionUnavailable("the wrapped transaction cannot verify freshness guards.")
    checker(replace(guard, conditions=tuple(conditions)))


class TypedGuardCheck(Protocol):
    """The wrapper surface the codec-typed guard check executes against."""

    _inner: UnitOfWork
    _codecs: Mapping[str, ValueCodec]
    _physical_query_fields: frozenset[str]
    _physical_column: Callable[[ValueCodec, str], str]

    def check_guard(self, guard: FreshnessGuard) -> None:
        """Prove one guarded row still matches through the bound codecs."""
        verify_typed_guard(
            self._inner, self._codecs, self._physical_query_fields, guard, self._physical_column
        )

    def create(self, create: GuardedCreate) -> ApplyResult:
        """Insert one guarded row through the bound codecs on the inner unit."""
        codec = self._codecs.get(create.resource)
        if codec is None:
            raise FieldValueRejected(_UNKNOWN_FIELD)
        creator = getattr(self._inner, "create", None)
        if not callable(creator):
            raise TransactionUnavailable("the wrapped transaction cannot apply guarded creates.")
        physical = create.resource in self._physical_query_fields
        encoded = replace(
            create,
            values=tuple(
                Assignment(
                    self._physical_column(codec, item.column) if physical else item.column,
                    "set",
                    codec.encode_value(item.column, item.value),
                )
                for item in create.values
            ),
        )
        return cast(ApplyResult, creator(encoded))


__all__ = [
    "ConstraintViolation",
    "InvalidColumn",
    "SQLiteGuardCheck",
    "TypedGuardCheck",
    "UnknownResource",
    "verify_sqlite_guard",
    "verify_typed_guard",
]
