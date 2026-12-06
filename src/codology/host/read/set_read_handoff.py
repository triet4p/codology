"""Concrete row/ref handoff for one admitted global read.

The host binds typed schemas, value codecs, key authority, proven uniqueness
proofs and the narrow exact lookup seam. Materialization accepts only rows
issued by the execution provider and only the projection the live host policy
still permits; a ref is always derived from the concrete row, never from caller
fields. Resolution re-reads that exact row under a fresh authority snapshot and
issues a new in-process ref from it. Nothing here creates a durable locator,
fetches a missing value lazily or refreshes stale state.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Protocol, cast, final

from codology.adapters.sqlite.typed_provider import (
    KeyUniquenessProof,
    ObjectMaterializer,
)
from codology.adapters.value_codec import ValueCodec
from codology.errors import CodologyError, ErrorCode, ErrorPhase
from codology.host.read.authority import HostReadSnapshot
from codology.model.snapshot import DefinitionKey
from codology.read.exact_read import ExactRowReader
from codology.read.query import (
    Issuance,
    QueryPage,
    QueryRow,
    VersionedRef,
    is_issued_ref,
    issued_provenance,
)
from codology.read.schema import LogicalSchema
from codology.read.set_read_compare import require_canonical_key
from codology.read.set_read_contract import AdmittedMember, AdmittedSetRead
from codology.read.typed_object import (
    KeyAuthority,
    ObjectMaterializationError,
    TypedObject,
)
from codology.host.read.set_read_gate import SetReadHost


def _denied() -> CodologyError:
    return CodologyError(ErrorCode.DENIED, ErrorPhase.PREFLIGHT)


class ProjectedHandoffCodec(Protocol):
    """Decode one exact-row field from its host storage representation."""

    def decode_value(self, name: str, physical: object) -> object: ...


def _read_denied() -> CodologyError:
    return CodologyError(ErrorCode.DENIED, ErrorPhase.READ)


def _invalid() -> CodologyError:
    return CodologyError(ErrorCode.INVALID_INPUT, ErrorPhase.PREFLIGHT)


def _unsupported() -> CodologyError:
    return CodologyError(ErrorCode.UNSUPPORTED, ErrorPhase.PREFLIGHT)


def _unavailable() -> CodologyError:
    return CodologyError(ErrorCode.UNAVAILABLE, ErrorPhase.READ)


def _stale() -> CodologyError:
    return CodologyError(ErrorCode.CONFLICT, ErrorPhase.READ)


@dataclass(frozen=True, slots=True)
class HandoffResource:
    """One concrete member's typed shape, host codec and narrow exact lookup."""

    definition: DefinitionKey
    schema: LogicalSchema
    projection: tuple[str, ...]
    codec: ValueCodec
    reader: ExactRowReader
    decoder: ProjectedHandoffCodec | None = None

    def __post_init__(self) -> None:
        if type(self.definition) is not DefinitionKey:
            raise TypeError("definition must be a version-explicit DefinitionKey.")
        if self.decoder is not None and not callable(getattr(self.decoder, "decode_value", None)):
            raise TypeError("decoder must decode one named projection value.")
        if type(self.schema) is not LogicalSchema or self.schema.definition != self.definition:
            raise ValueError("schema must describe the exact resource definition.")
        if type(self.codec) is not ValueCodec or self.codec.definition != self.definition:
            raise ValueError("codec must bind the exact resource definition.")
        if not callable(getattr(self.reader, "read_exact", None)):
            raise TypeError("reader must implement the S13 exact lookup seam.")
        projection = tuple(self.projection)
        if not projection or len(set(projection)) != len(projection):
            raise ValueError("projection must hold distinct declared fields.")
        for name in projection:
            if (
                type(name) is not str
                or not name
                or name not in self.schema.fields
                or name not in self.codec.fields
            ):
                raise ValueError("projection names a field without an exact typed binding.")
        object.__setattr__(self, "projection", projection)


@dataclass(frozen=True, slots=True)
class HandoffBinding:
    """Immutable host wiring shared by every handoff on one deployment."""

    resources: tuple[HandoffResource, ...]
    keys: KeyAuthority
    proofs: tuple[KeyUniquenessProof, ...]

    def __post_init__(self) -> None:
        resources = tuple(self.resources)
        if not resources or any(type(resource) is not HandoffResource for resource in resources):
            raise ValueError("resources must hold at least one typed resource.")
        definitions = tuple(resource.definition for resource in resources)
        if len(set(definitions)) != len(definitions):
            raise ValueError("each definition may be bound once.")
        if not callable(getattr(self.keys, "permits", None)):
            raise TypeError("keys must implement the host key authority seam.")
        proofs = tuple(self.proofs)
        if not proofs or any(type(proof) is not KeyUniquenessProof for proof in proofs):
            raise ValueError("proofs must hold storage-inspected uniqueness proofs.")
        covered = frozenset(proof.definition for proof in proofs)
        if any(definition not in covered for definition in definitions):
            raise ValueError("a typed resource has no proven unique key constraint.")
        object.__setattr__(self, "resources", resources)
        object.__setattr__(self, "proofs", proofs)

    def resource(self, definition: object) -> HandoffResource | None:
        """Return the exact bound resource, or ``None``."""
        if type(definition) is not DefinitionKey:
            return None
        for resource in self.resources:
            if resource.definition == definition:
                return resource
        return None


