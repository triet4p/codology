"""Library durable return across a pin-reference default flip.

The locator is issued under the baseline pin reference, then the catalog
default flips to the extended reference. Resolution must still use the
reference stored in the locator record and return the exact lent loan;
a catalog without the stored reference refuses rather than substituting
the default. Expectations come from raw read-only observers.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import cast

import pytest
from loan_durable_return_support import (
    CREATED_LOAN,
    LIBRARIAN,
    PIN_REFERENCE,
    RESOLVER_HOST,
    RETURNED_ROW,
    SCOPE_OTHER,
    PinCatalog,
    build_invoker,
    build_lent_world,
    grant_permission,
    observe_business,
    observe_record,
    open_ticket,
    trusted_pin,
)
from loan_durable_return_support import (
    LAYOUTS as LIBRARY_LAYOUTS,
)
from pending_default_support import record_case, write_report

from examples.governed_read.loan_durable_return import LoanDurableReturnRefused
from examples.governed_read.loan_link_mapping import LoanLinkLayout
from examples.governed_read.loan_mapping import LoanLayout
from examples.governed_read.mapping import TENANT
from examples.governed_read.model import LOAN, RETURN

EXTENDED_REFERENCE = "library-return-pin-extended"


@pytest.fixture(autouse=True, scope="session")
def _write_library_report() -> Iterator[None]:
    yield
    report_path = os.environ.get("CODOLOGY_PENDING_DEFAULT_REPORT")
    if report_path:
        write_report(report_path)


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LIBRARY_LAYOUTS)
def test_library_locator_returns_exact_loan_after_default_flip(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = build_lent_world(tmp_path, layout_name, loan_layout, link_layout, physical)
    locator = world.issuer.issue(CREATED_LOAN, "issue-flip-1")
    record = observe_record(world.store_path, locator, RESOLVER_HOST)
    assert record.pin_reference == PIN_REFERENCE
    assert record.target.definition_identity == LOAN.identity
    assert record.target.definition_version == LOAN.version
    assert record.target.observed_revision == 2

    pin = trusted_pin()
    catalog = PinCatalog(pin, references={PIN_REFERENCE: pin, EXTENDED_REFERENCE: pin})
    ticket, grants = open_ticket(world.host, LIBRARIAN, TENANT)
    invoker = build_invoker(world, pins=catalog, ticket=ticket, grants=grants)
    result = invoker.return_from_locator(locator, request_key="return-flip-1", grants=grants)
    assert result.attempt.code == "COMMITTED"

    after = observe_business(world.host.database, physical)
    assert RETURNED_ROW in after
    ledger = [row for row in after if len(row) == 6 and row[2] == RETURN.identity]
    assert ledger == [(TENANT, LIBRARIAN, RETURN.identity, "return-flip-1", "1.0.0", "COMMITTED")]
    with closing(
        sqlite3.connect(world.host.database.resolve().as_uri() + "?mode=ro", uri=True)
    ) as connection:
        assert connection.execute("SELECT COUNT(*) FROM outbox").fetchone() == (0,)
    record_case(
        "library_return.after_default_flip",
        "library",
        "standard" if layout_name == "primary" else "field_remap",
        verdict="PASS",
        default_at_issue=PIN_REFERENCE,
        default_after_flip=EXTENDED_REFERENCE,
        stored_pin_reference=record.pin_reference,
        target=f"{LOAN.identity}@{LOAN.version}",
        observed_revision=record.target.observed_revision,
        handler_calls_delta=1,
        ledger_rows=1,
        reader_calls=[list(map(str, call)) for call in world.reader.calls],
    )


def test_library_missing_baseline_pin_refuses_without_fallback(tmp_path: Path) -> None:
    layout_name, loan_layout, link_layout, physical = cast(
        tuple[str, LoanLayout, LoanLinkLayout, dict[str, str]], LIBRARY_LAYOUTS[1].values
    )
    world = build_lent_world(tmp_path, layout_name, loan_layout, link_layout, physical)
    locator = world.issuer.issue(CREATED_LOAN, "issue-flip-missing-1")
    before = observe_business(world.host.database, physical)
    readers_before = len(world.reader.calls)

    pin = trusted_pin()
    ticket, grants = open_ticket(world.host, LIBRARIAN, TENANT)
    missing = build_invoker(
        world,
        pins=PinCatalog(pin, references={EXTENDED_REFERENCE: pin}),
        ticket=ticket,
        grants=grants,
    )
    with pytest.raises(LoanDurableReturnRefused):
        missing.return_from_locator(locator, request_key="return-flip-missing-1", grants=grants)
    assert len(world.reader.calls) == readers_before
    assert observe_business(world.host.database, physical) == before

    both = build_invoker(
        world,
        pins=PinCatalog(pin, references={PIN_REFERENCE: pin, EXTENDED_REFERENCE: pin}),
        ticket=ticket,
        grants=grants,
    )
    result = both.return_from_locator(locator, request_key="return-flip-missing-1", grants=grants)
    assert result.attempt.code == "COMMITTED"
    after = observe_business(world.host.database, physical)
    assert RETURNED_ROW in after
    record_case(
        "refusal.library_missing_stored_pin",
        "library",
        "field_remap",
        verdict="PASS",
        refusal="stored pin reference absent from catalog; default reference not substituted",
        default_at_issue=PIN_REFERENCE,
        default_after_flip=EXTENDED_REFERENCE,
        reader_calls_delta=1,
        handler_calls_delta=1,
        ledger_rows=1,
    )


def test_library_wrong_pin_and_wrong_scope_refuse(tmp_path: Path) -> None:
    layout_name, loan_layout, link_layout, physical = cast(
        tuple[str, LoanLayout, LoanLinkLayout, dict[str, str]], LIBRARY_LAYOUTS[1].values
    )
    world = build_lent_world(tmp_path, layout_name, loan_layout, link_layout, physical)
    locator = world.issuer.issue(CREATED_LOAN, "issue-flip-wrong-1")
    before = observe_business(world.host.database, physical)
    ticket, grants = open_ticket(world.host, LIBRARIAN, TENANT)

    wrong_kind = build_invoker(
        world, pins=PinCatalog(trusted_pin(kind="Function")), ticket=ticket, grants=grants
    )
    with pytest.raises(LoanDurableReturnRefused):
        wrong_kind.return_from_locator(locator, request_key="return-flip-wrong-1", grants=grants)
    assert world.reader.calls == []
    assert observe_business(world.host.database, physical) == before

    world.host.authority.create_account(
        "guide-scoped-flip",
        "guide-scoped-flip@example.test",
        actor="operator",
        credential_hash="local-test-hash",
    )
    world.host.authority.add_membership("guide-scoped-flip", TENANT, actor="operator")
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
            world.host,
            "guide-scoped-flip",
            TENANT,
            operation,
            definition,
            action,
            scope=SCOPE_OTHER,
        )
    scoped_ticket, scoped_grants = open_ticket(world.host, "guide-scoped-flip", TENANT)
    wrong_scope = build_invoker(world, ticket=scoped_ticket, grants=scoped_grants)
    with pytest.raises(LoanDurableReturnRefused):
        wrong_scope.return_from_locator(
            locator, request_key="return-flip-scope-1", grants=scoped_grants
        )
    assert world.reader.calls == []
    assert observe_business(world.host.database, physical) == before
    record_case(
        "refusal.library_wrong_pin_and_scope",
        "library",
        "field_remap",
        verdict="PASS",
        refusal="wrong pin kind; read authority only at another scope",
        reader_calls_delta=0,
        handler_calls_delta=0,
        ledger_rows=0,
    )
