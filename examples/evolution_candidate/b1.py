"""Procurement–Finance B1 candidate domain fixture."""

from __future__ import annotations

from pathlib import Path

from examples.atomic_approval.database import build_database as _build_database
from examples.procurement_finance.runtime import PurchaseOrder

VERSION = "1.0.0"


def build_database(path: Path) -> Path:
    """Create the B1 file-backed SQLite fixture."""
    return _build_database(path)


__all__ = ["PurchaseOrder", "VERSION", "build_database"]
