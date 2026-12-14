"""Focused checks for atomic ``Loan`` row-and-key creation on SQLite.

Every observation below comes from a separate read-only connection using a
physical map written in this file, never from the writer's own layout record.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from typing import cast

import pytest

from codology.adapters.sqlite.provider import SQLiteProvider
from codology.host.authority.keys import HostKeyRegistry
from codology.host.authority.login import LoginIdentity
from codology.host.authority.principal import PrincipalBoundary
from codology.host.authority.session import HostSession, SessionGrantSet
from codology.read.typed_object import KeyEntry
from examples.governed_read import model, wiring
from examples.governed_read.loan_creation import normalize_loan_creation
from examples.governed_read.loan_creation_admission import (
    LoanCreationAdmissionRefused,
    admit_loan_creation,
)
from examples.governed_read.loan_creation_write import LoanCreationRefused, create_loan
from examples.governed_read.loan_mapping import (
    REMAPPED_LOAN_LAYOUT,
    STANDARD_LOAN_LAYOUT,
    LoanLayout,
)
from examples.governed_read.mapping import SCOPE, TENANT, bindings_for
from examples.governed_read.model import LOAN, MEMBER, SESSION

CREATOR = "guide-creator"
CREATOR_CHILD = "guide-creator-child"
CREATOR_CHANNEL = "guide-creator-channel"
OTHER_SCOPE = "scope-other"
OTHER_TENANT = "tenant-other"
REFUSAL = "loan creation was refused."
CREATED_KEY = "L-9"

# Physical maps written for the observer; deliberately not imported from the
# fixture layout records the writer consumes.
STANDARD_PHYSICAL = {
    "loan_table": "lib_loans",
    "member_table": "lib_members",
    "key": "id",
    "tenant": "tenant",
    "scope": "scope",
    "label": "label",
    "status": "status",
    "revision": "version",
    "owner": "member_id",
    "title": "book_id",
}
REMAPPED_PHYSICAL = {
    "loan_table": "loan_record_v2",
    "member_table": "member_record_v2",
    "key": "id",
    "tenant": "tenant",
    "scope": "scope",
    "label": "label",
    "status": "status_value",
    "revision": "version",
    "owner": "owner_ref",
    "title": "title_ref",
}

LAYOUTS = [
    pytest.param("primary", STANDARD_LOAN_LAYOUT, STANDARD_PHYSICAL, id="standard"),
    pytest.param("remapped", REMAPPED_LOAN_LAYOUT, REMAPPED_PHYSICAL, id="remapped"),
]


@dataclass(frozen=True, slots=True)
class _World:
    host: wiring.ExampleHost
    provider: SQLiteProvider
    ticket: HostSession
    grants: SessionGrantSet
    layout_name: str
    layout: LoanLayout
    physical: dict[str, str]


def _world(
    tmp_path: Path, layout_name: str, layout: LoanLayout, physical: dict[str, str]
) -> _World:
    host = wiring.build(tmp_path, model.LIBRARY, layout=layout_name)
    host.authority.create_account(
        CREATOR,
        "guide-creator@example.test",
        actor="operator",
        credential_hash="local-test-hash",
    )
    host.authority.add_membership(CREATOR, TENANT, actor="operator")
    host.authority.grant_permission(
        CREATOR, TENANT, "write", LOAN.identity, "create", SCOPE, actor="operator"
    )
    ticket = host.registry.open(
        LoginIdentity(CREATOR, 1), tenant=TENANT, child=CREATOR_CHILD, channel=CREATOR_CHANNEL
    )
    grants = host.registry.authorize(ticket, child=CREATOR_CHILD, channel=CREATOR_CHANNEL)
    provider = SQLiteProvider(host.database, SESSION, bindings_for(model.LIBRARY, layout_name))
    return _World(
        host=host,
        provider=provider,
        ticket=ticket,
        grants=grants,
        layout_name=layout_name,
        layout=layout,
        physical=physical,
    )


_SnapshotRows = tuple[tuple[object, ...], ...]
_Snapshot = tuple[_SnapshotRows, _SnapshotRows, _SnapshotRows]


def _snapshot(database: Path, physical: dict[str, str]) -> _Snapshot:
    """Independent read-only observation of loan/member rows and registry records."""
    uri = f"{database.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        connection.execute("PRAGMA query_only = ON")
        loans = connection.execute(
            f'SELECT "{physical["tenant"]}", "{physical["key"]}", "{physical["scope"]}", '
            f'"{physical["label"]}", "{physical["status"]}", "{physical["revision"]}", '
            f'"{physical["owner"]}", "{physical["title"]}" '
            f'FROM "{physical["loan_table"]}" '
            f'ORDER BY "{physical["tenant"]}", "{physical["key"]}"'
        ).fetchall()
        members = connection.execute(
            f'SELECT "{physical["tenant"]}", "{physical["key"]}", "{physical["scope"]}", '
            f'"label", "{physical["revision"]}" '
            f'FROM "{physical["member_table"]}" '
            f'ORDER BY "{physical["tenant"]}", "{physical["key"]}"'
        ).fetchall()
        registry = connection.execute(
            "SELECT definition_identity, tenant, canonical_key, state "
            "FROM codology_host_key_registry "
            "ORDER BY definition_identity, tenant, canonical_key"
        ).fetchall()
    return (
        tuple(tuple(row) for row in loans),
        tuple(tuple(row) for row in members),
        tuple(tuple(row) for row in registry),
    )


def _foreign_key_violations(database: Path) -> list[tuple[object, ...]]:
    uri = f"{database.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        connection.execute("PRAGMA query_only = ON")
        return [tuple(row) for row in connection.execute("PRAGMA foreign_key_check").fetchall()]


def _admit(
    world: _World,
    values: dict[str, object] | None = None,
    *,
    scope: str = SCOPE,
) -> object:
    return admit_loan_creation(
        boundary=PrincipalBoundary(world.host.policy),
        ticket=world.ticket,
        child=CREATOR_CHILD,
        channel=CREATOR_CHANNEL,
        grants=world.grants,
        values=normalize_loan_creation(
            {"label": "loan-new", "member": "M-2"} if values is None else values
        ),
        tenant=TENANT,
        scope=scope,
    )


def _create(
    world: _World,
    *,
    admission: object,
    key: object = CREATED_KEY,
    registry: object = None,
    layout: LoanLayout | None = None,
) -> KeyEntry:
    return create_loan(
        admission=admission,
        key=key,
        provider=world.provider,
        registry=cast(
            HostKeyRegistry,
            world.host.key_registry if registry is None else registry,
        ),
        layout=world.layout if layout is None else layout,
    )


def _assert_refused(excinfo: pytest.ExceptionInfo[LoanCreationRefused]) -> None:
    assert type(excinfo.value) is LoanCreationRefused
    assert str(excinfo.value) == REFUSAL
    assert CREATED_KEY not in str(excinfo.value)


def _insert_member(world: _World, key: str, tenant: str, scope: str, *, issue: bool) -> None:
    physical = world.physical
    with closing(sqlite3.connect(world.host.database)) as connection:
        connection.execute(
            f'INSERT INTO "{physical["member_table"]}" '
            f'("{physical["key"]}", "{physical["tenant"]}", "{physical["scope"]}", '
            '"label", "version") VALUES (?, ?, ?, ?, 1)',
            (key, tenant, scope, f"member-{key}"),
        )
        connection.commit()
    if issue:
        world.host.lifecycle_registry.issue(KeyEntry(MEMBER, tenant, key))


@pytest.mark.parametrize(("layout_name", "layout", "physical"), LAYOUTS)
def test_create_draft_commits_row_owner_fk_and_key_together(
    tmp_path: Path, layout_name: str, layout: LoanLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout_name, layout, physical)
    before = _snapshot(world.host.database, physical)
    seeded_loans = {(row[0], row[1]): (row[4], row[6], row[7]) for row in before[0]}
    assert seeded_loans[(TENANT, "L-1")] == ("LENT", "M-1", "B-1")
    assert seeded_loans[(TENANT, "L-4")] == ("DRAFT", "M-1", None)

    entry = _create(world, admission=_admit(world))

    assert entry == KeyEntry(LOAN, TENANT, CREATED_KEY)
    assert world.host.key_registry.permits(LOAN, TENANT, CREATED_KEY)
    loans, members, registry = _snapshot(world.host.database, physical)
    created = (TENANT, CREATED_KEY, SCOPE, "loan-new", "DRAFT", 1, "M-2", None)
    assert created in loans
    assert registry.count((LOAN.identity, TENANT, CREATED_KEY, "active")) == 1
    assert [row for row in loans if row != created] == list(before[0])
    assert members == before[1]
    kept = [row for row in registry if row[:3] != (LOAN.identity, TENANT, CREATED_KEY)]
    assert kept == list(before[2])
    assert _foreign_key_violations(world.host.database) == []


@pytest.mark.parametrize(("layout_name", "layout", "physical"), LAYOUTS)
def test_duplicate_create_refuses_even_under_another_scope(
    tmp_path: Path, layout_name: str, layout: LoanLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout_name, layout, physical)
    world.host.authority.grant_permission(
        CREATOR, TENANT, "write", LOAN.identity, "create", OTHER_SCOPE, actor="operator"
    )
    world = replace(
        world,
        grants=world.host.registry.authorize(
            world.ticket, child=CREATOR_CHILD, channel=CREATOR_CHANNEL
        ),
    )
    _create(world, admission=_admit(world))
    committed = _snapshot(world.host.database, physical)

    with pytest.raises(LoanCreationRefused) as same_scope:
        _create(world, admission=_admit(world, {"label": "again", "member": "M-1"}))
    _assert_refused(same_scope)
    with pytest.raises(LoanCreationRefused) as other_scope:
        _create(world, admission=_admit(world, scope=OTHER_SCOPE))
    _assert_refused(other_scope)

    assert _snapshot(world.host.database, physical) == committed


@pytest.mark.parametrize(("layout_name", "layout", "physical"), LAYOUTS)
def test_retired_tombstone_refuses_reissue_without_touching_the_row(
    tmp_path: Path, layout_name: str, layout: LoanLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout_name, layout, physical)
    entry = _create(world, admission=_admit(world))
    world.host.lifecycle_registry.retire(entry, 1)
    retired = _snapshot(world.host.database, physical)

    with pytest.raises(LoanCreationRefused) as excinfo:
        _create(world, admission=_admit(world))
    _assert_refused(excinfo)

    assert _snapshot(world.host.database, physical) == retired
    loans, _members, registry = retired
    assert (TENANT, CREATED_KEY, SCOPE, "loan-new", "DRAFT", 2, "M-2", None) in loans
    assert (LOAN.identity, TENANT, CREATED_KEY, "retired") in registry


@pytest.mark.parametrize(("layout_name", "layout", "physical"), LAYOUTS)
def test_purged_tombstone_refuses_reissue_without_a_new_row(
    tmp_path: Path, layout_name: str, layout: LoanLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout_name, layout, physical)
    entry = _create(world, admission=_admit(world))
    world.host.lifecycle_registry.retire(entry, 1)
    world.host.lifecycle_registry.purge(entry)
    purged = _snapshot(world.host.database, physical)

    with pytest.raises(LoanCreationRefused) as excinfo:
        _create(world, admission=_admit(world))
    _assert_refused(excinfo)

    assert _snapshot(world.host.database, physical) == purged
    loans, _members, registry = purged
    assert all(row[1] != CREATED_KEY for row in loans if row[0] == TENANT)
    assert (LOAN.identity, TENANT, CREATED_KEY, "purged") in registry


@pytest.mark.parametrize(("layout_name", "layout", "physical"), LAYOUTS)
def test_row_without_registry_refuses_without_implicit_repair(
    tmp_path: Path, layout_name: str, layout: LoanLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout_name, layout, physical)
    physical_row = world.physical
    with closing(sqlite3.connect(world.host.database)) as connection:
        connection.execute(
            f'INSERT INTO "{physical_row["loan_table"]}" '
            f'("{physical_row["key"]}", "{physical_row["tenant"]}", "{physical_row["scope"]}", '
            f'"{physical_row["label"]}", "{physical_row["status"]}", '
            f'"{physical_row["revision"]}", "{physical_row["owner"]}", '
            f'"{physical_row["title"]}") VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
            (CREATED_KEY, TENANT, SCOPE, "half", "DRAFT", 1, "M-1", None),
        )
        connection.commit()
    half_state = _snapshot(world.host.database, physical)

    with pytest.raises(LoanCreationRefused) as excinfo:
        _create(world, admission=_admit(world))
    _assert_refused(excinfo)

    assert _snapshot(world.host.database, physical) == half_state


@pytest.mark.parametrize(("layout_name", "layout", "physical"), LAYOUTS)
def test_registry_without_row_refuses_without_implicit_repair(
    tmp_path: Path, layout_name: str, layout: LoanLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout_name, layout, physical)
    world.host.lifecycle_registry.issue(KeyEntry(LOAN, TENANT, CREATED_KEY))
    half_state = _snapshot(world.host.database, physical)

    with pytest.raises(LoanCreationRefused) as excinfo:
        _create(world, admission=_admit(world))
    _assert_refused(excinfo)

    assert _snapshot(world.host.database, physical) == half_state


@pytest.mark.parametrize(("layout_name", "layout", "physical"), LAYOUTS)
def test_second_write_constraint_rolls_back_the_first_write(
    tmp_path: Path, layout_name: str, layout: LoanLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout_name, layout, physical)
    # The trigger aborts the registry insert (the second write) only when the
    # business row (the first write) is already present in the transaction, so
    # a refusal here proves the first write ran and was rolled back with it.
    with closing(sqlite3.connect(world.host.database)) as connection:
        connection.execute(
            "CREATE TRIGGER loan_create_sabotage BEFORE INSERT "
            "ON codology_host_key_registry "
            "BEGIN SELECT RAISE(ABORT, 'fixture sabotage') WHERE EXISTS "
            f'(SELECT 1 FROM "{physical["loan_table"]}" '
            f'WHERE "{physical["tenant"]}" = NEW.tenant '
            f'AND "{physical["key"]}" = NEW.canonical_key); END'
        )
        connection.commit()
    baseline = _snapshot(world.host.database, physical)

    with pytest.raises(LoanCreationRefused) as excinfo:
        _create(world, admission=_admit(world))
    _assert_refused(excinfo)

    assert _snapshot(world.host.database, physical) == baseline


@pytest.mark.parametrize(("layout_name", "layout", "physical"), LAYOUTS)
def test_wrong_file_registry_refuses_without_writes_to_either_file(
    tmp_path: Path, layout_name: str, layout: LoanLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout_name, layout, physical)
    other = wiring.build(tmp_path / "other", model.LIBRARY, layout=layout_name)
    before = _snapshot(world.host.database, physical)
    other_before = _snapshot(other.database, physical)

    with pytest.raises(LoanCreationRefused) as excinfo:
        _create(world, admission=_admit(world), registry=other.key_registry)
    _assert_refused(excinfo)

    assert _snapshot(world.host.database, physical) == before
    assert _snapshot(other.database, physical) == other_before


@pytest.mark.parametrize(
    ("layout_name", "layout", "physical", "wrong"),
    [
        pytest.param(
            "remapped",
            REMAPPED_LOAN_LAYOUT,
            REMAPPED_PHYSICAL,
            STANDARD_LOAN_LAYOUT,
            id="standard-layout",
        ),
        pytest.param(
            "primary",
            STANDARD_LOAN_LAYOUT,
            STANDARD_PHYSICAL,
            REMAPPED_LOAN_LAYOUT,
            id="remapped-layout",
        ),
    ],
)
def test_wrong_mapping_proof_refuses_without_writes(
    tmp_path: Path,
    layout_name: str,
    layout: LoanLayout,
    physical: dict[str, str],
    wrong: LoanLayout,
) -> None:
    world = _world(tmp_path, layout_name, layout, physical)
    before = _snapshot(world.host.database, physical)

    with pytest.raises(LoanCreationRefused) as excinfo:
        _create(world, admission=_admit(world), layout=wrong)
    _assert_refused(excinfo)

    assert _snapshot(world.host.database, physical) == before


@pytest.mark.parametrize(
    "case",
    [
        "missing-member",
        "member-at-other-tenant",
        "member-at-other-scope",
        "retired-member",
        "member-row-without-registry",
        "member-registry-without-row",
    ],
)
@pytest.mark.parametrize(("layout_name", "layout", "physical"), LAYOUTS)
def test_non_exact_or_inactive_member_refuses_without_writes(
    tmp_path: Path,
    layout_name: str,
    layout: LoanLayout,
    physical: dict[str, str],
    case: str,
) -> None:
    world = _world(tmp_path, layout_name, layout, physical)
    if case == "missing-member":
        member_key = "M-404"
    elif case == "member-at-other-tenant":
        _insert_member(world, "M-9", OTHER_TENANT, SCOPE, issue=True)
        member_key = "M-9"
    elif case == "member-at-other-scope":
        _insert_member(world, "M-8", TENANT, OTHER_SCOPE, issue=True)
        member_key = "M-8"
    elif case == "retired-member":
        world.host.lifecycle_registry.retire(KeyEntry(MEMBER, TENANT, "M-2"), 1)
        member_key = "M-2"
    elif case == "member-row-without-registry":
        _insert_member(world, "M-7", TENANT, SCOPE, issue=False)
        member_key = "M-7"
    else:
        world.host.lifecycle_registry.issue(KeyEntry(MEMBER, TENANT, "M-6"))
        member_key = "M-6"
    baseline = _snapshot(world.host.database, physical)

    with pytest.raises(LoanCreationRefused) as excinfo:
        _create(world, admission=_admit(world, {"label": "loan-new", "member": member_key}))
    _assert_refused(excinfo)

    assert _snapshot(world.host.database, physical) == baseline


def test_forged_admission_refuses_at_the_write_boundary(tmp_path: Path) -> None:
    world = _world(tmp_path, "primary", STANDARD_LOAN_LAYOUT, STANDARD_PHYSICAL)
    before = _snapshot(world.host.database, STANDARD_PHYSICAL)

    for candidate in (
        object(),
        None,
        {"label": "loan-new", "member": "M-1"},
        normalize_loan_creation({"label": "x", "member": "M-1"}),
    ):
        with pytest.raises(LoanCreationRefused) as excinfo:
            _create(world, admission=candidate)
        _assert_refused(excinfo)

    assert _snapshot(world.host.database, STANDARD_PHYSICAL) == before


@pytest.mark.parametrize("bad_key", ["", " L-9", "L-9 ", "L-*", "L\t9", 7, None])
def test_noncanonical_key_refuses_without_writes(tmp_path: Path, bad_key: object) -> None:
    world = _world(tmp_path, "primary", STANDARD_LOAN_LAYOUT, STANDARD_PHYSICAL)
    before = _snapshot(world.host.database, STANDARD_PHYSICAL)

    with pytest.raises(LoanCreationRefused) as excinfo:
        _create(world, admission=_admit(world), key=bad_key)
    _assert_refused(excinfo)

    assert _snapshot(world.host.database, STANDARD_PHYSICAL) == before


@pytest.mark.parametrize(("layout_name", "layout", "physical"), LAYOUTS)
def test_ungranted_scope_admission_refuses_before_any_write(
    tmp_path: Path, layout_name: str, layout: LoanLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout_name, layout, physical)
    before = _snapshot(world.host.database, physical)

    with pytest.raises(LoanCreationAdmissionRefused):
        _admit(world, scope=OTHER_SCOPE)

    assert _snapshot(world.host.database, physical) == before
