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

from codology.adapter import ResourceBinding, SQLiteProvider
from codology.declarations import Link, Module, ObjectType
from codology.linking import LinkedDeclarations, link
from codology.loading import LoadedDefinition, ModuleDeclarations, load
from codology.query import LinkBinding
from codology.snapshot import DefinitionKey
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
    account = Link["conformance.ledger_account", "one", "internal"]


class LedgerAccount(ObjectType):
    """Conformance-only source whose mapped profile is unique per tenant."""

    identity = "conformance.ledger_account"
    version = "1.0.0"
    keyType = "AC"

    status: str
    profile = Link["conformance.billing_profile", "one", "navigable"]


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


class LinkMappingDrift(ValueError):
    """A link binding disagrees with its linked declaration or physical DDL."""


_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _identifier(value: str, label: str) -> str:
    if not _IDENTIFIER.fullmatch(value):
        raise LinkMappingDrift(f"{label} must be a plain identifier.")
    return value


def _loaded(
    linked: LinkedDeclarations,
    identity: str,
    version: str,
    label: str,
) -> LoadedDefinition:
    found = linked.definitions.get(identity)
    if (
        found is None
        or found.definition.identity != identity
        or found.definition.version != version
    ):
        raise LinkMappingDrift(f"no linked {label} at {identity!r}@{version!r}.")
    return found.definition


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


def _check_foreign_key(
    connection: sqlite3.Connection,
    source: ResourceBinding,
    link_binding: LinkBinding,
    target: ResourceBinding,
) -> None:
    tenant = source.tenant_column
    target_tenant = target.tenant_column
    if tenant is None or target_tenant is None:
        raise LinkMappingDrift(
            f"link {link_binding.name!r} needs tenant-scoped source and target mappings."
        )
    expected = {tenant: target_tenant, link_binding.foreign_key: target.key_column}
    if len(expected) != 2 or target_tenant == target.key_column:
        raise LinkMappingDrift(
            f"link {link_binding.name!r} maps the tenant and reference columns ambiguously."
        )
    for parent, from_columns, to_columns in _foreign_keys(connection, source.table):
        if (
            parent == target.table
            and len(from_columns) == 2
            and dict(zip(from_columns, to_columns, strict=True)) == expected
        ):
            return
    raise LinkMappingDrift(
        f"link {link_binding.name!r} has no matching foreign key from "
        f"{source.table!r} to {target.table!r}."
    )


def _check_unique(
    connection: sqlite3.Connection,
    source: ResourceBinding,
    link_binding: LinkBinding,
) -> None:
    tenant = source.tenant_column
    if tenant is None:
        raise LinkMappingDrift(f"link {link_binding.name!r} needs a tenant-scoped source mapping.")
    allowed = frozenset({tenant, link_binding.foreign_key})
    candidates = tuple(
        columns for columns in _unique_columns(connection, source.table) if columns == allowed
    )
    if link_binding.unique_target and not candidates:
        raise LinkMappingDrift(
            f"link {link_binding.name!r} claims a unique target without a matching index."
        )
    if not link_binding.unique_target and candidates:
        raise LinkMappingDrift(
            f"link {link_binding.name!r} maps a unique target but does not declare it."
        )


def validate_link_bindings(
    linked: LinkedDeclarations,
    bindings: Sequence[ResourceBinding],
    database: Path,
) -> tuple[LinkBinding, ...]:
    """Check every mapped link against its declaration and the physical DDL.

    The check compares the versioned source and destination definitions, the
    declared link name, cardinality and visibility, the mapped foreign-key
    column, the matching composite tenant foreign key and the uniqueness claim.
    It never reads a target row and never resolves or traverses a link.
    """
    indexed: dict[str, ResourceBinding] = {}
    for binding in bindings:
        if binding.identity in indexed:
            raise LinkMappingDrift(f"resource {binding.identity!r} is mapped twice.")
        indexed[binding.identity] = binding

    validated: list[LinkBinding] = []
    with closing(sqlite3.connect(database)) as connection:
        for binding in bindings:
            entry = linked.definitions.get(binding.identity)
            if (
                entry is None
                or entry.definition.identity != binding.identity
                or entry.definition.version != binding.version
            ):
                raise LinkMappingDrift(
                    f"no linked source at {binding.identity!r}@{binding.version!r}."
                )
            if not issubclass(entry.definition.declaration, ObjectType):
                raise LinkMappingDrift(
                    f"resource {binding.identity!r} is not a declared object type."
                )
            declared = entry.definition.declaration
            for link_binding in binding.links:
                spec = declared.links.get(link_binding.name)
                if spec is None:
                    raise LinkMappingDrift(
                        f"link {link_binding.name!r} is not declared on {binding.identity!r}."
                    )
                if spec.traversal != link_binding.traversal:
                    raise LinkMappingDrift(
                        f"link {link_binding.name!r} maps visibility "
                        f"{link_binding.traversal!r} but is declared {spec.traversal!r}."
                    )
                if link_binding.unique_target and spec.cardinality != "one":
                    raise LinkMappingDrift(
                        f"link {link_binding.name!r} cannot be unique per target "
                        f"with declared cardinality {spec.cardinality!r}."
                    )
                field = f"links.{link_binding.name}"
                reference = next((item for item in entry.references if item.field == field), None)
                if (
                    reference is None
                    or reference.target.identity != link_binding.target.identity
                    or reference.target.version != link_binding.target.version
                ):
                    raise LinkMappingDrift(
                        f"link {link_binding.name!r} does not point at the declared "
                        f"destination {link_binding.target.identity!r}"
                        f"@{link_binding.target.version!r}."
                    )
                _loaded(
                    linked,
                    link_binding.target.identity,
                    link_binding.target.version,
                    "target",
                )
                target_binding = indexed.get(link_binding.target.identity)
                if target_binding is None:
                    raise LinkMappingDrift(
                        f"link {link_binding.name!r} has no mapped destination resource."
                    )
                if target_binding.version != link_binding.target.version:
                    raise LinkMappingDrift(
                        f"link {link_binding.name!r} maps a destination binding at another version."
                    )
                if link_binding.foreign_key not in binding.columns:
                    raise LinkMappingDrift(
                        f"link {link_binding.name!r} maps an unmapped foreign-key column."
                    )
                _check_foreign_key(connection, binding, link_binding, target_binding)
                _check_unique(connection, binding, link_binding)
                validated.append(link_binding)
    return tuple(validated)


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
    "LinkMappingDrift",
    "LinkObserver",
    "LinkOrderSeed",
    "ProfileSeed",
    "build_link_database",
    "build_one_to_one_database",
    "link_provider",
    "one_to_one_links",
    "one_to_one_provider",
    "procurement_links",
    "validate_link_bindings",
]
