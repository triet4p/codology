"""Isolated PostgreSQL FIELD fixture and a real secure-read adapter.

This module is conformance infrastructure, not a product provider. It opens a
server through psycopg 3 with dedicated writer, reader and observer roles, builds
FIELD tables in a private schema, and answers already-authorized reads with SQL
pushdown. Write, ledger and decision ports belong to later conformance work;
this adapter deliberately implements only the secure read ports.
"""

from __future__ import annotations

import hashlib
import importlib.util
import os
import platform
import re
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import LiteralString, cast

import psycopg
from psycopg import sql
from psycopg.rows import DictRow, dict_row

from codology.adapters.sqlite.provider import DuplicateKey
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
    issue_cursor,
    issue_provenance,
    issued_provenance,
)
from conformance.backends import POSTGRES_DRIVER, Backend, MissingPrecondition
from conformance.field_fixture import FIELD_MAPS, FIELD_SCHEMA, ORDER_FIELDS
from conformance.fieldmap import FieldMap, FixtureValueMismatch, MappingDrift
from conformance.fixtures import BUDGETS, ORDERS, BudgetSeed, OrderSeed

DSN_ENV = "CODOLOGY_TEST_POSTGRES_DSN"
READ_DSN_ENV = "CODOLOGY_TEST_POSTGRES_READ_DSN"
OBSERVER_DSN_ENV = "CODOLOGY_TEST_POSTGRES_OBSERVER_DSN"
SCHEMA_ENV = "CODOLOGY_TEST_POSTGRES_SCHEMA"
READER_ROLE_ENV = "CODOLOGY_TEST_POSTGRES_READER_ROLE"
OBSERVER_ROLE_ENV = "CODOLOGY_TEST_POSTGRES_OBSERVER_ROLE"
DEFAULT_SCHEMA_PREFIX = "codology_read_"
DEFAULT_READER_ROLE = "codology_reader"
DEFAULT_OBSERVER_ROLE = "codology_observer"

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_PG_TYPES: dict[type, frozenset[str]] = {
    str: frozenset({"text", "character varying"}),
    int: frozenset({"integer", "bigint", "smallint"}),
}


@dataclass(frozen=True, slots=True)
class PostgresConfig:
    """Role-separated endpoints and a private schema prefix from the host."""

    writer_dsn: str
    reader_dsn: str
    observer_dsn: str
    schema_prefix: str
    reader_role: str
    observer_role: str


@dataclass(frozen=True, slots=True)
class FixtureInfo:
    """Non-secret fingerprints and size of one seeded case schema."""

    schema: str
    ddl_sha256: str
    seed_sha256: str
    order_rows: int
    budget_rows: int


@dataclass(slots=True)
class ReadStatementLog:
    """Observation seam for the statements actually sent to the server."""

    statements: list[str] = field(default_factory=list[str])


def missing_preconditions() -> tuple[str, ...]:
    """Name missing driver and endpoint configuration without reading values."""
    missing: list[str] = []
    if importlib.util.find_spec(POSTGRES_DRIVER) is None:
        missing.append(f"{POSTGRES_DRIVER} 3 driver is not installed")
    for name in (DSN_ENV, READ_DSN_ENV, OBSERVER_DSN_ENV):
        if not os.environ.get(name):
            missing.append(f"endpoint role is not configured (set {name})")
    return tuple(missing)


def load_config() -> PostgresConfig:
    """Read role-separated endpoints from the host; never print or store them."""
    missing = missing_preconditions()
    if missing:
        raise MissingPrecondition(Backend.POSTGRESQL, missing)
    writer = os.environ.get(DSN_ENV)
    reader = os.environ.get(READ_DSN_ENV)
    observer = os.environ.get(OBSERVER_DSN_ENV)
    if writer is None or reader is None or observer is None:
        raise MissingPrecondition(Backend.POSTGRESQL, missing_preconditions())
    prefix = os.environ.get(SCHEMA_ENV, DEFAULT_SCHEMA_PREFIX)
    if not _IDENTIFIER.fullmatch(prefix) or len(prefix) > 40:
        raise ValueError("the configured schema prefix must be a short plain identifier.")
    reader_role = os.environ.get(READER_ROLE_ENV, DEFAULT_READER_ROLE)
    observer_role = os.environ.get(OBSERVER_ROLE_ENV, DEFAULT_OBSERVER_ROLE)
    for role in (reader_role, observer_role):
        if not _IDENTIFIER.fullmatch(role):
            raise ValueError("configured conformance role names must be plain identifiers.")
    return PostgresConfig(writer, reader, observer, prefix, reader_role, observer_role)


