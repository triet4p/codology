"""Shared value types, SQLite observation and exact DDL/data steps for migrations.

Observation reads raw rows and DDL metadata through its own connection; it does
not use the object engine or authority. DDL steps are explicit renames and
additive columns, data steps are declared exact same-unit scale moves, and a
version marker records the host-declared schema version beside a digest of the
checked DDL.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import cast

from codology.actions.binding import Provider
from codology.adapters.sqlite.representation import (
    ConversionRefused,
    RepresentationChange,
    convert_coefficient,
)
from codology.adapters.value_codec import StorageProfile
from codology.model.validation import AuthorValidation
from codology.read.mapping import ResourceBinding

_MARKER_TABLE = "codology_schema_version"
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SAFE_NAME = re.compile(r"^[A-Za-z0-9_.-]+$")
_AFFINITIES = frozenset({"TEXT", "INTEGER", "REAL", "BLOB", "NUMERIC"})
_MARKER_ROW = "schema"


class MigrationPhase(StrEnum):
    """The phase a migration diagnostic was produced in."""

    DECLARE = "declare"
    PREFLIGHT = "preflight"
    APPLY = "apply"
    VERIFY = "verify"


@dataclass(frozen=True, slots=True)
class MigrationDiagnostic:
    """One closed-vocabulary reason a migration was refused."""

    phase: MigrationPhase
    code: str
    message: str
    identity: str | None = None
    field: str | None = None


class MigrationRejected(ValueError):
    """A migration was refused; the live file was not left half-migrated."""

    def __init__(self, diagnostics: Sequence[MigrationDiagnostic]) -> None:
        self.diagnostics = tuple(diagnostics)
        detail = "; ".join(f"{item.phase.value}: {item.code}" for item in self.diagnostics)
        super().__init__(detail or "the migration was refused.")


def _text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string.")
    return value


def _identifier(value: object, label: str) -> str:
    text = _text(value, label)
    if not _IDENTIFIER.fullmatch(text):
        raise ValueError(f"{label} must be a plain SQL identifier; got {text!r}.")
    return text


def _quote(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def diagnostic(
    phase: MigrationPhase,
    code: str,
    message: str,
    *,
    identity: str | None = None,
    field: str | None = None,
) -> MigrationDiagnostic:
    return MigrationDiagnostic(phase, code, message, identity, field)


def reject(diagnostics: Sequence[MigrationDiagnostic]) -> None:
    if diagnostics:
        raise MigrationRejected(diagnostics)


@dataclass(frozen=True, slots=True)
class AddColumn:
    """One additive nullable column on the destination mapping of a resource."""

    identity: str
    name: str
    affinity: str = "TEXT"
    default: str | int | float | None = None

    def __post_init__(self) -> None:
        _text(self.identity, "AddColumn.identity")
        _identifier(self.name, "AddColumn.name")
        if self.affinity not in _AFFINITIES:
            raise ValueError(f"unsupported column affinity {self.affinity!r}.")
        value = cast(object, self.default)
        if isinstance(value, bool) or not (value is None or isinstance(value, (str, int, float))):
            raise ValueError("AddColumn.default must be a scalar literal or None.")


@dataclass(frozen=True, slots=True)
class SchemaMigration:
    """A host-declared, exact migration between two schema/data versions."""

    name: str
    from_version: str
    to_version: str
    before: tuple[ResourceBinding, ...]
    after: tuple[ResourceBinding, ...]
    additions: tuple[AddColumn, ...] = ()
    changes: tuple[RepresentationChange, ...] = ()

    def __post_init__(self) -> None:
        _text(self.name, "SchemaMigration.name")
        if not _SAFE_NAME.fullmatch(self.name) or ".." in self.name:
            raise ValueError("SchemaMigration.name must be a plain file-safe name.")
        _text(self.from_version, "SchemaMigration.from_version")
        _text(self.to_version, "SchemaMigration.to_version")
        object.__setattr__(self, "before", tuple(self.before))
        object.__setattr__(self, "after", tuple(self.after))
        object.__setattr__(self, "additions", tuple(self.additions))
        object.__setattr__(self, "changes", tuple(self.changes))


@dataclass(frozen=True, slots=True)
class MigrationHost:
    """The host-owned files and already checked mapping inputs for a migration."""

    database: Path
    rollback_point: Path
    scratch_root: Path
    validation: AuthorValidation
    provider: Provider
    backend: StorageProfile = StorageProfile.SQLITE
    adopt_unmarked_source: bool = False
    expected_counts: Mapping[str, int] | None = None

    def __post_init__(self) -> None:
        for label, path in (
            ("database", self.database),
            ("rollback_point", self.rollback_point),
            ("scratch_root", self.scratch_root),
        ):
            if not isinstance(cast(object, path), Path):
                raise TypeError(f"MigrationHost.{label} must be a Path.")
        if not isinstance(cast(object, self.validation), AuthorValidation):
            raise TypeError("MigrationHost.validation must be an AuthorValidation result.")
        if not isinstance(cast(object, self.provider), Provider):
            raise TypeError("MigrationHost.provider must be a Provider.")
        if self.expected_counts is not None and any(
            not isinstance(cast(object, identity), str)
            or isinstance(cast(object, count), bool)
            or not isinstance(cast(object, count), int)
            for identity, count in self.expected_counts.items()
        ):
            raise TypeError("MigrationHost.expected_counts must map identities to row counts.")
        object.__setattr__(
            self,
            "expected_counts",
            None if self.expected_counts is None else dict(self.expected_counts),
        )


@dataclass(frozen=True, slots=True)
class DataDigest:
    """An order-independent digest of logical rows, with per-resource counts."""

    digest: str
    counts: tuple[tuple[str, int], ...]


@dataclass(frozen=True, slots=True)
class MigrationPreflight:
    """The audited source, rehearsed target and all reasons to stop."""

    diagnostics: tuple[MigrationDiagnostic, ...] = ()
    source: DataDigest | None = None
    rehearsed: DataDigest | None = None
    source_ddl_digest: str | None = None
    shadow: Path | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "diagnostics", tuple(self.diagnostics))

    @property
    def ok(self) -> bool:
        """Whether the rehearsal passed and the live file may be considered."""
        return not self.diagnostics and self.source is not None and self.rehearsed is not None


@dataclass(frozen=True, slots=True)
class MigrationReport:
    """The observed before/after state and the host-owned rollback point."""

    name: str
    from_version: str
    to_version: str
    source: DataDigest
    applied: DataDigest
    rollback_point: Path
    source_ddl_digest: str
    applied_ddl_digest: str
    steps: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ResourcePlan:
    """The exact rename set, additions and scale moves for one resource mapping."""

    before: ResourceBinding
    after: ResourceBinding
    renames: tuple[tuple[str, str], ...]
    additions: tuple[AddColumn, ...]
    conversions: tuple[RepresentationChange, ...] = ()


@dataclass(frozen=True, slots=True)
class MarkerState:
    """The marker recorded for one migration name in a SQLite file."""

    status: str
    version: str | None = None
    ddl_digest: str | None = None


# --- DDL metadata and independent data observation -----------------------


def open_readonly(path: Path) -> sqlite3.Connection:
    """Open a separate read-only connection; observation never writes."""
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def table_columns(connection: sqlite3.Connection, table: str) -> dict[str, bool]:
    rows = connection.execute(f"PRAGMA table_info({_quote(table)})").fetchall()
    return {str(row[1]): bool(int(row[3])) for row in rows}


def unique_columns(connection: sqlite3.Connection, table: str) -> tuple[frozenset[str], ...]:
    found: list[frozenset[str]] = []
    for row in connection.execute(f"PRAGMA index_list({_quote(table)})"):
        if int(row[2]) != 1 or (len(row) > 3 and str(row[3]) not in ("", "u", "pk")):
            continue
        if len(row) > 4 and int(row[4]):
            continue
        index = str(row[1])
        found.append(
            frozenset(
                str(entry[2])
                for entry in connection.execute(f"PRAGMA index_info({_quote(index)})")
                if entry[2] is not None
            )
        )
    return tuple(found)


def ddl_digest(connection: sqlite3.Connection) -> str:
    rows = connection.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_master "
        "WHERE name != ? AND tbl_name != ? ORDER BY type, name",
        (_MARKER_TABLE, _MARKER_TABLE),
    ).fetchall()
    payload = json.dumps(rows, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def marker_state(connection: sqlite3.Connection) -> MarkerState:
    found = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
        (_MARKER_TABLE,),
    ).fetchone()
    if found is None:
        return MarkerState("absent")
    try:
        row = connection.execute(
            f"SELECT schema_version, ddl_digest FROM {_quote(_MARKER_TABLE)} WHERE name = ?",
            (_MARKER_ROW,),
        ).fetchone()
    except sqlite3.Error:
        return MarkerState("malformed")
    if row is None:
        return MarkerState("unmarked")
    return MarkerState("current", str(row[0]), str(row[1]))


def _stable(value: object) -> object:
    if isinstance(value, bytes):
        return value.hex()
    if value is None or isinstance(value, (str, int, float)):
        return value
    return str(value)


def logical_rows(
    connection: sqlite3.Connection,
    bindings: Sequence[ResourceBinding],
    skip: Mapping[str, frozenset[str]] | None = None,
) -> dict[str, tuple[tuple[object, ...], ...]]:
    """Read raw rows through one connection, projected to stable logical columns."""
    output: dict[str, tuple[tuple[object, ...], ...]] = {}
    for binding in bindings:
        omitted = (skip or {}).get(binding.identity, frozenset())
        fields = tuple(column for column in binding.columns if column not in omitted)
        keys = tuple(sorted({link.foreign_key for link in binding.links}))
        tenant = cast(str, binding.tenant_column)
        scope = cast(str, binding.scope_column)
        selected = (tenant, scope, binding.key_column, binding.version_column, *fields, *keys)
        order = (tenant, scope, binding.key_column)
        statement = (
            f"SELECT {', '.join(_quote(column) for column in selected)} "
            f"FROM {_quote(binding.table)} "
            f"ORDER BY {', '.join(_quote(column) for column in order)}"
        )
        output[binding.identity] = tuple(
            tuple(_stable(value) for value in row) for row in connection.execute(statement)
        )
    return output


def digest_rows(rows: Mapping[str, tuple[tuple[object, ...], ...]]) -> DataDigest:
    payload = json.dumps(dict(sorted(rows.items())), separators=(",", ":"), default=str)
    return DataDigest(
        hashlib.sha256(payload.encode("utf-8")).hexdigest(),
        tuple((identity, len(items)) for identity, items in sorted(rows.items())),
    )


def audit_rows(
    connection: sqlite3.Connection, bindings: Sequence[ResourceBinding]
) -> tuple[MigrationDiagnostic, ...]:
    """Audit tenant, key, uniqueness and tenant-scoped RI without engine reads."""
    issues: list[MigrationDiagnostic] = []
    by_identity = {binding.identity: binding for binding in bindings}
    for binding in bindings:
        columns = table_columns(connection, binding.table)
        if not columns:
            issues.append(
                diagnostic(
                    MigrationPhase.VERIFY,
                    "mapping_drift",
                    "the audited table does not exist.",
                    identity=binding.identity,
                )
            )
            continue
        required = {
            binding.key_column,
            binding.version_column,
            cast(str, binding.tenant_column),
            cast(str, binding.scope_column),
        }
        missing = sorted(required.difference(columns))
        if missing:
            issues.append(
                diagnostic(
                    MigrationPhase.VERIFY,
                    "mapping_drift",
                    "required columns are absent.",
                    identity=binding.identity,
                    field=missing[0],
                )
            )
            continue
        if any(not columns[column] for column in required):
            issues.append(
                diagnostic(
                    MigrationPhase.VERIFY,
                    "nullable_identity",
                    "key, revision, tenant or scope is nullable.",
                    identity=binding.identity,
                )
            )
        tenant = cast(str, binding.tenant_column)
        if frozenset((tenant, binding.key_column)) not in unique_columns(connection, binding.table):
            issues.append(
                diagnostic(
                    MigrationPhase.VERIFY,
                    "unique_key_drift",
                    "no unique tenant/key constraint exists.",
                    identity=binding.identity,
                )
            )
        duplicates = connection.execute(
            f"SELECT COUNT(*) FROM (SELECT {_quote(tenant)}, {_quote(binding.key_column)} "
            f"FROM {_quote(binding.table)} GROUP BY {_quote(tenant)}, "
            f"{_quote(binding.key_column)} HAVING COUNT(*) > 1)"
        ).fetchone()
        if int(duplicates[0]):
            issues.append(
                diagnostic(
                    MigrationPhase.VERIFY,
                    "duplicate_key",
                    "one tenant holds more than one row for a key.",
                    identity=binding.identity,
                )
            )
        for link in binding.links:
            source = (
                binding
                if link.foreign_key_side == "source"
                else by_identity.get(link.target.identity)
            )
            target = (
                by_identity.get(link.target.identity)
                if link.foreign_key_side == "source"
                else binding
            )
            if source is None or target is None:
                issues.append(
                    diagnostic(
                        MigrationPhase.VERIFY,
                        "mapping_drift",
                        "a link endpoint has no full mapping.",
                        identity=binding.identity,
                        field=link.name,
                    )
                )
                continue
            child_tenant = cast(str, source.tenant_column)
            parent_tenant = cast(str, target.tenant_column)
            where = (
                f"c.{_quote(link.foreign_key)} IS NOT NULL AND NOT EXISTS (SELECT 1 FROM "
                f"{_quote(target.table)} p WHERE p.{_quote(parent_tenant)} = "
                f"c.{_quote(child_tenant)} AND p.{_quote(target.key_column)} = "
                f"c.{_quote(link.foreign_key)})"
            )
            dangling = connection.execute(
                f"SELECT COUNT(*) FROM {_quote(source.table)} c WHERE {where}"
            ).fetchone()
            if int(dangling[0]):
                issues.append(
                    diagnostic(
                        MigrationPhase.VERIFY,
                        "dangling_reference",
                        "a link row has no target in its own tenant.",
                        identity=binding.identity,
                        field=link.name,
                    )
                )
            cross = connection.execute(
                f"SELECT COUNT(*) FROM {_quote(source.table)} c WHERE {where} AND EXISTS "
                f"(SELECT 1 FROM {_quote(target.table)} other WHERE "
                f"other.{_quote(target.key_column)} = c.{_quote(link.foreign_key)})"
            ).fetchone()
            if int(cross[0]):
                issues.append(
                    diagnostic(
                        MigrationPhase.VERIFY,
                        "cross_tenant_reference",
                        "a link row resolves only in a different tenant.",
                        identity=binding.identity,
                        field=link.name,
                    )
                )
    return tuple(issues)


def _conversion_slots(
    resource: ResourcePlan,
) -> tuple[tuple[int, RepresentationChange], ...]:
    base = resource.after.columns[: len(resource.before.columns)]
    return tuple((4 + base.index(change.field), change) for change in resource.conversions)


def converted_rows(
    rows: Mapping[str, tuple[tuple[object, ...], ...]],
    resources: Sequence[ResourcePlan],
) -> tuple[dict[str, tuple[tuple[object, ...], ...]], tuple[MigrationDiagnostic, ...]]:
    """Apply the declared scale moves in memory; report every exactness refusal.

    The projection order matches ``logical_rows``: tenant, scope, key, revision,
    then the declared fields. A refused coefficient leaves the expected digest
    uncomputed so the caller stops before reviewing or applying the DDL.
    """
    mutable: dict[str, list[list[object]]] = {
        identity: [list(row) for row in items] for identity, items in rows.items()
    }
    issues: list[MigrationDiagnostic] = []
    for resource in resources:
        target = mutable.get(resource.before.identity)
        if target is None:
            continue
        for position, change in _conversion_slots(resource):
            for row in target:
                try:
                    row[position] = convert_coefficient(row[position], change)
                except ConversionRefused as error:
                    issues.append(
                        diagnostic(
                            MigrationPhase.VERIFY,
                            error.code,
                            "a stored coefficient cannot be carried to the target scale; "
                            "nothing is rounded or renumbered.",
                            identity=resource.before.identity,
                            field=change.field,
                        )
                    )
                    break
    converted = {
        identity: tuple(tuple(row) for row in items) for identity, items in mutable.items()
    }
    return converted, tuple(issues)


def skipped_additions(resources: Sequence[ResourcePlan]) -> dict[str, frozenset[str]]:
    return {
        resource.after.identity: frozenset(item.name for item in resource.additions)
        for resource in resources
    }


# --- DDL execution -------------------------------------------------------


def _unused_name(connection: sqlite3.Connection, name: str, *, table: str | None) -> bool:
    if table is None:
        row = connection.execute(
            "SELECT name FROM sqlite_master WHERE name = ?", (name,)
        ).fetchone()
    else:
        row = connection.execute(
            "SELECT name FROM pragma_table_info(?) WHERE name = ?", (table, name)
        ).fetchone()
    return row is None


def apply_ddl(connection: sqlite3.Connection, resources: Sequence[ResourcePlan]) -> tuple[str, ...]:
    steps: list[str] = []
    for index, resource in enumerate(resources):
        source, target = resource.before, resource.after
        temp_table = f"_codology_table_{index}"
        if not _unused_name(connection, temp_table, table=None):
            raise MigrationRejected(
                (
                    diagnostic(
                        MigrationPhase.APPLY,
                        "temp_name_collision",
                        "a temporary table name is already used.",
                        identity=target.identity,
                    ),
                )
            )
        working = source.table
        if source.table != target.table:
            connection.execute(f"ALTER TABLE {_quote(source.table)} RENAME TO {_quote(temp_table)}")
            steps.append(f"rename table {source.table} -> {temp_table}")
            working = temp_table
        for position, (old, new) in enumerate(resource.renames):
            temp_column = f"_codology_col_{index}_{position}"
            if not _unused_name(connection, temp_column, table=working):
                raise MigrationRejected(
                    (
                        diagnostic(
                            MigrationPhase.APPLY,
                            "temp_name_collision",
                            "a temporary column name is already used.",
                            identity=target.identity,
                        ),
                    )
                )
            connection.execute(
                f"ALTER TABLE {_quote(working)} RENAME COLUMN {_quote(old)} "
                f"TO {_quote(temp_column)}"
            )
            connection.execute(
                f"ALTER TABLE {_quote(working)} RENAME COLUMN {_quote(temp_column)} "
                f"TO {_quote(new)}"
            )
            steps.append(f"rename column {old} -> {new} on {working}")
        if working != target.table:
            connection.execute(f"ALTER TABLE {_quote(working)} RENAME TO {_quote(target.table)}")
            steps.append(f"rename table {working} -> {target.table}")
    for resource in resources:
        for item in resource.additions:
            if item.default is None:
                literal = "NULL"
            elif isinstance(item.default, str):
                literal = "'" + item.default.replace("'", "''") + "'"
            else:
                literal = str(item.default)
            connection.execute(
                f"ALTER TABLE {_quote(resource.after.table)} ADD COLUMN "
                f"{_quote(item.name)} {item.affinity} DEFAULT {literal}"
            )
            steps.append(f"add column {item.name} {item.affinity} on {resource.after.table}")
    return tuple(steps)


def apply_representation(
    connection: sqlite3.Connection, resources: Sequence[ResourcePlan]
) -> tuple[str, ...]:
    """Move declared field coefficients in the already renamed target tables.

    Each row is updated by its tenant and key, so keys, revisions, tenants,
    scopes, links and other fields are untouched. A coefficient that cannot be
    carried exactly refuses the whole migration inside the open transaction.
    """
    steps: list[str] = []
    for resource in resources:
        mapping = resource.after
        table = _quote(mapping.table)
        tenant = _quote(cast(str, mapping.tenant_column))
        key = _quote(mapping.key_column)
        for change in resource.conversions:
            column = _quote(change.field)
            rows = connection.execute(f"SELECT {tenant}, {key}, {column} FROM {table}").fetchall()
            changed = 0
            for tenant_value, key_value, stored in rows:
                try:
                    converted = convert_coefficient(stored, change)
                except ConversionRefused as error:
                    raise MigrationRejected(
                        (
                            diagnostic(
                                MigrationPhase.VERIFY,
                                error.code,
                                "a live coefficient cannot be carried to the target scale; "
                                "the whole migration is rolled back.",
                                identity=mapping.identity,
                                field=change.field,
                            ),
                        )
                    ) from error
                if converted == stored:
                    continue
                connection.execute(
                    f"UPDATE {table} SET {column} = ? WHERE {tenant} = ? AND {key} = ?",
                    (converted, tenant_value, key_value),
                )
                changed += 1
            steps.append(
                f"convert {change.field} scale {change.from_scale} -> {change.to_scale} "
                f"on {mapping.table} ({changed} rows)"
            )
    return tuple(steps)


def write_marker(connection: sqlite3.Connection, version: str, ddl_digest: str) -> None:
    now = datetime.now(UTC).isoformat(timespec="seconds")
    connection.execute(
        f"CREATE TABLE IF NOT EXISTS {_quote(_MARKER_TABLE)} ("
        "name TEXT PRIMARY KEY, schema_version TEXT NOT NULL, "
        "ddl_digest TEXT NOT NULL, applied_at TEXT NOT NULL)"
    )
    connection.execute(
        f"INSERT INTO {_quote(_MARKER_TABLE)} (name, schema_version, ddl_digest, applied_at) "
        "VALUES (?, ?, ?, ?) ON CONFLICT(name) DO UPDATE SET "
        "schema_version = excluded.schema_version, ddl_digest = excluded.ddl_digest, "
        "applied_at = excluded.applied_at",
        (_MARKER_ROW, version, ddl_digest, now),
    )


__all__ = [
    "AddColumn",
    "DataDigest",
    "MarkerState",
    "MigrationDiagnostic",
    "MigrationHost",
    "MigrationPhase",
    "MigrationPreflight",
    "MigrationRejected",
    "MigrationReport",
    "ResourcePlan",
    "SchemaMigration",
    "apply_ddl",
    "apply_representation",
    "audit_rows",
    "converted_rows",
    "ddl_digest",
    "digest_rows",
    "logical_rows",
    "marker_state",
    "open_readonly",
    "skipped_additions",
    "write_marker",
]
