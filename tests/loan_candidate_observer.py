"""Independent observer for the installed exact-Loan candidate lane.

The parent test owns every expectation: this module reads each SQLite
database through fresh read-only connections using literal physical maps
written here (never the fixture layout records the staged writer consumes),
and computes the expected loan foreign keys, registry states, active read
set, typed loan set, Function value and ledger from those observed rows.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

TENANT = "tenant-guide"
SCOPE = "scope-guide"
CANARY_TENANT = "tenant-canary"
MEMBER_IDENTITY = "guide.library_member"
LOAN_IDENTITY = "guide.library_loan"
BOOK_IDENTITY = "guide.library_book"
LIBRARIAN = "guide-librarian"
LEND_IDENTITY = "guide.library_lend_book"
CREATED_LOAN = "L-9"
CREATED_BOOK = "B-3"
DRAFT_ROW = (TENANT, CREATED_LOAN, SCOPE, "loan-new", "DRAFT", 1, "M-2", None)
LENT_ROW = (TENANT, CREATED_LOAN, SCOPE, "loan-new", "LENT", 2, "M-2", CREATED_BOOK)
RETIRE_LOAN_ROW = (TENANT, CREATED_LOAN, SCOPE, "loan-new", "LENT", 3, "M-2", CREATED_BOOK)

# Physical maps written for this observer; never imported from the fixture
# layout records the staged writer consumes.
_PHYSICAL: dict[str, dict[str, str]] = {
    "standard": {
        "member_table": "lib_members",
        "loan_table": "lib_loans",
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
    },
    "field-remapped": {
        "member_table": "member_record_v2",
        "loan_table": "loan_record_v2",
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
    },
}
_WIRING_LAYOUT = {"standard": "primary", "field-remapped": "remapped"}


@dataclass(frozen=True, slots=True)
class _Observed:
    """Committed rows/registry/ledger via one fresh read-only connection."""

    members: tuple[tuple[object, ...], ...]
    loans: tuple[tuple[object, ...], ...]
    books: tuple[tuple[object, ...], ...]
    registry: tuple[tuple[object, ...], ...]
    ledger: tuple[tuple[object, ...], ...]
    outbox: tuple[tuple[object, ...], ...]
    triggers: tuple[str, ...]
    loan_fks: tuple[tuple[object, ...], ...]
    fk_violations: tuple[tuple[object, ...], ...]
    digest: str


def database_path(root: Path, layout: str) -> Path:
    return root / "host" / f"library-{_WIRING_LAYOUT[layout]}.sqlite3"


def observe(database: Path, layout: str) -> _Observed:
    physical = _PHYSICAL[layout]
    uri = f"{database.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        connection.execute("PRAGMA query_only = ON")

        def fetch(statement: str) -> tuple[tuple[object, ...], ...]:
            return tuple(tuple(row) for row in connection.execute(statement).fetchall())

        def rows_of(table: str, columns: tuple[str, ...]) -> tuple[tuple[object, ...], ...]:
            selected = ", ".join(f'"{physical[column]}"' for column in columns)
            order = f'"{physical["tenant"]}", "{physical["key"]}"'
            return tuple(
                tuple(row)
                for row in connection.execute(
                    f'SELECT {selected} FROM "{physical[table]}" ORDER BY {order}'
                ).fetchall()
            )

        members = rows_of("member_table", ("tenant", "key", "scope", "label", "revision"))
        loans = rows_of(
            "loan_table",
            ("tenant", "key", "scope", "label", "status", "revision", "owner", "title"),
        )
        books = rows_of("book_table", ("tenant", "key", "scope", "label", "rank", "revision"))
        registry = fetch(
            "SELECT definition_identity, tenant, canonical_key, state "
            "FROM codology_host_key_registry ORDER BY definition_identity, tenant, canonical_key"
        )
        ledger = fetch(
            "SELECT tenant, principal, action, request_key, action_version, status "
            "FROM request_ledger ORDER BY tenant, principal, action, request_key"
        )
        outbox = fetch("SELECT id, dedup_id, payload, status FROM outbox ORDER BY id")
        triggers = tuple(
            str(row[0])
            for row in fetch("SELECT name FROM sqlite_master WHERE type = 'trigger' ORDER BY name")
        )
        loan_fks = fetch(f'PRAGMA foreign_key_list("{physical["loan_table"]}")')
        fk_violations = fetch("PRAGMA foreign_key_check")
    digest = hashlib.sha256(
        json.dumps(
            [members, loans, books, registry, ledger, outbox],
            separators=(",", ":"),
            default=str,
        ).encode()
    ).hexdigest()
    return _Observed(
        members=members,
        loans=loans,
        books=books,
        registry=registry,
        ledger=ledger,
        outbox=outbox,
        triggers=triggers,
        loan_fks=loan_fks,
        fk_violations=fk_violations,
        digest=digest,
    )


def _expected_loan_fks(layout: str) -> set[tuple[object, ...]]:
    physical = _PHYSICAL[layout]
    action = ("NO ACTION", "NO ACTION", "NONE")
    expected: set[tuple[object, ...]] = set()
    for table, column in (("book_table", "title"), ("member_table", "owner")):
        expected.add((0, physical[table], physical["tenant"], physical["tenant"], *action))
        expected.add((1, physical[table], physical[column], physical["key"], *action))
    return expected


def assert_loan_graph(observed: _Observed, layout: str) -> None:
    actual = {(row[1], row[2], row[3], row[4], row[5], row[6], row[7]) for row in observed.loan_fks}
    assert actual == _expected_loan_fks(layout)
    assert observed.fk_violations == ()


def _find(rows: tuple[tuple[object, ...], ...], tenant: str, key: str) -> tuple[object, ...] | None:
    return next((row for row in rows if row[0] == tenant and row[1] == key), None)


def registry_state(observed: _Observed, identity: str, tenant: str, key: str) -> str | None:
    row = next(
        (r for r in observed.registry if r[0] == identity and r[1] == tenant and r[2] == key),
        None,
    )
    return None if row is None else str(row[3])


def loan_row(observed: _Observed, key: str, tenant: str = TENANT) -> tuple[object, ...] | None:
    return _find(observed.loans, tenant, key)


def book_row(observed: _Observed, key: str, tenant: str = TENANT) -> tuple[object, ...] | None:
    return _find(observed.books, tenant, key)


def _active(
    observed: _Observed, retired: frozenset[tuple[str, str]] = frozenset()
) -> set[tuple[str, str, str]]:
    return {
        (str(i), str(t), str(k))
        for i, t, k, state in observed.registry
        if state == "active" and (str(i), str(k)) not in retired
    }


def route_targets(
    observed: _Observed, retired: frozenset[tuple[str, str]] = frozenset()
) -> list[str]:
    active = _active(observed, retired)
    books = [
        row
        for row in observed.books
        if row[0] == TENANT and row[2] == SCOPE and (BOOK_IDENTITY, TENANT, str(row[1])) in active
    ]
    targets: list[str] = []
    for book in sorted(books, key=lambda row: (int(str(row[4])), str(row[1]))):
        reached = any(
            loan[0] == TENANT
            and loan[2] == SCOPE
            and loan[7] == book[1]
            and (LOAN_IDENTITY, TENANT, str(loan[1])) in active
            and (MEMBER_IDENTITY, TENANT, str(loan[6])) in active
            for loan in observed.loans
            if loan[6] is not None
        )
        if reached:
            targets.append(str(book[1]))
    return targets


def typed_loans(
    observed: _Observed, retired: frozenset[tuple[str, str]] = frozenset()
) -> list[str]:
    active = _active(observed, retired)
    rows = [
        row
        for row in observed.loans
        if row[0] == TENANT and row[2] == SCOPE and (LOAN_IDENTITY, TENANT, str(row[1])) in active
    ]
    return [str(row[1]) for row in sorted(rows, key=lambda row: (str(row[3]), str(row[1])))]


def function_expected(
    observed: _Observed, retired: frozenset[tuple[str, str]] = frozenset()
) -> int:
    active = _active(observed, retired)
    ranks = sorted(
        int(str(row[4]))
        for row in observed.books
        if row[0] == TENANT and row[2] == SCOPE and (BOOK_IDENTITY, TENANT, str(row[1])) in active
    )
    return sum(ranks) + ranks[0] + len(route_targets(observed, retired))


def ledger_row(request_key: str) -> tuple[object, ...]:
    return (TENANT, LIBRARIAN, LEND_IDENTITY, request_key, "1.0.0", "COMMITTED")


def loan_manifest(observed: _Observed, layout: str, request_key: str) -> dict[str, object]:
    return {
        "layout": layout,
        "loan_fks": sorted(str(row) for row in _expected_loan_fks(layout)),
        "lent_row": list(LENT_ROW),
        "registry_state": "active",
        "ledger": [list(ledger_row(request_key))],
        "outbox": [],
        "read_set": route_targets(observed),
        "typed_loans": typed_loans(observed),
        "function": function_expected(observed),
        "fk_violations": [],
    }
