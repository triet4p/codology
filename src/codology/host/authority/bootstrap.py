"""Operator-only first-admin bootstrap and identity provisioning.

This module owns the one administrative path that creates the first account in
an empty host-local authority store and the later path that provisions more
accounts and memberships. It runs outside any agent channel: an operator opens
a trusted local console, asserts an audit label, confirms the exact operation
and types the passphrase twice without echo. No secret is accepted on a command
line, in an inherited environment variable, from a fixture or through OMP.

The first bootstrap is one transaction: the versioned schema, the first active
account, its tenant, the membership and the administrative audit row commit
together. A store that already holds any table is never adopted or repaired;
an unknown schema, a business database or a non-SQLite file is refused. There
is no default passphrase, no self-signup, no environment switch that skips the
console, and no bootstrap retry against a damaged store.

Provisioning creates identity and membership only. It grants no role, no
business permission and no session, so the first administrator does not gain
implicit business authority. The operator label is asserted by the person at
the console and recorded as such; it is not derived from the operating system,
OMP, a session or any runtime metadata. This boundary does not authenticate
that person cryptographically: the deployment owner must designate the operator
and protect the store directory with OS access control, and a compromised
process running as the same OS user is outside the guarantee.
"""

from __future__ import annotations

import json
import sqlite3
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, final

from codology.host.authority.login import (
    DEFAULT_PASSWORD_PROFILE,
    MAX_PASSWORD_LENGTH,
    CredentialPolicyError,
    LoginUnavailableError,
)
from codology.host.authority.records import now_iso, require_login, require_text
from codology.host.authority.schema import (
    DDL,
    SCHEMA_VERSION,
    AuthorityStoreError,
    SchemaMismatch,
    validate_schema,
)

MIN_PASSPHRASE_LENGTH = 12
MAX_PASSPHRASE_LENGTH = MAX_PASSWORD_LENGTH
MAX_OPERATOR_LABEL_LENGTH = 128

BOOTSTRAP_ACTION = "host.bootstrap"
PROVISION_ACTION = "identity.provision"
BOOTSTRAP_CONFIRMATION = "BOOTSTRAP"
PROVISION_CONFIRMATION = "PROVISION"

COMMON_PASSPHRASES = frozenset(
    {
        "123456789012",
        "administrator",
        "changeme",
        "changeme123",
        "codology",
        "letmein",
        "letmein123",
        "password",
        "password123",
        "password1234",
        "password12345",
        "password123456",
        "passw0rd",
        "qwertyuiop",
        "secret",
        "secret123",
        "welcome",
        "welcome123",
    }
)


class BootstrapError(Exception):
    """Base error for the operator bootstrap path.

    Messages are written for the operator console and never contain the
    passphrase, a stored hash or a runtime credential.
    """


class OperatorPrerequisiteError(BootstrapError):
    """The console does not satisfy the interactive operator prerequisite."""


class BootstrapRefused(BootstrapError):
    """The operator input was refused before any authority change."""


class StoreAlreadyBootstrapped(BootstrapError):
    """The target already holds authority state; bootstrap runs once only."""


class StoreNotUsable(BootstrapError):
    """The target is missing, unreadable, corrupt or not this authority schema."""


class NotBootstrapped(BootstrapError):
    """Provisioning requires a store that completed the first-admin bootstrap."""


class ProvisionRefused(BootstrapError):
    """The requested identity, membership or tenant cannot be provisioned."""


class OperatorConsole(Protocol):
    """The trusted local console the operator uses for administrative input.

    ``trusted`` states a deployment prerequisite, not a cryptographic fact:
    the host must be attached to an interactive terminal controlled by the
    designated operator. A child channel, pipe or agent-owned stream must
    report ``False`` so the operation is refused.
    """

    @property
    def trusted(self) -> bool: ...

    def prompt(self, prompt: str) -> str: ...

    def read_secret(self, prompt: str) -> str: ...


