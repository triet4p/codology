"""Focused checks for the concrete ``LendBook`` Action on SQLite.

Every expectation below is observed through a fresh read-only connection
using a physical map written in this file — business rows, registry
records, the request ledger and the outbox — never through the module
under test. The draft each happy path lends is created through the real
draft-creation writer, not reseeded.
"""

from __future__ import annotations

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
from examples.governed_read.loan_lending import (
    LoanLendRefused,
    ensure_lend_tables,
    lend_loan_book,
)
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
from examples.governed_read.mapping import SCOPE, TENANT, bindings_for
from examples.governed_read.model import BOOK, LEND, LOAN, MEMBER, SESSION

LIBRARIAN = "guide-librarian"
LIBRARIAN_CHILD = "guide-librarian-child"
LIBRARIAN_CHANNEL = "guide-librarian-channel"
CREATOR = "guide-creator"
CREATOR_CHILD = "guide-creator-child"
CREATOR_CHANNEL = "guide-creator-channel"
OTHER_TENANT = "tenant-other"
OTHER_SCOPE = "scope-other"
REQUEST_KEY = "lend-request-1"
CREATED_DRAFT = "L-9"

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
    """Independent read-only observation of every table the lend may touch."""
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


def _create_draft(world: _World, key: str = CREATED_DRAFT, member: str = "M-2") -> None:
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


def _lend(
    world: _World,
    loan_ref: object,
    book_ref: object,
    *,
    request_key: str = REQUEST_KEY,
    provider: SQLiteProvider | None = None,
    proof: LoanLinkWriteProof | None = None,
    ticket: HostSession | None = None,
    grants: SessionGrantSet | None = None,
    child: str = LIBRARIAN_CHILD,
    channel: str = LIBRARIAN_CHANNEL,
) -> str:
    try:
        result = lend_loan_book(
            boundary=PrincipalBoundary(world.host.policy),
            ticket=world.ticket if ticket is None else ticket,
            child=child,
            channel=channel,
            grants=world.grants if grants is None else grants,
            linked=model.LIBRARY.declarations,
            provider=world.raw if provider is None else provider,
            registry=world.host.lifecycle_registry,
            proof=world.proof if proof is None else proof,
            loan_ref=loan_ref,
            book_ref=book_ref,
            request_key=request_key,
            scopes=(SCOPE,),
        )
    except LoanLendRefused:
        return "REFUSED"
    return str(result.attempt.code)


def _insert_book(world: _World, key: str, tenant: str, scope: str, *, issue: bool = True) -> None:
    physical = world.physical
    with closing(sqlite3.connect(world.host.database)) as connection:
        connection.execute(
            f'INSERT INTO "{physical["book_table"]}" '
            f'("{physical["key"]}", "{physical["tenant"]}", "{physical["scope"]}", '
            f'"{physical["label"]}", "{physical["rank"]}", "{physical["revision"]}") '
            "VALUES (?, ?, ?, ?, ?, 1)",
            (key, tenant, scope, f"book-{key}", 7),
        )
        connection.commit()
    if issue:
        world.host.lifecycle_registry.issue(KeyEntry(BOOK, tenant, key))


