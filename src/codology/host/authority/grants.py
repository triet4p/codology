"""Operator-only grant and revocation of durable host authority.

The host console names an existing account, tenant, scope and one exact role or
permission tuple. Every change goes through :class:`AuthorityStore`, so the
grant and its administrative audit commit in one transaction and a committed
change is visible to the next reader. No grant is inferred from a login name,
an account name or a membership that is not active.

The operator must attach an interactive terminal controlled by the host; that
is a deployment prerequisite, not OS access control. This module reads no
secret, emits no credential or hash in a receipt or error, and enforces no
business gate.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import final

from codology.host.authority.store import AuthorityStore
from codology.host.authority.schema import AuthorityStoreError
from codology.host.authority.bootstrap import OperatorConsole

MAX_OPERATOR_LABEL_LENGTH = 128

GRANT_CONFIRMATION = "GRANT"
REVOKE_CONFIRMATION = "REVOKE"

ROLE_GRANT_ACTION = "role.grant"
ROLE_REVOKE_ACTION = "role.revoke"
PERMISSION_GRANT_ACTION = "permission.grant"
PERMISSION_REVOKE_ACTION = "permission.revoke"


class GrantError(Exception):
    """Base error for the operator grant path; messages carry safe metadata only."""


class GrantPrerequisiteError(GrantError):
    """The console or authority store does not satisfy an operator prerequisite."""


class GrantRefused(GrantError):
    """The requested grant or revocation was refused before any audit was written."""


def _checked_text(value: object, name: str, *, limit: int = 256) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > limit
        or value != value.strip()
        or "*" in value
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)
    ):
        raise GrantRefused(f"{name} must be one bounded, explicit value.")
    return value


def _checked_operator_label(value: object) -> str:
    return _checked_text(value, "operator_label", limit=MAX_OPERATOR_LABEL_LENGTH)


@dataclass(frozen=True, slots=True)
class RoleGrantRequest:
    """One exact role, scope, account and tenant named by the operator."""

    account_id: str
    tenant_id: str
    role: str
    scope: str
    operator_label: str


@dataclass(frozen=True, slots=True)
class PermissionGrantRequest:
    """One exact operation/definition/action tuple, scope, account and tenant."""

    account_id: str
    tenant_id: str
    operation: str
    definition: str
    action: str
    scope: str
    operator_label: str


@dataclass(frozen=True, slots=True)
class GrantReceipt:
    """Safe observable result of one console grant or revocation."""

    account_id: str
    tenant_id: str
    scope: str
    action: str
    target: str


@final
class HostGrantAdmin:
    """Apply exact role and permission changes to one already bootstrapped store.

    An instance is created by the operator console or another explicitly
    trusted deployment entry point. No OMP tool, agent callback or business
    request is wired here, and every change needs a trusted console plus an
    explicit confirmation.
    """

    def __init__(self, store_path: str | Path, console: OperatorConsole) -> None:
        target = Path(store_path)
        rendered = str(target)
        if not rendered or rendered == ":memory:" or rendered.startswith("file:"):
            raise GrantPrerequisiteError("host grants require a real authority file path.")
        if not target.parent.is_dir():
            raise GrantPrerequisiteError("host grants parent directory does not exist.")
        if not target.is_file():
            raise GrantPrerequisiteError(
                "the authority store does not exist; run the operator bootstrap first."
            )
        self._store = AuthorityStore(target)
        self._console = console

    @property
    def store_path(self) -> Path:
        """The authority file this service administers; never reinitialized."""
        return self._store.path

    def grant_role(self, request: RoleGrantRequest) -> GrantReceipt:
        """Grant one exact role in one scope after an explicit GRANT prompt."""
        operator = _checked_operator_label(request.operator_label)
        account_id = _checked_text(request.account_id, "account_id")
        tenant_id = _checked_text(request.tenant_id, "tenant_id")
        role = _checked_text(request.role, "role")
        scope = _checked_text(request.scope, "scope")
        self._require_console()
        self._require_live_membership(account_id, tenant_id)
        self._confirm(
            GRANT_CONFIRMATION,
            f"Type {GRANT_CONFIRMATION} to grant role={role} scope={scope} "
            f"to account={account_id} in tenant={tenant_id}: ",
        )
        self._apply(
            lambda: self._store.grant_role(account_id, tenant_id, role, scope, actor=operator)
        )
        return GrantReceipt(account_id, tenant_id, scope, ROLE_GRANT_ACTION, f"role/{role}")

    def revoke_role(self, request: RoleGrantRequest) -> GrantReceipt:
        """Revoke one exact role in one scope after an explicit REVOKE prompt."""
        operator = _checked_operator_label(request.operator_label)
        account_id = _checked_text(request.account_id, "account_id")
        tenant_id = _checked_text(request.tenant_id, "tenant_id")
        role = _checked_text(request.role, "role")
        scope = _checked_text(request.scope, "scope")
        self._require_console()
        self._require_live_membership(account_id, tenant_id)
        self._confirm(
            REVOKE_CONFIRMATION,
            f"Type {REVOKE_CONFIRMATION} to revoke role={role} scope={scope} "
            f"from account={account_id} in tenant={tenant_id}: ",
        )
        self._apply(
            lambda: self._store.revoke_role(account_id, tenant_id, role, scope, actor=operator)
        )
        return GrantReceipt(account_id, tenant_id, scope, ROLE_REVOKE_ACTION, f"role/{role}")

    def grant_permission(self, request: PermissionGrantRequest) -> GrantReceipt:
        """Grant one exact permission tuple after an explicit GRANT prompt."""
        operator = _checked_operator_label(request.operator_label)
        account_id, tenant_id, operation, definition, action, scope = self._permission_fields(
            request
        )
        self._require_console()
        self._require_live_membership(account_id, tenant_id)
        self._confirm(
            GRANT_CONFIRMATION,
            f"Type {GRANT_CONFIRMATION} to grant "
            f"operation={operation} definition={definition} action={action} scope={scope} "
            f"to account={account_id} in tenant={tenant_id}: ",
        )
        self._apply(
            lambda: self._store.grant_permission(
                account_id, tenant_id, operation, definition, action, scope, actor=operator
            )
        )
        target = f"{operation}/{definition}/{action}"
        return GrantReceipt(account_id, tenant_id, scope, PERMISSION_GRANT_ACTION, target)

    def revoke_permission(self, request: PermissionGrantRequest) -> GrantReceipt:
        """Revoke one exact permission tuple after an explicit REVOKE prompt."""
        operator = _checked_operator_label(request.operator_label)
        account_id, tenant_id, operation, definition, action, scope = self._permission_fields(
            request
        )
        self._require_console()
        self._require_live_membership(account_id, tenant_id)
        self._confirm(
            REVOKE_CONFIRMATION,
            f"Type {REVOKE_CONFIRMATION} to revoke "
            f"operation={operation} definition={definition} action={action} scope={scope} "
            f"from account={account_id} in tenant={tenant_id}: ",
        )
        self._apply(
            lambda: self._store.revoke_permission(
                account_id, tenant_id, operation, definition, action, scope, actor=operator
            )
        )
        target = f"{operation}/{definition}/{action}"
        return GrantReceipt(account_id, tenant_id, scope, PERMISSION_REVOKE_ACTION, target)

    def _permission_fields(
        self, request: PermissionGrantRequest
    ) -> tuple[str, str, str, str, str, str]:
        return (
            _checked_text(request.account_id, "account_id"),
            _checked_text(request.tenant_id, "tenant_id"),
            _checked_text(request.operation, "operation"),
            _checked_text(request.definition, "definition"),
            _checked_text(request.action, "action"),
            _checked_text(request.scope, "scope"),
        )

    def _require_console(self) -> None:
        try:
            trusted = self._console.trusted
        except (AttributeError, OSError, ValueError) as error:
            raise GrantPrerequisiteError("operator console cannot be checked for trust.") from error
        if trusted is not True:
            raise GrantPrerequisiteError(
                "operator console is not an interactive terminal; refusing grant changes."
            )

    def _require_live_membership(self, account_id: str, tenant_id: str) -> None:
        try:
            self._store.verify()
            account = self._store.account(account_id)
            tenant = self._store.tenant(tenant_id)
            membership = self._store.membership(account_id, tenant_id)
        except AuthorityStoreError as error:
            raise GrantPrerequisiteError(str(error)) from error
        if account is None or tenant is None or membership is None:
            raise GrantRefused("no account, tenant and active membership match those IDs.")
        if account.status != "active" or tenant.status != "active":
            raise GrantRefused("grants require an active account and tenant.")
        if membership.status != "active":
            raise GrantRefused("grants require an active membership for that account and tenant.")

    def _confirm(self, expected: str, prompt: str) -> None:
        try:
            answer = self._console.prompt(prompt)
        except (EOFError, OSError) as error:
            raise GrantPrerequisiteError("operator console input ended.") from error
        if answer.strip() != expected:
            raise GrantRefused("confirmation phrase was not accepted.")

    @staticmethod
    def _apply(work: Callable[[], object]) -> None:
        try:
            work()
        except AuthorityStoreError as error:
            raise GrantRefused(str(error)) from error


__all__ = [
    "GRANT_CONFIRMATION",
    "PERMISSION_GRANT_ACTION",
    "PERMISSION_REVOKE_ACTION",
    "REVOKE_CONFIRMATION",
    "ROLE_GRANT_ACTION",
    "ROLE_REVOKE_ACTION",
    "GrantError",
    "GrantPrerequisiteError",
    "GrantReceipt",
    "GrantRefused",
    "HostGrantAdmin",
    "PermissionGrantRequest",
    "RoleGrantRequest",
]
