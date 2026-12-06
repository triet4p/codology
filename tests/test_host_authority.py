"""Tests for the dedicated, versioned host authority store."""

from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest

from codology.host.authority.store import (
    SCHEMA_VERSION,
    AlreadyInitialized,
    AuthorityStore,
    CredentialConflict,
    DanglingAuthorityGrant,
    DuplicateAuthorityEntry,
    InvalidAuthorityInput,
    SchemaMismatch,
)


@pytest.fixture
def database_path() -> Iterator[Path]:
    root = Path(__file__).resolve().parents[1] / ".tmp" / "host-authority" / uuid4().hex
    root.mkdir(parents=True, exist_ok=True)
    yield root / "authority.sqlite3"
    shutil.rmtree(root, ignore_errors=True)


def provision(path: Path) -> AuthorityStore:
    store = AuthorityStore(path)
    store.initialize()
    store.create_account(
        "subject-1", "alice@example.test", actor="operator", credential_hash="hash-v1"
    )
    store.create_tenant("tenant-a", "Tenant A", actor="operator")
    store.add_membership("subject-1", "tenant-a", actor="operator")
    return store


def test_initialize_creates_one_versioned_store_without_default_identities(
    database_path: Path,
) -> None:
    store = AuthorityStore(database_path)
    store.initialize()

    assert store.schema_version() == SCHEMA_VERSION
    assert store.verify() == SCHEMA_VERSION
    assert store.accounts() == ()
    with sqlite3.connect(database_path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            )
        }
    assert "admin_audit" in tables
    assert "purchase_orders" not in tables
    with pytest.raises(AlreadyInitialized):
        store.initialize()


def test_restart_and_a_second_launcher_read_and_change_the_same_persisted_authority(
    database_path: Path,
) -> None:
    store = provision(database_path)
    store.grant_role("subject-1", "tenant-a", "approver", "scope-a", actor="operator")
    store.grant_permission(
        "subject-1",
        "tenant-a",
        "execution.read",
        "purchase.order",
        "read",
        "scope-a",
        actor="operator",
    )

    restarted = AuthorityStore(database_path)
    with pytest.raises(AlreadyInitialized):
        restarted.initialize()
    assert restarted.account_by_login("alice@example.test") is not None
    assert restarted.membership("subject-1", "tenant-a") is not None
    authority = restarted.authority_for("subject-1", "tenant-a")
    assert authority is not None
    assert [(grant.role_code, grant.scope) for grant in authority.roles] == [
        ("approver", "scope-a")
    ]
    assert [(grant.operation, grant.scope) for grant in authority.permissions] == [
        ("execution.read", "scope-a")
    ]

    restarted.set_tenant_status("tenant-a", "inactive", actor="operator")
    assert restarted.authority_for("subject-1", "tenant-a") is None
    assert store.authority_for("subject-1", "tenant-a") is None
    restarted.set_tenant_status("tenant-a", "active", actor="operator")
    assert store.authority_for("subject-1", "tenant-a") is not None


def test_duplicate_identity_membership_and_grants_leave_no_partial_audit(
    database_path: Path,
) -> None:
    store = provision(database_path)
    store.grant_role("subject-1", "tenant-a", "approver", "scope-a", actor="operator")
    store.grant_permission(
        "subject-1",
        "tenant-a",
        "query",
        "purchase.order",
        "read",
        "scope-a",
        actor="operator",
    )
    before = len(store.audit_entries())

    with pytest.raises(DuplicateAuthorityEntry):
        store.create_account("subject-2", "alice@example.test", actor="operator")
    with pytest.raises(DuplicateAuthorityEntry):
        store.add_membership("subject-1", "tenant-a", actor="operator")
    with pytest.raises(DuplicateAuthorityEntry):
        store.grant_role("subject-1", "tenant-a", "approver", "scope-a", actor="operator")
    with pytest.raises(DuplicateAuthorityEntry):
        store.grant_permission(
            "subject-1",
            "tenant-a",
            "query",
            "purchase.order",
            "read",
            "scope-a",
            actor="operator",
        )

    assert len(store.audit_entries()) == before
    assert len(store.accounts()) == 1
    authority = store.authority_for("subject-1", "tenant-a")
    assert authority is not None
    assert len(authority.roles) == 1
    assert len(authority.permissions) == 1


def test_grants_need_a_live_owner_and_dangling_rows_fail_validation(
    database_path: Path,
) -> None:
    store = provision(database_path)
    with pytest.raises(DanglingAuthorityGrant):
        store.grant_role("missing-subject", "tenant-a", "approver", "scope-a", actor="operator")
    with pytest.raises(DanglingAuthorityGrant):
        store.add_membership("missing-subject", "tenant-a", actor="operator")

    with sqlite3.connect(database_path) as connection:
        connection.execute("PRAGMA foreign_keys = OFF")
        connection.execute(
            "INSERT INTO role_grant (membership_id, incarnation, role_code, scope, created_at) "
            "VALUES (9999, 1, 'approver', 'scope-a', 'now')"
        )
    with pytest.raises(SchemaMismatch):
        store.verify()
    with pytest.raises(SchemaMismatch):
        store.authority_for("subject-1", "tenant-a")