@dataclass(frozen=True, slots=True)
class PassphrasePolicy:
    """Bounded passphrase checks applied before any authority write."""

    min_length: int = MIN_PASSPHRASE_LENGTH
    max_length: int = MAX_PASSPHRASE_LENGTH
    common: frozenset[str] = COMMON_PASSPHRASES

    def __post_init__(self) -> None:
        if not MIN_PASSPHRASE_LENGTH <= self.min_length <= self.max_length <= MAX_PASSPHRASE_LENGTH:
            raise BootstrapRefused("passphrase length bounds are not usable.")
        if any(not entry for entry in self.common):
            raise BootstrapRefused("the common-passphrase blocklist is not usable.")

    def require(self, passphrase: object, *, hints: Sequence[str] = ()) -> None:
        """Refuse a passphrase outside policy without returning or logging it."""
        if not isinstance(passphrase, str) or not passphrase:
            raise BootstrapRefused("a non-empty passphrase is required.")
        normalized = unicodedata.normalize("NFC", passphrase)
        if len(normalized) < self.min_length:
            raise BootstrapRefused(
                f"passphrase must contain at least {self.min_length} characters."
            )
        if len(normalized) > self.max_length:
            raise BootstrapRefused(f"passphrase must contain at most {self.max_length} characters.")
        if any(ord(character) < 32 or ord(character) == 127 for character in normalized):
            raise BootstrapRefused("passphrase must not contain control characters.")
        try:
            normalized.encode("utf-8")
        except UnicodeEncodeError:
            raise BootstrapRefused("passphrase contains an unencodable character.") from None
        folded = normalized.casefold()
        if folded in self.common:
            raise BootstrapRefused("passphrase is a commonly used value.")
        for hint in hints:
            candidate = unicodedata.normalize("NFC", hint).casefold()
            if candidate and folded == candidate:
                raise BootstrapRefused("passphrase must not equal an identity value.")


DEFAULT_PASSPHRASE_POLICY = PassphrasePolicy()


@dataclass(frozen=True, slots=True)
class BootstrapRequest:
    """Identity and audit facts for the one-time first-administrator bootstrap.

    The passphrase is deliberately absent: it can only be entered at the
    trusted console and is never part of a request object, argument list or
    stored record.
    """

    account_id: str
    login_name: str
    tenant_id: str
    tenant_display_name: str
    operator_label: str


@dataclass(frozen=True, slots=True)
class ProvisionAccountRequest:
    """Identity and membership to add to an already bootstrapped store."""

    account_id: str
    login_name: str
    tenant_id: str
    operator_label: str
    tenant_display_name: str | None = None


@dataclass(frozen=True, slots=True)
class BootstrapReceipt:
    """Observable result of the one-time bootstrap; contains no secret."""

    account_id: str
    tenant_id: str
    membership_id: int
    membership_incarnation: int
    credential_epoch: int
    audit_id: int
    created_tenant: bool


@dataclass(frozen=True, slots=True)
class ProvisionReceipt:
    """Observable result of provisioning one identity; contains no secret."""

    account_id: str
    tenant_id: str
    membership_id: int
    membership_incarnation: int
    credential_epoch: int
    audit_id: int
    created_tenant: bool


def _table_names(connection: sqlite3.Connection) -> set[str]:
    return {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
    }


def _connect(path: Path, *, timeout: float = 5.0) -> sqlite3.Connection:
    try:
        connection = sqlite3.connect(str(path), timeout=timeout, isolation_level=None)
    except sqlite3.Error as error:
        raise StoreNotUsable("authority store cannot be opened.") from error
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(f"PRAGMA busy_timeout = {round(timeout * 1000)}")
        connection.execute("PRAGMA synchronous = FULL")
    except sqlite3.Error as error:
        connection.close()
        raise StoreNotUsable("authority store cannot be configured.") from error
    return connection


def _rollback(connection: sqlite3.Connection) -> None:
    try:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
    except sqlite3.Error:
        pass


