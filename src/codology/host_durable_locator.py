"""Issue durable locators only from rows authorized by a current host read."""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from typing import cast, final

from codology.durable_locator import (
    DurableLocatorError,
    DurableLocatorStore,
    LocatorTarget,
    new_locator_record,
)
from codology.host_read_authority import HostReadSnapshot
from codology.host_resolver_trust import ResolverTrustStore
from codology.query import QueryRow, issued_provenance, is_issued_ref


class DurableLocatorIssueRefused(RuntimeError):
    """The host could not issue a durable locator for this authorized row."""

    def __init__(self) -> None:
        super().__init__("durable locator issue refused")


@final
class HostDurableLocatorIssuer:
    """Host-configured issuer for persisted identities from governed read rows."""

    def __init__(
        self,
        store: DurableLocatorStore,
        trust: ResolverTrustStore,
        *,
        namespace_id: str,
        issuer_credential: str,
        host_namespace: str,
        lineage: str,
        pin_reference: str,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if not callable(getattr(store, "persist", None)):
            raise TypeError("store must implement persist().")
        if not isinstance(cast(object, trust), ResolverTrustStore):
            raise TypeError("trust must be a ResolverTrustStore.")
        for value in (namespace_id, issuer_credential, host_namespace, lineage):
            if not isinstance(value, str) or not value.strip() or value != value.strip():
                raise ValueError("issuer configuration is invalid.")
        if not isinstance(pin_reference, str) or not pin_reference.strip():
            raise ValueError("pin_reference must be non-empty.")
        if pin_reference != pin_reference.strip():
            raise ValueError("pin_reference must be trimmed.")
        if not callable(clock):
            raise TypeError("clock must be callable.")
        self._store = store
        self._trust = trust
        self._namespace_id = namespace_id
        self._issuer_credential = issuer_credential
        self._host_namespace = host_namespace
        self._lineage = lineage
        self._pin_reference = pin_reference
        self._clock = clock
        self._origin_token: object | None = None

    def bind_origin(self) -> object:
        """Bind this issuer to exactly one host read toolset."""
        if self._origin_token is not None:
            raise RuntimeError("durable issuer is already bound to a read toolset.")
        self._origin_token = object()
        return self._origin_token

    def issue(
        self, row: QueryRow[object], snapshot: HostReadSnapshot, *, origin: object
    ) -> str:
        """Persist and return a locator for a row emitted by its bound host read."""
        try:
            if self._origin_token is None or origin is not self._origin_token:
                raise DurableLocatorError("origin refused")
            locator = self._issue(row, snapshot)
        except Exception:
            raise DurableLocatorIssueRefused() from None
        return locator

    def _issue(self, row: QueryRow[object], snapshot: HostReadSnapshot) -> str:
        if type(row) is not QueryRow or type(snapshot) is not HostReadSnapshot:
            raise DurableLocatorError("row refused")
        ref = row.as_ref()
        provenance = issued_provenance(row)
        if not is_issued_ref(ref) or provenance is None:
            raise DurableLocatorError("row refused")
        grant = snapshot.read_grant(row.definition)
        if (
            grant is None
            or provenance.tenant != snapshot.live.tenant
            or grant.tenant != snapshot.live.tenant
            or not (set(provenance.scopes) & set(grant.scopes))
        ):
            raise DurableLocatorError("row refused")
        scope = min(set(provenance.scopes) & set(grant.scopes))
        now = self._clock()
        if not isinstance(now, (int, float)) or isinstance(now, bool):
            raise DurableLocatorError("issuer unavailable")
        issuer_id, audience = self._trust.issuer_configuration(
            self._issuer_credential,
            namespace=self._namespace_id,
            now=float(now),
        )
        operation_id = self._operation_id(row, provenance.tenant, scope)
        record = new_locator_record(
            namespace_id=self._namespace_id,
            issuer_id=issuer_id,
            lineage=self._lineage,
            audience=audience,
            target=LocatorTarget(
                kind="object",
                definition_identity=row.definition.identity,
                definition_version=row.definition.version,
                host_namespace=self._host_namespace,
                tenant=provenance.tenant,
                canonical_key=row.key,
                scope=scope,
                observed_revision=row.instance_version,
            ),
            pin_reference=self._pin_reference,
        )
        persisted_locator = self._store.persist(record, operation_id)
        if persisted_locator != record.record_id:
            raise DurableLocatorError("store returned a different locator")
        return persisted_locator

    def _operation_id(self, row: QueryRow[object], tenant: str, scope: str) -> str:
        # Stable for this host-configured lineage and exact row revision. If a
        # commit outcome is unknown, a retry collides rather than issuing again.
        payload = json.dumps(
            [self._lineage, row.definition.identity, row.definition.version,
             tenant, scope, row.key, row.instance_version, self._pin_reference],
            separators=(",", ":"), ensure_ascii=True,
        ).encode("utf-8")
        return "issue-" + hashlib.sha256(payload).hexdigest()


__all__ = ["DurableLocatorIssueRefused", "HostDurableLocatorIssuer"]
