"""Focused checks for atomic ``Member`` row-and-key creation on SQLite.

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
from examples.governed_read.mapping import SCOPE, TENANT
from examples.governed_read.member_creation import MEMBER_DEFAULT_LABEL, normalize_member_creation
from examples.governed_read.member_creation_admission import admit_member_creation
from examples.governed_read.member_creation_write import MemberCreationRefused, create_member
from examples.governed_read.member_mapping import (
    FIELD_REMAPPED_MEMBER_LAYOUT,
    STANDARD_MEMBER_LAYOUT,
    MemberLayout,
    build_member_database,
    member_binding,
)
from examples.governed_read.model import BOOK, MEMBER, SESSION

CREATOR = "guide-creator"
CREATOR_CHILD = "guide-creator-child"
CREATOR_CHANNEL = "guide-creator-channel"
OTHER_SCOPE = "scope-other"
REFUSAL = "member creation was refused."
CREATED_KEY = "M-9"

# Physical maps written for the observer; deliberately not imported from the
# fixture layout records the writer consumes.
STANDARD_PHYSICAL = {
    "table": "lib_members",
    "key": "id",
    "tenant": "tenant",
    "scope": "scope",
    "label": "label",
    "revision": "version",
}
REMAPPED_PHYSICAL = {
    "table": "member_record_v2",
    "key": "id",
    "tenant": "tenant",
    "scope": "scope",
    "label": "label",
    "revision": "version",
}

LAYOUTS = [
    pytest.param(STANDARD_MEMBER_LAYOUT, STANDARD_PHYSICAL, id="standard"),
    pytest.param(FIELD_REMAPPED_MEMBER_LAYOUT, REMAPPED_PHYSICAL, id="field-remapped"),
]


@dataclass(frozen=True, slots=True)
class _MemberFiles:
    database: Path
    provider: SQLiteProvider
    registry: HostKeyRegistry


def _member_files(root: Path, layout: MemberLayout) -> _MemberFiles:
    database = build_member_database(root / "members.sqlite3", layout)
    provider = SQLiteProvider(database, SESSION, (member_binding(layout),))
    registry = HostKeyRegistry(provider, (MEMBER,))
    return _MemberFiles(database=database, provider=provider, registry=registry)


@dataclass(frozen=True, slots=True)
class _World:
    host: wiring.ExampleHost
    ticket: HostSession
    grants: SessionGrantSet
    files: _MemberFiles
    layout: MemberLayout
    physical: dict[str, str]


def _world(tmp_path: Path, layout: MemberLayout, physical: dict[str, str]) -> _World:
    host = wiring.build(tmp_path / "authority", model.LIBRARY)
    host.authority.create_account(
        CREATOR,
        "guide-creator@example.test",
        actor="operator",
        credential_hash="local-test-hash",
    )
    host.authority.add_membership(CREATOR, TENANT, actor="operator")
    host.authority.grant_permission(
        CREATOR, TENANT, "write", MEMBER.identity, "create", SCOPE, actor="operator"
    )
    ticket = host.registry.open(
        LoginIdentity(CREATOR, 1), tenant=TENANT, child=CREATOR_CHILD, channel=CREATOR_CHANNEL
    )
    grants = host.registry.authorize(ticket, child=CREATOR_CHILD, channel=CREATOR_CHANNEL)
    files = _member_files(tmp_path, layout)
    _seed_canaries(files, physical)
    return _World(
        host=host, ticket=ticket, grants=grants, files=files, layout=layout, physical=physical
    )


def _seed_canaries(files: _MemberFiles, physical: dict[str, str]) -> None:
    """Same key at another tenant/type and an out-of-scope row, as canaries."""
    with closing(sqlite3.connect(files.database)) as connection:
        connection.execute(
            f'INSERT INTO "{physical["table"]}" '
            f'("{physical["key"]}", "{physical["tenant"]}", "{physical["scope"]}", '
            f'"{physical["label"]}", "{physical["revision"]}") '
            "VALUES (?, ?, ?, ?, ?)",
            ("M-canary", "tenant-other", SCOPE, "canary", 1),
        )
        connection.execute(
            f'INSERT INTO "{physical["table"]}" '
            f'("{physical["key"]}", "{physical["tenant"]}", "{physical["scope"]}", '
            f'"{physical["label"]}", "{physical["revision"]}") '
            "VALUES (?, ?, ?, ?, ?)",
            ("M-outside", TENANT, OTHER_SCOPE, "outside", 5),
        )
        # The created key already issued for another definition: creation of
        # the Member must still succeed and must not touch this record.
        connection.execute(
            "INSERT INTO codology_host_key_registry "
            "(definition_identity, tenant, canonical_key, state) VALUES (?, ?, ?, 'active')",
            (BOOK.identity, TENANT, CREATED_KEY),
        )
        connection.commit()


_SnapshotRows = tuple[tuple[object, ...], ...]
_Snapshot = tuple[_SnapshotRows, _SnapshotRows]


def _snapshot(database: Path, physical: dict[str, str]) -> _Snapshot:
    """Independent read-only observation of business rows and registry records."""
    uri = f"{database.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        connection.execute("PRAGMA query_only = ON")
        members = connection.execute(
            f'SELECT "{physical["tenant"]}", "{physical["key"]}", "{physical["scope"]}", '
            f'"{physical["label"]}", "{physical["revision"]}" '
            f'FROM "{physical["table"]}" ORDER BY "{physical["tenant"]}", "{physical["key"]}"'
        ).fetchall()
        registry = connection.execute(
            "SELECT definition_identity, tenant, canonical_key, state "
            "FROM codology_host_key_registry "
            "ORDER BY definition_identity, tenant, canonical_key"
        ).fetchall()
    return tuple(tuple(row) for row in members), tuple(tuple(row) for row in registry)


def _admit(
    world: _World,
    values: dict[str, object] | None = None,
    *,
    scope: str = SCOPE,
) -> object:
    return admit_member_creation(
        boundary=PrincipalBoundary(world.host.policy),
        ticket=world.ticket,
        child=CREATOR_CHILD,
        channel=CREATOR_CHANNEL,
        grants=world.grants,
        values=normalize_member_creation({} if values is None else values),
        tenant=TENANT,
        scope=scope,
    )


def _create(
    world: _World,
    *,
    admission: object,
    key: object = CREATED_KEY,
    files: _MemberFiles | None = None,
    layout: MemberLayout | None = None,
) -> KeyEntry:
    chosen = world.files if files is None else files
    return create_member(
        admission=admission,
        key=key,
        provider=chosen.provider,
        registry=chosen.registry,
        layout=world.layout if layout is None else layout,
    )


def _assert_refused(excinfo: pytest.ExceptionInfo[MemberCreationRefused]) -> None:
    assert type(excinfo.value) is MemberCreationRefused
    assert str(excinfo.value) == REFUSAL
    assert CREATED_KEY not in str(excinfo.value)


@pytest.mark.parametrize(("layout", "physical"), LAYOUTS)
def test_create_with_default_label_commits_row_and_key_together(
    tmp_path: Path, layout: MemberLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout, physical)
    before = _snapshot(world.files.database, physical)

    entry = _create(world, admission=_admit(world))

    assert entry == KeyEntry(MEMBER, TENANT, CREATED_KEY)
    assert world.files.registry.permits(MEMBER, TENANT, CREATED_KEY)
    members, registry = _snapshot(world.files.database, physical)
    created = (TENANT, CREATED_KEY, SCOPE, MEMBER_DEFAULT_LABEL, 1)
    assert created in members
    assert registry.count((MEMBER.identity, TENANT, CREATED_KEY, "active")) == 1
    # Canaries survive the commit byte-for-byte.
    assert [row for row in members if row != created] == list(before[0])
    kept = [row for row in registry if row[:3] != (MEMBER.identity, TENANT, CREATED_KEY)]
    assert kept == list(before[1])


@pytest.mark.parametrize(("layout", "physical"), LAYOUTS)
def test_create_with_explicit_label_keeps_the_override_stored(
    tmp_path: Path, layout: MemberLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout, physical)

    _create(world, admission=_admit(world, {"label": "member-nine"}))

    members, _registry = _snapshot(world.files.database, physical)
    assert (TENANT, CREATED_KEY, SCOPE, "member-nine", 1) in members


@pytest.mark.parametrize(("layout", "physical"), LAYOUTS)
def test_duplicate_create_refuses_even_under_another_scope(
    tmp_path: Path, layout: MemberLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout, physical)
    world.host.authority.grant_permission(
        CREATOR, TENANT, "write", MEMBER.identity, "create", OTHER_SCOPE, actor="operator"
    )
    world = replace(
        world,
        grants=world.host.registry.authorize(
            world.ticket, child=CREATOR_CHILD, channel=CREATOR_CHANNEL
        ),
    )
    _create(world, admission=_admit(world, {"label": "first"}))
    committed = _snapshot(world.files.database, physical)

    with pytest.raises(MemberCreationRefused) as same_scope:
        _create(world, admission=_admit(world, {"label": "second"}))
    _assert_refused(same_scope)
    with pytest.raises(MemberCreationRefused) as other_scope:
        _create(world, admission=_admit(world, {}, scope=OTHER_SCOPE))
    _assert_refused(other_scope)

    assert _snapshot(world.files.database, physical) == committed


@pytest.mark.parametrize(("layout", "physical"), LAYOUTS)
def test_retired_tombstone_refuses_reissue_without_touching_the_row(
    tmp_path: Path, layout: MemberLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout, physical)
    entry = _create(world, admission=_admit(world))
    world.files.registry.retire(entry, 1)
    retired = _snapshot(world.files.database, physical)

    with pytest.raises(MemberCreationRefused) as excinfo:
        _create(world, admission=_admit(world, {"label": "again"}))
    _assert_refused(excinfo)

    assert _snapshot(world.files.database, physical) == retired
    members, registry = retired
    assert (TENANT, CREATED_KEY, SCOPE, MEMBER_DEFAULT_LABEL, 2) in members
    assert (MEMBER.identity, TENANT, CREATED_KEY, "retired") in registry


@pytest.mark.parametrize(("layout", "physical"), LAYOUTS)
def test_purged_tombstone_refuses_reissue_without_a_new_row(
    tmp_path: Path, layout: MemberLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout, physical)
    entry = _create(world, admission=_admit(world))
    world.files.registry.retire(entry, 1)
    world.files.registry.purge(entry)
    purged = _snapshot(world.files.database, physical)

    with pytest.raises(MemberCreationRefused) as excinfo:
        _create(world, admission=_admit(world, {"label": "again"}))
    _assert_refused(excinfo)

    assert _snapshot(world.files.database, physical) == purged
    members, registry = purged
    assert all(row[1] != CREATED_KEY for row in members if row[0] == TENANT)
    assert (MEMBER.identity, TENANT, CREATED_KEY, "purged") in registry


@pytest.mark.parametrize(("layout", "physical"), LAYOUTS)
def test_row_without_registry_refuses_without_implicit_repair(
    tmp_path: Path, layout: MemberLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout, physical)
    with closing(sqlite3.connect(world.files.database)) as connection:
        connection.execute(
            f'INSERT INTO "{physical["table"]}" '
            f'("{physical["key"]}", "{physical["tenant"]}", "{physical["scope"]}", '
            f'"{physical["label"]}", "{physical["revision"]}") '
            "VALUES (?, ?, ?, ?, ?)",
            (CREATED_KEY, TENANT, SCOPE, "half", 1),
        )
        connection.commit()
    half_state = _snapshot(world.files.database, physical)

    with pytest.raises(MemberCreationRefused) as excinfo:
        _create(world, admission=_admit(world))
    _assert_refused(excinfo)

    assert _snapshot(world.files.database, physical) == half_state


@pytest.mark.parametrize(("layout", "physical"), LAYOUTS)
def test_registry_without_row_refuses_without_implicit_repair(
    tmp_path: Path, layout: MemberLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout, physical)
    # Bootstrap issuance only: an active record with no mapped row.
    world.files.registry.issue(KeyEntry(MEMBER, TENANT, CREATED_KEY))
    half_state = _snapshot(world.files.database, physical)

    with pytest.raises(MemberCreationRefused) as excinfo:
        _create(world, admission=_admit(world))
    _assert_refused(excinfo)

    assert _snapshot(world.files.database, physical) == half_state


@pytest.mark.parametrize(("layout", "physical"), LAYOUTS)
def test_second_write_constraint_rolls_back_the_first_write(
    tmp_path: Path, layout: MemberLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout, physical)
    # The trigger aborts the registry insert (the second write) only when the
    # business row (the first write) is already present in the transaction, so
    # a refusal here proves the first write ran and was rolled back with it.
    with closing(sqlite3.connect(world.files.database)) as connection:
        connection.execute(
            "CREATE TRIGGER member_create_sabotage BEFORE INSERT "
            "ON codology_host_key_registry "
            "BEGIN SELECT RAISE(ABORT, 'fixture sabotage') WHERE EXISTS "
            f'(SELECT 1 FROM "{physical["table"]}" '
            f'WHERE "{physical["tenant"]}" = NEW.tenant '
            f'AND "{physical["key"]}" = NEW.canonical_key); END'
        )
        connection.commit()
    baseline = _snapshot(world.files.database, physical)

    with pytest.raises(MemberCreationRefused) as excinfo:
        _create(world, admission=_admit(world))
    _assert_refused(excinfo)

    assert _snapshot(world.files.database, physical) == baseline


@pytest.mark.parametrize(("layout", "physical"), LAYOUTS)
def test_wrong_file_proof_refuses_without_writes_to_either_file(
    tmp_path: Path, layout: MemberLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout, physical)
    other = _member_files(tmp_path / "other", layout)
    before = _snapshot(world.files.database, physical)
    other_before = _snapshot(other.database, physical)

    with pytest.raises(MemberCreationRefused) as excinfo:
        create_member(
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
            FIELD_REMAPPED_MEMBER_LAYOUT,
            REMAPPED_PHYSICAL,
            STANDARD_MEMBER_LAYOUT,
            id="standard-layout",
        ),
        pytest.param(
            STANDARD_MEMBER_LAYOUT,
            STANDARD_PHYSICAL,
            FIELD_REMAPPED_MEMBER_LAYOUT,
            id="remapped-layout",
        ),
    ],
)
def test_wrong_mapping_proof_refuses_without_writes(
    tmp_path: Path, layout: MemberLayout, physical: dict[str, str], wrong: MemberLayout
) -> None:
    world = _world(tmp_path, layout, physical)
    before = _snapshot(world.files.database, physical)

    with pytest.raises(MemberCreationRefused) as excinfo:
        _create(world, admission=_admit(world), layout=wrong)
    _assert_refused(excinfo)

    assert _snapshot(world.files.database, physical) == before


def test_forged_admission_refuses_at_the_write_boundary(tmp_path: Path) -> None:
    world = _world(tmp_path, STANDARD_MEMBER_LAYOUT, STANDARD_PHYSICAL)
    before = _snapshot(world.files.database, STANDARD_PHYSICAL)

    for candidate in (object(), None, {"label": "member-nine"}, normalize_member_creation({})):
        with pytest.raises(MemberCreationRefused) as excinfo:
            _create(world, admission=candidate)
        _assert_refused(excinfo)

    assert _snapshot(world.files.database, STANDARD_PHYSICAL) == before


@pytest.mark.parametrize("bad_key", ["", " M-9", "M-9 ", "M-*", "M\t9", 7, None])
def test_noncanonical_key_refuses_without_writes(tmp_path: Path, bad_key: object) -> None:
    world = _world(tmp_path, STANDARD_MEMBER_LAYOUT, STANDARD_PHYSICAL)
    before = _snapshot(world.files.database, STANDARD_PHYSICAL)

    with pytest.raises(MemberCreationRefused) as excinfo:
        _create(world, admission=_admit(world), key=bad_key)
    _assert_refused(excinfo)

    assert _snapshot(world.files.database, STANDARD_PHYSICAL) == before
