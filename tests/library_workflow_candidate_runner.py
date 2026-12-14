"""Installed-candidate runner for the durable Library workflow.

This module is staged beside a byte-pinned application outside the checkout
and executed with the admitted candidate environment's interpreter, one
fresh process per phase. It imports no checkout test support module: every
host surface it drives is a real runtime module from the staged
application or the installed ``codology`` package. The opaque locator is
the only durable hand-off between processes; the parent transfers it (and
a waiting execution id) as plain strings. Expected business values are
computed nowhere here — the parent observer judges every row.
"""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import inspect
import json
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import cast

_APP = Path(__file__).resolve().parent
if str(_APP) not in sys.path:
    sys.path.insert(0, str(_APP))


from key_lifecycle_support import lifecycle_registry  # noqa: E402

import codology  # noqa: E402
from codology.adapters.sqlite.durable_store import SQLiteDurableLocatorStore  # noqa: E402
from codology.adapters.sqlite.provider import SQLiteProvider  # noqa: E402
from codology.host.authority.login import LoginIdentity  # noqa: E402
from codology.host.authority.resolver_trust import ResolverTrustStore  # noqa: E402
from codology.host.authority.session import (  # noqa: E402
    HostSession,
    SessionGrantSet,
)
from codology.host.read.durable_issuer import HostDurableLocatorIssuer  # noqa: E402
from codology.host.read.durable_resolver import (  # noqa: E402
    DurableResolveContract,
    DurableResolveRefused,
    DurableResolveResource,
    HostDurableLocatorResolver,
)
from codology.host.read.operation_pin import (  # noqa: E402
    DependencyPin,
    OperationIdentity,
    TrustedOperationPin,
)
from codology.model.snapshot import DefinitionKey  # noqa: E402
from codology.read.exact_read import ExactRowReader  # noqa: E402
from codology.read.query import (  # noqa: E402
    OrderBy,
    QueryRequest,
    QueryRow,
    ReadGrant,
)
from examples.governed_read import model  # noqa: E402
from examples.governed_read import wiring as library_wiring  # noqa: E402
from examples.governed_read.loan_creation import normalize_loan_creation  # noqa: E402
from examples.governed_read.loan_creation_admission import admit_loan_creation  # noqa: E402
from examples.governed_read.loan_creation_write import create_loan  # noqa: E402
from examples.governed_read.loan_durable_return import (  # noqa: E402
    LoanDurableReturnInvoker,
    LoanDurableReturnRefused,
    LoanExactReader,
    LoanLocatorIssuer,
    loan_durable_resolver,
    loan_value_codec,
)
from examples.governed_read.loan_lending import ensure_lend_tables, lend_loan_book  # noqa: E402
from examples.governed_read.loan_link_mapping import (  # noqa: E402
    REMAPPED_LOAN_LINK_LAYOUT,
    STANDARD_LOAN_LINK_LAYOUT,
    LoanLinkLayout,
    LoanLinkWriteProof,
    prove_loan_link_write_binding,
)
from examples.governed_read.loan_mapping import (  # noqa: E402
    REMAPPED_LOAN_LAYOUT,
    STANDARD_LOAN_LAYOUT,
    LoanLayout,
)
from examples.governed_read.mapping import SCOPE as LIBRARY_SCOPE  # noqa: E402
from examples.governed_read.mapping import TENANT as LIBRARY_TENANT  # noqa: E402
from examples.governed_read.mapping import bindings_for  # noqa: E402
from examples.governed_read.model import BOOK, LOAN, RETURN, SESSION  # noqa: E402

NOW = 2_000_000_000.0


def _origin() -> dict[str, object]:
    origin = Path(codology.__file__).resolve()
    inventory = sorted(
        (d.metadata["Name"].lower().replace("_", "-"), d.version)
        for d in importlib.metadata.distributions()
    )
    return {
        "pid": os.getpid(),
        "codology_origin": str(origin),
        "origin_in_site_packages": "site-packages" in origin.parts,
        "inventory": [list(item) for item in inventory],
    }


def _digest(content: bytes) -> str:
    return "sha256:" + hashlib.sha256(content).hexdigest()


# ---------------------------------------------------------------------------
# Library domain
# ---------------------------------------------------------------------------

