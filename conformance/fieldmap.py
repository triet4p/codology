"""Conformance-only field map in front of a real SQLite adapter.

The shipped adapter uses a declared field name as its column name. This module
adds a fixture-level translation layer so a deployment can rename every physical
column while declarations, handlers and consumers keep using declared names. It
is conformance infrastructure, not a public codec API: ``QueryRow.values`` keeps
its existing shape and stays keyed by declared names.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType
from typing import Protocol, cast

from codology.actions.audit import AuditFact
from codology.actions.binding import SessionPlan
from codology.actions.ledger import LedgerEntry, RequestScope
from codology.actions.outbox import EffectEnvelope
from codology.actions.ports import ApplyResult, FreshnessGuard, GuardedWrite, UnitOfWork
from codology.adapters.sqlite.guarded_sql import WriteObserver
from codology.adapters.sqlite.provider import SQLiteDecisionUnit, SQLiteProvider
from codology.adapters.sqlite.storage import (
    StorageBinding,
    StorageIdentityError,
    bind_storage,
)
from codology.model.snapshot import DefinitionKey
from codology.read.mapping import ResourceBinding
from codology.read.query import (
    AllOf,
    Comparison,
    OrderBy,
    QueryPage,
    QueryPredicate,
    QueryRequest,
    QueryRow,
    ReadGrant,
    UnsupportedSecureQuery,
    VersionedRef,
    is_issued_ref,
    issued_provenance,
)

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_STORAGE_TYPE: dict[type, str] = {str: "TEXT", int: "INTEGER"}


def _identifier(value: object, label: str) -> str:
    if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
        raise MappingError(f"{label} must be a plain identifier.")
    return value


class MappingError(ValueError):
    """A fixture mapping cannot be applied safely; no row is read or written."""


class UnmappedField(MappingError):
    """A declared field has no physical column in this deployment."""


class MappingDrift(MappingError):
    """The physical schema no longer matches the fixture contract."""


class FixtureValueMismatch(MappingError):
    """A stored value violates the fixture type/null contract."""


@dataclass(frozen=True, slots=True)
class FieldMap:
    """One resource's declared field names mapped onto renamed columns."""

    identity: str
    definition_version: str
    table: str
    fields: Mapping[str, str]
    value_types: Mapping[str, type]
    nullable: frozenset[str] = frozenset()
    key_field: str = "id"
    version_field: str = "version"
    tenant_field: str = "tenant"
    scope_field: str = "scope"
    currency: str | None = None
    _reverse: Mapping[str, str] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not isinstance(cast(object, self.identity), str) or not self.identity.strip():
            raise MappingError("a field map needs a non-empty identity.")
        if (
            not isinstance(cast(object, self.definition_version), str)
            or not self.definition_version.strip()
        ):
            raise MappingError("a field map needs a non-empty definition version.")
        _identifier(self.table, "table")
        fields = dict(self.fields)
        if not fields:
            raise MappingError(f"field map for {self.identity!r} has no fields.")
        reverse: dict[str, str] = {}
        for declared, physical in fields.items():
            if not isinstance(cast(object, declared), str) or not declared.strip():
                raise MappingError("a declared field name cannot be empty.")
            _identifier(physical, "physical column")
            if physical in reverse:
                raise MappingDrift(f"two declared fields map to one column in {self.identity!r}.")
            reverse[physical] = declared
        for system in (
            self.key_field,
            self.version_field,
            self.tenant_field,
            self.scope_field,
        ):
            if system not in fields:
                raise UnmappedField(f"system field {system!r} is not mapped for {self.identity!r}.")
        types = dict(self.value_types)
        for declared, expected in types.items():
            if expected not in (str, int):
                raise MappingError(f"fixture type for {declared!r} must be str or int.")
        object.__setattr__(self, "fields", MappingProxyType(fields))
        object.__setattr__(self, "value_types", MappingProxyType(types))
        object.__setattr__(self, "_reverse", MappingProxyType(reverse))

    def physical(self, declared: str) -> str:
        """Translate a declared field to its column, failing closed when absent."""
        try:
            return self.fields[declared]
        except KeyError:
            raise UnmappedField(
                f"field {declared!r} is not mapped for {self.identity!r}."
            ) from None

    def declared(self, physical: str) -> str:
        """Translate a column back to its declared field, failing on drift."""
        try:
            return self._reverse[physical]
        except KeyError:
            raise MappingDrift(
                f"an unmapped column reached the read boundary for {self.identity!r}."
            ) from None

    @property
    def key_column(self) -> str:
        return self.physical(self.key_field)

    @property
    def version_column(self) -> str:
        return self.physical(self.version_field)

    @property
    def tenant_column(self) -> str:
        return self.physical(self.tenant_field)

    @property
    def scope_column(self) -> str:
        return self.physical(self.scope_field)

    def declared_values(self, values: Mapping[str, object]) -> dict[str, object]:
        """Return the same values under declared names, never physical names."""
        return {self.declared(name): value for name, value in values.items()}

    def check_values(self, values: Mapping[str, object]) -> None:
        """Reject NULL or wrong-typed fixture values before a page is exposed."""
        for declared, expected in self.value_types.items():
            if declared not in values:
                continue
            value = values[declared]
            if value is None:
                if declared not in self.nullable:
                    raise FixtureValueMismatch(
                        f"required field {declared!r} is NULL for {self.identity!r}."
                    )
                continue
            if isinstance(value, bool) or not isinstance(value, expected):
                raise FixtureValueMismatch(
                    f"field {declared!r} has an unexpected stored type for {self.identity!r}."
                )