def _record_audit(
    connection: sqlite3.Connection,
    actor: str,
    action: str,
    target_type: str,
    target_id: str,
    detail: str,
) -> int:
    cursor = connection.execute(
        "INSERT INTO admin_audit "
        "(occurred_at, actor, action, target_type, target_id, detail) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (now_iso(), actor, action, target_type, target_id, detail),
    )
    if cursor.lastrowid is None:
        raise StoreNotUsable("authority audit row could not be recorded.")
    return int(cursor.lastrowid)


def _claim_identity(connection: sqlite3.Connection, kind: str, identity_id: str) -> None:
    connection.execute(
        "INSERT INTO identity_id_ledger (kind, identity_id, first_seen_at) VALUES (?, ?, ?)",
        (kind, identity_id, now_iso()),
    )


def _insert_membership(
    connection: sqlite3.Connection, account_id: str, tenant_id: str
) -> tuple[int, int]:
    created = now_iso()
    cursor = connection.execute(
        "INSERT INTO membership "
        "(account_id, tenant_id, status, incarnation, created_at, updated_at) "
        "VALUES (?, ?, 'active', 1, ?, ?)",
        (account_id, tenant_id, created, created),
    )
    if cursor.lastrowid is None:
        raise StoreNotUsable("membership row could not be recorded.")
    return int(cursor.lastrowid), 1


def _insert_account(
    connection: sqlite3.Connection,
    account_id: str,
    login_name: str,
    credential_hash: str,
) -> None:
    created = now_iso()
    connection.execute(
        "INSERT INTO account "
        "(account_id, login_name, status, credential_epoch, credential_hash, "
        "created_at, updated_at) "
        "VALUES (?, ?, 'active', 1, ?, ?, ?)",
        (account_id, login_name, credential_hash, created, created),
    )


def _checked_text(value: object, name: str, *, limit: int = 256) -> str:
    try:
        return require_text(value, name, limit=limit)
    except AuthorityStoreError as error:
        raise BootstrapRefused(str(error)) from None


def _checked_login(value: object) -> str:
    if not isinstance(value, str):
        raise BootstrapRefused("login_name must be text.")
    try:
        return require_login(value)
    except AuthorityStoreError as error:
        raise BootstrapRefused(str(error)) from None


def _checked_operator_label(value: object) -> str:
    label = _checked_text(value, "operator_label", limit=MAX_OPERATOR_LABEL_LENGTH)
    if label.casefold() in {"omp", "agent", "session", "runtime"}:
        raise BootstrapRefused(
            "operator_label must name the person at the console, not a runtime role."
        )
    return label


def _require_empty_bootstrap_target(connection: sqlite3.Connection) -> None:
    if _table_names(connection):
        try:
            validate_schema(connection)
        except SchemaMismatch as error:
            raise StoreNotUsable(
                "refusing to bootstrap over a file that is not this authority schema."
            ) from error
        raise StoreAlreadyBootstrapped(
            "authority store already holds state; bootstrap is a one-time operation."
        )
    version = int(connection.execute("PRAGMA user_version").fetchone()[0])
    if version != 0:
        raise StoreNotUsable("an empty authority file carries an unknown schema version.")


def _require_store_absent_or_empty(path: Path) -> None:
    if not path.exists():
        return
    if not path.is_file():
        raise StoreNotUsable("authority store path is not a regular file.")
    connection = _connect(path)
    try:
        connection.execute("PRAGMA query_only = ON")
        _require_empty_bootstrap_target(connection)
    except sqlite3.DatabaseError as error:
        raise StoreNotUsable("authority store is not a readable SQLite database.") from error
    finally:
        connection.close()


