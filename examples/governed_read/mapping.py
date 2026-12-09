"""Physical SQLite layouts for governed-read domains.

Each remapped layout renames tables and relationship columns while keeping the
declared graph, consumer and logical seed keys unchanged.
"""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from contextlib import closing
from pathlib import Path

from codology.read.mapping import ResourceBinding
from codology.read.query import LinkBinding
from examples.governed_read.model import (
    ALIQUOT,
    BOOK,
    CLINIC,
    FINANCE_BUDGET,
    FINANCE_POOL,
    FINDING,
    LIBRARY,
    LOAN,
    MEMBER,
    PROCUREMENT_FINANCE,
    PURCHASE_ORDER,
    RESERVATION,
    SAMPLE,
    DomainSpec,
)

TENANT = "tenant-guide"
SCOPE = "scope-guide"

_PRIMARY = "primary"
_REMAPPED = "remapped"


def _tables(layout: str) -> dict[str, str]:
    if layout == _PRIMARY:
        return {
            "member": "lib_members",
            "loan": "lib_loans",
            "reservation": "lib_reservations",
            "book": "lib_books",
        }
    if layout == _REMAPPED:
        return {
            "member": "member_record_v2",
            "loan": "loan_record_v2",
            "reservation": "reservation_record_v2",
            "book": "book_record_v2",
        }
    raise ValueError(f"unknown library layout: {layout!r}")


def _links(layout: str) -> dict[str, str]:
    if layout == _PRIMARY:
        return {"owner": "member_id", "title": "book_id"}
    return {"owner": "owner_ref", "title": "title_ref"}


def _status_column(layout: str) -> str:
    if layout == _PRIMARY:
        return "status"
    if layout == _REMAPPED:
        return "status_value"
    raise ValueError(f"unknown library layout: {layout!r}")


_PF_TABLES: dict[str, dict[str, str]] = {
    _PRIMARY: {
        "order": "procurement_orders",
        "budget": "finance_budgets",
        "pool": "finance_budget_pools",
    },
    _REMAPPED: {
        "order": "purchase_order_record_v2",
        "budget": "budget_record_v2",
        "pool": "budget_pool_record_v2",
    },
}

_PF_LINKS: dict[str, dict[str, str]] = {
    _PRIMARY: {"budget": "budget_id", "pool": "pool_id"},
    _REMAPPED: {"budget": "budget_ref", "pool": "pool_ref"},
}


def _procurement_finance_tables(layout: str) -> dict[str, str]:
    if layout not in _PF_TABLES:
        raise ValueError(f"unknown procurement/finance layout: {layout!r}")
    return dict(_PF_TABLES[layout])


def _procurement_finance_links(layout: str) -> dict[str, str]:
    if layout not in _PF_LINKS:
        raise ValueError(f"unknown procurement/finance layout: {layout!r}")
    return dict(_PF_LINKS[layout])


def library_bindings(layout: str = _PRIMARY) -> tuple[ResourceBinding, ...]:
    """Bind the same declared library to either physical layout."""
    tables = _tables(layout)
    links = _links(layout)
    owner, title = links["owner"], links["title"]
    status_column = _status_column(layout)
    return (
        ResourceBinding(
            MEMBER.identity,
            MEMBER.version,
            tables["member"],
            ("label",),
            tenant_column="tenant",
            scope_column="scope",
            links=(
                LinkBinding("loans", LOAN, "navigable", owner, foreign_key_side="target"),
                LinkBinding(
                    "reservations", RESERVATION, "navigable", owner, foreign_key_side="target"
                ),
            ),
        ),
        ResourceBinding(
            LOAN.identity,
            LOAN.version,
            tables["loan"],
            ("label", status_column, title, owner),
            tenant_column="tenant",
            scope_column="scope",
            links=(LinkBinding("book", BOOK, "navigable", title),),
        ),
        ResourceBinding(
            RESERVATION.identity,
            RESERVATION.version,
            tables["reservation"],
            ("label", title, owner),
            tenant_column="tenant",
            scope_column="scope",
            links=(LinkBinding("book", BOOK, "navigable", title),),
        ),
        ResourceBinding(
            BOOK.identity,
            BOOK.version,
            tables["book"],
            ("label", "rank"),
            tenant_column="tenant",
            scope_column="scope",
        ),
    )


