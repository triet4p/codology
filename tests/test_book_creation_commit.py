"""Focused checks for atomic ``Book`` row-and-key creation on SQLite.

Every observation below comes from a separate read-only connection using a
physical map written in this file, never from the writer's own layout record.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from codology.adapters.sqlite.provider import SQLiteProvider
from codology.host.authority.keys import HostKeyRegistry
from codology.host.authority.login import LoginIdentity
from codology.host.authority.principal import PrincipalBoundary
from codology.host.authority.session import HostSession, SessionGrantSet
from codology.read.typed_object import KeyEntry
from examples.governed_read import model, wiring
from examples.governed_read.book_creation import normalize_book_creation
from examples.governed_read.book_creation_admission import admit_book_creation
from examples.governed_read.book_creation_write import BookCreationRefused, create_book
from examples.governed_read.book_mapping import (
    FIELD_REMAPPED_BOOK_LAYOUT,
    STANDARD_BOOK_LAYOUT,
    BookLayout,
    book_binding,
    build_book_database,
)
from examples.governed_read.mapping import SCOPE, TENANT
from examples.governed_read.model import BOOK, MEMBER, SESSION

CREATOR = "guide-creator"
CREATOR_CHILD = "guide-creator-child"
CREATOR_CHANNEL = "guide-creator-channel"
OTHER_SCOPE = "scope-other"
REFUSAL = "book creation was refused."
CREATED_KEY = "B-9"

# Physical maps written for the observer; deliberately not imported from the
# fixture layout records the writer consumes.
STANDARD_PHYSICAL = {
    "table": "library_books",
    "key": "id",
    "tenant": "tenant",
    "scope": "scope",
    "label": "label",
    "rank": "rank",
    "revision": "version",
}
REMAPPED_PHYSICAL = {
    "table": "library_book_record_v2",
    "key": "book_key",
    "tenant": "tenant_ref",
    "scope": "scope_ref",
    "label": "label",
    "rank": "rank_value",
    "revision": "revision_no",
}

LAYOUTS = [
    pytest.param(STANDARD_BOOK_LAYOUT, STANDARD_PHYSICAL, id="standard"),
    pytest.param(FIELD_REMAPPED_BOOK_LAYOUT, REMAPPED_PHYSICAL, id="field-remapped"),
]


@dataclass(frozen=True, slots=True)
class _BookFiles:
    database: Path
    provider: SQLiteProvider
    registry: HostKeyRegistry


def _book_files(root: Path, layout: BookLayout) -> _BookFiles:
    database = build_book_database(root / "books.sqlite3", layout)
    provider = SQLiteProvider(database, SESSION, (book_binding(layout),))
    registry = HostKeyRegistry(provider, (BOOK,))
    return _BookFiles(database=database, provider=provider, registry=registry)


@dataclass(frozen=True, slots=True)
class _World:
    host: wiring.ExampleHost
    ticket: HostSession
    grants: SessionGrantSet
    files: _BookFiles
    layout: BookLayout
    physical: dict[str, str]


def _world(tmp_path: Path, layout: BookLayout, physical: dict[str, str]) -> _World:
    host = wiring.build(tmp_path / "authority", model.LIBRARY)
    host.authority.create_account(
        CREATOR,
        "guide-creator@example.test",
        actor="operator",
        credential_hash="local-test-hash",
    )
    host.authority.add_membership(CREATOR, TENANT, actor="operator")
    host.authority.grant_permission(
        CREATOR, TENANT, "write", BOOK.identity, "create", SCOPE, actor="operator"
    )
    ticket = host.registry.open(
        LoginIdentity(CREATOR, 1), tenant=TENANT, child=CREATOR_CHILD, channel=CREATOR_CHANNEL
    )
    grants = host.registry.authorize(ticket, child=CREATOR_CHILD, channel=CREATOR_CHANNEL)
    files = _book_files(tmp_path, layout)
    _seed_canaries(files, physical)
    return _World(
        host=host, ticket=ticket, grants=grants, files=files, layout=layout, physical=physical
    )


def _seed_canaries(files: _BookFiles, physical: dict[str, str]) -> None:
    """Same key at another tenant/type and an out-of-scope row, as canaries."""
    with closing(sqlite3.connect(files.database)) as connection:
        connection.execute(
            f'INSERT INTO "{physical["table"]}" '
            f'("{physical["key"]}", "{physical["tenant"]}", "{physical["scope"]}", '
            f'"{physical["label"]}", "{physical["rank"]}", "{physical["revision"]}") '
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("B-canary", "tenant-other", SCOPE, "canary", 9, 1),
        )
        connection.execute(
            f'INSERT INTO "{physical["table"]}" '
            f'("{physical["key"]}", "{physical["tenant"]}", "{physical["scope"]}", '
            f'"{physical["label"]}", "{physical["rank"]}", "{physical["revision"]}") '
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("B-outside", TENANT, OTHER_SCOPE, "outside", 3, 5),
        )
        # The created key already issued for another definition: creation of
        # the Book must still succeed and must not touch this record.
        connection.execute(
            "INSERT INTO codology_host_key_registry "
            "(definition_identity, tenant, canonical_key, state) VALUES (?, ?, ?, 'active')",
            (MEMBER.identity, TENANT, CREATED_KEY),
        )
        connection.commit()


_SnapshotRows = tuple[tuple[object, ...], ...]
_Snapshot = tuple[_SnapshotRows, _SnapshotRows]


def _snapshot(database: Path, physical: dict[str, str]) -> _Snapshot:
    """Independent read-only observation of business rows and registry records."""
    uri = f"{database.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        connection.execute("PRAGMA query_only = ON")
        books = connection.execute(
            f'SELECT "{physical["tenant"]}", "{physical["key"]}", "{physical["scope"]}", '
            f'"{physical["label"]}", "{physical["rank"]}", "{physical["revision"]}" '
            f'FROM "{physical["table"]}" ORDER BY "{physical["tenant"]}", "{physical["key"]}"'
        ).fetchall()
        registry = connection.execute(
            "SELECT definition_identity, tenant, canonical_key, state "
            "FROM codology_host_key_registry "
            "ORDER BY definition_identity, tenant, canonical_key"
        ).fetchall()
    return tuple(tuple(row) for row in books), tuple(tuple(row) for row in registry)


def _admit(
    world: _World,
    values: dict[str, object] | None = None,
    *,
    scope: str = SCOPE,
) -> object:
    return admit_book_creation(
        boundary=PrincipalBoundary(world.host.policy),
        ticket=world.ticket,
        child=CREATOR_CHILD,
        channel=CREATOR_CHANNEL,
        grants=world.grants,
        values=normalize_book_creation({"label": "manual"} if values is None else values),
        tenant=TENANT,
        scope=scope,
    )


def _create(
    world: _World,
    *,
    admission: object,
    key: object = CREATED_KEY,
    files: _BookFiles | None = None,
    layout: BookLayout | None = None,
) -> KeyEntry:
    chosen = world.files if files is None else files
    return create_book(
        admission=admission,
        key=key,
        provider=chosen.provider,
        registry=chosen.registry,
        layout=world.layout if layout is None else layout,
    )


def _assert_refused(excinfo: pytest.ExceptionInfo[BookCreationRefused]) -> None:
    assert type(excinfo.value) is BookCreationRefused
    assert str(excinfo.value) == REFUSAL
    assert CREATED_KEY not in str(excinfo.value)


@pytest.mark.parametrize(("layout", "physical"), LAYOUTS)
def test_create_with_default_rank_commits_row_and_key_together(
    tmp_path: Path, layout: BookLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout, physical)
    before = _snapshot(world.files.database, physical)

    entry = _create(world, admission=_admit(world))

    assert entry == KeyEntry(BOOK, TENANT, CREATED_KEY)
    assert world.files.registry.permits(BOOK, TENANT, CREATED_KEY)
    books, registry = _snapshot(world.files.database, physical)
    created = (TENANT, CREATED_KEY, SCOPE, "manual", 0, 1)
    assert created in books
    assert registry.count((BOOK.identity, TENANT, CREATED_KEY, "active")) == 1
    # Canaries survive the commit byte-for-byte.
    assert [row for row in books if row != created] == list(before[0])
    kept = [row for row in registry if row[:3] != (BOOK.identity, TENANT, CREATED_KEY)]
    assert kept == list(before[1])


@pytest.mark.parametrize(("layout", "physical"), LAYOUTS)
def test_create_with_explicit_rank_keeps_the_override_stored(
    tmp_path: Path, layout: BookLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout, physical)

    _create(world, admission=_admit(world, {"label": "manual", "rank": 7}))

    books, _registry = _snapshot(world.files.database, physical)
    assert (TENANT, CREATED_KEY, SCOPE, "manual", 7, 1) in books


@pytest.mark.parametrize(("layout", "physical"), LAYOUTS)
def test_duplicate_create_refuses_even_under_another_scope(
    tmp_path: Path, layout: BookLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout, physical)
    world.host.authority.grant_permission(
        CREATOR, TENANT, "write", BOOK.identity, "create", OTHER_SCOPE, actor="operator"
    )
    world = replace(
        world,
        grants=world.host.registry.authorize(
            world.ticket, child=CREATOR_CHILD, channel=CREATOR_CHANNEL
        ),
    )
    _create(world, admission=_admit(world, {"label": "first", "rank": 2}))
    committed = _snapshot(world.files.database, physical)

    with pytest.raises(BookCreationRefused) as same_scope:
        _create(world, admission=_admit(world, {"label": "second", "rank": 8}))
    _assert_refused(same_scope)
    with pytest.raises(BookCreationRefused) as other_scope:
        _create(world, admission=_admit(world, {"label": "third"}, scope=OTHER_SCOPE))
    _assert_refused(other_scope)

    assert _snapshot(world.files.database, physical) == committed


@pytest.mark.parametrize(("layout", "physical"), LAYOUTS)
def test_retired_tombstone_refuses_reissue_without_touching_the_row(
    tmp_path: Path, layout: BookLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout, physical)
    entry = _create(world, admission=_admit(world))
    world.files.registry.retire(entry, 1)
    retired = _snapshot(world.files.database, physical)

    with pytest.raises(BookCreationRefused) as excinfo:
        _create(world, admission=_admit(world, {"label": "again"}))
    _assert_refused(excinfo)

    assert _snapshot(world.files.database, physical) == retired
    books, registry = retired
    assert (TENANT, CREATED_KEY, SCOPE, "manual", 0, 2) in books
    assert (BOOK.identity, TENANT, CREATED_KEY, "retired") in registry


@pytest.mark.parametrize(("layout", "physical"), LAYOUTS)
def test_purged_tombstone_refuses_reissue_without_a_new_row(
    tmp_path: Path, layout: BookLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout, physical)
    entry = _create(world, admission=_admit(world))
    world.files.registry.retire(entry, 1)
    world.files.registry.purge(entry)
    purged = _snapshot(world.files.database, physical)

    with pytest.raises(BookCreationRefused) as excinfo:
        _create(world, admission=_admit(world, {"label": "again"}))
    _assert_refused(excinfo)

    assert _snapshot(world.files.database, physical) == purged
    books, registry = purged
    assert all(row[1] != CREATED_KEY for row in books if row[0] == TENANT)
    assert (BOOK.identity, TENANT, CREATED_KEY, "purged") in registry


@pytest.mark.parametrize(("layout", "physical"), LAYOUTS)
def test_row_without_registry_refuses_without_implicit_repair(
    tmp_path: Path, layout: BookLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout, physical)
    with closing(sqlite3.connect(world.files.database)) as connection:
        connection.execute(
            f'INSERT INTO "{physical["table"]}" '
            f'("{physical["key"]}", "{physical["tenant"]}", "{physical["scope"]}", '
            f'"{physical["label"]}", "{physical["rank"]}", "{physical["revision"]}") '
            "VALUES (?, ?, ?, ?, ?, ?)",
            (CREATED_KEY, TENANT, SCOPE, "half", 4, 1),
        )
        connection.commit()
    half_state = _snapshot(world.files.database, physical)

    with pytest.raises(BookCreationRefused) as excinfo:
        _create(world, admission=_admit(world))
    _assert_refused(excinfo)

    assert _snapshot(world.files.database, physical) == half_state


@pytest.mark.parametrize(("layout", "physical"), LAYOUTS)
def test_registry_without_row_refuses_without_implicit_repair(
    tmp_path: Path, layout: BookLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout, physical)
    # Bootstrap issuance only: an active record with no mapped row.
    world.files.registry.issue(KeyEntry(BOOK, TENANT, CREATED_KEY))
    half_state = _snapshot(world.files.database, physical)

    with pytest.raises(BookCreationRefused) as excinfo:
        _create(world, admission=_admit(world))
    _assert_refused(excinfo)

    assert _snapshot(world.files.database, physical) == half_state


@pytest.mark.parametrize(("layout", "physical"), LAYOUTS)
def test_second_write_constraint_rolls_back_the_first_write(
    tmp_path: Path, layout: BookLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout, physical)
    # The trigger aborts the registry insert (the second write) only when the
    # business row (the first write) is already present in the transaction, so
    # a refusal here proves the first write ran and was rolled back with it.
    with closing(sqlite3.connect(world.files.database)) as connection:
        connection.execute(
            "CREATE TRIGGER book_create_sabotage BEFORE INSERT "
            "ON codology_host_key_registry "
            "BEGIN SELECT RAISE(ABORT, 'fixture sabotage') WHERE EXISTS "
            f'(SELECT 1 FROM "{physical["table"]}" '
            f'WHERE "{physical["tenant"]}" = NEW.tenant '
            f'AND "{physical["key"]}" = NEW.canonical_key); END'
        )
        connection.commit()
    baseline = _snapshot(world.files.database, physical)

    with pytest.raises(BookCreationRefused) as excinfo:
        _create(world, admission=_admit(world))
    _assert_refused(excinfo)

    assert _snapshot(world.files.database, physical) == baseline


@pytest.mark.parametrize(("layout", "physical"), LAYOUTS)
def test_wrong_file_proof_refuses_without_writes_to_either_file(
    tmp_path: Path, layout: BookLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout, physical)
    other = _book_files(tmp_path / "other", layout)
    before = _snapshot(world.files.database, physical)
    other_before = _snapshot(other.database, physical)

    with pytest.raises(BookCreationRefused) as excinfo:
        create_book(
            admission=_admit(world),
            key=CREATED_KEY,
            provider=world.files.provider,
            registry=other.registry,
            layout=layout,
        )
    _assert_refused(excinfo)

    assert _snapshot(world.files.database, physical) == before
    assert _snapshot(other.database, physical) == other_before


@pytest.mark.parametrize(
    ("layout", "physical", "wrong"),
    [
        pytest.param(
            FIELD_REMAPPED_BOOK_LAYOUT,
            REMAPPED_PHYSICAL,
            STANDARD_BOOK_LAYOUT,
            id="standard-layout",
        ),
        pytest.param(
            STANDARD_BOOK_LAYOUT,
            STANDARD_PHYSICAL,
            FIELD_REMAPPED_BOOK_LAYOUT,
            id="remapped-layout",
        ),
    ],
)
def test_wrong_mapping_proof_refuses_without_writes(
    tmp_path: Path, layout: BookLayout, physical: dict[str, str], wrong: BookLayout
) -> None:
    world = _world(tmp_path, layout, physical)
    before = _snapshot(world.files.database, physical)

    with pytest.raises(BookCreationRefused) as excinfo:
        _create(world, admission=_admit(world), layout=wrong)
    _assert_refused(excinfo)

    assert _snapshot(world.files.database, physical) == before


def test_forged_admission_refuses_at_the_write_boundary(tmp_path: Path) -> None:
    world = _world(tmp_path, STANDARD_BOOK_LAYOUT, STANDARD_PHYSICAL)
    before = _snapshot(world.files.database, STANDARD_PHYSICAL)

    for candidate in (object(), None, {"label": "manual"}, normalize_book_creation({"label": "x"})):
        with pytest.raises(BookCreationRefused) as excinfo:
            _create(world, admission=candidate)
        _assert_refused(excinfo)

    assert _snapshot(world.files.database, STANDARD_PHYSICAL) == before


@pytest.mark.parametrize("bad_key", ["", " B-9", "B-9 ", "B-*", "B\t9", 7, None])
def test_noncanonical_key_refuses_without_writes(tmp_path: Path, bad_key: object) -> None:
    world = _world(tmp_path, STANDARD_BOOK_LAYOUT, STANDARD_PHYSICAL)
    before = _snapshot(world.files.database, STANDARD_PHYSICAL)

    with pytest.raises(BookCreationRefused) as excinfo:
        _create(world, admission=_admit(world), key=bad_key)
    _assert_refused(excinfo)

    assert _snapshot(world.files.database, STANDARD_PHYSICAL) == before