LIBRARIAN = "guide-librarian"
LIBRARIAN_CHILD = "guide-librarian-child"
LIBRARIAN_CHANNEL = "guide-librarian-channel"
CREATOR = "guide-creator"
CREATOR_CHILD = "guide-creator-child"
CREATOR_CHANNEL = "guide-creator-channel"
SCOPED = "guide-scoped"
SCOPE_OTHER = "scope-other"
OTHER_TENANT = "tenant-other"
CREATED_LOAN = "L-9"
CREATED_BOOK = "B-3"
CREATED_MEMBER = "M-2"
LIB_NAMESPACE = "library-loan-locator"
LIB_ISSUER_HOST = "library-issuer"
LIB_RESOLVER_HOST = "library-resolver"
LIB_RESOLVER_B_HOST = "library-resolver-b"
LIB_ISSUER_CREDENTIAL = "library-issuer-credential-0001"
LIB_RESOLVER_CREDENTIAL = "library-resolver-credential-0001"
LIB_ISSUER_B_CREDENTIAL = "library-issuer-credential-b-01"
LIB_RESOLVER_B_CREDENTIAL = "library-resolver-credential-b-01"
LIB_HOST_NAMESPACE = "library-host"
LIB_PIN_REFERENCE = "library-return-pin"
LIB_TRUST_ROOT = b"library loan locator trust root 2026"

_LIB_LAYOUTS: dict[str, tuple[str, LoanLayout, LoanLinkLayout]] = {
    "standard": ("primary", STANDARD_LOAN_LAYOUT, STANDARD_LOAN_LINK_LAYOUT),
    "field": ("remapped", REMAPPED_LOAN_LAYOUT, REMAPPED_LOAN_LINK_LAYOUT),
}

_LIBRARIAN_GRANTS = (
    ("invoke", "guide.library_lend_book", "lend"),
    ("invoke", RETURN.identity, "return"),
    ("query", LOAN.identity, "read"),
    ("query", "guide.library_member", "read"),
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
)


class _LibPinCatalog:
    def __init__(self, pin: TrustedOperationPin | None) -> None:
        self._pin = pin

    def find(self, pin_reference: str) -> TrustedOperationPin | None:
        return self._pin if pin_reference == LIB_PIN_REFERENCE else None


def _lib_trusted_pin(*, wrong: bool = False) -> TrustedOperationPin:
    operation = OperationIdentity(RETURN.identity, RETURN.version, "Action")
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
                {"identity": i.identity, "version": i.version, "digest": i.digest}
                for i in dependencies
            ],
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    pin = TrustedOperationPin(
        operation=operation,
        manifest_bytes=manifest,
        manifest_digest=_digest(manifest),
        artifact_bytes=artifact,
        artifact_digest=_digest(artifact),
        dependencies=dependencies,
        dependency_artifacts=((LOAN.identity, LOAN.version, loan_artifact),),
    )
    if wrong:
        pin = replace(pin, artifact_digest="sha256:" + "0" * 64)
    return pin


class _CountingReader:
    def __init__(self, inner: LoanExactReader) -> None:
        self._inner = inner
        self.calls: list[tuple[object, ...]] = []

    def read_exact(
        self,
        definition: DefinitionKey,
        key: str,
        *,
        tenant: str,
        scope: str,
        fields: tuple[str, ...],
    ) -> QueryRow[object] | None:
        self.calls.append((definition, key, tenant, scope, tuple(fields)))
        return self._inner.read_exact(definition, key, tenant=tenant, scope=scope, fields=fields)


@dataclass
class _LibWorld:
    root: Path
    host: library_wiring.ExampleHost
    raw: SQLiteProvider
    ticket: HostSession
    grants: SessionGrantSet
    creator_ticket: HostSession
    creator_grants: SessionGrantSet
    layout_name: str
    loan_layout: LoanLayout
    link_layout: LoanLinkLayout
    proof: LoanLinkWriteProof
    trust_path: Path
    store_path: Path
    trust: ResolverTrustStore
    store: SQLiteDurableLocatorStore
    reader: _CountingReader


def _lib_grant(
    world_host: library_wiring.ExampleHost,
    subject: str,
    tenant: str,
    op: str,
    definition: str,
    action: str,
    scope: str = LIBRARY_SCOPE,
) -> None:
    world_host.authority.grant_permission(
        subject, tenant, op, definition, action, scope, actor="operator"
    )


