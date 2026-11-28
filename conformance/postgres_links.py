"""PostgreSQL physical Link RI fixture for the cross-backend record.

The many-to-one source-side foreign key and the one-to-one target uniqueness are
enforced by PostgreSQL DDL, matching the shipped SQLite link fixture's intent.
The declaration, binding and visibility come from ``conformance.links``; only
the physical schema, provider session and observer are new here.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import closing
from pathlib import Path
from typing import LiteralString, cast

import psycopg
from psycopg import sql
from psycopg.rows import DictRow, dict_row

from conformance.links import (
    ACCOUNTS,
    LINK_BUDGETS,
    LINK_ORDERS,
    PROFILES,
)
from conformance.postgres import PostgresConfig, schema_for

MANY_SCHEMA = """
CREATE TABLE budgets (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    ceiling INTEGER NOT NULL,
    reserved INTEGER NOT NULL,
    version INTEGER NOT NULL,
    PRIMARY KEY (tenant, id)
);
CREATE TABLE purchase_orders (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    status TEXT NOT NULL,
    approved_amount INTEGER,
    created_at INTEGER NOT NULL,
    version INTEGER NOT NULL,
    budget_id TEXT,
    PRIMARY KEY (tenant, id),
    FOREIGN KEY (tenant, budget_id) REFERENCES budgets (tenant, id)
);
"""

ONE_SCHEMA = """
CREATE TABLE billing_profiles (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    tier TEXT NOT NULL,
    version INTEGER NOT NULL,
    PRIMARY KEY (tenant, id)
);
CREATE TABLE ledger_accounts (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    status TEXT NOT NULL,
    profile_id TEXT,
    version INTEGER NOT NULL,
    PRIMARY KEY (tenant, id),
    UNIQUE (tenant, profile_id),
    FOREIGN KEY (tenant, profile_id) REFERENCES billing_profiles (tenant, id)
);
"""

__all__ = ["build_fixture", "insert_row", "independent_state", "MANY_SCHEMA", "ONE_SCHEMA"]


def _connect(dsn: str) -> psycopg.Connection[DictRow]:
    raw = psycopg.connect(dsn, row_factory=dict_row)  # pyright: ignore[reportArgumentType]
    return cast(psycopg.Connection[DictRow], raw)


def build_fixture(
    config: PostgresConfig, case: Path, *, one_to_one: bool = False
) -> Mapping[str, str]:
    """Create one isolated schema with physical link constraints and seed rows."""
    schema = schema_for(case, config)
    ddl = ONE_SCHEMA if one_to_one else MANY_SCHEMA
    with closing(_connect(config.writer_dsn)) as connection:
        connection.autocommit = True
        connection.execute(
            sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema))
        )
        connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        connection.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
        connection.execute(sql.SQL(cast(LiteralString, ddl)))
        for role in (config.reader_role, config.observer_role):
            connection.execute(
                sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(
                    sql.Identifier(schema), sql.Identifier(role)
                )
            )
            connection.execute(
                sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA {} TO {}").format(
                    sql.Identifier(schema), sql.Identifier(role)
                )
            )
        if one_to_one:
            for row in PROFILES:
                connection.execute(
                    "INSERT INTO billing_profiles (id, tenant, scope, tier, version) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    (row.key, row.tenant, row.scope, row.tier, row.version),
                )
            for row in ACCOUNTS:
                connection.execute(
                    "INSERT INTO ledger_accounts (id, tenant, scope, status, profile_id, version) "
                    "VALUES (%s, %s, %s, %s, %s, %s)",
                    (row.key, row.tenant, row.scope, row.status, row.profile_id, row.version),
                )
        else:
            for row in LINK_BUDGETS:
                connection.execute(
                    "INSERT INTO budgets (id, tenant, scope, ceiling, reserved, version) "
                    "VALUES (%s, %s, %s, %s, %s, %s)",
                    row,
                )
            for row in LINK_ORDERS:
                connection.execute(
                    "INSERT INTO purchase_orders (id, tenant, scope, status, approved_amount, "
                    "created_at, version, budget_id) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        row.key,
                        row.tenant,
                        row.scope,
                        row.status,
                        None,
                        row.created_at,
                        row.version,
                        row.budget_id,
                    ),
                )
    return {
        "schema": schema,
        "ddl_sha256": __import__("hashlib").sha256(ddl.encode()).hexdigest(),
        "mode": "one-to-one" if one_to_one else "many-to-one",
    }


def insert_row(config: PostgresConfig, case: Path, table: str, values: tuple[object, ...]) -> None:
    """Attempt one guarded synthetic insert; a constraint failure propagates."""
    schema = schema_for(case, config)
    columns = {
        "purchase_orders": (
            "id",
            "tenant",
            "scope",
            "status",
            "approved_amount",
            "created_at",
            "version",
            "budget_id",
        ),
        "budgets": ("id", "tenant", "scope", "ceiling", "reserved", "version"),
        "ledger_accounts": ("id", "tenant", "scope", "status", "profile_id", "version"),
        "billing_profiles": ("id", "tenant", "scope", "tier", "version"),
    }[table]
    with closing(_connect(config.writer_dsn)) as connection:
        connection.autocommit = True
        connection.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
        connection.execute(
            sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                sql.Identifier(table),
                sql.SQL(", ").join(sql.Identifier(name) for name in columns),
                sql.SQL(", ").join(sql.Placeholder() for _ in columns),
            ),
            values,
        )


def independent_state(config: PostgresConfig, case: Path, table: str) -> tuple[object, ...]:
    """Read link state on the observer role, outside every writer session."""
    schema = schema_for(case, config)
    with closing(_connect(config.observer_dsn)) as connection:
        connection.execute(sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(schema)))
        rows = connection.execute(
            sql.SQL("SELECT * FROM {} ORDER BY id").format(sql.Identifier(table))
        ).fetchall()
    return tuple((str(row["id"]), row.get("budget_id"), row.get("profile_id")) for row in rows)
