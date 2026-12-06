"""Checkout-free resolution of pinned revisions from an immutable artifact store.

A host keeps one exact revision pin for each pending execution. This module
resolves that pin and its root/child/effect closure from an artifact channel,
using trust anchors held outside the artifact payload. Every check finishes
before a handler is allowed to run: a missing component, wrong bytes, a changed
closure or a binding/schema/codec mismatch raises a distinct operator signal and
never selects another revision or a moving default.

The host owns DDL, data and the active binding contract. A default revision is
for new requests only; resume and replay always carry an explicit pin. Two
pinned revisions of one module cannot share a process, so the handler is routed
to an installed environment selected by the resolved revision.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final, Protocol, cast

from codology.artifacts.build import digest_path
from codology.artifacts.channel import (
    ArtifactRef,
    ArtifactUnavailable,
    ChannelError,
    ChannelPolicy,
    LatestRefused,
    PulledArtifact,
    TrustPolicy,
    TrustViolation,
    pull,
)

RESOLUTION_FORMAT: Final = "codology.revision-resolution/1"
PIN_FORMAT: Final = "codology.revision-pin/1"
_DIGEST_PATTERN: Final = re.compile(r"sha256:[0-9a-f]{64}")
_MOVING: Final = frozenset({"latest", "newest", "head", "current", "*", "any"})
_ROLES: Final = frozenset({"root", "child", "effect", "ontology"})
_PIN_KEYS: Final = frozenset({"format", "revision", "compatibility", "logic"})
_COMPONENT_KEYS: Final = frozenset({"name", "version", "role", "digest"})


class ResolutionRefusal(ValueError):
    """A pin cannot be admitted; ``code`` is a stable operator signal."""

    code: str = "resolution_refusal"

    def __init__(self, message: str, **detail: str) -> None:
        super().__init__(message)
        self.detail: Mapping[str, str] = MappingProxyType(dict(detail))

    def operator_line(self) -> str:
        """Return one redacted, byte-free line an operator can classify."""
        fields = ", ".join(f"{key}={value}" for key, value in sorted(self.detail.items()))
        return f"{self.code}: {self}" + (f" [{fields}]" if fields else "")


class MissingComponent(ResolutionRefusal):
    """A pinned root, child, effect or ontology component is absent."""

    code: str = "missing_component"

    def __init__(self, role: str, revision: str, name: str) -> None:
        self.code = f"missing_{role}"
        super().__init__(
            f"the pinned {role} {name!r} is absent from revision {revision!r}.",
            revision=revision,
            role=role,
            component=name,
        )


class WrongBytes(ResolutionRefusal):
    """Stored bytes or a pinned component digest disagree with the trust source."""

    code: str = "wrong_bytes"

    def __init__(self, revision: str, component: str, expected: str, actual: str) -> None:
        super().__init__(
            f"the bytes for {component!r} in revision {revision!r} do not match the pin.",
            revision=revision,
            component=component,
            expected=expected,
            actual=actual,
        )


class ClosureMismatch(ResolutionRefusal):
    """The stored closure is not exactly the set the pin declares."""

    code: str = "closure_mismatch"

    def __init__(self, revision: str, detail: str) -> None:
        super().__init__(
            f"the closure of revision {revision!r} does not match the pin: {detail}",
            revision=revision,
        )


class PinDrift(ResolutionRefusal):
    """The stored pin no longer agrees with the trusted revision record."""

    code: str = "pin_drift"

    def __init__(self, revision: str, axis: str, pinned: str, trusted: str) -> None:
        super().__init__(
            f"the pin for revision {revision!r} changed its {axis} contract.",
            revision=revision,
            axis=axis,
            pinned=pinned,
            trusted=trusted,
        )


class ArtifactMissing(ResolutionRefusal):
    """No admitted artifact exists for one exact reference in the pin."""

    code: str = "artifact_missing"

    def __init__(self, revision: str, component: str) -> None:
        super().__init__(
            f"the pinned artifact for {component!r} is absent from the store.",
            revision=revision,
            component=component,
        )


class MovingVersion(ResolutionRefusal):
    """A moving reference was used where an exact revision is required."""

    code: str = "moving_version"

    def __init__(self, revision: str) -> None:
        super().__init__(
            "a moving reference is not a pinned revision; resume cannot use a default.",
            revision=revision,
        )


class UnknownRevision(ResolutionRefusal):
    """The catalog has no trusted record for the exact revision."""

    code: str = "unknown_revision"

    def __init__(self, revision: str) -> None:
        super().__init__(f"no trusted record exists for revision {revision!r}.", revision=revision)


class IncompatibleBinding(ResolutionRefusal):
    """The host's active mapping, schema or codec cannot serve the pin."""

    code: str = "incompatible_binding"

    def __init__(self, revision: str, axis: str, pinned: str, active: str) -> None:
        self.code = f"incompatible_{axis}"
        super().__init__(
            f"the active {axis} does not serve revision {revision!r}.",
            revision=revision,
            axis=axis,
            pinned=pinned,
            active=active,
        )