CLINIC_BINDINGS = (
    ResourceBinding(
        SAMPLE.identity,
        SAMPLE.version,
        "clinic_samples",
        ("label",),
        tenant_column="tenant",
        scope_column="scope",
        links=(
            LinkBinding("aliquots", ALIQUOT, "navigable", "sample_id", foreign_key_side="target"),
        ),
    ),
    ResourceBinding(
        ALIQUOT.identity,
        ALIQUOT.version,
        "clinic_aliquots",
        ("label", "finding_id", "sample_id"),
        tenant_column="tenant",
        scope_column="scope",
        links=(LinkBinding("finding", FINDING, "navigable", "finding_id"),),
    ),
    ResourceBinding(
        FINDING.identity,
        FINDING.version,
        "clinic_findings",
        ("label", "rank"),
        tenant_column="tenant",
        scope_column="scope",
    ),
)


def procurement_finance_bindings(layout: str = _PRIMARY) -> tuple[ResourceBinding, ...]:
    """Bind one declared procurement route to either physical SQLite layout."""
    tables = _procurement_finance_tables(layout)
    links = _procurement_finance_links(layout)
    budget_fk, pool_fk = links["budget"], links["pool"]
    return (
        ResourceBinding(
            PURCHASE_ORDER.identity,
            PURCHASE_ORDER.version,
            tables["order"],
            ("status", budget_fk),
            tenant_column="tenant",
            scope_column="scope",
            links=(
                LinkBinding(
                    "budget",
                    FINANCE_BUDGET,
                    "navigable",
                    budget_fk,
                    foreign_key_side="source",
                ),
            ),
        ),
        ResourceBinding(
            FINANCE_BUDGET.identity,
            FINANCE_BUDGET.version,
            tables["budget"],
            ("ceiling", "reserved", pool_fk),
            tenant_column="tenant",
            scope_column="scope",
            links=(
                LinkBinding(
                    "pool",
                    FINANCE_POOL,
                    "navigable",
                    pool_fk,
                    foreign_key_side="source",
                ),
            ),
        ),
        ResourceBinding(
            FINANCE_POOL.identity,
            FINANCE_POOL.version,
            tables["pool"],
            ("label", "capacity"),
            tenant_column="tenant",
            scope_column="scope",
        ),
    )


PROCUREMENT_FINANCE_BINDINGS = procurement_finance_bindings(_PRIMARY)


def bindings_for(spec: DomainSpec, layout: str = _PRIMARY) -> tuple[ResourceBinding, ...]:
    """Return the physical mapping for one domain descriptor."""
    if spec is LIBRARY:
        return library_bindings(layout)
    if spec is CLINIC:
        return CLINIC_BINDINGS
    if spec is PROCUREMENT_FINANCE:
        return procurement_finance_bindings(layout)
    raise ValueError(f"unknown domain: {spec.name!r}")


def _library_schema(layout: str) -> str:
    tables, links = _tables(layout), _links(layout)
    owner, title = links["owner"], links["title"]
    status_column = _status_column(layout)
    return f"""
    CREATE TABLE {tables["member"]} (
        id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
        label TEXT NOT NULL, version INTEGER NOT NULL, PRIMARY KEY (tenant, id));
    CREATE TABLE {tables["book"]} (
        id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
        label TEXT NOT NULL, rank INTEGER NOT NULL, version INTEGER NOT NULL,
        PRIMARY KEY (tenant, id));
    CREATE TABLE {tables["loan"]} (
        id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
        label TEXT NOT NULL, {status_column} TEXT NOT NULL, version INTEGER NOT NULL,
        {owner} TEXT NOT NULL, {title} TEXT, PRIMARY KEY (tenant, id),
        FOREIGN KEY (tenant, {owner}) REFERENCES {tables["member"]} (tenant, id),
        FOREIGN KEY (tenant, {title}) REFERENCES {tables["book"]} (tenant, id));
    CREATE TABLE {tables["reservation"]} (
        id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
        label TEXT NOT NULL, version INTEGER NOT NULL,
        {owner} TEXT NOT NULL, {title} TEXT, PRIMARY KEY (tenant, id),
        FOREIGN KEY (tenant, {owner}) REFERENCES {tables["member"]} (tenant, id),
        FOREIGN KEY (tenant, {title}) REFERENCES {tables["book"]} (tenant, id));
    """


