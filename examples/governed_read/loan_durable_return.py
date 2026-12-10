"""Durable locator issuance and return for one exact Library ``Loan``.

This is the host side of a return that outlives the session which read the
loan. The consumer carries only the opaque locator across a restart or to
another enrolled host in the same namespace and trust. Nothing here mints a
replacement locator, falls back to another store, or accepts a caller-built
ref: the generic durable issuer persists a record only for a loan read under
live read authority, and the generic resolver re-authenticates enrollment,
integrity, issuer continuity, the exact ``Loan`` target, tenant, scope, the
observed exact revision and the stored operation pin before it reads the
business row. Only then does a fresh local ref reach the reviewed
``ReturnLoan`` gate, which re-decides invoke, read and field-write authority
live, at registration and again immediately before commit.

The operation pin binds the exact ``ReturnLoan`` action revision and the
``Loan`` declaration it reads and writes. The resolver verifies the pin
against the loaded declarations before the business read; a missing, wrong
or mismatched pin refuses before dispatch.

This door is also a business-audit seam. A refusal raised while the live
snapshot, enrollment, pin, exact target or revision is being checked — before
dispatch ever reaches the return gate — records one best-effort ``DENIED``
attempt fact; a verified resolution records one mandatory ``ALLOW``/``STARTED``
fact before dispatch, so the dispatch that follows is never unaudited at this
door and a sink that cannot accept the fact fails closed instead. Facts carry
only the allowlisted actor, tenant, scopes, exact pinned definition and
policy revision: never the locator, the request key, a field value or a
physical mapping. A request key already committed in the ledger is a replay
and records nothing at this door, matching the engine's deduplication.
"""

from __future__ import annotations

import hashlib
import inspect
import sqlite3
import time
import uuid
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import cast

from codology.actions.audit import (
    AuditSinkUnavailable,
    new_audit_fact,
    record_denied_attempt,
    record_mandatory_attempt,
)
from codology.actions.ledger import RequestScope
from codology.actions.results import ActionResult
from codology.adapters.sqlite.audit import recorder_for_provider
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.sqlite.typed_provider import TypedProvider
from codology.adapters.value_codec import (
    CODEC_REVISION,
    FieldCodec,
    LogicalType,
    StorageProfile,
    ValueCodec,
)
from codology.host.authority.keys import HostKeyRegistry
from codology.host.authority.policy import HostPolicyAuthority
from codology.host.authority.principal import PrincipalBoundary
from codology.host.authority.resolver_trust import ResolverTrustStore
from codology.host.authority.session import HostSession, SessionGrantSet
from codology.host.read.authority import HostReadAuthority, HostReadResource
from codology.host.read.durable_issuer import (
    DurableLocatorIssueRefused,
    HostDurableLocatorIssuer,
)
from codology.host.read.durable_resolver import (
    DurableResolveContract,
    DurableResolveRefused,
    DurableResolveResource,
    HostDurableLocatorResolver,
)
from codology.host.read.operation_pin import (
    OperationIdentity,
    OperationPinCatalog,
    VerifiedOperationPin,
)
from codology.model.linking import LinkedDeclarations
from codology.model.snapshot import DefinitionKey
from codology.read.durable_locator import DurableLocatorStore
from codology.read.exact_read import ExactReadRefused
from codology.read.query import OrderBy, QueryRow, issue_provenance, issued_provenance, query
from examples.governed_read.loan_link_mapping import LoanLinkLayout, LoanLinkWriteProof
from examples.governed_read.loan_returning import LoanReturnRefused, return_loan
from examples.governed_read.mapping import SCOPE
from examples.governed_read.model import LOAN, LOAN_LENT_STATUS, RETURN, Loan

#: The logical ``Loan`` fields the durable read may expose.
LOAN_PROJECTION = ("label", "status")
LOAN_READ_PERMISSION = f"{LOAN.identity}.read"
#: The exact operation a durable ``Loan`` locator is pinned to.
RETURN_PIN_OPERATION = OperationIdentity(RETURN.identity, RETURN.version, "Action")

