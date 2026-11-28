"""Consistent live-authority reads for the host-local authority store.

The store owns the pinned connection and transaction; this module turns one
membership row plus its current-incarnation grants into immutable records. It
does not decide policy, verify a credential or create a session.
"""

from __future__ import annotations

import sqlite3

from codology.host_authority_records import (
    Account,
    ActiveAuthority,
    Membership,
    PermissionGrant,
    RoleGrant,
    Tenant,
)


def read_active_authority(
    connection: sqlite3.Connection, account_id: str, tenant_id: str
) -> ActiveAuthority | None:
    """Read one live subject/tenant grant set under the caller's transaction."""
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
        (account_id, tenant_id),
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
        account_id=account_id,
        tenant_id=tenant_id,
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


__all__ = ["read_active_authority"]
