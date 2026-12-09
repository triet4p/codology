"""Physical SQLite layouts for the exact Library ``Loan`` creation fixture.

Two layouts carry the same logical ``Loan`` and its exact ``Member``: the
standard layout uses the plain table and column names, and the remapped
layout renames the loan and member tables, the owner/title foreign-key
columns and the ``status`` column. The writer consumes a layout as a proven
mapping record and never hardcodes either spelling.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _identifier(value: object, label: str) -> str:
    if type(value) is not str or not value.strip() or not _IDENTIFIER.fullmatch(value):
        raise ValueError(f"a Loan layout needs a plain {label}.")
    return value


@dataclass(frozen=True, slots=True)
class LoanLayout:
    """The physical placement of one ``Loan`` row and its ``Member`` lookup."""

    table: str
    key_column: str
    tenant_column: str
    scope_column: str
    revision_column: str
    label_column: str
    status_column: str
    owner_column: str
    title_column: str
    member_table: str
    member_key_column: str
    member_tenant_column: str
    member_scope_column: str
    member_revision_column: str

    def __post_init__(self) -> None:
        for label, name in (
            ("table", self.table),
            ("key column", self.key_column),
            ("tenant column", self.tenant_column),
            ("scope column", self.scope_column),
            ("revision column", self.revision_column),
            ("label column", self.label_column),
            ("status column", self.status_column),
            ("owner column", self.owner_column),
            ("title column", self.title_column),
            ("member table", self.member_table),
            ("member key column", self.member_key_column),
            ("member tenant column", self.member_tenant_column),
            ("member scope column", self.member_scope_column),
            ("member revision column", self.member_revision_column),
        ):
            _identifier(name, label)

    @property
    def columns(self) -> tuple[str, ...]:
        """Every physical ``Loan`` column one created row writes."""
        return (
            self.key_column,
            self.tenant_column,
            self.scope_column,
            self.label_column,
            self.status_column,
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


STANDARD_LOAN_LAYOUT = LoanLayout(
    table="lib_loans",
    key_column="id",
    tenant_column="tenant",
    scope_column="scope",
    revision_column="version",
    label_column="label",
    status_column="status",
    owner_column="member_id",
    title_column="book_id",
    member_table="lib_members",
    member_key_column="id",
    member_tenant_column="tenant",
    member_scope_column="scope",
    member_revision_column="version",
)

REMAPPED_LOAN_LAYOUT = LoanLayout(
    table="loan_record_v2",
    key_column="id",
    tenant_column="tenant",
    scope_column="scope",
    revision_column="version",
    label_column="label",
    status_column="status_value",
    owner_column="owner_ref",
    title_column="title_ref",
    member_table="member_record_v2",
    member_key_column="id",
    member_tenant_column="tenant",
    member_scope_column="scope",
    member_revision_column="version",
)


__all__ = [
    "REMAPPED_LOAN_LAYOUT",
    "STANDARD_LOAN_LAYOUT",
    "LoanLayout",
]