def schema_for(case: Path, config: PostgresConfig) -> str:
    """Map one case identifier to a private schema, independent of any file."""
    digest = hashlib.sha256(Path(case).name.encode()).hexdigest()[:12]
    return f"{config.schema_prefix}{digest}"


def _connect(dsn: str, schema: str | None = None) -> psycopg.Connection[DictRow]:
    # psycopg's stub models only the default tuple row factory; dict_row is
    # runtime-supported, so the cast records the actual row shape.
    raw = psycopg.connect(dsn, row_factory=dict_row)  # pyright: ignore[reportArgumentType]
    connection = cast(psycopg.Connection[DictRow], raw)
    if schema is not None:
        connection.execute(sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(schema)))
    return connection


def _columns(names: Sequence[str]) -> sql.Composed:
    return sql.SQL(", ").join(sql.Identifier(name) for name in names)


def _seed_values(row: OrderSeed | BudgetSeed) -> tuple[object, ...]:
    if isinstance(row, OrderSeed):
        return (
            row.key,
            row.tenant,
            row.scope,
            row.status,
            row.approved_amount,
            row.created_at,
            row.version,
        )
    return (row.key, row.tenant, row.scope, row.ceiling, row.reserved, row.version)


def _as_int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise FixtureValueMismatch("a fixture integer column held a non-integer value.")
    return value


def _seed_table(
    connection: psycopg.Connection[DictRow],
    mapping: FieldMap,
    names: tuple[str, ...],
    rows: Sequence[OrderSeed | BudgetSeed],
) -> None:
    statement = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
        sql.Identifier(mapping.table),
        _columns(tuple(mapping.physical(name) for name in names)),
        sql.SQL(", ").join(sql.Placeholder() for _ in names),
    )
    with connection.cursor() as cursor:
        cursor.executemany(statement, tuple(_seed_values(row) for row in rows))


def validate_schema(
    config: PostgresConfig, schema: str, maps: Sequence[FieldMap] = FIELD_MAPS
) -> None:
    """Preflight the physical DDL before exposing any row."""
    with closing(_connect(config.observer_dsn)) as connection:
        for mapping in maps:
            found = connection.execute(
                "SELECT column_name, data_type FROM information_schema.columns "
                "WHERE table_schema = %s AND table_name = %s",
                (schema, mapping.table),
            ).fetchall()
            columns = {str(row["column_name"]): str(row["data_type"]) for row in found}
            if not columns:
                raise MappingDrift(f"the fixture table for {mapping.identity!r} is absent.")
            for declared, physical in mapping.fields.items():
                storage = columns.get(physical)
                if storage is None:
                    raise MappingDrift(f"mapped field {declared!r} is absent from the DDL.")
                expected_type = mapping.value_types.get(declared)
                accepted = _PG_TYPES.get(expected_type) if expected_type is not None else None
                if accepted is not None and storage not in accepted:
                    raise MappingDrift(f"mapped field {declared!r} has an unexpected storage type.")


def build_fixture(
    config: PostgresConfig,
    case: Path,
    *,
    ddl: str = FIELD_SCHEMA,
    maps: Sequence[FieldMap] = FIELD_MAPS,
    orders: Sequence[OrderSeed] = ORDERS,
    budgets: Sequence[BudgetSeed] = BUDGETS,
) -> FixtureInfo:
    """Create and seed one private schema on a dedicated writer endpoint."""
    schema = schema_for(case, config)
    by_identity = {mapping.identity: mapping for mapping in maps}
    order_map = by_identity[ORDER_FIELDS.identity]
    budget_map = next(mapping for mapping in maps if mapping.identity != ORDER_FIELDS.identity)
    with closing(_connect(config.writer_dsn)) as connection:
        connection.autocommit = True
        connection.execute(
            sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema))
        )
        connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        connection.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
        connection.execute(sql.SQL(cast(LiteralString, ddl)))
        connection.execute(
            sql.SQL("GRANT USAGE ON SCHEMA {} TO {}, {}").format(
                sql.Identifier(schema),
                sql.Identifier(config.reader_role),
                sql.Identifier(config.observer_role),
            )
        )
        connection.execute(
            sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA {} TO {}, {}").format(
                sql.Identifier(schema),
                sql.Identifier(config.reader_role),
                sql.Identifier(config.observer_role),
            )
        )
        _seed_table(
            connection,
            order_map,
            ("id", "tenant", "scope", "status", "approved_amount", "created_at", "version"),
            orders,
        )
        _seed_table(
            connection,
            budget_map,
            ("id", "tenant", "scope", "ceiling", "reserved", "version"),
            budgets,
        )
    seed = (
        tuple((row.key, row.tenant, row.scope, row.status, row.version) for row in orders),
        tuple((row.key, row.tenant, row.scope, row.version) for row in budgets),
    )
    return FixtureInfo(
        schema=schema,
        ddl_sha256=hashlib.sha256(ddl.encode()).hexdigest(),
        seed_sha256=hashlib.sha256(repr(seed).encode()).hexdigest(),
        order_rows=len(orders),
        budget_rows=len(budgets),
    )