def _require_bootstrapped(path: Path) -> None:
    if not path.exists() or not path.is_file():
        raise NotBootstrapped("authority store has not completed first-admin bootstrap.")
    connection = _connect(path)
    try:
        connection.execute("PRAGMA query_only = ON")
        tables = _table_names(connection)
        if not tables:
            raise NotBootstrapped("authority store has not completed first-admin bootstrap.")
        try:
            validate_schema(connection)
        except SchemaMismatch as error:
            raise StoreNotUsable("authority store schema is not usable.") from error
        row = connection.execute(
            "SELECT COUNT(*) FROM admin_audit WHERE action = ?", (BOOTSTRAP_ACTION,)
        ).fetchone()
        count = 0 if row is None else int(row[0])
        if count == 0:
            raise NotBootstrapped("authority store has no completed bootstrap record.")
        if count != 1:
            raise StoreNotUsable("authority store holds more than one bootstrap record.")
    except sqlite3.DatabaseError as error:
        raise StoreNotUsable("authority store is not a readable SQLite database.") from error
    finally:
        connection.close()


def _require_single_bootstrap(connection: sqlite3.Connection) -> None:
    row = connection.execute(
        "SELECT COUNT(*) FROM admin_audit WHERE action = ?", (BOOTSTRAP_ACTION,)
    ).fetchone()
    count = 0 if row is None else int(row[0])
    if count == 0:
        raise NotBootstrapped("authority store has no completed bootstrap record.")
    if count != 1:
        raise StoreNotUsable("authority store holds more than one bootstrap record.")


