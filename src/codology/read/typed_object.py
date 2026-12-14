"""Portable typed object and logical key records.

Every handle carries a logical key bound to its definition and tenant, and a
state revision distinct from the definition version. Values are decoded
eagerly; an issued object performs no provider work, holds no grant and never
fills a missing or denied value. Seals and provenance are in-process misuse
guards, not a Python sandbox: the enforced boundary is the live grant recheck
at resolve/invoke, provider tenant/scope filtering and the database constraint
proven in the host-bound materializer.

The SQLite proof-backed materializer and read gate live in
:mod:`codology.adapters.sqlite.typed_provider`; the host composes them with the
exact sealed proof. The FIELD mapping under ``conformance`` is a fixture
utility, not part of this runtime surface.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Protocol, cast

from codology.model.snapshot import DefinitionKey
from codology.read.query import Issuance, VersionedRef

_SEAL: object = object()


class ObjectMaterializationError(ValueError):
    """A read cannot become a typed object; nothing is issued or exposed."""


@dataclass(frozen=True, slots=True)
class LogicalKey:
    """A host-issued key bound to one exact definition and one tenant."""

    definition: DefinitionKey
    tenant: str
    value: str

    def __post_init__(self) -> None:
        if type(self.definition) is not DefinitionKey:
            raise ObjectMaterializationError("a logical key needs a version-explicit definition.")
        for label, text in (("tenant", self.tenant), ("key", self.value)):
            if type(text) is not str or not text.strip():
                raise ObjectMaterializationError(f"a logical key needs a non-empty {label}.")

    def __repr__(self) -> str:
        return f"LogicalKey(definition={self.definition!r}, tenant=<redacted>, key=<redacted>)"


@dataclass(frozen=True, slots=True, eq=False)
class TypedObject[T]:
    """A sealed, immutable typed instance of one authorized read.

    The handle is a bounded working set for one request. ``ref`` is a typed
    handle back to the source row and carries no authority; resolve and invoke
    always check live authority again. The seal is a misuse guard, not a
    security boundary.
    """

    definition: DefinitionKey
    key: str
    tenant: str
    instance_version: int
    values: Mapping[str, object]
    _seal: object = field(repr=False, compare=False)
    _provenance: Issuance = field(repr=False, compare=False)
    _codec_revision: int = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._seal is not _SEAL:
            raise ObjectMaterializationError("typed objects are issued by an authorized read.")
        if type(self.definition) is not DefinitionKey:
            raise ObjectMaterializationError("a typed object needs a version-explicit definition.")
        if type(self.instance_version) is not int:
            raise ObjectMaterializationError("a typed object needs an integer state revision.")
        if type(self._codec_revision) is not int:
            raise ObjectMaterializationError("a typed object needs an integer codec revision.")
        if not isinstance(cast(object, self.values), Mapping):
            raise ObjectMaterializationError("typed values must be a mapping.")
        object.__setattr__(self, "values", MappingProxyType(dict(self.values)))

    @property
    def identity(self) -> LogicalKey:
        return LogicalKey(self.definition, self.tenant, self.key)

    @property
    def revision(self) -> int:
        """The state revision of the source row, not the definition version."""
        return self.instance_version

    @property
    def codec_revision(self) -> int:
        return self._codec_revision

    @property
    def ref(self) -> VersionedRef[T]:
        return cast(
            VersionedRef[T],
            VersionedRef.issue(
                self.definition,
                self.key,
                self.instance_version,
                provenance=self._provenance,
            ),
        )

    def __getattr__(self, name: str) -> object:
        values = object.__getattribute__(self, "values")
        if name in values:
            return values[name]
        raise AttributeError("this typed object has no such field.")

    def __dir__(self) -> list[str]:
        return sorted(
            {
                "codec_revision",
                "definition",
                "identity",
                "instance_version",
                "key",
                "ref",
                "revision",
                "tenant",
                "values",
                *self.values,
            }
        )

    def __repr__(self) -> str:
        return (
            f"TypedObject(definition={self.definition!r}, "
            f"fields={tuple(self.values)!r}, revision={self.instance_version!r})"
        )


def issue_typed_object(
    definition: DefinitionKey,
    key: str,
    tenant: str,
    revision: int,
    values: Mapping[str, object],
    provenance: Issuance,
    codec_revision: int,
) -> TypedObject[object]:
    """Apply the issuance seal to one authorized materialized row."""
    return TypedObject(definition, key, tenant, revision, values, _SEAL, provenance, codec_revision)


class KeyAuthority(Protocol):
    """Current host authority over which logical keys exist for a definition."""

    def permits(self, definition: DefinitionKey, tenant: str, key: str) -> bool: ...


@dataclass(frozen=True, slots=True)
class KeyEntry:
    """One host-issued logical key for a definition and tenant."""

    definition: DefinitionKey
    tenant: str
    key: str

    def __post_init__(self) -> None:
        _ = LogicalKey(self.definition, self.tenant, self.key)


@dataclass(frozen=True, slots=True)
class KeyLedger:
    """Immutable in-memory allowlist; durable lifecycle belongs to the host registry."""

    entries: tuple[KeyEntry, ...]
    _issued: frozenset[tuple[str, str, str]] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        entries = tuple(self.entries)
        issued: set[tuple[str, str, str]] = set()
        for entry in entries:
            if type(entry) is not KeyEntry:
                raise ObjectMaterializationError("a key ledger needs explicit key entries.")
            triple = (entry.definition.identity, entry.tenant, entry.key)
            if triple in issued:
                raise ObjectMaterializationError(
                    "a logical key is issued twice for one definition and tenant."
                )
            issued.add(triple)
        object.__setattr__(self, "entries", entries)
        object.__setattr__(self, "_issued", frozenset(issued))

    def permits(self, definition: DefinitionKey, tenant: str, key: str) -> bool:
        return (definition.identity, tenant, key) in self._issued


@dataclass(frozen=True, slots=True)
class TypedPage[T]:
    """A page of typed objects with the count and cursor of the same query."""

    objects: tuple[TypedObject[T], ...]
    count: int | None
    next_cursor: str | None


class ResolvedView(Protocol):
    """The engine-resolved shape a handler uses to materialize a typed object."""

    @property
    def definition(self) -> DefinitionKey: ...

    @property
    def key(self) -> str: ...

    @property
    def version(self) -> int: ...

    @property
    def values(self) -> Mapping[str, object]: ...

    @property
    def ref(self) -> VersionedRef[object]: ...


__all__ = [
    "KeyAuthority",
    "KeyEntry",
    "KeyLedger",
    "LogicalKey",
    "ObjectMaterializationError",
    "ResolvedView",
    "TypedObject",
    "TypedPage",
    "issue_typed_object",
]
