"""Link conformance fixture: declared links, physical FK/unique columns and RI.

Only physical setup, a link-binding preflight and an independent observer live
here. Declarations, handlers and consumers stay in the shipped examples; a small
fixture-only declaration pair supplies the one-to-one relation the shipped
domain does not have. Nothing in this module traverses a link, generates an
inverse, cascades or resolves an association.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from codology.adapters.sqlite.link_execution import LinkMappingProof, issue_link_mapping_proof
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.declarations import Link, Module, ObjectType
from codology.model.linking import LinkedDeclarations, link
from codology.model.loading import ModuleDeclarations, load
from codology.model.snapshot import DefinitionKey
from codology.read.link_graph import (
    BoundLink,
    BoundLinkGraph,
    bind_link_graph,
)
from codology.read.link_graph import LinkMappingDrift as _LinkMappingDrift
from codology.read.mapping import ResourceBinding
from codology.read.query import LinkBinding
from conformance.fixtures import SCOPE_TEAM_1, TENANT_A, TENANT_B
from examples.atomic_approval.wiring import BUDGET_KEY, ORDER_KEY

LINK_SESSION = "sqlite:links"

# The source carries the reference column. The composite tenant column makes
# the reference tenant-scoped: a source row in another tenant cannot satisfy the
# same foreign key even when the target key value exists elsewhere.
LINK_SCHEMA = """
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
CREATE TABLE budgets (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    ceiling INTEGER NOT NULL,
    reserved INTEGER NOT NULL,
    version INTEGER NOT NULL,
    PRIMARY KEY (tenant, id)
);
CREATE TABLE request_ledger (
    tenant TEXT NOT NULL,
    principal TEXT NOT NULL,
    action TEXT NOT NULL,
    request_key TEXT NOT NULL,
    intent_fingerprint TEXT NOT NULL,
    execution_id TEXT NOT NULL,
    action_version TEXT NOT NULL,
    status TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (tenant, principal, action, request_key)
);
"""

PROFILE_KEY = DefinitionKey("conformance.billing_profile", "1.0.0")
ACCOUNT_KEY = DefinitionKey("conformance.ledger_account", "1.0.0")


class BillingProfile(ObjectType):
    """Conformance-only destination of the one-to-one fixture relation."""

    identity = "conformance.billing_profile"
    version = "1.0.0"
    keyType = "BP"

    tier: str
    account = Link["conformance.ledger_account", "one", "internal", "optional"]


class LedgerAccount(ObjectType):
    """Conformance-only source whose mapped profile is unique per tenant."""

    identity = "conformance.ledger_account"
    version = "1.0.0"
    keyType = "AC"

    status: str
    profile = Link["conformance.billing_profile", "one", "navigable", "optional"]


class Billing(Module):
    """Ownership boundary for the fixture destination."""

    identity = "conformance.billing"
    version = "1.0.0"
    exports = (BillingProfile,)


class Ledger(Module):
    """Ownership boundary for the fixture source."""

    identity = "conformance.ledger"
    version = "1.0.0"
    exports = (LedgerAccount,)


# The unique index is on the source column but constrains the destination side:
# a target instance can be referenced by at most one source row in its tenant.
ONE_TO_ONE_SCHEMA = """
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
    version INTEGER NOT NULL,
    profile_id TEXT,
    PRIMARY KEY (tenant, id),
    FOREIGN KEY (tenant, profile_id) REFERENCES billing_profiles (tenant, id)
);
CREATE UNIQUE INDEX ledger_accounts_profile ON ledger_accounts (tenant, profile_id);
CREATE TABLE request_ledger (
    tenant TEXT NOT NULL,
    principal TEXT NOT NULL,
    action TEXT NOT NULL,
    request_key TEXT NOT NULL,
    intent_fingerprint TEXT NOT NULL,
    execution_id TEXT NOT NULL,
    action_version TEXT NOT NULL,
    status TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (tenant, principal, action, request_key)
);
"""

LINK_ORDER_BINDING = ResourceBinding(
    ORDER_KEY.identity,
    ORDER_KEY.version,
    "purchase_orders",
    ("status", "approved_amount", "budget_id"),
    tenant_column="tenant",
    scope_column="scope",
    links=(LinkBinding("budget", BUDGET_KEY, "navigable", "budget_id"),),
)

LINK_BUDGET_BINDING = ResourceBinding(
    BUDGET_KEY.identity,
    BUDGET_KEY.version,
    "budgets",
    ("ceiling", "reserved"),
    tenant_column="tenant",
    scope_column="scope",
    currency="USD",
)

LINK_BINDINGS: tuple[ResourceBinding, ...] = (LINK_ORDER_BINDING, LINK_BUDGET_BINDING)

ACCOUNT_BINDING = ResourceBinding(
    ACCOUNT_KEY.identity,
    ACCOUNT_KEY.version,
    "ledger_accounts",
    ("status", "profile_id"),
    tenant_column="tenant",
    scope_column="scope",
    links=(LinkBinding("profile", PROFILE_KEY, "navigable", "profile_id", unique_target=True),),
)

PROFILE_BINDING = ResourceBinding(
    PROFILE_KEY.identity,
    PROFILE_KEY.version,
    "billing_profiles",
    ("tier",),
    tenant_column="tenant",
    scope_column="scope",
)

ONE_TO_ONE_BINDINGS: tuple[ResourceBinding, ...] = (ACCOUNT_BINDING, PROFILE_BINDING)


@dataclass(frozen=True, slots=True)
class LinkOrderSeed:
    """One purchase-order row with an optional budget reference."""

    key: str
    tenant: str
    scope: str
    status: str
    created_at: int
    budget_id: str | None = None
    version: int = 1


@dataclass(frozen=True, slots=True)
class ProfileSeed:
    """One fixture destination row."""

    key: str
    tenant: str
    scope: str
    tier: str
    version: int = 1


@dataclass(frozen=True, slots=True)
class AccountSeed:
    """One fixture source row with an optional unique destination reference."""

    key: str
    tenant: str
    scope: str
    status: str
    profile_id: str | None = None
    version: int = 1


LINK_ORDERS: tuple[LinkOrderSeed, ...] = (
    LinkOrderSeed("PO-1", TENANT_A, SCOPE_TEAM_1, "PENDING_APPROVAL", 1),
    LinkOrderSeed("PO-2", TENANT_A, SCOPE_TEAM_1, "PENDING_APPROVAL", 2),
    LinkOrderSeed("PO-9", TENANT_B, SCOPE_TEAM_1, "PENDING_APPROVAL", 3, budget_id="B-9"),
)

LINK_BUDGETS: tuple[tuple[str, str, str, int, int, int], ...] = (
    ("B-1", TENANT_A, SCOPE_TEAM_1, 100_000, 0, 1),
    ("B-9", TENANT_B, SCOPE_TEAM_1, 100_000, 0, 1),
)

PROFILES: tuple[ProfileSeed, ...] = (
    ProfileSeed("BP-1", TENANT_A, SCOPE_TEAM_1, "basic"),
    ProfileSeed("BP-2", TENANT_A, SCOPE_TEAM_1, "gold"),
    ProfileSeed("BP-9", TENANT_B, SCOPE_TEAM_1, "basic"),
)

ACCOUNTS: tuple[AccountSeed, ...] = (
    AccountSeed("AC-1", TENANT_A, SCOPE_TEAM_1, "OPEN"),
    AccountSeed("AC-2", TENANT_A, SCOPE_TEAM_1, "OPEN"),
    AccountSeed("AC-9", TENANT_B, SCOPE_TEAM_1, "OPEN", profile_id="BP-9"),
)


def build_link_database(path: Path, *, schema: str = LINK_SCHEMA) -> Path:
    """Create a fresh many-to-one fixture; callers may pass a broken DDL variant."""
    target = Path(path)
    if target.exists():
        target.unlink()
    target.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(target)) as connection:
        connection.executescript(schema)
        connection.executemany(
            "INSERT INTO purchase_orders "
            "(id, tenant, scope, status, approved_amount, created_at, version, budget_id) "
            "VALUES (?, ?, ?, ?, NULL, ?, ?, ?)",
            tuple(
                (
                    row.key,
                    row.tenant,
                    row.scope,
                    row.status,
                    row.created_at,
                    row.version,
                    row.budget_id,
                )
                for row in LINK_ORDERS
            ),
        )
        connection.executemany(
            "INSERT INTO budgets (id, tenant, scope, ceiling, reserved, version) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            LINK_BUDGETS,
        )
        connection.commit()
    return target


def build_one_to_one_database(path: Path, *, schema: str = ONE_TO_ONE_SCHEMA) -> Path:
    """Create a fresh one-to-one fixture; callers may pass a broken DDL variant."""
    target = Path(path)
    if target.exists():
        target.unlink()
    target.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(target)) as connection:
        connection.executescript(schema)
        connection.executemany(
            "INSERT INTO billing_profiles (id, tenant, scope, tier, version) "
            "VALUES (?, ?, ?, ?, ?)",
            tuple((row.key, row.tenant, row.scope, row.tier, row.version) for row in PROFILES),
        )
        connection.executemany(
            "INSERT INTO ledger_accounts (id, tenant, scope, status, version, profile_id) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            tuple(
                (row.key, row.tenant, row.scope, row.status, row.version, row.profile_id)
                for row in ACCOUNTS
            ),
        )
        connection.commit()
    return target


def link_provider(database: Path) -> SQLiteProvider:
    """Open the many-to-one fixture through the real adapter, never a stand-in."""
    return SQLiteProvider(database, LINK_SESSION, LINK_BINDINGS)


def one_to_one_provider(database: Path) -> SQLiteProvider:
    """Open the one-to-one fixture through the real adapter, never a stand-in."""
    return SQLiteProvider(database, LINK_SESSION, ONE_TO_ONE_BINDINGS)


def procurement_links() -> LinkedDeclarations:
    """Link the shipped Procurement/Finance declarations for binding preflight."""
    from examples.atomic_approval.wiring import linked_graph

    return linked_graph()


def one_to_one_links() -> LinkedDeclarations:
    """Link the fixture-only pair; the inverse edge stays declared but unmapped."""
    return link(
        load(
            ModuleDeclarations(Billing, (BillingProfile,)),
            ModuleDeclarations(Ledger, (LedgerAccount,)),
        )
    )


_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _identifier(value: str, label: str) -> str:
    if not _IDENTIFIER.fullmatch(value):
        raise _LinkMappingDrift(f"{label} must be a plain identifier.")
    return value


def _foreign_keys(
    connection: sqlite3.Connection,
    table: str,
) -> tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...]:
    table = _identifier(table, "table")
    columns: dict[int, list[tuple[int, str, str, str]]] = {}
    for row in connection.execute(f"PRAGMA foreign_key_list({table})"):
        key = int(cast(int, row[0]))
        columns.setdefault(key, []).append(
            (int(cast(int, row[1])), str(row[2]), str(row[3]), str(row[4]))
        )
    found: list[tuple[str, tuple[str, ...], tuple[str, ...]]] = []
    for entries in columns.values():
        ordered = sorted(entries)
        found.append(
            (
                ordered[0][1],
                tuple(item[2] for item in ordered),
                tuple(item[3] for item in ordered),
            )
        )
    return tuple(found)


def _unique_columns(
    connection: sqlite3.Connection,
    table: str,
) -> tuple[frozenset[str], ...]:
    table = _identifier(table, "table")
    unique: list[frozenset[str]] = []
    for row in connection.execute(f"PRAGMA index_list({table})"):
        if int(cast(int, row[2])) != 1 or int(cast(int, row[4])) != 0:
            continue
        index = _identifier(str(row[1]), "index")
        columns = frozenset(
            str(entry[2]) for entry in connection.execute(f"PRAGMA index_info({index})")
        )
        unique.append(columns)
    return tuple(unique)


def _table_columns(connection: sqlite3.Connection, table: str) -> dict[str, bool]:
    table = _identifier(table, "table")
    columns = {
        str(row[1]): bool(int(cast(int, row[3])))
        for row in connection.execute(f"PRAGMA table_info({table})")
    }
    if not columns:
        raise _LinkMappingDrift(f"mapped table {table!r} does not exist or has no columns.")
    return columns


def _check_resource_schema(
    connection: sqlite3.Connection,
    binding: ResourceBinding,
) -> dict[str, bool]:
    tenant = binding.tenant_column
    scope = binding.scope_column
    if tenant is None or scope is None:
        raise _LinkMappingDrift(
            f"resource {binding.identity!r} needs mapped tenant and scope columns."
        )

    columns = _table_columns(connection, binding.table)
    required = set(binding.columns)
    required.update((binding.key_column, binding.version_column, tenant, scope))
    missing = sorted(required.difference(columns))
    if missing:
        raise _LinkMappingDrift(
            f"resource {binding.identity!r} maps columns absent from "
            f"{binding.table!r}: {missing!r}."
        )
    if len({tenant, scope, binding.key_column}) != 3:
        raise _LinkMappingDrift(
            f"resource {binding.identity!r} maps tenant, scope and key columns ambiguously."
        )
    if not columns[tenant]:
        raise _LinkMappingDrift(f"resource {binding.identity!r} has a nullable tenant column.")
    if not columns[scope]:
        raise _LinkMappingDrift(f"resource {binding.identity!r} has a nullable scope column.")
    if not columns[binding.key_column]:
        raise _LinkMappingDrift(
            f"resource {binding.identity!r} has a nullable canonical key column."
        )

    identity_columns = frozenset((tenant, binding.key_column))
    if not any(unique == identity_columns for unique in _unique_columns(connection, binding.table)):
        raise _LinkMappingDrift(
            f"resource {binding.identity!r} has no unique tenant/key constraint."
        )
    return columns


def _check_foreign_key(
    connection: sqlite3.Connection,
    source: ResourceBinding,
    edge: BoundLink,
    target: ResourceBinding,
) -> None:
    if edge.foreign_key_side == "source":
        referencing, referenced = source, target
    else:
        referencing, referenced = target, source
    tenant = referencing.tenant_column
    referenced_tenant = referenced.tenant_column
    if tenant is None or referenced_tenant is None:
        raise _LinkMappingDrift(
            f"link {edge.name!r} needs tenant-scoped source and target mappings."
        )
    expected = {tenant: referenced_tenant, edge.foreign_key: referenced.key_column}
    if len(expected) != 2 or referenced_tenant == referenced.key_column:
        raise _LinkMappingDrift(
            f"link {edge.name!r} maps the tenant and reference columns ambiguously."
        )
    for parent, from_columns, to_columns in _foreign_keys(connection, referencing.table):
        if (
            parent == referenced.table
            and len(from_columns) == 2
            and dict(zip(from_columns, to_columns, strict=True)) == expected
        ):
            return
    raise _LinkMappingDrift(
        f"link {edge.name!r} has no matching tenant-scoped foreign key from "
        f"{referencing.table!r} to {referenced.table!r}."
    )


def _check_unique(
    connection: sqlite3.Connection,
    source: ResourceBinding,
    edge: BoundLink,
) -> None:
    if edge.foreign_key_side == "target":
        if edge.unique_target:
            raise _LinkMappingDrift(
                f"link {edge.name!r} target-side foreign keys do not support unique_target."
            )
        return
    tenant = source.tenant_column
    if tenant is None:
        raise _LinkMappingDrift(f"link {edge.name!r} needs a tenant-scoped source mapping.")
    allowed = frozenset({tenant, edge.foreign_key})
    candidates = tuple(
        columns for columns in _unique_columns(connection, source.table) if columns == allowed
    )
    if edge.unique_target and not candidates:
        raise _LinkMappingDrift(
            f"link {edge.name!r} claims a unique target without a matching index."
        )
    if not edge.unique_target and candidates:
        raise _LinkMappingDrift(f"link {edge.name!r} maps a unique target but does not declare it.")


def validate_link_bindings(
    linked: LinkedDeclarations,
    bindings: Sequence[ResourceBinding],
    database: Path,
) -> BoundLinkGraph:
    """Preflight declared SQLite FK mappings without inferring edges or authority.

    The preflight checks exact definition versions, exports, directed Link
    metadata, mapped columns, composite tenant keys and FK target keys. Source
    FKs support ``one`` and match optionality to nullability; target FKs support
    ``many`` and leave minimum-cardinality enforcement to route execution.
    """
    graph = bind_link_graph(linked, bindings)
    bindings_by_definition = {
        DefinitionKey(binding.identity, binding.version): binding for binding in bindings
    }
    schema_columns: dict[DefinitionKey, dict[str, bool]] = {}
    with closing(sqlite3.connect(database)) as connection:
        for edge in graph.edges:
            source = bindings_by_definition[edge.source]
            target = bindings_by_definition[edge.target]
            source_columns = schema_columns.get(edge.source)
            if source_columns is None:
                source_columns = _check_resource_schema(connection, source)
                schema_columns[edge.source] = source_columns
            target_columns = schema_columns.get(edge.target)
            if target_columns is None:
                target_columns = _check_resource_schema(connection, target)
                schema_columns[edge.target] = target_columns
            if edge.foreign_key_side == "source":
                reference_not_null = source_columns[edge.foreign_key]
                if edge.optionality == "optional" and reference_not_null:
                    raise _LinkMappingDrift(
                        f"link {edge.name!r} declares optionality 'optional' but its "
                        "source foreign-key column is NOT NULL."
                    )
                if edge.optionality == "required" and not reference_not_null:
                    raise _LinkMappingDrift(
                        f"link {edge.name!r} declares optionality 'required' but its "
                        "source foreign-key column is nullable."
                    )
            _check_foreign_key(connection, source, edge, target)
            _check_unique(connection, source, edge)
    return graph


def prove_link_mapping(
    linked: LinkedDeclarations,
    bindings: Sequence[ResourceBinding],
    database: Path,
) -> LinkMappingProof:
    """Preflight a declared graph and seal it to the exact provider file.

    The preflight rejects declaration/DDL drift; the proof then binds that
    graph to this database and its current mapped-table DDL. This fixture
    helper grants no authority, provider capability or traversal by itself.
    """
    graph = validate_link_bindings(linked, bindings, database)
    return issue_link_mapping_proof(graph, bindings, database)


_KEY_COLUMNS: Mapping[str, str] = {
    "purchase_orders": "id",
    "budgets": "id",
    "ledger_accounts": "id",
    "billing_profiles": "id",
    "request_ledger": "request_key",
}


@dataclass(frozen=True, slots=True)
class LinkObserver:
    """Reads committed link state through fresh connections, never the engine unit."""

    database: Path

    def _table(self, table: str) -> str:
        if table not in _KEY_COLUMNS:
            raise ValueError(f"table {table!r} is not part of the fixture")
        return table

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database, timeout=5)
        connection.row_factory = sqlite3.Row
        return connection

    @staticmethod
    def _as_mapping(row: sqlite3.Row) -> Mapping[str, object]:
        return dict(zip(row.keys(), row, strict=True))

    def row(self, table: str, tenant: str, key: str) -> Mapping[str, object] | None:
        name = self._table(table)
        column = _KEY_COLUMNS[name]
        with closing(self._connect()) as connection:
            found = connection.execute(
                f"SELECT * FROM {name} WHERE tenant = ? AND {column} = ?",
                (tenant, key),
            ).fetchone()
        return None if found is None else self._as_mapping(found)

    def rows(self, table: str) -> tuple[Mapping[str, object], ...]:
        name = self._table(table)
        column = _KEY_COLUMNS[name]
        with closing(self._connect()) as connection:
            found = connection.execute(f"SELECT * FROM {name} ORDER BY {column}").fetchall()
        return tuple(self._as_mapping(row) for row in found)

    def count(self, table: str) -> int:
        name = self._table(table)
        with closing(self._connect()) as connection:
            found = connection.execute(f"SELECT COUNT(*) FROM {name}").fetchone()
        assert found is not None
        return int(found[0])


__all__ = [
    "ACCOUNTS",
    "ACCOUNT_BINDING",
    "ACCOUNT_KEY",
    "LINK_BINDINGS",
    "LINK_BUDGETS",
    "LINK_BUDGET_BINDING",
    "LINK_ORDERS",
    "LINK_ORDER_BINDING",
    "LINK_SCHEMA",
    "LINK_SESSION",
    "ONE_TO_ONE_BINDINGS",
    "ONE_TO_ONE_SCHEMA",
    "PROFILES",
    "PROFILE_BINDING",
    "PROFILE_KEY",
    "AccountSeed",
    "LinkMappingProof",
    "LinkObserver",
    "LinkOrderSeed",
    "ProfileSeed",
    "build_link_database",
    "build_one_to_one_database",
    "link_provider",
    "one_to_one_links",
    "one_to_one_provider",
    "procurement_links",
    "prove_link_mapping",
    "validate_link_bindings",
]
