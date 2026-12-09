"""Host-owned atomic creation of the exact Library ``Loan``.

One call consumes a host admission context, revalidates it at the write
boundary, proves that the provider, this layout and the key registry all name
the same SQLite file and the same physical mapping, then commits the draft
business row and the active key record in a single transaction. Inside that
transaction the exact ``Member`` named by the admitted values must exist at
the admitted tenant and scope with an active registry record; the draft row
stores that member as its owner foreign key, the persisted draft status and
no book. ``issue()`` keeps its own bootstrap contract and is never used here:
a second creation of the same key, a tombstoned key, a row without a registry
record and a registry record without a row all refuse without repair,
overwrite or disclosure. Every refusal raises the same value-free
:class:`LoanCreationRefused`.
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
from examples.governed_read.loan_creation import LOAN_DRAFT_STATUS
from examples.governed_read.loan_creation_admission import (
    LoanCreationAdmissionRefused,
    require_loan_creation_admission,
)
from examples.governed_read.loan_mapping import LoanLayout
from examples.governed_read.model import LOAN, MEMBER

_REFUSAL = "loan creation was refused."


class LoanCreationRefused(Exception):
    """A uniform, value-free refusal of one ``Loan`` creation write."""


class _WrongTarget(Exception):
    """The open transaction file, table or member does not match the layout."""


def _refuse() -> NoReturn:
    raise LoanCreationRefused(_REFUSAL)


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


def create_loan(
    *,
    admission: object,
    key: object,
    provider: SQLiteProvider,
    registry: HostKeyRegistry,
    layout: LoanLayout,
) -> KeyEntry:
    """Create one admitted draft ``Loan`` row and its active key as one commit.

    The admission context is revalidated here, at the write boundary, and the
    key, tenant, scope and initial revision it carries are the only values
    written besides the admitted ``label``/``member``, the persisted draft
    status and a null book column. The provider's proven storage bindings for
    ``Loan`` and ``Member`` must match ``layout`` exactly — same file, tables,
    tenant, key and revision columns — and the transaction connection itself
    must name that same file and those same tables; any drift refuses before
    a row lands. The exact member row and its active registry record are
    checked on the transaction connection, so the owner foreign key, the
    draft row and the loan key record commit together or not at all.
    """
    try:
        context = require_loan_creation_admission(admission)
    except LoanCreationAdmissionRefused:
        raise LoanCreationRefused(_REFUSAL) from None
    canonical_key = _checked_key(key)
    if type(layout) is not LoanLayout:
        _refuse()
    binding = provider.storage_binding(LOAN)
    member_binding = provider.storage_binding(MEMBER)
    resource = provider.resources.get(LOAN.identity)
    member_resource = provider.resources.get(MEMBER.identity)
    try:
        identity = StorageIdentity.of(provider.database)
    except StorageIdentityError:
        raise LoanCreationRefused(_REFUSAL) from None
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
    if (
        binding is None
        or binding.identity != identity
        or binding.mapping != expected_mapping
        or member_binding is None
        or member_binding.identity != identity
        or member_binding.mapping != expected_member_mapping
        or resource is None
        or resource.version != LOAN.version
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
    ):
        _refuse()
    try:
        entry = KeyEntry(LOAN, context.tenant, canonical_key)
    except Exception:
        raise LoanCreationRefused(_REFUSAL) from None

    expected_path = str(Path(provider.database).resolve())
    member_key = context.values.member_key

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
        member_row = connection.execute(
            f'SELECT "{layout.member_scope_column}" FROM "{layout.member_table}" '
            f'WHERE "{layout.member_tenant_column}" = ? AND "{layout.member_key_column}" = ?',
            (context.tenant, member_key),
        ).fetchone()
        if member_row is None or member_row[0] != context.scope:
            raise _WrongTarget
        registry_row = connection.execute(
            f'SELECT state FROM "{ACTIVE_SET_TABLE}" '
            "WHERE definition_identity = ? AND tenant = ? AND canonical_key = ?",
            (MEMBER.identity, context.tenant, member_key),
        ).fetchone()
        if registry_row is None or registry_row[0] != "active":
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
                LOAN_DRAFT_STATUS,
                context.initial_revision,
                member_key,
                None,
            ),
        )

    try:
        registry.create_atomically(entry, write)
    except (HostKeyRegistryError, _WrongTarget, sqlite3.Error):
        raise LoanCreationRefused(_REFUSAL) from None
    return entry


__all__ = ["LoanCreationRefused", "create_loan"]
