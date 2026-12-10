"""Independent read-only observation of one queue database file.

The observer opens the file through a separate ``mode=ro`` connection with
``query_only`` on and derives every expectation from the pinned contract
descriptor and the checked-in fixture manifest. It never imports the
migrator, never writes, and reports raw schema, row, canonical-key,
foreign-key and marker state so a caller can compare snapshots taken at
different times without trusting the component that produced the file.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from examples.domain_read.manifest import load_manifest
from examples.inbox_contract import contract as descriptor

ADJUNCT_TABLES = ("request_ledger", "audit_log", "outbox")
_MARKER_TABLE = "codology_schema_version"
_MARKER_ROW = "schema"


def connect_readonly(path: Path) -> sqlite3.Connection:
    """Open a separate read-only connection; observation can never write."""
    connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    connection.execute("PRAGMA query_only = ON")
    enabled = connection.execute("PRAGMA query_only").fetchone()
    if enabled is None or int(cast(int, enabled[0])) != 1:
        connection.close()
        raise ValueError("the read-only observer connection refused query_only.")
    return connection


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _stable(value: object) -> object:
    if isinstance(value, bytes):
        return value.hex()
    if value is None or isinstance(value, (str, int, float)):
        return value
    return str(value)


def _row_sort_key(row: tuple[object, ...]) -> str:
    return json.dumps(row, separators=(",", ":"), default=str)


@dataclass(frozen=True, slots=True)
class Observation:
    """Raw state of one database file at one moment, digest included."""

    domain: str
    layout: str
    tables: tuple[str, ...]
    columns: Mapping[str, tuple[tuple[str, str, int], ...]]
    rows: Mapping[str, tuple[tuple[object, ...], ...]]
    canonical: Mapping[str, tuple[object, ...]]
    adjunct_rows: Mapping[str, tuple[tuple[object, ...], ...]]
    foreign_key_check: tuple[tuple[object, ...], ...]
    integrity_check: str
    marker: tuple[str, str] | None
    ddl_digest: str
    digest: str


def expected_canonical(domain: str) -> dict[str, tuple[object, ...]]:
    """Canonical ``(identity, tenant, key)`` rows pinned by the fixture seed."""
    spec = load_manifest().domain(domain)
    expected: dict[str, tuple[object, ...]] = {}
    for row in spec.rows:
        tenant = row.tenant or spec.tenant
        scope = row.scope or spec.scope
        identity_key = f"{row.member}|{tenant}|{row.key}"
        expected[identity_key] = (row.revision, scope, row.status, row.submitted_at)
    return expected


def _baseline_bindings(domain: str, layout: str) -> Mapping[str, Mapping[str, object]]:
    return descriptor.BINDINGS["baseline"][domain][layout]


def _canonical_rows(
    connection: sqlite3.Connection, domain: str, layout: str
) -> dict[str, tuple[object, ...]]:
    canonical: dict[str, tuple[object, ...]] = {}
    bindings = _baseline_bindings(domain, layout)
    for identity in sorted(bindings):
        binding = bindings[identity]
        table = cast(str, binding["table"])
        tenant = cast(str, binding["tenant"])
        key_column = cast(str, binding["key"])
        revision = cast(str, binding["revision"])
        scope = cast(str, binding["scope"])
        status = cast(str, binding["status"])
        submitted_at = cast(str, binding["submitted_at"])
        statement = (
            f"SELECT {_quote(tenant)}, {_quote(key_column)}, {_quote(revision)}, "
            f"{_quote(scope)}, {_quote(status)}, {_quote(submitted_at)} "
            f"FROM {_quote(table)} ORDER BY {_quote(tenant)}, {_quote(key_column)}"
        )
        for row in connection.execute(statement):
            identity_key = f"{identity}|{row[0]}|{row[1]}"
            canonical[identity_key] = (
                _stable(row[2]),
                _stable(row[3]),
                _stable(row[4]),
                _stable(row[5]),
            )
    return canonical


def _marker(connection: sqlite3.Connection) -> tuple[str, str] | None:
    found = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
        (_MARKER_TABLE,),
    ).fetchone()
    if found is None:
        return None
    row = connection.execute(
        f"SELECT schema_version, ddl_digest FROM {_quote(_MARKER_TABLE)} WHERE name = ?",
        (_MARKER_ROW,),
    ).fetchone()
    if row is None:
        return None
    return (str(row[0]), str(row[1]))


def _ddl_digest(connection: sqlite3.Connection) -> str:
    rows = connection.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_master "
        "WHERE name != ? AND tbl_name != ? ORDER BY type, name",
        (_MARKER_TABLE, _MARKER_TABLE),
    ).fetchall()
    payload = json.dumps(rows, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def observe(path: Path, domain: str, layout: str) -> Observation:
    """Read one database file raw through a read-only connection."""
    with closing(connect_readonly(path)) as connection:
        integrity_row = connection.execute("PRAGMA integrity_check").fetchone()
        integrity = "" if integrity_row is None else str(integrity_row[0])
        foreign_keys = tuple(
            tuple(_stable(value) for value in row)
            for row in connection.execute("PRAGMA foreign_key_check").fetchall()
        )
        tables = tuple(
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        )
        columns: dict[str, tuple[tuple[str, str, int], ...]] = {}
        rows: dict[str, tuple[tuple[object, ...], ...]] = {}
        for table in tables:
            columns[table] = tuple(
                (str(row[1]), str(row[2]), int(row[3]))
                for row in connection.execute(f"PRAGMA table_info({_quote(table)})").fetchall()
            )
            if table == _MARKER_TABLE:
                # The applied-at stamp is wall-clock noise; the sealed state
                # of the marker is its version and checked DDL digest only.
                statement = f"SELECT name, schema_version, ddl_digest FROM {_quote(table)}"
            else:
                statement = f"SELECT * FROM {_quote(table)}"
            fetched = [
                tuple(_stable(value) for value in row)
                for row in connection.execute(statement).fetchall()
            ]
            fetched.sort(key=_row_sort_key)
            rows[table] = tuple(fetched)
        canonical = _canonical_rows(connection, domain, layout)
        marker = _marker(connection)
        digest_ddl = _ddl_digest(connection)
    adjunct = {name: rows.get(name, ()) for name in ADJUNCT_TABLES}
    payload = {
        "domain": domain,
        "layout": layout,
        "tables": tables,
        "columns": columns,
        "rows": rows,
        "canonical": canonical,
        "foreign_key_check": foreign_keys,
        "integrity_check": integrity,
        "marker": marker,
        "ddl_digest": digest_ddl,
    }
    digest = hashlib.sha256(
        json.dumps(payload, separators=(",", ":"), sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()
    return Observation(
        domain=domain,
        layout=layout,
        tables=tables,
        columns=columns,
        rows=rows,
        canonical=canonical,
        adjunct_rows=adjunct,
        foreign_key_check=foreign_keys,
        integrity_check=integrity,
        marker=marker,
        ddl_digest=digest_ddl,
        digest=digest,
    )


__all__ = [
    "ADJUNCT_TABLES",
    "Observation",
    "connect_readonly",
    "expected_canonical",
    "observe",
]
