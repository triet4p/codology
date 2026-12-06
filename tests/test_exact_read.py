"""Narrow exact lookup: only the requested fields, and no ambiguous target."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from codology.adapters.sqlite.exact_read import SQLiteExactReader
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.model.snapshot import DefinitionKey
from codology.read.exact_read import ExactReadRefused
from codology.read.mapping import ResourceBinding


def _reader(table: str, columns: tuple[str, ...], *rows: tuple[object, ...], path: Path):
    with sqlite3.connect(path) as connection:
        connection.execute(
            f"CREATE TABLE {table} ("
            "id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL, "
            "version INTEGER NOT NULL, label TEXT NOT NULL)"
        )
        connection.executemany(
            f"INSERT INTO {table} VALUES (?, ?, ?, ?, ?)", rows
        )
        connection.commit()
    binding = ResourceBinding(
        f"exact.{table}",
        "1.0.0",
        table,
        columns,
        tenant_column="tenant",
        scope_column="scope",
    )
    return SQLiteExactReader(SQLiteProvider(path, f"sqlite:{table}", (binding,)))


def test_exact_reader_selects_only_requested_mapped_fields(tmp_path: Path) -> None:
    reader = _reader(
        "narrow_targets",
        ("label", "phantom"),
        ("K-1", "tenant-n", "scope-n", 1, "kept"),
        path=tmp_path / "narrow.sqlite3",
    )
    definition = DefinitionKey("exact.narrow_targets", "1.0.0")

    row = reader.read_exact(
        definition, "K-1", tenant="tenant-n", scope="scope-n", fields=("label",)
    )

    assert row is not None
    assert dict(row.values) == {"label": "kept"}
    with pytest.raises(ExactReadRefused):
        reader.read_exact(
            definition, "K-1", tenant="tenant-n", scope="scope-n", fields=("phantom",)
        )


def test_exact_reader_refuses_ambiguous_tenant_and_key(tmp_path: Path) -> None:
    reader = _reader(
        "duplicate_targets",
        ("label",),
        ("K-1", "tenant-d", "scope-one", 1, "first"),
        ("K-1", "tenant-d", "scope-two", 1, "second"),
        path=tmp_path / "duplicates.sqlite3",
    )

    with pytest.raises(ExactReadRefused):
        reader.read_exact(
            DefinitionKey("exact.duplicate_targets", "1.0.0"),
            "K-1",
            tenant="tenant-d",
            scope="scope-one",
            fields=("label",),
        )