_REFUSAL = "loan durable return was refused."
_MAX_REQUEST_KEY_LENGTH = 128
_LOGICAL_COLUMNS = ("label", "status", "book", "member")


def _text_field(name: str, *, required: bool, nullable: bool) -> FieldCodec:
    return FieldCodec(
        name,
        LogicalType.TEXT,
        lambda value: type(value) is str,
        required,
        nullable,
    )


def loan_value_codec(layout: LoanLinkLayout) -> ValueCodec:
    """The logical ``Loan`` codec derived from the proven layout.

    Every physical spelling comes from the layout record the write proof
    sealed; nothing is inferred from a logical name, so the same codec serves
    the standard and the remapped layout. This mirrors the codec the return
    gate builds for dispatch, over the same proven layout.
    """
    loan_layout = layout.loan
    return ValueCodec(
        LOAN,
        CODEC_REVISION,
        StorageProfile.SQLITE,
        loan_layout.table,
        {
            "label": _text_field("label", required=True, nullable=False),
            "status": _text_field("status", required=True, nullable=False),
            "book": _text_field("book", required=False, nullable=True),
            "member": _text_field("member", required=True, nullable=False),
        },
        {
            "label": loan_layout.label_column,
            "status": loan_layout.status_column,
            "book": loan_layout.title_column,
            "member": loan_layout.owner_column,
        },
    )


class LoanDurableReturnRefused(Exception):
    """A uniform, value-free refusal raised before the return gate runs."""

    def __init__(self) -> None:
        super().__init__(_REFUSAL)


def _refuse() -> None:
    raise LoanDurableReturnRefused()


def _text(value: object, label: str) -> str:
    if (
        type(value) is not str
        or not value
        or len(value) > 1024
        or value != value.strip()
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)
    ):
        raise ExactReadRefused(label)
    return value


def loan_read_authority() -> HostReadAuthority:
    """The exact host read configuration shared by issuance and resolution."""
    return HostReadAuthority(
        (
            HostReadResource(
                LOAN,
                LOAN_READ_PERMISSION,
                (SCOPE,),
                frozenset({"projection", "order", "cursor", "predicate"}),
                {
                    "projection": LOAN_PROJECTION,
                    "order": ("label",),
                },
            ),
        ),
        (),
    )