@dataclass(frozen=True, slots=True)
class _LiveFieldAuthority:
    """Field authority read from one live host snapshot, never from a caller."""

    snapshot: HostReadSnapshot

    def permits(self, definition: DefinitionKey, name: str) -> bool:
        if type(definition) is not DefinitionKey or type(name) is not str:
            return False
        try:
            policy = self.snapshot.query_policy(definition)
            return policy is not None and name in policy.visible_fields("projection")
        except Exception:
            return False


@dataclass(frozen=True, slots=True)
class HandoffPage:
    """Only the authorized typed projection of one admitted page."""

    objects: tuple[TypedObject[object], ...]
    count: int | None
    next_cursor: str | None
    admission: str

    def __post_init__(self) -> None:
        objects = tuple(self.objects)
        if any(type(obj) is not TypedObject for obj in objects):
            raise TypeError("objects must hold issued typed objects.")
        object.__setattr__(self, "objects", objects)


@dataclass(frozen=True, slots=True)
class ResolvedHandoff:
    """An exact row re-read under live authority and its freshly issued ref."""

    definition: DefinitionKey
    tenant: str
    scope: str
    key: str
    revision: int
    values: Mapping[str, object]
    ref: VersionedRef[object]

    def __post_init__(self) -> None:
        if type(self.definition) is not DefinitionKey:
            raise TypeError("definition must be a version-explicit DefinitionKey.")
        if not self.tenant or not self.scope:
            raise ValueError("a resolved handoff needs its live tenant and scope.")
        if type(self.revision) is not int or self.revision < 0:
            raise ValueError("revision must be a non-negative state revision.")
        seal = issued_provenance(self.ref)
        if (
            not is_issued_ref(self.ref)
            or not isinstance(seal, Issuance)
            or self.ref.definition != self.definition
            or self.ref.key != self.key
            or self.ref.instance_version != self.revision
            or seal.tenant != self.tenant
            or tuple(seal.scopes) != (self.scope,)
        ):
            raise ValueError("the ref must be issued by the resolved concrete row.")
        object.__setattr__(self, "values", MappingProxyType(dict(self.values)))


