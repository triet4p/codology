"""Portable mapping record for one declared resource version.

``ResourceBinding`` describes the logical table/key/version/tenant/scope and
Link placement of a declared resource. It validates identifiers only: it holds
no connection, opens no file and performs no catalog or DDL check. SQLite and
other adapters use it as a low-level record and own their own physical proof.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from codology.read.query import LinkBinding

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _require_text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string.")
    return value


def _identifier(value: object, label: str) -> str:
    text = _require_text(value, label)
    if not _IDENTIFIER.fullmatch(text):
        raise ValueError(f"{label} must be a plain SQL identifier; got {text!r}.")
    return text


@dataclass(frozen=True, slots=True)
class ResourceBinding:
    """Physical placement of one declared resource version inside the session file."""

    identity: str
    version: str
    table: str
    columns: tuple[str, ...]
    key_column: str = "id"
    version_column: str = "version"
    currency: str | None = None
    tenant_column: str | None = None
    scope_column: str | None = None
    links: tuple[LinkBinding, ...] = ()

    def __post_init__(self) -> None:
        _require_text(self.identity, "ResourceBinding.identity")
        _require_text(self.version, "ResourceBinding.version")
        _identifier(self.table, "ResourceBinding.table")
        _identifier(self.key_column, "ResourceBinding.key_column")
        _identifier(self.version_column, "ResourceBinding.version_column")
        columns = tuple(self.columns)
        if not columns:
            raise ValueError("ResourceBinding.columns cannot be empty.")
        for column in columns:
            _identifier(column, "ResourceBinding.columns entry")
        if self.currency is not None:
            _require_text(self.currency, "ResourceBinding.currency")
        if self.tenant_column is not None:
            _identifier(self.tenant_column, "ResourceBinding.tenant_column")
        if self.scope_column is not None:
            _identifier(self.scope_column, "ResourceBinding.scope_column")
        links = tuple(self.links)
        seen: set[str] = set()
        for link in links:
            if link.name in seen:
                raise ValueError(f"link {link.name!r} is mapped twice on {self.identity!r}.")
            seen.add(link.name)
            _identifier(link.name, "ResourceBinding.links name")
            _identifier(link.foreign_key, "ResourceBinding.links foreign key")
        object.__setattr__(self, "columns", columns)
        object.__setattr__(self, "links", links)


__all__ = ["ResourceBinding"]