def validate_schema(database: Path, maps: Sequence[FieldMap]) -> None:
    """Preflight the physical DDL before any read or write can start."""
    with closing(sqlite3.connect(database)) as connection:
        for mapping in maps:
            found = connection.execute(f"PRAGMA table_info({mapping.table})").fetchall()
            columns = {str(row[1]): str(row[2]).upper() for row in found}
            if not columns:
                raise MappingDrift(f"the fixture table for {mapping.identity!r} is absent.")
            for declared, physical in mapping.fields.items():
                storage = columns.get(physical)
                if storage is None:
                    raise MappingDrift(f"mapped field {declared!r} is absent from the fixture DDL.")
                value_type = mapping.value_types.get(declared)
                expected = _STORAGE_TYPE.get(value_type) if value_type is not None else None
                if expected is not None and storage != expected:
                    raise MappingDrift(f"mapped field {declared!r} has an unexpected storage type.")


class _Unit(UnitOfWork, Protocol):
    """The adapter unit with its ledger and outbox ports visible."""

    def lookup(self, scope: RequestScope, request_key: str) -> LedgerEntry | None: ...

    def record(self, entry: LedgerEntry) -> None: ...

    def record_effect(self, envelope: EffectEnvelope) -> bool: ...


class FieldMappedUnit:
    """A real unit of work whose guarded writes use declared field names."""

    def __init__(self, inner: UnitOfWork, maps: Mapping[str, FieldMap]) -> None:
        self._inner = cast(_Unit, inner)
        self._maps = maps

    @property
    def transaction(self) -> str:
        return self._inner.transaction

    def apply(self, write: GuardedWrite) -> ApplyResult:
        mapping = self._maps.get(write.resource)
        if mapping is None:
            raise UnmappedField(f"resource {write.resource!r} has no field mapping.")
        changes = tuple(
            replace(item, column=mapping.physical(item.column)) for item in write.changes
        )
        conditions = tuple(
            replace(item, column=mapping.physical(item.column)) for item in write.conditions
        )
        translated = replace(write, changes=changes, conditions=conditions)
        return self._inner.apply(translated)

    def check_guard(self, guard: FreshnessGuard) -> None:
        mapping = self._maps.get(guard.resource)
        if mapping is None:
            raise UnmappedField(f"resource {guard.resource!r} has no field mapping.")
        conditions = tuple(
            replace(item, column=mapping.physical(item.column)) for item in guard.conditions
        )
        checker = getattr(self._inner, "check_guard", None)
        if not callable(checker):
            raise MappingError("the wrapped unit cannot verify freshness guards.")
        checker(replace(guard, conditions=conditions))

    def lookup(self, scope: RequestScope, request_key: str) -> LedgerEntry | None:
        return self._inner.lookup(scope, request_key)

    def record(self, entry: LedgerEntry) -> None:
        self._inner.record(entry)

    def record_effect(self, envelope: EffectEnvelope) -> bool:
        return self._inner.record_effect(envelope)

    def record_audit(self, fact: AuditFact) -> None:
        record = getattr(self._inner, "record_audit", None)
        if not callable(record):
            raise MappingError("the wrapped unit cannot record audit facts.")
        record(fact)

    def commit(self) -> None:
        self._inner.commit()

    def rollback(self) -> None:
        self._inner.rollback()

    def close(self) -> None:
        self._inner.close()


