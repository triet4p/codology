"""Physical SQLite layouts for the combined traversal and queue library.

Both layouts keep the declared graph and logical seed keys unchanged. Each
queue-member table carries the member as a composite foreign key over
``(tenant, member)`` in the same file and tenant/scope as the member table,
which is the physical carrier of the two declared member edges. The
remapped layout renames every table and relationship column; its member
table names stay distinct from the governed-read remapped names.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from codology.read.mapping import ResourceBinding
from codology.read.query import LinkBinding
from examples.library_queue_traversal.declarations import BR, ILL, MEMBER

TENANT = "tenant-guide"
SCOPE = "scope-guide"
OTHER_TENANT = "tenant-other"
OTHER_SCOPE = "scope-other"
SESSION = "sqlite:library-queue-traversal"

PRIMARY = "primary"
REMAPPED = "remapped"


@dataclass(frozen=True, slots=True)
class Layout:
    """Physical names for one layout of the combined library."""

    name: str
    member_table: str
    book_reservation_table: str
    interlibrary_loan_table: str
    shape_table: str
    key_column: str
    version_column: str
    tenant_column: str
    scope_column: str
    status_column: str
    submitted_column: str
    carrier_column: str


LAYOUTS: dict[str, Layout] = {
    PRIMARY: Layout(
        name=PRIMARY,
        member_table="queue_members",
        book_reservation_table="queue_book_reservations",
        interlibrary_loan_table="queue_interlibrary_loans",
        shape_table="queue_shape_reservations",
        key_column="id",
        version_column="version",
        tenant_column="tenant",
        scope_column="scope",
        status_column="status",
        submitted_column="submitted_at",
        carrier_column="member_id",
    ),
    REMAPPED: Layout(
        name=REMAPPED,
        member_table="queue_member_record_v2",
        book_reservation_table="queue_reservation_entry_v2",
        interlibrary_loan_table="queue_loan_entry_v2",
        shape_table="queue_shape_reservation_v2",
        key_column="record_no",
        version_column="record_version",
        tenant_column="tenant_id",
        scope_column="scope_id",
        status_column="status",
        submitted_column="submitted_at",
        carrier_column="member_ref",
    ),
}


def layout_for(name: str) -> Layout:
    try:
        return LAYOUTS[name]
    except KeyError:
        raise ValueError(f"unknown combined library layout: {name!r}") from None


def bindings(layout_name: str = PRIMARY) -> tuple[ResourceBinding, ...]:
    """Bind Member and both queue members to one physical layout."""
    layout = layout_for(layout_name)
    queue_columns = (layout.status_column, layout.submitted_column, layout.carrier_column)
    return (
        ResourceBinding(
            MEMBER.identity,
            MEMBER.version,
            layout.member_table,
            ("label",),
            key_column=layout.key_column,
            version_column=layout.version_column,
            tenant_column=layout.tenant_column,
            scope_column=layout.scope_column,
            links=(
                LinkBinding(
                    "book_reservations",
                    BR,
                    "navigable",
                    layout.carrier_column,
                    foreign_key_side="target",
                ),
                LinkBinding(
                    "interlibrary_loans",
                    ILL,
                    "navigable",
                    layout.carrier_column,
                    foreign_key_side="target",
                ),
            ),
        ),
        ResourceBinding(
            BR.identity,
            BR.version,
            layout.book_reservation_table,
            queue_columns,
            key_column=layout.key_column,
            version_column=layout.version_column,
            tenant_column=layout.tenant_column,
            scope_column=layout.scope_column,
        ),
        ResourceBinding(
            ILL.identity,
            ILL.version,
            layout.interlibrary_loan_table,
            queue_columns,
            key_column=layout.key_column,
            version_column=layout.version_column,
            tenant_column=layout.tenant_column,
            scope_column=layout.scope_column,
        ),
    )


def _schema(layout: Layout) -> str:
    carrier_fk = (
        f"FOREIGN KEY ({layout.tenant_column}, {layout.carrier_column}) "
        f"REFERENCES {layout.member_table} ({layout.tenant_column}, {layout.key_column})"
    )
    member_columns = (
        f"{layout.key_column} TEXT NOT NULL, {layout.tenant_column} TEXT NOT NULL, "
        f"{layout.scope_column} TEXT NOT NULL, label TEXT NOT NULL, "
        f"{layout.version_column} INTEGER NOT NULL, "
        f"PRIMARY KEY ({layout.tenant_column}, {layout.key_column})"
    )
    queue_columns = (
        f"{layout.key_column} TEXT NOT NULL, {layout.tenant_column} TEXT NOT NULL, "
        f"{layout.scope_column} TEXT NOT NULL, {layout.status_column} TEXT NOT NULL, "
        f"{layout.submitted_column} TEXT NOT NULL, {layout.version_column} INTEGER NOT NULL, "
        f"{layout.carrier_column} TEXT NOT NULL, {carrier_fk}, "
        f"PRIMARY KEY ({layout.tenant_column}, {layout.key_column})"
    )
    shape_columns = (
        f"{layout.key_column} TEXT NOT NULL, {layout.tenant_column} TEXT NOT NULL, "
        f"{layout.scope_column} TEXT NOT NULL, {layout.status_column} TEXT NOT NULL, "
        f"{layout.submitted_column} TEXT NOT NULL, {layout.version_column} INTEGER NOT NULL, "
        f"note TEXT NOT NULL DEFAULT 'canary', "
        f"PRIMARY KEY ({layout.tenant_column}, {layout.key_column})"
    )
    return (
        f"CREATE TABLE {layout.member_table} ({member_columns});"
        f"CREATE TABLE {layout.book_reservation_table} ({queue_columns});"
        f"CREATE TABLE {layout.interlibrary_loan_table} ({queue_columns});"
        f"CREATE TABLE {layout.shape_table} ({shape_columns});"
    )


# (key, tenant, scope, status, submitted_at, carrier member)
_BOOK_RESERVATIONS: tuple[tuple[str, str, str, str, str, str], ...] = (
    ("BR-1", TENANT, SCOPE, "PENDING_REVIEW", "2026-01-01T09:00:00Z", "M-1"),
    ("BR-2", TENANT, SCOPE, "PENDING_REVIEW", "2026-01-01T08:00:00Z", "M-1"),
    ("BR-3", TENANT, SCOPE, "PENDING_REVIEW", "2026-01-01T08:30:00Z", "M-2"),
    ("BR-4", TENANT, SCOPE, "APPROVED", "2026-01-01T07:00:00Z", "M-1"),
    ("BR-5", TENANT, OTHER_SCOPE, "PENDING_REVIEW", "2026-01-01T06:00:00Z", "M-1"),
    ("BR-6", OTHER_TENANT, SCOPE, "PENDING_REVIEW", "2026-01-01T05:00:00Z", "M-1"),
)

_INTERLIBRARY_LOANS: tuple[tuple[str, str, str, str, str, str], ...] = (
    ("ILL-1", TENANT, SCOPE, "PENDING_REVIEW", "2026-01-01T08:15:00Z", "M-1"),
    ("ILL-2", TENANT, SCOPE, "PENDING_REVIEW", "2026-01-01T09:30:00Z", "M-2"),
    ("ILL-3", TENANT, SCOPE, "WITHDRAWN", "2026-01-01T07:30:00Z", "M-2"),
    ("ILL-4", TENANT, OTHER_SCOPE, "PENDING_REVIEW", "2026-01-01T06:30:00Z", "M-2"),
    ("ILL-5", OTHER_TENANT, SCOPE, "PENDING_REVIEW", "2026-01-01T05:30:00Z", "M-1"),
)


def _seed(connection: sqlite3.Connection, layout: Layout) -> None:
    member_sql = (
        f"INSERT INTO {layout.member_table} ({layout.key_column}, {layout.tenant_column}, "
        f"{layout.scope_column}, label, {layout.version_column}) VALUES (?, ?, ?, ?, 1)"
    )
    connection.executemany(
        member_sql,
        [
            ("M-1", TENANT, SCOPE, "member-one"),
            ("M-2", TENANT, SCOPE, "member-two"),
            # Same member key under the other tenant, so the cross-tenant
            # queue canaries satisfy the composite carrier foreign key while
            # remaining outside the session tenant.
            ("M-1", OTHER_TENANT, SCOPE, "member-other-tenant"),
        ],
    )
    queue_sql = (
        "INSERT INTO {table} ({key}, {tenant}, {scope}, {status}, {submitted}, {version}, "
        "{carrier}) VALUES (?, ?, ?, ?, ?, 1, ?)"
    )
    for table, rows in (
        (layout.book_reservation_table, _BOOK_RESERVATIONS),
        (layout.interlibrary_loan_table, _INTERLIBRARY_LOANS),
    ):
        connection.executemany(
            queue_sql.format(
                table=table,
                key=layout.key_column,
                tenant=layout.tenant_column,
                scope=layout.scope_column,
                status=layout.status_column,
                submitted=layout.submitted_column,
                version=layout.version_column,
                carrier=layout.carrier_column,
            ),
            rows,
        )
    connection.execute(
        f"INSERT INTO {layout.shape_table} ({layout.key_column}, {layout.tenant_column}, "
        f"{layout.scope_column}, {layout.status_column}, {layout.submitted_column}, "
        f"{layout.version_column}) VALUES ('BR-SHAPE', ?, ?, 'PENDING_REVIEW', "
        "'2026-01-01T04:00:00Z', 1)",
        (TENANT, SCOPE),
    )


def build_database(root: Path, layout_name: str = PRIMARY) -> Path:
    """Create the one combined SQLite file for a layout."""
    layout = layout_for(layout_name)
    root.mkdir(parents=True, exist_ok=True)
    database = root / f"library-queue-{layout_name}.sqlite3"
    if database.exists():
        raise FileExistsError(f"combined library destination must be new: {database}")
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(_schema(layout))
        _seed(connection, layout)
        violations = connection.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            raise RuntimeError(f"seed violates carrier foreign keys: {violations!r}")
        connection.commit()
    return database


def seed_rows() -> dict[str, tuple[tuple[str, str, str, str, str, str], ...]]:
    """Return the logical queue seed rows shared by both layouts."""
    return {"book_reservation": _BOOK_RESERVATIONS, "interlibrary_loan": _INTERLIBRARY_LOANS}


__all__ = [
    "LAYOUTS",
    "OTHER_SCOPE",
    "OTHER_TENANT",
    "PRIMARY",
    "REMAPPED",
    "SCOPE",
    "SESSION",
    "TENANT",
    "Layout",
    "bindings",
    "build_database",
    "layout_for",
    "seed_rows",
]