def _build_lib_world(root: Path, layout: str, *, create: bool) -> _LibWorld:
    layout_name, loan_layout, link_layout = _LIB_LAYOUTS[layout]
    host = library_wiring.build(root, model.LIBRARY, layout=layout_name, create=create)
    raw = SQLiteProvider(host.database, SESSION, bindings_for(model.LIBRARY, layout_name))
    if create:
        ensure_lend_tables(host.database)
        for subject in (LIBRARIAN, CREATOR, SCOPED):
            host.authority.create_account(
                subject,
                f"{subject}@example.test",
                actor="operator",
                credential_hash="local-test-hash",
            )
            host.authority.add_membership(subject, LIBRARY_TENANT, actor="operator")
        for operation, definition, action in _LIBRARIAN_GRANTS:
            _lib_grant(host, LIBRARIAN, LIBRARY_TENANT, operation, definition, action)
        _lib_grant(host, CREATOR, LIBRARY_TENANT, "write", LOAN.identity, "create")
        # A second tenant where the librarian holds the same grants, and a
        # subject holding them only at another scope: negative identity seams.
        host.authority.create_tenant(OTHER_TENANT, "Other tenant", actor="operator")
        host.authority.add_membership(LIBRARIAN, OTHER_TENANT, actor="operator")
        for operation, definition, action in _LIBRARIAN_GRANTS:
            _lib_grant(host, LIBRARIAN, OTHER_TENANT, operation, definition, action)
        for operation, definition, action in _LIBRARIAN_GRANTS:
            _lib_grant(
                host, SCOPED, LIBRARY_TENANT, operation, definition, action, scope=SCOPE_OTHER
            )
    from codology.host.authority.principal import PrincipalBoundary

    _ = PrincipalBoundary  # (kept for symmetry with the checkout world builder)
    ticket = host.registry.open(
        LoginIdentity(LIBRARIAN, 1),
        tenant=LIBRARY_TENANT,
        child=LIBRARIAN_CHILD,
        channel=LIBRARIAN_CHANNEL,
    )
    grants = host.registry.authorize(ticket, child=LIBRARIAN_CHILD, channel=LIBRARIAN_CHANNEL)
    creator_ticket = host.registry.open(
        LoginIdentity(CREATOR, 1),
        tenant=LIBRARY_TENANT,
        child=CREATOR_CHILD,
        channel=CREATOR_CHANNEL,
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
    trust_path = root / "resolver-trust.sqlite3"
    trust = ResolverTrustStore(trust_path)
    trust.initialize()
    if create:
        trust.enroll(
            host_id=LIB_ISSUER_HOST,
            role="issuer",
            namespace=LIB_NAMESPACE,
            audience=LIB_RESOLVER_HOST,
            credential=LIB_ISSUER_CREDENTIAL,
            expires_at=NOW + 1_000,
        )
        trust.enroll(
            host_id=LIB_RESOLVER_HOST,
            role="resolver",
            namespace=LIB_NAMESPACE,
            audience=LIB_RESOLVER_HOST,
            credential=LIB_RESOLVER_CREDENTIAL,
            expires_at=NOW + 1_000,
        )
        trust.enroll(
            host_id=LIB_ISSUER_HOST + "-b",
            role="issuer",
            namespace=LIB_NAMESPACE,
            audience=LIB_RESOLVER_B_HOST,
            credential=LIB_ISSUER_B_CREDENTIAL,
            expires_at=NOW + 1_000,
        )
        trust.enroll(
            host_id=LIB_RESOLVER_B_HOST,
            role="resolver",
            namespace=LIB_NAMESPACE,
            audience=LIB_RESOLVER_B_HOST,
            credential=LIB_RESOLVER_B_CREDENTIAL,
            expires_at=NOW + 1_000,
        )
    store_path = root / "loan-locators.sqlite3"
    store = SQLiteDurableLocatorStore(
        store_path, namespace_id=LIB_NAMESPACE, trust_root=LIB_TRUST_ROOT
    )
    store.initialize()
    reader = _CountingReader(LoanExactReader(host.database, proof.layout))
    return _LibWorld(
        root,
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
        trust_path,
        store_path,
        trust,
        store,
        reader,
    )


def _lib_issuer(world: _LibWorld, audience: str) -> LoanLocatorIssuer:
    from codology.adapters.sqlite.typed_provider import TypedProvider

    credential = LIB_ISSUER_B_CREDENTIAL if audience == "b" else LIB_ISSUER_CREDENTIAL
    generic = HostDurableLocatorIssuer(
        world.store,
        world.trust,
        namespace_id=LIB_NAMESPACE,
        issuer_credential=credential,
        host_namespace=LIB_HOST_NAMESPACE,
        lineage="library-return",
        pin_reference=LIB_PIN_REFERENCE,
        operation=_lib_trusted_pin().operation,
        pins=_LibPinCatalog(_lib_trusted_pin()),
        clock=lambda: NOW,
    )
    typed = TypedProvider(
        world.raw, (loan_value_codec(world.proof.layout),), database=world.host.database
    )
    return LoanLocatorIssuer(
        typed,
        world.host.policy,
        world.ticket,
        lifecycle_registry(world.host.key_registry),
        generic,
        child=LIBRARIAN_CHILD,
        channel=LIBRARIAN_CHANNEL,
    )


def _lib_ticket(world: _LibWorld, subject: str, tenant: str) -> tuple[HostSession, SessionGrantSet]:
    ticket = world.host.registry.open(
        LoginIdentity(subject, 1), tenant=tenant, child=LIBRARIAN_CHILD, channel=LIBRARIAN_CHANNEL
    )
    grants = world.host.registry.authorize(ticket, child=LIBRARIAN_CHILD, channel=LIBRARIAN_CHANNEL)
    return ticket, grants


def _lib_loan_ref(world: _LibWorld, key: str = CREATED_LOAN) -> object:
    grant = ReadGrant(LIBRARIAN, LOAN, LIBRARY_TENANT, (LIBRARY_SCOPE,), f"{LOAN.identity}.read")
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


def _lib_create_draft(world: _LibWorld, key: str = CREATED_LOAN) -> None:
    from codology.host.authority.principal import PrincipalBoundary

    admission = admit_loan_creation(
        boundary=PrincipalBoundary(world.host.policy),
        ticket=world.creator_ticket,
        child=CREATOR_CHILD,
        channel=CREATOR_CHANNEL,
        grants=world.creator_grants,
        values=normalize_loan_creation({"label": "loan-new", "member": CREATED_MEMBER}),
        tenant=LIBRARY_TENANT,
        scope=LIBRARY_SCOPE,
    )
    create_loan(
        admission=admission,
        key=key,
        provider=world.raw,
        registry=lifecycle_registry(world.host.key_registry),
        layout=world.loan_layout,
    )


def _lib_lend(world: _LibWorld) -> None:
    from codology.host.authority.principal import PrincipalBoundary

    grant_book = ReadGrant(
        LIBRARIAN, BOOK, LIBRARY_TENANT, (LIBRARY_SCOPE,), f"{BOOK.identity}.read"
    )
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
        loan_ref=_lib_loan_ref(world),
        book_ref=book_ref,
        request_key="lend-request-1",
        scopes=(LIBRARY_SCOPE,),
    )
    assert result.attempt.code == "COMMITTED", result.attempt.code


