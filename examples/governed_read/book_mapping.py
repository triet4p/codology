"""Physical SQLite layouts for the exact Library ``Book`` creation fixture.

Two layouts carry the same logical ``Book``: the standard layout uses the
plain column names, and the field-remapped layout renames the table and every
physical column the creation writer touches — key, tenant, scope, revision
and ``rank``. The writer consumes a layout as a proven mapping record and
never hardcodes either spelling.
"""

from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from codology.read.mapping import ResourceBinding
from examples.governed_read.model import BOOK

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _identifier(value: object, label: str) -> str:
    if type(value) is not str or not value.strip() or not _IDENTIFIER.fullmatch(value):
        raise ValueError(f"a Book layout needs a plain {label}.")
    return value


@dataclass(frozen=True, slots=True)
class BookLayout:
    """The physical placement of one ``Book`` row inside its SQLite file."""

    table: str
    key_column: str
    tenant_column: str
    scope_column: str
    revision_column: str
    label_column: str
    rank_column: str

    def __post_init__(self) -> None:
        for label, name in (
            ("table", self.table),
            ("key column", self.key_column),
            ("tenant column", self.tenant_column),
            ("scope column", self.scope_column),
            ("revision column", self.revision_column),
            ("label column", self.label_column),
            ("rank column", self.rank_column),
        ):
            _identifier(name, label)

    @property
    def columns(self) -> tuple[str, ...]:
        """Every physical column one created row writes."""
        return (
            self.key_column,
            self.tenant_column,
            self.scope_column,
            self.label_column,
            self.rank_column,
            self.revision_column,
        )


STANDARD_BOOK_LAYOUT = BookLayout(
    table="library_books",
    key_column="id",
    tenant_column="tenant",
    scope_column="scope",
    revision_column="version",
    label_column="label",
    rank_column="rank",
)

FIELD_REMAPPED_BOOK_LAYOUT = BookLayout(
    table="library_book_record_v2",
    key_column="book_key",
    tenant_column="tenant_ref",
    scope_column="scope_ref",
    revision_column="revision_no",
    label_column="label",
    rank_column="rank_value",
)


def book_binding(layout: BookLayout) -> ResourceBinding:
    """Bind the exact ``Book`` definition to one physical layout."""
    if type(layout) is not BookLayout:
        raise ValueError("a Book binding needs an exact layout.")
    return ResourceBinding(
        BOOK.identity,
        BOOK.version,
        layout.table,
        (layout.label_column, layout.rank_column),
        key_column=layout.key_column,
        version_column=layout.revision_column,
        tenant_column=layout.tenant_column,
        scope_column=layout.scope_column,
    )


def build_book_database(path: Path, layout: BookLayout) -> Path:
    """Create one file-backed SQLite database holding only the ``Book`` table."""
    if type(layout) is not BookLayout:
        raise ValueError("a Book database needs an exact layout.")
    path.parent.mkdir(parents=True, exist_ok=True)
    columns = ", ".join(
        (
            f"{layout.key_column} TEXT NOT NULL",
            f"{layout.tenant_column} TEXT NOT NULL",
            f"{layout.scope_column} TEXT NOT NULL",
            f"{layout.label_column} TEXT NOT NULL",
            f"{layout.rank_column} INTEGER NOT NULL",
            f"{layout.revision_column} INTEGER NOT NULL",
        )
    )
    primary = f"PRIMARY KEY ({layout.tenant_column}, {layout.key_column})"
    with closing(sqlite3.connect(path)) as connection:
        connection.execute(f"CREATE TABLE {layout.table} ({columns}, {primary})")
        connection.commit()
    return path


__all__ = [
    "FIELD_REMAPPED_BOOK_LAYOUT",
    "STANDARD_BOOK_LAYOUT",
    "BookLayout",
    "book_binding",
    "build_book_database",
]
