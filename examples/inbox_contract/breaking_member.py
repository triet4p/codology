"""Breaking-member table, seed rows and additive canary for read hosts.

The forward migration adds only the nullable concrete column; this module
is the read lane's own fixture step: it creates the breaking member's
table with interleaved pending seed rows on an already-migrated file and
refreshes the marker DDL digest under the same mapping version. The
additive canary note sits on the anchor member's first pending row so an
explicit extended exact read can observe the new field while the baseline
projection never names it.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path
from typing import cast

from codology.adapters.sqlite.migration_support import ddl_digest, write_marker
from examples.domain_read.manifest import load_manifest
from examples.inbox_contract import contract as descriptor
from examples.inbox_contract.migration import TO_VERSION, anchor_identity, note_column


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _text(binding: Mapping[str, object], name: str) -> str:
    return cast(str, binding[name])


def _breaking_identity(domain: str) -> str:
    return descriptor.SI_ID if domain == "procurement_finance" else descriptor.BAR_ID


# Interleaved pending rows of the breaking member, in submission order. The
# instants sit between the pinned baseline rows so the extended order is a
# true interleave, not an append.
BREAKING_SEED: dict[str, tuple[tuple[str, str], ...]] = {
    "procurement_finance": (
        ("SI-1", "2026-01-01T09:02:00Z"),
        ("SI-2", "2026-01-01T09:07:00Z"),
    ),
    "library": (
        ("BA-1", "2026-01-01T09:02:00Z"),
        ("BA-2", "2026-01-01T09:07:00Z"),
    ),
}

CANARY_NOTE = {
    "procurement_finance": ("PO-1", "canary-review-note"),
    "library": ("BR-1", "canary-hold-note"),
}


def provision_breaking_member(database: Path, domain: str, layout: str) -> dict[str, object]:
    """Create the breaking member's table and seed its interleaved rows.

    Keeps the migrated mapping version and refreshes the marker DDL digest
    so the independent observer invariant (marker digest equals recomputed
    DDL digest) still holds on the extended file.
    """
    spec = load_manifest().domain(domain)
    binding = descriptor.BINDINGS["extended"][domain][layout][_breaking_identity(domain)]
    table = _text(binding, "table")
    statement = (
        f"CREATE TABLE IF NOT EXISTS {_quote(table)} ("
        f"{_quote(_text(binding, 'key'))} TEXT NOT NULL, "
        f"{_quote(_text(binding, 'revision'))} INTEGER NOT NULL, "
        f"{_quote(_text(binding, 'tenant'))} TEXT NOT NULL, "
        f"{_quote(_text(binding, 'scope'))} TEXT NOT NULL, "
        f"{_quote(_text(binding, 'status'))} TEXT NOT NULL, "
        f"{_quote(_text(binding, 'submitted_at'))} TEXT NOT NULL, "
        f"PRIMARY KEY ({_quote(_text(binding, 'tenant'))}, {_quote(_text(binding, 'key'))}))"
    )
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(statement)
        for key, submitted_at in BREAKING_SEED[domain]:
            connection.execute(
                f"INSERT OR IGNORE INTO {_quote(table)} ("
                f"{_quote(_text(binding, 'key'))}, {_quote(_text(binding, 'revision'))}, "
                f"{_quote(_text(binding, 'tenant'))}, {_quote(_text(binding, 'scope'))}, "
                f"{_quote(_text(binding, 'status'))}, {_quote(_text(binding, 'submitted_at'))}) "
                "VALUES (?, 1, ?, ?, 'PENDING_REVIEW', ?)",
                (key, spec.tenant, spec.scope, submitted_at),
            )
        connection.commit()
        write_marker(connection, TO_VERSION, ddl_digest(connection))
        connection.commit()
    return {
        "table": table,
        "keys": [key for key, _ in BREAKING_SEED[domain]],
        "mapping_revision": TO_VERSION,
    }


def seed_additive_canary(database: Path, domain: str, layout: str) -> dict[str, object]:
    """Write the canary note on the anchor member's first pending row."""
    spec = load_manifest().domain(domain)
    anchor = anchor_identity(domain)
    binding = descriptor.BINDINGS["extended"][domain][layout][anchor]
    table = _text(binding, "table")
    column = note_column(domain, layout)
    key, note = CANARY_NOTE[domain]
    with closing(sqlite3.connect(database)) as connection:
        connection.execute(
            f"UPDATE {_quote(table)} SET {_quote(column)} = ? "
            f"WHERE {_quote(_text(binding, 'key'))} = ? "
            f"AND {_quote(_text(binding, 'tenant'))} = ? "
            f"AND {_quote(_text(binding, 'scope'))} = ?",
            (note, key, spec.tenant, spec.scope),
        )
        connection.commit()
    return {"table": table, "column": column, "key": key, "note": note}


__all__ = [
    "BREAKING_SEED",
    "CANARY_NOTE",
    "provision_breaking_member",
    "seed_additive_canary",
]