@dataclass(frozen=True, slots=True)
class Compatibility:
    """Host-owned version facts a pinned revision must run against."""

    mapping: str
    schema: str
    codec: str

    def __post_init__(self) -> None:
        for axis in ("mapping", "schema", "codec"):
            value: object = getattr(self, axis)
            if not isinstance(value, str) or not value:
                raise ValueError(f"Compatibility.{axis} must be a non-empty string.")

    def difference(self, other: Compatibility) -> str | None:
        """Return the first axis whose exact version differs, if any."""
        for axis in ("mapping", "schema", "codec"):
            if getattr(self, axis) != getattr(other, axis):
                return axis
        return None


@dataclass(frozen=True, slots=True, order=True)
class LogicComponent:
    """One pinned root, child, effect or ontology component of a revision."""

    name: str
    version: str
    role: str
    digest: str

    def __post_init__(self) -> None:
        if not self.name or not self.version:
            raise ValueError("a logic component needs a non-empty name and version.")
        if self.role not in _ROLES:
            raise ValueError(f"unsupported logic role: {self.role}")
        if _DIGEST_PATTERN.fullmatch(self.digest) is None:
            raise ValueError("a logic component needs a SHA-256 digest.")

    @property
    def key(self) -> tuple[str, str, str, str]:
        return (self.name, self.version, self.role, self.digest)


@dataclass(frozen=True, slots=True)
class RevisionRecord:
    """External trust facts for one exact revision and its two artifacts."""

    revision: str
    wheel: ArtifactRef
    ontology: ArtifactRef
    wheel_digest: str
    ontology_digest: str
    compatibility: Compatibility
    logic: tuple[LogicComponent, ...]

    def __post_init__(self) -> None:
        if not self.revision or self.revision.casefold() in _MOVING:
            raise MovingVersion(str(self.revision))
        for digest in (self.wheel_digest, self.ontology_digest):
            if _DIGEST_PATTERN.fullmatch(digest) is None:
                raise ValueError("a revision record needs SHA-256 artifact digests.")
        if not cast(bool, self.logic) or sum(item.role == "root" for item in self.logic) != 1:
            raise ValueError("a revision record needs exactly one root logic component.")


@dataclass(frozen=True, slots=True)
class RevisionPin:
    """The exact, durable pin stored with a pending execution."""

    revision: str
    logic: tuple[LogicComponent, ...]
    compatibility: Compatibility

    def __post_init__(self) -> None:
        if not self.revision or self.revision.casefold() in _MOVING:
            raise MovingVersion(str(self.revision))
        if not isinstance(cast(object, self.logic), tuple):
            raise TypeError("RevisionPin.logic must be a tuple of LogicComponent values.")
        if not cast(bool, self.logic) or sum(item.role == "root" for item in self.logic) != 1:
            raise ValueError("a pin needs exactly one root logic component.")

    def document(self) -> dict[str, object]:
        """The exact durable form a host stores beside a pending execution."""
        return {
            "format": PIN_FORMAT,
            "revision": self.revision,
            "compatibility": {
                "mapping": self.compatibility.mapping,
                "schema": self.compatibility.schema,
                "codec": self.compatibility.codec,
            },
            "logic": [
                {
                    "name": item.name,
                    "version": item.version,
                    "role": item.role,
                    "digest": item.digest,
                }
                for item in self.logic
            ],
        }