@final
class SetReadHandoff:
    """Host-bound bridge from admitted concrete rows to typed refs and exact resolve."""

    __slots__ = ("_host", "_binding")

    def __init__(self, host: SetReadHost, binding: HandoffBinding) -> None:
        if not isinstance(cast(object, host), SetReadHost):
            raise TypeError("host must be a bound SetReadHost.")
        if type(binding) is not HandoffBinding:
            raise TypeError("binding must be a Host-bound HandoffBinding.")
        self._host = host
        self._binding = binding

    @property
    def binding(self) -> HandoffBinding:
        return self._binding

    def _snapshot(self) -> HostReadSnapshot:
        try:
            snapshot = self._host.snapshot({})
        except Exception:
            raise _denied() from None
        return snapshot

    @staticmethod
    def _decode(resource: HandoffResource, name: str, physical: object) -> object:
        decoder = resource.decoder
        if decoder is not None:
            return decoder.decode_value(name, physical)
        return resource.codec.decode_value(name, physical)

    def _materializer(self, snapshot: HostReadSnapshot) -> ObjectMaterializer:
        return ObjectMaterializer(
            tuple(resource.codec for resource in self._binding.resources),
            self._binding.keys,
            authority=_LiveFieldAuthority(snapshot),
            proofs=self._binding.proofs,
        )

    def materialize(self, admitted: object, page: object) -> HandoffPage:
        """Materialize the whole admitted page, or refuse it without a partial page."""
        if not isinstance(admitted, AdmittedSetRead) or not isinstance(page, QueryPage):
            raise _invalid()
        typed_page = cast(QueryPage[object], page)
        members: dict[DefinitionKey, AdmittedMember] = {
            member.definition: member for member in admitted.members
        }
        snapshot = self._snapshot()
        principal = snapshot.principal(tuple(members))
        if (
            principal is None
            or principal.identity != admitted.principal
            or principal.tenant != admitted.tenant
            or principal.tenant != snapshot.live.tenant
        ):
            raise _denied()
        materializer = self._materializer(snapshot)
        prepared: list[TypedObject[object]] = []
        try:
            for row in typed_page.rows:
                if type(row) is not QueryRow:
                    raise _denied()
                member = members.get(row.definition)
                resource = self._binding.resource(row.definition)
                if member is None or resource is None:
                    raise _denied()
                if set(resource.projection) != set(admitted.request.projection):
                    raise _unsupported()
                seal = issued_provenance(row)
                if (
                    not isinstance(seal, Issuance)
                    or seal.tenant != member.tenant
                    or seal.tenant != snapshot.live.tenant
                    or len(seal.scopes) != 1
                    or seal.scopes[0] not in member.scopes
                ):
                    raise _denied()
                if set(row.values) != set(resource.projection):
                    raise _denied()
                key = require_canonical_key(row.key)
                revision = row.instance_version
                if type(revision) is not int or revision < 0:
                    raise _denied()
                typed = materializer.from_row(row, tenant=member.tenant)
                if (
                    typed.definition != row.definition
                    or typed.key != key
                    or typed.revision != revision
                    or set(typed.values) != set(resource.projection)
                ):
                    raise _denied()
                prepared.append(typed)
        except CodologyError:
            raise
        except (ObjectMaterializationError, TypeError, ValueError, KeyError):
            raise _denied() from None
        return HandoffPage(tuple(prepared), page.count, page.next_cursor, admitted.revision)

    def resolve(self, ref: object, *, expected_definition: DefinitionKey) -> ResolvedHandoff:
        """Resolve an issued ref by one exact live read; never retarget or refresh."""
        if type(expected_definition) is not DefinitionKey:
            raise _invalid()
        resource = self._binding.resource(expected_definition)
        if resource is None:
            raise _unsupported()
        if not is_issued_ref(ref):
            raise _denied()
        typed_ref = cast(VersionedRef[object], ref)
        if typed_ref.definition != expected_definition:
            raise _denied()
        seal = issued_provenance(typed_ref)
        if not isinstance(seal, Issuance):
            raise _denied()
        try:
            key = require_canonical_key(typed_ref.key)
        except ValueError:
            raise _denied() from None
        revision = typed_ref.instance_version
        if type(revision) is not int or revision < 0:
            raise _denied()

        snapshot = self._snapshot()
        grant = snapshot.read_grant(expected_definition)
        policy = snapshot.query_policy(expected_definition)
        principal = snapshot.principal((expected_definition,))
        if grant is None or policy is None or principal is None:
            raise _read_denied()
        if not set(resource.projection) <= set(policy.visible_fields("projection")):
            raise _read_denied()
        if (
            principal.tenant != seal.tenant
            or snapshot.live.tenant != seal.tenant
            or grant.tenant != seal.tenant
            or len(seal.scopes) != 1
            or seal.scopes[0] not in grant.scopes
        ):
            raise _read_denied()
        scope = seal.scopes[0]
        fields = tuple(resource.codec.columns[name] for name in resource.projection)
        try:
            row = resource.reader.read_exact(
                expected_definition,
                key,
                tenant=seal.tenant,
                scope=scope,
                fields=fields,
            )
        except Exception:
            raise _unavailable() from None
        if (
            row is None
            or row.definition != expected_definition
            or row.key != key
            or type(row.instance_version) is not int
        ):
            raise _read_denied()
        row_seal = issued_provenance(row)
        if (
            not isinstance(row_seal, Issuance)
            or row_seal.tenant != seal.tenant
            or tuple(row_seal.scopes) != (scope,)
            or set(row.values) != set(fields)
        ):
            raise _read_denied()
        if row.instance_version != revision:
            raise _stale()
        try:
            values = {
                name: self._decode(resource, name, row.values[resource.codec.columns[name]])
                for name in resource.projection
            }
            logical = QueryRow.issue(
                row.definition,
                row.key,
                row.instance_version,
                values,
                provenance=row_seal,
            )
            typed = self._materializer(snapshot).from_row(logical, tenant=seal.tenant)
        except (ObjectMaterializationError, TypeError, ValueError, KeyError):
            raise _read_denied() from None
        return ResolvedHandoff(
            definition=expected_definition,
            tenant=seal.tenant,
            scope=scope,
            key=key,
            revision=row.instance_version,
            values=typed.values,
            ref=typed.ref,
        )


__all__ = [
    "HandoffBinding",
    "HandoffPage",
    "HandoffResource",
    "ResolvedHandoff",
    "SetReadHandoff",
]
