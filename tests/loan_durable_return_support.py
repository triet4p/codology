"""Shared world and observers for the durable ``Loan`` return tests.

Every expectation is observed through fresh read-only connections using a
physical map written in this file — business rows, registry, ledger, outbox
and the locator store — never through the module under test. The loan starts
as a real draft lent through the real ``LendBook`` gate. Restart means new
host objects and a fresh session over the same files; cross-host means a
second host built from the same files with its own enrolled resolver
identity, while the issuer session ticket is refused there.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import sqlite3
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

import pytest
from key_lifecycle_support import lifecycle_registry

from codology.adapters.sqlite.durable_store import SQLiteDurableLocatorStore
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.sqlite.typed_provider import TypedProvider
from codology.host.authority.login import LoginIdentity
from codology.host.authority.principal import PrincipalBoundary
from codology.host.authority.resolver_trust import ResolverTrustStore
from codology.host.authority.session import HostSession, SessionGrantSet
from codology.host.read.durable_issuer import (
    HostDurableLocatorIssuer,
)
from codology.host.read.operation_pin import (
    DependencyPin,
    OperationIdentity,
    TrustedOperationPin,
)
from codology.model.snapshot import DefinitionKey
from codology.read.query import OrderBy, QueryRequest, QueryRow, ReadGrant
from examples.governed_read import model, wiring
from examples.governed_read.loan_creation import normalize_loan_creation
from examples.governed_read.loan_creation_admission import admit_loan_creation
from examples.governed_read.loan_creation_write import create_loan
from examples.governed_read.loan_durable_return import (
    RETURN_PIN_OPERATION,
    LoanDurableReturnInvoker,
    LoanExactReader,
    LoanLocatorIssuer,
    loan_durable_resolver,
    loan_value_codec,
)
from examples.governed_read.loan_lending import ensure_lend_tables, lend_loan_book
from examples.governed_read.loan_link_mapping import (
    REMAPPED_LOAN_LINK_LAYOUT,
    STANDARD_LOAN_LINK_LAYOUT,
    LoanLinkLayout,
    LoanLinkWriteProof,
    prove_loan_link_write_binding,
)
from examples.governed_read.loan_mapping import (
    REMAPPED_LOAN_LAYOUT,
    STANDARD_LOAN_LAYOUT,
    LoanLayout,
)
from examples.governed_read.loan_returning import return_loan
from examples.governed_read.mapping import SCOPE, TENANT, bindings_for
from examples.governed_read.model import BOOK, LEND, LOAN, RETURN, SESSION

LIBRARIAN = "guide-librarian"
LIBRARIAN_CHILD = "guide-librarian-child"
LIBRARIAN_CHANNEL = "guide-librarian-channel"
CREATOR = "guide-creator"
CREATOR_CHILD = "guide-creator-child"
CREATOR_CHANNEL = "guide-creator-channel"
SCOPE_OTHER = "scope-other"
OTHER_TENANT = "tenant-other"
CREATED_LOAN = "L-9"
CREATED_BOOK = "B-3"
CREATED_MEMBER = "M-2"
NAMESPACE = "library-loan-locator"
ISSUER_HOST = "library-issuer"
RESOLVER_HOST = "library-resolver"
ISSUER_CREDENTIAL = "library-issuer-credential-0001"
RESOLVER_CREDENTIAL = "library-resolver-credential-0001"
HOST_NAMESPACE = "library-host"
PIN_REFERENCE = "library-return-pin"
TRUST_ROOT = b"library loan locator trust root 2026"
NOW = 2_000_000_000.0

STANDARD_PHYSICAL = {
    "loan_table": "lib_loans",
    "member_table": "lib_members",
    "book_table": "lib_books",
    "key": "id",
    "tenant": "tenant",
    "scope": "scope",
    "label": "label",
    "status": "status",
    "revision": "version",
    "owner": "member_id",
    "title": "book_id",
    "rank": "rank",
}
REMAPPED_PHYSICAL = {
    "loan_table": "loan_record_v2",
    "member_table": "member_record_v2",
    "book_table": "book_record_v2",
    "key": "id",
    "tenant": "tenant",
    "scope": "scope",
    "label": "label",
    "status": "status_value",
    "revision": "version",
    "owner": "owner_ref",
    "title": "title_ref",
    "rank": "rank",
}

LAYOUTS = [
    pytest.param(
        "primary", STANDARD_LOAN_LAYOUT, STANDARD_LOAN_LINK_LAYOUT, STANDARD_PHYSICAL, id="standard"
    ),
    pytest.param(
        "remapped",
        REMAPPED_LOAN_LAYOUT,
        REMAPPED_LOAN_LINK_LAYOUT,
        REMAPPED_PHYSICAL,
        id="remapped",
    ),
]


def _digest(content: bytes) -> str:
    return "sha256:" + hashlib.sha256(content).hexdigest()


def trusted_pin(*, kind: str = "Action") -> TrustedOperationPin:
    operation = OperationIdentity(RETURN.identity, RETURN.version, kind)  # type: ignore[arg-type]
    artifact = inspect.getsource(model.ReturnLoan).encode("utf-8")
    loan_artifact = inspect.getsource(model.Loan).encode("utf-8")
    dependencies = (DependencyPin(LOAN.identity, LOAN.version, _digest(loan_artifact)),)
    manifest = json.dumps(
        {
            "format": "codology.operation-pin/1",
            "operation": {
                "identity": operation.identity,
                "version": operation.version,
                "kind": operation.kind,
            },
            "artifact_digest": _digest(artifact),
            "dependencies": [
                {"identity": item.identity, "version": item.version, "digest": item.digest}
                for item in dependencies
            ],
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    return TrustedOperationPin(
        operation=operation,
        manifest_bytes=manifest,
        manifest_digest=_digest(manifest),
        artifact_bytes=artifact,
        artifact_digest=_digest(artifact),
        dependencies=dependencies,
        dependency_artifacts=((LOAN.identity, LOAN.version, loan_artifact),),
    )


class PinCatalog:
    def __init__(
        self,
        pin: TrustedOperationPin | None,
        *,
        references: Mapping[str, TrustedOperationPin] | None = None,
    ) -> None:
        self.pin = pin
        self._references = None if references is None else dict(references)

    def find(self, pin_reference: str) -> TrustedOperationPin | None:
        if self._references is not None:
            return self._references.get(pin_reference)
        return self.pin if pin_reference == PIN_REFERENCE else None


class CountingReader:
    """Delegating exact reader that records every business-row lookup."""

    def __init__(self, inner: LoanExactReader) -> None:
        self.inner = inner
        self.calls: list[tuple[DefinitionKey, str, str, str, tuple[str, ...]]] = []

    def read_exact(
        self,
        definition: DefinitionKey,
        key: str,
        *,
        tenant: str,
        scope: str,
        fields: tuple[str, ...],
    ) -> QueryRow[object] | None:
        self.calls.append((definition, key, tenant, scope, fields))
        return self.inner.read_exact(definition, key, tenant=tenant, scope=scope, fields=fields)


@dataclass(frozen=True, slots=True)
class LoanWorld:
    host: wiring.ExampleHost
    raw: SQLiteProvider
    ticket: HostSession
    grants: SessionGrantSet
    creator_ticket: HostSession
    creator_grants: SessionGrantSet
    layout_name: str
    loan_layout: LoanLayout
    link_layout: LoanLinkLayout
    proof: LoanLinkWriteProof
    physical: dict[str, str]
    trust_path: Path
    store_path: Path
    trust: ResolverTrustStore
    store: SQLiteDurableLocatorStore
    issuer: LoanLocatorIssuer
    reader: CountingReader


def open_ticket(
    host: wiring.ExampleHost, subject: str, tenant: str
) -> tuple[HostSession, SessionGrantSet]:
    ticket = host.registry.open(
        LoginIdentity(subject, 1), tenant=tenant, child=LIBRARIAN_CHILD, channel=LIBRARIAN_CHANNEL
    )
    grants = host.registry.authorize(ticket, child=LIBRARIAN_CHILD, channel=LIBRARIAN_CHANNEL)
    return ticket, grants


def grant_permission(
    world_host: wiring.ExampleHost,
    subject: str,
    tenant: str,
    operation: str,
    definition: str,
    action: str,
    scope: str = SCOPE,
) -> None:
    world_host.authority.grant_permission(
        subject, tenant, operation, definition, action, scope, actor="operator"
    )


def build_world(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> LoanWorld:
    host = wiring.build(tmp_path, model.LIBRARY, layout=layout_name)
    raw = SQLiteProvider(host.database, SESSION, bindings_for(model.LIBRARY, layout_name))
    ensure_lend_tables(host.database)
    for subject in (LIBRARIAN, CREATOR):
        host.authority.create_account(
            subject, f"{subject}@example.test", actor="operator", credential_hash="local-test-hash"
        )
        host.authority.add_membership(subject, TENANT, actor="operator")
    for operation, definition, action in (
        ("invoke", LEND.identity, "lend"),
        ("invoke", RETURN.identity, "return"),
        ("query", LOAN.identity, "read"),
        ("query", model.MEMBER.identity, "read"),
        ("query", BOOK.identity, "read"),
        ("projection", LOAN.identity, "projection"),
        ("projection", LOAN.identity, "label"),
        ("projection", LOAN.identity, "status"),
        ("order", LOAN.identity, "label"),
        ("order", LOAN.identity, "order"),
        ("cursor", LOAN.identity, "cursor"),
        ("predicate", LOAN.identity, "predicate"),
        ("write", LOAN.identity, "status"),
        ("write", LOAN.identity, "book"),
    ):
        grant_permission(host, LIBRARIAN, TENANT, operation, definition, action)
    grant_permission(host, CREATOR, TENANT, "write", LOAN.identity, "create")
    ticket, grants = open_ticket(host, LIBRARIAN, TENANT)
    creator_ticket = host.registry.open(
        LoginIdentity(CREATOR, 1), tenant=TENANT, child=CREATOR_CHILD, channel=CREATOR_CHANNEL
    )
    creator_grants = host.registry.authorize(
        creator_ticket, child=CREATOR_CHILD, channel=CREATOR_CHANNEL
    )
    proof = prove_loan_link_write_binding(
        linked=model.LIBRARY.declarations,
        bindings=bindings_for(model.LIBRARY, layout_name),
        database=host.database,
        provider=raw,
        layout=link_layout,
    )
    trust_path = tmp_path / "resolver-trust.sqlite3"
    trust = ResolverTrustStore(trust_path)
    trust.initialize()
    trust.enroll(
        host_id=ISSUER_HOST,
        role="issuer",
        namespace=NAMESPACE,
        audience=RESOLVER_HOST,
        credential=ISSUER_CREDENTIAL,
        expires_at=NOW + 1_000,
    )
    trust.enroll(
        host_id=RESOLVER_HOST,
        role="resolver",
        namespace=NAMESPACE,
        audience=RESOLVER_HOST,
        credential=RESOLVER_CREDENTIAL,
        expires_at=NOW + 1_000,
    )
    store_path = tmp_path / "loan-locators.sqlite3"
    store = SQLiteDurableLocatorStore(store_path, namespace_id=NAMESPACE, trust_root=TRUST_ROOT)
    store.initialize()
    generic_issuer = HostDurableLocatorIssuer(
        store,
        trust,
        namespace_id=NAMESPACE,
        issuer_credential=ISSUER_CREDENTIAL,
        host_namespace=HOST_NAMESPACE,
        lineage="library-return",
        pin_reference=PIN_REFERENCE,
        operation=RETURN_PIN_OPERATION,
        pins=PinCatalog(trusted_pin()),
        clock=lambda: NOW,
    )
    typed = TypedProvider(raw, (loan_value_codec(proof.layout),), database=host.database)
    issuer = LoanLocatorIssuer(
        typed,
        host.policy,
        ticket,
        lifecycle_registry(host.key_registry),
        generic_issuer,
        child=LIBRARIAN_CHILD,
        channel=LIBRARIAN_CHANNEL,
    )
    reader = CountingReader(LoanExactReader(host.database, proof.layout))
    return LoanWorld(
        host,
        raw,
        ticket,
        grants,
        creator_ticket,
        creator_grants,
        layout_name,
        loan_layout,
        link_layout,
        proof,
        physical,
        trust_path,
        store_path,
        trust,
        store,
        issuer,
        reader,
    )


def observe_business(database: Path, physical: dict[str, str]) -> tuple[tuple[object, ...], ...]:
    uri = f"{database.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        connection.execute("PRAGMA query_only = ON")
        loans = connection.execute(
            f'SELECT "{physical["tenant"]}", "{physical["key"]}", "{physical["scope"]}", '
            f'"{physical["label"]}", "{physical["status"]}", "{physical["revision"]}", '
            f'"{physical["owner"]}", "{physical["title"]}" '
            f'FROM "{physical["loan_table"]}" ORDER BY "{physical["tenant"]}", "{physical["key"]}"'
        ).fetchall()
        books = connection.execute(
            f'SELECT "{physical["tenant"]}", "{physical["key"]}", "{physical["scope"]}", '
            f'"{physical["label"]}", "{physical["rank"]}", "{physical["revision"]}" '
            f'FROM "{physical["book_table"]}" ORDER BY "{physical["tenant"]}", "{physical["key"]}"'
        ).fetchall()
        registry = connection.execute(
            "SELECT definition_identity, tenant, canonical_key, state "
            "FROM codology_host_key_registry "
            "ORDER BY definition_identity, tenant, canonical_key"
        ).fetchall()
        ledger = connection.execute(
            "SELECT tenant, principal, action, request_key, action_version, status "
            "FROM request_ledger ORDER BY tenant, principal, action, request_key"
        ).fetchall()
        outbox = connection.execute(
            "SELECT id, dedup_id, payload, status FROM outbox ORDER BY id"
        ).fetchall()
    rows: list[tuple[object, ...]] = []
    for group in (loans, books, registry, ledger, outbox):
        rows.extend(tuple(row) for row in group)
    return tuple(rows)


def record_count(store_path: Path) -> int:
    with closing(sqlite3.connect(store_path)) as connection:
        return int(connection.execute("SELECT COUNT(*) FROM durable_locator_record").fetchone()[0])


def observe_record(store_path: Path, locator: str, audience: str):
    observer = SQLiteDurableLocatorStore(store_path, namespace_id=NAMESPACE, trust_root=TRUST_ROOT)
    return observer.get(locator, namespace_id=NAMESPACE, audience=audience)


def loan_ref(world: LoanWorld, key: str) -> object:
    grant = ReadGrant(LIBRARIAN, LOAN, TENANT, (SCOPE,), f"{LOAN.identity}.read")
    page = world.raw.fetch(
        QueryRequest(
            definition=LOAN,
            grant=grant,
            predicate=None,
            order=OrderBy("label"),
            after=None,
            limit=50,
            count_requested=False,
            traverse=None,
            cursor_scope="",
        )
    )
    for row in page.rows:
        if row.key == key:
            return row.as_ref()
    raise AssertionError(f"no issued ref for loan {key!r}")


def create_draft(world: LoanWorld, key: str = CREATED_LOAN) -> None:
    admission = admit_loan_creation(
        boundary=PrincipalBoundary(world.host.policy),
        ticket=world.creator_ticket,
        child=CREATOR_CHILD,
        channel=CREATOR_CHANNEL,
        grants=world.creator_grants,
        values=normalize_loan_creation({"label": "loan-new", "member": CREATED_MEMBER}),
        tenant=TENANT,
        scope=SCOPE,
    )
    create_loan(
        admission=admission,
        key=key,
        provider=world.raw,
        registry=lifecycle_registry(world.host.key_registry),
        layout=world.loan_layout,
    )


def lend_created(world: LoanWorld) -> None:
    grant_book = ReadGrant(LIBRARIAN, BOOK, TENANT, (SCOPE,), f"{BOOK.identity}.read")
    book_page = world.raw.fetch(
        QueryRequest(
            definition=BOOK,
            grant=grant_book,
            predicate=None,
            order=OrderBy("rank"),
            after=None,
            limit=50,
            count_requested=False,
            traverse=None,
            cursor_scope="",
        )
    )
    book_ref = next(row.as_ref() for row in book_page.rows if row.key == CREATED_BOOK)
    result = lend_loan_book(
        boundary=PrincipalBoundary(world.host.policy),
        ticket=world.ticket,
        child=LIBRARIAN_CHILD,
        channel=LIBRARIAN_CHANNEL,
        grants=world.grants,
        linked=model.LIBRARY.declarations,
        provider=world.raw,
        registry=lifecycle_registry(world.host.key_registry),
        proof=world.proof,
        loan_ref=loan_ref(world, CREATED_LOAN),
        book_ref=book_ref,
        request_key="lend-request-1",
        scopes=(SCOPE,),
    )
    assert result.attempt.code == "COMMITTED"


def build_lent_world(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> LoanWorld:
    world = build_world(tmp_path, layout_name, loan_layout, link_layout, physical)
    create_draft(world)
    lend_created(world)
    return world


def build_invoker(
    world: LoanWorld,
    *,
    host_id: str = RESOLVER_HOST,
    credential: str = RESOLVER_CREDENTIAL,
    pin_reference: str = PIN_REFERENCE,
    pins: PinCatalog | None = None,
    trust: ResolverTrustStore | None = None,
    store: SQLiteDurableLocatorStore | None = None,
    host: wiring.ExampleHost | None = None,
    raw: SQLiteProvider | None = None,
    proof: LoanLinkWriteProof | None = None,
    ticket: HostSession | None = None,
    grants: SessionGrantSet | None = None,
) -> LoanDurableReturnInvoker:
    source_host = world.host if host is None else host
    resolver = loan_durable_resolver(
        world.store if store is None else store,
        world.trust if trust is None else trust,
        keys=lifecycle_registry(source_host.key_registry),
        reader=world.reader,  # type: ignore[arg-type]
        pins=PinCatalog(trusted_pin()) if pins is None else pins,
        namespace_id=NAMESPACE,
        host_id=host_id,
        resolver_credential=credential,
        host_namespace=HOST_NAMESPACE,
        pin_reference=pin_reference,
        clock=lambda: NOW,
    )
    return LoanDurableReturnInvoker(
        resolver,
        source_host.policy,
        world.ticket if ticket is None else ticket,
        child=LIBRARIAN_CHILD,
        channel=LIBRARIAN_CHANNEL,
        linked=model.LIBRARY.declarations,
        provider=world.raw if raw is None else raw,
        registry=lifecycle_registry(source_host.key_registry),
        proof=world.proof if proof is None else proof,
        scopes=(SCOPE,),
    )


def return_direct(world: LoanWorld) -> str:
    result = return_loan(
        boundary=PrincipalBoundary(world.host.policy),
        ticket=world.ticket,
        child=LIBRARIAN_CHILD,
        channel=LIBRARIAN_CHANNEL,
        grants=world.grants,
        linked=model.LIBRARY.declarations,
        provider=world.raw,
        registry=lifecycle_registry(world.host.key_registry),
        proof=world.proof,
        loan_ref=loan_ref(world, CREATED_LOAN),
        request_key="direct-return-1",
        scopes=(SCOPE,),
    )
    return str(result.attempt.code)


RETURNED_ROW = (
    TENANT,
    CREATED_LOAN,
    SCOPE,
    "loan-new",
    "RETURNED",
    3,
    CREATED_MEMBER,
    CREATED_BOOK,
)