def _predicate(
    predicate: QueryPredicate, mapping: FieldMap
) -> tuple[sql.Composed, tuple[object, ...]]:
    if type(predicate) is Comparison:
        operator = {
            "==": sql.SQL("="),
            "!=": sql.SQL("<>"),
            ">": sql.SQL(">"),
            ">=": sql.SQL(">="),
            "<": sql.SQL("<"),
            "<=": sql.SQL("<="),
        }[predicate.op]
        return (
            sql.SQL("{} {} %s").format(sql.Identifier(mapping.physical(predicate.field)), operator),
            (predicate.value,),
        )
    if type(predicate) is AllOf:
        clauses: list[sql.Composed] = []
        parameters: list[object] = []
        for part in predicate.parts:
            clause, values = _predicate(part, mapping)
            clauses.append(clause)
            parameters.extend(values)
        return sql.SQL(" AND ").join(clauses), tuple(parameters)
    raise UnsupportedSecureQuery(f"unsupported predicate type {type(predicate).__name__}.")


class PostgresReadProvider:
    """Answer authorized reads with one scoped SQL statement per query."""

    def __init__(
        self,
        *,
        config: PostgresConfig,
        case: Path,
        maps: Sequence[FieldMap] = FIELD_MAPS,
        statement_log: ReadStatementLog | None = None,
    ) -> None:
        self.schema = schema_for(case, config)
        self.dsn = config.reader_dsn
        self._log = statement_log
        self._maps: dict[str, FieldMap] = {}
        for mapping in maps:
            if mapping.identity in self._maps:
                raise MappingDrift(f"resource {mapping.identity!r} is mapped twice.")
            self._maps[mapping.identity] = mapping
        validate_schema(config, self.schema, maps)

    def _statement(
        self,
        statement: sql.Composed,
        connection: psycopg.Connection[DictRow],
        parameters: tuple[object, ...] = (),
    ) -> psycopg.Cursor[DictRow]:
        text = statement.as_string(connection)
        if self._log is not None:
            self._log.statements.append(text)
        return connection.execute(statement, parameters)

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        mapping = self._maps.get(request.definition.identity)
        if mapping is None or mapping.definition_version != request.definition.version:
            raise UnsupportedSecureQuery(
                f"no conformance-proven read mapping for "
                f"{request.definition.identity!r}@{request.definition.version!r}."
            )
        if request.traverse is not None:
            raise UnsupportedSecureQuery(
                f"traversal {request.traverse!r} has no conformance-proven pushdown "
                "in this adapter."
            )

        key_column = mapping.key_column
        version_column = mapping.version_column
        tenant_column = mapping.tenant_column
        scope_column = mapping.scope_column
        order_column = mapping.physical(request.order.field)
        selected = tuple(
            dict.fromkeys(
                [
                    key_column,
                    version_column,
                    *mapping.fields.values(),
                    tenant_column,
                    scope_column,
                    order_column,
                ]
            )
        )
        predicates = [
            sql.SQL("{} = %s").format(sql.Identifier(tenant_column)),
            sql.SQL("{} IN ({})").format(
                sql.Identifier(scope_column),
                sql.SQL(", ").join(sql.Placeholder() for _ in request.grant.scopes),
            ),
        ]
        parameters: list[object] = [request.grant.tenant, *request.grant.scopes]
        if order_column != key_column:
            predicates.append(sql.SQL("{} IS NOT NULL").format(sql.Identifier(order_column)))
        if request.predicate is not None:
            clause, values = _predicate(request.predicate, mapping)
            predicates.append(clause)
            parameters.extend(values)
        filtered = sql.SQL(" AND ").join(predicates)
        filtered_parameters = tuple(parameters)

        with closing(_connect(self.dsn)) as connection:  # noqa: SIM117
            with connection.transaction():
                connection.execute(
                    sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(self.schema))
                )
                duplicate = self._statement(
                    sql.SQL(
                        "SELECT {key} FROM {table} WHERE {tenant} = %s "
                        "GROUP BY {key} HAVING COUNT(*) > 1 LIMIT 1"
                    ).format(
                        key=sql.Identifier(key_column),
                        table=sql.Identifier(mapping.table),
                        tenant=sql.Identifier(tenant_column),
                    ),
                    connection,
                    (request.grant.tenant,),
                ).fetchone()
                if duplicate is not None:
                    raise DuplicateKey(
                        "the requested set has a duplicate canonical key in its tenant."
                    )

                count: int | None = None
                if request.count_requested:
                    found = self._statement(
                        sql.SQL("SELECT COUNT(*) FROM {table} WHERE {where}").format(
                            table=sql.Identifier(mapping.table), where=filtered
                        ),
                        connection,
                        filtered_parameters,
                    ).fetchone()
                    assert found is not None
                    count = _as_int(found["count"])

                paged = filtered
                if request.after is not None:
                    operator = sql.SQL(">") if request.order.direction == "asc" else sql.SQL("<")
                    paged = sql.SQL(
                        "{where} AND ({order} {op} %s OR ({order} = %s AND {key} > %s))"
                    ).format(
                        where=filtered,
                        order=sql.Identifier(order_column),
                        op=operator,
                        key=sql.Identifier(key_column),
                    )
                    parameters.extend(
                        [request.after.order_value, request.after.order_value, request.after.key]
                    )
                direction = sql.SQL("ASC") if request.order.direction == "asc" else sql.SQL("DESC")
                fetched = self._statement(
                    sql.SQL(
                        "SELECT {selected} FROM {table} WHERE {where} "
                        "ORDER BY {order} {direction}, {key} ASC LIMIT %s"
                    ).format(
                        selected=_columns(selected),
                        table=sql.Identifier(mapping.table),
                        where=paged,
                        order=sql.Identifier(order_column),
                        direction=direction,
                        key=sql.Identifier(key_column),
                    ),
                    connection,
                    (*parameters, request.limit + 1),
                ).fetchall()

        page = fetched[: request.limit]
        rows = tuple(
            self._row(request, mapping, selected, cast(Mapping[str, object], record))
            for record in page
        )
        next_cursor: str | None = None
        if len(fetched) > request.limit and rows:
            next_cursor = issue_cursor(
                request.cursor_scope,
                cast(str | int, page[-1][order_column]),
                rows[-1].key,
            )
        return QueryPage(rows=rows, count=count, next_cursor=next_cursor)

    def _row(
        self,
        request: QueryRequest,
        mapping: FieldMap,
        selected: tuple[str, ...],
        raw: Mapping[str, object],
    ) -> QueryRow[object]:
        values = mapping.declared_values({name: raw[name] for name in selected})
        mapping.check_values(values)
        return QueryRow.issue(
            request.definition,
            str(raw[mapping.key_column]),
            _as_int(raw[mapping.version_column]),
            values,
            provenance=issue_provenance(
                str(raw[mapping.tenant_column]),
                (str(raw[mapping.scope_column]),),
            ),
        )

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None:
        provenance = issued_provenance(ref)
        if (
            not is_issued_ref(ref)
            or provenance is None
            or provenance.tenant != grant.tenant
            or not (set(provenance.scopes) & set(grant.scopes))
            or ref.definition != grant.definition
        ):
            return None
        mapping = self._maps.get(ref.definition.identity)
        if mapping is None:
            raise UnsupportedSecureQuery(
                "no scoped read mapping for "
                f"{ref.definition.identity!r}@{ref.definition.version!r}."
            )
        selected = tuple(dict.fromkeys(mapping.fields.values()))
        read_columns = (*selected, mapping.tenant_column, mapping.scope_column)
        with closing(_connect(self.dsn)) as connection:  # noqa: SIM117
            with connection.transaction():
                connection.execute(
                    sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(self.schema))
                )
                duplicates = self._statement(
                    sql.SQL(
                        "SELECT COUNT(*) FROM {table} WHERE {tenant} = %s AND {key} = %s"
                    ).format(
                        table=sql.Identifier(mapping.table),
                        tenant=sql.Identifier(mapping.tenant_column),
                        key=sql.Identifier(mapping.key_column),
                    ),
                    connection,
                    (grant.tenant, ref.key),
                ).fetchone()
                assert duplicates is not None
                if _as_int(duplicates["count"]) != 1:
                    return None
                found = self._statement(
                    sql.SQL(
                        "SELECT {columns} FROM {table} WHERE {tenant} = %s "
                        "AND {scope} IN ({scopes}) AND {key} = %s"
                    ).format(
                        columns=_columns(read_columns),
                        table=sql.Identifier(mapping.table),
                        tenant=sql.Identifier(mapping.tenant_column),
                        scope=sql.Identifier(mapping.scope_column),
                        scopes=sql.SQL(", ").join(sql.Placeholder() for _ in grant.scopes),
                        key=sql.Identifier(mapping.key_column),
                    ),
                    connection,
                    (grant.tenant, *grant.scopes, ref.key),
                ).fetchone()
        if found is None:
            return None
        return self._row(
            QueryRequest(
                definition=ref.definition,
                grant=grant,
                predicate=None,
                order=OrderBy(mapping.key_field),
                after=None,
                limit=1,
                count_requested=False,
                traverse=None,
                cursor_scope="",
            ),
            mapping,
            selected,
            cast(Mapping[str, object], found),
        )


