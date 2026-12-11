"""Durable operator record that makes an authority-store rollback visible.

The recovery anchor is a second host-local SQLite file kept beside the
authority store but outside any authority-store backup. It records the
credential epoch the operator has revoked or replaced for each account, plus
the operator's recovery events and restore checks. A restored authority file
that is older than this record is detected and the affected credentials are
re-revoked before a launcher may accept logins.

The anchor stores account IDs, epochs, status flags and operator labels only;
it never stores a passphrase, a password hash or any other credential material.
It does not authenticate the operator: the deployment owner designates the
operator and protects both files with OS access control, and a process running
as the same OS user is outside the guarantee.
"""

from __future__ import annotations

import json
import math
import sqlite3
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import final

from codology.host.authority.records import now_iso, require_epoch, require_text
from codology.host.authority.recovery_records import (
    CheckOutcome,
    CredentialFloor,
    RecoveryEvent,
    RecoveryNotArmed,
    RecoveryStateConflict,
    RecoveryStateError,
    RecoveryStateMismatch,
    RecoveryStateUnavailable,
    RestoreCheck,
    RestoreDetected,
    RestoreIssue,
    RestoreReport,
    active_flag,
    credential_floor_from_row,
    recovery_event_from_row,
)
from codology.host.authority.schema import AuthorityStoreError
from codology.host.authority.store import AuthorityStore

ANCHOR_SCHEMA_VERSION = 1
MAX_DETAIL_LENGTH = 512
MAX_REASON_LENGTH = 64

_ANCHOR_TABLES: Mapping[str, tuple[str, ...]] = {
    "anchor_meta": ("id", "version", "authority_admin", "created_at"),
    "credential_floor": (
        "account_id",
        "floor_epoch",
        "expected_active",
        "generation",
        "updated_at",
    ),
    "recovery_event": (
        "event_id",
        "occurred_at",
        "actor",
        "action",
        "account_id",
        "prior_epoch",
        "planned_epoch",
        "expected_active",
        "observed_epoch",
        "state",
        "detail",
    ),
    "restore_check": ("check_id", "occurred_at", "actor", "outcome", "detail"),
}

_ANCHOR_DDL: tuple[str, ...] = (
    """CREATE TABLE anchor_meta (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        version INTEGER NOT NULL,
        authority_admin TEXT NOT NULL CHECK (length(authority_admin) > 0),
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE credential_floor (
        account_id TEXT PRIMARY KEY CHECK (length(account_id) > 0),
        floor_epoch INTEGER NOT NULL CHECK (floor_epoch >= 1),
        expected_active INTEGER NOT NULL CHECK (expected_active IN (0, 1)),
        generation INTEGER NOT NULL CHECK (generation >= 1),
        updated_at TEXT NOT NULL
    )""",
    """CREATE TABLE recovery_event (
        event_id INTEGER PRIMARY KEY AUTOINCREMENT,
        occurred_at TEXT NOT NULL,
        actor TEXT NOT NULL,
        action TEXT NOT NULL,
        account_id TEXT NOT NULL,
        prior_epoch INTEGER NOT NULL CHECK (prior_epoch >= 1),
        planned_epoch INTEGER NOT NULL CHECK (planned_epoch >= 1),
        expected_active INTEGER NOT NULL CHECK (expected_active IN (0, 1)),
        observed_epoch INTEGER CHECK (observed_epoch IS NULL OR observed_epoch >= 1),
        state TEXT NOT NULL CHECK (
            state IN ('planned', 'applied', 'abandoned', 'reconciled')
        ),
        detail TEXT NOT NULL
    )""",
    """CREATE TABLE restore_check (
        check_id INTEGER PRIMARY KEY AUTOINCREMENT,
        occurred_at TEXT NOT NULL,
        actor TEXT NOT NULL,
        outcome TEXT NOT NULL CHECK (outcome IN ('clean', 'issues')),
        detail TEXT NOT NULL
    )""",
)


def _require_file_path(value: object, label: str) -> Path:
    if not isinstance(value, (str, Path)):
        raise RecoveryStateUnavailable(f"{label} must be a file path.")
    target = Path(value)
    rendered = str(target)
    if not rendered or rendered == ":memory:" or rendered.startswith("file:"):
        raise RecoveryStateUnavailable(f"{label} requires a real file path.")
    if not target.parent.is_dir():
        raise RecoveryStateUnavailable(f"{label} parent directory does not exist.")
    return target


