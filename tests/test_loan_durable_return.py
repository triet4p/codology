"""Durable ``Loan`` locator: issue under live authority, return after restart.

Every expectation is observed through fresh read-only connections using a
physical map written in this file — business rows, registry, ledger, outbox
and the locator store — never through the module under test. The loan starts
as a real draft lent through the real ``LendBook`` gate. Restart means new
host objects and a fresh session over the same files; cross-host means a
second host built from the same files with its own enrolled resolver
identity, while the issuer session ticket is refused there.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from loan_durable_return_support import (
    CREATED_LOAN,
    HOST_NAMESPACE,
    ISSUER_CREDENTIAL,
    ISSUER_HOST,
    LAYOUTS,
    LIBRARIAN,
    LIBRARIAN_CHANNEL,
    LIBRARIAN_CHILD,
    NAMESPACE,
    NOW,
    OTHER_TENANT,
    PIN_REFERENCE,
    RESOLVER_CREDENTIAL,
    RESOLVER_HOST,
    RETURNED_ROW,
    SCOPE_OTHER,
    TRUST_ROOT,
    PinCatalog,
    build_invoker,
    build_lent_world,
    build_world,
    create_draft,
    grant_permission,
    observe_business,
    observe_record,
    open_ticket,
    record_count,
    return_direct,
    trusted_pin,
)

from codology.adapters.sqlite.durable_store import SQLiteDurableLocatorStore
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.sqlite.typed_provider import TypedProvider
from codology.host.authority.principal import PrincipalBoundary
from codology.host.authority.resolver_trust import ResolverTrustStore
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
from codology.read.durable_locator import LocatorTarget, new_locator_record
from examples.governed_read import model, wiring
from examples.governed_read.loan_durable_return import (
    LOAN_PROJECTION,
    RETURN_PIN_OPERATION,
    LoanDurableReturnRefused,
    LoanLocatorIssuer,
    loan_value_codec,
)
from examples.governed_read.loan_link_mapping import (
    LoanLinkLayout,
    prove_loan_link_write_binding,
)
from examples.governed_read.loan_mapping import LoanLayout
from examples.governed_read.mapping import SCOPE, TENANT, bindings_for
from examples.governed_read.model import BOOK, LOAN, RETURN, SESSION


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LAYOUTS)
def test_locator_returns_after_restart_with_fresh_session(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = build_lent_world(tmp_path, layout_name, loan_layout, link_layout, physical)
    before_issue = observe_business(world.host.database, physical)
    locator = world.issuer.issue(CREATED_LOAN, "issue-return-1")
    assert CREATED_LOAN not in locator and PIN_REFERENCE not in locator
    assert observe_business(world.host.database, physical) == before_issue
    assert record_count(world.store_path) == 1

    # Independent observer: a fresh store connection reads the stored record.
    record = observe_record(world.store_path, locator, RESOLVER_HOST)
    assert record.namespace_id == NAMESPACE
    assert record.issuer_id == ISSUER_HOST
    assert record.audience == RESOLVER_HOST
    assert record.pin_reference == PIN_REFERENCE
    assert record.target.kind == "object"
    assert record.target.definition_identity == LOAN.identity
    assert record.target.definition_version == LOAN.version
    assert record.target.host_namespace == HOST_NAMESPACE
    assert record.target.tenant == TENANT
    assert record.target.scope == SCOPE
    assert record.target.canonical_key == CREATED_LOAN
    assert record.target.observed_revision == 2

    ticket, grants = open_ticket(world.host, LIBRARIAN, TENANT)
    invoker = build_invoker(world, ticket=ticket, grants=grants)
    result = invoker.return_from_locator(locator, request_key="return-request-1", grants=grants)
    assert result.attempt.code == "COMMITTED"
    after = observe_business(world.host.database, physical)
    assert RETURNED_ROW in after
    assert (LOAN.identity, TENANT, CREATED_LOAN, "active") in after
    ledger = [row for row in after if len(row) == 6 and row[2] == RETURN.identity]
    assert ledger == [
        (TENANT, LIBRARIAN, RETURN.identity, "return-request-1", "1.0.0", "COMMITTED")
    ]
    with closing(
        sqlite3.connect(world.host.database.resolve().as_uri() + "?mode=ro", uri=True)
    ) as connection:
        assert connection.execute("SELECT COUNT(*) FROM outbox").fetchone() == (0,)
    assert world.reader.calls == [(LOAN, CREATED_LOAN, TENANT, SCOPE, LOAN_PROJECTION)]


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LAYOUTS)
def test_locator_returns_on_enrolled_cross_host_and_old_session_is_refused(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = build_lent_world(tmp_path, layout_name, loan_layout, link_layout, physical)
    locator = world.issuer.issue(CREATED_LOAN, "issue-return-cross-host")
    before = observe_business(world.host.database, physical)

    host2 = wiring.build(tmp_path, model.LIBRARY, layout=layout_name, create=False)
    raw2 = SQLiteProvider(host2.database, SESSION, bindings_for(model.LIBRARY, layout_name))
    proof2 = prove_loan_link_write_binding(
        linked=model.LIBRARY.declarations,
        bindings=bindings_for(model.LIBRARY, layout_name),
        database=host2.database,
        provider=raw2,
        layout=link_layout,
    )
    trust2 = ResolverTrustStore(world.trust_path)
    store2 = SQLiteDurableLocatorStore(
        world.store_path, namespace_id=NAMESPACE, trust_root=TRUST_ROOT
    )

    # The issuer-host ticket means nothing to the reopened host registry.
    stale_invoker = build_invoker(
        world,
        host=host2,
        raw=raw2,
        proof=proof2,
        store=store2,
        trust=trust2,
        ticket=world.ticket,
        grants=world.grants,
    )
    with pytest.raises(LoanDurableReturnRefused):
        stale_invoker.return_from_locator(
            locator, request_key="return-cross-host", grants=world.grants
        )
    assert observe_business(world.host.database, physical) == before
    assert world.reader.calls == []

    ticket2, grants2 = open_ticket(host2, LIBRARIAN, TENANT)
    invoker2 = build_invoker(
        world,
        host=host2,
        raw=raw2,
        proof=proof2,
        store=store2,
        trust=trust2,
        ticket=ticket2,
        grants=grants2,
    )
    result = invoker2.return_from_locator(locator, request_key="return-cross-host", grants=grants2)
    assert result.attempt.code == "COMMITTED"
    after = observe_business(world.host.database, physical)
    assert RETURNED_ROW in after
    assert [row for row in after if len(row) == 6 and row[2] == RETURN.identity] == [
        (TENANT, LIBRARIAN, RETURN.identity, "return-cross-host", "1.0.0", "COMMITTED")
    ]


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LAYOUTS)
def test_missing_and_wrong_pins_refuse_before_the_business_read(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = build_lent_world(tmp_path, layout_name, loan_layout, link_layout, physical)

    # Issuance under a wrong-kind pin writes no record.
    wrong_generic = HostDurableLocatorIssuer(
        world.store,
        world.trust,
        namespace_id=NAMESPACE,
        issuer_credential=ISSUER_CREDENTIAL,
        host_namespace=HOST_NAMESPACE,
        lineage="library-return",
        pin_reference=PIN_REFERENCE,
        operation=RETURN_PIN_OPERATION,
        pins=PinCatalog(trusted_pin(kind="Function")),
        clock=lambda: NOW,
    )
    typed = TypedProvider(
        world.raw, (loan_value_codec(world.proof.layout),), database=world.host.database
    )
    wrong_issuer = LoanLocatorIssuer(
        typed,
        world.host.policy,
        world.ticket,
        world.host.lifecycle_registry,
        wrong_generic,
        child=LIBRARIAN_CHILD,
        channel=LIBRARIAN_CHANNEL,
    )
    with pytest.raises(DurableLocatorIssueRefused):
        wrong_issuer.issue(CREATED_LOAN, "issue-wrong-pin")
    assert record_count(world.store_path) == 0

    locator = world.issuer.issue(CREATED_LOAN, "issue-return-pin")
    before = observe_business(world.host.database, physical)
    ticket, grants = open_ticket(world.host, LIBRARIAN, TENANT)

    changed_ref = build_invoker(world, pin_reference="different-pin", ticket=ticket, grants=grants)
    with pytest.raises(LoanDurableReturnRefused):
        changed_ref.return_from_locator(locator, request_key="r-pin-1", grants=grants)

    wrong_kind = build_invoker(
        world, pins=PinCatalog(trusted_pin(kind="Function")), ticket=ticket, grants=grants
    )
    with pytest.raises(LoanDurableReturnRefused):
        wrong_kind.return_from_locator(locator, request_key="r-pin-2", grants=grants)

    unpinned = new_locator_record(
        namespace_id=NAMESPACE,
        issuer_id=ISSUER_HOST,
        lineage="library-return",
        audience=RESOLVER_HOST,
        target=LocatorTarget(
            kind="object",
            definition_identity=LOAN.identity,
            definition_version=LOAN.version,
            host_namespace=HOST_NAMESPACE,
            tenant=TENANT,
            canonical_key=CREATED_LOAN,
            scope=SCOPE,
            observed_revision=2,
        ),
        pin_reference=None,
    )
    unpinned_locator = world.store.persist(unpinned, "synthetic-missing-pin")
    good = build_invoker(world, ticket=ticket, grants=grants)
    with pytest.raises(LoanDurableReturnRefused):
        good.return_from_locator(unpinned_locator, request_key="r-pin-3", grants=grants)

    assert world.reader.calls == []
    assert observe_business(world.host.database, physical) == before


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LAYOUTS)
def test_altered_record_missing_and_revoked_enrollment_and_wrong_audience_refuse_early(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = build_lent_world(tmp_path, layout_name, loan_layout, link_layout, physical)
    locator = world.issuer.issue(CREATED_LOAN, "issue-return-trust")
    before = observe_business(world.host.database, physical)
    ticket, grants = open_ticket(world.host, LIBRARIAN, TENANT)

    unenrolled = build_invoker(
        world, credential="never-enrolled-credential", ticket=ticket, grants=grants
    )
    with pytest.raises(LoanDurableReturnRefused):
        unenrolled.return_from_locator(locator, request_key="r-trust-1", grants=grants)
    assert world.reader.calls == []

    other_trust = ResolverTrustStore(tmp_path / "trust-other.sqlite3")
    other_trust.initialize()
    other_trust.enroll(
        host_id="library-resolver-b",
        role="resolver",
        namespace=NAMESPACE,
        audience="library-resolver-b",
        credential="library-resolver-b-credential",
        expires_at=NOW + 1_000,
    )
    wrong_audience = build_invoker(
        world,
        host_id="library-resolver-b",
        credential="library-resolver-b-credential",
        trust=other_trust,
        ticket=ticket,
        grants=grants,
    )
    with pytest.raises(LoanDurableReturnRefused):
        wrong_audience.return_from_locator(locator, request_key="r-trust-2", grants=grants)
    assert world.reader.calls == []

    world.trust.revoke(ISSUER_HOST)
    revoked_issuer = build_invoker(world, ticket=ticket, grants=grants)
    with pytest.raises(LoanDurableReturnRefused):
        revoked_issuer.return_from_locator(locator, request_key="r-trust-3", grants=grants)
    assert world.reader.calls == []
    assert observe_business(world.host.database, physical) == before

    world2_trust = ResolverTrustStore(world.trust_path)
    world2_trust.revoke(RESOLVER_HOST)
    revoked_resolver = build_invoker(world, trust=world2_trust, ticket=ticket, grants=grants)
    with pytest.raises(LoanDurableReturnRefused):
        revoked_resolver.return_from_locator(locator, request_key="r-trust-4", grants=grants)
    assert world.reader.calls == []

    with closing(sqlite3.connect(world.store_path)) as connection:
        connection.execute(
            "UPDATE durable_locator_record SET integrity = ? WHERE record_id = ?",
            (b"0" * 32, locator),
        )
        connection.commit()
    tampered = build_invoker(
        world, trust=ResolverTrustStore(world.trust_path), ticket=ticket, grants=grants
    )
    with pytest.raises(LoanDurableReturnRefused):
        tampered.return_from_locator(locator, request_key="r-trust-5", grants=grants)
    assert world.reader.calls == []
    assert observe_business(world.host.database, physical) == before


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LAYOUTS)
def test_wrong_tenant_wrong_scope_and_wrong_type_refuse_before_dispatch(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = build_lent_world(tmp_path, layout_name, loan_layout, link_layout, physical)
    locator = world.issuer.issue(CREATED_LOAN, "issue-return-identity")
    before = observe_business(world.host.database, physical)

    # Wrong tenant: a subject whose live tenant is not the record tenant.
    world.host.authority.create_tenant(OTHER_TENANT, "Other tenant", actor="operator")
    world.host.authority.add_membership(LIBRARIAN, OTHER_TENANT, actor="operator")
    for operation, definition, action in (
        ("invoke", RETURN.identity, "return"),
        ("query", LOAN.identity, "read"),
        ("projection", LOAN.identity, "projection"),
        ("projection", LOAN.identity, "label"),
        ("projection", LOAN.identity, "status"),
        ("order", LOAN.identity, "label"),
        ("cursor", LOAN.identity, "cursor"),
        ("write", LOAN.identity, "status"),
    ):
        grant_permission(world.host, LIBRARIAN, OTHER_TENANT, operation, definition, action)
    other_ticket, other_grants = open_ticket(world.host, LIBRARIAN, OTHER_TENANT)
    wrong_tenant = build_invoker(world, ticket=other_ticket, grants=other_grants)
    with pytest.raises(LoanDurableReturnRefused):
        wrong_tenant.return_from_locator(locator, request_key="r-tenant", grants=other_grants)
    assert world.reader.calls == []

    # Wrong scope: read authority exists only at another scope.
    world.host.authority.create_account(
        "guide-scoped",
        "guide-scoped@example.test",
        actor="operator",
        credential_hash="local-test-hash",
    )
    world.host.authority.add_membership("guide-scoped", TENANT, actor="operator")
    for operation, definition, action in (
        ("invoke", RETURN.identity, "return"),
        ("query", LOAN.identity, "read"),
        ("projection", LOAN.identity, "projection"),
        ("projection", LOAN.identity, "label"),
        ("projection", LOAN.identity, "status"),
        ("order", LOAN.identity, "label"),
        ("cursor", LOAN.identity, "cursor"),
        ("write", LOAN.identity, "status"),
    ):
        grant_permission(
            world.host, "guide-scoped", TENANT, operation, definition, action, scope=SCOPE_OTHER
        )
    scoped_ticket, scoped_grants = open_ticket(world.host, "guide-scoped", TENANT)
    wrong_scope = build_invoker(world, ticket=scoped_ticket, grants=scoped_grants)
    with pytest.raises(LoanDurableReturnRefused):
        wrong_scope.return_from_locator(locator, request_key="r-scope", grants=scoped_grants)
    assert world.reader.calls == []

    # Wrong type: a resolver bound to Book refuses the Loan locator.
    ticket, grants = open_ticket(world.host, LIBRARIAN, TENANT)
    book_authority = HostReadAuthority(
        (
            HostReadResource(
                BOOK,
                f"{BOOK.identity}.read",
                (SCOPE,),
                frozenset({"projection"}),
                {"projection": ("label", "rank")},
            ),
        ),
        (),
    )
    book_contract = DurableResolveContract(
        authority=book_authority,
        reader=world.reader,
        keys=world.host.lifecycle_registry,  # type: ignore[arg-type]
        resources=(DurableResolveResource(BOOK, model.Book, ("label", "rank")),),
    )
    book_resolver = HostDurableLocatorResolver(
        book_contract,
        world.store,
        world.trust,
        namespace_id=NAMESPACE,
        host_id=RESOLVER_HOST,
        resolver_credential=RESOLVER_CREDENTIAL,
        host_namespace=HOST_NAMESPACE,
        pin_reference=PIN_REFERENCE,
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
    with pytest.raises(DurableResolveRefused):
        book_resolver.resolve(
            locator, snapshot=snapshot, expected_definition=BOOK, revision="exact"
        )
    assert world.reader.calls == []

    invoker = build_invoker(world, ticket=ticket, grants=grants)
    with pytest.raises(LoanDurableReturnRefused):
        invoker.return_from_locator("not-a-locator", request_key="r-type", grants=grants)
    assert observe_business(world.host.database, physical) == before


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LAYOUTS)
def test_stale_locator_and_revoked_permissions_refuse_without_mutation(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = build_lent_world(tmp_path, layout_name, loan_layout, link_layout, physical)
    locator = world.issuer.issue(CREATED_LOAN, "issue-return-stale")
    assert return_direct(world) == "COMMITTED"
    after_direct = observe_business(world.host.database, physical)

    ticket, grants = open_ticket(world.host, LIBRARIAN, TENANT)
    stale = build_invoker(world, ticket=ticket, grants=grants)
    with pytest.raises(LoanDurableReturnRefused):
        stale.return_from_locator(locator, request_key="r-stale", grants=grants)
    assert len(world.reader.calls) == 1
    assert observe_business(world.host.database, physical) == after_direct


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LAYOUTS)
def test_revoked_read_and_invoke_permissions_refuse_before_any_write(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = build_lent_world(tmp_path, layout_name, loan_layout, link_layout, physical)
    locator = world.issuer.issue(CREATED_LOAN, "issue-return-revoked")
    before = observe_business(world.host.database, physical)

    world.host.authority.revoke_permission(
        LIBRARIAN, TENANT, "query", LOAN.identity, "read", SCOPE, actor="operator"
    )
    ticket, grants = open_ticket(world.host, LIBRARIAN, TENANT)
    revoked_read = build_invoker(world, ticket=ticket, grants=grants)
    with pytest.raises(LoanDurableReturnRefused):
        revoked_read.return_from_locator(locator, request_key="r-revoked-read", grants=grants)
    assert world.reader.calls == []
    assert observe_business(world.host.database, physical) == before

    grant_permission(world.host, LIBRARIAN, TENANT, "query", LOAN.identity, "read")
    world.host.authority.revoke_permission(
        LIBRARIAN, TENANT, "invoke", RETURN.identity, "return", SCOPE, actor="operator"
    )
    ticket2, grants2 = open_ticket(world.host, LIBRARIAN, TENANT)
    revoked_invoke = build_invoker(world, ticket=ticket2, grants=grants2)
    with pytest.raises(LoanDurableReturnRefused):
        revoked_invoke.return_from_locator(locator, request_key="r-revoked-invoke", grants=grants2)
    assert observe_business(world.host.database, physical) == before


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LAYOUTS)
def test_issuance_refuses_a_draft_or_unknown_loan_without_a_record(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = build_world(tmp_path, layout_name, loan_layout, link_layout, physical)
    create_draft(world, key="L-10")
    before = observe_business(world.host.database, physical)
    with pytest.raises(DurableLocatorIssueRefused):
        world.issuer.issue("L-10", "issue-draft")
    with pytest.raises(DurableLocatorIssueRefused):
        world.issuer.issue("L-404", "issue-unknown")
    assert record_count(world.store_path) == 0
    assert observe_business(world.host.database, physical) == before
