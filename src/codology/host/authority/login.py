"""Console-independent host login backed by the host-local authority store.

The login boundary accepts a login name and a password from a trusted console
owned by the host, never from an agent channel. It verifies an Argon2id hash
written by this host, refuses uniformly when anything is missing, disabled,
mismatched, corrupt or unavailable, and returns only the internal account ID
and credential epoch. It creates no session, selects no tenant and grants no
business permission.

Only hashes whose encoded algorithm, version and parameters fall inside the
configured bounds are ever handed to the library, and every successful verify
upgrades an outdated hash with a conditional update pinned to the verified
credential epoch. Repeated failures are counted in a dedicated durable SQLite
file so a launcher restart does not clear the guess limit.
"""

from __future__ import annotations

import hashlib
import math
import re
import secrets
import sqlite3
import time
import unicodedata
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol, final

from argon2 import Parameters, PasswordHasher, Type, extract_parameters
from argon2.exceptions import Argon2Error, VerificationError, VerifyMismatchError
from argon2.profiles import RFC_9106_LOW_MEMORY

from codology.host.authority.store import Account, AuthorityStore, CredentialConflict
from codology.host.authority.schema import AuthorityStoreError

ARGON2_VERSION = 19

MIN_TIME_COST = 2
MAX_TIME_COST = 10
MIN_MEMORY_COST = 19_456
MAX_MEMORY_COST = 262_144
MIN_PARALLELISM = 1
MAX_PARALLELISM = 8
MIN_HASH_LENGTH = 32
MAX_HASH_LENGTH = 64
MIN_SALT_LENGTH = 16
MAX_SALT_LENGTH = 64

MAX_LOGIN_LENGTH = 256
MAX_PASSWORD_LENGTH = 1024
MAX_STORED_HASH_LENGTH = 512

_LOGIN_ACTOR = "host-login"
_REFUSAL_MESSAGE = "login was not accepted"

_CREDENTIAL_PATTERN = re.compile(
    r"\A\$argon2id\$v=(?P<version>[0-9]{1,2})\$"
    r"m=(?P<memory>[0-9]{1,7}),t=(?P<time>[0-9]{1,3}),p=(?P<parallelism>[0-9]{1,2})\$"
    r"[A-Za-z0-9+/]+\$[A-Za-z0-9+/]+\Z"
)


class LoginError(Exception):
    """Base class for host login failures."""


class LoginConfigurationError(LoginError):
    """A profile, store path or limit is unusable for this host."""


class CredentialPolicyError(LoginError):
    """Credential material or input falls outside the configured policy."""


class LoginUnavailableError(LoginError):
    """A pinned store or the hash library could not evaluate the request."""


class LoginGuardError(LoginError):
    """The durable attempt guard is missing, corrupt or unreachable."""


LoginFailure = Literal["credentials", "throttled", "unavailable"]


class LoginRefused(LoginError):
    """The uniform refusal returned by :meth:`HostLogin.login`.

    The message never names the account, the credential or the cause. The
    reason code exists for the host's own protected audit channel only.
    """

    reason: LoginFailure
    retry_after_seconds: float

    def __init__(self, reason: LoginFailure, *, retry_after_seconds: float = 0.0) -> None:
        super().__init__(_REFUSAL_MESSAGE)
        self.reason = reason
        self.retry_after_seconds = max(0.0, float(retry_after_seconds))


