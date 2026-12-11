"""Host-owned exact operation artifact pins for durable resolution.

The catalog is an independent trust boundary: callers supply only a stored pin
reference and the operation selected by the host. Artifact and dependency
bytes are hashed at resolution time, before the caller may enter a provider or
handler.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Literal, Protocol, cast

OperationKind = Literal["Function", "Action"]
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")


class OperationPinRefused(ValueError):
    """The exact host-trusted operation artifact pin is unavailable or invalid."""

    def __init__(self, reason: str) -> None:
        super().__init__("operation pin refused")
        self.reason = reason


@dataclass(frozen=True, slots=True, order=True)
class OperationIdentity:
    identity: str
    version: str
    kind: OperationKind

    def __post_init__(self) -> None:
        if not self.identity or not self.version:
            raise ValueError("operation identity and version must be non-empty")
        if self.kind not in ("Function", "Action"):
            raise ValueError("operation kind must be Function or Action")


@dataclass(frozen=True, slots=True, order=True)
class DependencyPin:
    identity: str
    version: str
    digest: str

    def __post_init__(self) -> None:
        if not self.identity or not self.version or _DIGEST.fullmatch(self.digest) is None:
            raise ValueError("dependency pins need identity, version and SHA-256 digest")


@dataclass(frozen=True, slots=True)
class TrustedOperationPin:
    """Catalog record built from host-trusted manifest and artifact evidence."""

    operation: OperationIdentity
    manifest_bytes: bytes
    manifest_digest: str
    artifact_bytes: bytes
    artifact_digest: str
    dependencies: tuple[DependencyPin, ...]
    dependency_artifacts: tuple[tuple[str, str, bytes], ...]

    def __post_init__(self) -> None:
        if not isinstance(cast(object, self.manifest_bytes), bytes) or not isinstance(
            cast(object, self.artifact_bytes), bytes
        ):
            raise TypeError("manifest and operation artifact must be bytes")
        for digest in (self.manifest_digest, self.artifact_digest):
            if _DIGEST.fullmatch(digest) is None:
                raise ValueError("trusted artifact pins need SHA-256 digests")
        if not isinstance(cast(object, self.operation), OperationIdentity):
            raise TypeError("operation must be an OperationIdentity")
        if len({(item.identity, item.version) for item in self.dependencies}) != len(
            self.dependencies
        ):
            raise ValueError("dependency closure contains duplicate identities")
        if len({(name, version) for name, version, _ in self.dependency_artifacts}) != len(
            self.dependency_artifacts
        ):
            raise ValueError("dependency artifacts contain duplicate identities")


class OperationPinCatalog(Protocol):
    """Host-owned lookup of immutable, independently trusted operation pins."""

    def find(self, pin_reference: str) -> TrustedOperationPin | None: ...


@dataclass(frozen=True, slots=True)
class VerifiedOperationPin:
    operation: OperationIdentity
    manifest_digest: str
    artifact_digest: str
    dependencies: tuple[DependencyPin, ...]


def resolve_operation_pin(
    pin_reference: str | None,
    expected_operation: OperationIdentity,
    catalog: OperationPinCatalog,
    *,
    required: bool = True,
) -> VerifiedOperationPin | None:
    """Verify trusted operation bytes and the complete dependency closure.

    ``expected_operation`` is supplied by host-resolved definition state, not
    by an untrusted transfer envelope. No default operation is consulted.
    """
    if not isinstance(cast(object, expected_operation), OperationIdentity):
        raise TypeError("expected_operation must be an OperationIdentity")
    if pin_reference is None:
        if required:
            raise OperationPinRefused("missing_pin")
        return None
    if (
        not isinstance(cast(object, pin_reference), str)
        or not pin_reference
        or len(pin_reference) > 1024
    ):
        raise OperationPinRefused("invalid_pin")
    trusted = catalog.find(pin_reference)
    if trusted is None:
        raise OperationPinRefused("missing_pin")
    if trusted.operation != expected_operation:
        raise OperationPinRefused("wrong_operation")

    manifest_digest = _digest(trusted.manifest_bytes)
    if manifest_digest != trusted.manifest_digest:
        raise OperationPinRefused("manifest_digest_mismatch")
    artifact_digest = _digest(trusted.artifact_bytes)
    if artifact_digest != trusted.artifact_digest:
        raise OperationPinRefused("artifact_digest_mismatch")
    _verify_manifest(trusted)

    actual: dict[tuple[str, str], str] = {}
    for identity, version, content in trusted.dependency_artifacts:
        if not isinstance(cast(object, content), bytes):
            raise OperationPinRefused("invalid_dependency_artifact")
        actual[(identity, version)] = _digest(content)
    expected = {(item.identity, item.version): item.digest for item in trusted.dependencies}
    if actual != expected:
        raise OperationPinRefused("dependency_closure_mismatch")
    return VerifiedOperationPin(
        operation=trusted.operation,
        manifest_digest=manifest_digest,
        artifact_digest=artifact_digest,
        dependencies=tuple(sorted(trusted.dependencies)),
    )


def _verify_manifest(pin: TrustedOperationPin) -> None:
    try:
        document = json.loads(pin.manifest_bytes)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise OperationPinRefused("invalid_manifest") from None
    if not isinstance(document, dict):
        raise OperationPinRefused("invalid_manifest")
    expected = {
        "format": "codology.operation-pin/1",
        "operation": {
            "identity": pin.operation.identity,
            "version": pin.operation.version,
            "kind": pin.operation.kind,
        },
        "artifact_digest": pin.artifact_digest,
        "dependencies": [
            {"identity": item.identity, "version": item.version, "digest": item.digest}
            for item in sorted(pin.dependencies)
        ],
    }
    if document != expected:
        raise OperationPinRefused("manifest_contract_mismatch")
    canonical = json.dumps(
        document, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("utf-8")
    if canonical != pin.manifest_bytes:
        raise OperationPinRefused("invalid_manifest")


def _digest(content: bytes) -> str:
    return "sha256:" + hashlib.sha256(content).hexdigest()


__all__ = [
    "DependencyPin",
    "OperationIdentity",
    "OperationPinCatalog",
    "OperationPinRefused",
    "TrustedOperationPin",
    "VerifiedOperationPin",
    "resolve_operation_pin",
]
