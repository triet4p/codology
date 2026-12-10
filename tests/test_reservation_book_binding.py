"""Focused checks for the write-side ``Reservation.book`` link storage binding.

Every physical expectation below is written by hand for the observer: the
proof must bind the single declared edge ``Reservation -> Book``
(``one``/``optional``/``navigable``, FK on the ``Reservation`` row, nullable
and non-unique) on both governed layouts and on a fully hand-remapped
spelling, and refuse each corrupt variant at the proof phase and each
post-issuance drift at the use phase.
"""

from __future__ import annotations

import dataclasses
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

import pytest

from codology.adapters.sqlite.provider import SQLiteProvider
from codology.read.mapping import ResourceBinding
from codology.read.query import LinkBinding
from examples.governed_read import mapping, model, wiring
from examples.governed_read.model import BOOK, MEMBER, RESERVATION, SESSION
from examples.governed_read.reservation_link_mapping import (
    REMAPPED_RESERVATION_LINK_LAYOUT,
    STANDARD_RESERVATION_LINK_LAYOUT,
    ReservationLinkBindingRefused,
    ReservationLinkLayout,
    ReservationLinkWriteProof,
    prove_reservation_link_write_binding,
)
from examples.governed_read.reservation_mapping import ReservationLayout

REFUSAL = "reservation link binding was refused."

# Physical maps written for the observer; deliberately not imported from the
# layout records the proof consumes.
STANDARD_PHYSICAL = {
    "member_table": "lib_members",
    "loan_table": "lib_loans",
    "book_table": "lib_books",
    "reservation_table": "lib_reservations",
    "key": "id",
    "tenant": "tenant",
    "scope": "scope",
    "label": "label",
    "status": "status",
    "revision": "version",
    "rank": "rank",
    "owner": "member_id",
    "title": "book_id",
}
REMAPPED_PHYSICAL = {
    "member_table": "member_record_v2",
    "loan_table": "loan_record_v2",
    "book_table": "book_record_v2",
    "reservation_table": "reservation_record_v2",
    "key": "id",
    "tenant": "tenant",
    "scope": "scope",
    "label": "label",
    "status": "status_value",
    "revision": "version",
    "rank": "rank",
    "owner": "owner_ref",
    "title": "title_ref",
}
# A fully field-remapped spelling: no standard column name survives.
CUSTOM_PHYSICAL = {
    "member_table": "member_store",
    "loan_table": "loan_store",
    "book_table": "book_store",
    "reservation_table": "reservation_store",
    "key": "record_key",
    "tenant": "tenant_ref",
    "scope": "scope_ref",
    "label": "label_text",
    "status": "state_value",
    "revision": "revision_no",
    "rank": "rank_value",
    "owner": "owner_ref",
    "title": "title_ref",
}

LAYOUTS = [
    pytest.param("primary", STANDARD_RESERVATION_LINK_LAYOUT, STANDARD_PHYSICAL, id="standard"),
    pytest.param("remapped", REMAPPED_RESERVATION_LINK_LAYOUT, REMAPPED_PHYSICAL, id="remapped"),
]


@dataclass(frozen=True, slots=True)
class _World:
    host: wiring.ExampleHost
    provider: SQLiteProvider
    layout_name: str
    layout: ReservationLinkLayout
    physical: dict[str, str]


def _world(
    tmp_path: Path, layout_name: str, layout: ReservationLinkLayout, physical: dict[str, str]
) -> _World:
    host = wiring.build(tmp_path, model.LIBRARY, layout=layout_name)
    provider = SQLiteProvider(
        host.database, SESSION, mapping.bindings_for(model.LIBRARY, layout_name)
    )
    return _World(host, provider, layout_name, layout, physical)


def _prove(world: _World, **overrides: object) -> ReservationLinkWriteProof:
    kwargs: dict[str, object] = {
        "linked": model.LIBRARY.declarations,
        "bindings": mapping.bindings_for(model.LIBRARY, world.layout_name),
        "database": world.host.database,
        "provider": world.provider,
        "layout": world.layout,
    }
    kwargs.update(overrides)
    return prove_reservation_link_write_binding(**kwargs)  # type: ignore[arg-type]


