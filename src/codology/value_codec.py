"""Typed value codec at a configured provider's read and write boundary.

The host binds every field explicitly: one exact definition version, one codec
revision, one exact Python type, one physical column and one storage profile.
Nothing is inferred from annotations, names, SQL types or row data; no value is
coerced, rounded or converted between units. Native values keep their Python
type, ``None`` means SQL NULL only on a nullable field, and the same declared
validator is applied before encode and after decode.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType
from typing import Protocol, cast

from codology.binding import SessionPlan
from codology.ledger import LedgerEntry, RequestScope
from codology.ports import ApplyResult, Assignment, Condition, GuardedWrite, UnitOfWork
from codology.query import (
    AllOf,
    Comparison,
    QueryPage,
    QueryPredicate,
    QueryRequest,
    QueryRow,
    ReadGrant,
    UnsupportedSecureQuery,
    VersionedRef,
    issued_provenance,
)
from codology.schema import FieldSpec, FieldValueRejected, LogicalSchema, SchemaError
from codology.snapshot import DefinitionKey

CODEC_REVISION = 1

_I64_MIN = -(2**63)
_I64_MAX = 2**63 - 1
_IDENTIFIER = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")

_BAD_INPUT_TYPE = "a typed input has the wrong Python type."
_BAD_STORED_TYPE = "a stored value has an unexpected physical type."
_NULL_INPUT = "a typed input is NULL where the field is not nullable."
_NULL_STORED = "a stored value is NULL where the field is not nullable."
_UNSAFE_TEXT = "a typed string is not a valid Unicode scalar sequence."
_OVERFLOW = "a typed integer is outside the pinned signed 64-bit range."
_BAD_BOOL = "a stored boolean is not the pinned representation."
_BAD_INPUT_VALUE = "a typed input violates its declared contract."
_BAD_STORED_VALUE = "a stored value violates its declared contract."
_UNKNOWN_FIELD = "the field has no pinned codec."
_MISSING_REQUIRED = "a required typed field is missing."
_PHYSICAL_NAME = "a physical column name reached the typed boundary."


class CodecBindingError(SchemaError):
    """Trusted-host binding, revision or DDL drift; no read or write may start."""


class LogicalType(StrEnum):
    """Exact Python types a bound field may carry."""

    TEXT = "str"
    INTEGER = "int"
    BOOLEAN = "bool"


class StorageProfile(StrEnum):
    """Pinned physical representation of a logical field."""

    SQLITE = "sqlite"
    POSTGRESQL = "postgres"


_SQLITE_STORAGE: dict[LogicalType, str] = {
    LogicalType.TEXT: "TEXT",
    LogicalType.INTEGER: "INTEGER",
    LogicalType.BOOLEAN: "INTEGER",
}


def _name(value: object, label: str) -> str:
    if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
        raise CodecBindingError(f"{label} must be a plain identifier.")
    return value


def _accepts(validator: Callable[[object], bool], value: object) -> bool:
    try:
        return validator(value) is True
    except Exception:
        return False


def _is_scalar_text(value: str) -> bool:
    """A Python string is strict UTF-8 scalar text: no NUL and no lone surrogate."""
    return "\x00" not in value and not any(
        0xD800 <= ord(character) <= 0xDFFF for character in value
    )


@dataclass(frozen=True, slots=True)
class FieldCodec:
    """One field's pinned type, nullability and reusable domain validator."""

    name: str
    logical_type: LogicalType
    validator: Callable[[object], bool]
    required: bool
    nullable: bool

    def __post_init__(self) -> None:
        _name(self.name, "codec field")
        if type(self.logical_type) is not LogicalType:
            raise CodecBindingError("a codec field needs an exact logical type.")
        if not callable(self.validator):
            raise CodecBindingError("a codec field needs a callable validator.")
        if type(self.required) is not bool or type(self.nullable) is not bool:
            raise CodecBindingError("required and nullable must be booleans.")

    def encode(self, value: object, storage: StorageProfile) -> object:
        """Validate a logical input, then produce its exact physical value."""
        if value is None:
            if not self.nullable:
                raise FieldValueRejected(_NULL_INPUT)
            return None
        logical = self._checked(value, storage, incoming=True)
        if not _accepts(self.validator, logical):
            raise FieldValueRejected(_BAD_INPUT_VALUE)
        return self._physical(logical, storage)

    def decode(self, physical: object, storage: StorageProfile) -> object:
        """Validate a driver value, then return the exact logical Python value."""
        if physical is None:
            if not self.nullable:
                raise FieldValueRejected(_NULL_STORED)
            return None
        logical = self._checked(physical, storage, incoming=False)
        if not _accepts(self.validator, logical):
            raise FieldValueRejected(_BAD_STORED_VALUE)
        return logical

    def _checked(self, value: object, storage: StorageProfile, *, incoming: bool) -> object:
        wrong = _BAD_INPUT_TYPE if incoming else _BAD_STORED_TYPE
        if self.logical_type is LogicalType.TEXT:
            if type(value) is not str:
                raise FieldValueRejected(wrong)
            if not _is_scalar_text(value):
                raise FieldValueRejected(_UNSAFE_TEXT if incoming else wrong)
            return value
        if self.logical_type is LogicalType.INTEGER:
            if type(value) is not int:
                raise FieldValueRejected(wrong)
            if not _I64_MIN <= value <= _I64_MAX:
                raise FieldValueRejected(_OVERFLOW if incoming else wrong)
            return value
        if incoming:
            if type(value) is not bool:
                raise FieldValueRejected(_BAD_INPUT_TYPE)
            return value
        if storage is StorageProfile.SQLITE:
            if type(value) is not int or value not in (0, 1):
                raise FieldValueRejected(_BAD_BOOL)
            return value == 1
        if storage is StorageProfile.POSTGRESQL:
            if type(value) is not bool:
                raise FieldValueRejected(_BAD_BOOL)
            return value
        raise FieldValueRejected(_BAD_BOOL)

    def _physical(self, logical: object, storage: StorageProfile) -> object:
        if self.logical_type is LogicalType.BOOLEAN and storage is StorageProfile.SQLITE:
            return int(cast(bool, logical))
        return logical