CLINIC_SCHEMA = """
CREATE TABLE clinic_samples (
    id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
    label TEXT NOT NULL, version INTEGER NOT NULL, PRIMARY KEY (tenant, id));
CREATE TABLE clinic_findings (
    id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
    label TEXT NOT NULL, rank INTEGER NOT NULL, version INTEGER NOT NULL,
    PRIMARY KEY (tenant, id));
CREATE TABLE clinic_aliquots (
    id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
    label TEXT NOT NULL, version INTEGER NOT NULL,
    sample_id TEXT NOT NULL, finding_id TEXT, PRIMARY KEY (tenant, id),
    FOREIGN KEY (tenant, sample_id) REFERENCES clinic_samples (tenant, id),
    FOREIGN KEY (tenant, finding_id) REFERENCES clinic_findings (tenant, id));
"""


def _procurement_finance_schema(layout: str) -> str:
    tables = _procurement_finance_tables(layout)
    links = _procurement_finance_links(layout)
    pool, budget, order = tables["pool"], tables["budget"], tables["order"]
    pool_fk, budget_fk = links["pool"], links["budget"]
    return f"""CREATE TABLE {pool} (
    id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
    label TEXT NOT NULL, capacity INTEGER NOT NULL, version INTEGER NOT NULL,
    PRIMARY KEY (tenant, id));
CREATE TABLE {budget} (
    id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
    ceiling INTEGER NOT NULL, reserved INTEGER NOT NULL,
    {pool_fk} TEXT, version INTEGER NOT NULL,
    PRIMARY KEY (tenant, id),
    FOREIGN KEY (tenant, {pool_fk})
        REFERENCES {pool} (tenant, id));
CREATE TABLE {order} (
    id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
    status TEXT NOT NULL, {budget_fk} TEXT, version INTEGER NOT NULL,
    PRIMARY KEY (tenant, id),
    FOREIGN KEY (tenant, {budget_fk})
        REFERENCES {budget} (tenant, id));
"""


