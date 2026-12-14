"""Focused checks for the concrete ``ReturnLoan`` Action on SQLite.

Every expectation below is observed through a fresh read-only connection
using a physical map written in this file — business rows, registry
records, the request ledger and the outbox — never through the module
under test. The loan each happy path returns is created through the real
draft-creation writer and lent through the real ``LendBook`` gate, never
reseeded. Typed-read confirmation uses the active-set typed provider under
the ``Loan`` read grant alone, independent of the return invoke/write grants.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

import pytest

from codology.adapters.sqlite.guarded_sql import WriteStatement
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.host.authority.login import LoginIdentity
from codology.host.authority.principal import PrincipalBoundary
from codology.host.authority.session import HostSession, SessionGrantSet
from codology.model.snapshot import DefinitionKey
from codology.read.query import OrderBy, QueryRequest, ReadGrant
from codology.read.typed_object import KeyEntry
from examples.governed_read import model, wiring
from examples.governed_read.loan_creation import normalize_loan_creation
from examples.governed_read.loan_creation_admission import admit_loan_creation
from examples.governed_read.loan_creation_write import create_loan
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
from examples.governed_read.loan_returning import LoanReturnRefused, return_loan
from examples.governed_read.mapping import SCOPE, TENANT, bindings_for
from examples.governed_read.model import BOOK, LEND, LOAN, MEMBER, RETURN, SESSION

LIBRARIAN = "guide-librarian"
LIBRARIAN_CHILD = "guide-librarian-child"
LIBRARIAN_CHANNEL = "guide-librarian-channel"
CREATOR = "guide-creator"
CREATOR_CHILD = "guide-creator-child"
CREATOR_CHANNEL = "guide-creator-channel"
OTHER_TENANT = "tenant-other"
REQUEST_KEY = "return-request-1"
CREATED_LOAN = "L-9"
CREATED_BOOK = "B-3"
CREATED_MEMBER = "M-2"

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


@dataclass(frozen=True, slots=True)
class _World:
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


def _world(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> _World:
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
        ("query", MEMBER.identity, "read"),
        ("query", LOAN.identity, "read"),
        ("query", BOOK.identity, "read"),
        ("write", LOAN.identity, "status"),
        ("write", LOAN.identity, "book"),
    ):
        host.authority.grant_permission(
            LIBRARIAN, TENANT, operation, definition, action, SCOPE, actor="operator"
        )
    host.authority.grant_permission(
        CREATOR, TENANT, "write", LOAN.identity, "create", SCOPE, actor="operator"
    )
    ticket = host.registry.open(
        LoginIdentity(LIBRARIAN, 1), tenant=TENANT, child=LIBRARIAN_CHILD, channel=LIBRARIAN_CHANNEL
    )
    grants = host.registry.authorize(ticket, child=LIBRARIAN_CHILD, channel=LIBRARIAN_CHANNEL)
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
    return _World(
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
    )


def _snapshot(database: Path, physical: dict[str, str]) -> tuple[tuple[object, ...], ...]:
    """Independent read-only observation of every table the return may touch."""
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


def _foreign_key_violations(database: Path) -> list[tuple[object, ...]]:
    uri = f"{database.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        connection.execute("PRAGMA query_only = ON")
        return [tuple(row) for row in connection.execute("PRAGMA foreign_key_check").fetchall()]


def _ref(
    world: _World,
    definition: DefinitionKey,
    key: str,
    *,
    tenant: str = TENANT,
    scopes: tuple[str, ...] = (SCOPE,),
) -> object:
    grant = ReadGrant(LIBRARIAN, definition, tenant, scopes, f"{definition.identity}.read")
    order_field = "rank" if definition == BOOK else "label"
    page = world.raw.fetch(
        QueryRequest(
            definition=definition,
            grant=grant,
            predicate=None,
            order=OrderBy(order_field),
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
    raise AssertionError(f"no issued ref for {definition.identity} {key!r}")


def _create_draft(world: _World, key: str = CREATED_LOAN, member: str = CREATED_MEMBER) -> None:
    admission = admit_loan_creation(
        boundary=PrincipalBoundary(world.host.policy),
        ticket=world.creator_ticket,
        child=CREATOR_CHILD,
        channel=CREATOR_CHANNEL,
        grants=world.creator_grants,
        values=normalize_loan_creation({"label": "loan-new", "member": member}),
        tenant=TENANT,
        scope=SCOPE,
    )
    create_loan(
        admission=admission,
        key=key,
        provider=world.raw,
        registry=world.host.lifecycle_registry,
        layout=world.loan_layout,
    )


def _lend_created(world: _World) -> None:
    result = lend_loan_book(
        boundary=PrincipalBoundary(world.host.policy),
        ticket=world.ticket,
        child=LIBRARIAN_CHILD,
        channel=LIBRARIAN_CHANNEL,
        grants=world.grants,
        linked=model.LIBRARY.declarations,
        provider=world.raw,
        registry=world.host.lifecycle_registry,
        proof=world.proof,
        loan_ref=_ref(world, LOAN, CREATED_LOAN),
        book_ref=_ref(world, BOOK, CREATED_BOOK),
        request_key="lend-request-1",
        scopes=(SCOPE,),
    )
    assert result.attempt.code == "COMMITTED"


def _return(
    world: _World,
    loan_ref: object,
    *,
    request_key: str = REQUEST_KEY,
    provider: SQLiteProvider | None = None,
) -> str:
    try:
        result = return_loan(
            boundary=PrincipalBoundary(world.host.policy),
            ticket=world.ticket,
            child=LIBRARIAN_CHILD,
            channel=LIBRARIAN_CHANNEL,
            grants=world.grants,
            linked=model.LIBRARY.declarations,
            provider=world.raw if provider is None else provider,
            registry=world.host.lifecycle_registry,
            proof=world.proof,
            loan_ref=loan_ref,
            request_key=request_key,
            scopes=(SCOPE,),
        )
    except LoanReturnRefused:
        return "REFUSED"
    return str(result.attempt.code)


def _revoke_at_write(world: _World) -> SQLiteProvider:
    fired: list[bool] = []

    def observer(_statement: WriteStatement) -> None:
        if fired:
            return
        fired.append(True)
        world.host.authority.revoke_permission(
            LIBRARIAN, TENANT, "write", LOAN.identity, "status", SCOPE, actor="operator"
        )

    return SQLiteProvider(
        world.host.database,
        SESSION,
        bindings_for(model.LIBRARY, world.layout_name),
        write_observer=observer,
    )


def _insert_other_tenant_loan(world: _World) -> None:
    """Same ``L-1`` key under another tenant, with its own member and book."""
    physical = world.physical
    with closing(sqlite3.connect(world.host.database)) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(
            f'INSERT INTO "{physical["member_table"]}" '
            f'("{physical["key"]}", "{physical["tenant"]}", "{physical["scope"]}", '
            f'"{physical["label"]}", "{physical["revision"]}") VALUES (?, ?, ?, ?, 1)',
            ("M-1", OTHER_TENANT, SCOPE, "member-other"),
        )
        connection.execute(
            f'INSERT INTO "{physical["book_table"]}" '
            f'("{physical["key"]}", "{physical["tenant"]}", "{physical["scope"]}", '
            f'"{physical["label"]}", "{physical["rank"]}", "{physical["revision"]}") '
            "VALUES (?, ?, ?, ?, ?, 1)",
            ("B-1", OTHER_TENANT, SCOPE, "book-other", 6),
        )
        connection.execute(
            f'INSERT INTO "{physical["loan_table"]}" '
            f'("{physical["key"]}", "{physical["tenant"]}", "{physical["scope"]}", '
            f'"{physical["label"]}", "{physical["status"]}", "{physical["revision"]}", '
            f'"{physical["owner"]}", "{physical["title"]}") VALUES (?, ?, ?, ?, ?, 1, ?, ?)',
            ("L-1", OTHER_TENANT, SCOPE, "loan-other", "LENT", "M-1", "B-1"),
        )
        connection.commit()
    for definition, key in ((MEMBER, "M-1"), (BOOK, "B-1"), (LOAN, "L-1")):
        world.host.lifecycle_registry.issue(KeyEntry(definition, OTHER_TENANT, key))


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LAYOUTS)
def test_return_created_lent_loan_commits_state_revision_ledger_and_typed_read(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, loan_layout, link_layout, physical)
    _create_draft(world)
    _lend_created(world)
    before = _snapshot(world.host.database, physical)
    assert (
        TENANT,
        CREATED_LOAN,
        SCOPE,
        "loan-new",
        "LENT",
        2,
        CREATED_MEMBER,
        CREATED_BOOK,
    ) in before

    loan_ref = _ref(world, LOAN, CREATED_LOAN)
    code = _return(world, loan_ref)

    assert code == "COMMITTED"
    after = _snapshot(world.host.database, physical)
    # Status and revision move together; member/book history is untouched,
    # the loan stays an active registry record, and no effect is emitted.
    returned = (
        TENANT,
        CREATED_LOAN,
        SCOPE,
        "loan-new",
        "RETURNED",
        3,
        CREATED_MEMBER,
        CREATED_BOOK,
    )
    assert returned in after
    assert (LOAN.identity, TENANT, CREATED_LOAN, "active") in after
    ledger = [row for row in after if len(row) == 6 and row[2] == RETURN.identity]
    assert ledger == [(TENANT, LIBRARIAN, RETURN.identity, REQUEST_KEY, "1.0.0", "COMMITTED")]
    with closing(
        sqlite3.connect(world.host.database.resolve().as_uri() + "?mode=ro", uri=True)
    ) as connection:
        assert connection.execute("SELECT COUNT(*) FROM outbox").fetchone() == (0,)
    assert _foreign_key_violations(world.host.database) == []
    loan_rows_before = [row for row in before if len(row) == 8]
    loan_rows_after = [row for row in after if len(row) == 8]
    assert [row for row in loan_rows_after if row != returned] == [
        row for row in loan_rows_before if row[1] != CREATED_LOAN
    ]

    # Typed read under the Loan read grant alone, over the active set,
    # confirms the new state with its history fields intact.
    typed_grant = ReadGrant(LIBRARIAN, LOAN, TENANT, (SCOPE,), f"{LOAN.identity}.read")
    typed_page = world.raw.fetch(
        QueryRequest(
            definition=LOAN,
            grant=typed_grant,
            predicate=None,
            order=OrderBy("label"),
            after=None,
            limit=50,
            count_requested=False,
            traverse=None,
            cursor_scope="",
            active=world.host.lifecycle_registry.active_set(LOAN),
        )
    )
    typed_row = next(row for row in typed_page.rows if row.key == CREATED_LOAN)
    assert typed_row.values[physical["status"]] == "RETURNED"
    assert typed_row.values[physical["title"]] == CREATED_BOOK
    assert typed_row.values[physical["owner"]] == CREATED_MEMBER

    # Replay of the same request key and ref returns the committed result
    # without touching row, revision or ledger again.
    assert _return(world, loan_ref) == "COMMITTED"
    assert _snapshot(world.host.database, physical) == after


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LAYOUTS)
def test_return_does_not_need_member_or_book_authority(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, loan_layout, link_layout, physical)
    _create_draft(world)
    _lend_created(world)
    for operation, definition, action in (
        ("query", MEMBER.identity, "read"),
        ("query", BOOK.identity, "read"),
        ("write", LOAN.identity, "book"),
    ):
        world.host.authority.revoke_permission(
            LIBRARIAN, TENANT, operation, definition, action, SCOPE, actor="operator"
        )

    code = _return(world, _ref(world, LOAN, CREATED_LOAN))

    assert code == "COMMITTED"
    after = _snapshot(world.host.database, physical)
    assert (
        TENANT,
        CREATED_LOAN,
        SCOPE,
        "loan-new",
        "RETURNED",
        3,
        CREATED_MEMBER,
        CREATED_BOOK,
    ) in after


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LAYOUTS)
def test_retired_book_does_not_block_return_and_history_survives(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, loan_layout, link_layout, physical)
    _create_draft(world)
    _lend_created(world)
    world.host.lifecycle_registry.retire(KeyEntry(BOOK, TENANT, CREATED_BOOK), expected_revision=1)
    before = _snapshot(world.host.database, physical)
    assert (BOOK.identity, TENANT, CREATED_BOOK, "retired") in before

    code = _return(world, _ref(world, LOAN, CREATED_LOAN))

    assert code == "COMMITTED"
    after = _snapshot(world.host.database, physical)
    assert (
        TENANT,
        CREATED_LOAN,
        SCOPE,
        "loan-new",
        "RETURNED",
        3,
        CREATED_MEMBER,
        CREATED_BOOK,
    ) in after
    # The retired book row and its registry state are exactly as before.
    assert [row for row in after if len(row) == 6 and row[1] == CREATED_BOOK] == [
        row for row in before if len(row) == 6 and row[1] == CREATED_BOOK
    ]
    assert _foreign_key_violations(world.host.database) == []


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LAYOUTS)
def test_stale_ref_after_return_refuses_without_changes(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, loan_layout, link_layout, physical)
    _create_draft(world)
    _lend_created(world)
    stale_ref = _ref(world, LOAN, CREATED_LOAN)
    assert _return(world, _ref(world, LOAN, CREATED_LOAN)) == "COMMITTED"
    committed = _snapshot(world.host.database, physical)

    code = _return(world, stale_ref, request_key="return-stale-2")

    assert code != "COMMITTED"
    assert _snapshot(world.host.database, physical) == committed


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LAYOUTS)
def test_draft_loan_is_rejected_without_changes(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, loan_layout, link_layout, physical)
    before = _snapshot(world.host.database, physical)

    code = _return(world, _ref(world, LOAN, "L-4"))

    assert code == "REJECTED"
    assert _snapshot(world.host.database, physical) == before


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LAYOUTS)
def test_returned_loan_with_fresh_ref_is_rejected_without_changes(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, loan_layout, link_layout, physical)
    _create_draft(world)
    _lend_created(world)
    assert _return(world, _ref(world, LOAN, CREATED_LOAN)) == "COMMITTED"
    committed = _snapshot(world.host.database, physical)

    code = _return(world, _ref(world, LOAN, CREATED_LOAN), request_key="return-again-2")

    assert code == "REJECTED"
    assert _snapshot(world.host.database, physical) == committed


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LAYOUTS)
def test_status_write_lost_at_commit_rolls_back_everything(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, loan_layout, link_layout, physical)
    _create_draft(world)
    _lend_created(world)
    before = _snapshot(world.host.database, physical)

    code = _return(
        world,
        _ref(world, LOAN, CREATED_LOAN),
        request_key="return-lost-status",
        provider=_revoke_at_write(world),
    )

    # The observer revoked the status claim after the guarded UPDATE was
    # staged; the commit-phase recheck must roll back business, ledger
    # and outbox together.
    assert code == "DENIED"
    assert _snapshot(world.host.database, physical) == before


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LAYOUTS)
def test_same_key_other_tenant_refuses_without_changes(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, loan_layout, link_layout, physical)
    _insert_other_tenant_loan(world)
    before = _snapshot(world.host.database, physical)
    assert (OTHER_TENANT, "L-1", SCOPE, "loan-other", "LENT", 1, "M-1", "B-1") in before

    code = _return(
        world,
        _ref(world, LOAN, "L-1", tenant=OTHER_TENANT),
        request_key="return-other-tenant",
    )

    assert code != "COMMITTED"
    assert _snapshot(world.host.database, physical) == before


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LAYOUTS)
def test_retired_loan_refuses_without_changes(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, loan_layout, link_layout, physical)
    _create_draft(world)
    _lend_created(world)
    world.host.lifecycle_registry.retire(KeyEntry(LOAN, TENANT, CREATED_LOAN), expected_revision=2)
    before = _snapshot(world.host.database, physical)
    assert (LOAN.identity, TENANT, CREATED_LOAN, "retired") in before

    code = _return(world, _ref(world, LOAN, CREATED_LOAN))

    assert code != "COMMITTED"
    assert _snapshot(world.host.database, physical) == before


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LAYOUTS)
def test_wrong_ref_types_refuse_without_changes(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, loan_layout, link_layout, physical)
    _create_draft(world)
    _lend_created(world)
    before = _snapshot(world.host.database, physical)

    assert (
        _return(world, _ref(world, BOOK, CREATED_BOOK), request_key="return-wrong-1") == "REFUSED"
    )
    assert _return(world, None, request_key="return-wrong-2") == "REFUSED"
    assert _return(world, "L-9", request_key="return-wrong-3") == "REFUSED"

    assert _snapshot(world.host.database, physical) == before


def _audit_rows(database: Path) -> list[tuple[object, ...]]:
    """Read the business audit facts through an independent connection."""
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
        connection.execute("PRAGMA query_only = ON")
        return list(
            connection.execute(
                "SELECT actor_ref, tenant_id, scopes_json, operation_kind, "
                "definition_identity, definition_version, decision_class, "
                "outcome_class, correlation_id, changes_json, supersedes_event_id "
                "FROM business_audit ORDER BY rowid"
            ).fetchall()
        )


def test_return_commit_records_one_atomic_fact_and_replay_adds_none(tmp_path: Path) -> None:
    layout_name, loan_layout, link_layout, physical = (
        "primary",
        STANDARD_LOAN_LAYOUT,
        STANDARD_LOAN_LINK_LAYOUT,
        STANDARD_PHYSICAL,
    )
    world = _world(tmp_path, layout_name, loan_layout, link_layout, physical)
    _create_draft(world)
    _lend_created(world)

    loan_ref = _ref(world, LOAN, CREATED_LOAN)
    assert _return(world, loan_ref) == "COMMITTED"

    facts = _audit_rows(world.host.database)
    committed = [row for row in facts if row[7] == "COMMITTED"]
    assert len(committed) == 1
    actor, tenant, scopes, kind, identity, version, decision, _outcome, correlation, changes, _ = (
        committed[0]
    )
    assert (actor, tenant, kind, identity, version, decision) == (
        LIBRARIAN,
        TENANT,
        "action_invoke",
        RETURN.identity,
        RETURN.version,
        "ALLOW",
    )
    assert json.loads(str(scopes)) == [SCOPE]
    assert json.loads(str(changes)) == [[LOAN.identity, CREATED_LOAN, 2]]
    with closing(
        sqlite3.connect(world.host.database.resolve().as_uri() + "?mode=ro", uri=True)
    ) as connection:
        execution_ids = [
            row[0]
            for row in connection.execute(
                "SELECT execution_id FROM request_ledger WHERE action = ?", (RETURN.identity,)
            ).fetchall()
        ]
    assert execution_ids == [correlation]

    assert _return(world, loan_ref) == "COMMITTED"
    assert [row for row in _audit_rows(world.host.database) if row[7] == "COMMITTED"] == committed


def test_second_return_is_business_rejected_and_recorded_as_attempt(tmp_path: Path) -> None:
    layout_name, loan_layout, link_layout, physical = (
        "primary",
        STANDARD_LOAN_LAYOUT,
        STANDARD_LOAN_LINK_LAYOUT,
        STANDARD_PHYSICAL,
    )
    world = _world(tmp_path, layout_name, loan_layout, link_layout, physical)
    _create_draft(world)
    _lend_created(world)
    assert _return(world, _ref(world, LOAN, CREATED_LOAN)) == "COMMITTED"

    assert (
        _return(world, _ref(world, LOAN, CREATED_LOAN), request_key="return-request-2")
        == "REJECTED"
    )

    facts = _audit_rows(world.host.database)
    rejected = [row for row in facts if row[7] == "REJECTED"]
    assert len(rejected) == 1
    assert rejected[0][3] == "action_invoke"
    assert rejected[0][6] == "REJECTED"
    after = _snapshot(world.host.database, physical)
    assert (
        TENANT,
        CREATED_LOAN,
        SCOPE,
        "loan-new",
        "RETURNED",
        3,
        CREATED_MEMBER,
        CREATED_BOOK,
    ) in after


def test_retired_loan_refusal_records_denied_attempt_without_business_write(tmp_path: Path) -> None:
    layout_name, loan_layout, link_layout, physical = (
        "primary",
        STANDARD_LOAN_LAYOUT,
        STANDARD_LOAN_LINK_LAYOUT,
        STANDARD_PHYSICAL,
    )
    world = _world(tmp_path, layout_name, loan_layout, link_layout, physical)
    _create_draft(world)
    _lend_created(world)
    world.host.lifecycle_registry.retire(KeyEntry(LOAN, TENANT, CREATED_LOAN), expected_revision=2)
    before = _snapshot(world.host.database, physical)

    assert _return(world, _ref(world, LOAN, CREATED_LOAN)) == "REFUSED"

    facts = _audit_rows(world.host.database)
    denied = [row for row in facts if row[6] == "DENIED" and row[7] == "DENIED"]
    assert len(denied) == 1
    assert denied[0][0] == LIBRARIAN
    assert denied[0][4] == RETURN.identity
    assert _snapshot(world.host.database, physical) == before