def _ro(database: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True)
    connection.execute("PRAGMA query_only = ON")
    return connection


def _observed_fk_groups(database: Path, physical: dict[str, str]) -> set[tuple[object, ...]]:
    with closing(_ro(database)) as connection:
        rows = connection.execute(
            f'PRAGMA foreign_key_list("{physical["reservation_table"]}")'
        ).fetchall()
    groups: dict[int, list[tuple[object, ...]]] = {}
    for row in rows:
        groups.setdefault(int(row[0]), []).append(
            (int(row[1]), str(row[2]), str(row[3]), str(row[4]), str(row[5]), str(row[6]))
        )
    observed: set[tuple[object, ...]] = set()
    for entries in groups.values():
        ordered = sorted(entries)
        observed.add(
            (
                ordered[0][1],
                tuple(item[2] for item in ordered),
                tuple(item[3] for item in ordered),
                ordered[0][4],
                ordered[0][5],
            )
        )
    return observed


def _observed_nullability(database: Path, physical: dict[str, str]) -> dict[str, bool]:
    with closing(_ro(database)) as connection:
        rows = connection.execute(
            f'PRAGMA table_info("{physical["reservation_table"]}")'
        ).fetchall()
    return {str(row[1]): bool(int(row[3])) for row in rows}


def _observed_fk_violations(database: Path) -> list[tuple[object, ...]]:
    with closing(_ro(database)) as connection:
        return [tuple(row) for row in connection.execute("PRAGMA foreign_key_check").fetchall()]


@pytest.mark.parametrize(("layout_name", "layout", "physical"), LAYOUTS)
def test_proof_binds_book_edge_exactly_on_each_layout(
    tmp_path: Path, layout_name: str, layout: ReservationLinkLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout_name, layout, physical)
    proof = _prove(world)

    book = proof.book_edge
    assert (book.source, book.name, book.target) == (RESERVATION, "book", BOOK)
    assert (book.cardinality, book.optionality, book.visibility) == (
        "one",
        "optional",
        "navigable",
    )
    assert (book.foreign_key_side, book.foreign_key, book.unique_target) == (
        "source",
        physical["title"],
        False,
    )
    assert proof.permits(world.provider)
    proof.require_permits(world.provider)

    # Independent observer: the physical schema really is the proven one.
    assert _observed_fk_groups(world.host.database, physical) == {
        (
            physical["member_table"],
            (physical["tenant"], physical["owner"]),
            (physical["tenant"], physical["key"]),
            "NO ACTION",
            "NO ACTION",
        ),
        (
            physical["book_table"],
            (physical["tenant"], physical["title"]),
            (physical["tenant"], physical["key"]),
            "NO ACTION",
            "NO ACTION",
        ),
    }
    nullability = _observed_nullability(world.host.database, physical)
    assert nullability[physical["owner"]] is True
    assert nullability[physical["title"]] is False
    assert _observed_fk_violations(world.host.database) == []
    # The seeded open reservation with a null title is legitimate stored state.
    with closing(_ro(world.host.database)) as connection:
        open_row = connection.execute(
            f'SELECT "{physical["title"]}" FROM "{physical["reservation_table"]}" '
            f'WHERE "{physical["key"]}" = ?',
            ("R-2",),
        ).fetchone()
    assert open_row == (None,)


