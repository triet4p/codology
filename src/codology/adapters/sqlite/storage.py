"""Exact file and physical mapping a provider reads for one definition.

A path string is not a storage identity. Two copies of a file can carry the
same DDL while being different databases, and one file can be named through a
symlink, a hard link or a relative path. The host therefore binds a device and
inode pair obtained from the file the provider actually opens, together with
the physical table and columns the provider maps. A uniqueness proof from a
different file or a different mapping never certifies a read.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, cast

from codology.model.snapshot import DefinitionKey

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class StorageIdentityError(ValueError):
    """The storage file or mapping cannot be proven exactly; refuse the read."""


@dataclass(frozen=True, slots=True, eq=False)
class StorageIdentity:
    """One exact file: a resolved name plus its stable device and inode.

    Equality is the file identity, not the spelling of its name, so an alias
    that names the same file still matches. A copy in another file has a
    different inode even when its bytes and DDL are identical.
    """

    path: str
    device: int
    inode: int

    def __post_init__(self) -> None:
        if (
            type(self.path) is not str
            or type(self.device) is not int
            or type(self.inode) is not int
            or self.device <= 0
            or self.inode <= 0
        ):
            raise StorageIdentityError("storage identity could not be proven.")

    def __eq__(self, other: object) -> bool:
        return (
            type(other) is StorageIdentity
            and self.device == other.device
            and self.inode == other.inode
        )

    def __hash__(self) -> int:
        return hash((self.device, self.inode))

    @classmethod
    def of(cls, database: object) -> StorageIdentity:
        """Identify an existing SQLite file, failing closed when it cannot."""
        if not isinstance(database, Path):
            raise StorageIdentityError("storage identity needs a database path.")
        try:
            resolved = database.resolve()
            stat = resolved.stat()
        except (OSError, RuntimeError) as exc:
            raise StorageIdentityError("storage identity could not be proven.") from exc
        return cls(str(resolved), stat.st_dev, stat.st_ino)


@dataclass(frozen=True, slots=True)
class StorageMapping:
    """The physical table and columns a provider maps for one definition."""

    table: str
    tenant_column: str
    key_column: str
    revision_column: str

    def __post_init__(self) -> None:
        for label, name in (
            ("table", self.table),
            ("tenant column", self.tenant_column),
            ("key column", self.key_column),
            ("revision column", self.revision_column),
        ):
            if type(name) is not str or not _IDENTIFIER.fullmatch(name):
                raise StorageIdentityError(f"a storage mapping needs a plain {label}.")


@dataclass(frozen=True, slots=True)
class StorageBinding:
    """The exact file and physical mapping a provider reads for a definition."""

    identity: StorageIdentity
    mapping: StorageMapping

    def __post_init__(self) -> None:
        if type(self.identity) is not StorageIdentity or type(self.mapping) is not StorageMapping:
            raise StorageIdentityError("a storage binding needs an identity and a mapping.")


def bind_storage(
    database: object,
    *,
    table: object,
    tenant_column: object,
    key_column: object,
    revision_column: object,
) -> StorageBinding:
    """Bind one provider file to one physical mapping, or fail closed."""
    identity = StorageIdentity.of(database)
    mapping = StorageMapping(
        cast(str, table),
        cast(str, tenant_column),
        cast(str, key_column),
        cast(str, revision_column),
    )
    return StorageBinding(identity, mapping)


class StorageBoundProvider(Protocol):
    """A provider that can declare the exact storage it reads for a definition."""

    def storage_binding(self, definition: DefinitionKey) -> StorageBinding | None:
        """Return the file identity and physical mapping, or nothing when unproven."""
        ...


__all__ = [
    "StorageBinding",
    "StorageBoundProvider",
    "StorageIdentity",
    "StorageIdentityError",
    "StorageMapping",
    "bind_storage",
]
