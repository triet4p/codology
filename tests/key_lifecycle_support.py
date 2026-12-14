"""Shared narrowing of an example host's key authority to its lifecycle registry."""

from __future__ import annotations

from codology.host.authority.keys import HostKeyRegistry


def lifecycle_registry(keys: object) -> HostKeyRegistry:
    """Return the SQLite lifecycle registry behind a host's key authority."""
    if not isinstance(keys, HostKeyRegistry):
        raise TypeError("this host carries no SQLite key lifecycle registry.")
    return keys