class PostgresObserver:
    """Independent reader on the observer role, outside the engine session."""

    def __init__(self, config: PostgresConfig, case: Path) -> None:
        self.schema = schema_for(case, config)
        self.dsn = config.observer_dsn
        self._tables: Mapping[str, tuple[str, FieldMap | None, str]] = {
            "purchase_orders": (ORDER_FIELDS.table, ORDER_FIELDS, "id"),
            "budgets": (FIELD_MAPS[1].table, FIELD_MAPS[1], "id"),
            "request_ledger": ("ledger_entry", None, "request_key"),
        }

    def _spec(self, table: str) -> tuple[str, FieldMap | None, str]:
        try:
            return self._tables[table]
        except KeyError:
            raise ValueError(f"table {table!r} is not part of the FIELD fixture") from None

    def _connect(self) -> psycopg.Connection[DictRow]:
        return _connect(self.dsn, self.schema)

    def row(self, table: str, key: str) -> Mapping[str, object] | None:
        name, mapping, key_field = self._spec(table)
        column = key_field if mapping is None else mapping.physical(key_field)
        with closing(self._connect()) as connection:
            found = connection.execute(
                sql.SQL("SELECT * FROM {} WHERE {} = %s").format(
                    sql.Identifier(name), sql.Identifier(column)
                ),
                (key,),
            ).fetchone()
        if found is None:
            return None
        raw = cast(Mapping[str, object], found)
        return raw if mapping is None else mapping.declared_values(raw)

    def rows(self, table: str) -> tuple[Mapping[str, object], ...]:
        name, mapping, key_field = self._spec(table)
        column = key_field if mapping is None else mapping.physical(key_field)
        with closing(self._connect()) as connection:
            found = connection.execute(
                sql.SQL("SELECT * FROM {} ORDER BY {}").format(
                    sql.Identifier(name), sql.Identifier(column)
                )
            ).fetchall()
        return tuple(
            cast(Mapping[str, object], row)
            if mapping is None
            else mapping.declared_values(cast(Mapping[str, object], row))
            for row in found
        )

    def count(self, table: str) -> int:
        name, _, _ = self._spec(table)
        with closing(self._connect()) as connection:
            found = connection.execute(
                sql.SQL("SELECT COUNT(*) FROM {}").format(sql.Identifier(name))
            ).fetchone()
        assert found is not None
        return _as_int(found["count"])


