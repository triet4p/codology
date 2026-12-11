"""Host-owned, file-backed lifecycle for canonical instance keys.

The registry binds one host SQLite file to its current physical mappings. Its
key space is exactly ``(definition identity, tenant, canonical key)``: scope,
definition version, revision and physical mapping are not identity axes.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Generator, Iterable
from contextlib import contextmanager
from pathlib import Path

from codology.adapters.sqlite.storage import (
    StorageBinding,
    StorageBoundProvider,
    StorageIdentity,
    StorageIdentityError,
    StorageMapping,
)
from codology.model.snapshot import DefinitionKey
from codology.read.query import (
    ACTIVE_SET_DEFINITION_COLUMN,
    ACTIVE_SET_KEY_COLUMN,
    ACTIVE_SET_KNOWN_STATES,
    ACTIVE_SET_STATE_COLUMN,
    ACTIVE_SET_TABLE,
    ACTIVE_SET_TENANT_COLUMN,
    ActiveSetFilter,
)
from codology.read.typed_object import KeyEntry

_TABLE = ACTIVE_SET_TABLE
_CREATE_TABLE = f"""CREATE TABLE IF NOT EXISTS {_TABLE} (
    definition_identity TEXT NOT NULL,
    tenant TEXT NOT NULL,
    canonical_key TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('active', 'retired', 'purged')),
    PRIMARY KEY (definition_identity, tenant, canonical_key)
) WITHOUT ROWID"""


class HostKeyRegistryError(RuntimeError):
    """A host key lifecycle operation cannot safely be completed."""


class HostKeyRegistry:
    """Persist host-issued keys and retire or purge their exact mapped target.

    The registry table lives in the same file as the host's business resources.
    It records no scope, definition version, revision or physical column name,
    so those changes cannot create a second key namespace. Retired and purged
    rows remain as tombstones and permanently prevent key reissuance.
    """

    def __init__(
        self,
        provider: StorageBoundProvider,
        definitions: Iterable[DefinitionKey],
    ) -> None:
        storage: StorageIdentity | None = None
        mappings: dict[str, StorageMapping] = {}
        storage_binding = getattr(provider, "storage_binding", None)
        if not callable(storage_binding):
            raise HostKeyRegistryError("the host key store needs a bound SQLite provider.")
        for definition in tuple(definitions):
            if type(definition) is not DefinitionKey:
                raise HostKeyRegistryError("the host key store needs exact definitions.")
            try:
                binding = storage_binding(definition)
            except Exception:
                raise HostKeyRegistryError(
                    "the host key store could not bind its provider."
                ) from None
            if type(binding) is not StorageBinding:
                raise HostKeyRegistryError("the host key store needs a proven storage mapping.")
            if storage is None:
                storage = binding.identity
            elif storage != binding.identity:
                raise HostKeyRegistryError("host key definitions must share one SQLite file.")
            prior = mappings.get(definition.identity)
            if prior is not None and prior != binding.mapping:
                raise HostKeyRegistryError(
                    "one host key identity has conflicting physical mappings."
                )
            mappings[definition.identity] = binding.mapping
        if storage is None or not mappings:
            raise HostKeyRegistryError("the host key store needs at least one bound definition.")
        self._storage = storage
        self._mappings = mappings
        connection = self._connect()
        try:
            connection.execute(_CREATE_TABLE)
            self._validate_schema(connection)
        except sqlite3.Error:
            raise HostKeyRegistryError("the host key store schema is unavailable.") from None
        finally:
            connection.close()

    def issue(self, entry: KeyEntry) -> None:
        """Issue one exact logical key, idempotently while it remains active."""
        identity, tenant, key = self._entry(entry)
        with self._transaction() as connection:
            row = connection.execute(
                f"SELECT state FROM {_TABLE} "
                "WHERE definition_identity = ? AND tenant = ? AND canonical_key = ?",
                (identity, tenant, key),
            ).fetchone()
            if row is None:
                connection.execute(
                    f"INSERT INTO {_TABLE} "
                    "(definition_identity, tenant, canonical_key, state) "
                    "VALUES (?, ?, ?, 'active')",
                    (identity, tenant, key),
                )
            elif row[0] != "active":
                raise HostKeyRegistryError("a retired or purged key cannot be issued again.")

    def create_atomically(
        self, entry: KeyEntry, write: Callable[[sqlite3.Connection], None]
    ) -> None:
        """Issue ``entry`` and run the caller's row write in one transaction.

        Creation is stricter than :meth:`issue`: any existing registry record
        for the exact key — active, retired or purged — and any existing
        mapped business row refuse the call, so a half-created key is never
        silently repaired or overwritten. ``write`` runs on the transaction
        connection before the active record is inserted; if it raises, or the
        record insert fails, the whole transaction rolls back and neither the
        row nor the key survives.
        """
        identity, tenant, key = self._entry(entry)
        mapping = self._mappings[identity]
        table = _quote(mapping.table)
        tenant_column = _quote(mapping.tenant_column)
        key_column = _quote(mapping.key_column)
        with self._transaction() as connection:
            row = connection.execute(
                f"SELECT state FROM {_TABLE} "
                "WHERE definition_identity = ? AND tenant = ? AND canonical_key = ?",
                (identity, tenant, key),
            ).fetchone()
            if row is not None:
                raise HostKeyRegistryError("the key already has a host record.")
            existing = connection.execute(
                f"SELECT 1 FROM {table} WHERE {tenant_column} = ? AND {key_column} = ? LIMIT 1",
                (tenant, key),
            ).fetchone()
            if existing is not None:
                raise HostKeyRegistryError("the mapped row already exists without a host record.")
            write(connection)
            connection.execute(
                f"INSERT INTO {_TABLE} "
                "(definition_identity, tenant, canonical_key, state) "
                "VALUES (?, ?, ?, 'active')",
                (identity, tenant, key),
            )

    def permits(self, definition: DefinitionKey, tenant: str, key: str) -> bool:
        """Return whether this host currently permits the exact key identity."""
        if (
            type(definition) is not DefinitionKey
            or type(tenant) is not str
            or not tenant.strip()
            or type(key) is not str
            or not key.strip()
            or definition.identity not in self._mappings
        ):
            return False
        try:
            connection = self._connect()
            try:
                self._validate_schema(connection)
                row = connection.execute(
                    f"SELECT state FROM {_TABLE} "
                    "WHERE definition_identity = ? AND tenant = ? AND canonical_key = ?",
                    (definition.identity, tenant, key),
                ).fetchone()
            finally:
                connection.close()
        except (HostKeyRegistryError, sqlite3.Error):
            return False
        return row is not None and row[0] == "active"

    def is_retired(self, definition: DefinitionKey, tenant: str, key: str) -> bool:
        """Return whether an exact issued key is retired; reject unknown lifecycle state."""
        entry = KeyEntry(definition, tenant, key)
        identity, tenant, key = self._entry(entry)
        connection = self._connect()
        try:
            self._validate_schema(connection)
            row = connection.execute(
                f"SELECT state FROM {_TABLE} "
                "WHERE definition_identity = ? AND tenant = ? AND canonical_key = ?",
                (identity, tenant, key),
            ).fetchone()
        except sqlite3.Error:
            raise HostKeyRegistryError("the host key store operation failed.") from None
        finally:
            connection.close()
        if row is None or row[0] not in ("active", "retired"):
            raise HostKeyRegistryError("the host key lifecycle state is unavailable.")
        return row[0] == "retired"

    def active_set(self, definition: DefinitionKey) -> ActiveSetFilter:
        """Claim the shared lifecycle evidence this host registry can prove."""
        if type(definition) is not DefinitionKey or definition.identity not in self._mappings:
            raise HostKeyRegistryError("the key type is not registered by this host.")
        return ActiveSetFilter(
            definition_identity=definition.identity,
            state_table=ACTIVE_SET_TABLE,
            definition_column=ACTIVE_SET_DEFINITION_COLUMN,
            tenant_column=ACTIVE_SET_TENANT_COLUMN,
            key_column=ACTIVE_SET_KEY_COLUMN,
            state_column=ACTIVE_SET_STATE_COLUMN,
            active_state="active",
            known_states=ACTIVE_SET_KNOWN_STATES,
            storage=self._storage,
        )

    def retire(self, entry: KeyEntry, expected_revision: int) -> None:
        """Retire an exact mapped row only if its expected revision is current."""
        identity, tenant, key = self._entry(entry)
        if type(expected_revision) is not int or expected_revision < 0:
            raise HostKeyRegistryError("the expected revision is invalid.")
        mapping = self._mappings[identity]
        table = _quote(mapping.table)
        tenant_column = _quote(mapping.tenant_column)
        key_column = _quote(mapping.key_column)
        revision_column = _quote(mapping.revision_column)
        with self._transaction() as connection:
            row = connection.execute(
                f"SELECT state FROM {_TABLE} "
                "WHERE definition_identity = ? AND tenant = ? AND canonical_key = ?",
                (identity, tenant, key),
            ).fetchone()
            if row is None:
                raise HostKeyRegistryError("the key has no host issuance record.")
            if row[0] != "active":
                if row[0] == "purged":
                    raise HostKeyRegistryError("a purged key cannot be retired again.")
                raise HostKeyRegistryError("the key is already retired.")
            target = connection.execute(
                f"SELECT {revision_column} FROM {table} "
                f"WHERE {tenant_column} = ? AND {key_column} = ?",
                (tenant, key),
            ).fetchone()
            if target is None or type(target[0]) is not int:
                raise HostKeyRegistryError("the mapped host key does not exist.")
            if target[0] != expected_revision:
                raise HostKeyRegistryError("the mapped host key revision is stale.")
            updated = connection.execute(
                f"UPDATE {_TABLE} SET state = 'retired' "
                "WHERE definition_identity = ? AND tenant = ? AND canonical_key = ? "
                "AND state = 'active'",
                (identity, tenant, key),
            )
            if updated.rowcount != 1:
                raise HostKeyRegistryError("the host key lifecycle state changed.")
            changed = connection.execute(
                f"UPDATE {table} SET {revision_column} = {revision_column} + 1 "
                f"WHERE {tenant_column} = ? AND {key_column} = ? AND {revision_column} = ?",
                (tenant, key, expected_revision),
            )
            if changed.rowcount != 1:
                raise HostKeyRegistryError("the mapped host key changed during retirement.")

    def purge(self, entry: KeyEntry) -> None:
        """Delete a retired target only after its mapped foreign keys are cleared.

        The tombstone remains durable after deletion. Repeating purge after that
        state is a no-op, so a later row with the same key is never retargeted.
        """
        identity, tenant, key = self._entry(entry)
        mapping = self._mappings[identity]
        table = _quote(mapping.table)
        tenant_column = _quote(mapping.tenant_column)
        key_column = _quote(mapping.key_column)
        with self._transaction() as connection:
            row = connection.execute(
                f"SELECT state FROM {_TABLE} "
                "WHERE definition_identity = ? AND tenant = ? AND canonical_key = ?",
                (identity, tenant, key),
            ).fetchone()
            if row is None:
                raise HostKeyRegistryError("the key has no host issuance record.")
            if row[0] == "active":
                raise HostKeyRegistryError("a key must be retired before it is purged.")
            if row[0] == "purged":
                return
            if row[0] != "retired":
                raise HostKeyRegistryError("the host key lifecycle state is invalid.")
            count = connection.execute(
                f"SELECT COUNT(*) FROM {table} WHERE {tenant_column} = ? AND {key_column} = ?",
                (tenant, key),
            ).fetchone()
            if count is None or int(count[0]) > 1:
                raise HostKeyRegistryError("the mapped host key is not unique.")
            if int(count[0]) == 1:
                for child_table_row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ):
                    child_table_name = str(child_table_row[0])
                    child_table = _quote(child_table_name)
                    foreign_keys = connection.execute(
                        f"PRAGMA foreign_key_list({child_table})"
                    ).fetchall()
                    references = [
                        foreign_key
                        for foreign_key in foreign_keys
                        if str(foreign_key[2]) == mapping.table
                    ]
                    for foreign_key in references:
                        foreign_key_id = int(foreign_key[0])
                        columns = [item for item in references if int(item[0]) == foreign_key_id]
                        parent_columns = tuple(str(item[4]) for item in columns)
                        if parent_columns != (
                            mapping.tenant_column,
                            mapping.key_column,
                        ):
                            continue
                        child_columns = tuple(str(item[3]) for item in columns)
                        child_predicate = " AND ".join(
                            f"{_quote(column)} = ?" for column in child_columns
                        )
                        values = (
                            (tenant, key)
                            if parent_columns == (mapping.tenant_column, mapping.key_column)
                            else (key, tenant)
                        )
                        if (
                            connection.execute(
                                f"SELECT 1 FROM {child_table} WHERE {child_predicate} LIMIT 1",
                                values,
                            ).fetchone()
                            is not None
                        ):
                            raise HostKeyRegistryError("the mapped host key is still referenced.")
                deleted = connection.execute(
                    f"DELETE FROM {table} WHERE {tenant_column} = ? AND {key_column} = ?",
                    (tenant, key),
                )
                if deleted.rowcount != 1:
                    raise HostKeyRegistryError("the mapped host key changed during purge.")
            connection.execute(
                f"UPDATE {_TABLE} SET state = 'purged' "
                "WHERE definition_identity = ? AND tenant = ? AND canonical_key = ?",
                (identity, tenant, key),
            )

    def _entry(self, entry: KeyEntry) -> tuple[str, str, str]:
        if type(entry) is not KeyEntry or entry.definition.identity not in self._mappings:
            raise HostKeyRegistryError("the key type is not registered by this host.")
        return entry.definition.identity, entry.tenant, entry.key

    def _connect(self) -> sqlite3.Connection:
        self._assert_storage_current()
        connection: sqlite3.Connection | None = None
        try:
            database_uri = f"{Path(self._storage.path).as_uri()}?mode=rw"
            connection = sqlite3.connect(database_uri, timeout=10.0, isolation_level=None, uri=True)
            connection.execute("PRAGMA foreign_keys = OFF")
            foreign_keys = connection.execute("PRAGMA foreign_keys").fetchone()
            if foreign_keys is None or int(foreign_keys[0]) != 0:
                raise HostKeyRegistryError("the host key store cannot disable cascading deletes.")
            self._assert_storage_current()
            return connection
        except HostKeyRegistryError:
            if connection is not None:
                connection.close()
            raise
        except (OSError, sqlite3.Error, StorageIdentityError):
            if connection is not None:
                connection.close()
            raise HostKeyRegistryError("the host key store is unavailable.") from None

    def _assert_storage_current(self) -> None:
        try:
            if StorageIdentity.of(Path(self._storage.path)) != self._storage:
                raise HostKeyRegistryError("the host key store file identity changed.")
        except StorageIdentityError:
            raise HostKeyRegistryError("the host key store file identity is unavailable.") from None

    def _validate_schema(self, connection: sqlite3.Connection) -> None:
        rows = connection.execute(f"PRAGMA table_info({_TABLE})").fetchall()
        actual = tuple((str(row[1]), str(row[2]).upper(), int(row[3]), int(row[5])) for row in rows)
        expected = (
            ("definition_identity", "TEXT", 1, 1),
            ("tenant", "TEXT", 1, 2),
            ("canonical_key", "TEXT", 1, 3),
            ("state", "TEXT", 1, 0),
        )
        schema = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (_TABLE,)
        ).fetchone()
        normalized = (
            "" if schema is None or schema[0] is None else " ".join(str(schema[0]).upper().split())
        )
        state_check = "CHECK (STATE IN ('ACTIVE', 'RETIRED', 'PURGED'))"
        if actual != expected or state_check not in normalized:
            raise HostKeyRegistryError("the host key store schema is incompatible.")

    @contextmanager
    def _transaction(self) -> Generator[sqlite3.Connection]:
        connection = self._connect()
        try:
            self._validate_schema(connection)
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.commit()
        except sqlite3.Error:
            if connection.in_transaction:
                connection.rollback()
            raise HostKeyRegistryError("the host key store operation failed.") from None
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise
        finally:
            connection.close()


def _quote(identifier: str) -> str:
    return f'"{identifier}"'


__all__ = ["HostKeyRegistry", "HostKeyRegistryError"]