def _seed(
    connection: sqlite3.Connection,
    spec: DomainSpec,
    layout: str,
    *,
    tenant: str = TENANT,
    scope: str = SCOPE,
) -> None:
    changed = layout == _REMAPPED
    suffix = "-v2" if changed else ""
    bump = 3 if changed else 0
    if spec is LIBRARY:
        tables, links = _tables(layout), _links(layout)
        owner, title = links["owner"], links["title"]
        status_column = _status_column(layout)
        members = "M-1", "M-2"
        connection.executemany(
            f"INSERT INTO {tables['member']} (id, tenant, scope, label, version) "
            "VALUES (?, ?, ?, ?, 1)",
            [(key, TENANT, SCOPE, f"member-{key}{suffix}") for key in members],
        )
        books = (("B-1", "atlas", 2), ("B-2", "manual", 1), ("B-3", "unused", 3))
        connection.executemany(
            f"INSERT INTO {tables['book']} (id, tenant, scope, label, rank, version) "
            "VALUES (?, ?, ?, ?, ?, 1)",
            [(key, TENANT, SCOPE, label + suffix, rank + bump) for key, label, rank in books],
        )
        links_rows = (
            ("L-1", "loan-one", "M-1", "B-1"),
            ("L-2", "loan-two", "M-1", "B-1"),
            ("L-3", "loan-three", "M-1", "B-2"),
            ("L-4", "loan-open", "M-1", None),
            ("R-1", "reservation-one", "M-1", "B-3"),
            ("R-2", "reservation-open", "M-2", None),
        )
        for key, label, member, book in links_rows:
            if key.startswith("L"):
                status = "LENT" if book is not None else "DRAFT"
                connection.execute(
                    f"INSERT INTO {tables['loan']} "
                    f"(id, tenant, scope, label, {status_column}, version, {owner}, {title}) "
                    "VALUES (?, ?, ?, ?, ?, 1, ?, ?)",
                    (key, TENANT, SCOPE, label + suffix, status, member, book),
                )
            else:
                connection.execute(
                    f"INSERT INTO {tables['reservation']} "
                    f"(id, tenant, scope, label, version, {owner}, {title}) "
                    "VALUES (?, ?, ?, ?, 1, ?, ?)",
                    (key, TENANT, SCOPE, label + suffix, member, book),
                )
        return
    if spec is PROCUREMENT_FINANCE:
        tables = _procurement_finance_tables(layout)
        links = _procurement_finance_links(layout)
        connection.execute(
            f"INSERT INTO {tables['pool']} "
            "(id, tenant, scope, label, capacity, version) VALUES (?, ?, ?, ?, ?, 1)",
            ("POOL-1", tenant, scope, "central-fund", 1200),
        )
        connection.execute(
            f"INSERT INTO {tables['budget']} "
            f"(id, tenant, scope, ceiling, reserved, {links['pool']}, version) "
            "VALUES (?, ?, ?, ?, ?, ?, 1)",
            ("B-PO-1", tenant, scope, 900, 100, "POOL-1"),
        )
        connection.execute(
            f"INSERT INTO {tables['order']} "
            f"(id, tenant, scope, status, {links['budget']}, version) "
            "VALUES (?, ?, ?, ?, ?, 1)",
            ("PO-1", tenant, scope, "PENDING_APPROVAL", "B-PO-1"),
        )
        if tenant == TENANT and scope == SCOPE:
            canary_tenant = "tenant-canary"
            connection.execute(
                f"INSERT INTO {tables['pool']} "
                "(id, tenant, scope, label, capacity, version) VALUES (?, ?, ?, ?, ?, 1)",
                ("POOL-1", canary_tenant, scope, "hidden-canary", 9999),
            )
            connection.execute(
                f"INSERT INTO {tables['budget']} "
                f"(id, tenant, scope, ceiling, reserved, {links['pool']}, version) "
                "VALUES (?, ?, ?, ?, ?, ?, 1)",
                ("B-PO-1", canary_tenant, scope, 800, 50, "POOL-1"),
            )
            connection.execute(
                f"INSERT INTO {tables['order']} "
                f"(id, tenant, scope, status, {links['budget']}, version) "
                "VALUES (?, ?, ?, ?, ?, 1)",
                ("PO-1", canary_tenant, scope, "HIDDEN_CANARY", "B-PO-1"),
            )
        return
    connection.executemany(
        "INSERT INTO clinic_samples (id, tenant, scope, label, version) VALUES (?, ?, ?, ?, 1)",
        [(key, TENANT, SCOPE, f"sample-{key}") for key in ("S-1",)],
    )
    connection.executemany(
        "INSERT INTO clinic_findings (id, tenant, scope, label, rank, version) "
        "VALUES (?, ?, ?, ?, ?, 1)",
        [("F-1", TENANT, SCOPE, "finding-one", 1), ("F-2", TENANT, SCOPE, "finding-two", 2)],
    )
    connection.executemany(
        "INSERT INTO clinic_aliquots (id, tenant, scope, label, version, sample_id, finding_id) "
        "VALUES (?, ?, ?, ?, 1, ?, ?)",
        [
            ("A-1", TENANT, SCOPE, "aliquot-one", "S-1", "F-1"),
            ("A-2", TENANT, SCOPE, "aliquot-two", "S-1", "F-2"),
            ("A-3", TENANT, SCOPE, "aliquot-open", "S-1", None),
        ],
    )


def build_database(
    root: Path,
    spec: DomainSpec,
    layout: str = _PRIMARY,
    *,
    tenant: str = TENANT,
    scope: str = SCOPE,
) -> Path:
    """Create a fresh, constrained, independently observable SQLite fixture."""
    database = root / f"{spec.name}-{layout}.sqlite3"
    database.parent.mkdir(parents=True, exist_ok=True)
    if database.exists():
        raise FileExistsError(f"fixture destination must be new: {database}")
    if spec is LIBRARY:
        schema = _library_schema(layout)
    elif spec is CLINIC:
        if layout != _PRIMARY:
            raise ValueError("Clinic has one physical layout")
        schema = CLINIC_SCHEMA
    elif spec is PROCUREMENT_FINANCE:
        schema = _procurement_finance_schema(layout)
    else:
        raise ValueError(f"unknown domain: {spec.name!r}")
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(schema)
        _seed(connection, spec, layout, tenant=tenant, scope=scope)
        connection.commit()
    return database


def observe(database: Path) -> dict[str, int]:
    """Read committed row counts through a fresh connection, outside the engine."""
    counts: dict[str, int] = defaultdict(int)
    with closing(sqlite3.connect(database)) as connection:
        for (name,) in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
        ).fetchall():
            counts[str(name)] = int(
                connection.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
            )
    return dict(counts)


__all__ = [
    "CLINIC_BINDINGS",
    "PROCUREMENT_FINANCE_BINDINGS",
    "SCOPE",
    "TENANT",
    "bindings_for",
    "build_database",
    "library_bindings",
    "observe",
    "procurement_finance_bindings",
]