def _revoke_at_write(world: _World, field: str) -> SQLiteProvider:
    fired: list[bool] = []

    def observer(_statement: WriteStatement) -> None:
        if fired:
            return
        fired.append(True)
        world.host.authority.revoke_permission(
            LIBRARIAN, TENANT, "write", LOAN.identity, field, SCOPE, actor="operator"
        )

    return SQLiteProvider(
        world.host.database,
        SESSION,
        bindings_for(model.LIBRARY, world.layout_name),
        write_observer=observer,
    )


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LAYOUTS)
def test_lend_created_draft_commits_fk_state_revision_and_ledger_together(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, loan_layout, link_layout, physical)
    _create_draft(world)
    before = _snapshot(world.host.database, physical)
    assert (TENANT, CREATED_DRAFT, SCOPE, "loan-new", "DRAFT", 1, "M-2", None) in before

    code = _lend(world, _ref(world, LOAN, CREATED_DRAFT), _ref(world, BOOK, "B-2"))

    assert code == "COMMITTED"
    after = _snapshot(world.host.database, physical)
    lent = (TENANT, CREATED_DRAFT, SCOPE, "loan-new", "LENT", 2, "M-2", "B-2")
    assert lent in after
    ledger = [row for row in after if len(row) == 6 and row[2] == LEND.identity]
    assert ledger == [(TENANT, LIBRARIAN, LEND.identity, REQUEST_KEY, "1.0.0", "COMMITTED")]
    assert _foreign_key_violations(world.host.database) == []
    # No other loan changed.
    loan_rows_before = [row for row in before if len(row) == 8]
    loan_rows_after = [row for row in after if len(row) == 8]
    assert [row for row in loan_rows_after if row != lent] == [
        row for row in loan_rows_before if row[1] != CREATED_DRAFT
    ]


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LAYOUTS)
def test_lend_seeded_draft_and_replay_same_request_key_commits_once(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, loan_layout, link_layout, physical)
    loan_ref = _ref(world, LOAN, "L-4")
    book_ref = _ref(world, BOOK, "B-3")

    assert _lend(world, loan_ref, book_ref) == "COMMITTED"
    committed = _snapshot(world.host.database, physical)
    assert _lend(world, loan_ref, book_ref) == "COMMITTED"
    assert _snapshot(world.host.database, physical) == committed
    lent = [row for row in committed if len(row) == 8 and row[1] == "L-4"]
    assert lent[0][4] == "LENT" and lent[0][5] == 2 and lent[0][7] == "B-3"


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LAYOUTS)
def test_second_request_on_stale_refs_refuses_without_changes(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, loan_layout, link_layout, physical)
    loan_ref = _ref(world, LOAN, "L-4")
    book_ref = _ref(world, BOOK, "B-3")
    assert _lend(world, loan_ref, book_ref) == "COMMITTED"
    committed = _snapshot(world.host.database, physical)

    code = _lend(world, loan_ref, book_ref, request_key="lend-request-2")

    assert code != "COMMITTED"
    assert _snapshot(world.host.database, physical) == committed


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LAYOUTS)
def test_already_lent_loan_with_fresh_refs_is_rejected_without_changes(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, loan_layout, link_layout, physical)
    before = _snapshot(world.host.database, physical)

    code = _lend(world, _ref(world, LOAN, "L-1"), _ref(world, BOOK, "B-2"))

    assert code == "REJECTED"
    assert _snapshot(world.host.database, physical) == before


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LAYOUTS)
def test_missing_book_after_ref_issuance_refuses_without_changes(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, loan_layout, link_layout, physical)
    _insert_book(world, "B-9", TENANT, SCOPE)
    book_ref = _ref(world, BOOK, "B-9")
    with closing(sqlite3.connect(world.host.database)) as connection:
        connection.execute(
            f'DELETE FROM "{physical["book_table"]}" WHERE "{physical["key"]}" = ?',
            ("B-9",),
        )
        connection.commit()
    before = _snapshot(world.host.database, physical)

    code = _lend(world, _ref(world, LOAN, "L-4"), book_ref)

    assert code != "COMMITTED"
    assert _snapshot(world.host.database, physical) == before


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LAYOUTS)
def test_dangling_book_fk_refuses_at_the_proof_gate_without_changes(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, loan_layout, link_layout, physical)
    with closing(sqlite3.connect(world.host.database)) as connection:
        connection.execute("PRAGMA foreign_keys = OFF")
        connection.execute(
            f'INSERT INTO "{physical["loan_table"]}" '
            f'("{physical["key"]}", "{physical["tenant"]}", "{physical["scope"]}", '
            f'"{physical["label"]}", "{physical["status"]}", "{physical["revision"]}", '
            f'"{physical["owner"]}", "{physical["title"]}") VALUES (?, ?, ?, ?, ?, 1, ?, ?)',
            ("L-BAD", TENANT, SCOPE, "loan-bad", "DRAFT", "M-1", "B-ghost"),
        )
        connection.commit()
    assert _foreign_key_violations(world.host.database)
    before = _snapshot(world.host.database, physical)

    code = _lend(world, _ref(world, LOAN, "L-BAD"), _ref(world, BOOK, "B-2"))

    assert code == "REFUSED"
    assert _snapshot(world.host.database, physical) == before


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LAYOUTS)
def test_wrong_ref_types_and_null_book_refuse_without_changes(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, loan_layout, link_layout, physical)
    before = _snapshot(world.host.database, physical)
    loan_ref = _ref(world, LOAN, "L-4")
    book_ref = _ref(world, BOOK, "B-2")

    assert _lend(world, loan_ref, loan_ref, request_key="lend-wrong-1") != "COMMITTED"
    assert _lend(world, book_ref, book_ref, request_key="lend-wrong-2") != "COMMITTED"
    assert _lend(world, loan_ref, None, request_key="lend-wrong-3") != "COMMITTED"
    assert _lend(world, None, book_ref, request_key="lend-wrong-4") != "COMMITTED"

    assert _snapshot(world.host.database, physical) == before


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LAYOUTS)
def test_book_under_other_tenant_refuses_without_changes(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, loan_layout, link_layout, physical)
    _insert_book(world, "B-T", OTHER_TENANT, SCOPE)
    book_ref = _ref(world, BOOK, "B-T", tenant=OTHER_TENANT)
    before = _snapshot(world.host.database, physical)

    code = _lend(world, _ref(world, LOAN, "L-4"), book_ref)

    assert code != "COMMITTED"
    assert _snapshot(world.host.database, physical) == before


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LAYOUTS)
def test_book_under_ungranted_scope_refuses_without_changes(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, loan_layout, link_layout, physical)
    _insert_book(world, "B-S", TENANT, OTHER_SCOPE)
    book_ref = _ref(world, BOOK, "B-S", scopes=(OTHER_SCOPE,))
    before = _snapshot(world.host.database, physical)

    code = _lend(world, _ref(world, LOAN, "L-4"), book_ref)

    assert code == "DENIED"
    assert _snapshot(world.host.database, physical) == before


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LAYOUTS)
def test_retired_book_refuses_without_changes(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, loan_layout, link_layout, physical)
    world.host.lifecycle_registry.retire(KeyEntry(BOOK, TENANT, "B-2"), 1)
    before = _snapshot(world.host.database, physical)
    assert (BOOK.identity, TENANT, "B-2", "retired") in before

    code = _lend(world, _ref(world, LOAN, "L-4"), _ref(world, BOOK, "B-2"))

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
    world.host.lifecycle_registry.retire(KeyEntry(LOAN, TENANT, CREATED_DRAFT), 1)
    before = _snapshot(world.host.database, physical)

    code = _lend(world, _ref(world, LOAN, CREATED_DRAFT), _ref(world, BOOK, "B-2"))

    assert code != "COMMITTED"
    assert _snapshot(world.host.database, physical) == before


