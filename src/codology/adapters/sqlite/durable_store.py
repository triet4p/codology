"""SQLite file-backed persistence for durable locator records.

The records, store port and cross-process encoding live in
:mod:`codology.read.durable_locator`; this module owns the SQLite tables,
transactions, ambiguity markers and reconciliation. The precommit marker and
record insert keep their existing commit boundaries so a restart still refuses
reissuance until the exact operation is reconciled.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import sqlite3
from collections.abc import Sequence
from pathlib import Path
from typing import cast, final

from codology.read.durable_locator import (
    DurableLocatorError,
    DurableLocatorRecord,
    LOCATOR_FORMAT_VERSION,
    LocatorCommitUnknown,
    LocatorScopeBlocked,
    decode_locator_record,
    encode_locator_record,
    locator_scope_key,
    validate_locator_identifier,
)


@final
class SQLiteDurableLocatorStore:
    """File-backed host-owned implementation authenticated by a host trust root."""

    def __init__(self, path: str | Path, *, namespace_id: str, trust_root: bytes) -> None:
        if not isinstance(cast(object, namespace_id), str):
            raise ValueError("namespace_id must be non-empty")
        validate_locator_identifier(namespace_id, "namespace_id")
        if not isinstance(cast(object, trust_root), bytes) or len(trust_root) < 32:
            raise ValueError("trust_root must contain at least 32 bytes")
        self._path = str(path)
        self._namespace_id = namespace_id
        self._trust_root = bytes(trust_root)

    def initialize(self) -> None:
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(self._path)
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "CREATE TABLE IF NOT EXISTS durable_locator_record ("
                "record_id TEXT PRIMARY KEY, namespace_id TEXT NOT NULL, payload TEXT NOT NULL, "
                "integrity BLOB NOT NULL, operation_id TEXT NOT NULL UNIQUE)"
            )
            connection.execute(
                "CREATE TABLE IF NOT EXISTS durable_locator_pin ("
                "pin_reference TEXT NOT NULL, record_id TEXT NOT NULL, "
                "PRIMARY KEY (pin_reference, record_id))"
            )
            connection.execute(
                "CREATE TABLE IF NOT EXISTS durable_locator_lifecycle ("
                "record_id TEXT PRIMARY KEY, state TEXT NOT NULL "
                "CHECK (state IN ('active','revoked','tombstoned')), integrity BLOB NOT NULL)"
            )
            connection.execute(
                "CREATE TABLE IF NOT EXISTS durable_locator_pending ("
                "scope_key TEXT PRIMARY KEY, namespace_id TEXT NOT NULL, "
                "operation_id TEXT NOT NULL)"
            )
            columns = connection.execute("PRAGMA table_info(durable_locator_pin)").fetchall()
            primary_key = tuple(
                name for name, _position in sorted(
                    ((str(row[1]), int(row[5])) for row in columns if int(row[5])),
                    key=lambda column: column[1],
                )
            )
            if primary_key != ("pin_reference", "record_id"):
                connection.execute(
                    "ALTER TABLE durable_locator_pin RENAME TO durable_locator_pin_previous"
                )
                connection.execute(
                    "CREATE TABLE durable_locator_pin ("
                    "pin_reference TEXT NOT NULL, record_id TEXT NOT NULL, "
                    "PRIMARY KEY (pin_reference, record_id))"
                )
                connection.execute(
                    "INSERT INTO durable_locator_pin (pin_reference, record_id) "
                    "SELECT pin_reference, record_id FROM durable_locator_pin_previous"
                )
                connection.execute("DROP TABLE durable_locator_pin_previous")
            connection.execute("PRAGMA user_version = 3")
            connection.commit()
        except sqlite3.Error:
            if connection is not None:
                try:
                    connection.rollback()
                except sqlite3.Error:
                    pass
            raise DurableLocatorError("durable locator store unavailable") from None
        finally:
            if connection is not None:
                connection.close()

    def persist(self, record: DurableLocatorRecord, operation_id: str) -> str:
        self._validate_record(record)
        validate_locator_identifier(operation_id, "operation_id")
        payload = encode_locator_record(record)
        signature = self._mac(b"record", record.record_id, payload)
        try:
            connection = sqlite3.connect(self._path)
            try:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute(
                    "INSERT INTO durable_locator_record "
                    "(record_id, namespace_id, payload, integrity, operation_id) VALUES (?, ?, ?, ?, ?)",
                    (record.record_id, record.namespace_id, payload, signature, operation_id),
                )
                if record.pin_reference is not None:
                    connection.execute(
                        "INSERT INTO durable_locator_pin (pin_reference, record_id) VALUES (?, ?)",
                        (record.pin_reference, record.record_id),
                    )
                lifecycle_mac = self._mac(b"lifecycle", record.record_id, "active")
                connection.execute(
                    "INSERT INTO durable_locator_lifecycle (record_id, state, integrity) "
                    "VALUES (?, 'active', ?)",
                    (record.record_id, lifecycle_mac),
                )
                connection.commit()
            except sqlite3.IntegrityError:
                connection.rollback()
                raise DurableLocatorError("durable locator already exists") from None
            except sqlite3.Error:
                try:
                    connection.rollback()
                except sqlite3.Error:
                    pass
                raise LocatorCommitUnknown(
                    "locator persistence outcome unknown; reconcile before retry"
                ) from None
            finally:
                connection.close()
        except LocatorCommitUnknown:
            raise
        except sqlite3.Error:
            raise DurableLocatorError("durable locator store unavailable") from None
        return record.record_id

    def persist_batch(
        self, entries: Sequence[tuple[DurableLocatorRecord, str]]
    ) -> tuple[str, ...]:
        """Persist one issuance attempt atomically and return its locators.

        A page either commits every new record or none. An operation that
        already committed returns its original locator, and an unresolved
        ambiguity for the same row scope refuses instead of reissuing.
        """
        prepared = self._prepared(entries)
        if not prepared:
            return ()
        existing: dict[str, str] = {}
        fresh: list[tuple[DurableLocatorRecord, str, str]] = []
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(self._path)
            try:
                connection.execute("BEGIN IMMEDIATE")
                for _, _, scope_key in prepared:
                    pending = connection.execute(
                        "SELECT 1 FROM durable_locator_pending WHERE scope_key = ?",
                        (scope_key,),
                    ).fetchone()
                    if pending is not None:
                        raise LocatorScopeBlocked(
                            "locator scope has an unresolved issuance; reconcile it first"
                        )
                for record, operation_id, scope_key in prepared:
                    row = connection.execute(
                        "SELECT record_id, payload, integrity FROM durable_locator_record "
                        "WHERE operation_id = ? AND namespace_id = ?",
                        (operation_id, self._namespace_id),
                    ).fetchone()
                    if row is None:
                        fresh.append((record, operation_id, scope_key))
                        continue
                    locator, payload, stored_mac = row
                    if not isinstance(locator, str) or not isinstance(payload, str):
                        raise DurableLocatorError("durable locator refused")
                    if not isinstance(stored_mac, bytes) or not hmac.compare_digest(
                        stored_mac, self._mac(b"record", locator, payload)
                    ):
                        raise DurableLocatorError("durable locator refused")
                    stored = decode_locator_record(payload, locator)
                    if (
                        stored.namespace_id != self._namespace_id
                        or stored.issuer_id != record.issuer_id
                        or stored.lineage != record.lineage
                        or stored.audience != record.audience
                        or stored.pin_reference != record.pin_reference
                        or stored.target != record.target
                    ):
                        raise DurableLocatorError("durable locator operation reused")
                    lifecycle = connection.execute(
                        "SELECT state FROM durable_locator_lifecycle WHERE record_id = ?",
                        (locator,),
                    ).fetchone()
                    if lifecycle is None or lifecycle[0] != "active":
                        raise DurableLocatorError("durable locator refused")
                    existing[operation_id] = locator
                for _, operation_id, scope_key in fresh:
                    connection.execute(
                        "INSERT INTO durable_locator_pending "
                        "(scope_key, namespace_id, operation_id) VALUES (?, ?, ?)",
                        (scope_key, self._namespace_id, operation_id),
                    )
                connection.commit()
            except DurableLocatorError:
                with contextlib.suppress(sqlite3.Error):
                    connection.rollback()
                raise
            except sqlite3.Error:
                with contextlib.suppress(sqlite3.Error):
                    connection.rollback()
                raise DurableLocatorError("durable locator store unavailable") from None
            finally:
                connection.close()
            if fresh:
                self._commit_fresh(fresh)
        except DurableLocatorError:
            raise
        except sqlite3.Error:
            raise DurableLocatorError("durable locator store unavailable") from None
        return tuple(
            existing.get(operation_id, record.record_id)
            for record, operation_id, _ in prepared
        )

    def _commit_fresh(
        self, fresh: Sequence[tuple[DurableLocatorRecord, str, str]]
    ) -> None:
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(self._path)
            try:
                connection.execute("BEGIN IMMEDIATE")
                for _, operation_id, scope_key in fresh:
                    pending = connection.execute(
                        "SELECT operation_id FROM durable_locator_pending "
                        "WHERE scope_key = ? AND namespace_id = ?",
                        (scope_key, self._namespace_id),
                    ).fetchone()
                    if pending is None or pending[0] != operation_id:
                        raise LocatorCommitUnknown(
                            "locator ambiguity marker is not durable"
                        )
                for record, operation_id, _ in fresh:
                    payload = encode_locator_record(record)
                    connection.execute(
                        "INSERT INTO durable_locator_record "
                        "(record_id, namespace_id, payload, integrity, operation_id) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (
                            record.record_id,
                            record.namespace_id,
                            payload,
                            self._mac(b"record", record.record_id, payload),
                            operation_id,
                        ),
                    )
                    if record.pin_reference is not None:
                        connection.execute(
                            "INSERT INTO durable_locator_pin (pin_reference, record_id) "
                            "VALUES (?, ?)",
                            (record.pin_reference, record.record_id),
                        )
                    connection.execute(
                        "INSERT INTO durable_locator_lifecycle (record_id, state, integrity) "
                        "VALUES (?, 'active', ?)",
                        (
                            record.record_id,
                            self._mac(b"lifecycle", record.record_id, "active"),
                        ),
                    )
                connection.commit()
            except DurableLocatorError:
                with contextlib.suppress(sqlite3.Error):
                    connection.rollback()
                raise
            except sqlite3.Error:
                with contextlib.suppress(sqlite3.Error):
                    connection.rollback()
                raise
            finally:
                connection.close()
        except sqlite3.IntegrityError:
            self._clear_pending(fresh)
            raise DurableLocatorError("durable locator already exists") from None
        except sqlite3.Error:
            raise LocatorCommitUnknown(
                "locator persistence outcome unknown; reconcile before retry"
            ) from None

    def confirm_issuance(
        self, entries: Sequence[tuple[DurableLocatorRecord, str]]
    ) -> None:
        """Clear ambiguity markers only after the locators are handed over.

        The marker is committed before the records and survives a crash at
        every later boundary, so a restart refuses reissuance until the host
        reconciles the exact operation.
        """
        prepared = self._prepared(entries)
        if not prepared:
            return
        try:
            with sqlite3.connect(self._path) as connection:
                connection.executemany(
                    "DELETE FROM durable_locator_pending WHERE scope_key = ?",
                    ((scope_key,) for _, _, scope_key in prepared),
                )
                connection.commit()
        except sqlite3.Error:
            raise DurableLocatorError("durable locator store unavailable") from None

    def mark_ambiguous(
        self, entries: Sequence[tuple[DurableLocatorRecord, str]]
    ) -> None:
        """Durably block reissuance after the writer lost its commit answer."""
        prepared = self._prepared(entries)
        if not prepared:
            return
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(self._path)
            try:
                connection.execute("BEGIN IMMEDIATE")
                for _, operation_id, scope_key in prepared:
                    connection.execute(
                        "INSERT OR IGNORE INTO durable_locator_pending "
                        "(scope_key, namespace_id, operation_id) VALUES (?, ?, ?)",
                        (scope_key, self._namespace_id, operation_id),
                    )
                connection.commit()
            except sqlite3.Error:
                with contextlib.suppress(sqlite3.Error):
                    connection.rollback()
                raise DurableLocatorError("durable locator store unavailable") from None
            finally:
                connection.close()
        except DurableLocatorError:
            raise
        except sqlite3.Error:
            raise DurableLocatorError("durable locator store unavailable") from None

    def pending_operations(self, *, namespace_id: str) -> tuple[str, ...]:
        """Return operation ids whose commit outcome still needs reconciliation."""
        if namespace_id != self._namespace_id:
            raise DurableLocatorError("durable locator refused")
        try:
            with sqlite3.connect(self._path) as connection:
                rows = connection.execute(
                    "SELECT operation_id FROM durable_locator_pending "
                    "WHERE namespace_id = ? ORDER BY operation_id",
                    (namespace_id,),
                ).fetchall()
            return tuple(str(row[0]) for row in rows)
        except sqlite3.Error:
            raise DurableLocatorError("durable locator store unavailable") from None

    def _clear_pending(
        self, fresh: Sequence[tuple[DurableLocatorRecord, str, str]]
    ) -> None:
        try:
            with sqlite3.connect(self._path) as connection:
                connection.executemany(
                    "DELETE FROM durable_locator_pending WHERE scope_key = ?",
                    ((scope_key,) for _, _, scope_key in fresh),
                )
                connection.commit()
        except sqlite3.Error:
            pass

    def _prepared(
        self, entries: Sequence[tuple[DurableLocatorRecord, str]]
    ) -> list[tuple[DurableLocatorRecord, str, str]]:
        prepared: list[tuple[DurableLocatorRecord, str, str]] = []
        for record, operation_id in entries:
            self._validate_record(record)
            validate_locator_identifier(operation_id, "operation_id")
            prepared.append((record, operation_id, locator_scope_key(record)))
        if len({scope_key for _, _, scope_key in prepared}) != len(prepared):
            raise DurableLocatorError("durable locator already exists")
        if len({operation_id for _, operation_id, _ in prepared}) != len(prepared):
            raise DurableLocatorError("durable locator already exists")
        return prepared

    def get(self, locator: str, *, namespace_id: str, audience: str) -> DurableLocatorRecord:
        validate_locator_identifier(locator, "locator")
        validate_locator_identifier(namespace_id, "namespace_id")
        validate_locator_identifier(audience, "audience")
        if namespace_id != self._namespace_id:
            raise DurableLocatorError("durable locator refused")
        try:
            with sqlite3.connect(self._path) as connection:
                row = connection.execute(
                    "SELECT payload, integrity FROM durable_locator_record "
                    "WHERE record_id = ? AND namespace_id = ?",
                    (locator, namespace_id),
                ).fetchone()
                lifecycle = connection.execute(
                    "SELECT state, integrity FROM durable_locator_lifecycle WHERE record_id = ?",
                    (locator,),
                ).fetchone()
            if row is None or lifecycle is None:
                raise DurableLocatorError("durable locator refused")
            payload, record_mac = row
            state, lifecycle_mac = lifecycle
            if not isinstance(payload, str) or not isinstance(record_mac, bytes):
                raise DurableLocatorError("durable locator refused")
            if not isinstance(state, str) or not isinstance(lifecycle_mac, bytes):
                raise DurableLocatorError("durable locator refused")
            if state != "active" or not hmac.compare_digest(
                lifecycle_mac, self._mac(b"lifecycle", locator, state)
            ):
                raise DurableLocatorError("durable locator refused")
            if not hmac.compare_digest(record_mac, self._mac(b"record", locator, payload)):
                raise DurableLocatorError("durable locator refused")
            record = decode_locator_record(payload, locator)
            if record.namespace_id != namespace_id or record.audience != audience:
                raise DurableLocatorError("durable locator refused")
            if record.pin_reference is not None:
                with sqlite3.connect(self._path) as connection:
                    pin = connection.execute(
                        "SELECT 1 FROM durable_locator_pin WHERE pin_reference = ? AND record_id = ?",
                        (record.pin_reference, locator),
                    ).fetchone()
                if pin is None:
                    raise DurableLocatorError("durable locator refused")
            return record
        except DurableLocatorError:
            raise
        except (sqlite3.Error, ValueError, TypeError, KeyError, json.JSONDecodeError):
            raise DurableLocatorError("durable locator refused") from None

    def revoke(self, locator: str, *, namespace_id: str) -> None:
        self._set_lifecycle(locator, namespace_id, "revoked")

    def tombstone(self, locator: str, *, namespace_id: str) -> None:
        self._set_lifecycle(locator, namespace_id, "tombstoned")

    def reconcile(self, operation_id: str, *, namespace_id: str) -> str | None:
        """Inspect an uncertain write without retrying or automatically issuing."""
        validate_locator_identifier(operation_id, "operation_id")
        if namespace_id != self._namespace_id:
            raise DurableLocatorError("durable locator refused")
        try:
            with sqlite3.connect(self._path) as connection:
                connection.execute(
                    "DELETE FROM durable_locator_pending "
                    "WHERE operation_id = ? AND namespace_id = ?",
                    (operation_id, namespace_id),
                )
                connection.commit()
                row = connection.execute(
                    "SELECT record_id, payload, integrity FROM durable_locator_record "
                    "WHERE operation_id = ? AND namespace_id = ?",
                    (operation_id, namespace_id),
                ).fetchone()
            if row is None:
                return None
            record_id, payload, record_mac = row
            if not isinstance(payload, str) or not isinstance(record_mac, bytes):
                raise DurableLocatorError("durable locator refused")
            if not hmac.compare_digest(record_mac, self._mac(b"record", str(record_id), payload)):
                raise DurableLocatorError("durable locator refused")
            record = decode_locator_record(payload, str(record_id))
            if record.namespace_id != namespace_id:
                raise DurableLocatorError("durable locator refused")
            self.get(str(record_id), namespace_id=namespace_id, audience=record.audience)
            return str(record_id)
        except DurableLocatorError:
            raise
        except (sqlite3.Error, ValueError, TypeError, KeyError, json.JSONDecodeError):
            raise DurableLocatorError("durable locator refused") from None

    def _set_lifecycle(self, locator: str, namespace_id: str, state: str) -> None:
        validate_locator_identifier(locator, "locator")
        if namespace_id != self._namespace_id:
            raise DurableLocatorError("durable locator refused")
        try:
            with sqlite3.connect(self._path) as connection:
                cursor = connection.execute(
                    "UPDATE durable_locator_lifecycle SET state = ?, integrity = ? WHERE record_id = "
                    "? AND (state != 'tombstoned' OR ? = 'tombstoned') AND record_id IN "
                    "(SELECT record_id FROM durable_locator_record WHERE namespace_id = ?)",
                    (
                        state,
                        self._mac(b"lifecycle", locator, state),
                        locator,
                        state,
                        namespace_id,
                    ),
                )
                if cursor.rowcount != 1:
                    raise DurableLocatorError("durable locator refused")
        except DurableLocatorError:
            raise
        except sqlite3.Error:
            raise DurableLocatorError("durable locator store unavailable") from None

    def _validate_record(self, record: DurableLocatorRecord) -> None:
        if (
            type(record) is not DurableLocatorRecord
            or type(record.format_version) is not int
            or record.format_version != LOCATOR_FORMAT_VERSION
        ):
            raise DurableLocatorError("unsupported durable locator format")
        if record.namespace_id != self._namespace_id:
            raise DurableLocatorError("durable locator refused")
        target = record.target
        for name, value in (
            ("record_id", record.record_id), ("issuer_id", record.issuer_id),
            ("lineage", record.lineage), ("audience", record.audience),
            ("kind", target.kind), ("definition_identity", target.definition_identity),
            ("definition_version", target.definition_version), ("host_namespace", target.host_namespace),
            ("tenant", target.tenant), ("canonical_key", target.canonical_key), ("scope", target.scope),
        ):
            validate_locator_identifier(value, name)
        if type(target.observed_revision) is not int or target.observed_revision < 0:
            raise DurableLocatorError("invalid observed revision")
        if record.pin_reference is not None:
            validate_locator_identifier(record.pin_reference, "pin_reference")

    def _mac(self, purpose: bytes, record_id: str, payload: str) -> bytes:
        message = purpose + b"\0" + record_id.encode("utf-8") + b"\0" + payload.encode("utf-8")
        return hmac.new(self._trust_root, message, hashlib.sha256).digest()


__all__ = ["SQLiteDurableLocatorStore"]