@dataclass(frozen=True, slots=True)
class RevisionCatalog:
    """Trusted revision records plus a default used only by new requests."""

    records: tuple[RevisionRecord, ...]
    default_revision: str
    format: str = RESOLUTION_FORMAT

    def __post_init__(self) -> None:
        if self.format != RESOLUTION_FORMAT:
            raise ValueError(f"unsupported revision catalog format: {self.format}")
        seen: set[str] = set()
        for record in self.records:
            if record.revision in seen:
                raise ValueError(f"revision {record.revision!r} is listed twice")
            seen.add(record.revision)
        if self.default_revision not in seen:
            raise UnknownRevision(self.default_revision)

    def find(self, revision: str) -> RevisionRecord | None:
        """Return the trusted record for an exact revision, never a nearest one."""
        for record in self.records:
            if record.revision == revision:
                return record
        return None

    def new_request_pin(self) -> RevisionPin:
        """Build a pin for a new request only; resolve/resume never call this."""
        return self.pin_for(self.default_revision)

    def pin_for(self, revision: str) -> RevisionPin:
        """Build an explicit pin; a caller-chosen revision overrides the default."""
        if not revision or revision.casefold() in _MOVING:
            raise MovingVersion(revision)
        record = self.find(revision)
        if record is None:
            raise UnknownRevision(revision)
        return RevisionPin(record.revision, record.logic, record.compatibility)


def encode_pin(pin: RevisionPin) -> str:
    """Serialize one exact pin for durable storage beside a pending execution."""
    if not isinstance(cast(object, pin), RevisionPin):
        raise TypeError("encode_pin() expects a RevisionPin.")
    return json.dumps(pin.document(), sort_keys=True, separators=(",", ":"))


def decode_pin(payload: str) -> RevisionPin | None:
    """Read a stored pin, or return ``None`` when it is not a valid exact pin.

    A host must keep the stored row but report the refusal; returning ``None``
    never means "use the default revision".
    """
    try:
        parsed: object = json.loads(payload)
    except (TypeError, ValueError):
        return None
    if not isinstance(parsed, dict):
        return None
    document = cast(dict[str, object], parsed)
    if frozenset(document) != _PIN_KEYS or document["format"] != PIN_FORMAT:
        return None
    revision = document["revision"]
    compatibility = document["compatibility"]
    logic_payload = document["logic"]
    if not isinstance(revision, str) or not isinstance(compatibility, dict):
        return None
    axes_document = cast(dict[str, object], compatibility)
    if frozenset(axes_document) != frozenset({"mapping", "schema", "codec"}):
        return None
    axes: list[str] = []
    for axis in ("mapping", "schema", "codec"):
        value = axes_document[axis]
        if not isinstance(value, str):
            return None
        axes.append(value)
    if not isinstance(logic_payload, list):
        return None
    logic: list[LogicComponent] = []
    for raw in cast(list[object], logic_payload):
        if not isinstance(raw, dict):
            return None
        item = cast(dict[str, object], raw)
        if frozenset(item) != _COMPONENT_KEYS:
            return None
        name = item["name"]
        version = item["version"]
        role = item["role"]
        digest = item["digest"]
        if not all(isinstance(value, str) for value in (name, version, role, digest)):
            return None
        try:
            component = LogicComponent(
                *cast(tuple[str, str, str, str], (name, version, role, digest))
            )
        except (TypeError, ValueError):
            return None
        logic.append(component)
    try:
        return RevisionPin(revision, tuple(logic), Compatibility(*axes))
    except (TypeError, ValueError):
        return None


class ArtifactSource(Protocol):
    """Where exact, trust-verified artifacts are obtained."""

    def pull(self, ref: ArtifactRef) -> PulledArtifact: ...


@dataclass(frozen=True, slots=True)
class ChannelSource:
    """The artifact channel is the only production source of pinned bytes."""

    policy: ChannelPolicy
    trust: TrustPolicy

    def pull(self, ref: ArtifactRef) -> PulledArtifact:
        return pull(self.policy, self.trust, ref)


@dataclass(frozen=True, slots=True)
class ResolutionPolicy:
    """Catalog, active host contract and artifact source used for resolution."""

    catalog: RevisionCatalog
    active: Compatibility
    source: ArtifactSource


@dataclass(frozen=True, slots=True)
class ResolvedRevision:
    """A pin whose bytes and closure were verified before any handler ran."""

    pin: RevisionPin
    record: RevisionRecord
    wheel: PulledArtifact
    ontology: PulledArtifact
    verified: tuple[LogicComponent, ...]

    @property
    def revision(self) -> str:
        return self.record.revision

    @property
    def package_version(self) -> str:
        return self.wheel.ref.version

    @property
    def ontology_version(self) -> str:
        return self.ontology.ref.version

    def operator_receipt(self) -> dict[str, str]:
        """Return a redacted record of what was admitted, with no payload bytes."""
        return {
            "revision": self.revision,
            "package_version": self.package_version,
            "ontology_version": self.ontology_version,
            "wheel_digest": self.wheel.digest,
            "ontology_digest": self.ontology.digest,
            "components": ",".join(sorted(item.name for item in self.verified)),
        }


