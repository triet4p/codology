"""Host-owned atomic creation of the exact Library ``Reservation``.

One call consumes a host admission context, revalidates it at the write
boundary, requires a sealed ``Reservation.book`` write-binding proof that
still permits this provider, proves that the provider, this layout and the
key registry all name the same SQLite file and the same physical mapping,
then commits the business row and the active key record in a single
transaction. Inside that transaction the exact ``Member`` named by the
admitted values must exist at the admitted tenant and scope with an active
registry record, and when the admitted values name a ``Book`` that exact
``Book`` must likewise exist at the admitted tenant and scope with an
active registry record; the row stores the member as its owner foreign key
and the book (or ``NULL``, for the declared optional absence) as its title
foreign key. ``issue()`` keeps its own bootstrap contract and is never used
here: a second creation of the same key, a tombstoned key, a row without a
registry record and a registry record without a row all refuse without
repair, overwrite or disclosure. Every refusal raises the same value-free
:class:`ReservationCreationRefused`.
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
from codology.read.query import ACTIVE_SET_TABLE
from codology.read.typed_object import KeyEntry
from examples.governed_read.model import BOOK, MEMBER, RESERVATION
from examples.governed_read.reservation_creation_admission import (
    ReservationCreationAdmissionRefused,
    require_reservation_creation_admission,
)
from examples.governed_read.reservation_link_mapping import (
    ReservationLinkBindingRefused,
    ReservationLinkWriteProof,
)
from examples.governed_read.reservation_mapping import ReservationLayout

_REFUSAL = "reservation creation was refused."


class ReservationCreationRefused(Exception):
    """A uniform, value-free refusal of one ``Reservation`` creation write."""


class _WrongTarget(Exception):
    """The open transaction file, table or endpoint does not match the layout."""


def _refuse() -> NoReturn:
    raise ReservationCreationRefused(_REFUSAL)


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


def create_reservation(
    *,
    admission: object,
    key: object,
    provider: SQLiteProvider,
    registry: HostKeyRegistry,
    layout: ReservationLayout,
    proof: object,
) -> KeyEntry:
    """Create one admitted ``Reservation`` row and its active key as one commit.

    The admission context is revalidated here, at the write boundary, and
    the key, tenant, scope and initial revision it carries are the only
    values written besides the admitted ``label``/``member``/optional
    ``book``. The sealed proof passed in must have been issued for this
    exact layout and must still permit ``provider`` at call time, so schema
    or mapping drift after issuance refuses instead of writing through a
    stale binding. The provider's proven storage bindings for
    ``Reservation``, ``Member`` and ``Book`` must match ``layout`` exactly —
    same file, tables, tenant, key and revision columns — and the
    transaction connection itself must name that same file and those same
    tables; any drift refuses before a row lands. The exact member row (and
    the exact book row, when named) and their active registry records are
    checked on the transaction connection, so the foreign keys, the
    reservation row and the reservation key record commit together or not
    at all.
    """
    try:
        context = require_reservation_creation_admission(admission)
    except ReservationCreationAdmissionRefused:
        raise ReservationCreationRefused(_REFUSAL) from None
    canonical_key = _checked_key(key)
    if type(layout) is not ReservationLayout:
        _refuse()
    if type(proof) is not ReservationLinkWriteProof:
        _refuse()
    proof_layout = proof.layout
    if (
        proof_layout.reservation != layout
        or proof_layout.book_table != layout.book_table
        or proof_layout.book_key_column != layout.book_key_column
        or proof_layout.book_tenant_column != layout.book_tenant_column
        or proof_layout.book_scope_column != layout.book_scope_column
        or proof_layout.book_revision_column != layout.book_revision_column
    ):
        _refuse()
    try:
        proof.require_permits(provider)
    except ReservationLinkBindingRefused:
        raise ReservationCreationRefused(_REFUSAL) from None
    binding = provider.storage_binding(RESERVATION)
    member_binding = provider.storage_binding(MEMBER)
    book_binding = provider.storage_binding(BOOK)
    resource = provider.resources.get(RESERVATION.identity)
    member_resource = provider.resources.get(MEMBER.identity)
    book_resource = provider.resources.get(BOOK.identity)
    try:
        identity = StorageIdentity.of(provider.database)
    except StorageIdentityError:
        raise ReservationCreationRefused(_REFUSAL) from None
    expected_mapping = StorageMapping(
        layout.table,
        layout.tenant_column,
        layout.key_column,
        layout.revision_column,
    )
    expected_member_mapping = StorageMapping(
        layout.member_table,
        layout.member_tenant_column,
        layout.member_key_column,
        layout.member_revision_column,
    )
    expected_book_mapping = StorageMapping(
        layout.book_table,
        layout.book_tenant_column,
        layout.book_key_column,
        layout.book_revision_column,
    )
    if (
        binding is None
        or binding.identity != identity
        or binding.mapping != expected_mapping
        or member_binding is None
        or member_binding.identity != identity
        or member_binding.mapping != expected_member_mapping
        or book_binding is None
        or book_binding.identity != identity
        or book_binding.mapping != expected_book_mapping
        or resource is None
        or resource.version != RESERVATION.version
        or resource.table != layout.table
        or resource.key_column != layout.key_column
        or resource.version_column != layout.revision_column
        or resource.tenant_column != layout.tenant_column
        or resource.scope_column != layout.scope_column
        or member_resource is None
        or member_resource.version != MEMBER.version
        or member_resource.table != layout.member_table
        or member_resource.key_column != layout.member_key_column
        or member_resource.tenant_column != layout.member_tenant_column
        or member_resource.scope_column != layout.member_scope_column
        or book_resource is None
        or book_resource.version != BOOK.version
        or book_resource.table != layout.book_table
        or book_resource.key_column != layout.book_key_column
        or book_resource.tenant_column != layout.book_tenant_column
        or book_resource.scope_column != layout.book_scope_column
    ):
        _refuse()
    try:
        entry = KeyEntry(RESERVATION, context.tenant, canonical_key)
    except Exception:
        raise ReservationCreationRefused(_REFUSAL) from None

    expected_path = str(Path(provider.database).resolve())
    member_key = context.values.member_key
    book_key = context.values.book_key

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
        member_present = {
            str(row[1])
            for row in connection.execute(f'PRAGMA table_info("{layout.member_table}")').fetchall()
        }
        if any(column not in member_present for column in layout.member_columns):
            raise _WrongTarget
        book_present = {
            str(row[1])
            for row in connection.execute(f'PRAGMA table_info("{layout.book_table}")').fetchall()
        }
        if any(column not in book_present for column in layout.book_columns):
            raise _WrongTarget
        member_row = connection.execute(
            f'SELECT "{layout.member_scope_column}" FROM "{layout.member_table}" '
            f'WHERE "{layout.member_tenant_column}" = ? AND "{layout.member_key_column}" = ?',
            (context.tenant, member_key),
        ).fetchone()
        if member_row is None or member_row[0] != context.scope:
            raise _WrongTarget
        member_registry = connection.execute(
            f'SELECT state FROM "{ACTIVE_SET_TABLE}" '
            "WHERE definition_identity = ? AND tenant = ? AND canonical_key = ?",
            (MEMBER.identity, context.tenant, member_key),
        ).fetchone()
        if member_registry is None or member_registry[0] != "active":
            raise _WrongTarget
        if book_key is not None:
            book_row = connection.execute(
                f'SELECT "{layout.book_scope_column}" FROM "{layout.book_table}" '
                f'WHERE "{layout.book_tenant_column}" = ? AND "{layout.book_key_column}" = ?',
                (context.tenant, book_key),
            ).fetchone()
            if book_row is None or book_row[0] != context.scope:
                raise _WrongTarget
            book_registry = connection.execute(
                f'SELECT state FROM "{ACTIVE_SET_TABLE}" '
                "WHERE definition_identity = ? AND tenant = ? AND canonical_key = ?",
                (BOOK.identity, context.tenant, book_key),
            ).fetchone()
            if book_registry is None or book_registry[0] != "active":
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
                context.initial_revision,
                member_key,
                book_key,
            ),
        )

    try:
        registry.create_atomically(entry, write)
    except (HostKeyRegistryError, _WrongTarget, sqlite3.Error):
        raise ReservationCreationRefused(_REFUSAL) from None
    return entry


__all__ = ["ReservationCreationRefused", "create_reservation"]
