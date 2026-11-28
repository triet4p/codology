"""Host-local authority persistence built on a dedicated SQLite file.

Every entry point validates the versioned schema and referential integrity
before reading or writing. Administrative changes and their audit entry commit
in one transaction, and each call uses a short connection so a committed change
is visible to the next call and no snapshot survives a process restart.

This module stores authority facts only. It does not verify credentials,
decide policy, issue sessions or grant business access by itself.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Literal, final

from codology.host_authority_records import (
    Account,
    ActiveAuthority,
    AuditEntry,
    Membership,
    PermissionGrant,
    RoleGrant,
    Tenant,
    account_from_row,
    membership_from_row,
    now_iso,
    require_epoch,
    require_login,
    require_text,
    tenant_from_row,
)
from codology.host_authority_schema import (
    DDL,
    SCHEMA_VERSION,
    AlreadyInitialized,
    AuthorityNotFound,
    AuthorityStoreError,
    AuthorityStoreUnavailable,
    CredentialConflict,
    DanglingAuthorityGrant,
    DuplicateAuthorityEntry,
    InvalidAuthorityInput,
    SchemaMismatch,
    translate_integrity_error,
    validate_schema,
)


@final
class AuthorityStore:
    """A dedicated file-backed authority source shared by local launchers."""

    def __init__(self, path: str | Path, *, timeout: float = 5.0) -> None:
        target = Path(path)
        rendered = str(target)
        if not rendered or rendered == ":memory:" or rendered.startswith("file:"):
            raise InvalidAuthorityInput("authority store requires a real file path.")
        if not target.parent.is_dir():
            raise InvalidAuthorityInput("authority store parent directory does not exist.")
        if timeout <= 0:
            raise InvalidAuthorityInput("timeout must be positive.")
        self.path = target
        self.timeout = timeout

    def _open(self) -> sqlite3.Connection:
        try:
            connection = sqlite3.connect(str(self.path), timeout=self.timeout, isolation_level=None)
        except sqlite3.Error as error:
            raise AuthorityStoreUnavailable(f"cannot open authority store: {error}") from error
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute(f"PRAGMA busy_timeout = {round(self.timeout * 1000)}")
        except sqlite3.Error as error:
            connection.close()
            raise AuthorityStoreUnavailable(f"cannot configure authority store: {error}") from error
        return connection

    @contextmanager
    def _connection(self, *, write: bool) -> Generator[sqlite3.Connection]:
        connection = self._open()
        try:
            if write:
                connection.execute("BEGIN IMMEDIATE")
            else:
                connection.execute("PRAGMA query_only = ON")
            validate_schema(connection)
            yield connection
            if write:
                connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def _apply(
        self,
        action: str,
        target_type: str,
        target_id: str,
        actor: str,
        work: Callable[[sqlite3.Connection], str],
    ) -> None:
        checked_actor = require_text(actor, "actor")
        try:
            with self._connection(write=True) as connection:
                detail = work(connection)
                self._audit(connection, checked_actor, action, target_type, target_id, detail)
        except sqlite3.IntegrityError as error:
            raise translate_integrity_error(error) from error

    @staticmethod
    def _audit(
        connection: sqlite3.Connection,
        actor: str,
        action: str,
        target_type: str,
        target_id: str,
        detail: str,
    ) -> None:
        connection.execute(
            "INSERT INTO admin_audit "
            "(occurred_at, actor, action, target_type, target_id, detail) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (now_iso(), actor, action, target_type, target_id, detail),
        )

    @staticmethod
    def _claim_identity(connection: sqlite3.Connection, kind: str, identity_id: str) -> None:
        connection.execute(
            "INSERT INTO identity_id_ledger (kind, identity_id, first_seen_at) VALUES (?, ?, ?)",
            (kind, identity_id, now_iso()),
        )

    def initialize(self) -> None:
        """Create the empty store once; never re-bootstrap or adopt another DB."""
        connection = self._open()
        try:
            connection.execute("BEGIN IMMEDIATE")
            tables = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table' "
                    "AND name NOT LIKE 'sqlite_%'"
                )
            }
            if tables:
                try:
                    validate_schema(connection)
                except SchemaMismatch as error:
                    raise SchemaMismatch(
                        f"refusing to initialize over a non-authority database: {error}"
                    ) from error
                raise AlreadyInitialized("authority store is already initialized.")
            for statement in DDL:
                connection.execute(statement)
            connection.execute(
                "INSERT INTO schema_meta (id, version) VALUES (1, ?)", (SCHEMA_VERSION,)
            )
            connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def verify(self) -> int:
        """Validate schema, version and links; return the supported version."""
        with self._connection(write=False) as connection:
            validate_schema(connection)
            return SCHEMA_VERSION

    def schema_version(self) -> int:
        with self._connection(write=False) as connection:
            return int(connection.execute("SELECT version FROM schema_meta").fetchone()[0])

    def account(self, account_id: str) -> Account | None:
        with self._connection(write=False) as connection:
            row = connection.execute(
                "SELECT * FROM account WHERE account_id = ?",
                (require_text(account_id, "account_id"),),
            ).fetchone()
            return None if row is None else account_from_row(row)

    def account_by_login(self, login_name: str) -> Account | None:
        with self._connection(write=False) as connection:
            row = connection.execute(
                "SELECT * FROM account WHERE login_name = ?", (require_login(login_name),)
            ).fetchone()
            return None if row is None else account_from_row(row)

    def accounts(self) -> tuple[Account, ...]:
        with self._connection(write=False) as connection:
            return tuple(
                account_from_row(row) for row in connection.execute("SELECT * FROM account")
            )

    def tenant(self, tenant_id: str) -> Tenant | None:
        with self._connection(write=False) as connection:
            row = connection.execute(
                "SELECT * FROM tenant WHERE tenant_id = ?",
                (require_text(tenant_id, "tenant_id"),),
            ).fetchone()
            return None if row is None else tenant_from_row(row)

    def membership(self, account_id: str, tenant_id: str) -> Membership | None:
        with self._connection(write=False) as connection:
            row = connection.execute(
                "SELECT * FROM membership WHERE account_id = ? AND tenant_id = ?",
                (require_text(account_id, "account_id"), require_text(tenant_id, "tenant_id")),
            ).fetchone()
            return None if row is None else membership_from_row(row)

    def authority_for(self, account_id: str, tenant_id: str) -> ActiveAuthority | None:
        """Read one live subject/tenant grant set in a single consistent read."""
        subject = require_text(account_id, "account_id")
        tenant = require_text(tenant_id, "tenant_id")
        with self._connection(write=False) as connection:
            row = connection.execute(
                "SELECT a.account_id, a.login_name, a.status AS account_status, "
                "a.credential_epoch, a.credential_hash, a.created_at AS account_created_at, "
                "a.updated_at AS account_updated_at, "
                "t.tenant_id, t.display_name, t.status AS tenant_status, "
                "t.created_at AS tenant_created_at, t.updated_at AS tenant_updated_at, "
                "m.membership_id, m.status AS membership_status, m.incarnation "
                "FROM membership AS m "
                "JOIN account AS a ON a.account_id = m.account_id "
                "JOIN tenant AS t ON t.tenant_id = m.tenant_id "
                "WHERE m.account_id = ? AND m.tenant_id = ?",
                (subject, tenant),
            ).fetchone()
            if row is None:
                return None
            if (
                row["account_status"] != "active"
                or row["tenant_status"] != "active"
                or row["membership_status"] != "active"
            ):
                return None
            account = Account(
                account_id=row["account_id"],
                login_name=row["login_name"],
                status="active",
                credential_epoch=row["credential_epoch"],
                credential_hash=row["credential_hash"],
                created_at=row["account_created_at"],
                updated_at=row["account_updated_at"],
            )
            tenant_record = Tenant(
                tenant_id=row["tenant_id"],
                display_name=row["display_name"],
                status="active",
                created_at=row["tenant_created_at"],
                updated_at=row["tenant_updated_at"],
            )
            membership = Membership(
                membership_id=row["membership_id"],
                account_id=subject,
                tenant_id=tenant,
                status="active",
                incarnation=row["incarnation"],
            )
            roles = tuple(
                RoleGrant(
                    membership_id=grant["membership_id"],
                    incarnation=grant["incarnation"],
                    role_code=grant["role_code"],
                    scope=grant["scope"],
                )
                for grant in connection.execute(
                    "SELECT membership_id, incarnation, role_code, scope FROM role_grant "
                    "WHERE membership_id = ? AND incarnation = ?",
                    (membership.membership_id, membership.incarnation),
                )
            )
            permissions = tuple(
                PermissionGrant(
                    membership_id=grant["membership_id"],
                    incarnation=grant["incarnation"],
                    operation=grant["operation"],
                    definition=grant["definition"],
                    action=grant["action"],
                    scope=grant["scope"],
                )
                for grant in connection.execute(
                    "SELECT membership_id, incarnation, operation, definition, action, scope "
                    "FROM permission_grant WHERE membership_id = ? AND incarnation = ?",
                    (membership.membership_id, membership.incarnation),
                )
            )
            return ActiveAuthority(account, tenant_record, membership, roles, permissions)

    def audit_entries(self, *, limit: object = 100) -> tuple[AuditEntry, ...]:
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 1000:
            raise InvalidAuthorityInput("audit limit must be between 1 and 1000.")
        with self._connection(write=False) as connection:
            return tuple(
                AuditEntry(
                    audit_id=row["audit_id"],
                    occurred_at=row["occurred_at"],
                    actor=row["actor"],
                    action=row["action"],
                    target_type=row["target_type"],
                    target_id=row["target_id"],
                    detail=row["detail"],
                )
                for row in connection.execute(
                    "SELECT * FROM admin_audit ORDER BY audit_id DESC LIMIT ?", (limit,)
                )
            )

    def create_account(
        self,
        account_id: str,
        login_name: str,
        *,
        actor: str,
        credential_hash: str | None = None,
        credential_epoch: int = 1,
    ) -> Account:
        subject = require_text(account_id, "account_id")
        login = require_login(login_name)
        epoch = require_epoch(credential_epoch)
        hashed = (
            None
            if credential_hash is None
            else require_text(credential_hash, "credential_hash", limit=512)
        )
        created = now_iso()

        def work(connection: sqlite3.Connection) -> str:
            self._claim_identity(connection, "account", subject)
            connection.execute(
                "INSERT INTO account "
                "(account_id, login_name, status, credential_epoch, credential_hash, "
                "created_at, updated_at) VALUES (?, ?, 'active', ?, ?, ?, ?)",
                (subject, login, epoch, hashed, created, created),
            )
            return json.dumps({"account_id": subject, "login_name": login}, sort_keys=True)

        self._apply("account.create", "account", subject, actor, work)
        found = self.account(subject)
        assert found is not None
        return found

    def set_account_status(
        self, account_id: str, status: Literal["active", "disabled"], *, actor: str
    ) -> Account:
        subject = require_text(account_id, "account_id")
        if status not in ("active", "disabled"):
            raise InvalidAuthorityInput("account status must be active or disabled.")

        def work(connection: sqlite3.Connection) -> str:
            cursor = connection.execute(
                "UPDATE account SET status = ?, updated_at = ? WHERE account_id = ?",
                (status, now_iso(), subject),
            )
            if cursor.rowcount != 1:
                raise AuthorityNotFound(f"no account {subject!r}.")
            return json.dumps({"account_id": subject, "status": status}, sort_keys=True)

        self._apply("account.status", "account", subject, actor, work)
        found = self.account(subject)
        assert found is not None
        return found

    def rehash_credential(
        self, account_id: str, credential_hash: str, *, expected_epoch: int, actor: str
    ) -> Account:
        """Replace a hash after verification without bumping the credential epoch."""
        subject = require_text(account_id, "account_id")
        hashed = require_text(credential_hash, "credential_hash", limit=512)
        epoch = require_epoch(expected_epoch)

        def work(connection: sqlite3.Connection) -> str:
            cursor = connection.execute(
                "UPDATE account SET credential_hash = ?, updated_at = ? "
                "WHERE account_id = ? AND credential_epoch = ?",
                (hashed, now_iso(), subject, epoch),
            )
            if cursor.rowcount != 1:
                if (
                    connection.execute(
                        "SELECT 1 FROM account WHERE account_id = ?", (subject,)
                    ).fetchone()
                    is None
                ):
                    raise AuthorityNotFound(f"no account {subject!r}.")
                raise CredentialConflict(f"credential epoch changed for {subject!r}.")
            return json.dumps({"account_id": subject, "result": "rehashed"}, sort_keys=True)

        self._apply("credential.rehash", "account", subject, actor, work)
        found = self.account(subject)
        assert found is not None
        return found

    def reset_credential(self, account_id: str, credential_hash: str, *, actor: str) -> Account:
        """Install a new credential and bump epoch in one authority transaction."""
        subject = require_text(account_id, "account_id")
        hashed = require_text(credential_hash, "credential_hash", limit=512)

        def work(connection: sqlite3.Connection) -> str:
            row = connection.execute(
                "SELECT credential_epoch FROM account WHERE account_id = ?", (subject,)
            ).fetchone()
            if row is None:
                raise AuthorityNotFound(f"no account {subject!r}.")
            epoch = int(row[0]) + 1
            connection.execute(
                "UPDATE account SET credential_hash = ?, credential_epoch = ?, updated_at = ? "
                "WHERE account_id = ?",
                (hashed, epoch, now_iso(), subject),
            )
            return json.dumps({"account_id": subject, "credential_epoch": epoch}, sort_keys=True)

        self._apply("credential.reset", "account", subject, actor, work)
        found = self.account(subject)
        assert found is not None
        return found

    def create_tenant(self, tenant_id: str, display_name: str, *, actor: str) -> Tenant:
        tenant = require_text(tenant_id, "tenant_id")
        name = require_text(display_name, "display_name")
        created = now_iso()

        def work(connection: sqlite3.Connection) -> str:
            self._claim_identity(connection, "tenant", tenant)
            connection.execute(
                "INSERT INTO tenant (tenant_id, display_name, status, created_at, updated_at) "
                "VALUES (?, ?, 'active', ?, ?)",
                (tenant, name, created, created),
            )
            return json.dumps({"tenant_id": tenant, "display_name": name}, sort_keys=True)

        self._apply("tenant.create", "tenant", tenant, actor, work)
        found = self.tenant(tenant)
        assert found is not None
        return found

    def set_tenant_status(
        self, tenant_id: str, status: Literal["active", "inactive"], *, actor: str
    ) -> Tenant:
        tenant = require_text(tenant_id, "tenant_id")
        if status not in ("active", "inactive"):
            raise InvalidAuthorityInput("tenant status must be active or inactive.")

        def work(connection: sqlite3.Connection) -> str:
            cursor = connection.execute(
                "UPDATE tenant SET status = ?, updated_at = ? WHERE tenant_id = ?",
                (status, now_iso(), tenant),
            )
            if cursor.rowcount != 1:
                raise AuthorityNotFound(f"no tenant {tenant!r}.")
            return json.dumps({"tenant_id": tenant, "status": status}, sort_keys=True)

        self._apply("tenant.status", "tenant", tenant, actor, work)
        found = self.tenant(tenant)
        assert found is not None
        return found

    def _live_membership(
        self, connection: sqlite3.Connection, account_id: str, tenant_id: str
    ) -> sqlite3.Row:
        row = connection.execute(
            "SELECT m.membership_id, m.incarnation, m.status AS membership_status, "
            "a.status AS account_status, t.status AS tenant_status "
            "FROM membership AS m "
            "JOIN account AS a ON a.account_id = m.account_id "
            "JOIN tenant AS t ON t.tenant_id = m.tenant_id "
            "WHERE m.account_id = ? AND m.tenant_id = ?",
            (account_id, tenant_id),
        ).fetchone()
        if row is None:
            raise DanglingAuthorityGrant(
                f"no membership for account {account_id!r} in tenant {tenant_id!r}."
            )
        if row["account_status"] != "active" or row["tenant_status"] != "active":
            raise DanglingAuthorityGrant("grants require an active account and tenant.")
        return row

    def add_membership(self, account_id: str, tenant_id: str, *, actor: str) -> Membership:
        subject = require_text(account_id, "account_id")
        tenant = require_text(tenant_id, "tenant_id")
        target = f"{subject}/{tenant}"

        def work(connection: sqlite3.Connection) -> str:
            account = connection.execute(
                "SELECT status FROM account WHERE account_id = ?", (subject,)
            ).fetchone()
            tenant_row = connection.execute(
                "SELECT status FROM tenant WHERE tenant_id = ?", (tenant,)
            ).fetchone()
            if account is None or tenant_row is None:
                raise DanglingAuthorityGrant("membership needs an existing account and tenant.")
            if account["status"] != "active" or tenant_row["status"] != "active":
                raise DanglingAuthorityGrant("membership needs an active account and tenant.")
            row = connection.execute(
                "SELECT membership_id, incarnation, status FROM membership "
                "WHERE account_id = ? AND tenant_id = ?",
                (subject, tenant),
            ).fetchone()
            if row is not None and row["status"] == "active":
                raise DuplicateAuthorityEntry(f"active membership {target!r} already exists.")
            if row is None:
                connection.execute(
                    "INSERT INTO membership "
                    "(account_id, tenant_id, status, incarnation, created_at, updated_at) "
                    "VALUES (?, ?, 'active', 1, ?, ?)",
                    (subject, tenant, now_iso(), now_iso()),
                )
                incarnation = 1
            else:
                incarnation = int(row["incarnation"]) + 1
                connection.execute(
                    "UPDATE membership SET status = 'active', incarnation = ?, updated_at = ? "
                    "WHERE membership_id = ?",
                    (incarnation, now_iso(), row["membership_id"]),
                )
            return json.dumps(
                {"account_id": subject, "tenant_id": tenant, "incarnation": incarnation},
                sort_keys=True,
            )

        self._apply("membership.set_active", "membership", target, actor, work)
        found = self.membership(subject, tenant)
        assert found is not None
        return found

    def revoke_membership(self, account_id: str, tenant_id: str, *, actor: str) -> Membership:
        subject = require_text(account_id, "account_id")
        tenant = require_text(tenant_id, "tenant_id")
        target = f"{subject}/{tenant}"

        def work(connection: sqlite3.Connection) -> str:
            row = connection.execute(
                "SELECT membership_id, incarnation, status FROM membership "
                "WHERE account_id = ? AND tenant_id = ?",
                (subject, tenant),
            ).fetchone()
            if row is None:
                raise AuthorityNotFound(f"no membership {target!r}.")
            if row["status"] == "revoked":
                return json.dumps(
                    {"account_id": subject, "tenant_id": tenant, "changed": False},
                    sort_keys=True,
                )
            incarnation = int(row["incarnation"]) + 1
            connection.execute(
                "UPDATE membership SET status = 'revoked', incarnation = ?, updated_at = ? "
                "WHERE membership_id = ?",
                (incarnation, now_iso(), row["membership_id"]),
            )
            return json.dumps(
                {"account_id": subject, "tenant_id": tenant, "incarnation": incarnation},
                sort_keys=True,
            )

        self._apply("membership.revoke", "membership", target, actor, work)
        found = self.membership(subject, tenant)
        assert found is not None
        return found

    def grant_role(
        self, account_id: str, tenant_id: str, role: str, scope: str, *, actor: str
    ) -> RoleGrant:
        subject = require_text(account_id, "account_id")
        tenant = require_text(tenant_id, "tenant_id")
        role_code = require_text(role, "role")
        granted_scope = require_text(scope, "scope")

        def work(connection: sqlite3.Connection) -> str:
            membership = self._live_membership(connection, subject, tenant)
            if membership["membership_status"] != "active":
                raise DanglingAuthorityGrant("cannot grant on a revoked membership.")
            connection.execute(
                "INSERT INTO role_grant "
                "(membership_id, incarnation, role_code, scope, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    membership["membership_id"],
                    membership["incarnation"],
                    role_code,
                    granted_scope,
                    now_iso(),
                ),
            )
            return json.dumps(
                {
                    "account_id": subject,
                    "tenant_id": tenant,
                    "role": role_code,
                    "scope": granted_scope,
                },
                sort_keys=True,
            )

        self._apply("role.grant", "role_grant", f"{subject}/{tenant}", actor, work)
        authority = self.authority_for(subject, tenant)
        assert authority is not None
        return next(
            grant
            for grant in authority.roles
            if grant.role_code == role_code and grant.scope == granted_scope
        )

    def revoke_role(
        self, account_id: str, tenant_id: str, role: str, scope: str, *, actor: str
    ) -> None:
        subject = require_text(account_id, "account_id")
        tenant = require_text(tenant_id, "tenant_id")
        role_code = require_text(role, "role")
        granted_scope = require_text(scope, "scope")

        def work(connection: sqlite3.Connection) -> str:
            membership = self._live_membership(connection, subject, tenant)
            cursor = connection.execute(
                "DELETE FROM role_grant WHERE membership_id = ? AND incarnation = ? "
                "AND role_code = ? AND scope = ?",
                (
                    membership["membership_id"],
                    membership["incarnation"],
                    role_code,
                    granted_scope,
                ),
            )
            if cursor.rowcount != 1:
                raise AuthorityNotFound(
                    f"no current role grant {role_code!r} in {granted_scope!r}."
                )
            return json.dumps(
                {
                    "account_id": subject,
                    "tenant_id": tenant,
                    "role": role_code,
                    "scope": granted_scope,
                },
                sort_keys=True,
            )

        self._apply("role.revoke", "role_grant", f"{subject}/{tenant}", actor, work)

    def grant_permission(
        self,
        account_id: str,
        tenant_id: str,
        operation: str,
        definition: str,
        action: str,
        scope: str,
        *,
        actor: str,
    ) -> PermissionGrant:
        subject = require_text(account_id, "account_id")
        tenant = require_text(tenant_id, "tenant_id")
        grant_operation = require_text(operation, "operation")
        grant_definition = require_text(definition, "definition")
        grant_action = require_text(action, "action")
        granted_scope = require_text(scope, "scope")

        def work(connection: sqlite3.Connection) -> str:
            membership = self._live_membership(connection, subject, tenant)
            if membership["membership_status"] != "active":
                raise DanglingAuthorityGrant("cannot grant on a revoked membership.")
            connection.execute(
                "INSERT INTO permission_grant "
                "(membership_id, incarnation, operation, definition, action, scope, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    membership["membership_id"],
                    membership["incarnation"],
                    grant_operation,
                    grant_definition,
                    grant_action,
                    granted_scope,
                    now_iso(),
                ),
            )
            return json.dumps(
                {
                    "account_id": subject,
                    "tenant_id": tenant,
                    "operation": grant_operation,
                    "definition": grant_definition,
                    "action": grant_action,
                    "scope": granted_scope,
                },
                sort_keys=True,
            )

        self._apply("permission.grant", "permission_grant", f"{subject}/{tenant}", actor, work)
        authority = self.authority_for(subject, tenant)
        assert authority is not None
        return next(
            grant
            for grant in authority.permissions
            if grant.operation == grant_operation
            and grant.definition == grant_definition
            and grant.action == grant_action
            and grant.scope == granted_scope
        )

    def revoke_permission(
        self,
        account_id: str,
        tenant_id: str,
        operation: str,
        definition: str,
        action: str,
        scope: str,
        *,
        actor: str,
    ) -> None:
        subject = require_text(account_id, "account_id")
        tenant = require_text(tenant_id, "tenant_id")
        grant_operation = require_text(operation, "operation")
        grant_definition = require_text(definition, "definition")
        grant_action = require_text(action, "action")
        granted_scope = require_text(scope, "scope")

        def work(connection: sqlite3.Connection) -> str:
            membership = self._live_membership(connection, subject, tenant)
            cursor = connection.execute(
                "DELETE FROM permission_grant WHERE membership_id = ? AND incarnation = ? "
                "AND operation = ? AND definition = ? AND action = ? AND scope = ?",
                (
                    membership["membership_id"],
                    membership["incarnation"],
                    grant_operation,
                    grant_definition,
                    grant_action,
                    granted_scope,
                ),
            )
            if cursor.rowcount != 1:
                raise AuthorityNotFound("no current permission grant matches those fields.")
            return json.dumps(
                {
                    "account_id": subject,
                    "tenant_id": tenant,
                    "operation": grant_operation,
                    "definition": grant_definition,
                    "action": grant_action,
                    "scope": granted_scope,
                },
                sort_keys=True,
            )

        self._apply("permission.revoke", "permission_grant", f"{subject}/{tenant}", actor, work)


__all__ = [
    "SCHEMA_VERSION",
    "Account",
    "ActiveAuthority",
    "AlreadyInitialized",
    "AuditEntry",
    "AuthorityNotFound",
    "AuthorityStore",
    "AuthorityStoreError",
    "AuthorityStoreUnavailable",
    "CredentialConflict",
    "DanglingAuthorityGrant",
    "DuplicateAuthorityEntry",
    "InvalidAuthorityInput",
    "Membership",
    "PermissionGrant",
    "RoleGrant",
    "SchemaMismatch",
    "Tenant",
]
