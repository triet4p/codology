"""Resolved objects and handler-local guarded mutation/effect registration."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import cast

from codology.actions.gate_support import InvokeDenied, WriteNotDeclared
from codology.actions.outbox import DeclaredEffect, EffectIntent, enqueue
from codology.actions.ports import Assignment, Condition
from codology.model.snapshot import DefinitionKey
from codology.money import MinorMoney
from codology.read.query import VersionedRef

_SEAL = object()


class _Stale(Exception):
    """A resolved version no longer matches the current world."""


@dataclass(frozen=True, slots=True)
class ResolvedObject[T]:
    """A row handle issued by scoped resolution; it carries no authority itself."""

    definition: DefinitionKey
    key: str
    version: int
    values: Mapping[str, object]
    _seal: object = field(repr=False, compare=False)
    _origin: object | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._seal is not _SEAL:
            raise ValueError("resolved objects are issued by the engine only.")
        object.__setattr__(self, "values", MappingProxyType(dict(self.values)))

    @property
    def ref(self) -> VersionedRef[T]:
        return cast(
            VersionedRef[T],
            VersionedRef.issue(
                self.definition,
                self.key,
                self.version,
                provenance=self._origin,
            ),
        )

    @property
    def instance_version(self) -> int:
        """The row version carried by the ref this handle came from."""
        return self.version

    def __getattr__(self, name: str) -> object:
        values = object.__getattribute__(self, "values")
        if name in values:
            return values[name]
        raise AttributeError(f"{type(self).__name__} has no field {name!r}.")


@dataclass(frozen=True, slots=True)
class _Registration:
    target: ResolvedObject[object]
    changes: tuple[Assignment, ...]
    guards: tuple[Condition, ...]


@dataclass(frozen=True, slots=True)
class _CreateRegistration:
    """One new row to insert inside the committing transaction."""

    definition: DefinitionKey
    key: str
    values: tuple[Assignment, ...]


@dataclass(slots=True)
class _CreateBatch:
    """Create registrations and their identity seed for one execution.

    An execution without a batch (approval recompute) refuses creates at
    registration instead of dropping them silently at commit time.
    """

    items: list[_CreateRegistration] = field(default_factory=lambda: list[_CreateRegistration]())
    seed: str | None = None


@dataclass(frozen=True, slots=True)
class _GuardRegistration:
    """One resolved read dependency the commit must prove still current."""

    target: ResolvedObject[object]
    guards: tuple[Condition, ...]


class ScopedUoW:
    """Mutation and effect registration only; commit and rollback stay with the engine."""

    __slots__ = (
        "_guards",
        "_allowed",
        "_columns",
        "_create_batch",
        "_effects",
        "_execution_id",
        "_pending",
        "_registrations",
        "_write_authorizer",
    )

    def __init__(
        self,
        allowed: frozenset[str],
        columns: Mapping[str, tuple[str, ...]],
        registrations: list[_Registration] | None = None,
        *,
        effects: tuple[DeclaredEffect, ...] = (),
        execution_id: str = "",
        pending: list[EffectIntent] | None = None,
        guards: list[_GuardRegistration] | None = None,
        write_authorizer: Callable[[DefinitionKey, frozenset[str]], None] | None = None,
        create_batch: _CreateBatch | None = None,
    ) -> None:
        self._allowed = allowed
        self._columns = columns
        self._registrations = [] if registrations is None else registrations
        self._effects = effects
        self._execution_id = execution_id
        self._pending = [] if pending is None else pending
        self._write_authorizer = write_authorizer
        self._guards = [] if guards is None else guards
        self._create_batch = create_batch

    def register_mutation(self, obj: object, **fields: object) -> None:
        """Register one guarded intent on a resolved object the action may write."""
        if not isinstance(obj, ResolvedObject):
            raise InvokeDenied("mutations need an object resolved by this execution.")
        expected = fields.pop("expectedVersion", None)
        if type(expected) is not int:
            raise InvokeDenied("expectedVersion must be the integer version of the object.")
        if expected != obj.version:
            raise _Stale()
        if obj.definition.identity not in self._allowed or not fields:
            raise WriteNotDeclared("the mutation is outside the declared write set.")
        mapped = self._columns.get(obj.definition.identity, ())
        if any(name not in mapped for name in fields):
            raise InvokeDenied("the mutation names a column the adapter did not map.")
        if self._write_authorizer is not None:
            self._write_authorizer(obj.definition, frozenset(fields))

        guards = tuple(
            Condition(column, "==", value)
            for column in mapped
            if (value := obj.values.get(column)) is not None
            and isinstance(value, str | int | MinorMoney)
            and not isinstance(value, bool)
        )
        changes = tuple(Assignment(name, "set", value) for name, value in fields.items())
        self._registrations.append(
            _Registration(cast(ResolvedObject[object], obj), changes, guards)
        )

    def register_guard(self, obj: object) -> None:
        """Pin one resolved read dependency for recheck at commit time.

        The engine proves inside the committing transaction that the row
        still carries this revision, tenant, scopes and mapped values; a
        source changed after the handler decision refuses the whole commit
        instead of persisting a stale derived result.
        """
        if not isinstance(obj, ResolvedObject):
            raise InvokeDenied("guards need an object resolved by this execution.")
        mapped = self._columns.get(obj.definition.identity, ())
        guards = tuple(
            Condition(column, "==", value)
            for column in mapped
            if (value := obj.values.get(column)) is not None
            and isinstance(value, str | int | MinorMoney)
            and not isinstance(value, bool)
        )
        self._guards.append(_GuardRegistration(cast(ResolvedObject[object], obj), guards))

    def register_create(
        self, definition: DefinitionKey, *, key: object = None, **fields: object
    ) -> str:
        """Register one new row for the action's declared write set.

        The row is inserted by the provider inside the committing
        transaction, at version 1, under the live grant's tenant and scope;
        an existing key or a rejected constraint refuses the whole commit.
        Without an explicit ``key`` the identity is derived from this
        execution's scoped request seed (tenant, principal, action,
        request key and intent fingerprint), so resubmitting the same
        request derives the same identity instead of minting a new one
        per attempt; a create without a seed needs an explicit key.
        """
        if self._create_batch is None:
            raise InvokeDenied("this execution does not accept create registrations.")
        if type(definition) is not DefinitionKey:
            raise InvokeDenied("creates name a definition by its DefinitionKey.")
        if definition.identity not in self._allowed or not fields:
            raise WriteNotDeclared("the create is outside the declared write set.")
        mapped = self._columns.get(definition.identity, ())
        if any(name not in mapped for name in fields):
            raise InvokeDenied("the create names a column the adapter did not map.")
        if key is None:
            if not self._create_batch.seed:
                raise InvokeDenied("a create without an explicit key needs a scoped request seed.")
            created_key = _derived_create_key(self._create_batch.seed, definition)
        elif type(key) is not str or not key.strip():
            raise InvokeDenied("a create key must be a non-empty string.")
        else:
            created_key = key
        if any(
            item.definition.identity == definition.identity and item.key == created_key
            for item in self._create_batch.items
        ):
            raise InvokeDenied("the same new row is already registered in this execution.")
        if self._write_authorizer is not None:
            self._write_authorizer(definition, frozenset(fields))
        values = tuple(Assignment(name, "set", value) for name, value in fields.items())
        self._create_batch.items.append(_CreateRegistration(definition, created_key, values))
        return created_key

    @property
    def create_registrations(self) -> tuple[_CreateRegistration, ...]:
        if self._create_batch is None:
            return ()
        return tuple(self._create_batch.items)

    @property
    def guard_registrations(self) -> tuple[_GuardRegistration, ...]:
        return tuple(self._guards)

    @property
    def registrations(self) -> tuple[_Registration, ...]:
        return tuple(self._registrations)

    def enqueue_effect(self, effect: object, *, payload: object) -> None:
        """Register one declared effect as a typed snapshot, never as a send."""
        intent = enqueue(self._effects, effect, payload, self._execution_id)
        self._pending.append(intent)


def _derived_create_key(seed: str, definition: DefinitionKey) -> str:
    """Map one scoped request seed to the identity of its created row."""
    material = f"{seed}\x00{definition.identity}\x00{definition.version}".encode()
    return hashlib.sha256(material).hexdigest()[:32]
