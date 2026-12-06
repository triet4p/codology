"""Version definition and fail-closed validation for the host authority store.

The schema is owned by the host, versioned in both ``schema_meta`` and
``PRAGMA user_version``, and kept in a dedicated SQLite file. An unknown
version, a missing or extra table, a changed column or a dangling link is a
hard error; the store is never silently adopted or repaired.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping

SCHEMA_VERSION = 1

TABLE_COLUMNS: Mapping[str, tuple[str, ...]] = {
    "schema_meta": ("id", "version"),
    "identity_id_ledger": ("kind", "identity_id", "first_seen_at"),
    "account": (
        "account_id",
        "login_name",
        "status",
        "credential_epoch",
        "credential_hash",
        "created_at",
        "updated_at",
    ),
    "tenant": ("tenant_id", "display_name", "status", "created_at", "updated_at"),
    "membership": (
        "membership_id",
        "account_id",
        "tenant_id",
        "status",
        "incarnation",
        "created_at",
        "updated_at",
    ),
    "role_grant": (
        "grant_id",
        "membership_id",
        "incarnation",
        "role_code",
        "scope",
        "created_at",
    ),
    "permission_grant": (
        "grant_id",
        "membership_id",
        "incarnation",
        "operation",
        "definition",
        "action",
        "scope",
        "created_at",
    ),
    "admin_audit": (
        "audit_id",
        "occurred_at",
        "actor",
        "action",
        "target_type",
        "target_id",
        "detail",
    ),
}

DDL: tuple[str, ...] = (
    """CREATE TABLE schema_meta (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        version INTEGER NOT NULL
    )""",
    """CREATE TABLE identity_id_ledger (
        kind TEXT NOT NULL CHECK (kind IN ('account', 'tenant')),
        identity_id TEXT NOT NULL,
        first_seen_at TEXT NOT NULL,
        PRIMARY KEY (kind, identity_id)
    )""",
    """CREATE TABLE account (
        account_id TEXT PRIMARY KEY CHECK (length(account_id) > 0),
        login_name TEXT NOT NULL CONSTRAINT uq_account_login UNIQUE,
        status TEXT NOT NULL CHECK (status IN ('active', 'disabled')),
        credential_epoch INTEGER NOT NULL CHECK (credential_epoch >= 1),
        credential_hash TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    """CREATE TABLE tenant (
        tenant_id TEXT PRIMARY KEY CHECK (length(tenant_id) > 0),
        display_name TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('active', 'inactive')),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    """CREATE TABLE membership (
        membership_id INTEGER PRIMARY KEY AUTOINCREMENT,
        account_id TEXT NOT NULL CONSTRAINT fk_membership_account
            REFERENCES account(account_id) ON DELETE RESTRICT,
        tenant_id TEXT NOT NULL CONSTRAINT fk_membership_tenant
            REFERENCES tenant(tenant_id) ON DELETE RESTRICT,
        status TEXT NOT NULL CHECK (status IN ('active', 'revoked')),
        incarnation INTEGER NOT NULL CHECK (incarnation >= 1),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        CONSTRAINT uq_membership_subject_tenant UNIQUE (account_id, tenant_id)
    )""",
    """CREATE TABLE role_grant (
        grant_id INTEGER PRIMARY KEY AUTOINCREMENT,
        membership_id INTEGER NOT NULL CONSTRAINT fk_role_grant_membership
            REFERENCES membership(membership_id) ON DELETE RESTRICT,
        incarnation INTEGER NOT NULL CHECK (incarnation >= 1),
        role_code TEXT NOT NULL,
        scope TEXT NOT NULL,
        created_at TEXT NOT NULL,
        CONSTRAINT uq_role_grant UNIQUE (membership_id, incarnation, role_code, scope)
    )""",
    """CREATE TABLE permission_grant (
        grant_id INTEGER PRIMARY KEY AUTOINCREMENT,
        membership_id INTEGER NOT NULL CONSTRAINT fk_permission_grant_membership
            REFERENCES membership(membership_id) ON DELETE RESTRICT,
        incarnation INTEGER NOT NULL CHECK (incarnation >= 1),
        operation TEXT NOT NULL,
        definition TEXT NOT NULL,
        action TEXT NOT NULL,
        scope TEXT NOT NULL,
        created_at TEXT NOT NULL,
        CONSTRAINT uq_permission_grant UNIQUE (
            membership_id, incarnation, operation, definition, action, scope
        )
    )""",
    """CREATE TABLE admin_audit (
        audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
        occurred_at TEXT NOT NULL,
        actor TEXT NOT NULL,
        action TEXT NOT NULL,
        target_type TEXT NOT NULL,
        target_id TEXT NOT NULL,
        detail TEXT NOT NULL
    )""",
)


class AuthorityStoreError(Exception):
    """Base class for authority-store failures."""


class AuthorityStoreUnavailable(AuthorityStoreError):
    """The dedicated authority file could not be opened or locked."""


class InvalidAuthorityInput(AuthorityStoreError):
    """A caller supplied an unusable identifier, status or value."""


class SchemaMismatch(AuthorityStoreError):
    """The file is not this exact versioned authority schema, or has bad links."""


class AlreadyInitialized(AuthorityStoreError):
    """The authority store already exists; bootstrap must not be repeated."""


class DuplicateAuthorityEntry(AuthorityStoreError):
    """An identity, membership or explicit grant would no longer be unique."""


class DanglingAuthorityGrant(AuthorityStoreError):
    """A grant or membership has no live owner in this store."""


class AuthorityNotFound(AuthorityStoreError):
    """The addressed authority entry does not exist."""


class CredentialConflict(AuthorityStoreError):
    """A credential update lost a concurrent epoch race."""


class CredentialStateConflict(AuthorityStoreError):
    """The account is not in the state this credential change requires."""


def translate_integrity_error(error: sqlite3.IntegrityError) -> AuthorityStoreError:
    message = str(error).lower()
    if "fk_" in message or "foreign key" in message:
        return DanglingAuthorityGrant(f"authority entry has no live owner: {error}")
    if "uq_" in message or "unique" in message:
        return DuplicateAuthorityEntry(f"authority entry is not unique: {error}")
    return InvalidAuthorityInput(f"authority entry violates its schema: {error}")


def validate_schema(connection: sqlite3.Connection) -> None:
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if version != SCHEMA_VERSION:
        raise SchemaMismatch(f"expected schema version {SCHEMA_VERSION}, found {version}.")
    tables = {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
    }
    if tables != set(TABLE_COLUMNS):
        raise SchemaMismatch(
            f"authority tables do not match version {SCHEMA_VERSION}: "
            f"missing {sorted(set(TABLE_COLUMNS) - tables)}, "
            f"unexpected {sorted(tables - set(TABLE_COLUMNS))}."
        )
    for table, expected in TABLE_COLUMNS.items():
        found = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
        if found != set(expected):
            raise SchemaMismatch(f"table {table!r} does not match the versioned schema.")
    stored = connection.execute("SELECT version FROM schema_meta").fetchall()
    if len(stored) != 1 or stored[0][0] != SCHEMA_VERSION:
        raise SchemaMismatch("schema_meta does not hold the single supported version.")
    dangling = connection.execute("PRAGMA foreign_key_check").fetchone()
    if dangling is not None:
        raise SchemaMismatch("authority store contains a dangling grant or membership.")


__all__ = [
    "DDL",
    "SCHEMA_VERSION",
    "TABLE_COLUMNS",
    "AlreadyInitialized",
    "AuthorityNotFound",
    "AuthorityStoreError",
    "AuthorityStoreUnavailable",
    "CredentialConflict",
    "CredentialStateConflict",
    "DanglingAuthorityGrant",
    "DuplicateAuthorityEntry",
    "InvalidAuthorityInput",
    "SchemaMismatch",
    "translate_integrity_error",
    "validate_schema",
]
