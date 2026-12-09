"""Host-owned atomic creation of the exact Library ``Book``.

One call consumes a host admission context, revalidates it at the write
boundary, proves that the provider, this layout and the key registry all name
the same SQLite file and the same physical mapping, then commits the business
row and the active key record in a single transaction. ``issue()`` keeps its
own bootstrap contract and is never used here: a second creation of the same
key, a tombstoned key, a row without a registry record and a registry record
without a row all refuse without repair, overwrite or disclosure. Every
refusal raises the same value-free :class:`BookCreationRefused`.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import NoReturn

from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.sqlite.storage import (
    StorageIdentity,
    StorageIdentityError,
    StorageMapping,
)
from codology.host.authority.keys import HostKeyRegistry, HostKeyRegistryError
from codology.read.typed_object import KeyEntry
from examples.governed_read.book_creation_admission import (
    BookCreationAdmissionRefused,
    require_book_creation_admission,
)
from examples.governed_read.book_mapping import BookLayout
from examples.governed_read.model import BOOK

_REFUSAL = "book creation was refused."


class BookCreationRefused(Exception):
    """A uniform, value-free refusal of one ``Book`` creation write."""


class _WrongTarget(Exception):
    """The open transaction file or table does not match the proven layout."""


def _refuse() -> NoReturn:
    raise BookCreationRefused(_REFUSAL)


def _checked_key(value: object) -> str:
    if (
        type(value) is not str
        or not value
        or "*" in value
        or value != value.strip()
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)
    ):
        _refuse()
    return value


def create_book(
    *,
    admission: object,
    key: object,
    provider: SQLiteProvider,
    registry: HostKeyRegistry,
    layout: BookLayout,
) -> KeyEntry:
    """Create one admitted ``Book`` row and its active key as one commit.

    The admission context is revalidated here, at the write boundary, and the
    key, tenant, scope and initial revision it carries are the only values
    written besides the admitted ``label``/``rank``. The provider's proven
    storage binding must match ``layout`` exactly — same file, table, tenant,
    key and revision columns — and the transaction connection itself must name
    that same file and table; any drift refuses before a row lands. The row
    insert and the active registry record commit together or not at all.
    """
    try:
        context = require_book_creation_admission(admission)
    except BookCreationAdmissionRefused:
        raise BookCreationRefused(_REFUSAL) from None
    canonical_key = _checked_key(key)
    if type(layout) is not BookLayout:
        _refuse()
    binding = provider.storage_binding(BOOK)
    resource = provider.resources.get(BOOK.identity)
    try:
        identity = StorageIdentity.of(provider.database)
    except StorageIdentityError:
        raise BookCreationRefused(_REFUSAL) from None
    expected_mapping = StorageMapping(
        layout.table,
        layout.tenant_column,
        layout.key_column,
        layout.revision_column,
    )
    if (
        binding is None
        or binding.identity != identity
        or binding.mapping != expected_mapping
        or resource is None
        or resource.version != BOOK.version
        or resource.table != layout.table
        or resource.key_column != layout.key_column
        or resource.version_column != layout.revision_column
        or resource.tenant_column != layout.tenant_column
        or resource.scope_column != layout.scope_column
    ):
        _refuse()
    try:
        entry = KeyEntry(BOOK, context.tenant, canonical_key)
    except Exception:
        raise BookCreationRefused(_REFUSAL) from None

    expected_path = str(Path(provider.database).resolve())

    def write(connection: sqlite3.Connection) -> None:
        listed = connection.execute("PRAGMA database_list").fetchall()
        main_paths = [str(row[2]) for row in listed if row[1] == "main"]
        if len(main_paths) != 1 or str(Path(main_paths[0]).resolve()) != expected_path:
            raise _WrongTarget
        present = {
            str(row[1])
            for row in connection.execute(f'PRAGMA table_info("{layout.table}")').fetchall()
        }
        if any(column not in present for column in layout.columns):
            raise _WrongTarget
        columns = ", ".join(f'"{column}"' for column in layout.columns)
        placeholders = ", ".join("?" for _ in layout.columns)
        connection.execute(
            f'INSERT INTO "{layout.table}" ({columns}) VALUES ({placeholders})',
            (
                canonical_key,
                context.tenant,
                context.scope,
                context.values.label,
                context.values.rank,
                context.initial_revision,
            ),
        )

    try:
        registry.create_atomically(entry, write)
    except (HostKeyRegistryError, _WrongTarget):
        raise BookCreationRefused(_REFUSAL) from None
    return entry


__all__ = ["BookCreationRefused", "create_book"]
