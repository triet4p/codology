"""Physical SQLite layouts for the exact Library ``Reservation`` fixture.

Two layouts carry the same logical ``Reservation`` and its exact ``Member``
owner and ``Book`` target: the standard layout uses the plain table and
column names, and the field-remapped layout renames the reservation, member
and book tables and the owner/title foreign-key columns. The writer consumes
a layout as a proven mapping record and never hardcodes either spelling.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _identifier(value: object, label: str) -> str:
    if type(value) is not str or not value.strip() or not _IDENTIFIER.fullmatch(value):
        raise ValueError(f"a Reservation layout needs a plain {label}.")
    return value


@dataclass(frozen=True, slots=True)
class ReservationLayout:
    """The physical placement of one ``Reservation`` row and its lookups."""

    table: str
    key_column: str
    tenant_column: str
    scope_column: str
    revision_column: str
    label_column: str
    owner_column: str
    title_column: str
    member_table: str
    member_key_column: str
    member_tenant_column: str
    member_scope_column: str
    member_revision_column: str
    book_table: str
    book_key_column: str
    book_tenant_column: str
    book_scope_column: str
    book_revision_column: str

    def __post_init__(self) -> None:
        for label, name in (
            ("table", self.table),
            ("key column", self.key_column),
            ("tenant column", self.tenant_column),
            ("scope column", self.scope_column),
            ("revision column", self.revision_column),
            ("label column", self.label_column),
            ("owner column", self.owner_column),
            ("title column", self.title_column),
            ("member table", self.member_table),
            ("member key column", self.member_key_column),
            ("member tenant column", self.member_tenant_column),
            ("member scope column", self.member_scope_column),
            ("member revision column", self.member_revision_column),
            ("book table", self.book_table),
            ("book key column", self.book_key_column),
            ("book tenant column", self.book_tenant_column),
            ("book scope column", self.book_scope_column),
            ("book revision column", self.book_revision_column),
        ):
            _identifier(name, label)

    @property
    def columns(self) -> tuple[str, ...]:
        """Every physical ``Reservation`` column one created row writes."""
        return (
            self.key_column,
            self.tenant_column,
            self.scope_column,
            self.label_column,
            self.revision_column,
            self.owner_column,
            self.title_column,
        )

    @property
    def member_columns(self) -> tuple[str, ...]:
        """Every physical ``Member`` column the creation lookup reads."""
        return (
            self.member_key_column,
            self.member_tenant_column,
            self.member_scope_column,
            self.member_revision_column,
        )

    @property
    def book_columns(self) -> tuple[str, ...]:
        """Every physical ``Book`` column the creation lookup reads."""
        return (
            self.book_key_column,
            self.book_tenant_column,
            self.book_scope_column,
            self.book_revision_column,
        )


STANDARD_RESERVATION_LAYOUT = ReservationLayout(
    table="lib_reservations",
    key_column="id",
    tenant_column="tenant",
    scope_column="scope",
    revision_column="version",
    label_column="label",
    owner_column="member_id",
    title_column="book_id",
    member_table="lib_members",
    member_key_column="id",
    member_tenant_column="tenant",
    member_scope_column="scope",
    member_revision_column="version",
    book_table="lib_books",
    book_key_column="id",
    book_tenant_column="tenant",
    book_scope_column="scope",
    book_revision_column="version",
)

REMAPPED_RESERVATION_LAYOUT = ReservationLayout(
    table="reservation_record_v2",
    key_column="id",
    tenant_column="tenant",
    scope_column="scope",
    revision_column="version",
    label_column="label",
    owner_column="owner_ref",
    title_column="title_ref",
    member_table="member_record_v2",
    member_key_column="id",
    member_tenant_column="tenant",
    member_scope_column="scope",
    member_revision_column="version",
    book_table="book_record_v2",
    book_key_column="id",
    book_tenant_column="tenant",
    book_scope_column="scope",
    book_revision_column="version",
)


__all__ = [
    "REMAPPED_RESERVATION_LAYOUT",
    "STANDARD_RESERVATION_LAYOUT",
    "ReservationLayout",
]
