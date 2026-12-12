"""Host-declared Databricks errors, identifier rules and the transport port.

These declarations validate one explicit host mapping only; they never read a
warehouse, an environment variable or a credential store. The transport is a
host-supplied statement executor: the binding never opens a wire of its own,
and selecting no transport fails closed before any statement runs.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Protocol, cast

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class DatabricksBindingError(ValueError):
    """A host declaration or live warehouse cannot satisfy the requested scope."""


class InvalidDatabricksRequest(DatabricksBindingError):
    """The host request is not a well-formed, complete binding declaration."""


class MappingDrift(DatabricksBindingError):
    """The observed catalog or rows no longer match the declared mapping."""


class CodecDrift(DatabricksBindingError):
    """A host codec pin and the physical storage disagree."""


class TenancyDrift(DatabricksBindingError):
    """Tenant or key uniqueness is absent, nullable or violated by stored rows."""


class RelationDrift(DatabricksBindingError):
    """A declared link has no matching cardinality or target proof."""


class SessionInvalid(DatabricksBindingError):
    """A physical session is not the principal or catalog the proof binds."""


class CapabilityUnavailable(DatabricksBindingError):
    """The requested operation was not selected in this binding."""


class PermissionRefused(DatabricksBindingError):
    """The source denied access; raised by transports, never by mapping checks."""


class WarehouseUnavailable(DatabricksBindingError):
    """The warehouse or transport could not execute a statement."""


class StatementExecutor(Protocol):
    """The one statement surface a host transport must provide.

    ``execute`` runs one read statement with positional parameters and returns
    rows as tuples of native Python values. Transports classify their own
    failures: a source permission denial raises :class:`PermissionRefused`, a
    warehouse or transport failure raises :class:`WarehouseUnavailable`. The
    binding never converts one class into the other and never substitutes
    another identity or backend after either failure.
    """

    def execute(self, statement: str, parameters: tuple[object, ...]) -> list[tuple[object, ...]]:
        """Run one parameterized read statement; return result rows."""
        ...

    def close(self) -> None:
        """Release the transport; safe to call more than once."""
        ...


def identifier(value: object, label: str) -> str:
    """Return one plain SQL identifier or refuse the declaration."""
    if type(value) is not str or not _IDENTIFIER.fullmatch(value):
        raise InvalidDatabricksRequest(f"{label} must be a plain SQL identifier.")
    return value


def nonempty_text(value: object, label: str) -> str:
    """Return one non-blank text value or refuse the declaration."""
    if type(value) is not str or not value.strip():
        raise InvalidDatabricksRequest(f"{label} must be a non-empty string.")
    return value


def identifier_tuple(value: object, label: str) -> tuple[str, ...]:
    """Return a sequence of plain SQL identifiers or refuse the declaration."""
    if not isinstance(value, Sequence) or isinstance(value, str | bytes):
        raise InvalidDatabricksRequest(f"{label} must be a sequence of identifiers.")
    return tuple(identifier(item, f"{label} entry") for item in cast(Sequence[object], value))


__all__ = [
    "CapabilityUnavailable",
    "CodecDrift",
    "DatabricksBindingError",
    "InvalidDatabricksRequest",
    "MappingDrift",
    "PermissionRefused",
    "RelationDrift",
    "SessionInvalid",
    "StatementExecutor",
    "TenancyDrift",
    "WarehouseUnavailable",
    "identifier",
    "identifier_tuple",
    "nonempty_text",
]
