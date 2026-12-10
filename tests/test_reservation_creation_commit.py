"""Focused checks for host-owned atomic ``Reservation`` creation.

Drives the real governed-read host (normalize -> live admission -> sealed
link proof -> atomic row+key write) on both layouts. Positives store the
optional book foreign key (or ``NULL``) with the row, active key and initial
revision in one commit; every negative refuses at its own phase and leaves
the observer snapshot (business rows + key registry) unchanged.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

import pytest

from codology.adapters.sqlite.provider import SQLiteProvider
from codology.host.authority.keys import HostKeyRegistry
from codology.host.authority.login import LoginIdentity
from codology.host.authority.principal import PrincipalBoundary
from codology.read.typed_object import KeyEntry
from examples.governed_read import mapping, model, wiring
from examples.governed_read.model import BOOK, RESERVATION, SESSION
from examples.governed_read.reservation_creation import normalize_reservation_creation
from examples.governed_read.reservation_creation_admission import (
    ReservationCreationAdmissionRefused,
    admit_reservation_creation,
)
from examples.governed_read.reservation_creation_write import (
    ReservationCreationRefused,
    create_reservation,
)
from examples.governed_read.reservation_link_mapping import (
    REMAPPED_RESERVATION_LINK_LAYOUT,
    STANDARD_RESERVATION_LINK_LAYOUT,
    ReservationLinkLayout,
    prove_reservation_link_write_binding,
)
from examples.governed_read.reservation_mapping import (
    REMAPPED_RESERVATION_LAYOUT,
    STANDARD_RESERVATION_LAYOUT,
    ReservationLayout,
)

REFUSAL = "reservation creation was refused."
CREATOR = "guide-reservation-creator"
CREATOR_CHILD = "reservation-creator-child"
CREATOR_CHANNEL = "reservation-creator-channel"

STANDARD_PHYSICAL = {
    "member_table": "lib_members",
    "book_table": "lib_books",
    "reservation_table": "lib_reservations",
    "key": "id",
    "tenant": "tenant",
    "scope": "scope",
    "label": "label",
    "revision": "version",
    "rank": "rank",
    "owner": "member_id",
    "title": "book_id",
}
REMAPPED_PHYSICAL = {
    "member_table": "member_record_v2",
    "book_table": "book_record_v2",
    "reservation_table": "reservation_record_v2",
    "key": "id",
    "tenant": "tenant",
    "scope": "scope",
    "label": "label",
    "revision": "version",
    "rank": "rank",
    "owner": "owner_ref",
    "title": "title_ref",
}

COMBOS = [
    pytest.param(
        "primary",
        STANDARD_RESERVATION_LAYOUT,
        STANDARD_RESERVATION_LINK_LAYOUT,
        STANDARD_PHYSICAL,
        id="standard",
    ),
    pytest.param(
        "remapped",
        REMAPPED_RESERVATION_LAYOUT,
        REMAPPED_RESERVATION_LINK_LAYOUT,
        REMAPPED_PHYSICAL,
        id="remapped",
    ),
]


@dataclass(frozen=True, slots=True)
class _World:
    host: wiring.ExampleHost
    provider: SQLiteProvider
    registry: HostKeyRegistry
    layout_name: str
    layout: ReservationLayout
    link_layout: ReservationLinkLayout
    physical: dict[str, str]
    ticket: object
    grants: object

    def snapshot(self) -> tuple[tuple[tuple[object, ...], ...], ...]:
        uri = f"{self.host.database.resolve().as_uri()}?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as connection:
            connection.execute("PRAGMA query_only = ON")
            p = self.physical
            reservations = connection.execute(
                f'SELECT "{p["tenant"]}", "{p["key"]}", "{p["scope"]}", '
                f'"{p["label"]}", "{p["revision"]}", "{p["owner"]}", "{p["title"]}" '
                f'FROM "{p["reservation_table"]}" ORDER BY "{p["tenant"]}", "{p["key"]}"'
            ).fetchall()
            books = connection.execute(
                f'SELECT "{p["tenant"]}", "{p["key"]}", "{p["scope"]}", '
                f'"{p["label"]}", "{p["rank"]}", "{p["revision"]}" '
                f'FROM "{p["book_table"]}" ORDER BY "{p["tenant"]}", "{p["key"]}"'
            ).fetchall()
            members = connection.execute(
                f'SELECT "{p["tenant"]}", "{p["key"]}", "{p["scope"]}", '
                f'"{p["label"]}", "{p["revision"]}" '
                f'FROM "{p["member_table"]}" ORDER BY "{p["tenant"]}", "{p["key"]}"'
            ).fetchall()
            registry = connection.execute(
                "SELECT definition_identity, tenant, canonical_key, state "
                "FROM codology_host_key_registry "
                "ORDER BY definition_identity, tenant, canonical_key"
            ).fetchall()
            fk_check = connection.execute("PRAGMA foreign_key_check").fetchall()
        return (
            tuple(map(tuple, reservations)),
            tuple(map(tuple, books)),
            tuple(map(tuple, members)),
            tuple(map(tuple, registry)),
            tuple(map(tuple, fk_check)),
        )

    def reservation_row(self, key: str) -> tuple[object, ...] | None:
        for row in self.snapshot()[0]:
            if row[0] == "tenant-guide" and row[1] == key:
                return row
        return None

    def admit(self, values: object, *, scope: str = "scope-guide") -> object:
        return admit_reservation_creation(
            boundary=PrincipalBoundary(self.host.policy),
            ticket=self.ticket,  # type: ignore[arg-type]
            child=CREATOR_CHILD,
            channel=CREATOR_CHANNEL,
            grants=self.grants,  # type: ignore[arg-type]
            values=values,  # type: ignore[arg-type]
            tenant="tenant-guide",
            scope=scope,
        )

    def create(self, key: str, values: dict[str, object], *, proof: object = None) -> KeyEntry:
        if proof is None:
            proof = prove_reservation_link_write_binding(
                linked=model.LIBRARY.declarations,
                bindings=mapping.bindings_for(model.LIBRARY, self.layout_name),
                database=self.host.database,
                provider=self.provider,
                layout=self.link_layout,
            )
        admission = self.admit(normalize_reservation_creation(values))
        return create_reservation(
            admission=admission,
            key=key,
            provider=self.provider,
            registry=self.registry,
            layout=self.layout,
            proof=proof,
        )


def _world(
    tmp_path: Path,
    layout_name: str,
    layout: ReservationLayout,
    link_layout: ReservationLinkLayout,
    physical: dict[str, str],
) -> _World:
    host = wiring.build(tmp_path, model.LIBRARY, layout=layout_name)
    host.authority.create_account(
        CREATOR, "guide-reservation-creator@example.test", actor="operator", credential_hash="h"
    )
    host.authority.add_membership(CREATOR, "tenant-guide", actor="operator")
    host.authority.grant_permission(
        CREATOR,
        "tenant-guide",
        "write",
        RESERVATION.identity,
        "create",
        "scope-guide",
        actor="operator",
    )
    ticket = host.registry.open(
        LoginIdentity(CREATOR, 1),
        tenant="tenant-guide",
        child=CREATOR_CHILD,
        channel=CREATOR_CHANNEL,
    )
    grants = host.registry.authorize(ticket, child=CREATOR_CHILD, channel=CREATOR_CHANNEL)
    provider = SQLiteProvider(
        host.database, SESSION, mapping.bindings_for(model.LIBRARY, layout_name)
    )
    return _World(
        host,
        provider,
        HostKeyRegistry(provider, model.LIBRARY.definitions),
        layout_name,
        layout,
        link_layout,
        physical,
        ticket,
        grants,
    )


@pytest.mark.parametrize(("layout_name", "layout", "link_layout", "physical"), COMBOS)
def test_create_without_book_stores_null_title(
    tmp_path: Path,
    layout_name: str,
    layout: ReservationLayout,
    link_layout: ReservationLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, layout, link_layout, physical)
    entry = world.create("R-9", {"label": "nine", "member": "M-1"})
    assert entry.key == "R-9"
    assert world.reservation_row("R-9") == (
        "tenant-guide",
        "R-9",
        "scope-guide",
        "nine",
        1,
        "M-1",
        None,
    )
    assert world.snapshot()[0][-1][1] == "R-9"
    assert world.snapshot()[4] == ()


@pytest.mark.parametrize(("layout_name", "layout", "link_layout", "physical"), COMBOS)
def test_create_with_book_and_two_reservations_share_one_book(
    tmp_path: Path,
    layout_name: str,
    layout: ReservationLayout,
    link_layout: ReservationLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, layout, link_layout, physical)
    world.create("R-9", {"label": "nine", "member": "M-1", "book": "B-1"})
    world.create("R-10", {"label": "ten", "member": "M-2", "book": "B-1"})
    assert world.reservation_row("R-9") == (
        "tenant-guide",
        "R-9",
        "scope-guide",
        "nine",
        1,
        "M-1",
        "B-1",
    )
    assert world.reservation_row("R-10") == (
        "tenant-guide",
        "R-10",
        "scope-guide",
        "ten",
        1,
        "M-2",
        "B-1",
    )
    assert world.snapshot()[4] == ()


@pytest.mark.parametrize(("layout_name", "layout", "link_layout", "physical"), COMBOS)
@pytest.mark.parametrize(
    "values",
    [
        {"label": "x", "member": "M-1", "book": "B-MISSING"},  # dangling book
        {"label": "x", "member": "M-MISSING", "book": "B-1"},  # dangling member
        {"label": "x", "member": "M-MISSING"},  # dangling member, no book
    ],
)
def test_dangling_endpoint_refuses_without_partial_write(
    tmp_path: Path,
    layout_name: str,
    layout: ReservationLayout,
    link_layout: ReservationLinkLayout,
    physical: dict[str, str],
    values: dict[str, object],
) -> None:
    world = _world(tmp_path, layout_name, layout, link_layout, physical)
    before = world.snapshot()
    with pytest.raises(ReservationCreationRefused) as caught:
        world.create("R-BAD", values)
    assert str(caught.value) == REFUSAL
    assert world.snapshot() == before
    assert world.reservation_row("R-BAD") is None


@pytest.mark.parametrize(("layout_name", "layout", "link_layout", "physical"), COMBOS)
def test_book_in_other_scope_refuses_without_partial_write(
    tmp_path: Path,
    layout_name: str,
    layout: ReservationLayout,
    link_layout: ReservationLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, layout, link_layout, physical)
    p = physical
    with closing(sqlite3.connect(world.host.database)) as connection:
        connection.execute(
            f'INSERT INTO "{p["book_table"]}" '
            f'("{p["key"]}", "{p["tenant"]}", "{p["scope"]}", "{p["label"]}", '
            f'"{p["rank"]}", "{p["revision"]}") '
            "VALUES ('B-9', 'tenant-guide', 'scope-other', 'other-scope-book', 1, 1)"
        )
        connection.commit()
    world.registry.issue(KeyEntry(BOOK, "tenant-guide", "B-9"))
    before = world.snapshot()
    with pytest.raises(ReservationCreationRefused) as caught:
        world.create("R-BAD", {"label": "x", "member": "M-1", "book": "B-9"})
    assert str(caught.value) == REFUSAL
    assert world.snapshot() == before


@pytest.mark.parametrize(("layout_name", "layout", "link_layout", "physical"), COMBOS)
def test_book_in_other_tenant_refuses_without_partial_write(
    tmp_path: Path,
    layout_name: str,
    layout: ReservationLayout,
    link_layout: ReservationLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, layout, link_layout, physical)
    p = physical
    with closing(sqlite3.connect(world.host.database)) as connection:
        connection.execute(
            f'INSERT INTO "{p["book_table"]}" '
            f'("{p["key"]}", "{p["tenant"]}", "{p["scope"]}", "{p["label"]}", '
            f'"{p["rank"]}", "{p["revision"]}") '
            "VALUES ('B-8', 'tenant-other', 'scope-guide', 'other-tenant-book', 1, 1)"
        )
        connection.commit()
    world.registry.issue(KeyEntry(BOOK, "tenant-other", "B-8"))
    before = world.snapshot()
    with pytest.raises(ReservationCreationRefused) as caught:
        world.create("R-BAD", {"label": "x", "member": "M-1", "book": "B-8"})
    assert str(caught.value) == REFUSAL
    assert world.snapshot() == before


@pytest.mark.parametrize(("layout_name", "layout", "link_layout", "physical"), COMBOS)
def test_duplicate_key_refuses_without_overwrite(
    tmp_path: Path,
    layout_name: str,
    layout: ReservationLayout,
    link_layout: ReservationLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, layout, link_layout, physical)
    world.create("R-9", {"label": "nine", "member": "M-1", "book": "B-1"})
    before = world.snapshot()
    with pytest.raises(ReservationCreationRefused):
        world.create("R-9", {"label": "again", "member": "M-2"})
    assert world.snapshot() == before
    # Seeded key is likewise not reissuable.
    with pytest.raises(ReservationCreationRefused):
        world.create("R-1", {"label": "again", "member": "M-1"})
    assert world.snapshot() == before


@pytest.mark.parametrize(("layout_name", "layout", "link_layout", "physical"), COMBOS)
def test_retired_book_refuses_without_partial_write(
    tmp_path: Path,
    layout_name: str,
    layout: ReservationLayout,
    link_layout: ReservationLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, layout, link_layout, physical)
    world.registry.retire(KeyEntry(BOOK, "tenant-guide", "B-2"), 1)
    before = world.snapshot()
    with pytest.raises(ReservationCreationRefused):
        world.create("R-BAD", {"label": "x", "member": "M-1", "book": "B-2"})
    assert world.snapshot() == before


@pytest.mark.parametrize(("layout_name", "layout", "link_layout", "physical"), COMBOS)
def test_missing_create_grant_refuses_at_admission(
    tmp_path: Path,
    layout_name: str,
    layout: ReservationLayout,
    link_layout: ReservationLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, layout, link_layout, physical)
    # The governed reader ticket carries read authority only.
    reader_ticket = world.host.registry.open(
        LoginIdentity(wiring.SUBJECT, 1),
        tenant="tenant-guide",
        child=wiring.CHILD,
        channel=wiring.CHANNEL,
    )
    reader_grants = world.host.registry.authorize(
        reader_ticket, child=wiring.CHILD, channel=wiring.CHANNEL
    )
    before = world.snapshot()
    with pytest.raises(ReservationCreationAdmissionRefused):
        admit_reservation_creation(
            boundary=PrincipalBoundary(world.host.policy),
            ticket=reader_ticket,
            child=wiring.CHILD,
            channel=wiring.CHANNEL,
            grants=reader_grants,
            values=normalize_reservation_creation({"label": "x", "member": "M-1", "book": "B-1"}),
            tenant="tenant-guide",
            scope="scope-guide",
        )
    assert world.snapshot() == before


@pytest.mark.parametrize(("layout_name", "layout", "link_layout", "physical"), COMBOS)
def test_wrong_scope_and_declared_authority_refuse_at_admission(
    tmp_path: Path,
    layout_name: str,
    layout: ReservationLayout,
    link_layout: ReservationLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, layout, link_layout, physical)
    values = normalize_reservation_creation({"label": "x", "member": "M-1"})
    with pytest.raises(ReservationCreationAdmissionRefused):
        world.admit(values, scope="scope-other")
    with pytest.raises(ReservationCreationAdmissionRefused):
        admit_reservation_creation(
            boundary=PrincipalBoundary(world.host.policy),
            ticket=world.ticket,  # type: ignore[arg-type]
            child=CREATOR_CHILD,
            channel=CREATOR_CHANNEL,
            grants=world.grants,  # type: ignore[arg-type]
            values=values,
            tenant="tenant-guide",
            scope="scope-guide",
            declared={"subject": CREATOR},
        )


@pytest.mark.parametrize(("layout_name", "layout", "link_layout", "physical"), COMBOS)
def test_forged_admission_and_wrong_proof_refuse_at_write(
    tmp_path: Path,
    layout_name: str,
    layout: ReservationLayout,
    link_layout: ReservationLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, layout, link_layout, physical)
    before = world.snapshot()
    proof = prove_reservation_link_write_binding(
        linked=model.LIBRARY.declarations,
        bindings=mapping.bindings_for(model.LIBRARY, layout_name),
        database=world.host.database,
        provider=world.provider,
        layout=link_layout,
    )
    with pytest.raises(ReservationCreationRefused):
        create_reservation(
            admission=object(),
            key="R-BAD",
            provider=world.provider,
            registry=world.registry,
            layout=layout,
            proof=proof,
        )
    admission = world.admit(normalize_reservation_creation({"label": "x", "member": "M-1"}))
    with pytest.raises(ReservationCreationRefused):
        create_reservation(
            admission=admission,
            key="R-BAD",
            provider=world.provider,
            registry=world.registry,
            layout=layout,
            proof=object(),
        )
    assert world.snapshot() == before


@pytest.mark.parametrize(("layout_name", "layout", "link_layout", "physical"), COMBOS)
def test_cross_layout_proof_refuses_at_write(
    tmp_path: Path,
    layout_name: str,
    layout: ReservationLayout,
    link_layout: ReservationLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, layout, link_layout, physical)
    other_layout = (
        REMAPPED_RESERVATION_LAYOUT if layout_name == "primary" else STANDARD_RESERVATION_LAYOUT
    )
    before = world.snapshot()
    proof = prove_reservation_link_write_binding(
        linked=model.LIBRARY.declarations,
        bindings=mapping.bindings_for(model.LIBRARY, layout_name),
        database=world.host.database,
        provider=world.provider,
        layout=link_layout,
    )
    admission = world.admit(normalize_reservation_creation({"label": "x", "member": "M-1"}))
    with pytest.raises(ReservationCreationRefused):
        create_reservation(
            admission=admission,
            key="R-BAD",
            provider=world.provider,
            registry=world.registry,
            layout=other_layout,
            proof=proof,
        )
    assert world.snapshot() == before


@pytest.mark.parametrize(("layout_name", "layout", "link_layout", "physical"), COMBOS)
def test_second_write_abort_rolls_back_without_orphan(
    tmp_path: Path,
    layout_name: str,
    layout: ReservationLayout,
    link_layout: ReservationLinkLayout,
    physical: dict[str, str],
) -> None:
    world = _world(tmp_path, layout_name, layout, link_layout, physical)
    p = physical
    before = world.snapshot()
    with closing(sqlite3.connect(world.host.database)) as connection:
        connection.execute(
            "CREATE TRIGGER reservation_create_sabotage BEFORE INSERT "
            "ON codology_host_key_registry "
            "BEGIN SELECT RAISE(ABORT, 'fixture sabotage') WHERE EXISTS "
            f'(SELECT 1 FROM "{p["reservation_table"]}" '
            f'WHERE "{p["tenant"]}" = NEW.tenant '
            f'AND "{p["key"]}" = NEW.canonical_key); END'
        )
        connection.commit()
    try:
        with pytest.raises(ReservationCreationRefused):
            world.create("R-BAD", {"label": "x", "member": "M-1", "book": "B-1"})
    finally:
        with closing(sqlite3.connect(world.host.database)) as connection:
            connection.execute("DROP TRIGGER IF EXISTS reservation_create_sabotage")
            connection.commit()
    assert world.snapshot() == before
    assert world.reservation_row("R-BAD") is None
