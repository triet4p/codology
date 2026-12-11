"""Host-owned canonical-key lifecycle on the file-backed SQLite host."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from codology.adapters.sqlite.provider import SQLiteProvider
from codology.host.authority.keys import HostKeyRegistry, HostKeyRegistryError
from codology.model.snapshot import DefinitionKey
from codology.read.mapping import ResourceBinding
from codology.read.typed_object import KeyEntry
from examples.atomic_approval.wiring import (
    BUDGET_KEY,
    ORDER_KEY,
    SESSION,
    TENANT_A,
    TENANT_B,
    sqlite_provider,
)


def _build_host_database(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(
            """
            CREATE TABLE purchase_orders (
                id TEXT NOT NULL,
                tenant TEXT NOT NULL,
                scope TEXT NOT NULL,
                status TEXT NOT NULL,
                approved_amount INTEGER,
                created_at INTEGER NOT NULL,
                version INTEGER NOT NULL,
                PRIMARY KEY (tenant, id)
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
            INSERT INTO purchase_orders VALUES
                ('shared', 'tenant-a', 'team-1', 'PENDING_APPROVAL', NULL, 1, 1),
                ('shared', 'tenant-b', 'team-2', 'PENDING_APPROVAL', NULL, 1, 1);
            INSERT INTO budgets VALUES
                ('shared', 'tenant-a', 'team-1', 100000, 0, 1);
            """
        )
    return path


def _build_cascade_database(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(
            """
            CREATE TABLE purchase_orders (
                id TEXT NOT NULL,
                tenant TEXT NOT NULL,
                scope TEXT NOT NULL,
                status TEXT NOT NULL,
                approved_amount INTEGER,
                created_at INTEGER NOT NULL,
                version INTEGER NOT NULL,
                PRIMARY KEY (tenant, id)
            );
            CREATE TABLE order_children (
                tenant TEXT NOT NULL,
                order_id TEXT NOT NULL,
                note TEXT NOT NULL,
                FOREIGN KEY (tenant, order_id)
                    REFERENCES purchase_orders (tenant, id) ON DELETE CASCADE
            );
            INSERT INTO purchase_orders VALUES
                ('retired', 'tenant-a', 'team-1', 'PENDING_APPROVAL', NULL, 1, 1);
            INSERT INTO order_children VALUES ('tenant-a', 'retired', 'keep');
            """
        )
    return path


def test_registry_separates_type_and_tenant_but_not_version_scope_or_revision(
    tmp_path: Path,
) -> None:
    database = _build_host_database(tmp_path / "identity.sqlite3")
    provider = sqlite_provider(database)
    registry = HostKeyRegistry(provider, (ORDER_KEY, BUDGET_KEY))
    original = KeyEntry(ORDER_KEY, TENANT_A, "shared")
    other_tenant = KeyEntry(ORDER_KEY, TENANT_B, "shared")
    other_type = KeyEntry(BUDGET_KEY, TENANT_A, "shared")
    later_version = DefinitionKey(ORDER_KEY.identity, "2.0.0")
    versioned_entry = KeyEntry(later_version, TENANT_A, "shared")

    for entry in (original, other_tenant, other_type, versioned_entry):
        registry.issue(entry)

    assert registry.permits(ORDER_KEY, TENANT_A, "shared")
    assert registry.permits(ORDER_KEY, TENANT_B, "shared")
    assert registry.permits(BUDGET_KEY, TENANT_A, "shared")
    assert registry.permits(later_version, TENANT_A, "shared")

    with closing(sqlite3.connect(database)) as connection:
        connection.execute(
            "UPDATE purchase_orders SET scope = ?, version = 2 WHERE tenant = ? AND id = ?",
            ("team-3", TENANT_A, "shared"),
        )
        connection.commit()

    assert registry.permits(ORDER_KEY, TENANT_A, "shared")
    registry.retire(versioned_entry, expected_revision=2)
    assert not registry.permits(ORDER_KEY, TENANT_A, "shared")
    assert not registry.permits(later_version, TENANT_A, "shared")
    assert registry.permits(ORDER_KEY, TENANT_B, "shared")
    assert registry.permits(BUDGET_KEY, TENANT_A, "shared")
    with pytest.raises(HostKeyRegistryError):
        registry.issue(original)


def test_retirement_guards_revision_tenant_and_mapped_target(tmp_path: Path) -> None:
    database = _build_host_database(tmp_path / "retirement-guard.sqlite3")
    registry = HostKeyRegistry(sqlite_provider(database), (ORDER_KEY,))
    entry = KeyEntry(ORDER_KEY, TENANT_A, "shared")
    wrong_tenant = KeyEntry(ORDER_KEY, TENANT_B, "shared")
    missing_target = KeyEntry(ORDER_KEY, TENANT_A, "missing")
    registry.issue(entry)
    registry.issue(missing_target)

    with closing(sqlite3.connect(database)) as connection:
        connection.execute(
            "UPDATE purchase_orders SET version = version + 1 WHERE tenant = ? AND id = ?",
            (TENANT_A, "shared"),
        )
        connection.commit()

    with pytest.raises(HostKeyRegistryError):
        registry.retire(entry, expected_revision=1)
    with closing(sqlite3.connect(database)) as connection:
        assert connection.execute(
            "SELECT status, approved_amount, version FROM purchase_orders "
            "WHERE tenant = ? AND id = ?",
            (TENANT_A, "shared"),
        ).fetchone() == ("PENDING_APPROVAL", None, 2)
        assert connection.execute(
            "SELECT state FROM codology_host_key_registry "
            "WHERE definition_identity = ? AND tenant = ? AND canonical_key = ?",
            (ORDER_KEY.identity, TENANT_A, "shared"),
        ).fetchone() == ("active",)

    with pytest.raises(HostKeyRegistryError):
        registry.retire(wrong_tenant, expected_revision=1)
    with closing(sqlite3.connect(database)) as connection:
        assert connection.execute(
            "SELECT status, approved_amount, version FROM purchase_orders "
            "WHERE tenant = ? AND id = ?",
            (TENANT_B, "shared"),
        ).fetchone() == ("PENDING_APPROVAL", None, 1)
        assert connection.execute(
            "SELECT state FROM codology_host_key_registry "
            "WHERE definition_identity = ? AND tenant = ? AND canonical_key = ?",
            (ORDER_KEY.identity, TENANT_A, "shared"),
        ).fetchone() == ("active",)
        assert (
            connection.execute(
                "SELECT state FROM codology_host_key_registry "
                "WHERE definition_identity = ? AND tenant = ? AND canonical_key = ?",
                (ORDER_KEY.identity, TENANT_B, "shared"),
            ).fetchone()
            is None
        )

    with pytest.raises(HostKeyRegistryError):
        registry.retire(missing_target, expected_revision=1)
    with closing(sqlite3.connect(database)) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM purchase_orders WHERE tenant = ? AND id = ?",
            (TENANT_A, "missing"),
        ).fetchone() == (0,)
        assert connection.execute(
            "SELECT state FROM codology_host_key_registry "
            "WHERE definition_identity = ? AND tenant = ? AND canonical_key = ?",
            (ORDER_KEY.identity, TENANT_A, "missing"),
        ).fetchone() == ("active",)
    registry.retire(entry, expected_revision=2)
    with pytest.raises(HostKeyRegistryError):
        registry.retire(entry, expected_revision=2)
    with closing(sqlite3.connect(database)) as connection:
        assert connection.execute(
            "SELECT status, approved_amount, version FROM purchase_orders "
            "WHERE tenant = ? AND id = ?",
            (TENANT_A, "shared"),
        ).fetchone() == ("PENDING_APPROVAL", None, 3)
        assert connection.execute(
            "SELECT state FROM codology_host_key_registry "
            "WHERE definition_identity = ? AND tenant = ? AND canonical_key = ?",
            (ORDER_KEY.identity, TENANT_A, "shared"),
        ).fetchone() == ("retired",)


def test_registry_purge_refuses_references_then_preserves_tombstone_across_reopen(
    tmp_path: Path,
) -> None:
    database = _build_cascade_database(tmp_path / "lifecycle.sqlite3")
    provider = sqlite_provider(database)
    registry = HostKeyRegistry(provider, (ORDER_KEY,))
    entry = KeyEntry(ORDER_KEY, TENANT_A, "retired")

    registry.issue(entry)
    with pytest.raises(HostKeyRegistryError):
        registry.purge(entry)
    with closing(sqlite3.connect(database)) as connection:
        assert connection.execute(
            "SELECT status, approved_amount, version FROM purchase_orders "
            "WHERE tenant = ? AND id = ?",
            (TENANT_A, "retired"),
        ).fetchone() == ("PENDING_APPROVAL", None, 1)
        assert connection.execute(
            "SELECT note FROM order_children WHERE tenant = ? AND order_id = ?",
            (TENANT_A, "retired"),
        ).fetchone() == ("keep",)
        assert connection.execute(
            "SELECT state FROM codology_host_key_registry "
            "WHERE definition_identity = ? AND tenant = ? AND canonical_key = ?",
            (ORDER_KEY.identity, TENANT_A, "retired"),
        ).fetchone() == ("active",)
    registry.retire(entry, expected_revision=1)
    with pytest.raises(HostKeyRegistryError):
        registry.purge(entry)

    def observe() -> tuple[object, object, object]:
        with closing(sqlite3.connect(database)) as connection:
            parent = connection.execute(
                "SELECT status, approved_amount, version FROM purchase_orders "
                "WHERE tenant = ? AND id = ?",
                (TENANT_A, "retired"),
            ).fetchone()
            child = connection.execute(
                "SELECT note FROM order_children WHERE tenant = ? AND order_id = ?",
                (TENANT_A, "retired"),
            ).fetchone()
            state = connection.execute(
                "SELECT state FROM codology_host_key_registry "
                "WHERE definition_identity = ? AND tenant = ? AND canonical_key = ?",
                (ORDER_KEY.identity, TENANT_A, "retired"),
            ).fetchone()
            return parent, child, state

    assert observe() == (("PENDING_APPROVAL", None, 2), ("keep",), ("retired",))

    with closing(sqlite3.connect(database)) as connection:
        connection.execute(
            "DELETE FROM order_children WHERE tenant = ? AND order_id = ?",
            (TENANT_A, "retired"),
        )
        connection.commit()

    registry.purge(entry)
    reopened = HostKeyRegistry(provider, (ORDER_KEY,))
    assert observe() == (None, None, ("purged",))
    with pytest.raises(HostKeyRegistryError):
        reopened.issue(entry)

    with closing(sqlite3.connect(database)) as connection:
        connection.execute(
            "INSERT INTO purchase_orders VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("retired", TENANT_A, "team-1", "PENDING_APPROVAL", None, 3, 1),
        )
        connection.execute(
            "INSERT INTO order_children VALUES (?, ?, ?)",
            (TENANT_A, "retired", "new"),
        )
        connection.commit()

    reopened.purge(entry)
    reopened.purge(entry)
    with closing(sqlite3.connect(database)) as connection:
        assert connection.execute(
            "SELECT status, version FROM purchase_orders WHERE tenant = ? AND id = ?",
            (TENANT_A, "retired"),
        ).fetchone() == ("PENDING_APPROVAL", 1)
        assert connection.execute(
            "SELECT note FROM order_children WHERE tenant = ? AND order_id = ?",
            (TENANT_A, "retired"),
        ).fetchone() == ("new",)
        assert connection.execute(
            "SELECT state FROM codology_host_key_registry "
            "WHERE definition_identity = ? AND tenant = ? AND canonical_key = ?",
            (ORDER_KEY.identity, TENANT_A, "retired"),
        ).fetchone() == ("purged",)


def test_key_column_remap_keeps_the_same_persisted_host_identity(tmp_path: Path) -> None:
    database = _build_host_database(tmp_path / "remap.sqlite3")
    entry = KeyEntry(ORDER_KEY, TENANT_A, "shared")
    original_registry = HostKeyRegistry(sqlite_provider(database), (ORDER_KEY,))
    original_registry.issue(entry)

    with closing(sqlite3.connect(database)) as connection:
        connection.execute("ALTER TABLE purchase_orders RENAME COLUMN id TO canonical_key")
        connection.execute("ALTER TABLE purchase_orders RENAME COLUMN version TO row_revision")
        connection.commit()

    remapped_binding = ResourceBinding(
        ORDER_KEY.identity,
        ORDER_KEY.version,
        "purchase_orders",
        ("status", "approved_amount"),
        key_column="canonical_key",
        tenant_column="tenant",
        scope_column="scope",
        version_column="row_revision",
    )
    remapped_provider = SQLiteProvider(database, SESSION, (remapped_binding,))
    remapped_registry = HostKeyRegistry(remapped_provider, (ORDER_KEY,))
    remapped_registry.issue(entry)
    assert remapped_registry.permits(ORDER_KEY, TENANT_A, "shared")

    with closing(sqlite3.connect(database)) as connection:
        before = connection.execute(
            "SELECT status, approved_amount, row_revision FROM purchase_orders "
            "WHERE tenant = ? AND canonical_key = ?",
            (TENANT_A, "shared"),
        ).fetchone()
    assert before is not None
    remapped_registry.retire(entry, expected_revision=before[2])
    with closing(sqlite3.connect(database)) as connection:
        assert connection.execute(
            "SELECT status, approved_amount, row_revision FROM purchase_orders "
            "WHERE tenant = ? AND canonical_key = ?",
            (TENANT_A, "shared"),
        ).fetchone() == (before[0], before[1], before[2] + 1)
        assert connection.execute(
            "SELECT state FROM codology_host_key_registry "
            "WHERE definition_identity = ? AND tenant = ? AND canonical_key = ?",
            (ORDER_KEY.identity, TENANT_A, "shared"),
        ).fetchone() == ("retired",)
    remapped_registry.purge(entry)
    with closing(sqlite3.connect(database)) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM purchase_orders WHERE tenant = ? AND canonical_key = ?",
            (TENANT_A, "shared"),
        ).fetchone() == (0,)
        assert connection.execute(
            "SELECT COUNT(*) FROM purchase_orders WHERE tenant = ? AND canonical_key = ?",
            (TENANT_B, "shared"),
        ).fetchone() == (1,)