@pytest.mark.parametrize(("layout_name", "layout", "physical"), LAYOUTS)
def test_cross_layout_binding_refuses(
    tmp_path: Path, layout_name: str, layout: ReservationLinkLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout_name, layout, physical)
    other_name = "remapped" if layout_name == "primary" else "primary"
    other_layout = (
        REMAPPED_RESERVATION_LINK_LAYOUT
        if layout_name == "primary"
        else STANDARD_RESERVATION_LINK_LAYOUT
    )
    other_bindings = mapping.bindings_for(model.LIBRARY, other_name)
    with pytest.raises(ReservationLinkBindingRefused) as caught:
        _prove(world, bindings=other_bindings)
    assert str(caught.value) == REFUSAL
    with pytest.raises(ReservationLinkBindingRefused) as caught:
        _prove(world, layout=other_layout)
    assert str(caught.value) == REFUSAL
    foreign_provider = SQLiteProvider(world.host.database, SESSION, other_bindings)
    with pytest.raises(ReservationLinkBindingRefused) as caught:
        _prove(world, provider=foreign_provider)
    assert str(caught.value) == REFUSAL


@pytest.mark.parametrize(("layout_name", "layout", "physical"), LAYOUTS)
def test_wrong_book_placement_refuses(
    tmp_path: Path, layout_name: str, layout: ReservationLinkLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout_name, layout, physical)
    bindings = list(mapping.bindings_for(model.LIBRARY, layout_name))

    def swapped(index: int, binding: ResourceBinding) -> list[ResourceBinding]:
        replaced = list(bindings)
        replaced[index] = binding
        return replaced

    reservation_index = next(
        i for i, b in enumerate(bindings) if b.identity == RESERVATION.identity
    )
    wrong_side = dataclasses.replace(
        bindings[reservation_index],
        links=tuple(
            dataclasses.replace(link, foreign_key_side="target") if link.name == "book" else link
            for link in bindings[reservation_index].links
        ),
    )
    wrong_fk = dataclasses.replace(
        bindings[reservation_index],
        links=tuple(
            dataclasses.replace(link, foreign_key="other_ref") if link.name == "book" else link
            for link in bindings[reservation_index].links
        ),
    )
    unique_target = dataclasses.replace(
        bindings[reservation_index],
        links=tuple(
            dataclasses.replace(link, unique_target=True) if link.name == "book" else link
            for link in bindings[reservation_index].links
        ),
    )
    missing_link = dataclasses.replace(bindings[reservation_index], links=())
    for mutated in (
        swapped(reservation_index, wrong_side),
        swapped(reservation_index, wrong_fk),
        swapped(reservation_index, unique_target),
        swapped(reservation_index, missing_link),
    ):
        provider = SQLiteProvider(world.host.database, SESSION, tuple(mutated))
        with pytest.raises(ReservationLinkBindingRefused) as caught:
            _prove(world, bindings=tuple(mutated), provider=provider)
        assert str(caught.value) == REFUSAL


@pytest.mark.parametrize(("layout_name", "layout", "physical"), LAYOUTS)
def test_other_file_provider_refuses_at_issue_and_use(
    tmp_path: Path, layout_name: str, layout: ReservationLinkLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout_name, layout, physical)
    proof = _prove(world)
    copy_path = tmp_path / "copy.sqlite3"
    copy_path.write_bytes(world.host.database.read_bytes())
    copy_provider = SQLiteProvider(
        copy_path, SESSION, mapping.bindings_for(model.LIBRARY, layout_name)
    )
    with pytest.raises(ReservationLinkBindingRefused) as caught:
        _prove(world, provider=copy_provider)
    assert str(caught.value) == REFUSAL
    assert not proof.permits(copy_provider)
    with pytest.raises(ReservationLinkBindingRefused):
        proof.require_permits(copy_provider)


@pytest.mark.parametrize(("layout_name", "layout", "physical"), LAYOUTS)
def test_forged_proof_and_bad_layout_refuse(
    tmp_path: Path, layout_name: str, layout: ReservationLinkLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout_name, layout, physical)
    proof = _prove(world)
    with pytest.raises(ReservationLinkBindingRefused):
        dataclasses.replace(proof, _seal=object())
    with pytest.raises(ReservationLinkBindingRefused) as caught:
        _prove(world, layout=layout.reservation)
    assert str(caught.value) == REFUSAL
    with pytest.raises(ReservationLinkBindingRefused):
        _prove(world, database=tmp_path / "absent.sqlite3")
    with pytest.raises(ReservationLinkBindingRefused):
        _prove(world, provider=object())


