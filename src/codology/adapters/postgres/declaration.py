"""Host-declared PostgreSQL errors, identifier rules and auxiliary tables.

These declarations are shared by the binding entry point and the product
transaction unit. They validate an explicit host declaration only; they never
read a database, environment or test configuration.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import cast

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class PostgresBindingError(ValueError):
    """A host declaration or live backend cannot satisfy the requested scope."""


class InvalidPostgresRequest(PostgresBindingError):
    """The host request is not a well-formed, complete binding declaration."""


class MappingDrift(PostgresBindingError):
    """The observed catalog or rows no longer match the declared mapping."""


class CodecDrift(PostgresBindingError):
    """A host codec pin and the physical storage disagree."""


class TenancyDrift(PostgresBindingError):
    """Tenant or key uniqueness is absent, nullable or violated by stored rows."""


class RelationDrift(PostgresBindingError):
    """A declared link has no matching FK, optionality or cardinality proof."""


class SessionInvalid(PostgresBindingError):
    """A physical session is not the role, access or transaction the proof binds."""


class CapabilityUnavailable(PostgresBindingError):
    """The requested operation was not selected in this product binding."""


class CreateConflict(PostgresBindingError):
    """A database constraint refused a guarded create; the unit changes nothing."""


def identifier(value: object, label: str) -> str:
    """Return one plain SQL identifier or refuse the declaration."""
    if type(value) is not str or not _IDENTIFIER.fullmatch(value):
        raise InvalidPostgresRequest(f"{label} must be a plain SQL identifier.")
    return value


def nonempty_text(value: object, label: str) -> str:
    """Return one non-blank text value or refuse the declaration."""
    if type(value) is not str or not value.strip():
        raise InvalidPostgresRequest(f"{label} must be a non-empty string.")
    return value


def identifier_tuple(value: object, label: str) -> tuple[str, ...]:
    """Return a sequence of plain SQL identifiers or refuse the declaration."""
    if not isinstance(value, Sequence) or isinstance(value, str | bytes):
        raise InvalidPostgresRequest(f"{label} must be a sequence of identifiers.")
    items = cast(Sequence[object], value)
    return tuple(identifier(item, f"{label} entry") for item in items)


@dataclass(frozen=True, slots=True)
class PostgresAuxTable:
    """A host-owned ledger, decision, audit, outcome or outbox table.

    ``field_columns`` maps a logical ledger/outbox role to its physical column.
    A role with no explicit mapping uses its own name, so a host that keeps the
    conventional columns can omit the mapping. ``column()`` fails closed when a
    required role has no physical column in this table. ``nullable_columns``
    names optional record fields the host declares nullable; every other
    declared column must be ``NOT NULL`` in the live catalog.
    """

    table: str
    tenant_column: str
    columns: tuple[str, ...]
    unique_columns: Sequence[Sequence[str] | frozenset[str]] = ()
    field_columns: Mapping[str, str] = field(default_factory=dict[str, str])
    nullable_columns: Sequence[str] = ()

    def __post_init__(self) -> None:
        identifier(self.table, "PostgresAuxTable.table")
        identifier(self.tenant_column, "PostgresAuxTable.tenant_column")
        columns = identifier_tuple(self.columns, "PostgresAuxTable.columns")
        if not columns:
            raise InvalidPostgresRequest("an auxiliary table needs at least one column.")
        object.__setattr__(self, "columns", columns)
        unique = tuple(
            frozenset(identifier_tuple(group, "PostgresAuxTable.unique_columns entry"))
            for group in self.unique_columns
        )
        object.__setattr__(self, "unique_columns", unique)
        if not isinstance(cast(object, self.field_columns), Mapping):
            raise InvalidPostgresRequest("PostgresAuxTable.field_columns must be a mapping.")
        mapped: dict[str, str] = {}
        for role, physical in self.field_columns.items():
            logical = identifier(role, "PostgresAuxTable.field_columns role")
            column = identifier(physical, "PostgresAuxTable.field_columns column")
            if column not in columns:
                raise InvalidPostgresRequest(
                    "a field mapping names a column the auxiliary table does not declare."
                )
            mapped[logical] = column
        object.__setattr__(self, "field_columns", MappingProxyType(mapped))
        nullable = frozenset(identifier_tuple(self.nullable_columns, "nullable_columns"))
        if not nullable <= set(columns):
            raise InvalidPostgresRequest(
                "a nullable auxiliary column must be declared in the same table."
            )
        object.__setattr__(self, "nullable_columns", nullable)

    def column(self, role: str) -> str:
        """Resolve one logical role to this table's physical column, fail closed."""
        identifier(role, "PostgresAuxTable role")
        if role == "tenant":
            return self.tenant_column
        physical = self.field_columns.get(role, role)
        if physical not in self.columns:
            raise InvalidPostgresRequest(
                f"auxiliary table {self.table!r} has no column mapped for {role!r}."
            )
        return physical


@dataclass(frozen=True, slots=True)
class PostgresAuxiliaries:
    """Physical prerequisites for capabilities beyond a bare logical read.

    ``decision``, ``audit`` and ``outcome`` are the durable approval records:
    the accepted callback, the attempt audit and the resume outcome. They are
    separate host tables so a callback never shares a transaction with the
    business write it authorizes.
    """

    ledger: PostgresAuxTable | None = None
    decision: PostgresAuxTable | None = None
    audit: PostgresAuxTable | None = None
    outcome: PostgresAuxTable | None = None
    outbox: PostgresAuxTable | None = None

    def __post_init__(self) -> None:
        for name in ("ledger", "decision", "audit", "outcome", "outbox"):
            value = getattr(self, name)
            if value is not None and not isinstance(value, PostgresAuxTable):
                raise InvalidPostgresRequest(f"{name} must be a PostgresAuxTable or None.")


__all__ = [
    "CapabilityUnavailable",
    "CreateConflict",
    "CodecDrift",
    "InvalidPostgresRequest",
    "MappingDrift",
    "PostgresAuxTable",
    "PostgresAuxiliaries",
    "PostgresBindingError",
    "RelationDrift",
    "SessionInvalid",
    "TenancyDrift",
    "identifier",
    "identifier_tuple",
    "nonempty_text",
]
