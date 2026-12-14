"""Lifecycle journey of one real created-and-lent ``Loan`` on SQLite.

The loan under test is created through the host draft writer and lent
through the concrete lending action — never reseeded. Every expectation is
computed by an independent oracle over a fresh read-only connection (business
rows plus the committed key registry, through a physical map written in this
file) before any consumer pagination happens; the governed reader, the typed
provider and the read-only Function are then checked against that oracle.
Retirement goes through the host key registry and must leave business rows
and foreign keys intact while removing retired-only destinations from typed
reads, traversal pages, continuations and Function results.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

import pytest

from codology.adapters.sqlite.provider import SQLiteProvider
from codology.host.authority.login import LoginIdentity
from codology.host.authority.principal import PrincipalBoundary
from codology.host.authority.session import HostSession, SessionGrantSet
from codology.model.snapshot import DefinitionKey
from codology.read.query import (
    ActiveSetUnavailable,
    OrderBy,
    QueryRequest,
    ReadGrant,
)
from codology.read.typed_object import KeyEntry
from examples.governed_read import model, wiring
from examples.governed_read.consumer import GovernedReadConsumer, RouteUnavailable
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
from examples.governed_read.mapping import SCOPE, TENANT, bindings_for
from examples.governed_read.model import BOOK, LEND, LOAN, MEMBER

LIBRARIAN = "guide-librarian"
LIBRARIAN_CHILD = "guide-librarian-child"
LIBRARIAN_CHANNEL = "guide-librarian-channel"
CREATOR = "guide-creator"
CREATOR_CHILD = "guide-creator-child"
CREATOR_CHANNEL = "guide-creator-channel"
CANARY_TENANT = "tenant-canary"
CREATED_LOAN = "L-9"
CREATED_BOOK = "B-3"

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
    raw = SQLiteProvider(host.database, model.SESSION, bindings_for(model.LIBRARY, layout_name))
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


def _ref(world: _World, definition: DefinitionKey, key: str) -> object:
    grant = ReadGrant(LIBRARIAN, definition, TENANT, (SCOPE,), f"{definition.identity}.read")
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


def _create_draft(world: _World, key: str = CREATED_LOAN, member: str = "M-2") -> None:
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
        request_key="journey-lend-1",
        scopes=(SCOPE,),
    )
    assert result.attempt.code == "COMMITTED"


def _retire(world: _World, definition: DefinitionKey, key: str, expected_revision: int) -> None:
    world.host.lifecycle_registry.retire(
        KeyEntry(definition, TENANT, key), expected_revision=expected_revision
    )


def _connect_readonly(database: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
    connection.execute("PRAGMA query_only = ON")
    return connection


def _active_route_targets(
    database: Path, physical: dict[str, str]
) -> tuple[tuple[str, str, int, int], ...]:
    """Books reachable through all-active Member -> Loan -> Book paths."""
    statement = f"""
        SELECT DISTINCT b."{physical["key"]}", b."{physical["label"]}",
               b."{physical["rank"]}", b."{physical["revision"]}"
        FROM "{physical["book_table"]}" AS b
        WHERE b."{physical["tenant"]}" = ? AND b."{physical["scope"]}" = ?
        AND EXISTS (
            SELECT 1 FROM codology_host_key_registry AS sb
            WHERE sb.definition_identity = ? AND sb.tenant = b."{physical["tenant"]}"
            AND sb.canonical_key = b."{physical["key"]}" AND sb.state = 'active')
        AND EXISTS (
            SELECT 1 FROM "{physical["loan_table"]}" AS l
            WHERE l."{physical["title"]}" = b."{physical["key"]}"
            AND l."{physical["tenant"]}" = b."{physical["tenant"]}"
            AND l."{physical["scope"]}" = b."{physical["scope"]}"
            AND EXISTS (
                SELECT 1 FROM codology_host_key_registry AS sl
                WHERE sl.definition_identity = ? AND sl.tenant = l."{physical["tenant"]}"
                AND sl.canonical_key = l."{physical["key"]}" AND sl.state = 'active')
            AND EXISTS (
                SELECT 1 FROM "{physical["member_table"]}" AS m
                WHERE m."{physical["key"]}" = l."{physical["owner"]}"
                AND m."{physical["tenant"]}" = l."{physical["tenant"]}"
                AND m."{physical["scope"]}" = l."{physical["scope"]}"
                AND EXISTS (
                    SELECT 1 FROM codology_host_key_registry AS sm
                    WHERE sm.definition_identity = ? AND sm.tenant = m."{physical["tenant"]}"
                    AND sm.canonical_key = m."{physical["key"]}" AND sm.state = 'active')))
        ORDER BY b."{physical["rank"]}" ASC, b."{physical["key"]}" ASC
    """
    with closing(_connect_readonly(database)) as connection:
        rows = connection.execute(
            statement,
            (TENANT, SCOPE, BOOK.identity, LOAN.identity, MEMBER.identity),
        ).fetchall()
    return tuple(
        (str(key), str(label), int(rank), int(revision)) for key, label, rank, revision in rows
    )


def _active_loans(database: Path, physical: dict[str, str]) -> tuple[str, ...]:
    """Typed-active loan keys in label order, from rows plus registry."""
    statement = f"""
        SELECT l."{physical["key"]}"
        FROM "{physical["loan_table"]}" AS l
        WHERE l."{physical["tenant"]}" = ? AND l."{physical["scope"]}" = ?
        AND EXISTS (
            SELECT 1 FROM codology_host_key_registry AS sl
            WHERE sl.definition_identity = ? AND sl.tenant = l."{physical["tenant"]}"
            AND sl.canonical_key = l."{physical["key"]}" AND sl.state = 'active')
        ORDER BY l."{physical["label"]}" ASC, l."{physical["key"]}" ASC
    """
    with closing(_connect_readonly(database)) as connection:
        rows = connection.execute(statement, (TENANT, SCOPE, LOAN.identity)).fetchall()
    return tuple(str(row[0]) for row in rows)


def _function_expected(database: Path, physical: dict[str, str]) -> int:
    """The summary Function's arithmetic over the oracle's active sets."""
    with closing(_connect_readonly(database)) as connection:
        books = connection.execute(
            f'SELECT b."{physical["rank"]}" FROM "{physical["book_table"]}" AS b '
            f'WHERE b."{physical["tenant"]}" = ? AND b."{physical["scope"]}" = ? '
            "AND EXISTS (SELECT 1 FROM codology_host_key_registry AS sb "
            "WHERE sb.definition_identity = ? "
            f'AND sb.tenant = b."{physical["tenant"]}" '
            f"AND sb.canonical_key = b.\"{physical['key']}\" AND sb.state = 'active') "
            f'ORDER BY b."{physical["rank"]}" ASC, b."{physical["key"]}" ASC',
            (TENANT, SCOPE, BOOK.identity),
        ).fetchall()
    ranks = [int(row[0]) for row in books]
    return sum(ranks) + ranks[0] + len(_active_route_targets(database, physical))


def _loan_row(database: Path, physical: dict[str, str], key: str) -> tuple[object, ...] | None:
    with closing(_connect_readonly(database)) as connection:
        row = connection.execute(
            f'SELECT "{physical["status"]}", "{physical["revision"]}", '
            f'"{physical["owner"]}", "{physical["title"]}" '
            f'FROM "{physical["loan_table"]}" WHERE "{physical["key"]}" = ?',
            (key,),
        ).fetchone()
    return None if row is None else tuple(row)


def _book_row(database: Path, physical: dict[str, str], key: str) -> tuple[object, ...] | None:
    with closing(_connect_readonly(database)) as connection:
        row = connection.execute(
            f'SELECT "{physical["label"]}", "{physical["rank"]}", "{physical["revision"]}" '
            f'FROM "{physical["book_table"]}" WHERE "{physical["tenant"]}" = ? '
            f'AND "{physical["key"]}" = ?',
            (TENANT, key),
        ).fetchone()
    return None if row is None else tuple(row)


def _registry_state(database: Path, definition: DefinitionKey, tenant: str, key: str) -> str | None:
    with closing(_connect_readonly(database)) as connection:
        row = connection.execute(
            "SELECT state FROM codology_host_key_registry "
            "WHERE definition_identity = ? AND tenant = ? AND canonical_key = ?",
            (definition.identity, tenant, key),
        ).fetchone()
    return None if row is None else str(row[0])


def _foreign_key_violations(database: Path) -> list[tuple[object, ...]]:
    with closing(_connect_readonly(database)) as connection:
        return [tuple(row) for row in connection.execute("PRAGMA foreign_key_check").fetchall()]


def _typed_active_loans(world: _World) -> tuple[tuple[str, ...], int | None]:
    grant = ReadGrant(LIBRARIAN, LOAN, TENANT, (SCOPE,), f"{LOAN.identity}.read")
    page = world.raw.fetch(
        QueryRequest(
            definition=LOAN,
            grant=grant,
            predicate=None,
            order=OrderBy("label"),
            after=None,
            limit=50,
            count_requested=True,
            traverse=None,
            cursor_scope="",
            active=world.host.lifecycle_registry.active_set(LOAN),
        )
    )
    return tuple(row.key for row in page.rows), page.count


def _walk(
    consumer: GovernedReadConsumer, *, limit: int = 1
) -> tuple[tuple[str, ...], tuple[int | None, ...], dict[str, str]]:
    keys: list[str] = []
    counts: list[int | None] = []
    handles: dict[str, str] = {}
    cursor: str | None = None
    for _ in range(20):
        page = consumer.read(model.MEMBER, links=model.LIBRARY.links, limit=limit, cursor=cursor)
        keys.extend(row.key for row in page.rows)
        counts.append(page.count)
        handles.update({row.key: row.handle for row in page.rows})
        cursor = page.next_cursor
        if cursor is None:
            return tuple(keys), tuple(counts), handles
    raise AssertionError("pagination did not terminate")


def _insert_canary(world: _World) -> None:
    """Same book key under another tenant; it must never enter any count."""
    physical = world.physical
    with closing(sqlite3.connect(world.host.database)) as connection:
        connection.execute(
            f'INSERT INTO "{physical["book_table"]}" '
            f'("{physical["key"]}", "{physical["tenant"]}", "{physical["scope"]}", '
            f'"{physical["label"]}", "{physical["rank"]}", "{physical["revision"]}") '
            "VALUES (?, ?, ?, ?, ?, 1)",
            (CREATED_BOOK, CANARY_TENANT, SCOPE, "canary-book", 99),
        )
        connection.commit()
    world.host.lifecycle_registry.issue(KeyEntry(BOOK, CANARY_TENANT, CREATED_BOOK))


@pytest.mark.parametrize("layout_name,loan_layout,link_layout,physical", LAYOUTS)
def test_created_lent_loan_reads_and_retires_through_active_paths(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, loan_layout, link_layout, physical)
    host = world.host
    consumer = GovernedReadConsumer(host)
    _insert_canary(world)

    # The real creation + lending path, observed independently afterwards.
    _create_draft(world)
    assert _loan_row(host.database, physical, CREATED_LOAN) == ("DRAFT", 1, "M-2", None)
    _lend_created(world)
    assert _loan_row(host.database, physical, CREATED_LOAN) == ("LENT", 2, "M-2", CREATED_BOOK)
    assert _foreign_key_violations(host.database) == []

    # Oracle first, pagination second: pages from the live cursor are
    # compared with the whole active path set computed beforehand.
    expected = _active_route_targets(host.database, physical)
    assert [target[0] for target in expected] == ["B-2", "B-1", "B-3"]
    keys, counts, handles = _walk(consumer)
    assert keys == tuple(target[0] for target in expected)
    assert counts == (len(expected),) * len(expected)
    discovered = consumer.read(model.MEMBER, target=model.BOOK, limit=10)
    assert tuple(row.key for row in discovered.rows) == keys
    assert discovered.count == len(expected)
    loan_source = consumer.read(model.LOAN, links=("book",), limit=10)
    assert tuple(row.key for row in loan_source.rows) == keys
    typed_keys, typed_count = _typed_active_loans(world)
    assert typed_keys == _active_loans(host.database, physical)
    assert CREATED_LOAN in typed_keys
    assert typed_count == len(typed_keys)
    assert consumer.call_function().result == _function_expected(host.database, physical)
    resolved = consumer.resolve(model.BOOK, handles[CREATED_BOOK])
    created_target = next(target for target in expected if target[0] == CREATED_BOOK)
    assert resolved.fields == {"label": created_target[1], "rank": created_target[2]}

    first_page = consumer.read(model.MEMBER, links=model.LIBRARY.links, limit=1)
    pre_retire_cursor = first_page.next_cursor
    assert pre_retire_cursor is not None

    # Retire the created loan itself: the row and its book FK stay, while the
    # book it alone reached leaves every governed surface.
    _retire(world, LOAN, CREATED_LOAN, expected_revision=2)
    assert _loan_row(host.database, physical, CREATED_LOAN) == ("LENT", 3, "M-2", CREATED_BOOK)
    assert _registry_state(host.database, LOAN, TENANT, CREATED_LOAN) == "retired"
    assert _foreign_key_violations(host.database) == []

    expected_after = _active_route_targets(host.database, physical)
    assert [target[0] for target in expected_after] == ["B-2", "B-1"]
    keys_after, counts_after, _ = _walk(consumer)
    assert keys_after == tuple(target[0] for target in expected_after)
    assert counts_after == (len(expected_after),) * len(expected_after)
    continuation = consumer.read(
        model.MEMBER, links=model.LIBRARY.links, limit=1, cursor=pre_retire_cursor
    )
    assert tuple(row.key for row in continuation.rows) == ("B-1",)
    assert continuation.count == len(expected_after)
    assert continuation.next_cursor is None
    loan_source_after = consumer.read(model.LOAN, links=("book",), limit=10)
    assert tuple(row.key for row in loan_source_after.rows) == ("B-2", "B-1")
    typed_keys_after, typed_count_after = _typed_active_loans(world)
    assert typed_keys_after == _active_loans(host.database, physical)
    assert CREATED_LOAN not in typed_keys_after
    assert typed_count_after == len(typed_keys_after)
    assert consumer.call_function().result == _function_expected(host.database, physical)
    with pytest.raises(RouteUnavailable):
        consumer.resolve(model.BOOK, handles[CREATED_BOOK])

    # An active alternative path keeps its book: retiring one of the two
    # loans to that book must not drop it, by cursor or on a fresh walk.
    pre_alternate_cursor = consumer.read(
        model.MEMBER, links=model.LIBRARY.links, limit=1
    ).next_cursor
    assert pre_alternate_cursor is not None
    _retire(world, LOAN, "L-1", expected_revision=1)
    continued = consumer.read(
        model.MEMBER, links=model.LIBRARY.links, limit=1, cursor=pre_alternate_cursor
    )
    assert tuple(row.key for row in continued.rows) == ("B-1",)
    assert continued.count == 2
    keys_alternate, _, handles_alternate = _walk(consumer)
    assert keys_alternate == ("B-2", "B-1")

    # Retiring the book terminal removes it everywhere, rows and the loan's
    # foreign key included; the remaining active neighbor stays readable.
    _retire(world, BOOK, "B-1", expected_revision=1)
    book_before = _book_row(host.database, physical, "B-1")
    assert book_before is not None
    assert book_before[2] == 2
    assert _loan_row(host.database, physical, "L-2") == ("LENT", 1, "M-1", "B-1")
    assert _foreign_key_violations(host.database) == []
    expected_final = _active_route_targets(host.database, physical)
    assert [target[0] for target in expected_final] == ["B-2"]
    keys_final, counts_final, _ = _walk(consumer)
    assert keys_final == ("B-2",)
    assert counts_final == (1,)
    assert consumer.call_function().result == _function_expected(host.database, physical)
    with pytest.raises(RouteUnavailable):
        consumer.resolve(model.BOOK, handles_alternate["B-1"])


@pytest.mark.parametrize("layout_name,loan_layout,link_layout,physical", LAYOUTS)
def test_missing_lifecycle_proof_refuses_journey_reads(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, loan_layout, link_layout, physical)
    host = world.host
    consumer = GovernedReadConsumer(host)
    _create_draft(world)
    _lend_created(world)
    assert consumer.call_function().result == _function_expected(host.database, physical)

    # Drift: a business row loses its lifecycle record. Every governed
    # surface must refuse the whole request instead of quietly dropping
    # the row, returning an empty page or keeping a stale Function value.
    with closing(sqlite3.connect(host.database)) as connection:
        connection.execute(
            "DELETE FROM codology_host_key_registry "
            "WHERE definition_identity = ? AND tenant = ? AND canonical_key = 'L-2'",
            (LOAN.identity, TENANT),
        )
        connection.commit()
    assert _loan_row(host.database, physical, "L-2") is not None

    with pytest.raises(RouteUnavailable):
        consumer.read(model.MEMBER, links=model.LIBRARY.links, limit=10)
    with pytest.raises(ActiveSetUnavailable):
        _typed_active_loans(world)
    with pytest.raises(RouteUnavailable):
        consumer.call_function()