@dataclass(frozen=True, slots=True)
class ValueCodec:
    """An immutable codec binding for one exact definition version."""

    definition: DefinitionKey
    revision: int
    storage: StorageProfile
    table: str
    fields: Mapping[str, FieldCodec]
    columns: Mapping[str, str]
    passthrough: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if type(self.definition) is not DefinitionKey:
            raise CodecBindingError("a codec needs a version-explicit definition.")
        if type(self.revision) is not int or self.revision != CODEC_REVISION:
            raise CodecBindingError("an unsupported codec revision was bound.")
        if type(self.storage) is not StorageProfile:
            raise CodecBindingError("a codec needs an exact storage profile.")
        _name(self.table, "codec table")
        fields = dict(self.fields)
        if not fields:
            raise CodecBindingError("a codec needs at least one field.")
        for name, codec in fields.items():
            _name(name, "codec field")
            if type(codec) is not FieldCodec or codec.name != name:
                raise CodecBindingError("a codec field does not match its name.")
        columns = dict(self.columns)
        if set(columns) != set(fields):
            raise CodecBindingError("codec fields and physical columns must match exactly.")
        physical = [_name(columns[name], "codec column") for name in fields]
        if len(set(physical)) != len(physical):
            raise CodecBindingError("two codec fields map to one physical column.")
        passthrough = frozenset(self.passthrough)
        if passthrough & set(fields):
            raise CodecBindingError("a passthrough field has a codec.")
        for name in passthrough:
            _name(name, "passthrough field")
        object.__setattr__(self, "fields", MappingProxyType(fields))
        object.__setattr__(self, "columns", MappingProxyType(columns))
        object.__setattr__(self, "passthrough", passthrough)

    @classmethod
    def bind(
        cls,
        schema: LogicalSchema,
        *,
        types: Mapping[str, LogicalType],
        columns: Mapping[str, str],
        table: str,
        storage: StorageProfile = StorageProfile.SQLITE,
        revision: int = CODEC_REVISION,
        passthrough: Sequence[str] = (),
    ) -> ValueCodec:
        """Bind declared fields to exact types; reuse each ``FieldSpec`` validator."""
        if type(schema) is not LogicalSchema:
            raise CodecBindingError("a codec must be bound from a logical schema.")
        declared = dict(types)
        if not declared:
            raise CodecBindingError("a codec needs at least one typed field.")
        fields: dict[str, FieldCodec] = {}
        for name, logical_type in declared.items():
            spec = schema.fields.get(name)
            if type(spec) is not FieldSpec or type(logical_type) is not LogicalType:
                raise CodecBindingError("a typed field must match a declared FieldSpec.")
            fields[name] = FieldCodec(
                name, logical_type, spec.accepts, spec.required, spec.nullable
            )
        return cls(
            schema.definition,
            revision,
            storage,
            table,
            fields,
            columns,
            frozenset(passthrough),
        )

    def codec_for(self, name: str) -> FieldCodec:
        codec = self.fields.get(name)
        if codec is None:
            raise FieldValueRejected(_UNKNOWN_FIELD)
        return codec

    def encode_value(self, name: str, value: object) -> object:
        return self.codec_for(name).encode(value, self.storage)

    def decode_value(self, name: str, physical: object) -> object:
        return self.codec_for(name).decode(physical, self.storage)

    def decode_values(self, values: Mapping[str, object]) -> dict[str, object]:
        """Decode a whole issued row; any bad value refuses the whole read."""
        if not isinstance(cast(object, values), Mapping):
            raise FieldValueRejected(_BAD_STORED_TYPE)
        physical_names = set(self.columns.values())
        result: dict[str, object] = {}
        for name, value in values.items():
            if name in physical_names and name not in self.fields:
                raise FieldValueRejected(_PHYSICAL_NAME)
            result[name] = value
        for name, codec in self.fields.items():
            if name not in result:
                if codec.required:
                    raise FieldValueRejected(_MISSING_REQUIRED)
                continue
            result[name] = codec.decode(result[name], self.storage)
        return result

    def encode_predicate(self, predicate: QueryPredicate) -> QueryPredicate:
        if type(predicate) is Comparison:
            if predicate.field in self.fields:
                value = self.encode_value(predicate.field, predicate.value)
            elif predicate.field in self.passthrough:
                value = predicate.value
            else:
                raise FieldValueRejected(_UNKNOWN_FIELD)
            return Comparison(predicate.field, predicate.op, value)
        if type(predicate) is AllOf:
            return AllOf(tuple(self.encode_predicate(part) for part in predicate.parts))
        raise FieldValueRejected(_UNKNOWN_FIELD)

    def _encode_assignment(self, item: Assignment) -> Assignment:
        if item.column in self.fields:
            return replace(item, value=self.encode_value(item.column, item.value))
        if item.column not in self.passthrough:
            raise FieldValueRejected(_UNKNOWN_FIELD)
        return item

    def _encode_condition(self, item: Condition) -> Condition:
        if item.column in self.fields:
            return replace(item, value=self.encode_value(item.column, item.value))
        if item.column not in self.passthrough:
            raise FieldValueRejected(_UNKNOWN_FIELD)
        return item

    def encode_write(self, write: GuardedWrite) -> GuardedWrite:
        """Translate every typed value before the guarded statement is built."""
        return replace(
            write,
            changes=tuple(self._encode_assignment(item) for item in write.changes),
            conditions=tuple(self._encode_condition(item) for item in write.conditions),
        )

    def validate_storage(self, database: Path) -> None:
        """Preflight table, columns, storage types and nullability before any work."""
        if self.storage is not StorageProfile.SQLITE:
            raise CodecBindingError("this codec binding preflights SQLite storage only.")
        with closing(sqlite3.connect(database)) as connection:
            found = connection.execute(f"PRAGMA table_info({self.table})").fetchall()
        columns = {str(row[1]): (str(row[2]).upper(), bool(row[3])) for row in found}
        if not columns:
            raise CodecBindingError("the bound table is absent from storage.")
        for name, codec in self.fields.items():
            info = columns.get(self.columns[name])
            if info is None:
                raise CodecBindingError("a bound column is absent from storage.")
            if info[0] != _SQLITE_STORAGE[codec.logical_type]:
                raise CodecBindingError("a bound column has the wrong storage type.")
            if info[1] is codec.nullable:
                raise CodecBindingError("a bound column has the wrong nullability.")