class FieldMappedProvider:
    """A real SQLite provider behind a declared-name read and write boundary."""

    def __init__(
        self,
        *,
        database: Path,
        session: str,
        maps: Sequence[FieldMap],
        ledger_table: str = "request_ledger",
        decision_table: str = "approval_decisions",
        audit_table: str = "approval_audit",
        outbox_table: str = "outbox",
        effect_dedup: str | None = None,
        write_observer: WriteObserver | None = None,
    ) -> None:
        self.database = Path(database)
        validate_schema(self.database, maps)
        by_identity: dict[str, FieldMap] = {}
        for mapping in maps:
            if mapping.identity in by_identity:
                raise MappingDrift(f"resource {mapping.identity!r} is mapped twice.")
            by_identity[mapping.identity] = mapping
        self._maps = by_identity
        self.resources = {item.identity: self._logical_binding(item) for item in maps}
        self._inner = SQLiteProvider(
            self.database,
            session,
            tuple(self._physical_binding(item) for item in maps),
            ledger_table=ledger_table,
            decision_table=decision_table,
            audit_table=audit_table,
            outbox_table=outbox_table,
            effect_dedup=effect_dedup,
            write_observer=write_observer,
        )

    def storage_binding(self, definition: DefinitionKey) -> StorageBinding | None:
        """The physical table and columns behind the declared field map."""
        mapping = self._maps.get(definition.identity) if type(definition) is DefinitionKey else None
        if mapping is None or mapping.definition_version != definition.version:
            return None
        try:
            return bind_storage(
                self.database,
                table=mapping.table,
                tenant_column=mapping.tenant_column,
                key_column=mapping.key_column,
                revision_column=mapping.version_column,
            )
        except StorageIdentityError:
            return None

    def query_binding_fingerprint(self, definition: DefinitionKey) -> str | None:
        """Prove the declared field map behind one logical query."""
        mapping = self._maps.get(definition.identity) if type(definition) is DefinitionKey else None
        if mapping is None or mapping.definition_version != definition.version:
            return None
        payload = json.dumps(
            [
                [definition.identity, definition.version],
                mapping.table,
                sorted(mapping.fields.items()),
                mapping.key_column,
                mapping.version_column,
                mapping.tenant_column,
                mapping.scope_column,
                sorted(mapping.nullable),
            ],
            separators=(",", ":"),
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode()).hexdigest()

    @staticmethod
    def _properties(mapping: FieldMap) -> tuple[str, ...]:
        system = {
            mapping.key_field,
            mapping.version_field,
            mapping.tenant_field,
            mapping.scope_field,
        }
        return tuple(name for name in mapping.fields if name not in system)

    @classmethod
    def _logical_binding(cls, mapping: FieldMap) -> ResourceBinding:
        """The allow-list the engine checks, keyed by declared field names."""
        return ResourceBinding(
            mapping.identity,
            mapping.definition_version,
            mapping.table,
            cls._properties(mapping),
            key_column=mapping.key_field,
            version_column=mapping.version_field,
            tenant_column=mapping.tenant_field,
            scope_column=mapping.scope_field,
            currency=mapping.currency,
        )

    @classmethod
    def _physical_binding(cls, mapping: FieldMap) -> ResourceBinding:
        """The real adapter binding, keyed by renamed physical columns."""
        return ResourceBinding(
            mapping.identity,
            mapping.definition_version,
            mapping.table,
            tuple(mapping.physical(name) for name in cls._properties(mapping)),
            key_column=mapping.key_column,
            version_column=mapping.version_column,
            tenant_column=mapping.tenant_column,
            scope_column=mapping.scope_column,
            currency=mapping.currency,
        )

    @classmethod
    def _predicate(cls, predicate: QueryPredicate, mapping: FieldMap) -> QueryPredicate:
        if type(predicate) is Comparison:
            return Comparison(mapping.physical(predicate.field), predicate.op, predicate.value)
        if type(predicate) is AllOf:
            return AllOf(tuple(cls._predicate(part, mapping) for part in predicate.parts))
        raise UnsupportedSecureQuery(f"unsupported predicate type {type(predicate).__name__}.")

    def _row(self, row: QueryRow[object], mapping: FieldMap) -> QueryRow[object]:
        values = mapping.declared_values(row.values)
        mapping.check_values(values)
        return QueryRow.issue(
            row.definition,
            row.key,
            row.instance_version,
            values,
            provenance=issued_provenance(row),
        )

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        mapping = self._maps.get(request.definition.identity)
        if mapping is None:
            raise UnsupportedSecureQuery(f"no field mapping for {request.definition.identity!r}.")
        translated = replace(
            request,
            predicate=(
                None if request.predicate is None else self._predicate(request.predicate, mapping)
            ),
            order=OrderBy(mapping.physical(request.order.field), request.order.direction),
        )
        page = self._inner.fetch(translated)
        rows = tuple(self._row(row, mapping) for row in page.rows)
        return QueryPage(rows=rows, count=page.count, next_cursor=page.next_cursor)

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None:
        if not is_issued_ref(ref):
            return None
        mapping = self._maps.get(ref.definition.identity)
        if mapping is None or mapping.definition_version != ref.definition.version:
            raise UnsupportedSecureQuery(
                "no scoped field mapping for "
                f"{ref.definition.identity!r}@{ref.definition.version!r}."
            )
        row = self._inner.resolve(ref, grant)
        return None if row is None else self._row(row, mapping)

    def begin(self, plan: SessionPlan) -> UnitOfWork:
        return FieldMappedUnit(self._inner.begin(plan), self._maps)

    def lookup(self, scope: RequestScope, request_key: str) -> LedgerEntry | None:
        return self._inner.lookup(scope, request_key)

    def decision_unit(self) -> SQLiteDecisionUnit:
        return self._inner.decision_unit()


__all__ = [
    "FieldMap",
    "FieldMappedProvider",
    "FieldMappedUnit",
    "FixtureValueMismatch",
    "MappingDrift",
    "MappingError",
    "UnmappedField",
    "validate_schema",
]
