"""PostgreSQL fixture for the shared value matrix on a real server schema."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import psycopg
from psycopg import sql
from psycopg.rows import DictRow, dict_row

from codology import OrderBy, Snapshot, bind_function, query, snapshot
from codology.adapters.value_codec import StorageProfile, ValueCodec
from codology.host.read.function_call import FunctionContract, FunctionResult
from codology.model.linking import LinkedDeclarations
from codology.read.query import QueryPage
from conformance.postgres import PostgresConfig, PostgresReadProvider, schema_for
from conformance.postgres_typed import PostgresTypedProvider, observer_snapshot
from conformance.value_matrix import (
    LOGICAL_FIELDS,
    PHYSICAL_COLUMNS,
    SUMMARY_KEY,
    VALUE_KEY,
    ValueAuthority,
    ValueRecord,
    authority,
    declarations,
    encoded_seed,
    field_map,
    function_contract,
    summary_call,
    value_codec,
)

TABLE = "value_matrix_records"

_SCHEMA = f"""
CREATE TABLE {TABLE} (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    version BIGINT NOT NULL,
    label_text TEXT NOT NULL,
    active_flag BOOLEAN NOT NULL,
    note_text TEXT,
    amount_minor BIGINT NOT NULL,
    rate_coeff BIGINT NOT NULL,
    effective_day BIGINT NOT NULL,
    created_us BIGINT NOT NULL,
    window_us BIGINT NOT NULL,
    count_value BIGINT NOT NULL,
    PRIMARY KEY (tenant, id)
);
"""


def _connect(dsn: str) -> psycopg.Connection[DictRow]:
    raw = psycopg.connect(dsn, row_factory=dict_row)  # pyright: ignore[reportArgumentType]
    return cast(psycopg.Connection[DictRow], raw)


def build_database(config: PostgresConfig, case: Path, codec: ValueCodec) -> str:
    schema = schema_for(case, config)
    rows = encoded_seed(codec)
    columns = (
        "id",
        "tenant",
        "scope",
        "version",
        *(PHYSICAL_COLUMNS[name] for name in LOGICAL_FIELDS),
    )
    with closing(_connect(config.writer_dsn)) as connection:
        connection.autocommit = True
        connection.execute(
            sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema))
        )
        connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        connection.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
        connection.execute(sql.SQL(_SCHEMA))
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
        statement = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
            sql.Identifier(TABLE),
            sql.SQL(", ").join(sql.Identifier(name) for name in columns),
            sql.SQL(", ").join(sql.Placeholder() for _ in columns),
        )
        with connection.cursor() as cursor:
            cursor.executemany(
                statement,
                tuple(
                    (
                        row["id"],
                        row["tenant"],
                        row["scope"],
                        row["version"],
                        *(row[name] for name in LOGICAL_FIELDS),
                    )
                    for row in rows
                ),
            )
    return schema


@dataclass(frozen=True, slots=True)
class PostgresValueFixture:
    config: PostgresConfig
    case: Path
    schema: str
    provider: PostgresTypedProvider
    codec: ValueCodec
    linked: LinkedDeclarations
    published: Snapshot
    bound: object
    contract: FunctionContract
    authority: ValueAuthority


def build(config: PostgresConfig, root: Path) -> PostgresValueFixture:
    root.mkdir(parents=True, exist_ok=True)
    case = root / f"value-matrix-{root.name}"
    codec = value_codec(StorageProfile.POSTGRESQL, TABLE)
    schema = build_database(config, case, codec)
    inner = PostgresReadProvider(config=config, case=case, maps=(field_map(TABLE),))
    provider = PostgresTypedProvider(
        inner, (codec,), config=config, schema=schema, maps=(field_map(TABLE),)
    )
    linked = declarations()
    published = snapshot(linked)
    bound = bind_function(published, SUMMARY_KEY)
    contract = function_contract(linked, published, bound, StorageProfile.POSTGRESQL)
    return PostgresValueFixture(
        config=config,
        case=case,
        schema=schema,
        provider=provider,
        codec=codec,
        linked=linked,
        published=published,
        bound=bound,
        contract=contract,
        authority=authority(),
    )


def read_page(
    fixture: PostgresValueFixture, *, limit: int = 10, cursor: str | None = None
) -> QueryPage[object]:
    return query(
        provider=fixture.provider,
        principal=fixture.authority.principal,
        grant=fixture.authority.grant,
        from_=VALUE_KEY,
        target=ValueRecord,
        order=OrderBy("id"),
        limit=limit,
        count_requested=True,
        cursor=cursor,
        policy=fixture.authority.policy,
    )


def summary(fixture: PostgresValueFixture) -> FunctionResult[object]:
    return summary_call(
        published=fixture.published,
        bound=fixture.bound,
        linked=fixture.linked,
        contract=fixture.contract,
        authority=fixture.authority,
        provider=fixture.provider,
    )


def raw_snapshot(fixture: PostgresValueFixture) -> Mapping[str, tuple[Mapping[str, object], ...]]:
    return observer_snapshot(fixture.config, fixture.schema, (TABLE,))


__all__ = [
    "TABLE",
    "PostgresValueFixture",
    "build",
    "build_database",
    "raw_snapshot",
    "read_page",
    "summary",
]