class LoanExactReader:
    """Read one exact ``Loan`` row through the proven physical layout.

    Field names stay logical; every physical spelling comes from the layout
    the host proved for the file, so the same reader serves the standard and
    the remapped layout. A duplicate tenant/key row or a missing file refuses
    instead of retargeting.
    """

    def __init__(self, database: Path, layout: LoanLinkLayout) -> None:
        if type(layout) is not LoanLinkLayout:
            raise TypeError("an exact Loan layout is required.")
        self._database = database
        self._layout = layout

    def read_exact(
        self,
        definition: DefinitionKey,
        key: str,
        *,
        tenant: str,
        scope: str,
        fields: tuple[str, ...],
    ) -> QueryRow[object] | None:
        if type(definition) is not DefinitionKey or definition != LOAN:
            raise ExactReadRefused("definition")
        key = _text(key, "key")
        tenant = _text(tenant, "tenant")
        scope = _text(scope, "scope")
        if (
            type(fields) is not tuple
            or not fields
            or len(set(fields)) != len(fields)
            or any(name not in _LOGICAL_COLUMNS for name in fields)
        ):
            raise ExactReadRefused("fields")
        loan = self._layout.loan
        physical = {
            "label": loan.label_column,
            "status": loan.status_column,
            "book": loan.title_column,
            "member": loan.owner_column,
        }
        selected_fields = tuple(physical[name] for name in fields)
        selected = tuple(
            dict.fromkeys(
                (
                    loan.key_column,
                    loan.revision_column,
                    loan.tenant_column,
                    loan.scope_column,
                    *selected_fields,
                )
            )
        )
        try:
            with closing(
                sqlite3.connect(
                    self._database.resolve().as_uri() + "?mode=ro", uri=True, isolation_level=None
                )
            ) as connection:
                connection.execute("PRAGMA query_only = ON")
                counted = connection.execute(
                    f'SELECT COUNT(*) FROM "{loan.table}" '
                    f'WHERE "{loan.tenant_column}" = ? AND "{loan.key_column}" = ?',
                    (tenant, key),
                ).fetchone()
                if counted is None or int(counted[0]) != 1:
                    raise ExactReadRefused("target")
                found = connection.execute(
                    f'SELECT {", ".join(selected)} FROM "{loan.table}" '
                    f'WHERE "{loan.tenant_column}" = ? AND "{loan.scope_column}" = ? '
                    f'AND "{loan.key_column}" = ?',
                    (tenant, scope, key),
                ).fetchone()
        except ExactReadRefused:
            raise
        except (sqlite3.Error, TypeError, ValueError):
            raise ExactReadRefused("unavailable") from None
        if found is None or len(found) != len(selected):
            return None
        try:
            row_tenant = str(found[selected.index(loan.tenant_column)])
            row_scope = str(found[selected.index(loan.scope_column)])
            row_key = str(found[selected.index(loan.key_column)])
            revision = int(found[selected.index(loan.revision_column)])
            values = {name: found[selected.index(physical[name])] for name in fields}
        except (IndexError, TypeError, ValueError):
            raise ExactReadRefused("row") from None
        if row_tenant != tenant or row_scope != scope or row_key != key:
            return None
        return QueryRow.issue(
            definition,
            row_key,
            revision,
            values,
            provenance=issue_provenance(row_tenant, (row_scope,)),
        )


class LoanLocatorIssuer:
    """Issue locators only for one exact lent ``Loan`` read under live authority."""

    def __init__(
        self,
        provider: TypedProvider,
        policy: HostPolicyAuthority,
        ticket: HostSession,
        keys: HostKeyRegistry,
        issuer: HostDurableLocatorIssuer,
        *,
        child: str,
        channel: str,
    ) -> None:
        if type(provider) is not TypedProvider:
            raise ValueError("a typed Loan read provider is required.")
        if not child or not channel:
            raise ValueError("child and channel are required.")
        self._provider = provider
        self._policy = policy
        self._ticket = ticket
        self._keys = keys
        self._issuer = issuer
        self._child = child
        self._channel = channel
        self._authority = loan_read_authority()
        self._boundary = PrincipalBoundary(policy)
        self._origin = issuer.bind_origin()

    def issue(self, loan_key: object, operation_ref: str) -> str:
        """Read the exact lent loan under current authority, then persist its locator."""
        try:
            if type(loan_key) is not str or not loan_key or len(loan_key) > 256:
                raise DurableLocatorIssueRefused()
            snapshot = self._authority.snapshot(
                self._policy,
                self._ticket,
                child=self._child,
                channel=self._channel,
                declared={},
                boundary=self._boundary,
            )
            grant = snapshot.read_grant(LOAN)
            query_policy = snapshot.query_policy(LOAN)
            principal = snapshot.principal((LOAN,))
            if grant is None or query_policy is None or principal is None:
                raise DurableLocatorIssueRefused()
            if grant.scopes != (SCOPE,) or principal.tenant != grant.tenant:
                raise DurableLocatorIssueRefused()
            if not self._keys.permits(LOAN, grant.tenant, loan_key):
                raise DurableLocatorIssueRefused()
            page = query(
                provider=self._provider,
                principal=principal,
                grant=grant,
                from_=LOAN,
                target=Loan,
                order=OrderBy("label"),
                limit=50,
                count_requested=False,
                policy=query_policy,
            )
            matches = [row for row in page.rows if row.key == loan_key]
            if len(matches) != 1:
                raise DurableLocatorIssueRefused()
            row = matches[0]
            provenance = issued_provenance(row)
            if (
                provenance is None
                or provenance.tenant != grant.tenant
                or not (set(provenance.scopes) & set(grant.scopes))
            ):
                raise DurableLocatorIssueRefused()
            resolved = self._provider.resolve(row.as_ref(), grant)
            if resolved is None:
                raise DurableLocatorIssueRefused()
            if (
                resolved.values.get("status") != LOAN_LENT_STATUS
                or resolved.values.get("book") is None
            ):
                raise DurableLocatorIssueRefused()
            return self._issuer.issue(
                row,
                snapshot,
                origin=self._origin,
                operation_ref=operation_ref,
            )
        except DurableLocatorIssueRefused:
            raise
        except Exception:
            raise DurableLocatorIssueRefused() from None


