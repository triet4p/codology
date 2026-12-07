"""Host-side exact resolution of durable locators under fresh authority.

A resolver authenticates its own enrollment, then validates the stored record's
integrity, lifecycle, issuer continuity, exact target, tenant/scope and
configured pin before it touches the business provider. It reads only the
projection the current live field policy still permits through the narrow exact
lookup seam, then issues a new in-process ref from that authorized row. It never
rebuilds a ref from stored bytes, retargets a record to another definition and
never falls back to a scan, ``latest`` or a default operation pin.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal, Protocol, cast, final

from codology.host.authority.resolver_trust import ResolverTrustRefused, ResolverTrustStore
from codology.host.read.authority import HostReadAuthority, HostReadSnapshot
from codology.host.read.operation_pin import (
    OperationIdentity,
    OperationPinCatalog,
    OperationPinRefused,
    VerifiedOperationPin,
    resolve_operation_pin,
)
from codology.model.snapshot import DefinitionKey
from codology.read.durable_locator import (
    DurableLocatorError,
    DurableLocatorRecord,
    DurableLocatorStore,
    LocatorTarget,
)
from codology.read.exact_read import (
    ExactReadRefused,
    ExactRowReader,
)
from codology.read.query import QueryRow, VersionedRef, issued_provenance
from codology.read.typed_object import KeyAuthority

RevisionPolicy = Literal["exact", "current"]


class ProjectedCodec(Protocol):
    """Decode one selected projection field from its stored representation."""

    def decode_value(self, name: str, physical: object) -> object: ...


class DurableResolveError(RuntimeError):
    """A durable locator cannot be resolved safely."""


class DurableResolveRefused(DurableResolveError):
    """Uniform refusal; the reason stays on the protected host side."""

    def __init__(self, reason: str = "refused") -> None:
        super().__init__("durable resolve refused")
        self.reason = reason


class DurableTargetStale(DurableResolveError):
    """An authorized target advanced past the exact revision the record pinned."""

    def __init__(self) -> None:
        super().__init__("durable target stale")


def _text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 1024:
        raise ValueError(label)
    if value.strip() != value or any(ord(character) < 32 for character in value):
        raise ValueError(label)
    return value


@dataclass(frozen=True, slots=True)
class DurableResolveResource:
    """One exact definition a resolver may return, with its host projection."""

    definition: DefinitionKey
    target: type[object]
    projection: tuple[str, ...]
    allow_current_state: bool = False

    def __post_init__(self) -> None:
        if type(self.definition) is not DefinitionKey:
            raise TypeError("definition must be a version-explicit DefinitionKey.")
        if not isinstance(cast(object, self.target), type):
            raise TypeError("target must be a declared object type.")
        if (
            getattr(self.target, "identity", None) != self.definition.identity
            or getattr(self.target, "version", None) != self.definition.version
        ):
            raise ValueError("target does not match the pinned definition.")
        projection = tuple(_text(name, "projection") for name in self.projection)
        if not projection or len(set(projection)) != len(projection):
            raise ValueError("projection must hold distinct property names.")
        properties = getattr(self.target, "properties", None)
        if not isinstance(properties, Mapping):
            raise ValueError("target must expose declared properties.")
        if any(name not in properties for name in projection):
            raise ValueError("projection names an undeclared property.")
        if not isinstance(cast(object, self.allow_current_state), bool):
            raise TypeError("allow_current_state must be a boolean.")
        object.__setattr__(self, "projection", projection)


@dataclass(frozen=True, slots=True)
class DurableResolveContract:
    """Host-fixed resolver wiring; a caller cannot replace any of it."""

    authority: HostReadAuthority
    reader: ExactRowReader
    keys: KeyAuthority
    resources: tuple[DurableResolveResource, ...]
    codec: ProjectedCodec | None = None
    operation: OperationIdentity | None = None
    pins: OperationPinCatalog | None = None

    def __post_init__(self) -> None:

        if not isinstance(cast(object, self.authority), HostReadAuthority):
            raise TypeError("authority must be a HostReadAuthority.")
        if not callable(getattr(self.reader, "read_exact", None)):
            raise TypeError("reader must implement read_exact().")
        if not callable(getattr(self.keys, "permits", None)):
            raise TypeError("keys must implement permits().")
        resources = tuple(self.resources)
        if not resources or any(
            type(resource) is not DurableResolveResource for resource in resources
        ):
            raise TypeError("resources must hold at least one DurableResolveResource.")
        keys = tuple(resource.definition for resource in resources)
        if len(set(keys)) != len(keys):
            raise ValueError("each definition may be registered once.")
        if self.codec is not None and not callable(getattr(self.codec, "decode_value", None)):
            raise TypeError("codec must decode one named field.")
        if (self.operation is None) != (self.pins is None):
            raise ValueError("an exact operation pin needs both an operation and a catalog.")
        if self.operation is not None and not isinstance(
            cast(object, self.operation), OperationIdentity
        ):
            raise TypeError("operation must be an OperationIdentity.")
        if self.pins is not None and not callable(getattr(self.pins, "find", None)):
            raise TypeError("pins must implement find().")
        object.__setattr__(self, "resources", resources)

    def resource(self, definition: DefinitionKey) -> DurableResolveResource | None:
        """Return the exact declared resource, or ``None``."""
        if type(definition) is not DefinitionKey:
            return None
        for resource in self.resources:
            if resource.definition == definition:
                return resource
        return None


@dataclass(frozen=True, slots=True)
class DurableResolvedObject:
    """An authorized exact row plus the fresh in-process ref issued from it."""

    ref: VersionedRef[object]
    definition: DefinitionKey
    key: str
    revision: int
    scope: str
    values: Mapping[str, object]

    def __post_init__(self) -> None:
        if not isinstance(cast(object, self.ref), VersionedRef):
            raise TypeError("ref must be a VersionedRef issued by the resolved row.")
        object.__setattr__(self, "values", MappingProxyType(dict(self.values)))


@final
class HostDurableLocatorResolver:
    """Resolve host-issued locators to fresh local refs under current authority."""

    def __init__(
        self,
        contract: DurableResolveContract,
        store: DurableLocatorStore,
        trust: ResolverTrustStore,
        *,
        namespace_id: str,
        host_id: str,
        resolver_credential: str,
        host_namespace: str,
        pin_reference: str | None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if not isinstance(cast(object, contract), DurableResolveContract):
            raise TypeError("contract must be a DurableResolveContract.")
        if not callable(getattr(store, "get", None)):
            raise TypeError("store must implement get().")
        if not isinstance(cast(object, trust), ResolverTrustStore):
            raise TypeError("trust must be a ResolverTrustStore.")
        for value in (namespace_id, host_id, resolver_credential, host_namespace):
            _text(value, "resolver configuration")
        if pin_reference is not None:
            _text(pin_reference, "pin_reference")
        if not callable(clock):
            raise TypeError("clock must be callable.")
        self._contract = contract
        self._store = store
        self._trust = trust
        self._namespace_id = namespace_id
        self._host_id = host_id
        self._resolver_credential = resolver_credential
        self._host_namespace = host_namespace
        self._pin_reference = pin_reference
        self._clock = clock

    @property
    def authority(self) -> HostReadAuthority:
        """The host read authority this resolver was configured with."""
        return self._contract.authority

    def resolve(
        self,
        locator: str,
        *,
        snapshot: HostReadSnapshot,
        expected_definition: DefinitionKey,
        revision: RevisionPolicy = "exact",
        verify_operation: Callable[[VerifiedOperationPin], None] | None = None,
    ) -> DurableResolvedObject:
        """Return the fresh authorized ref for one stored locator.

        ``verify_operation`` runs after the stored pin's trusted bytes and
        closure are verified and before the exact business read. It lets the
        host compare the verified operation against its real execution
        binding; any exception becomes a uniform refusal without a read.
        """
        try:
            return self._resolve(locator, snapshot, expected_definition, revision, verify_operation)
        except (DurableResolveRefused, DurableTargetStale):
            raise
        except Exception:
            raise DurableResolveRefused("unavailable") from None

    def _resolve(
        self,
        locator: object,
        snapshot: object,
        expected_definition: object,
        revision: object,
        verify_operation: object,
    ) -> DurableResolvedObject:
        if verify_operation is not None and not callable(verify_operation):
            raise DurableResolveRefused("binding")
        if verify_operation is not None and self._contract.operation is None:
            raise DurableResolveRefused("pin")
        if not isinstance(locator, str) or not locator or len(locator) > 512:
            raise DurableResolveRefused("locator")
        if not isinstance(snapshot, HostReadSnapshot):
            raise DurableResolveRefused("authority")
        if type(expected_definition) is not DefinitionKey:
            raise DurableResolveRefused("definition")
        if revision not in ("exact", "current"):
            raise DurableResolveRefused("revision")
        resource = self._contract.resource(expected_definition)
        if resource is None or snapshot.config is not self._contract.authority:
            raise DurableResolveRefused("definition")
        if revision == "current" and not resource.allow_current_state:
            raise DurableResolveRefused("revision")
        now = self._now()
        audience = self._resolver_audience(now)
        record = self._record(locator, audience)
        self._issuer_enrolled(record.issuer_id, audience, now)
        target = record.target
        if target.kind != "object" or target.host_namespace != self._host_namespace:
            raise DurableResolveRefused("target")
        if (
            target.definition_identity != resource.definition.identity
            or target.definition_version != resource.definition.version
        ):
            raise DurableResolveRefused("target")
        if record.pin_reference != self._pin_reference:
            raise DurableResolveRefused("pin")
        verified = self._verify_operation_pin(record.pin_reference)
        if verified is not None and verify_operation is not None:
            try:
                verify_operation(verified)
            except DurableResolveRefused:
                raise
            except Exception:
                raise DurableResolveRefused("binding") from None
        grant = snapshot.read_grant(resource.definition)
        policy = snapshot.query_policy(resource.definition)
        if grant is None or policy is None:
            raise DurableResolveRefused("authority")
        if target.tenant != snapshot.live.tenant or grant.tenant != target.tenant:
            raise DurableResolveRefused("tenant")
        if target.scope not in grant.scopes:
            raise DurableResolveRefused("scope")
        visible = set(policy.visible_fields("projection"))
        fields = tuple(name for name in resource.projection if name in visible)
        if fields != resource.projection:
            raise DurableResolveRefused("projection")
        try:
            key_is_active = self._contract.keys.permits(
                resource.definition, target.tenant, target.canonical_key
            )
        except Exception:
            raise DurableResolveRefused("target") from None
        if key_is_active is not True:
            raise DurableResolveRefused("target")
        row = self._read(resource.definition, target, fields)
        provenance = issued_provenance(row)
        if (
            provenance is None
            or provenance.tenant != target.tenant
            or set(provenance.scopes) != {target.scope}
            or set(row.values) - set(fields)
        ):
            raise DurableResolveRefused("scope")
        if revision == "exact" and row.instance_version != target.observed_revision:
            raise DurableTargetStale()
        values = self._values(row)
        if set(values) - set(fields):
            raise DurableResolveRefused("projection")
        return DurableResolvedObject(
            ref=row.as_ref(),
            definition=row.definition,
            key=row.key,
            revision=row.instance_version,
            scope=target.scope,
            values=values,
        )

    def _now(self) -> float:
        try:
            now = float(self._clock())
        except (TypeError, ValueError, OverflowError):
            raise DurableResolveRefused("trust") from None
        if not math.isfinite(now):
            raise DurableResolveRefused("trust")
        return now

    def _resolver_audience(self, now: float) -> str:
        try:
            return self._trust.resolver_configuration(
                self._resolver_credential,
                host_id=self._host_id,
                namespace=self._namespace_id,
                now=now,
            )
        except (ResolverTrustRefused, TypeError, ValueError):
            raise DurableResolveRefused("trust") from None

    def _record(self, locator: str, audience: str) -> DurableLocatorRecord:
        try:
            return self._store.get(locator, namespace_id=self._namespace_id, audience=audience)
        except (DurableLocatorError, TypeError, ValueError):
            raise DurableResolveRefused("record") from None

    def _issuer_enrolled(self, issuer_id: str, audience: str, now: float) -> None:
        try:
            self._trust.issuer_enrolled(
                issuer_id,
                namespace=self._namespace_id,
                audience=audience,
                now=now,
            )
        except (ResolverTrustRefused, TypeError, ValueError):
            raise DurableResolveRefused("issuer") from None

    def _verify_operation_pin(self, pin_reference: str | None) -> VerifiedOperationPin | None:
        operation = self._contract.operation
        if operation is None:
            return None
        pins = cast(OperationPinCatalog, self._contract.pins)
        try:
            return resolve_operation_pin(pin_reference, operation, pins, required=True)
        except (OperationPinRefused, TypeError, ValueError):
            raise DurableResolveRefused("pin") from None

    def _read(
        self,
        definition: DefinitionKey,
        target: LocatorTarget,
        fields: tuple[str, ...],
    ) -> QueryRow[object]:
        try:
            row = self._contract.reader.read_exact(
                definition,
                target.canonical_key,
                tenant=target.tenant,
                scope=target.scope,
                fields=fields,
            )
        except (ExactReadRefused, TypeError, ValueError):
            raise DurableResolveRefused("read") from None
        if (
            row is None
            or row.definition != definition
            or row.key != target.canonical_key
            or row.instance_version < 0
        ):
            raise DurableResolveRefused("target")
        return row

    def _values(self, row: QueryRow[object]) -> Mapping[str, object]:
        codec = self._contract.codec
        if codec is None:
            return dict(row.values)
        try:
            return {name: codec.decode_value(name, value) for name, value in row.values.items()}
        except Exception:
            raise DurableResolveRefused("projection") from None


__all__ = [
    "DurableResolveContract",
    "DurableResolveError",
    "DurableResolveRefused",
    "DurableResolveResource",
    "DurableResolvedObject",
    "DurableTargetStale",
    "HostDurableLocatorResolver",
    "ProjectedCodec",
    "RevisionPolicy",
]
