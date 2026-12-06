"""Narrow exact-row lookup for durable resolution.

The ordinary read port resolves a ``VersionedRef`` issued by an authorized row.
A durable resolver holds no such ref, so this seam looks up one exact
definition/key/tenant/scope and selects only the field names the current live
policy left visible. Mapped columns outside that selection are never read, even
when the resource maps them; an ambiguity, a missing mapping or a field the
binding no longer covers refuses before any value reaches the caller.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from typing import Protocol, cast

from codology.adapter import SQLiteProvider
from codology.model.snapshot import DefinitionKey
from codology.read.query import QueryRow, issue_provenance


class ExactReadRefused(RuntimeError):
    """The exact row cannot be read safely; the reason stays on the host side."""

    def __init__(self, reason: str = "refused") -> None:
        super().__init__("exact read refused")
        self.reason = reason


class ExactRowReader(Protocol):
    """Host-fixed exact lookup port used by durable resolution."""

    def read_exact(
        self,
        definition: DefinitionKey,
        key: str,
        *,
        tenant: str,
        scope: str,
        fields: tuple[str, ...],
    ) -> QueryRow[object] | None:
        """Return the one row for this exact target, or ``None``."""
        ...


def _text(value: object, label: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 1024
        or value != value.strip()
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)
    ):
        raise ExactReadRefused(label)
    return value


class SQLiteExactReader:
    """Read one exact row through a file-backed provider's declared mapping."""

    def __init__(self, provider: SQLiteProvider) -> None:
        if not isinstance(cast(object, provider), SQLiteProvider):
            raise TypeError("provider must be a SQLiteProvider.")
        self._provider = provider

    def read_exact(
        self,
        definition: DefinitionKey,
        key: str,
        *,
        tenant: str,
        scope: str,
        fields: tuple[str, ...],
    ) -> QueryRow[object] | None:
        if type(definition) is not DefinitionKey:
            raise ExactReadRefused("definition")
        key = _text(key, "key")
        tenant = _text(tenant, "tenant")
        scope = _text(scope, "scope")
        if (
            type(fields) is not tuple
            or len(set(fields)) != len(fields)
            or any(type(name) is not str or not name for name in fields)
        ):
            raise ExactReadRefused("fields")
        binding = self._provider.resources.get(definition.identity)
        if (
            binding is None
            or binding.version != definition.version
            or binding.tenant_column is None
            or binding.scope_column is None
            or any(name not in binding.columns for name in fields)
        ):
            raise ExactReadRefused("binding")
        key_column = binding.key_column
        version_column = binding.version_column
        tenant_column = binding.tenant_column
        scope_column = binding.scope_column
        selected = tuple(
            dict.fromkeys((key_column, version_column, tenant_column, scope_column, *fields))
        )
        statement = (
            f"SELECT {', '.join(selected)} FROM {binding.table} "
            f"WHERE {tenant_column} = ? AND {scope_column} = ? AND {key_column} = ?"
        )
        duplicate = (
            f"SELECT COUNT(*) FROM {binding.table} "
            f"WHERE {tenant_column} = ? AND {key_column} = ?"
        )
        try:
            with closing(
                sqlite3.connect(
                    self._provider.database,
                    timeout=self._provider.timeout,
                    isolation_level=None,
                )
            ) as connection:
                connection.execute("PRAGMA query_only = ON")
                counted = connection.execute(duplicate, (tenant, key)).fetchone()
                if counted is None or int(counted[0]) != 1:
                    raise ExactReadRefused("target")
                found = connection.execute(statement, (tenant, scope, key)).fetchone()
        except ExactReadRefused:
            raise
        except (sqlite3.Error, TypeError, ValueError):
            raise ExactReadRefused("unavailable") from None
        if found is None or len(found) != len(selected):
            return None
        try:
            row_tenant = str(found[selected.index(tenant_column)])
            row_scope = str(found[selected.index(scope_column)])
            row_key = str(found[selected.index(key_column)])
            revision = int(found[selected.index(version_column)])
            values = {name: found[selected.index(name)] for name in fields}
        except (IndexError, TypeError, ValueError):
            raise ExactReadRefused("row") from None
        if row_tenant != tenant or row_scope != scope or row_key != key:
            return None
        return QueryRow.issue(
            definition,
            row_key,
            revision,
            values,
            provenance=issue_provenance(row_tenant, (row_scope,)),
        )


__all__ = ["ExactReadRefused", "ExactRowReader", "SQLiteExactReader"]
