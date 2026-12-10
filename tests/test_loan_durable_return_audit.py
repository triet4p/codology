"""Audit facts at the durable ``Loan`` resolver/pin door, before dispatch.

Every expectation is read through a fresh read-only connection over the
business database — audit rows, ledger, outbox and business rows — never
through the invoker under test. The door under test is
``LoanDurableReturnInvoker``: refusals raised while the live snapshot,
pin, exact target or revision is checked must leave one ``DENIED`` fact
and no business write; a verified resolution must leave one
``ALLOW``/``STARTED`` fact before dispatch beside the engine's committed
fact; a committed request key replayed through the door adds no fact.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from loan_durable_return_support import (
    CREATED_LOAN,
    LAYOUTS,
    LIBRARIAN,
    RETURNED_ROW,
    STANDARD_PHYSICAL,
    build_invoker,
    build_lent_world,
    grant_permission,
    observe_business,
    open_ticket,
)

from codology.adapters.sqlite.audit import SqliteAuditRecorder
from examples.governed_read.loan_durable_return import LoanDurableReturnRefused
from examples.governed_read.loan_link_mapping import (
    STANDARD_LOAN_LINK_LAYOUT,
    LoanLinkLayout,
)
from examples.governed_read.loan_mapping import STANDARD_LOAN_LAYOUT, LoanLayout
from examples.governed_read.mapping import SCOPE, TENANT
from examples.governed_read.model import LOAN, RETURN


def _audit_rows(database: Path) -> list[tuple[object, ...]]:
    """Read every business audit fact through an independent connection."""
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
        connection.execute("PRAGMA query_only = ON")
        return list(
            connection.execute(
                "SELECT actor_ref, tenant_id, scopes_json, operation_kind, "
                "definition_identity, definition_version, decision_class, "
                "outcome_class, policy_revision, correlation_id, changes_json, "
                "supersedes_event_id FROM business_audit ORDER BY rowid"
            ).fetchall()
        )


def _seam_facts(database: Path, *, outcomes: tuple[str, ...]) -> list[tuple[object, ...]]:
    return [
        row
        for row in _audit_rows(database)
        if row[4] == RETURN.identity and row[5] == RETURN.version and row[7] in outcomes
    ]


def _assert_fact_shape(row: tuple[object, ...], *, decision: str, outcome: str) -> None:
    actor, tenant, scopes, kind, identity, version, row_decision, row_outcome, revision, *_ = row
    assert (actor, tenant, kind, identity, version, row_decision, row_outcome) == (
        LIBRARIAN,
        TENANT,
        "action_invoke",
        RETURN.identity,
        RETURN.version,
        decision,
        outcome,
    )
    assert json.loads(str(scopes)) == [SCOPE]
    assert isinstance(revision, str) and revision


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LAYOUTS)
def test_verified_resolution_records_started_beside_committed_and_replay_adds_none(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = build_lent_world(tmp_path, layout_name, loan_layout, link_layout, physical)
    locator = world.issuer.issue(CREATED_LOAN, "issue-audit-1")
    ticket, grants = open_ticket(world.host, LIBRARIAN, TENANT)
    invoker = build_invoker(world, ticket=ticket, grants=grants)

    result = invoker.return_from_locator(locator, request_key="audit-return-1", grants=grants)
    assert result.attempt.code == "COMMITTED"

    started = _seam_facts(world.host.database, outcomes=("STARTED",))
    committed = _seam_facts(world.host.database, outcomes=("COMMITTED",))
    assert len(started) == 1
    assert len(committed) == 1
    _assert_fact_shape(started[0], decision="ALLOW", outcome="STARTED")
    _assert_fact_shape(committed[0], decision="ALLOW", outcome="COMMITTED")
    assert json.loads(str(committed[0][10])) == [[LOAN.identity, CREATED_LOAN, 2]]
    # The committed fact joins the ledger row by its system correlation.
    with closing(
        sqlite3.connect(world.host.database.resolve().as_uri() + "?mode=ro", uri=True)
    ) as connection:
        execution_ids = [
            row[0]
            for row in connection.execute(
                "SELECT execution_id FROM request_ledger WHERE action = ?", (RETURN.identity,)
            ).fetchall()
        ]
    assert execution_ids == [committed[0][9]]
    assert RETURNED_ROW in observe_business(world.host.database, physical)

    # No fact may carry the locator, the request key or a field value.
    serialized = json.dumps(_audit_rows(world.host.database))
    assert locator not in serialized
    assert "audit-return-1" not in serialized
    assert "loan-new" not in serialized

    # Replaying the committed request key through the door is a stale
    # refusal that mints no further fact and changes no business row.
    facts_before = _audit_rows(world.host.database)
    business_before = observe_business(world.host.database, physical)
    with pytest.raises(LoanDurableReturnRefused):
        invoker.return_from_locator(locator, request_key="audit-return-1", grants=grants)
    assert _audit_rows(world.host.database) == facts_before
    assert observe_business(world.host.database, physical) == business_before


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LAYOUTS)
def test_pin_refusal_at_the_door_records_one_denied_without_business_read(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = build_lent_world(tmp_path, layout_name, loan_layout, link_layout, physical)
    locator = world.issuer.issue(CREATED_LOAN, "issue-audit-pin")
    before = observe_business(world.host.database, physical)
    ticket, grants = open_ticket(world.host, LIBRARIAN, TENANT)
    invoker = build_invoker(world, ticket=ticket, grants=grants, pin_reference="missing-pin")

    with pytest.raises(LoanDurableReturnRefused):
        invoker.return_from_locator(locator, request_key="audit-pin-1", grants=grants)

    denied = _seam_facts(world.host.database, outcomes=("DENIED",))
    assert len(denied) == 1
    _assert_fact_shape(denied[0], decision="DENIED", outcome="DENIED")
    assert _seam_facts(world.host.database, outcomes=("STARTED", "COMMITTED")) == []
    assert world.reader.calls == []
    assert observe_business(world.host.database, physical) == before

    # The recorded fact is readable back through the recorder seam itself.
    recorder = SqliteAuditRecorder(world.host.database, "business_audit", 5.0)
    found = recorder.find_correlation(str(denied[0][9]))
    assert [fact.event_id for fact in found] and found[0].outcome_class == "DENIED"


def test_revoked_read_grant_at_the_door_records_denied_without_dispatch(tmp_path: Path) -> None:
    world = build_lent_world(
        tmp_path,
        "primary",
        STANDARD_LOAN_LAYOUT,
        STANDARD_LOAN_LINK_LAYOUT,
        STANDARD_PHYSICAL,
    )
    locator = world.issuer.issue(CREATED_LOAN, "issue-audit-revoke")
    before = observe_business(world.host.database, STANDARD_PHYSICAL)

    world.host.authority.revoke_permission(
        LIBRARIAN, TENANT, "query", LOAN.identity, "read", SCOPE, actor="operator"
    )
    ticket, grants = open_ticket(world.host, LIBRARIAN, TENANT)
    invoker = build_invoker(world, ticket=ticket, grants=grants)
    with pytest.raises(LoanDurableReturnRefused):
        invoker.return_from_locator(locator, request_key="audit-revoke-1", grants=grants)

    denied = _seam_facts(world.host.database, outcomes=("DENIED",))
    assert len(denied) == 1
    _assert_fact_shape(denied[0], decision="DENIED", outcome="DENIED")
    assert world.reader.calls == []
    assert observe_business(world.host.database, STANDARD_PHYSICAL) == before

    # Restoring the grant lets the same locator dispatch normally.
    grant_permission(world.host, LIBRARIAN, TENANT, "query", LOAN.identity, "read")
    ticket2, grants2 = open_ticket(world.host, LIBRARIAN, TENANT)
    restored = build_invoker(world, ticket=ticket2, grants=grants2)
    outcome = restored.return_from_locator(
        locator, request_key="audit-revoke-2", grants=grants2
    ).attempt.code
    assert outcome == "COMMITTED"
    assert len(_seam_facts(world.host.database, outcomes=("STARTED",))) == 1
    assert len(_seam_facts(world.host.database, outcomes=("COMMITTED",))) == 1
