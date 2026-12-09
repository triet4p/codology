"""FIELD-layout resume and exact-read ports for the installed runner.

These ports translate declared field names onto the renamed physical
columns of the FIELD-remapped SQLite layout. They are host wiring for the
staged candidate only: the runtime consumer modules under ``examples/``
never import this module, and no closure material is fabricated here.
"""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import replace
from typing import cast

from codology.actions.ports import ApplyResult, FreshnessGuard, GuardedWrite
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.sqlite.resume import ResumeSQLiteProvider, ResumeSQLiteUnit
from codology.read.exact_read import ExactReadRefused
from codology.read.mapping import ResourceBinding
from codology.read.query import QueryRow, issue_provenance
from conformance.field_fixture import FIELD_MAPS
from conformance.fieldmap import FieldMap, FieldMappedProvider

_MAPS: Mapping[str, FieldMap] = {item.identity: item for item in FIELD_MAPS}


def _timeout(provider: FieldMappedProvider) -> float:
    return float(provider._inner.timeout)


class FieldExactReader:
    """Exact row lookup through the renamed FIELD columns."""

    def __init__(self, provider: FieldMappedProvider) -> None:
        self._provider = provider

    def read_exact(
        self,
        definition: object,
        key: str,
        *,
        tenant: str,
        scope: str,
        fields: tuple[str, ...],
    ) -> QueryRow[object] | None:
        from codology.model.snapshot import DefinitionKey

        definition_key = cast(DefinitionKey, definition)
        mapping = _MAPS.get(definition_key.identity)
        if mapping is None or mapping.definition_version != definition_key.version:
            raise ExactReadRefused("binding")
        if any(name not in mapping.fields for name in fields):
            raise ExactReadRefused("binding")
        try:
            columns_sql = ", ".join(
                dict.fromkeys(
                    (
                        mapping.key_column,
                        mapping.version_column,
                        mapping.tenant_column,
                        mapping.scope_column,
                        *(mapping.physical(name) for name in fields),
                    )
                )
            )
            with closing(
                sqlite3.connect(
                    self._provider.database,
                    timeout=_timeout(self._provider),
                    isolation_level=None,
                )
            ) as connection:
                connection.execute("PRAGMA query_only = ON")
                counted = connection.execute(
                    f"SELECT COUNT(*) FROM {mapping.table} "
                    f"WHERE {mapping.tenant_column} = ? AND {mapping.key_column} = ?",
                    (tenant, key),
                ).fetchone()
                if counted is None or int(counted[0]) != 1:
                    raise ExactReadRefused("target")
                found = connection.execute(
                    f"SELECT {columns_sql} FROM {mapping.table} "
                    f"WHERE {mapping.tenant_column} = ? AND {mapping.scope_column} = ? "
                    f"AND {mapping.key_column} = ?",
                    (tenant, scope, key),
                ).fetchone()
        except ExactReadRefused:
            raise
        except (sqlite3.Error, TypeError, ValueError):
            raise ExactReadRefused("unavailable") from None
        if found is None:
            return None
        names = list(
            dict.fromkeys(
                (
                    mapping.key_field,
                    mapping.version_field,
                    mapping.tenant_field,
                    mapping.scope_field,
                    *fields,
                )
            )
        )
        physical = list(
            dict.fromkeys(
                (
                    mapping.key_column,
                    mapping.version_column,
                    mapping.tenant_column,
                    mapping.scope_column,
                    *(mapping.physical(name) for name in fields),
                )
            )
        )
        by_logical = {
            logical: found[physical.index(mapping.physical(logical))]
            if logical in mapping.fields
            else found[names.index(logical)]
            for logical in names
        }
        values = {name: by_logical[name] for name in fields}
        return QueryRow.issue(
            definition_key,
            str(by_logical[mapping.key_field]),
            int(cast(int, by_logical[mapping.version_field])),
            values,
            provenance=issue_provenance(tenant, (scope,)),
        )


class _TranslatingResumeUnit(ResumeSQLiteUnit):
    """Resume unit translating declared columns onto the FIELD layout."""

    def apply(self, write: GuardedWrite) -> ApplyResult:
        mapping = _MAPS[write.resource]
        translated = replace(
            write,
            changes=tuple(
                replace(item, column=mapping.physical(item.column)) for item in write.changes
            ),
            conditions=tuple(
                replace(item, column=mapping.physical(item.column)) for item in write.conditions
            ),
        )
        return super().apply(translated)

    def check_guard(self, guard: FreshnessGuard) -> None:
        mapping = _MAPS[guard.resource]
        translated = replace(
            guard,
            conditions=tuple(
                replace(item, column=mapping.physical(item.column)) for item in guard.conditions
            ),
        )
        super().check_guard(translated)


class FieldResumeProvider(ResumeSQLiteProvider):
    """Resume ports over a field-mapped provider on the renamed layout."""

    def __init__(self, field: FieldMappedProvider) -> None:
        self._field = field
        inner = field._inner  # pyright: ignore[reportPrivateUsage]
        super().__init__(inner)
        self.resources = field.resources

    def _new_unit(self, connection: sqlite3.Connection) -> ResumeSQLiteUnit:  # type: ignore[override]
        return _TranslatingResumeUnit(
            connection,
            self._provider.resources,
            self._provider.ledger_table,
            self._provider.decision_table,
            self.resume_table,
            self._provider.outbox_table,
            self._provider.effect_dedup,
        )

    def fetch(self, request):  # type: ignore[no-untyped-def, override]
        return self._field.fetch(request)

    def resolve(self, ref, grant):  # type: ignore[no-untyped-def, override]
        return self._field.resolve(ref, grant)

    def begin(self, plan):  # type: ignore[no-untyped-def, override]
        return self._field.begin(plan)


class HookResumeProvider(ResumeSQLiteProvider):
    """Standard-layout resume provider firing a one-shot hook at unit open."""

    def __init__(self, provider: SQLiteProvider, hook: Callable[[], None]) -> None:
        super().__init__(provider)
        self._hook = hook

    def _new_unit(self, connection: sqlite3.Connection) -> ResumeSQLiteUnit:
        self._hook()
        return super()._new_unit(connection)


def field_resources() -> tuple[ResourceBinding, ...]:
    """Physical resource bindings for preflight on the FIELD layout."""
    bindings: list[ResourceBinding] = []
    for mapping in FIELD_MAPS:
        properties = tuple(
            name
            for name in mapping.fields
            if name
            not in (
                mapping.key_field,
                mapping.version_field,
                mapping.tenant_field,
                mapping.scope_field,
            )
        )
        bindings.append(
            ResourceBinding(
                mapping.identity,
                mapping.definition_version,
                mapping.table,
                tuple(mapping.physical(name) for name in properties),
                key_column=mapping.key_column,
                version_column=mapping.version_column,
                tenant_column=mapping.tenant_column,
                scope_column=mapping.scope_column,
                currency=mapping.currency,
            )
        )
    return tuple(bindings)


__all__ = ["FieldExactReader", "FieldResumeProvider", "HookResumeProvider", "field_resources"]