def server_record(config: PostgresConfig) -> Mapping[str, str]:
    """Observable environment facts; DSNs and secrets are never returned."""
    with closing(_connect(config.writer_dsn)) as connection:
        row = connection.execute(
            "SELECT version() AS server, current_setting('transaction_isolation') AS isolation"
        ).fetchone()
    assert row is not None
    return {
        "python": platform.python_version(),
        "os": f"{platform.system()} {platform.release()}",
        "driver": str(psycopg.__version__),
        "server": str(row["server"]),
        "isolation": str(row["isolation"]),
        "schema_prefix": config.schema_prefix,
    }


def corrupt_ddl(ddl: str = FIELD_SCHEMA) -> str:
    """A schema variant without canonical uniqueness, for fail-closed checks."""
    return ddl.replace(",\n    PRIMARY KEY (tenant_id, po_key)", "")


__all__ = [
    "DSN_ENV",
    "OBSERVER_DSN_ENV",
    "READ_DSN_ENV",
    "SCHEMA_ENV",
    "FixtureInfo",
    "PostgresConfig",
    "PostgresObserver",
    "PostgresReadProvider",
    "ReadStatementLog",
    "build_fixture",
    "corrupt_ddl",
    "load_config",
    "missing_preconditions",
    "schema_for",
    "server_record",
    "validate_schema",
]