def test_layout_construction_requires_plain_distinct_identifiers() -> None:
    with pytest.raises(ValueError, match="plain book table"):
        dataclasses.replace(STANDARD_RESERVATION_LINK_LAYOUT, book_table="books; DROP TABLE x")
    with pytest.raises(ValueError, match="distinct endpoint tables"):
        dataclasses.replace(
            STANDARD_RESERVATION_LINK_LAYOUT,
            book_table=STANDARD_RESERVATION_LINK_LAYOUT.reservation.table,
        )
    ambiguous = dataclasses.replace(
        STANDARD_RESERVATION_LINK_LAYOUT.reservation,
        title_column=STANDARD_RESERVATION_LINK_LAYOUT.reservation.owner_column,
    )
    with pytest.raises(ValueError, match="distinct Reservation columns"):
        ReservationLinkLayout(
            reservation=ambiguous,
            book_table="lib_books",
            book_key_column="id",
            book_tenant_column="tenant",
            book_scope_column="scope",
            book_revision_column="version",
            book_label_column="label",
            book_rank_column="rank",
        )


def _hand_bindings(physical: dict[str, str]) -> tuple[ResourceBinding, ...]:
    """Bindings written by hand against one hand-spelled physical map."""
    key, tenant, scope = physical["key"], physical["tenant"], physical["scope"]
    revision, label = physical["revision"], physical["label"]
    owner, title = physical["owner"], physical["title"]
    return (
        ResourceBinding(
            MEMBER.identity,
            MEMBER.version,
            physical["member_table"],
            (label,),
            key_column=key,
            version_column=revision,
            tenant_column=tenant,
            scope_column=scope,
            links=(
                LinkBinding("loans", model.LOAN, "navigable", owner, False, "target"),
                LinkBinding("reservations", RESERVATION, "navigable", owner, False, "target"),
            ),
        ),
        ResourceBinding(
            model.LOAN.identity,
            model.LOAN.version,
            physical["loan_table"],
            (label, physical["status"], title, owner),
            key_column=key,
            version_column=revision,
            tenant_column=tenant,
            scope_column=scope,
            links=(LinkBinding("book", BOOK, "navigable", title, False, "source"),),
        ),
        ResourceBinding(
            RESERVATION.identity,
            RESERVATION.version,
            physical["reservation_table"],
            (label, title, owner),
            key_column=key,
            version_column=revision,
            tenant_column=tenant,
            scope_column=scope,
            links=(LinkBinding("book", BOOK, "navigable", title, False, "source"),),
        ),
        ResourceBinding(
            BOOK.identity,
            BOOK.version,
            physical["book_table"],
            (label, physical["rank"]),
            key_column=key,
            version_column=revision,
            tenant_column=tenant,
            scope_column=scope,
        ),
    )


def _hand_layout(physical: dict[str, str]) -> ReservationLinkLayout:
    return ReservationLinkLayout(
        reservation=ReservationLayout(
            table=physical["reservation_table"],
            key_column=physical["key"],
            tenant_column=physical["tenant"],
            scope_column=physical["scope"],
            revision_column=physical["revision"],
            label_column=physical["label"],
            owner_column=physical["owner"],
            title_column=physical["title"],
            member_table=physical["member_table"],
            member_key_column=physical["key"],
            member_tenant_column=physical["tenant"],
            member_scope_column=physical["scope"],
            member_revision_column=physical["revision"],
            book_table=physical["book_table"],
            book_key_column=physical["key"],
            book_tenant_column=physical["tenant"],
            book_scope_column=physical["scope"],
            book_revision_column=physical["revision"],
        ),
        book_table=physical["book_table"],
        book_key_column=physical["key"],
        book_tenant_column=physical["tenant"],
        book_scope_column=physical["scope"],
        book_revision_column=physical["revision"],
        book_label_column=physical["label"],
        book_rank_column=physical["rank"],
    )