@pytest.mark.parametrize(
    ("field", "request_key"), [("status", "lend-lost-status"), ("book", "lend-lost-book")]
)
@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LAYOUTS)
def test_field_or_link_write_lost_at_commit_rolls_back_everything(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
    field: str,
    request_key: str,
) -> None:
    world = _world(tmp_path, layout_name, loan_layout, link_layout, physical)
    _create_draft(world)
    before = _snapshot(world.host.database, physical)
    provider = _revoke_at_write(world, field)

    code = _lend(
        world,
        _ref(world, LOAN, CREATED_DRAFT),
        _ref(world, BOOK, "B-2"),
        request_key=request_key,
        provider=provider,
    )

    # The observer revoked the exact claim after the guarded UPDATE was
    # staged; the commit-phase recheck must roll back business, ledger
    # and outbox together.
    assert code == "DENIED"
    assert _snapshot(world.host.database, physical) == before


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LAYOUTS)
def test_schema_drift_after_proof_refuses_at_use_without_changes(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, loan_layout, link_layout, physical)
    with closing(sqlite3.connect(world.host.database)) as connection:
        connection.execute(f'ALTER TABLE "{physical["loan_table"]}" ADD COLUMN "drift_note" TEXT')
        connection.commit()
    before = _snapshot(world.host.database, physical)

    code = _lend(world, _ref(world, LOAN, "L-4"), _ref(world, BOOK, "B-2"))

    assert code == "REFUSED"
    assert _snapshot(world.host.database, physical) == before


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LAYOUTS)
def test_revoked_invoke_permission_refuses_without_changes(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, loan_layout, link_layout, physical)
    world.host.authority.revoke_permission(
        LIBRARIAN, TENANT, "invoke", LEND.identity, "lend", SCOPE, actor="operator"
    )
    before = _snapshot(world.host.database, physical)

    code = _lend(world, _ref(world, LOAN, "L-4"), _ref(world, BOOK, "B-2"))

    assert code == "REFUSED"
    assert _snapshot(world.host.database, physical) == before


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LAYOUTS)
def test_proof_for_another_file_refuses_without_changes(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, loan_layout, link_layout, physical)
    other_root = tmp_path / "other"
    other_host = wiring.build(other_root, model.LIBRARY, layout=layout_name)
    other_provider = SQLiteProvider(
        other_host.database, SESSION, bindings_for(model.LIBRARY, layout_name)
    )
    before = _snapshot(world.host.database, physical)

    code = _lend(
        world,
        _ref(world, LOAN, "L-4"),
        _ref(world, BOOK, "B-2"),
        provider=other_provider,
    )

    assert code == "REFUSED"
    assert _snapshot(world.host.database, physical) == before
