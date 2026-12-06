"""Immutable records and input checks for the host authority store.

These values carry stored authority facts only. A caller must not treat a
record as a verified identity, a session or a business permission.
"""

from __future__ import annotations

import sqlite3
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from codology.host.authority.schema import InvalidAuthorityInput


@dataclass(frozen=True, slots=True)
class Account:
    account_id: str
    login_name: str
    status: Literal["active", "disabled"]
    credential_epoch: int
    credential_hash: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class Tenant:
    tenant_id: str
    display_name: str
    status: Literal["active", "inactive"]
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class Membership:
    membership_id: int
    account_id: str
    tenant_id: str
    status: Literal["active", "revoked"]
    incarnation: int


@dataclass(frozen=True, slots=True)
class RoleGrant:
    membership_id: int
    incarnation: int
    role_code: str
    scope: str


@dataclass(frozen=True, slots=True)
class PermissionGrant:
    membership_id: int
    incarnation: int
    operation: str
    definition: str
    action: str
    scope: str


@dataclass(frozen=True, slots=True)
class ActiveAuthority:
    """One consistent read of a live subject/tenant and its explicit grants."""

    account: Account
    tenant: Tenant
    membership: Membership
    roles: tuple[RoleGrant, ...]
    permissions: tuple[PermissionGrant, ...]


@dataclass(frozen=True, slots=True)
class AuditEntry:
    audit_id: int
    occurred_at: str
    actor: str
    action: str
    target_type: str
    target_id: str
    detail: str


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


def require_text(value: object, name: str, *, limit: int = 256) -> str:
    if not isinstance(value, str) or not value.strip() or value.strip() != value:
        raise InvalidAuthorityInput(f"{name} must be a non-empty trimmed string.")
    if len(value) > limit:
        raise InvalidAuthorityInput(f"{name} exceeds {limit} characters.")
    if any(ord(character) < 32 for character in value):
        raise InvalidAuthorityInput(f"{name} contains a control character.")
    return value


def require_login(value: str) -> str:
    return unicodedata.normalize("NFC", require_text(value, "login_name"))


def require_epoch(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise InvalidAuthorityInput("credential_epoch must be a positive integer.")
    return value


def account_from_row(row: sqlite3.Row) -> Account:
    return Account(
        account_id=row["account_id"],
        login_name=row["login_name"],
        status=row["status"],
        credential_epoch=row["credential_epoch"],
        credential_hash=row["credential_hash"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def tenant_from_row(row: sqlite3.Row) -> Tenant:
    return Tenant(
        tenant_id=row["tenant_id"],
        display_name=row["display_name"],
        status=row["status"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def membership_from_row(row: sqlite3.Row) -> Membership:
    return Membership(
        membership_id=row["membership_id"],
        account_id=row["account_id"],
        tenant_id=row["tenant_id"],
        status=row["status"],
        incarnation=row["incarnation"],
    )


def audit_entry_from_row(row: sqlite3.Row) -> AuditEntry:
    return AuditEntry(
        audit_id=row["audit_id"],
        occurred_at=row["occurred_at"],
        actor=row["actor"],
        action=row["action"],
        target_type=row["target_type"],
        target_id=row["target_id"],
        detail=row["detail"],
    )


__all__ = [
    "Account",
    "ActiveAuthority",
    "AuditEntry",
    "Membership",
    "PermissionGrant",
    "RoleGrant",
    "Tenant",
    "account_from_row",
    "audit_entry_from_row",
    "membership_from_row",
    "now_iso",
    "require_epoch",
    "require_login",
    "require_text",
    "tenant_from_row",
]