def _build_hand_database(path: Path, physical: dict[str, str], variant: str) -> Path:
    key, tenant, scope = physical["key"], physical["tenant"], physical["scope"]
    revision, label, rank = physical["revision"], physical["label"], physical["rank"]
    owner, title, status = physical["owner"], physical["title"], physical["status"]
    member_t, loan_t = physical["member_table"], physical["loan_table"]
    book_t, reservation_t = physical["book_table"], physical["reservation_table"]
    owner_type = "TEXT" if variant == "owner_nullable" else "TEXT NOT NULL"
    title_type = "TEXT NOT NULL" if variant == "title_not_null" else "TEXT"
    title_parent = member_t if variant == "wrong_parent" else book_t
    on_delete = " ON DELETE CASCADE" if variant == "cascade" else ""
    schema = f"""
    CREATE TABLE {member_t} (
        {key} TEXT NOT NULL, {tenant} TEXT NOT NULL, {scope} TEXT NOT NULL,
        {label} TEXT NOT NULL, {revision} INTEGER NOT NULL, PRIMARY KEY ({tenant}, {key}));
    CREATE TABLE {book_t} (
        {key} TEXT NOT NULL, {tenant} TEXT NOT NULL, {scope} TEXT NOT NULL,
        {label} TEXT NOT NULL, {rank} INTEGER NOT NULL, {revision} INTEGER NOT NULL,
        PRIMARY KEY ({tenant}, {key}));
    CREATE TABLE {loan_t} (
        {key} TEXT NOT NULL, {tenant} TEXT NOT NULL, {scope} TEXT NOT NULL,
        {label} TEXT NOT NULL, {status} TEXT NOT NULL, {revision} INTEGER NOT NULL,
        {owner} TEXT NOT NULL, {title} TEXT, PRIMARY KEY ({tenant}, {key}),
        FOREIGN KEY ({tenant}, {owner}) REFERENCES {member_t} ({tenant}, {key}),
        FOREIGN KEY ({tenant}, {title}) REFERENCES {book_t} ({tenant}, {key}));
    CREATE TABLE {reservation_t} (
        {key} TEXT NOT NULL, {tenant} TEXT NOT NULL, {scope} TEXT NOT NULL,
        {label} TEXT NOT NULL, {revision} INTEGER NOT NULL,
        {owner} {owner_type}, {title} {title_type}, PRIMARY KEY ({tenant}, {key}),
        FOREIGN KEY ({tenant}, {owner}) REFERENCES {member_t} ({tenant}, {key}),
        FOREIGN KEY ({tenant}, {title}) REFERENCES {title_parent} ({tenant}, {key}){on_delete});
    """
    if variant == "unique_title":
        schema += (
            f"CREATE UNIQUE INDEX reservation_title_uq ON {reservation_t} ({tenant}, {title});\n"
        )
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(schema)
        connection.execute(
            f"INSERT INTO {member_t} VALUES ('M-1', 'tenant-guide', 'scope-guide', 'm', 1)"
        )
        connection.execute(
            f"INSERT INTO {book_t} VALUES ('B-1', 'tenant-guide', 'scope-guide', 'b', 1, 1)"
        )
        connection.execute(
            f"INSERT INTO {loan_t} VALUES "
            f"('L-1', 'tenant-guide', 'scope-guide', 'l', 'LENT', 1, 'M-1', 'B-1')"
        )
        reservation_title = "M-1" if variant == "wrong_parent" else "B-1"
        if variant == "title_not_null":
            reservation_title = "B-1"
        connection.execute(
            f"INSERT INTO {reservation_t} VALUES "
            f"('R-1', 'tenant-guide', 'scope-guide', 'r', 1, 'M-1', '{reservation_title}')"
        )
        connection.commit()
        if variant == "dangling":
            connection.execute("PRAGMA foreign_keys = OFF")
            connection.execute(
                f"INSERT INTO {reservation_t} VALUES "
                f"('R-9', 'tenant-guide', 'scope-guide', 'bad', 1, 'M-1', 'B-MISSING')"
            )
            connection.execute("PRAGMA foreign_keys = ON")
        connection.commit()
    return path