@final
class HostBootstrapper:
    """One-time first-administrator bootstrap and operator identity provisioning.

    The instance is bound to one authority file and one console. It is created
    by the operator CLI or another explicitly trusted deployment entry point;
    no OMP tool, agent callback or business request is wired here.
    """

    def __init__(
        self,
        store_path: str | Path,
        console: OperatorConsole,
        *,
        policy: PassphrasePolicy = DEFAULT_PASSPHRASE_POLICY,
    ) -> None:
        target = Path(store_path)
        rendered = str(target)
        if not rendered or rendered == ":memory:" or rendered.startswith("file:"):
            raise BootstrapError("host bootstrap requires a real file path.")
        if not target.parent.is_dir():
            raise BootstrapError("host bootstrap parent directory does not exist.")
        self._path = target
        self._console = console
        self._policy = policy

    @property
    def path(self) -> Path:
        """The authority file this bootstrapper administers."""
        return self._path

    def bootstrap(self, request: BootstrapRequest) -> BootstrapReceipt:
        """Create the schema, first account, tenant, membership and audit atomically."""
        operator = _checked_operator_label(request.operator_label)
        account_id = _checked_text(request.account_id, "account_id")
        login_name = _checked_login(request.login_name)
        tenant_id = _checked_text(request.tenant_id, "tenant_id")
        tenant_name = _checked_text(request.tenant_display_name, "tenant_display_name")
        self._require_console()
        _require_store_absent_or_empty(self._path)
        self._confirm(
            BOOTSTRAP_CONFIRMATION,
            f"Type {BOOTSTRAP_CONFIRMATION} to create the first account in {self._path}: ",
        )
        passphrase = self._read_passphrase(hints=(account_id, login_name, tenant_id, tenant_name))
        credential_hash = self._hash_passphrase(passphrase)
        return self._create_first_admin(
            account_id=account_id,
            login_name=login_name,
            tenant_id=tenant_id,
            tenant_display_name=tenant_name,
            operator=operator,
            credential_hash=credential_hash,
        )

    def provision(self, request: ProvisionAccountRequest) -> ProvisionReceipt:
        """Add one account and active membership to a bootstrapped store."""
        operator = _checked_operator_label(request.operator_label)
        account_id = _checked_text(request.account_id, "account_id")
        login_name = _checked_login(request.login_name)
        tenant_id = _checked_text(request.tenant_id, "tenant_id")
        tenant_name = (
            None
            if request.tenant_display_name is None
            else _checked_text(request.tenant_display_name, "tenant_display_name")
        )
        self._require_console()
        _require_bootstrapped(self._path)
        self._confirm(
            PROVISION_CONFIRMATION,
            f"Type {PROVISION_CONFIRMATION} to provision account {account_id} in {self._path}: ",
        )
        passphrase = self._read_passphrase(hints=(account_id, login_name, tenant_id))
        credential_hash = self._hash_passphrase(passphrase)
        return self._create_account(
            account_id=account_id,
            login_name=login_name,
            tenant_id=tenant_id,
            tenant_display_name=tenant_name,
            operator=operator,
            credential_hash=credential_hash,
        )

    def _require_console(self) -> None:
        try:
            trusted = self._console.trusted
        except (AttributeError, OSError, ValueError) as error:
            raise OperatorPrerequisiteError(
                "operator console cannot be checked for trust."
            ) from error
        if trusted is not True:
            raise OperatorPrerequisiteError(
                "operator console is not an interactive terminal; refusing to collect a secret."
            )

    def _confirm(self, expected: str, prompt: str) -> None:
        try:
            answer = self._console.prompt(prompt)
        except (EOFError, OSError) as error:
            raise OperatorPrerequisiteError("operator console input ended.") from error
        if answer.strip() != expected:
            raise BootstrapRefused("confirmation phrase was not accepted.")

    def _read_passphrase(self, *, hints: Sequence[str]) -> str:
        try:
            first = self._console.read_secret("Passphrase: ")
            second = self._console.read_secret("Repeat passphrase: ")
        except (EOFError, OSError) as error:
            raise OperatorPrerequisiteError("operator console input ended.") from error
        if first != second:
            raise BootstrapRefused("passphrases did not match.")
        self._policy.require(first, hints=hints)
        return first

    @staticmethod
    def _hash_passphrase(passphrase: str) -> str:
        try:
            return DEFAULT_PASSWORD_PROFILE.hash_password(passphrase)
        except CredentialPolicyError as error:
            raise BootstrapRefused(
                "passphrase is not acceptable to the credential verifier."
            ) from error
        except LoginUnavailableError as error:
            raise BootstrapError(
                "passphrase hashing is unavailable; nothing was created."
            ) from error

    def _create_first_admin(
        self,
        *,
        account_id: str,
        login_name: str,
        tenant_id: str,
        tenant_display_name: str,
        operator: str,
        credential_hash: str,
    ) -> BootstrapReceipt:
        connection = _connect(self._path)
        try:
            connection.execute("BEGIN IMMEDIATE")
            _require_empty_bootstrap_target(connection)
            for statement in DDL:
                connection.execute(statement)
            connection.execute(
                "INSERT INTO schema_meta (id, version) VALUES (1, ?)", (SCHEMA_VERSION,)
            )
            connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            _claim_identity(connection, "account", account_id)
            _claim_identity(connection, "tenant", tenant_id)
            created = now_iso()
            connection.execute(
                "INSERT INTO tenant (tenant_id, display_name, status, created_at, updated_at) "
                "VALUES (?, ?, 'active', ?, ?)",
                (tenant_id, tenant_display_name, created, created),
            )
            _insert_account(connection, account_id, login_name, credential_hash)
            membership_id, incarnation = _insert_membership(connection, account_id, tenant_id)
            audit_id = _record_audit(
                connection,
                operator,
                BOOTSTRAP_ACTION,
                "authority_store",
                str(self._path),
                json.dumps(
                    {
                        "account_id": account_id,
                        "tenant_id": tenant_id,
                        "membership_id": membership_id,
                        "incarnation": incarnation,
                    },
                    sort_keys=True,
                ),
            )
            connection.execute("COMMIT")
            return BootstrapReceipt(
                account_id=account_id,
                tenant_id=tenant_id,
                membership_id=membership_id,
                membership_incarnation=incarnation,
                credential_epoch=1,
                audit_id=audit_id,
                created_tenant=True,
            )
        except BootstrapError:
            _rollback(connection)
            raise
        except sqlite3.Error as error:
            _rollback(connection)
            raise StoreNotUsable(
                "bootstrap changed no state; the authority store rejected the operation."
            ) from error
        except BaseException:
            _rollback(connection)
            raise
        finally:
            connection.close()

    def _create_account(
        self,
        *,
        account_id: str,
        login_name: str,
        tenant_id: str,
        tenant_display_name: str | None,
        operator: str,
        credential_hash: str,
    ) -> ProvisionReceipt:
        if not self._path.exists():
            raise NotBootstrapped("authority store has not completed first-admin bootstrap.")
        connection = _connect(self._path)
        try:
            connection.execute("BEGIN IMMEDIATE")
            if not _table_names(connection):
                raise NotBootstrapped("authority store has not completed first-admin bootstrap.")
            try:
                validate_schema(connection)
            except SchemaMismatch as error:
                raise StoreNotUsable("authority store schema is not usable.") from error
            _require_single_bootstrap(connection)
            duplicate = connection.execute(
                "SELECT account_id FROM account WHERE account_id = ? OR login_name = ? LIMIT 1",
                (account_id, login_name),
            ).fetchone()
            if duplicate is not None:
                raise ProvisionRefused("account ID or login name already exists.")
            tenant = connection.execute(
                "SELECT display_name, status FROM tenant WHERE tenant_id = ?", (tenant_id,)
            ).fetchone()
            created_tenant = False
            if tenant is None:
                if tenant_display_name is None:
                    raise ProvisionRefused(
                        "tenant does not exist; provide a display name to create it."
                    )
                _claim_identity(connection, "tenant", tenant_id)
                created = now_iso()
                connection.execute(
                    "INSERT INTO tenant "
                    "(tenant_id, display_name, status, created_at, updated_at) "
                    "VALUES (?, ?, 'active', ?, ?)",
                    (tenant_id, tenant_display_name, created, created),
                )
                created_tenant = True
            else:
                if str(tenant["status"]) != "active":
                    raise ProvisionRefused("tenant is not active.")
                if (
                    tenant_display_name is not None
                    and str(tenant["display_name"]) != tenant_display_name
                ):
                    raise ProvisionRefused("tenant already exists with another display name.")
            _claim_identity(connection, "account", account_id)
            _insert_account(connection, account_id, login_name, credential_hash)
            membership_id, incarnation = _insert_membership(connection, account_id, tenant_id)
            audit_id = _record_audit(
                connection,
                operator,
                PROVISION_ACTION,
                "account",
                account_id,
                json.dumps(
                    {
                        "account_id": account_id,
                        "tenant_id": tenant_id,
                        "membership_id": membership_id,
                        "incarnation": incarnation,
                        "created_tenant": created_tenant,
                    },
                    sort_keys=True,
                ),
            )
            connection.execute("COMMIT")
            return ProvisionReceipt(
                account_id=account_id,
                tenant_id=tenant_id,
                membership_id=membership_id,
                membership_incarnation=incarnation,
                credential_epoch=1,
                audit_id=audit_id,
                created_tenant=created_tenant,
            )
        except BootstrapError:
            _rollback(connection)
            raise
        except sqlite3.IntegrityError as error:
            _rollback(connection)
            raise ProvisionRefused(
                "identity or membership already exists; nothing was changed."
            ) from error
        except sqlite3.Error as error:
            _rollback(connection)
            raise StoreNotUsable(
                "provisioning changed no state; the authority store rejected the operation."
            ) from error
        except BaseException:
            _rollback(connection)
            raise
        finally:
            connection.close()


__all__ = [
    "BOOTSTRAP_ACTION",
    "BOOTSTRAP_CONFIRMATION",
    "COMMON_PASSPHRASES",
    "DEFAULT_PASSPHRASE_POLICY",
    "MAX_OPERATOR_LABEL_LENGTH",
    "MAX_PASSPHRASE_LENGTH",
    "MIN_PASSPHRASE_LENGTH",
    "PROVISION_ACTION",
    "PROVISION_CONFIRMATION",
    "BootstrapError",
    "BootstrapReceipt",
    "BootstrapRefused",
    "BootstrapRequest",
    "HostBootstrapper",
    "NotBootstrapped",
    "OperatorConsole",
    "OperatorPrerequisiteError",
    "PassphrasePolicy",
    "ProvisionAccountRequest",
    "ProvisionReceipt",
    "ProvisionRefused",
    "StoreAlreadyBootstrapped",
    "StoreNotUsable",
]