def _lib_invoker(
    world: _LibWorld, *, ticket: HostSession, grants: SessionGrantSet, options: Mapping[str, object]
) -> LoanDurableReturnInvoker:
    resolver_name = str(options.get("resolver", "a"))
    host_id, credential = {
        "a": (LIB_RESOLVER_HOST, LIB_RESOLVER_CREDENTIAL),
        "b": (LIB_RESOLVER_B_HOST, LIB_RESOLVER_B_CREDENTIAL),
        "unenrolled": (LIB_RESOLVER_HOST, "never-enrolled-credential"),
    }[resolver_name]
    pin_mode = str(options.get("pin", "normal"))
    pins: _LibPinCatalog = _LibPinCatalog(
        None if pin_mode == "missing" else _lib_trusted_pin(wrong=pin_mode == "wrong")
    )
    pin_reference = "other-pin" if pin_mode == "wrong_reference" else LIB_PIN_REFERENCE
    resolver = loan_durable_resolver(
        world.store,
        world.trust,
        keys=lifecycle_registry(world.host.key_registry),
        reader=cast(LoanExactReader, world.reader),
        pins=pins,
        namespace_id=LIB_NAMESPACE,
        host_id=host_id,
        resolver_credential=credential,
        host_namespace=LIB_HOST_NAMESPACE,
        pin_reference=pin_reference,
        clock=lambda: NOW,
    )

    return LoanDurableReturnInvoker(
        resolver,
        world.host.policy,
        ticket,
        child=LIBRARIAN_CHILD,
        channel=LIBRARIAN_CHANNEL,
        linked=model.LIBRARY.declarations,
        provider=world.raw,
        registry=lifecycle_registry(world.host.key_registry),
        proof=world.proof,
        scopes=(LIBRARY_SCOPE,),
    )