def _bounded_int(value: object, name: str, minimum: int, maximum: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise LoginConfigurationError(f"{name} must be an integer.")
    if not minimum <= value <= maximum:
        raise LoginConfigurationError(f"{name} must be between {minimum} and {maximum}.")
    return value


def _positive_number(value: object, name: str) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise LoginConfigurationError(f"{name} must be a number.")
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise LoginConfigurationError(f"{name} must be a finite positive number.")
    return number


def _normalized_login(value: object) -> str:
    if not isinstance(value, str):
        raise CredentialPolicyError("login name must be text.")
    if not value or len(value) > MAX_LOGIN_LENGTH:
        raise CredentialPolicyError("login name is empty or too long.")
    normalized = unicodedata.normalize("NFC", value)
    if normalized != normalized.strip() or not normalized or len(normalized) > MAX_LOGIN_LENGTH:
        raise CredentialPolicyError("login name is not a trimmed non-empty string.")
    if any(ord(character) < 32 for character in normalized):
        raise CredentialPolicyError("login name contains a control character.")
    return normalized


def _normalized_password(value: object) -> str:
    if not isinstance(value, str):
        raise CredentialPolicyError("password must be text.")
    if not value or len(value) > MAX_PASSWORD_LENGTH:
        raise CredentialPolicyError("password is empty or too long.")
    normalized = unicodedata.normalize("NFC", value)
    try:
        normalized.encode("utf-8")
    except UnicodeEncodeError:
        raise CredentialPolicyError("password contains an unencodable character.") from None
    return normalized


@dataclass(frozen=True, slots=True)
class PasswordProfile:
    """The bounded Argon2id parameters this host is willing to hash or verify."""

    time_cost: int
    memory_cost: int
    parallelism: int
    hash_len: int = 32
    salt_len: int = 16

    def __post_init__(self) -> None:
        _bounded_int(self.time_cost, "time_cost", MIN_TIME_COST, MAX_TIME_COST)
        _bounded_int(self.memory_cost, "memory_cost", MIN_MEMORY_COST, MAX_MEMORY_COST)
        _bounded_int(self.parallelism, "parallelism", MIN_PARALLELISM, MAX_PARALLELISM)
        _bounded_int(self.hash_len, "hash_len", MIN_HASH_LENGTH, MAX_HASH_LENGTH)
        _bounded_int(self.salt_len, "salt_len", MIN_SALT_LENGTH, MAX_SALT_LENGTH)
        self._hasher()

    def _hasher(self) -> PasswordHasher:
        try:
            return PasswordHasher(
                time_cost=self.time_cost,
                memory_cost=self.memory_cost,
                parallelism=self.parallelism,
                hash_len=self.hash_len,
                salt_len=self.salt_len,
                type=Type.ID,
            )
        except (TypeError, ValueError, Argon2Error) as error:
            raise LoginConfigurationError(f"password profile is unusable: {error}") from None

    def _parameters(self, encoded: object) -> Parameters:
        if not isinstance(encoded, str):
            raise CredentialPolicyError("stored credential is not text.")
        if not encoded or len(encoded) > MAX_STORED_HASH_LENGTH:
            raise CredentialPolicyError("stored credential is empty or too long.")
        match = _CREDENTIAL_PATTERN.match(encoded)
        if match is None or int(match.group("version")) != ARGON2_VERSION:
            raise CredentialPolicyError("stored credential is not a supported Argon2id hash.")
        try:
            parameters = extract_parameters(encoded)
        except (Argon2Error, ValueError):
            raise CredentialPolicyError("stored credential cannot be parsed.") from None
        if parameters.type is not Type.ID or parameters.version != ARGON2_VERSION:
            raise CredentialPolicyError("stored credential uses another algorithm or version.")
        if not MIN_TIME_COST <= parameters.time_cost <= MAX_TIME_COST:
            raise CredentialPolicyError("stored credential time cost is out of bounds.")
        if not MIN_MEMORY_COST <= parameters.memory_cost <= MAX_MEMORY_COST:
            raise CredentialPolicyError("stored credential memory cost is out of bounds.")
        if not MIN_PARALLELISM <= parameters.parallelism <= MAX_PARALLELISM:
            raise CredentialPolicyError("stored credential parallelism is out of bounds.")
        if not MIN_HASH_LENGTH <= parameters.hash_len <= MAX_HASH_LENGTH:
            raise CredentialPolicyError("stored credential hash length is out of bounds.")
        if not MIN_SALT_LENGTH <= parameters.salt_len <= MAX_SALT_LENGTH:
            raise CredentialPolicyError("stored credential salt length is out of bounds.")
        return parameters

    def hash_password(self, password: object) -> str:
        """Hash one password with a library-generated salt and this profile."""
        secret = _normalized_password(password)
        try:
            return self._hasher().hash(secret)
        except Argon2Error as error:
            raise LoginUnavailableError(f"password hashing failed: {error}") from None

    def verify_password(self, encoded: object, password: object) -> bool:
        """Verify one password against a stored hash inside the accepted bounds."""
        self._parameters(encoded)
        secret = _normalized_password(password)
        assert isinstance(encoded, str)
        try:
            return self._hasher().verify(encoded, secret)
        except VerifyMismatchError:
            return False
        except VerificationError:
            raise CredentialPolicyError("stored credential cannot be verified.") from None
        except Argon2Error as error:
            raise LoginUnavailableError(f"password verification failed: {error}") from None

    def credential_is_current(self, encoded: object) -> bool:
        """Whether a valid stored hash already uses exactly this profile."""
        self._parameters(encoded)
        assert isinstance(encoded, str)
        try:
            return not self._hasher().check_needs_rehash(encoded)
        except Argon2Error:
            raise CredentialPolicyError("stored credential cannot be re-checked.") from None


if RFC_9106_LOW_MEMORY.type is not Type.ID or RFC_9106_LOW_MEMORY.version != ARGON2_VERSION:
    raise RuntimeError("the pinned RFC 9106 low-memory profile is not Argon2id v19.")

DEFAULT_PASSWORD_PROFILE = PasswordProfile(
    time_cost=RFC_9106_LOW_MEMORY.time_cost,
    memory_cost=RFC_9106_LOW_MEMORY.memory_cost,
    parallelism=RFC_9106_LOW_MEMORY.parallelism,
    hash_len=RFC_9106_LOW_MEMORY.hash_len,
    salt_len=RFC_9106_LOW_MEMORY.salt_len,
)


def hash_credential(password: object) -> str:
    """Hash a password for storage with the default profile."""
    return DEFAULT_PASSWORD_PROFILE.hash_password(password)


@dataclass(frozen=True, slots=True)
class ThrottleProfile:
    """Per-account and whole-host guess limits, persisted across restarts."""

    account_failures: int = 5
    account_window_seconds: float = 300.0
    account_lockout_seconds: float = 300.0
    host_failures: int = 100
    host_window_seconds: float = 900.0
    host_lockout_seconds: float = 300.0

    def __post_init__(self) -> None:
        _bounded_int(self.account_failures, "account_failures", 1, 10_000)
        _bounded_int(self.host_failures, "host_failures", 1, 100_000)
        _positive_number(self.account_window_seconds, "account_window_seconds")
        _positive_number(self.account_lockout_seconds, "account_lockout_seconds")
        _positive_number(self.host_window_seconds, "host_window_seconds")
        _positive_number(self.host_lockout_seconds, "host_lockout_seconds")


DEFAULT_THROTTLE_PROFILE = ThrottleProfile()

_GUARD_SCHEMA_VERSION = 1
_GUARD_TABLES: Mapping[str, tuple[str, ...]] = {
    "guard_meta": ("id", "version"),
    "login_attempt": ("attempt_key", "failure_count", "window_started_at", "blocked_until"),
    "host_attempt": ("id", "failure_count", "window_started_at", "blocked_until"),
}
_GUARD_DDL: tuple[str, ...] = (
    """CREATE TABLE guard_meta (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        version INTEGER NOT NULL
    )""",
    """CREATE TABLE login_attempt (
        attempt_key TEXT PRIMARY KEY CHECK (length(attempt_key) > 0),
        failure_count INTEGER NOT NULL CHECK (failure_count >= 1),
        window_started_at REAL NOT NULL,
        blocked_until REAL NOT NULL
    )""",
    """CREATE TABLE host_attempt (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        failure_count INTEGER NOT NULL CHECK (failure_count >= 1),
        window_started_at REAL NOT NULL,
        blocked_until REAL NOT NULL
    )""",
)
_MAX_TRACKED_ATTEMPTS = 20_000


def _require_file_path(value: object, label: str) -> Path:
    if not isinstance(value, (str, Path)):
        raise LoginConfigurationError(f"{label} must be a file path.")
    target = Path(value)
    rendered = str(target)
    if not rendered or rendered == ":memory:" or rendered.startswith("file:"):
        raise LoginConfigurationError(f"{label} requires a real file path.")
    if not target.parent.is_dir():
        raise LoginConfigurationError(f"{label} parent directory does not exist.")
    return target


def _require_attempt_key(value: object) -> str:
    if not isinstance(value, str) or not value or len(value) > 128:
        raise LoginGuardError("login guard attempt key is unusable.")
    if any(ord(character) < 32 for character in value):
        raise LoginGuardError("login guard attempt key contains a control character.")
    return value


@final
class LoginThrottle:
    """Durable per-account and whole-host failure counters.

    The counters live in their own SQLite file so an authority-store schema
    change does not mix operational login state with stored authority facts.
    Each call opens a short connection and holds ``BEGIN IMMEDIATE`` while the
    schema is checked and the counter is read or changed, so concurrent
    launchers see the same limits.
    """

    def __init__(
        self,
        path: str | Path,
        *,
        profile: ThrottleProfile = DEFAULT_THROTTLE_PROFILE,
        clock: Callable[[], float] = time.time,
        timeout: float = 5.0,
    ) -> None:
        self._path = _require_file_path(path, "login guard")
        self._profile = profile
        self._clock = clock
        self._timeout = _positive_number(timeout, "timeout")

    @property
    def path(self) -> Path:
        """The dedicated guard file this throttle reads and writes."""
        return self._path

    def retry_after(self, attempt_key: str) -> float:
        """Seconds the caller must wait, or ``0.0`` when an attempt may run."""
        key = _require_attempt_key(attempt_key)
        now = self._now()
        with self._connection() as connection:
            return self._remaining(connection, key, now)

    def record_failure(self, attempt_key: str) -> None:
        """Count one failed attempt against the account key and the host."""
        key = _require_attempt_key(attempt_key)
        now = self._now()
        with self._connection() as connection:
            self._bump_account(connection, key, now)
            self._bump_host(connection, now)
            self._prune(connection, now)

    def record_success(self, attempt_key: str) -> None:
        """Clear the per-account counter after an accepted credential."""
        key = _require_attempt_key(attempt_key)
        with self._connection() as connection:
            connection.execute("DELETE FROM login_attempt WHERE attempt_key = ?", (key,))

    def _now(self) -> float:
        now = float(self._clock())
        if not math.isfinite(now):
            raise LoginGuardError("login guard clock returned a non-finite value.")
        return now

    def _open(self) -> sqlite3.Connection:
        try:
            connection = sqlite3.connect(
                str(self._path), timeout=self._timeout, isolation_level=None
            )
        except sqlite3.Error:
            raise LoginGuardError("login guard store cannot be opened.") from None
        connection.row_factory = sqlite3.Row
        try:
            connection.execute(f"PRAGMA busy_timeout = {round(self._timeout * 1000)}")
            connection.execute("PRAGMA synchronous = FULL")
            connection.execute("PRAGMA foreign_keys = ON")
        except sqlite3.Error:
            connection.close()
            raise LoginGuardError("login guard store cannot be configured.") from None
        return connection

    @contextmanager
    def _connection(self) -> Generator[sqlite3.Connection]:
        connection = self._open()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self._ensure_schema(connection)
            yield connection
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    @staticmethod
    def _ensure_schema(connection: sqlite3.Connection) -> None:
        version = int(connection.execute("PRAGMA user_version").fetchone()[0])
        tables = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        if not tables:
            for statement in _GUARD_DDL:
                connection.execute(statement)
            connection.execute(
                "INSERT INTO guard_meta (id, version) VALUES (1, ?)", (_GUARD_SCHEMA_VERSION,)
            )
            connection.execute(f"PRAGMA user_version = {_GUARD_SCHEMA_VERSION}")
            return
        if version != _GUARD_SCHEMA_VERSION:
            raise LoginGuardError("login guard store has an unknown schema version.")
        if tables != set(_GUARD_TABLES):
            raise LoginGuardError("login guard store does not hold the expected tables.")
        for table, expected in _GUARD_TABLES.items():
            columns = tuple(
                str(row["name"]) for row in connection.execute(f"PRAGMA table_info({table})")
            )
            if columns != expected:
                raise LoginGuardError("login guard store does not hold the expected columns.")
        row = connection.execute("SELECT version FROM guard_meta WHERE id = 1").fetchone()
        if row is None or int(row[0]) != _GUARD_SCHEMA_VERSION:
            raise LoginGuardError("login guard store metadata is inconsistent.")

    @staticmethod
    def _remaining(connection: sqlite3.Connection, key: str, now: float) -> float:
        account = connection.execute(
            "SELECT blocked_until FROM login_attempt WHERE attempt_key = ?", (key,)
        ).fetchone()
        host = connection.execute("SELECT blocked_until FROM host_attempt WHERE id = 1").fetchone()
        blocked_until = max(
            0.0 if account is None else float(account[0]),
            0.0 if host is None else float(host[0]),
        )
        return max(0.0, blocked_until - now)

    def _bump_account(self, connection: sqlite3.Connection, key: str, now: float) -> None:
        row = connection.execute(
            "SELECT failure_count, window_started_at, blocked_until FROM login_attempt "
            "WHERE attempt_key = ?",
            (key,),
        ).fetchone()
        count = 0 if row is None else int(row[0])
        window = now if row is None else float(row[1])
        blocked = 0.0 if row is None else float(row[2])
        if now - window >= self._profile.account_window_seconds:
            count, window = 0, now
        count += 1
        if count >= self._profile.account_failures:
            blocked = now + self._profile.account_lockout_seconds
        connection.execute(
            "INSERT INTO login_attempt "
            "(attempt_key, failure_count, window_started_at, blocked_until) "
            "VALUES (?, ?, ?, ?) "
            "ON CONFLICT(attempt_key) DO UPDATE SET "
            "failure_count = excluded.failure_count, "
            "window_started_at = excluded.window_started_at, "
            "blocked_until = excluded.blocked_until",
            (key, count, window, blocked),
        )

    def _bump_host(self, connection: sqlite3.Connection, now: float) -> None:
        row = connection.execute(
            "SELECT failure_count, window_started_at, blocked_until FROM host_attempt WHERE id = 1"
        ).fetchone()
        count = 0 if row is None else int(row[0])
        window = now if row is None else float(row[1])
        blocked = 0.0 if row is None else float(row[2])
        if now - window >= self._profile.host_window_seconds:
            count, window = 0, now
        count += 1
        if count >= self._profile.host_failures:
            blocked = now + self._profile.host_lockout_seconds
        connection.execute(
            "INSERT INTO host_attempt (id, failure_count, window_started_at, blocked_until) "
            "VALUES (1, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET "
            "failure_count = excluded.failure_count, "
            "window_started_at = excluded.window_started_at, "
            "blocked_until = excluded.blocked_until",
            (count, window, blocked),
        )

    @staticmethod
    def _prune(connection: sqlite3.Connection, now: float) -> None:
        total = int(connection.execute("SELECT COUNT(*) FROM login_attempt").fetchone()[0])
        excess = total - _MAX_TRACKED_ATTEMPTS
        if excess <= 0:
            return
        connection.execute(
            "DELETE FROM login_attempt WHERE attempt_key IN "
            "(SELECT attempt_key FROM login_attempt WHERE blocked_until <= ? "
            "ORDER BY window_started_at ASC LIMIT ?)",
            (now, excess),
        )


@dataclass(frozen=True, slots=True)
class LoginIdentity:
    """The internal account identity a verified credential maps to."""

    account_id: str
    credential_epoch: int


class RestoreGuard(Protocol):
    """Host-supplied check that the authority store is not a stale copy.

    A launcher passes its operator recovery anchor here. The guard raises an
    ``AuthorityStoreError`` when the store is older than the operator record or
    the record cannot be read; login then refuses without evaluating any
    credential. The guard is not an authentication factor and does not replace
    the operator restore verification.
    """

    def assert_restore_clean(self, authority: AuthorityStore) -> None: ...


def _attempt_key(account: Account | None, login_text: str) -> str:
    if account is not None:
        return f"account:{account.account_id}"
    digest = hashlib.sha256(login_text.encode("utf-8")).hexdigest()
    return f"login:{digest}"


@final
class HostLogin:
    """Verify host-managed credentials and map them to an internal account ID."""

    def __init__(
        self,
        authority: AuthorityStore,
        guard_path: str | Path,
        *,
        profile: PasswordProfile = DEFAULT_PASSWORD_PROFILE,
        throttle: ThrottleProfile = DEFAULT_THROTTLE_PROFILE,
        clock: Callable[[], float] = time.time,
        restore_guard: RestoreGuard | None = None,
    ) -> None:
        self._authority = authority
        self._profile = profile
        self._guard = LoginThrottle(guard_path, profile=throttle, clock=clock)
        self._restore_guard = restore_guard
        if self._guard.path.resolve() == authority.path.resolve():
            raise LoginConfigurationError("login guard and authority store must be separate files.")
        self._decoy_hash = profile.hash_password(secrets.token_urlsafe(32))

    def login(self, login_name: object, password: object) -> LoginIdentity:
        """Return the internal identity for a valid active credential, or refuse.

        Every failure surfaces as the same :class:`LoginRefused` message. The
        reason code is for the host's protected audit channel; it is not a
        statement about which account or which check failed.
        """
        try:
            return self._authenticate(login_name, password)
        except CredentialPolicyError:
            raise LoginRefused("credentials") from None
        except LoginUnavailableError:
            raise LoginRefused("unavailable") from None
        except (AuthorityStoreError, sqlite3.Error):
            raise LoginRefused("unavailable") from None

    def _authenticate(self, login_name: object, password: object) -> LoginIdentity:
        if self._restore_guard is not None:
            try:
                self._restore_guard.assert_restore_clean(self._authority)
            except AuthorityStoreError:
                raise
            except Exception as error:  # any guard failure must fail closed
                raise LoginUnavailableError(
                    "the restore guard could not verify the authority store."
                ) from error
        try:
            login_text = _normalized_login(login_name)
            secret = _normalized_password(password)
        except CredentialPolicyError:
            raise LoginRefused("credentials") from None

        account = self._read_account(login_text)
        attempt_key = _attempt_key(account, login_text)
        self._require_not_throttled(attempt_key)

        stored_hash = None if account is None else account.credential_hash
        matched = self._password_matches(stored_hash, secret)
        if account is None or not matched or account.status != "active":
            self._record_failure(attempt_key)
            raise LoginRefused("credentials") from None

        epoch = account.credential_epoch
        self._require_current(account.account_id, epoch, attempt_key)
        assert stored_hash is not None
        if not self._profile.credential_is_current(stored_hash):
            self._upgrade(account.account_id, secret, epoch, attempt_key)
        self._require_current(account.account_id, epoch, attempt_key)
        self._record_success(attempt_key)
        return LoginIdentity(account_id=account.account_id, credential_epoch=epoch)

    def _read_account(self, login_text: str) -> Account | None:
        try:
            return self._authority.account_by_login(login_text)
        except (AuthorityStoreError, sqlite3.Error):
            raise LoginUnavailableError("authority store could not be read.") from None

    def _read_account_by_id(self, account_id: str) -> Account | None:
        try:
            return self._authority.account(account_id)
        except (AuthorityStoreError, sqlite3.Error):
            raise LoginUnavailableError("authority store could not be read.") from None

    def _require_not_throttled(self, attempt_key: str) -> None:
        try:
            retry_after = self._guard.retry_after(attempt_key)
        except (LoginGuardError, sqlite3.Error):
            raise LoginUnavailableError("login guard could not be read.") from None
        if retry_after > 0:
            raise LoginRefused("throttled", retry_after_seconds=retry_after)

    def _password_matches(self, stored_hash: object, secret: str) -> bool:
        if stored_hash is None:
            self._run_decoy(secret)
            return False
        try:
            return self._profile.verify_password(stored_hash, secret)
        except CredentialPolicyError:
            self._run_decoy(secret)
            return False

    def _run_decoy(self, secret: str) -> None:
        try:
            self._profile.verify_password(self._decoy_hash, secret)
        except CredentialPolicyError:
            raise LoginUnavailableError("decoy credential could not be evaluated.") from None

    def _require_current(self, account_id: str, epoch: int, attempt_key: str) -> None:
        current = self._read_account_by_id(account_id)
        if current is None or current.status != "active" or current.credential_epoch != epoch:
            self._record_failure(attempt_key)
            raise LoginRefused("credentials") from None

    def _upgrade(self, account_id: str, secret: str, epoch: int, attempt_key: str) -> None:
        new_hash = self._profile.hash_password(secret)
        try:
            self._authority.rehash_credential(
                account_id, new_hash, expected_epoch=epoch, actor=_LOGIN_ACTOR
            )
        except CredentialConflict:
            self._record_failure(attempt_key)
            raise LoginRefused("credentials") from None
        except (AuthorityStoreError, sqlite3.Error):
            raise LoginUnavailableError("credential upgrade could not be stored.") from None

    def _record_failure(self, attempt_key: str) -> None:
        try:
            self._guard.record_failure(attempt_key)
        except (LoginGuardError, sqlite3.Error):
            raise LoginUnavailableError("login guard could not record a failure.") from None

    def _record_success(self, attempt_key: str) -> None:
        try:
            self._guard.record_success(attempt_key)
        except (LoginGuardError, sqlite3.Error):
            raise LoginUnavailableError("login guard could not record a success.") from None


__all__ = [
    "CredentialPolicyError",
    "DEFAULT_PASSWORD_PROFILE",
    "DEFAULT_THROTTLE_PROFILE",
    "HostLogin",
    "LoginConfigurationError",
    "LoginError",
    "LoginGuardError",
    "LoginIdentity",
    "LoginRefused",
    "LoginUnavailableError",
    "PasswordProfile",
    "RestoreGuard",
    "ThrottleProfile",
    "hash_credential",
]
