"""Physical SQLite layouts for the exact Library ``Member`` creation fixture.

The two layouts are the governed-read library spellings the read/write
bindings already lock: the standard layout places ``Member`` rows in
``lib_members`` and the field-remapped layout renames only the table to
``member_record_v2``, keeping the key, tenant, scope, label and revision
column spellings unchanged (the renamed foreign-key and status columns live
on ``Loan``/``Reservation`` rows, which member creation never touches). The
writer consumes a layout as a proven mapping record and never hardcodes
either spelling.
"""

from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from codology.read.mapping import ResourceBinding
from examples.governed_read.model import MEMBER

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _identifier(value: object, label: str) -> str:
    if type(value) is not str or not value.strip() or not _IDENTIFIER.fullmatch(value):
        raise ValueError(f"a Member layout needs a plain {label}.")
    return value


@dataclass(frozen=True, slots=True)
class MemberLayout:
    """The physical placement of one ``Member`` row inside its SQLite file."""

    table: str
    key_column: str
    tenant_column: str
    scope_column: str
    revision_column: str
    label_column: str

    def __post_init__(self) -> None:
        for label, name in (
            ("table", self.table),
            ("key column", self.key_column),
            ("tenant column", self.tenant_column),
            ("scope column", self.scope_column),
            ("revision column", self.revision_column),
            ("label column", self.label_column),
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
            self.revision_column,
        )


STANDARD_MEMBER_LAYOUT = MemberLayout(
    table="lib_members",
    key_column="id",
    tenant_column="tenant",
    scope_column="scope",
    revision_column="version",
    label_column="label",
)

FIELD_REMAPPED_MEMBER_LAYOUT = MemberLayout(
    table="member_record_v2",
    key_column="id",
    tenant_column="tenant",
    scope_column="scope",
    revision_column="version",
    label_column="label",
)


def member_binding(layout: MemberLayout) -> ResourceBinding:
    """Bind the exact ``Member`` definition to one physical layout."""
    if type(layout) is not MemberLayout:
        raise ValueError("a Member binding needs an exact layout.")
    return ResourceBinding(
        MEMBER.identity,
        MEMBER.version,
        layout.table,
        (layout.label_column,),
        key_column=layout.key_column,
        version_column=layout.revision_column,
        tenant_column=layout.tenant_column,
        scope_column=layout.scope_column,
    )


def build_member_database(path: Path, layout: MemberLayout) -> Path:
    """Create one file-backed SQLite database holding only the ``Member`` table."""
    if type(layout) is not MemberLayout:
        raise ValueError("a Member database needs an exact layout.")
    path.parent.mkdir(parents=True, exist_ok=True)
    columns = ", ".join(
        (
            f"{layout.key_column} TEXT NOT NULL",
            f"{layout.tenant_column} TEXT NOT NULL",
            f"{layout.scope_column} TEXT NOT NULL",
            f"{layout.label_column} TEXT NOT NULL",
            f"{layout.revision_column} INTEGER NOT NULL",
        )
    )
    primary = f"PRIMARY KEY ({layout.tenant_column}, {layout.key_column})"
    with closing(sqlite3.connect(path)) as connection:
        connection.execute(f"CREATE TABLE {layout.table} ({columns}, {primary})")
        connection.commit()
    return path


__all__ = [
    "FIELD_REMAPPED_MEMBER_LAYOUT",
    "STANDARD_MEMBER_LAYOUT",
    "MemberLayout",
    "build_member_database",
    "member_binding",
]