def _pull(
    source: ArtifactSource,
    ref: ArtifactRef,
    *,
    revision: str,
    component: str,
    expected_digest: str,
) -> PulledArtifact:
    try:
        artifact = source.pull(ref)
    except ArtifactUnavailable as exc:
        raise ArtifactMissing(revision, component) from exc
    except LatestRefused as exc:
        raise MovingVersion(revision) from exc
    except TrustViolation as exc:
        raise WrongBytes(revision, component, expected_digest, "<rejected>") from exc
    except ChannelError as exc:
        raise ArtifactMissing(revision, component) from exc
    actual = digest_path(artifact.path)
    if artifact.digest != expected_digest or actual != expected_digest:
        raise WrongBytes(revision, component, expected_digest, actual)
    return artifact


def _verify_closure(
    pin: RevisionPin,
    record: RevisionRecord,
    ontology: PulledArtifact,
) -> tuple[LogicComponent, ...]:
    stored = {item.name: item for item in record.logic}
    for expected in pin.logic:
        present = stored.get(expected.name)
        if present is None:
            raise MissingComponent(expected.role, record.revision, expected.name)
        if present.key != expected.key:
            raise WrongBytes(record.revision, expected.name, expected.digest, present.digest)

    pinned_names = {item.name for item in pin.logic}
    extra = sorted(set(stored) - pinned_names)
    if extra:
        raise ClosureMismatch(record.revision, f"stored but unpinned [{', '.join(extra)}]")

    observed = {(item.name, item.version, item.digest) for item in ontology.closure}
    observed_names = {item.name for item in ontology.closure}
    verified: list[LogicComponent] = []
    for expected in pin.logic:
        if expected.name not in observed_names:
            raise MissingComponent(expected.role, record.revision, expected.name)
        key = (expected.name, expected.version, expected.digest)
        if key not in observed:
            raise WrongBytes(record.revision, expected.name, expected.digest, "<not in closure>")
        verified.append(expected)
    return tuple(verified)


def resolve(policy: ResolutionPolicy, pin: RevisionPin) -> ResolvedRevision:
    """Resolve one exact pin, or fail closed before any handler is invoked."""
    if not isinstance(cast(object, policy), ResolutionPolicy):
        raise TypeError("resolve() expects a ResolutionPolicy.")
    if not isinstance(cast(object, pin), RevisionPin):
        raise TypeError("resolve() expects a RevisionPin.")

    record = policy.catalog.find(pin.revision)
    if record is None:
        raise UnknownRevision(pin.revision)

    drift = pin.compatibility.difference(record.compatibility)
    if drift is not None:
        raise PinDrift(
            record.revision,
            drift,
            getattr(pin.compatibility, drift),
            getattr(record.compatibility, drift),
        )
    incompatible = record.compatibility.difference(policy.active)
    if incompatible is not None:
        raise IncompatibleBinding(
            record.revision,
            incompatible,
            getattr(record.compatibility, incompatible),
            getattr(policy.active, incompatible),
        )

    wheel = _pull(
        policy.source,
        record.wheel,
        revision=record.revision,
        component=record.wheel.name,
        expected_digest=record.wheel_digest,
    )
    ontology = _pull(
        policy.source,
        record.ontology,
        revision=record.revision,
        component=record.ontology.name,
        expected_digest=record.ontology_digest,
    )
    verified = _verify_closure(pin, record, ontology)
    return ResolvedRevision(pin, record, wheel, ontology, verified)


def run_resolved[T](
    policy: ResolutionPolicy,
    pin: RevisionPin,
    handler: Callable[[ResolvedRevision], T],
) -> T:
    """Verify first, then invoke the handler with the resolved revision only."""
    return handler(resolve(policy, pin))


__all__ = [
    "PIN_FORMAT",
    "RESOLUTION_FORMAT",
    "ArtifactMissing",
    "ArtifactSource",
    "ChannelSource",
    "ClosureMismatch",
    "Compatibility",
    "IncompatibleBinding",
    "LogicComponent",
    "MissingComponent",
    "MovingVersion",
    "PinDrift",
    "ResolutionPolicy",
    "ResolutionRefusal",
    "ResolvedRevision",
    "RevisionCatalog",
    "RevisionPin",
    "RevisionRecord",
    "UnknownRevision",
    "WrongBytes",
    "decode_pin",
    "encode_pin",
    "resolve",
    "run_resolved",
]