class _Provider(Protocol):
    """The configured provider surface the typed boundary composes with."""

    resources: Mapping[str, object]

    def fetch(self, request: QueryRequest) -> QueryPage[object]: ...

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None: ...

    def begin(self, plan: SessionPlan) -> UnitOfWork: ...

    def lookup(self, scope: RequestScope, request_key: str) -> LedgerEntry | None: ...

    def decision_unit(self) -> object: ...


class TypedProvider:
    """Apply bound codecs to reads and guarded writes of a configured provider."""

    def __init__(self, inner: object, codecs: Sequence[ValueCodec], *, database: Path) -> None:
        if not isinstance(cast(object, codecs), Sequence):
            raise CodecBindingError("codec bindings must be a sequence.")
        by_identity: dict[str, ValueCodec] = {}
        for codec in codecs:
            if type(codec) is not ValueCodec:
                raise CodecBindingError("every binding must be a ValueCodec.")
            if codec.storage is not StorageProfile.SQLITE:
                raise CodecBindingError("this provider only hosts SQLite codec bindings.")
            codec.validate_storage(database)
            identity = codec.definition.identity
            if identity in by_identity:
                raise CodecBindingError("one definition cannot have two codec bindings.")
            by_identity[identity] = codec
        raw: object = getattr(inner, "resources", None)
        resources: Mapping[str, object] | None = (
            cast(Mapping[str, object], raw) if isinstance(raw, Mapping) else None
        )
        if resources is not None:
            for identity, codec in by_identity.items():
                binding = resources.get(identity)
                if binding is None or getattr(binding, "version", None) != codec.definition.version:
                    raise CodecBindingError("a codec does not match the provider's pinned version.")
        self._inner = cast(_Provider, inner)
        self._codecs = by_identity
        self.resources: Mapping[str, object] = (
            resources if resources is not None else MappingProxyType({})
        )

    def _codec(self, definition: DefinitionKey) -> ValueCodec:
        if type(definition) is not DefinitionKey:
            raise UnsupportedSecureQuery("no exact typed codec binding for this request.")
        codec = self._codecs.get(definition.identity)
        if codec is None or codec.definition != definition:
            raise UnsupportedSecureQuery("no exact typed codec binding for this request.")
        return codec

    def _row(self, codec: ValueCodec, row: QueryRow[object]) -> QueryRow[object]:
        if type(row) is not QueryRow or row.definition != codec.definition:
            raise FieldValueRejected(_BAD_STORED_TYPE)
        values = codec.decode_values(row.values)
        return QueryRow.issue(
            row.definition,
            row.key,
            row.instance_version,
            values,
            provenance=issued_provenance(row),
        )

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        codec = self._codec(request.definition)
        predicate = None if request.predicate is None else codec.encode_predicate(request.predicate)
        page = self._inner.fetch(replace(request, predicate=predicate))
        rows = tuple(self._row(codec, row) for row in page.rows)
        return QueryPage(rows=rows, count=page.count, next_cursor=page.next_cursor)

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None:
        codec = self._codec(ref.definition)
        row = self._inner.resolve(ref, grant)
        return None if row is None else self._row(codec, row)

    def begin(self, plan: SessionPlan) -> UnitOfWork:
        return TypedUnit(self._inner.begin(plan), self._codecs)

    def lookup(self, scope: RequestScope, request_key: str) -> LedgerEntry | None:
        return self._inner.lookup(scope, request_key)

    def decision_unit(self) -> object:
        return self._inner.decision_unit()


class TypedUnit:
    """One open transaction whose values pass through the bound codec."""

    def __init__(self, inner: UnitOfWork, codecs: Mapping[str, ValueCodec]) -> None:
        self._inner = inner
        self._codecs = codecs

    @property
    def transaction(self) -> str:
        return self._inner.transaction

    def apply(self, write: GuardedWrite) -> ApplyResult:
        codec = self._codecs.get(write.resource)
        if codec is None:
            raise FieldValueRejected(_UNKNOWN_FIELD)
        return self._inner.apply(codec.encode_write(write))

    def commit(self) -> None:
        self._inner.commit()

    def rollback(self) -> None:
        self._inner.rollback()

    def close(self) -> None:
        self._inner.close()


__all__ = [
    "CODEC_REVISION",
    "CodecBindingError",
    "FieldCodec",
    "LogicalType",
    "StorageProfile",
    "TypedProvider",
    "TypedUnit",
    "ValueCodec",
]