def _library_phase(
    phase: str, layout: str, work: Path, options: Mapping[str, object], locator: str | None
) -> dict[str, object]:
    report: dict[str, object] = {"domain": "library", "layout": layout, "phase": phase}
    if phase == "seed_issue":
        world = _build_lib_world(work, layout, create=True)
        _lib_create_draft(world)
        if options.get("draft_only") is True:
            issuer = _lib_issuer(world, str(options.get("audience", "a")))
            try:
                issued = issuer.issue(
                    CREATED_LOAN, str(options.get("operation_ref", "issue-draft-1"))
                )
                report.update(status="ISSUED", locator=issued)
            except Exception as exc:
                report.update(status="REFUSED", error=type(exc).__name__)
            report["reader_calls"] = len(world.reader.calls)
            return report
        _lib_lend(world)
        issuer = _lib_issuer(world, str(options.get("audience", "a")))
        issued = issuer.issue(CREATED_LOAN, str(options.get("operation_ref", "issue-return-1")))
        report.update(status="ISSUED", locator=issued, reader_calls=len(world.reader.calls))
        return report
    if phase == "issue":
        world = _build_lib_world(work, layout, create=False)
        issuer = _lib_issuer(world, str(options.get("audience", "a")))
        issued = issuer.issue(CREATED_LOAN, str(options.get("operation_ref", "issue-return-2")))
        report.update(status="ISSUED", locator=issued)
        return report
    if phase == "invoke":
        world = _build_lib_world(work, layout, create=False)
        subject = str(options.get("subject", LIBRARIAN))
        tenant = str(options.get("tenant", LIBRARY_TENANT))
        ticket, grants = _lib_ticket(world, subject, tenant)
        if options.get("revoke_write") is True:
            world.host.authority.revoke_permission(
                subject, tenant, "write", LOAN.identity, "status", LIBRARY_SCOPE, actor="operator"
            )
        if options.get("wrong_type_book") is True:
            return _library_wrong_type(world, ticket, report, locator)
        invoker = _lib_invoker(world, ticket=ticket, grants=grants, options=options)
        try:
            result = invoker.return_from_locator(
                locator,
                request_key=str(options.get("request_key", "return-request-1")),
                grants=grants,
            )
            report.update(status=str(result.attempt.code))
        except LoanDurableReturnRefused:
            report.update(status="REFUSED")
        except Exception as exc:
            report.update(status="REFUSED", error=type(exc).__name__)
        report["reader_calls"] = len(world.reader.calls)
        return report
    raise ValueError(f"unknown library phase {phase!r}")


def _library_wrong_type(
    world: _LibWorld, ticket: HostSession, report: dict[str, object], locator: str | None
) -> dict[str, object]:
    from codology.host.authority.principal import PrincipalBoundary
    from codology.host.read.authority import HostReadAuthority, HostReadResource

    book_authority = HostReadAuthority(
        (
            HostReadResource(
                BOOK,
                f"{BOOK.identity}.read",
                (LIBRARY_SCOPE,),
                frozenset({"projection"}),
                {"projection": ("label", "rank")},
            ),
        ),
        (),
    )
    book_contract = DurableResolveContract(
        authority=book_authority,
        reader=cast(ExactRowReader, world.reader),
        keys=lifecycle_registry(world.host.key_registry),
        resources=(DurableResolveResource(BOOK, model.Book, ("label", "rank")),),
    )
    book_resolver = HostDurableLocatorResolver(
        book_contract,
        world.store,
        world.trust,
        namespace_id=LIB_NAMESPACE,
        host_id=LIB_RESOLVER_HOST,
        resolver_credential=LIB_RESOLVER_CREDENTIAL,
        host_namespace=LIB_HOST_NAMESPACE,
        pin_reference=LIB_PIN_REFERENCE,
        clock=lambda: NOW,
    )
    snapshot = book_authority.snapshot(
        world.host.policy,
        ticket,
        child=LIBRARIAN_CHILD,
        channel=LIBRARIAN_CHANNEL,
        declared={},
        boundary=PrincipalBoundary(world.host.policy),
    )
    try:
        # The caller passes the Loan locator; a Book resolver must refuse it.
        book_resolver.resolve(
            cast(str, locator), snapshot=snapshot, expected_definition=BOOK, revision="exact"
        )
        report.update(status="RESOLVED")
    except DurableResolveRefused:
        report.update(status="REFUSED")
    report["reader_calls"] = len(world.reader.calls)
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--domain", required=True, choices=("library",))
    parser.add_argument("--phase", required=True)
    parser.add_argument("--layout", required=True, choices=("standard", "field"))
    parser.add_argument("--work", required=True)
    parser.add_argument("--options", default="{}")
    parser.add_argument("--locator", default="")
    parser.add_argument("--execution-id", default="")
    parser.add_argument("--candidate-config", default="")
    parser.add_argument("--locator-for-wrong-type", default="")
    args = parser.parse_args()
    options = cast(dict[str, object], json.loads(args.options))
    report = _library_phase(args.phase, args.layout, Path(args.work), options, args.locator or None)
    report.update(_origin())
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
