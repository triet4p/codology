"""Narrow exact-row lookup port for durable resolution.

The ordinary read port resolves a ``VersionedRef`` issued by an authorized row.
A durable resolver holds no such ref, so this seam looks up one exact
definition/key/tenant/scope and selects only the field names the current live
policy left visible. Mapped columns outside that selection are never read, even
when the resource maps them; an ambiguity, a missing mapping or a field the
binding no longer covers refuses before any value reaches the caller.

The SQLite file-backed implementation lives in
:mod:`codology.adapters.sqlite.exact_read`; the host composes that concrete
reader at its own boundary.
"""

from __future__ import annotations

from typing import Protocol

from codology.model.snapshot import DefinitionKey
from codology.read.query import QueryRow


class ExactReadRefused(RuntimeError):
    """The exact row cannot be read safely; the reason stays on the host side."""

    def __init__(self, reason: str = "refused") -> None:
        super().__init__("exact read refused")
        self.reason = reason


class ExactRowReader(Protocol):
    """Host-fixed exact lookup port used by durable resolution."""

    def read_exact(
        self,
        definition: DefinitionKey,
        key: str,
        *,
        tenant: str,
        scope: str,
        fields: tuple[str, ...],
    ) -> QueryRow[object] | None:
        """Return the one row for this exact target, or ``None``."""
        ...


__all__ = ["ExactReadRefused", "ExactRowReader"]