def _table_names(connection: sqlite3.Connection) -> set[str]:
    return {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
    }


def _checked_epoch(value: object, name: str) -> int:
    try:
        return require_epoch(value)
    except AuthorityStoreError as error:
        raise RecoveryStateConflict(str(error)) from None


def _checked_text(value: object, name: str, *, limit: int = 256) -> str:
    try:
        return require_text(value, name, limit=limit)
    except AuthorityStoreError as error:
        raise RecoveryStateConflict(str(error)) from None


@final
class RestoreAnchor:
    """Operator-owned credential floor and restore-check record.

    Every read validates the exact versioned schema. The anchor is created
    once with :meth:`initialize` against a bootstrapped authority store and is
    never silently adopted, repaired or re-armed.
    """

    def __init__(self, path: str | Path, *, timeout: float = 5.0) -> None:
        self._path = _require_file_path(path, "recovery anchor")
        if not math.isfinite(timeout) or timeout <= 0:
            raise RecoveryStateUnavailable("timeout must be a finite positive number.")
        self._timeout = float(timeout)

    @property
    def path(self) -> Path:
        return self._path

    def _open(self) -> sqlite3.Connection:
        try:
            connection = sqlite3.connect(
                str(self._path), timeout=self._timeout, isolation_level=None
            )
        except sqlite3.Error as error:
            raise RecoveryStateUnavailable("recovery anchor cannot be opened.") from error
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute(f"PRAGMA busy_timeout = {round(self._timeout * 1000)}")
            connection.execute("PRAGMA synchronous = FULL")
        except sqlite3.Error as error:
            connection.close()
            raise RecoveryStateUnavailable("recovery anchor cannot be configured.") from error
        return connection

    @contextmanager
    def _connection(self, *, write: bool) -> Generator[sqlite3.Connection]:
        if not self._path.is_file():
            raise RecoveryNotArmed("recovery anchor has not been armed for this authority store.")
        connection = self._open()
        try:
            if write:
                connection.execute("BEGIN IMMEDIATE")
            else:
                connection.execute("PRAGMA query_only = ON")
            try:
                self._validate(connection)
            except RecoveryStateError:
                raise
            except sqlite3.Error as error:
                raise RecoveryStateUnavailable(
                    "recovery anchor is not a readable recovery schema."
                ) from error
            yield connection
            if write:
                connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def initialize(self, store: AuthorityStore, *, authority_admin: str, actor: str) -> None:
        """Create the anchor once and record a floor for every current account."""
        admin = _checked_text(authority_admin, "authority_admin")
        checked_actor = _checked_text(actor, "actor")
        accounts = store.accounts()
        if not any(account.account_id == admin for account in accounts):
            raise RecoveryStateConflict(
                "the bootstrapped administrator is not present in the authority store."
            )
        connection = self._open()
        try:
            connection.execute("BEGIN IMMEDIATE")
            tables = _table_names(connection)
            if tables:
                try:
                    self._validate(connection)
                except RecoveryStateMismatch as error:
                    raise RecoveryStateMismatch(
                        f"refusing to arm over a file that is not a recovery anchor: {error}"
                    ) from error
                raise RecoveryStateConflict("recovery anchor is already armed.")
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if version != 0:
                raise RecoveryStateUnavailable(
                    "an empty recovery file carries an unknown schema version."
                )
            for statement in _ANCHOR_DDL:
                connection.execute(statement)
            connection.execute(
                "INSERT INTO anchor_meta (id, version, authority_admin, created_at) "
                "VALUES (1, ?, ?, ?)",
                (ANCHOR_SCHEMA_VERSION, admin, now_iso()),
            )
            connection.execute(f"PRAGMA user_version = {ANCHOR_SCHEMA_VERSION}")
            created = now_iso()
            for account in accounts:
                connection.execute(
                    "INSERT INTO credential_floor "
                    "(account_id, floor_epoch, expected_active, generation, updated_at) "
                    "VALUES (?, ?, ?, 1, ?)",
                    (
                        account.account_id,
                        account.credential_epoch,
                        active_flag(account),
                        created,
                    ),
                )
            admin_account = next(account for account in accounts if account.account_id == admin)
            connection.execute(
                "INSERT INTO recovery_event "
                "(occurred_at, actor, action, account_id, prior_epoch, planned_epoch, "
                "expected_active, observed_epoch, state, detail) "
                "VALUES (?, ?, 'anchor.init', ?, ?, ?, ?, ?, 'reconciled', ?)",
                (
                    created,
                    checked_actor,
                    admin,
                    admin_account.credential_epoch,
                    admin_account.credential_epoch,
                    active_flag(admin_account),
                    admin_account.credential_epoch,
                    json.dumps({"accounts": len(accounts)}, sort_keys=True),
                ),
            )
            connection.execute("COMMIT")
        except RecoveryStateError:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        except sqlite3.Error as error:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise RecoveryStateUnavailable(
                "the recovery anchor rejected the schema; nothing was armed."
            ) from error
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    @staticmethod
    def _validate(connection: sqlite3.Connection) -> None:
        version = int(connection.execute("PRAGMA user_version").fetchone()[0])
        if version != ANCHOR_SCHEMA_VERSION:
            raise RecoveryStateMismatch(
                f"expected recovery schema version {ANCHOR_SCHEMA_VERSION}, found {version}."
            )
        tables = _table_names(connection)
        if tables != set(_ANCHOR_TABLES):
            raise RecoveryStateMismatch(
                f"recovery tables do not match version {ANCHOR_SCHEMA_VERSION}: "
                f"missing {sorted(set(_ANCHOR_TABLES) - tables)}, "
                f"unexpected {sorted(tables - set(_ANCHOR_TABLES))}."
            )
        for table, expected in _ANCHOR_TABLES.items():
            found = tuple(str(row[1]) for row in connection.execute(f"PRAGMA table_info({table})"))
            if found != expected:
                raise RecoveryStateMismatch(
                    f"recovery table {table!r} does not match the versioned schema."
                )
        stored = connection.execute("SELECT version FROM anchor_meta").fetchall()
        if len(stored) != 1 or int(stored[0][0]) != ANCHOR_SCHEMA_VERSION:
            raise RecoveryStateMismatch(
                "recovery anchor metadata does not hold the supported version."
            )

    def verify(self) -> int:
        with self._connection(write=False) as connection:
            return int(connection.execute("SELECT version FROM anchor_meta").fetchone()[0])

    def authority_admin(self) -> str:
        with self._connection(write=False) as connection:
            return str(connection.execute("SELECT authority_admin FROM anchor_meta").fetchone()[0])

    def floors(self) -> tuple[CredentialFloor, ...]:
        with self._connection(write=False) as connection:
            return tuple(
                credential_floor_from_row(row)
                for row in connection.execute("SELECT * FROM credential_floor ORDER BY account_id")
            )

    def floor_for(self, account_id: str) -> CredentialFloor | None:
        subject = _checked_text(account_id, "account_id")
        with self._connection(write=False) as connection:
            row = connection.execute(
                "SELECT * FROM credential_floor WHERE account_id = ?", (subject,)
            ).fetchone()
            return None if row is None else credential_floor_from_row(row)

    def events(self, *, limit: int = 100) -> tuple[RecoveryEvent, ...]:
        if not 1 <= limit <= 1000:
            raise RecoveryStateConflict("event limit must be between 1 and 1000.")
        with self._connection(write=False) as connection:
            return tuple(
                recovery_event_from_row(row)
                for row in connection.execute(
                    "SELECT * FROM recovery_event ORDER BY event_id DESC LIMIT ?", (limit,)
                )
            )

    def restore_checks(self, *, limit: int = 100) -> tuple[RestoreCheck, ...]:
        if not 1 <= limit <= 1000:
            raise RecoveryStateConflict("check limit must be between 1 and 1000.")
        with self._connection(write=False) as connection:
            return tuple(
                RestoreCheck(
                    check_id=int(row["check_id"]),
                    occurred_at=str(row["occurred_at"]),
                    actor=str(row["actor"]),
                    outcome=row["outcome"],
                    detail=str(row["detail"]),
                )
                for row in connection.execute(
                    "SELECT * FROM restore_check ORDER BY check_id DESC LIMIT ?", (limit,)
                )
            )

    def check(self, store: AuthorityStore) -> RestoreReport:
        """Compare the live store with the recorded credential floors."""
        accounts = {account.account_id: account for account in store.accounts()}
        with self._connection(write=False) as connection:
            floors = {
                floor.account_id: floor
                for floor in (
                    credential_floor_from_row(row)
                    for row in connection.execute("SELECT * FROM credential_floor")
                )
            }
            planned = tuple(
                recovery_event_from_row(row)
                for row in connection.execute(
                    "SELECT * FROM recovery_event WHERE state = 'planned' ORDER BY event_id"
                )
            )
        issues: list[RestoreIssue] = []
        for account_id, floor in floors.items():
            account = accounts.get(account_id)
            if account is None:
                issues.append(
                    RestoreIssue(
                        account_id=account_id,
                        kind="missing_account",
                        observed_epoch=None,
                        floor_epoch=floor.floor_epoch,
                        expected_active=floor.expected_active,
                    )
                )
                continue
            if account.credential_epoch < floor.floor_epoch:
                issues.append(
                    RestoreIssue(
                        account_id=account_id,
                        kind="epoch_below_floor",
                        observed_epoch=account.credential_epoch,
                        floor_epoch=floor.floor_epoch,
                        expected_active=floor.expected_active,
                    )
                )
                continue
            if (
                not floor.expected_active
                and account.status == "active"
                and account.credential_hash is not None
            ):
                issues.append(
                    RestoreIssue(
                        account_id=account_id,
                        kind="status_reopened",
                        observed_epoch=account.credential_epoch,
                        floor_epoch=floor.floor_epoch,
                        expected_active=floor.expected_active,
                    )
                )
        for event in planned:
            account = accounts.get(event.account_id)
            floor = floors.get(event.account_id)
            issues.append(
                RestoreIssue(
                    account_id=event.account_id,
                    kind="unfinished_recovery",
                    observed_epoch=None if account is None else account.credential_epoch,
                    floor_epoch=None if floor is None else floor.floor_epoch,
                    expected_active=event.expected_active,
                    event_id=event.event_id,
                )
            )
        issues.sort(
            key=lambda issue: (
                issue.account_id,
                issue.kind,
                -1 if issue.event_id is None else issue.event_id,
            )
        )
        return RestoreReport(issues=tuple(issues), checked_at=now_iso())

    def assert_restore_clean(self, authority: AuthorityStore) -> None:
        """Refuse when the store may be an older copy than the anchor records.

        This is the guard a launcher supplies to the host login boundary. A
        missing, corrupt or stale anchor fails closed; only the operator
        console can re-revoke the affected accounts and reopen the gate.
        """
        report = self.check(authority)
        if not report.clean:
            kinds = ",".join(sorted({issue.kind for issue in report.issues}))
            raise RestoreDetected(
                "authority store does not match the operator recovery record "
                f"({kinds}); operator restore verification is required."
            )

    def plan(
        self,
        account_id: str,
        action: str,
        *,
        prior_epoch: int,
        planned_epoch: int,
        expected_active: bool,
        actor: str,
        detail: str,
    ) -> RecoveryEvent:
        """Record the intended credential epoch before the authority mutation."""
        subject = _checked_text(account_id, "account_id")
        checked_action = _checked_text(action, "action", limit=64)
        prior = _checked_epoch(prior_epoch, "prior_epoch")
        planned = _checked_epoch(planned_epoch, "planned_epoch")
        if planned <= prior:
            raise RecoveryStateConflict(
                "the planned credential epoch must move beyond the prior epoch."
            )
        checked_actor = _checked_text(actor, "actor")
        checked_detail = _checked_text(detail, "detail", limit=MAX_DETAIL_LENGTH)
        with self._connection(write=True) as connection:
            pending = connection.execute(
                "SELECT event_id FROM recovery_event WHERE account_id = ? AND state = 'planned'",
                (subject,),
            ).fetchone()
            if pending is not None:
                raise RecoveryStateConflict(
                    f"unfinished recovery event {int(pending[0])} exists for {subject!r}."
                )
            floor = connection.execute(
                "SELECT floor_epoch FROM credential_floor WHERE account_id = ?", (subject,)
            ).fetchone()
            if floor is not None and int(floor[0]) > prior:
                raise RecoveryStateConflict(
                    "the authority credential epoch is older than the recovery record."
                )
            cursor = connection.execute(
                "INSERT INTO recovery_event "
                "(occurred_at, actor, action, account_id, prior_epoch, planned_epoch, "
                "expected_active, observed_epoch, state, detail) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, NULL, 'planned', ?)",
                (
                    now_iso(),
                    checked_actor,
                    checked_action,
                    subject,
                    prior,
                    planned,
                    int(expected_active),
                    checked_detail,
                ),
            )
            if cursor.lastrowid is None:
                raise RecoveryStateUnavailable("recovery event could not be recorded.")
            row = connection.execute(
                "SELECT * FROM recovery_event WHERE event_id = ?", (int(cursor.lastrowid),)
            ).fetchone()
            return recovery_event_from_row(row)

    def record_applied(self, event_id: int, *, observed_epoch: int, actor: str) -> RecoveryEvent:
        """Confirm a planned event and raise the account's recorded floor."""
        identifier = _checked_epoch(event_id, "event_id")
        observed = _checked_epoch(observed_epoch, "observed_epoch")
        _checked_text(actor, "actor")
        with self._connection(write=True) as connection:
            event = self._event(connection, identifier)
            if event.state != "planned":
                raise RecoveryStateConflict(
                    f"recovery event {identifier} is already {event.state}."
                )
            if observed < event.planned_epoch:
                raise RecoveryStateConflict(
                    "the observed credential epoch is older than the planned recovery."
                )
            floor = connection.execute(
                "SELECT floor_epoch FROM credential_floor WHERE account_id = ?",
                (event.account_id,),
            ).fetchone()
            if floor is not None and observed < int(floor[0]):
                raise RecoveryStateConflict(
                    "the confirmed epoch would lower the operator credential floor."
                )
            self._raise_floor(connection, event.account_id, observed, event.expected_active)
            connection.execute(
                "UPDATE recovery_event SET state = 'applied', observed_epoch = ? "
                "WHERE event_id = ? AND state = 'planned'",
                (observed, identifier),
            )
            return self._event(connection, identifier)

    def record_abandoned(self, event_id: int, *, actor: str, reason: str) -> RecoveryEvent:
        """Mark a planned event that never reached the authority store."""
        identifier = _checked_epoch(event_id, "event_id")
        _checked_text(actor, "actor")
        checked_reason = _checked_text(reason, "reason", limit=MAX_REASON_LENGTH)
        with self._connection(write=True) as connection:
            event = self._event(connection, identifier)
            if event.state != "planned":
                return event
            connection.execute(
                "UPDATE recovery_event SET state = 'abandoned', detail = ? "
                "WHERE event_id = ? AND state = 'planned'",
                (json.dumps({"abandoned": checked_reason}, sort_keys=True), identifier),
            )
            return self._event(connection, identifier)

    def settle(self, event_id: int, store: AuthorityStore, *, actor: str) -> RecoveryEvent:
        """Resolve one planned event by observing the authority store."""
        identifier = _checked_epoch(event_id, "event_id")
        with self._connection(write=False) as connection:
            event = self._event(connection, identifier)
        if event.state != "planned":
            return event
        account = store.account(event.account_id)
        if (
            account is not None
            and account.credential_epoch >= event.planned_epoch
            and (account.status == "active") == event.expected_active
        ):
            return self.record_applied(
                identifier, observed_epoch=account.credential_epoch, actor=actor
            )
        return self.record_abandoned(
            identifier, actor=actor, reason="authority state did not match the plan"
        )

    def record_revoke(
        self,
        account_id: str,
        *,
        prior_epoch: int,
        observed_epoch: int,
        actor: str,
        detail: str,
    ) -> RecoveryEvent:
        """Record an operator re-revocation after an authority restore."""
        subject = _checked_text(account_id, "account_id")
        prior = _checked_epoch(prior_epoch, "prior_epoch")
        observed = _checked_epoch(observed_epoch, "observed_epoch")
        checked_actor = _checked_text(actor, "actor")
        checked_detail = _checked_text(detail, "detail", limit=MAX_DETAIL_LENGTH)
        if observed <= prior:
            raise RecoveryStateConflict("a re-revoked account must move beyond its restored epoch.")
        with self._connection(write=True) as connection:
            pending = connection.execute(
                "SELECT event_id FROM recovery_event WHERE account_id = ? AND state = 'planned'",
                (subject,),
            ).fetchone()
            if pending is not None:
                raise RecoveryStateConflict(
                    f"unfinished recovery event {int(pending[0])} exists for {subject!r}."
                )
            floor = connection.execute(
                "SELECT floor_epoch FROM credential_floor WHERE account_id = ?", (subject,)
            ).fetchone()
            if floor is not None and observed < int(floor[0]):
                raise RecoveryStateConflict(
                    "the re-revocation would lower the operator credential floor."
                )
            self._raise_floor(connection, subject, observed, False)
            cursor = connection.execute(
                "INSERT INTO recovery_event "
                "(occurred_at, actor, action, account_id, prior_epoch, planned_epoch, "
                "expected_active, observed_epoch, state, detail) "
                "VALUES (?, ?, 'credential.retire', ?, ?, ?, 0, ?, 'applied', ?)",
                (
                    now_iso(),
                    checked_actor,
                    subject,
                    prior,
                    observed,
                    observed,
                    checked_detail,
                ),
            )
            if cursor.lastrowid is None:
                raise RecoveryStateUnavailable("recovery event could not be recorded.")
            return self._event(connection, int(cursor.lastrowid))

    def forget_account(self, account_id: str, *, actor: str, detail: str) -> bool:
        """Retire the floor of an anchored account that is absent after restore."""
        subject = _checked_text(account_id, "account_id")
        checked_actor = _checked_text(actor, "actor")
        checked_detail = _checked_text(detail, "detail", limit=MAX_DETAIL_LENGTH)
        with self._connection(write=True) as connection:
            floor = connection.execute(
                "SELECT * FROM credential_floor WHERE account_id = ?", (subject,)
            ).fetchone()
            if floor is None:
                return False
            record = credential_floor_from_row(floor)
            connection.execute("DELETE FROM credential_floor WHERE account_id = ?", (subject,))
            connection.execute(
                "INSERT INTO recovery_event "
                "(occurred_at, actor, action, account_id, prior_epoch, planned_epoch, "
                "expected_active, observed_epoch, state, detail) "
                "VALUES (?, ?, 'anchor.forget', ?, ?, ?, ?, NULL, 'reconciled', ?)",
                (
                    now_iso(),
                    checked_actor,
                    subject,
                    record.floor_epoch,
                    record.floor_epoch,
                    int(record.expected_active),
                    checked_detail,
                ),
            )
            return True

    def record_check(self, actor: str, outcome: CheckOutcome, *, detail: str) -> None:
        checked_actor = _checked_text(actor, "actor")
        if outcome not in ("clean", "issues"):
            raise RecoveryStateConflict("restore check outcome must be clean or issues.")
        checked_detail = _checked_text(detail, "detail", limit=MAX_DETAIL_LENGTH)
        with self._connection(write=True) as connection:
            connection.execute(
                "INSERT INTO restore_check (occurred_at, actor, outcome, detail) "
                "VALUES (?, ?, ?, ?)",
                (now_iso(), checked_actor, outcome, checked_detail),
            )

    @staticmethod
    def _event(connection: sqlite3.Connection, event_id: int) -> RecoveryEvent:
        row = connection.execute(
            "SELECT * FROM recovery_event WHERE event_id = ?", (event_id,)
        ).fetchone()
        if row is None:
            raise RecoveryStateConflict(f"no recovery event {event_id}.")
        return recovery_event_from_row(row)

    @staticmethod
    def _raise_floor(
        connection: sqlite3.Connection,
        account_id: str,
        floor_epoch: int,
        expected_active: bool,
    ) -> None:
        existing = connection.execute(
            "SELECT floor_epoch, expected_active, generation FROM credential_floor "
            "WHERE account_id = ?",
            (account_id,),
        ).fetchone()
        if existing is None:
            connection.execute(
                "INSERT INTO credential_floor "
                "(account_id, floor_epoch, expected_active, generation, updated_at) "
                "VALUES (?, ?, ?, 1, ?)",
                (account_id, floor_epoch, int(expected_active), now_iso()),
            )
            return
        if floor_epoch < int(existing["floor_epoch"]):
            raise RecoveryStateConflict("the operator credential floor may never move backwards.")
        connection.execute(
            "UPDATE credential_floor SET floor_epoch = ?, expected_active = ?, "
            "generation = ?, updated_at = ? WHERE account_id = ?",
            (
                floor_epoch,
                int(expected_active),
                int(existing["generation"]) + 1,
                now_iso(),
                account_id,
            ),
        )


__all__ = [
    "ANCHOR_SCHEMA_VERSION",
    "RestoreAnchor",
]
