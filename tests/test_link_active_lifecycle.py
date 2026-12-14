"""Independent oracle checks for Link pages formed only through active paths."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from typing import cast

import pytest

from codology.adapters.sqlite.durable_store import SQLiteDurableLocatorStore
from codology.errors import CodologyError, ErrorCode, ErrorPhase
from codology.host.authority.keys import HostKeyRegistry
from codology.host.authority.resolver_trust import EnrollmentRole, ResolverTrustStore
from codology.host.read.durable_issuer import HostDurableLocatorIssuer
from codology.host.read.governed_read import GovernedReader, ReadPage
from codology.host.read.link import HostLinkReadToolset
from codology.host.rpc import HostToolCall
from codology.model.snapshot import DefinitionKey
from codology.read.link_plan import plan_link_route
from codology.read.link_query import link_route_aggregate
from codology.read.link_traversal import issue_link_node_lifecycle
from codology.read.query import Principal, ReadGrant
from codology.read.query_policy import QueryPolicy
from codology.read.typed_object import KeyEntry, KeyLedger
from examples.governed_read import mapping, model, wiring
from examples.governed_read.wiring import ExampleHost

LAYOUTS = ("primary", "remapped")
_TABLES = {
    "primary": {
        "member": "lib_members",
        "loan": "lib_loans",
        "reservation": "lib_reservations",
        "book": "lib_books",
        "owner": "member_id",
        "title": "book_id",
        "status": "status",
    },
    "remapped": {
        "member": "member_record_v2",
        "loan": "loan_record_v2",
        "reservation": "reservation_record_v2",
        "book": "book_record_v2",
        "owner": "owner_ref",
        "title": "title_ref",
        "status": "status_value",
    },
}
_BOOKS = {"B-A": 10, "B-B": 20, "B-C": 30, "B-D": 40}
_LOANS = (
    ("L-A", "M-A", "B-A"),
    ("L-B", "M-B", "B-B"),
    ("L-C1", "M-C1", "B-C"),
    ("L-C2", "M-C2", "B-C"),
    ("L-D", "M-D", "B-D"),
    ("L-OPEN", "M-A", None),
)
_RESERVATIONS = (
    ("R-CANARY", "M-A", "B-D"),
    ("R-OPEN", "M-D", None),
)
_MEMBERS = ("M-A", "M-B", "M-C1", "M-C2", "M-D")
_TENANT = mapping.TENANT
_SCOPE = mapping.SCOPE
_NOW = 50_000.0
_NAMESPACE = "active-path-namespace"
_ISSUER = "active-path-issuer"
_RESOLVER = "active-path-resolver"
_CREDENTIAL = "active-path-issuer-credential-0001"
_TRUST_ROOT = b"independent active-path locator trust root 000000000000"


@dataclass(frozen=True, slots=True)
class _Target:
    key: str
    rank: int
    label: str
    revision: int


def _layout_tables(layout: str) -> dict[str, str]:
    return dict(_TABLES[layout])


def _connect_readonly(database: Path) -> sqlite3.Connection:
    return sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)


def _seed_rows(host: ExampleHost, layout: str) -> None:
    """Replace the shipped fixture with a fan-out that has two paths to one book."""
    tables = _layout_tables(layout)
    owner, title, status = tables["owner"], tables["title"], tables["status"]
    with sqlite3.connect(host.database) as connection:
        for table in (tables["loan"], tables["reservation"], tables["book"], tables["member"]):
            connection.execute(f"DELETE FROM {table}")
        connection.executemany(
            f"INSERT INTO {tables['member']} (id, tenant, scope, label, version) "
            "VALUES (?, ?, ?, ?, 1)",
            [(key, _TENANT, _SCOPE, f"member-{key}") for key in _MEMBERS],
        )
        connection.executemany(
            f"INSERT INTO {tables['book']} (id, tenant, scope, label, rank, version) "
            "VALUES (?, ?, ?, ?, ?, 1)",
            [(key, _TENANT, _SCOPE, f"book-{key}", rank) for key, rank in _BOOKS.items()],
        )
        connection.executemany(
            f"INSERT INTO {tables['loan']} "
            f"(id, tenant, scope, label, {status}, version, {owner}, {title}) "
            "VALUES (?, ?, ?, ?, ?, 1, ?, ?)",
            [
                (key, _TENANT, _SCOPE, f"loan-{key}", "LENT" if book else "DRAFT", member, book)
                for key, member, book in _LOANS
            ],
        )
        connection.executemany(
            f"INSERT INTO {tables['reservation']} "
            f"(id, tenant, scope, label, version, {owner}, {title}) "
            "VALUES (?, ?, ?, ?, 1, ?, ?)",
            [
                (key, _TENANT, _SCOPE, f"reservation-{key}", member, book)
                for key, member, book in _RESERVATIONS
            ],
        )
        connection.executemany(
            f"INSERT INTO {tables['book']} (id, tenant, scope, label, rank, version) "
            "VALUES (?, ?, ?, ?, ?, 1)",
            [("B-A", "tenant-canary", _SCOPE, "hidden-canary", 9999)],
        )
        connection.commit()
    definitions = {
        model.MEMBER: _MEMBERS,
        model.LOAN: tuple(loan[0] for loan in _LOANS),
        model.RESERVATION: tuple(item[0] for item in _RESERVATIONS),
        model.BOOK: tuple(_BOOKS),
    }
    for definition, keys in definitions.items():
        for key in keys:
            host.lifecycle_registry.issue(KeyEntry(definition, _TENANT, key))


def _oracle(database: Path, layout: str) -> tuple[_Target, ...]:
    """Rebuild the active path set from physical rows, without product helpers."""
    tables = _layout_tables(layout)
    owner, title = tables["owner"], tables["title"]
    book, loan, member = tables["book"], tables["loan"], tables["member"]
    statement = f"""
        SELECT DISTINCT b.id, b.rank, b.label, b.version FROM {book} AS b
        WHERE b.tenant = ? AND b.scope = ?
        AND EXISTS (
            SELECT 1 FROM codology_host_key_registry AS sb
            WHERE sb.definition_identity = ? AND sb.tenant = b.tenant
            AND sb.canonical_key = b.id AND sb.state = 'active')
        AND EXISTS (
            SELECT 1 FROM {loan} AS l
            WHERE l.{title} = b.id AND l.tenant = b.tenant AND l.scope = b.scope
            AND EXISTS (
                SELECT 1 FROM codology_host_key_registry AS sl
                WHERE sl.definition_identity = ? AND sl.tenant = l.tenant
                AND sl.canonical_key = l.id AND sl.state = 'active')
            AND EXISTS (
                SELECT 1 FROM {member} AS m
                WHERE m.id = l.{owner} AND m.tenant = l.tenant AND m.scope = l.scope
                AND EXISTS (
                    SELECT 1 FROM codology_host_key_registry AS sm
                    WHERE sm.definition_identity = ? AND sm.tenant = m.tenant
                    AND sm.canonical_key = m.id AND sm.state = 'active')))
        ORDER BY b.rank ASC, b.id ASC
    """
    parameters = (
        _TENANT,
        _SCOPE,
        model.BOOK.identity,
        model.LOAN.identity,
        model.MEMBER.identity,
    )
    with closing(_connect_readonly(database)) as connection:
        connection.execute("PRAGMA query_only = ON")
        rows = connection.execute(statement, parameters).fetchall()
    return tuple(
        _Target(str(key), int(rank), str(label), int(revision))
        for key, rank, label, revision in rows
    )


def _page(page: ReadPage) -> tuple[tuple[str, int, object], ...]:
    return tuple((row.key, row.revision, dict(row.fields)) for row in page.rows)


def _read(host: ExampleHost, mode: str, *, cursor: str | None = None, limit: int = 10) -> ReadPage:
    if mode == "links":
        return host.reader.read(
            model.MEMBER, links=model.LIBRARY.links, limit=limit, count=True, cursor=cursor
        )
    return host.reader.read(model.MEMBER, target=model.BOOK, limit=limit, count=True, cursor=cursor)


def _retire(host: ExampleHost, definition: DefinitionKey, key: str) -> None:
    host.lifecycle_registry.retire(KeyEntry(definition, _TENANT, key), expected_revision=1)


def _aggregate(host: ExampleHost) -> int:
    contract = host.link_tools._contract  # pyright: ignore[reportPrivateUsage]
    snapshot = host.link_tools._snapshot({}, host.grants)  # pyright: ignore[reportPrivateUsage]
    loans = next(edge for edge in contract.graph.outgoing(model.MEMBER) if edge.name == "loans")
    book = next(edge for edge in contract.graph.outgoing(model.LOAN) if edge.name == "book")
    plan = plan_link_route(
        contract.graph,
        model.MEMBER,
        (loans, book),
        authority=snapshot,
        capabilities=contract.adapter,
        max_hops=2,
    )
    definitions = (plan.source, *(edge.target for edge in plan.edges))
    principal = cast(Principal, snapshot.principal(definitions))
    grants = {
        definition: cast(ReadGrant, snapshot.read_grant(definition)) for definition in definitions
    }
    policies = {
        definition: cast(QueryPolicy, snapshot.query_policy(definition))
        for definition in definitions
    }
    return link_route_aggregate(
        operation="count",
        adapter=contract.adapter,
        plan=plan,
        principal=principal,
        grants=grants,
        policies=policies,
        target_type=model.Book,
        authority=snapshot,
        limits=contract.limits,
        mapping_fingerprint=contract.mapping_fingerprint,
        lifecycle=issue_link_node_lifecycle(
            {
                definition: cast(HostKeyRegistry, contract.keys).active_set(definition)
                for definition in definitions
            }
        ),
    )


@pytest.mark.parametrize("layout", LAYOUTS)
@pytest.mark.parametrize("mode", ("links", "target"))
def test_active_paths_drive_cursor_pages_after_retirement(
    tmp_path: Path, layout: str, mode: str
) -> None:
    host = wiring.build(tmp_path / f"page-{layout}-{mode}", model.LIBRARY, layout=layout)
    _seed_rows(host, layout)
    expected_before = _oracle(host.database, layout)
    assert [target.key for target in expected_before] == ["B-A", "B-B", "B-C", "B-D"]

    first = _read(host, mode, limit=1)
    assert first.count == 4
    assert _page(first) == (("B-A", 1, {"label": "book-B-A", "rank": 10}),)
    assert first.next_cursor is not None
    _retire(host, model.MEMBER, "M-B")
    _retire(host, model.LOAN, "L-C1")
    expected_after = _oracle(host.database, layout)
    assert [target.key for target in expected_after] == ["B-A", "B-C", "B-D"]

    second = _read(host, mode, cursor=first.next_cursor, limit=1)
    assert second.count == 3
    assert _page(second) == (("B-C", 1, {"label": "book-B-C", "rank": 30}),)
    assert second.next_cursor is not None
    third = _read(host, mode, cursor=second.next_cursor, limit=1)
    assert third.count == 3
    assert _page(third) == (("B-D", 1, {"label": "book-B-D", "rank": 40}),)
    assert third.next_cursor is None
    tables = _layout_tables(layout)
    with closing(_connect_readonly(host.database)) as connection:
        connection.execute("PRAGMA query_only = ON")
        assert connection.execute(
            "SELECT state FROM codology_host_key_registry "
            "WHERE definition_identity = ? AND tenant = ? AND canonical_key = ?",
            (model.MEMBER.identity, _TENANT, "M-B"),
        ).fetchone() == ("retired",)
        assert connection.execute(
            f"SELECT version FROM {tables['member']} WHERE tenant = ? AND id = ?",
            (_TENANT, "M-B"),
        ).fetchone() == (2,)
        assert connection.execute(f"SELECT count(*) FROM {tables['book']}").fetchone()[0] == 5


@pytest.mark.parametrize("layout", LAYOUTS)
def test_isolated_and_total_retirements_drop_exact_targets(tmp_path: Path, layout: str) -> None:
    single = wiring.build(tmp_path / f"single-{layout}", model.LIBRARY, layout=layout)
    _seed_rows(single, layout)
    _retire(single, model.LOAN, "L-D")
    assert [target.key for target in _oracle(single.database, layout)] == ["B-A", "B-B", "B-C"]
    page = _read(single, "links")
    assert page.count == 3
    assert [row.key for row in page.rows] == ["B-A", "B-B", "B-C"]

    total = wiring.build(tmp_path / f"total-{layout}", model.LIBRARY, layout=layout)
    _seed_rows(total, layout)
    for key in _MEMBERS:
        _retire(total, model.MEMBER, key)
    assert _oracle(total.database, layout) == ()
    empty = _read(total, "links")
    assert empty.rows == ()
    assert empty.count == 0
    assert empty.next_cursor is None


@pytest.mark.parametrize("layout", LAYOUTS)
def test_route_aggregate_shares_the_active_target_set(tmp_path: Path, layout: str) -> None:
    host = wiring.build(tmp_path / f"aggregate-{layout}", model.LIBRARY, layout=layout)
    _seed_rows(host, layout)
    assert _aggregate(host) == 4
    _retire(host, model.MEMBER, "M-B")
    _retire(host, model.LOAN, "L-C1")
    assert _aggregate(host) == 3
    assert _read(host, "links").count == 3
    for key in _MEMBERS:
        if key != "M-B":
            _retire(host, model.MEMBER, key)
    assert _aggregate(host) == 0


@pytest.mark.parametrize("layout", LAYOUTS)
def test_host_without_lifecycle_claim_refuses_instead_of_reading(
    tmp_path: Path, layout: str
) -> None:
    host = wiring.build(tmp_path / f"no-claim-{layout}", model.LIBRARY, layout=layout)
    _seed_rows(host, layout)
    contract = replace(host.link_tools._contract, keys=KeyLedger(()))  # pyright: ignore[reportPrivateUsage]
    tools = HostLinkReadToolset(contract)
    tools.bind(host.session, child=wiring.CHILD, channel=wiring.CHANNEL, policy=host.policy)
    reader = GovernedReader(tools, host.grants)
    with pytest.raises(CodologyError) as refusal:
        reader.read(model.MEMBER, links=model.LIBRARY.links)
    assert (refusal.value.code, refusal.value.phase) == (ErrorCode.DENIED, ErrorPhase.READ)


@pytest.mark.parametrize("layout", LAYOUTS)
def test_missing_or_misbound_lifecycle_proof_refuses_whole_page(
    tmp_path: Path, layout: str
) -> None:
    host = wiring.build(tmp_path / f"proof-{layout}", model.LIBRARY, layout=layout)
    _seed_rows(host, layout)
    with closing(sqlite3.connect(host.database)) as connection:
        connection.execute(
            "DELETE FROM codology_host_key_registry "
            "WHERE definition_identity = ? AND tenant = ? AND canonical_key = ?",
            (model.LOAN.identity, _TENANT, "L-C2"),
        )
        connection.commit()
    before = _oracle(host.database, layout)
    with pytest.raises(CodologyError) as refusal:
        _read(host, "links")
    assert (refusal.value.code, refusal.value.phase) == (ErrorCode.DENIED, ErrorPhase.READ)
    assert _oracle(host.database, layout) == before
    with closing(sqlite3.connect(host.database)) as connection:
        assert connection.execute(
            "SELECT state FROM codology_host_key_registry "
            "WHERE definition_identity = ? AND tenant = ? AND canonical_key = ?",
            (model.BOOK.identity, _TENANT, "B-C"),
        ).fetchone() == ("active",)


@pytest.mark.parametrize("layout", LAYOUTS)
def test_drifted_registry_and_dangling_fk_are_refusals_not_absence(
    tmp_path: Path, layout: str
) -> None:
    drift = wiring.build(tmp_path / f"drift-{layout}", model.LIBRARY, layout=layout)
    _seed_rows(drift, layout)
    with closing(sqlite3.connect(drift.database)) as connection:
        connection.execute("DROP TABLE codology_host_key_registry")
        connection.execute(
            "CREATE TABLE codology_host_key_registry ("
            "definition_identity TEXT NOT NULL, tenant TEXT NOT NULL, "
            "canonical_key TEXT NOT NULL, state TEXT NOT NULL CHECK (state IN ('active')), "
            "PRIMARY KEY (definition_identity, tenant, canonical_key)) WITHOUT ROWID"
        )
        connection.commit()
    with pytest.raises(CodologyError):
        _read(drift, "links")

    dangling = wiring.build(tmp_path / f"dangling-{layout}", model.LIBRARY, layout=layout)
    _seed_rows(dangling, layout)
    _retire(dangling, model.LOAN, "L-C1")
    tables = _layout_tables(layout)
    with closing(sqlite3.connect(dangling.database)) as connection:
        connection.execute(
            f"UPDATE {tables['loan']} SET {tables['title']} = ? WHERE id = ?",
            ("B-MISSING", "L-D"),
        )
        connection.commit()
    with pytest.raises(CodologyError):
        _read(dangling, "links")
    assert [target.key for target in _oracle(dangling.database, layout)] == ["B-A", "B-B", "B-C"]
    with closing(_connect_readonly(dangling.database)) as connection:
        connection.execute("PRAGMA query_only = ON")
        assert connection.execute(
            f"SELECT {tables['title']} FROM {tables['loan']} WHERE id = ?", ("L-D",)
        ).fetchone() == ("B-MISSING",)


@pytest.mark.parametrize("layout", LAYOUTS)
def test_revoked_intermediate_refuses_a_live_cursor(tmp_path: Path, layout: str) -> None:
    host = wiring.build(tmp_path / f"revoke-{layout}", model.LIBRARY, layout=layout)
    _seed_rows(host, layout)
    first = _read(host, "links", limit=1)
    assert first.next_cursor is not None
    host.authority.revoke_permission(
        wiring.SUBJECT,
        _TENANT,
        "edge",
        model.MEMBER.identity,
        "loans",
        _SCOPE,
        actor="operator",
    )
    with pytest.raises(CodologyError):
        _read(host, "links", cursor=first.next_cursor, limit=1)
    assert [target.key for target in _oracle(host.database, layout)] == ["B-A", "B-B", "B-C", "B-D"]


def _issuer(root: Path) -> tuple[SQLiteDurableLocatorStore, HostDurableLocatorIssuer]:
    root.mkdir(parents=True, exist_ok=True)
    trust = ResolverTrustStore(root / "trust.sqlite3")
    trust.initialize()
    for host_id, role, credential in (
        (_ISSUER, "issuer", _CREDENTIAL),
        (_RESOLVER, "resolver", "active-path-resolver-credential-0002"),
    ):
        trust.enroll(
            host_id=host_id,
            role=cast(EnrollmentRole, role),
            namespace=_NAMESPACE,
            audience=_RESOLVER,
            credential=credential,
            expires_at=_NOW + 1000,
        )
    store = SQLiteDurableLocatorStore(
        root / "locators.sqlite3", namespace_id=_NAMESPACE, trust_root=_TRUST_ROOT
    )
    store.initialize()
    return store, HostDurableLocatorIssuer(
        store,
        trust,
        namespace_id=_NAMESPACE,
        issuer_credential=_CREDENTIAL,
        host_namespace="active-path-host",
        lineage="active-path-workflow",
        pin_reference="active-path-pin",
        clock=lambda: _NOW,
    )


def _recorded_targets(store_path: Path) -> tuple[tuple[str, str, str, int], ...]:
    with closing(sqlite3.connect(store_path)) as connection:
        rows = connection.execute(
            "SELECT payload FROM durable_locator_record ORDER BY record_id"
        ).fetchall()
    return tuple(
        (
            str(json.loads(row[0])["target"]["definition_identity"]),
            str(json.loads(row[0])["target"]["tenant"]),
            str(json.loads(row[0])["target"]["canonical_key"]),
            int(json.loads(row[0])["target"]["observed_revision"]),
        )
        for row in rows
    )


def _expected_records(targets: tuple[_Target, ...]) -> list[tuple[str, str, str, int]]:
    return [(model.BOOK.identity, _TENANT, target.key, target.revision) for target in targets]


@pytest.mark.parametrize("layout", LAYOUTS)
def test_issue_uses_active_paths_before_pagination(tmp_path: Path, layout: str) -> None:
    root = tmp_path / f"issue-{layout}"
    _store, issuer = _issuer(root)
    host = wiring.build(root, model.LIBRARY, layout=layout, durable_issuer=issuer)
    _seed_rows(host, layout)
    _retire(host, model.MEMBER, "M-A")
    expected = _oracle(host.database, layout)
    assert [target.key for target in expected] == ["B-B", "B-C", "B-D"]
    before = _recorded_targets(root / "locators.sqlite3")

    issued = host.reader.issue(
        model.MEMBER, operation_ref="active-path-issue-1", links=model.LIBRARY.links, limit=2
    )
    assert len(issued.rows) == 2
    assert issued.count == 3
    assert all(row.locator for row in issued.rows)
    after = _recorded_targets(root / "locators.sqlite3")
    assert sorted(after[len(before) :]) == sorted(_expected_records(expected[:2]))

    second = host.reader.issue(
        model.MEMBER, operation_ref="active-path-issue-2", links=model.LIBRARY.links, limit=10
    )
    assert len(second.rows) == 3
    assert sorted(_recorded_targets(root / "locators.sqlite3")) == sorted(
        _expected_records(expected[:2]) + _expected_records(expected)
    )

    for key in ("L-B", "L-C1", "L-C2", "L-D"):
        _retire(host, model.LOAN, key)
    assert _oracle(host.database, layout) == ()
    empty = host.reader.issue(
        model.MEMBER, operation_ref="active-path-issue-3", links=model.LIBRARY.links
    )
    assert empty.rows == ()
    assert empty.count == 0
    assert sorted(_recorded_targets(root / "locators.sqlite3")) == sorted(
        _expected_records(expected[:2]) + _expected_records(expected)
    )


def _handle(page: ReadPage, key: str) -> str:
    row = next(item for item in page.rows if item.key == key)
    assert row.handle is not None
    return row.handle


def _refuses_handle(host: ExampleHost, handle: str, key: str) -> None:
    with pytest.raises(CodologyError) as refusal:
        host.reader.resolve(model.BOOK, handle)
    assert (refusal.value.code, refusal.value.phase) == (ErrorCode.DENIED, ErrorPhase.READ)
    reply = host.link_tools.dispatch(
        HostToolCall(
            id="a4-resolve",
            tool_call_id="a4-resolve",
            tool_name="host_link_resolve",
            arguments={"definition": model.BOOK.identity, "handle": handle},
        ),
        host.grants,
    )
    assert reply.is_error and reply.texts == ("link read refused",)
    assert key not in reply.texts[0]


def _book_physical(
    host: ExampleHost, layout: str, key: str
) -> tuple[tuple[object, ...], tuple[object, ...]]:
    tables = _layout_tables(layout)
    with closing(_connect_readonly(host.database)) as connection:
        connection.execute("PRAGMA query_only = ON")
        row = connection.execute(
            f"SELECT version, label, rank FROM {tables['book']} WHERE tenant = ? AND id = ?",
            (_TENANT, key),
        ).fetchone()
        state = connection.execute(
            "SELECT state FROM codology_host_key_registry "
            "WHERE definition_identity = ? AND tenant = ? AND canonical_key = ?",
            (model.BOOK.identity, _TENANT, key),
        ).fetchone()
    assert row is not None and state is not None
    return row, state


@pytest.mark.parametrize("layout", LAYOUTS)
@pytest.mark.parametrize("mode", ("links", "target"))
def test_resolve_refuses_when_saved_route_loses_its_only_path(
    tmp_path: Path, layout: str, mode: str
) -> None:
    host = wiring.build(tmp_path / f"handle-path-{layout}-{mode}", model.LIBRARY, layout=layout)
    _seed_rows(host, layout)
    page = _read(host, mode)
    assert page.count == 4
    handles = {row.key: _handle(page, row.key) for row in page.rows}
    assert [target.key for target in _oracle(host.database, layout)] == [
        "B-A",
        "B-B",
        "B-C",
        "B-D",
    ]

    _retire(host, model.MEMBER, "M-B")
    _retire(host, model.LOAN, "L-D")
    assert [target.key for target in _oracle(host.database, layout)] == ["B-A", "B-C"]

    for key in ("B-B", "B-D"):
        _refuses_handle(host, handles[key], key)
        row, state = _book_physical(host, layout, key)
        assert row == (1, f"book-{key}", _BOOKS[key])
        assert state == ("active",)
    for key in ("B-A", "B-C"):
        resolved = host.reader.resolve(model.BOOK, handles[key])
        assert (resolved.key, resolved.revision) == (key, 1)
        assert dict(resolved.fields) == {"label": f"book-{key}", "rank": _BOOKS[key]}


@pytest.mark.parametrize("layout", LAYOUTS)
@pytest.mark.parametrize("mode", ("links", "target"))
def test_resolve_holds_saved_plan_alternative_branch(
    tmp_path: Path, layout: str, mode: str
) -> None:
    host = wiring.build(tmp_path / f"handle-branch-{layout}-{mode}", model.LIBRARY, layout=layout)
    _seed_rows(host, layout)
    page = _read(host, mode)
    handle = _handle(page, "B-C")

    _retire(host, model.LOAN, "L-C1")
    assert [target.key for target in _oracle(host.database, layout)] == [
        "B-A",
        "B-B",
        "B-C",
        "B-D",
    ]
    resolved = host.reader.resolve(model.BOOK, handle)
    assert (resolved.key, resolved.revision) == ("B-C", 1)
    assert dict(resolved.fields) == {"label": "book-B-C", "rank": 30}

    tables = _layout_tables(layout)
    title = tables["title"]
    with closing(_connect_readonly(host.database)) as connection:
        connection.execute("PRAGMA query_only = ON")
        active_loans = connection.execute(
            f"SELECT l.id FROM {tables['loan']} l WHERE l.{title} = ? "
            "AND l.tenant = ? AND l.scope = ? AND EXISTS ("
            "SELECT 1 FROM codology_host_key_registry k "
            "WHERE k.definition_identity = ? AND k.tenant = l.tenant "
            "AND k.canonical_key = l.id AND k.state = 'active')",
            ("B-C", _TENANT, _SCOPE, model.LOAN.identity),
        ).fetchall()
    assert [row[0] for row in active_loans] == ["L-C2"]
    assert _book_physical(host, layout, "B-C")[0] == (1, "book-B-C", 30)


@pytest.mark.parametrize("layout", LAYOUTS)
@pytest.mark.parametrize("mode", ("links", "target"))
def test_resolve_does_not_fall_back_to_a_new_route_after_saved_path_lost(
    tmp_path: Path, layout: str, mode: str
) -> None:
    host = wiring.build(tmp_path / f"handle-fallback-{layout}-{mode}", model.LIBRARY, layout=layout)
    _seed_rows(host, layout)
    page = _read(host, mode)
    handle = _handle(page, "B-A")
    tables = _layout_tables(layout)
    owner, title = tables["owner"], tables["title"]
    with closing(sqlite3.connect(host.database)) as connection:
        connection.execute(
            f"INSERT INTO {tables['reservation']} "
            f"(id, tenant, scope, label, version, {owner}, {title}) "
            "VALUES (?, ?, ?, ?, 1, ?, ?)",
            ("R-FALLBACK", _TENANT, _SCOPE, "reservation-fallback", "M-C1", "B-A"),
        )
        connection.commit()
    host.lifecycle_registry.issue(KeyEntry(model.RESERVATION, _TENANT, "R-FALLBACK"))
    _retire(host, model.MEMBER, "M-A")
    wiring.grant_alternate(host)

    with closing(_connect_readonly(host.database)) as connection:
        connection.execute("PRAGMA query_only = ON")
        active_fallback = connection.execute(
            f"SELECT r.id FROM {tables['reservation']} r "
            f"JOIN {tables['member']} m ON m.id = r.{owner} "
            "WHERE r.id = ? AND r.tenant = ? AND r.scope = ? "
            f"AND r.{title} = ? AND m.tenant = r.tenant AND m.scope = r.scope "
            "AND EXISTS (SELECT 1 FROM codology_host_key_registry kr "
            "WHERE kr.definition_identity = ? AND kr.tenant = r.tenant "
            "AND kr.canonical_key = r.id AND kr.state = 'active') "
            "AND EXISTS (SELECT 1 FROM codology_host_key_registry km "
            "WHERE km.definition_identity = ? AND km.tenant = m.tenant "
            "AND km.canonical_key = m.id AND km.state = 'active')",
            (
                "R-FALLBACK",
                _TENANT,
                _SCOPE,
                "B-A",
                model.RESERVATION.identity,
                model.MEMBER.identity,
            ),
        ).fetchall()
    assert [row[0] for row in active_fallback] == ["R-FALLBACK"]
    assert "B-A" not in [target.key for target in _oracle(host.database, layout)]
    assert "B-A" in [
        row.key for row in host.reader.read(model.MEMBER, links=("reservations", "book")).rows
    ]

    _refuses_handle(host, handle, "B-A")
    assert _book_physical(host, layout, "B-A")[0] == (1, "book-B-A", 10)


@pytest.mark.parametrize("layout", LAYOUTS)
def test_resolve_refuses_when_the_remaining_path_loses_proof(tmp_path: Path, layout: str) -> None:
    host = wiring.build(tmp_path / f"handle-proof-{layout}", model.LIBRARY, layout=layout)
    _seed_rows(host, layout)
    handle = _handle(_read(host, "links"), "B-C")
    _retire(host, model.LOAN, "L-C1")
    with closing(sqlite3.connect(host.database)) as connection:
        connection.execute(
            "DELETE FROM codology_host_key_registry "
            "WHERE definition_identity = ? AND tenant = ? AND canonical_key = ?",
            (model.LOAN.identity, _TENANT, "L-C2"),
        )
        connection.commit()

    _refuses_handle(host, handle, "B-C")
    assert _book_physical(host, layout, "B-C") == ((1, "book-B-C", 30), ("active",))


@pytest.mark.parametrize("layout", LAYOUTS)
def test_revoked_intermediate_refuses_a_live_handle(tmp_path: Path, layout: str) -> None:
    host = wiring.build(tmp_path / f"handle-revoke-{layout}", model.LIBRARY, layout=layout)
    _seed_rows(host, layout)
    handle = _handle(_read(host, "links"), "B-A")
    host.authority.revoke_permission(
        wiring.SUBJECT,
        _TENANT,
        "edge",
        model.MEMBER.identity,
        "loans",
        _SCOPE,
        actor="operator",
    )
    _refuses_handle(host, handle, "B-A")
    assert [target.key for target in _oracle(host.database, layout)] == [
        "B-A",
        "B-B",
        "B-C",
        "B-D",
    ]