HAND_LAYOUTS = [
    pytest.param(STANDARD_PHYSICAL, id="standard"),
    pytest.param(REMAPPED_PHYSICAL, id="remapped"),
    pytest.param(CUSTOM_PHYSICAL, id="custom-field-remapped"),
]

CORRUPT_VARIANTS = [
    "cascade",
    "owner_nullable",
    "title_not_null",
    "unique_title",
    "wrong_parent",
    "dangling",
]


@pytest.mark.parametrize("physical", HAND_LAYOUTS)
def test_hand_built_schema_proves_without_inferring_names(
    tmp_path: Path, physical: dict[str, str]
) -> None:
    database = _build_hand_database(tmp_path / "hand.sqlite3", physical, "valid")
    bindings = _hand_bindings(physical)
    provider = SQLiteProvider(database, SESSION, bindings)
    proof = prove_reservation_link_write_binding(
        linked=model.LIBRARY.declarations,
        bindings=bindings,
        database=database,
        provider=provider,
        layout=_hand_layout(physical),
    )
    assert proof.permits(provider)
    assert proof.book_edge.foreign_key == physical["title"]
    assert _observed_fk_violations(database) == []


@pytest.mark.parametrize("physical", HAND_LAYOUTS[:2])
@pytest.mark.parametrize("variant", CORRUPT_VARIANTS)
def test_corrupt_physical_schema_refuses_at_proof_phase(
    tmp_path: Path, physical: dict[str, str], variant: str
) -> None:
    database = _build_hand_database(tmp_path / "corrupt.sqlite3", physical, variant)
    if variant == "dangling":
        assert _observed_fk_violations(database) != []
    bindings = _hand_bindings(physical)
    provider = SQLiteProvider(database, SESSION, bindings)
    with pytest.raises(ReservationLinkBindingRefused) as caught:
        prove_reservation_link_write_binding(
            linked=model.LIBRARY.declarations,
            bindings=bindings,
            database=database,
            provider=provider,
            layout=_hand_layout(physical),
        )
    assert str(caught.value) == REFUSAL


@pytest.mark.parametrize(("layout_name", "layout", "physical"), LAYOUTS)
def test_schema_drift_after_issuance_refuses_at_use_phase(
    tmp_path: Path, layout_name: str, layout: ReservationLinkLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout_name, layout, physical)
    proof = _prove(world)
    assert proof.permits(world.provider)
    with closing(sqlite3.connect(world.host.database)) as connection:
        connection.execute(
            f'CREATE UNIQUE INDEX late_title_uq ON "{physical["reservation_table"]}" '
            f'("{physical["tenant"]}", "{physical["title"]}")'
        )
        connection.commit()
    assert not proof.permits(world.provider)
    with pytest.raises(ReservationLinkBindingRefused) as caught:
        proof.require_permits(world.provider)
    assert str(caught.value) == REFUSAL


@pytest.mark.parametrize(("layout_name", "layout", "physical"), LAYOUTS)
def test_dangling_reference_after_issuance_refuses_at_use_phase(
    tmp_path: Path, layout_name: str, layout: ReservationLinkLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout_name, layout, physical)
    proof = _prove(world)
    assert proof.permits(world.provider)
    columns = ", ".join(
        f'"{physical[name]}"'
        for name in ("key", "tenant", "scope", "label", "revision", "owner", "title")
    )
    with closing(sqlite3.connect(world.host.database)) as connection:
        connection.execute("PRAGMA foreign_keys = OFF")
        connection.execute(
            f'INSERT INTO "{physical["reservation_table"]}" ({columns}) '
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("R-9", "tenant-guide", "scope-guide", "bad", 1, "M-1", "B-MISSING"),
        )
        connection.commit()
    assert _observed_fk_violations(world.host.database) != []
    assert not proof.permits(world.provider)
