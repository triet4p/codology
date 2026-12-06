"""Issue durable locators only from rows authorized by a current host read.

One issuance request carries a host-workflow operation reference. The same
reference identifies a retry, so a retried page never mints a second locator;
a different reference is a distinct issuance operation. When a commit outcome
is uncertain the issuer records the ambiguity durably, exposes no locator, and
requires the host to reconcile the exact operation before any further issuance
for the same row scope. If the durable marker write itself fails, the issuer
keeps those operation ids unresolved in-process, exposes them through
``pending_operations()``, and still refuses every later issuance for the same
scopes until ``reconcile()`` finishes.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable, Sequence
from typing import cast, final

from codology.host.read.operation_pin import (
    OperationIdentity,
    OperationPinCatalog,
    OperationPinRefused,
    resolve_operation_pin,
)
from codology.host.read.authority import HostReadSnapshot
from codology.host.authority.resolver_trust import ResolverTrustStore
from codology.read.durable_locator import (
    DurableLocatorError,
    DurableLocatorRecord,
    DurableLocatorStore,
    LocatorCommitUnknown,
    LocatorScopeBlocked,
    LocatorTarget,
    locator_scope_key,
    new_locator_record,
)
from codology.read.query import QueryRow, is_issued_ref, issued_provenance

_MAX_OPERATION_REFERENCE = 256


class DurableLocatorIssueRefused(RuntimeError):
    """The host could not issue a durable locator for this authorized row."""

    def __init__(self) -> None:
        super().__init__("durable locator issue refused")


class DurableLocatorIssueUnknown(DurableLocatorIssueRefused):
    """The commit is unresolved; the host must reconcile before retrying."""

    def __init__(self) -> None:
        RuntimeError.__init__(self, "durable locator issue outcome unknown")


def _operation_reference(value: object) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > _MAX_OPERATION_REFERENCE
        or value != value.strip()
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)
    ):
        raise DurableLocatorError("operation reference is invalid")
    return value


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
        operation: OperationIdentity | None = None,
        pins: OperationPinCatalog | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if not callable(getattr(store, "persist_batch", None)):
            raise TypeError("store must implement persist_batch().")
        if not callable(getattr(store, "confirm_issuance", None)):
            raise TypeError("store must implement confirm_issuance().")
        if not callable(getattr(store, "mark_ambiguous", None)):
            raise TypeError("store must implement mark_ambiguous().")
        if not isinstance(cast(object, trust), ResolverTrustStore):
            raise TypeError("trust must be a ResolverTrustStore.")
        for value in (namespace_id, issuer_credential, host_namespace, lineage):
            if (
                not isinstance(cast(object, value), str)
                or not value.strip()
                or value != value.strip()
            ):
                raise ValueError("issuer configuration is invalid.")
        if not isinstance(cast(object, pin_reference), str) or not pin_reference.strip():
            raise ValueError("pin_reference must be non-empty.")
        if pin_reference != pin_reference.strip():
            raise ValueError("pin_reference must be trimmed.")
        if (operation is None) != (pins is None):
            raise ValueError("an exact operation pin needs both an operation and a catalog.")
        if operation is not None and not isinstance(
            cast(object, operation), OperationIdentity
        ):
            raise TypeError("operation must be an OperationIdentity.")
        if pins is not None and not callable(getattr(pins, "find", None)):
            raise TypeError("pins must implement find().")
        if not callable(clock):
            raise TypeError("clock must be callable.")
        self._store = store
        self._trust = trust
        self._namespace_id = namespace_id
        self._issuer_credential = issuer_credential
        self._host_namespace = host_namespace
        self._lineage = lineage
        self._pin_reference = pin_reference
        self._operation = operation
        self._pins = pins
        self._clock = clock
        self._origin_token: object | None = None
        # Defense-in-depth only: the store's precommit marker is what survives a
        # restart; this map keeps a non-conforming store from reissuing in-process.
        self._unresolved: dict[str, str] = {}

    def bind_origin(self) -> object:
        """Bind this issuer to exactly one host read toolset."""
        if self._origin_token is not None:
            raise RuntimeError("durable issuer is already bound to a read toolset.")
        self._origin_token = object()
        return self._origin_token

    def issue(
        self,
        row: QueryRow[object],
        snapshot: HostReadSnapshot,
        *,
        origin: object,
        operation_ref: str,
    ) -> str:
        """Persist and return a locator for a row emitted by its bound host read."""
        return self.issue_page(
            [row], snapshot, origin=origin, operation_ref=operation_ref
        )[0]

    def issue_page(
        self,
        rows: Sequence[QueryRow[object]],
        snapshot: HostReadSnapshot,
        *,
        origin: object,
        operation_ref: str,
    ) -> tuple[str, ...]:
        """Persist one authorized page atomically and return its locators."""
        try:
            if self._origin_token is None or origin is not self._origin_token:
                raise DurableLocatorError("origin refused")
            return self._issue_page(rows, snapshot, operation_ref)
        except DurableLocatorIssueUnknown:
            raise
        except Exception:
            raise DurableLocatorIssueRefused() from None

    def pending_operations(self) -> tuple[str, ...]:
        """Return the host operation ids still needing reconciliation."""
        durable = self._store.pending_operations(namespace_id=self._namespace_id)
        return tuple(sorted(set(durable) | set(self._unresolved)))

    def reconcile(self, operation_id: str) -> str | None:
        """Resolve one uncertain issuance; the host owns this decision."""
        locator = self._store.reconcile(operation_id, namespace_id=self._namespace_id)
        self._unresolved.pop(operation_id, None)
        return locator

    def _issue_page(
        self,
        rows: Sequence[QueryRow[object]],
        snapshot: HostReadSnapshot,
        operation_ref: object,
    ) -> tuple[str, ...]:
        if type(snapshot) is not HostReadSnapshot:
            raise DurableLocatorError("row refused")
        reference = _operation_reference(operation_ref)
        if not rows:
            return ()
        if self._operation is not None:
            self._verify_pin()
        clock_value = cast(object, self._clock())
        if not isinstance(clock_value, (int, float)) or isinstance(clock_value, bool):
            raise DurableLocatorError("issuer unavailable")
        now = float(clock_value)
        issuer_id, audience = self._trust.issuer_configuration(
            self._issuer_credential,
            namespace=self._namespace_id,
            now=float(now),
        )
        entries: list[tuple[DurableLocatorRecord, str]] = []
        for row in rows:
            tenant, scope = self._authorized_scope(row, snapshot)
            record = self._record(row, tenant, scope, issuer_id, audience)
            entries.append((record, self._operation_id(row, tenant, scope, reference)))
        unresolved = set(self._unresolved.values())
        if any(locator_scope_key(record) in unresolved for record, _ in entries):
            raise DurableLocatorIssueUnknown()
        try:
            locators = self._store.persist_batch(entries)
        except LocatorScopeBlocked:
            raise DurableLocatorIssueUnknown() from None
        except LocatorCommitUnknown:
            self._remember_unresolved(entries)
            raise DurableLocatorIssueUnknown() from None
        except Exception:
            raise DurableLocatorError("persist refused") from None
        try:
            self._store.confirm_issuance(entries)
        except Exception:
            self._remember_unresolved(entries)
            raise DurableLocatorIssueUnknown() from None
        if len(locators) != len(entries) or any(not locator for locator in locators):
            raise DurableLocatorError("store returned an invalid locator")
        return tuple(locators)

    def _verify_pin(self) -> None:
        operation = self._operation
        pins = cast(OperationPinCatalog, self._pins)
        try:
            resolve_operation_pin(self._pin_reference, operation, pins, required=True)  # type: ignore[arg-type]
        except (OperationPinRefused, TypeError, ValueError):
            raise DurableLocatorError("pin refused") from None

    def _authorized_scope(
        self, row: QueryRow[object], snapshot: HostReadSnapshot
    ) -> tuple[str, str]:
        if type(row) is not QueryRow:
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
        return provenance.tenant, scope

    def _record(
        self,
        row: QueryRow[object],
        tenant: str,
        scope: str,
        issuer_id: str,
        audience: str,
    ) -> DurableLocatorRecord:
        return new_locator_record(
            namespace_id=self._namespace_id,
            issuer_id=issuer_id,
            lineage=self._lineage,
            audience=audience,
            target=LocatorTarget(
                kind="object",
                definition_identity=row.definition.identity,
                definition_version=row.definition.version,
                host_namespace=self._host_namespace,
                tenant=tenant,
                canonical_key=row.key,
                scope=scope,
                observed_revision=row.instance_version,
            ),
            pin_reference=self._pin_reference,
        )

    def _remember_unresolved(
        self, entries: Sequence[tuple[DurableLocatorRecord, str]]
    ) -> None:
        """Defense-in-depth refusal when a store cannot confirm its marker."""
        for record, operation_id in entries:
            self._unresolved[operation_id] = locator_scope_key(record)
        try:  # noqa: SIM105 - the durable fallback is best effort by design.
            self._store.mark_ambiguous(entries)
        except Exception:
            # The durable marker could not be written. The in-memory guard above
            # still exposes the operation ids and refuses every later issuance
            # for these scopes until reconcile() resolves them.
            pass

    def _operation_id(
        self, row: QueryRow[object], tenant: str, scope: str, operation_ref: str
    ) -> str:
        # One host workflow operation reference identifies one issuance attempt.
        # A retry reuses it and reuses the committed locator; a different
        # reference is a distinct operation. An ambiguous outcome blocks every
        # reference for the same row scope until the host reconciles it.
        payload = json.dumps(
            [
                self._lineage,
                operation_ref,
                row.definition.identity,
                row.definition.version,
                tenant,
                scope,
                row.key,
                row.instance_version,
                self._pin_reference,
            ],
            separators=(",", ":"),
            ensure_ascii=True,
        ).encode("utf-8")
        return "issue-" + hashlib.sha256(payload).hexdigest()


__all__ = [
    "DurableLocatorIssueRefused",
    "DurableLocatorIssueUnknown",
    "HostDurableLocatorIssuer",
]
