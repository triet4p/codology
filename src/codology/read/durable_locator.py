"""Host-owned durable locator records with a narrow storage port.

The records here carry exact identity and the cross-process byte encoding; no
credentials or grants are persisted. The locator is only a lookup key: a host
boundary must authenticate the resolver and reauthorize every use
independently. The SQLite file-backed store lives in
:mod:`codology.adapters.sqlite.durable_store`.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol, cast

LOCATOR_FORMAT_VERSION = 1


class DurableLocatorError(RuntimeError):
    """A durable locator cannot be safely stored or accepted."""


class LocatorCommitUnknown(DurableLocatorError):
    """The write may have committed; reconcile before retrying or releasing it."""


class LocatorScopeBlocked(LocatorCommitUnknown):
    """An earlier unresolved issuance owns this scope; reconcile it first."""


@dataclass(frozen=True, slots=True)
class LocatorTarget:
    """Exact logical target; definition version and observed state revision differ."""

    kind: str
    definition_identity: str
    definition_version: str
    host_namespace: str
    tenant: str
    canonical_key: str
    scope: str
    observed_revision: int


@dataclass(frozen=True, slots=True)
class DurableLocatorRecord:
    """Immutable record value; lifecycle is stored separately by the host."""

    record_id: str
    namespace_id: str
    issuer_id: str
    lineage: str
    audience: str
    target: LocatorTarget
    pin_reference: str | None = None
    format_version: int = LOCATOR_FORMAT_VERSION


class DurableLocatorStore(Protocol):
    """Host-level port with no database types or schema details.

    ``persist_batch`` must commit the ambiguity marker for every fresh
    operation before it attempts any record write and verify it inside the
    same write transaction that inserts records; only ``confirm_issuance``
    may clear it. If the marker cannot be written, ``persist_batch`` must
    refuse without committing a record. A crash or restart therefore never
    exposes a record without a durable marker.
    ``mark_ambiguous`` is the fallback a writer uses after losing its commit
    answer; it is not a substitute for the precommit marker.
    """

    def persist(self, record: DurableLocatorRecord, operation_id: str) -> str: ...

    def persist_batch(
        self, entries: Sequence[tuple[DurableLocatorRecord, str]]
    ) -> tuple[str, ...]: ...

    def confirm_issuance(self, entries: Sequence[tuple[DurableLocatorRecord, str]]) -> None: ...

    def mark_ambiguous(self, entries: Sequence[tuple[DurableLocatorRecord, str]]) -> None: ...

    def pending_operations(self, *, namespace_id: str) -> tuple[str, ...]: ...

    def get(self, locator: str, *, namespace_id: str, audience: str) -> DurableLocatorRecord: ...

    def revoke(self, locator: str, *, namespace_id: str) -> None: ...

    def tombstone(self, locator: str, *, namespace_id: str) -> None: ...

    def reconcile(self, operation_id: str, *, namespace_id: str) -> str | None: ...


def locator_scope_key(record: DurableLocatorRecord) -> str:
    """Return the exact no-reissue scope: lineage, pin and full target revision."""
    target = record.target
    payload = json.dumps(
        [
            record.namespace_id,
            record.lineage,
            record.pin_reference,
            target.kind,
            target.definition_identity,
            target.definition_version,
            target.host_namespace,
            target.tenant,
            target.scope,
            target.canonical_key,
            target.observed_revision,
        ],
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    return "scope-" + hashlib.sha256(payload).hexdigest()


def new_locator_record(
    *,
    namespace_id: str,
    issuer_id: str,
    lineage: str,
    audience: str,
    target: LocatorTarget,
    pin_reference: str | None = None,
) -> DurableLocatorRecord:
    """Create a host-side record with a random, non-sequential opaque locator."""
    return DurableLocatorRecord(
        record_id=secrets.token_urlsafe(32),
        namespace_id=namespace_id,
        issuer_id=issuer_id,
        lineage=lineage,
        audience=audience,
        target=target,
        pin_reference=pin_reference,
    )


def validate_locator_identifier(value: object, name: str) -> None:
    if not isinstance(value, str) or not value or len(value) > 1024:
        raise ValueError(f"invalid {name}")
    if value.strip() != value or any(ord(character) < 32 for character in value):
        raise ValueError(f"invalid {name}")


def encode_locator_record(record: DurableLocatorRecord) -> str:
    target = record.target
    return json.dumps(
        {
            "record_id": record.record_id,
            "format_version": record.format_version,
            "namespace_id": record.namespace_id,
            "issuer_id": record.issuer_id,
            "lineage": record.lineage,
            "audience": record.audience,
            "target": {
                "kind": target.kind,
                "definition_identity": target.definition_identity,
                "definition_version": target.definition_version,
                "host_namespace": target.host_namespace,
                "tenant": target.tenant,
                "canonical_key": target.canonical_key,
                "scope": target.scope,
                "observed_revision": target.observed_revision,
            },
            "pin_reference": record.pin_reference,
        },
        sort_keys=True,
        separators=(",", ":"),
    )


def decode_locator_record(payload: str, locator: str) -> DurableLocatorRecord:
    raw = json.loads(payload)
    if type(raw) is not dict:
        raise DurableLocatorError("unsupported durable locator format")
    data = cast(dict[str, object], raw)
    if type(data.get("format_version")) is not int:
        raise DurableLocatorError("unsupported durable locator format")
    if data["format_version"] != LOCATOR_FORMAT_VERSION:
        raise DurableLocatorError("unsupported durable locator format")
    if data.get("record_id") != locator or type(data.get("target")) is not dict:
        raise DurableLocatorError("durable locator refused")
    target = cast(dict[str, object], data["target"])
    return DurableLocatorRecord(
        record_id=locator,
        namespace_id=cast(str, data["namespace_id"]),
        issuer_id=cast(str, data["issuer_id"]),
        lineage=cast(str, data["lineage"]),
        audience=cast(str, data["audience"]),
        target=LocatorTarget(
            kind=cast(str, target["kind"]),
            definition_identity=cast(str, target["definition_identity"]),
            definition_version=cast(str, target["definition_version"]),
            host_namespace=cast(str, target["host_namespace"]),
            tenant=cast(str, target["tenant"]),
            canonical_key=cast(str, target["canonical_key"]),
            scope=cast(str, target["scope"]),
            observed_revision=cast(int, target["observed_revision"]),
        ),
        pin_reference=cast(str | None, data["pin_reference"]),
        format_version=cast(int, data["format_version"]),
    )


__all__ = [
    "DurableLocatorError",
    "DurableLocatorRecord",
    "DurableLocatorStore",
    "LOCATOR_FORMAT_VERSION",
    "LocatorCommitUnknown",
    "LocatorScopeBlocked",
    "LocatorTarget",
    "decode_locator_record",
    "encode_locator_record",
    "locator_scope_key",
    "new_locator_record",
    "validate_locator_identifier",
]