def test_schema_drift_and_unknown_version_are_rejected(database_path: Path) -> None:
    store = provision(database_path)
    with sqlite3.connect(database_path) as connection:
        connection.execute("PRAGMA user_version = 99")
    with pytest.raises(SchemaMismatch):
        store.verify()
    with pytest.raises(SchemaMismatch):
        store.account("subject-1")

    with sqlite3.connect(database_path) as connection:
        connection.execute("PRAGMA user_version = 1")
        connection.execute("DROP TABLE permission_grant")
    with pytest.raises(SchemaMismatch):
        store.verify()


def test_an_existing_business_database_is_not_adopted(database_path: Path) -> None:
    with sqlite3.connect(database_path) as connection:
        connection.execute("CREATE TABLE purchase_orders (key TEXT PRIMARY KEY, amount INTEGER)")
        connection.execute("INSERT INTO purchase_orders VALUES ('order-1', 42)")

    store = AuthorityStore(database_path)
    with pytest.raises(SchemaMismatch):
        store.initialize()
    with pytest.raises(SchemaMismatch):
        store.verify()
    with sqlite3.connect(database_path) as connection:
        assert connection.execute("SELECT amount FROM purchase_orders").fetchone()[0] == 42


def test_revocation_and_reactivation_do_not_restore_old_grants(
    database_path: Path,
) -> None:
    store = provision(database_path)
    store.grant_role("subject-1", "tenant-a", "approver", "scope-a", actor="operator")
    first = store.membership("subject-1", "tenant-a")
    assert first is not None

    revoked = store.revoke_membership("subject-1", "tenant-a", actor="operator")
    assert revoked.status == "revoked"
    assert store.authority_for("subject-1", "tenant-a") is None
    with pytest.raises(DanglingAuthorityGrant):
        store.grant_role("subject-1", "tenant-a", "viewer", "scope-a", actor="operator")

    reactivated = store.add_membership("subject-1", "tenant-a", actor="operator")
    assert reactivated.incarnation == first.incarnation + 2
    authority = store.authority_for("subject-1", "tenant-a")
    assert authority is not None
    assert authority.roles == ()

    store.grant_role("subject-1", "tenant-a", "viewer", "scope-a", actor="operator")
    store.set_account_status("subject-1", "disabled", actor="operator")
    assert store.authority_for("subject-1", "tenant-a") is None


def test_credential_epoch_is_pinned_and_never_written_to_audit(
    database_path: Path,
) -> None:
    store = provision(database_path)
    with pytest.raises(CredentialConflict):
        store.rehash_credential("subject-1", "hash-v2", expected_epoch=2, actor="operator")
    rehashed = store.rehash_credential("subject-1", "hash-v2", expected_epoch=1, actor="operator")
    assert rehashed.credential_epoch == 1
    assert rehashed.credential_hash == "hash-v2"

    reset = store.reset_credential("subject-1", "hash-v3", actor="operator")
    assert reset.credential_epoch == 2
    with pytest.raises(CredentialConflict):
        store.rehash_credential("subject-1", "hash-v4", expected_epoch=1, actor="operator")
    assert all("hash-v" not in entry.detail for entry in store.audit_entries())


def test_identity_ids_cannot_be_reused_after_a_row_is_removed(
    database_path: Path,
) -> None:
    store = provision(database_path)
    with sqlite3.connect(database_path) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("DELETE FROM membership WHERE account_id = 'subject-1'")
        connection.execute("DELETE FROM account WHERE account_id = 'subject-1'")

    with pytest.raises(DuplicateAuthorityEntry):
        store.create_account("subject-1", "bob@example.test", actor="operator")
    created = store.create_account("subject-2", "alice@example.test", actor="operator")
    assert created.account_id == "subject-2"
    with pytest.raises(DuplicateAuthorityEntry):
        store.create_account("subject-3", "alice@example.test", actor="operator")


def test_invalid_inputs_and_memory_paths_are_rejected(database_path: Path) -> None:
    with pytest.raises(InvalidAuthorityInput):
        AuthorityStore(":memory:")
    with pytest.raises(InvalidAuthorityInput):
        AuthorityStore(database_path / "missing-parent" / "authority.sqlite3")

    store = provision(database_path)
    with pytest.raises(InvalidAuthorityInput):
        store.create_account(" subject ", "bob@example.test", actor="operator")
    with pytest.raises(InvalidAuthorityInput):
        store.create_account("subject-2", "bob@example.test", actor="")
    with pytest.raises(InvalidAuthorityInput):
        store.create_account("subject-2", "bob@example.test", actor="operator", credential_epoch=0)