def loan_durable_resolver(
    store: DurableLocatorStore,
    trust: ResolverTrustStore,
    *,
    keys: HostKeyRegistry,
    reader: LoanExactReader,
    pins: OperationPinCatalog,
    namespace_id: str,
    host_id: str,
    resolver_credential: str,
    host_namespace: str,
    pin_reference: str,
    clock: Callable[[], float] = time.time,
) -> HostDurableLocatorResolver:
    """Build the one exact ``Loan`` resolver wiring for an enrolled host."""
    contract = DurableResolveContract(
        authority=loan_read_authority(),
        reader=reader,
        keys=keys,
        resources=(DurableResolveResource(LOAN, Loan, LOAN_PROJECTION),),
        operation=RETURN_PIN_OPERATION,
        pins=pins,
    )
    return HostDurableLocatorResolver(
        contract,
        store,
        trust,
        namespace_id=namespace_id,
        host_id=host_id,
        resolver_credential=resolver_credential,
        host_namespace=host_namespace,
        pin_reference=pin_reference,
        clock=clock,
    )


def _source_digest(declaration: type[object]) -> str:
    source = inspect.getsource(declaration).encode("utf-8")
    return "sha256:" + hashlib.sha256(source).hexdigest()


class LoanDurableReturnInvoker:
    """Return one exact loan from its durable locator under a fresh session."""

    def __init__(
        self,
        resolver: HostDurableLocatorResolver,
        policy: HostPolicyAuthority,
        ticket: HostSession,
        *,
        child: str,
        channel: str,
        linked: LinkedDeclarations,
        provider: SQLiteProvider,
        registry: HostKeyRegistry,
        proof: LoanLinkWriteProof,
        scopes: tuple[str, ...] = (SCOPE,),
    ) -> None:
        if not child or not channel:
            raise ValueError("child and channel are required.")
        if tuple(scopes) != (SCOPE,):
            raise ValueError("the durable Loan return needs its exact granted scope.")
        self._resolver = resolver
        self._policy = policy
        self._ticket = ticket
        self._child = child
        self._channel = channel
        self._linked = linked
        self._provider = provider
        self._registry = registry
        self._proof = proof
        self._scopes = tuple(scopes)
        self._boundary = PrincipalBoundary(policy)

        self._audit_recorder = recorder_for_provider(provider)

    def return_from_locator(
        self,
        locator: object,
        *,
        request_key: object,
        grants: SessionGrantSet,
    ) -> ActionResult:
        """Resolve the locator, then return its exact loan through the live gate."""
        try:
            return self._return_from_locator(locator, request_key=request_key, grants=grants)
        except LoanDurableReturnRefused:
            raise
        except LoanReturnRefused:
            raise LoanDurableReturnRefused() from None
        except Exception:
            raise LoanDurableReturnRefused() from None

    def _return_from_locator(
        self,
        locator: object,
        *,
        request_key: object,
        grants: SessionGrantSet,
    ) -> ActionResult:
        policy_revision = ""
        replay = False
        try:
            if type(grants) is not SessionGrantSet:
                _refuse()
            if (
                type(request_key) is not str
                or not request_key
                or len(request_key) > _MAX_REQUEST_KEY_LENGTH
                or request_key != request_key.strip()
            ):
                _refuse()
            replay = self._committed_replay(grants, cast(str, request_key))
            snapshot = self._resolver.authority.snapshot(
                self._policy,
                self._ticket,
                child=self._child,
                channel=self._channel,
                declared={},
                boundary=self._boundary,
            )
            policy_revision = snapshot.live.fingerprint()
            resolved = self._resolver.resolve(
                cast(str, locator),
                snapshot=snapshot,
                expected_definition=LOAN,
                revision="exact",
                verify_operation=self._verify_pin,
            )
            if resolved.definition != LOAN:
                _refuse()
        except Exception:
            if not replay:
                self._record_resolver_denied(grants, policy_revision=policy_revision)
            raise LoanDurableReturnRefused() from None
        if not replay:
            try:
                record_mandatory_attempt(
                    self._audit_recorder,
                    new_audit_fact(
                        actor_ref=snapshot.live.subject,
                        tenant_id=snapshot.live.tenant,
                        scopes=self._scopes,
                        operation_kind="action_invoke",
                        definition=RETURN,
                        decision_class="ALLOW",
                        outcome_class="STARTED",
                        correlation_id=uuid.uuid4().hex,
                        policy_revision=policy_revision,
                    ),
                )
            except AuditSinkUnavailable:
                raise LoanDurableReturnRefused() from None
        return return_loan(
            boundary=self._boundary,
            ticket=self._ticket,
            child=self._child,
            channel=self._channel,
            grants=grants,
            linked=self._linked,
            provider=self._provider,
            registry=self._registry,
            proof=self._proof,
            loan_ref=resolved.ref,
            request_key=request_key,
            scopes=self._scopes,
        )

    def _committed_replay(self, grants: SessionGrantSet, request_key: str) -> bool:
        try:
            return (
                self._provider.lookup(
                    RequestScope(
                        tenant=grants.tenant, principal=grants.subject, action=RETURN.identity
                    ),
                    request_key,
                )
                is not None
            )
        except Exception:
            return False

    def _record_resolver_denied(self, grants: SessionGrantSet, *, policy_revision: str) -> None:
        if type(grants) is not SessionGrantSet:
            return
        record_denied_attempt(
            self._audit_recorder,
            actor_ref=grants.subject,
            tenant_id=grants.tenant,
            scopes=self._scopes,
            operation_kind="action_invoke",
            definition=RETURN,
            policy_revision=policy_revision,
        )

    def _verify_pin(self, pin: VerifiedOperationPin) -> None:
        if pin.operation != RETURN_PIN_OPERATION:
            raise DurableResolveRefused("pin")
        loaded_return = self._linked.definitions.get(RETURN.identity)
        loaded_loan = self._linked.definitions.get(LOAN.identity)
        if (
            loaded_return is None
            or loaded_return.definition.version != RETURN.version
            or _source_digest(loaded_return.definition.declaration) != pin.artifact_digest
            or loaded_loan is None
            or loaded_loan.definition.version != LOAN.version
        ):
            raise DurableResolveRefused("binding")
        expected = {
            (LOAN.identity, LOAN.version): _source_digest(loaded_loan.definition.declaration)
        }
        pinned = {
            (dependency.identity, dependency.version): dependency.digest
            for dependency in pin.dependencies
        }
        if pinned != expected:
            raise DurableResolveRefused("binding")


__all__ = [
    "LOAN_PROJECTION",
    "LOAN_READ_PERMISSION",
    "RETURN_PIN_OPERATION",
    "LoanDurableReturnInvoker",
    "LoanDurableReturnRefused",
    "LoanExactReader",
    "LoanLocatorIssuer",
    "loan_durable_resolver",
    "loan_value_codec",
    "loan_read_authority",
]
