"""A created ``Book`` handed to the existing typed lifecycle read and retire.

The target Book is created through the real host creation path (admission,
then the atomic row-and-key write) on the standard and field-remapped
physical layouts — never seeded or reissued in its place. Active neighbor
Books are fixture rows issued through the same registry, and every expected
page, count, cursor continuation and ref outcome is computed by an
independent read-only observer from the committed rows and registry under
the manifest locked in this file.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, cast

import pytest

from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.sqlite.typed_provider import (
    ObjectMaterializer,
    ObjectReadGate,
    inspect_unique_key,
)
from codology.adapters.value_codec import ValueCodec
from codology.host.authority.keys import HostKeyRegistry, HostKeyRegistryError
from codology.host.authority.login import LoginIdentity
from codology.host.authority.principal import PrincipalBoundary
from codology.host.authority.session import HostSession, SessionGrantSet
from codology.model.value_types import LogicalType
from codology.read.query import (
    OrderBy,
    Principal,
    QueryRow,
    ReadGrant,
    SecureQueryProvider,
    VersionedRef,
)
from codology.read.schema import (
    FieldGrant,
    FieldSpec,
    LogicalSchema,
    ProjectionRefused,
    ReadRequest,
    project_row,
)
from codology.read.typed_object import KeyEntry, ObjectMaterializationError, TypedPage
from conformance.fieldmap import FieldMap, FieldMappedProvider
from examples.governed_read import model, wiring
from examples.governed_read.book_creation import normalize_book_creation
from examples.governed_read.book_creation_admission import admit_book_creation
from examples.governed_read.book_creation_write import create_book
from examples.governed_read.book_mapping import (
    FIELD_REMAPPED_BOOK_LAYOUT,
    STANDARD_BOOK_LAYOUT,
    BookLayout,
    book_binding,
    build_book_database,
)
from examples.governed_read.mapping import SCOPE, TENANT
from examples.governed_read.model import BOOK, SESSION, Book

CREATOR = "guide-creator"
CREATOR_CHILD = "guide-creator-child"
CREATOR_CHANNEL = "guide-creator-channel"
OTHER_SCOPE = "scope-other"
OTHER_TENANT = "tenant-other"
READER = "guide-reader"
READ_PERMISSION = f"{BOOK.identity}.read"

# The locked manifest: the created Book goes in between two active
# neighbors under label order, so a page break falls before it.
CREATED_KEY = "B-9"
CREATED_LABEL = "manual"
NEIGHBORS = (("B-1", "a-neighbor", 5), ("B-3", "z-neighbor", 6))
CANARIES = (
    ("B-outside", TENANT, OTHER_SCOPE, "outside", 3, 5),
    ("B-other-tenant", OTHER_TENANT, SCOPE, "canary", 9, 1),
)

# Physical maps written for the observer; deliberately not imported from
# the fixture layout records the creation writer consumes.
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

_BOOK_SCHEMA = LogicalSchema(
    BOOK,
    Book,
    {
        "label": FieldSpec(lambda value: type(value) is str),
        "rank": FieldSpec(lambda value: type(value) is int),
    },
)


class _ResolvingProvider(Protocol):
    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None: ...


@dataclass(frozen=True, slots=True)
class _Oracle:
    """Committed rows and registry states seen through a read-only connection."""

    rows: tuple[tuple[object, ...], ...]
    states: dict[tuple[str, str, str], str]

    def active_books(self) -> tuple[tuple[str, str, int, int], ...]:
        """Permitted active Books by (label, key), computed from raw state."""
        chosen: list[tuple[str, str, int, int]] = []
        for tenant, key, scope, label, rank, revision in self.rows:
            if (tenant, scope) != (TENANT, SCOPE):
                continue
            if self.states.get((BOOK.identity, cast(str, tenant), cast(str, key))) != "active":
                continue
            chosen.append((cast(str, key), cast(str, label), cast(int, rank), cast(int, revision)))
        return tuple(sorted(chosen, key=lambda item: (item[1], item[0])))

    def created_row(self) -> tuple[object, ...] | None:
        for row in self.rows:
            if row[1] == CREATED_KEY and row[0] == TENANT:
                return row
        return None

    def digest(self) -> str:
        payload = json.dumps(
            [self.rows, sorted((list(key), state) for key, state in self.states.items())],
            separators=(",", ":"),
        ).encode()
        return hashlib.sha256(payload).hexdigest()


def _observe(database: Path, physical: dict[str, str]) -> _Oracle:
    uri = f"{database.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        connection.execute("PRAGMA query_only = ON")
        rows = tuple(
            connection.execute(
                f'SELECT "{physical["tenant"]}", "{physical["key"]}", "{physical["scope"]}", '
                f'"{physical["label"]}", "{physical["rank"]}", "{physical["revision"]}" '
                f'FROM "{physical["table"]}"'
            ).fetchall()
        )
        states = tuple(
            connection.execute(
                "SELECT definition_identity, tenant, canonical_key, state "
                "FROM codology_host_key_registry"
            ).fetchall()
        )
    return _Oracle(
        rows,
        {(str(a), str(b), str(c)): str(state) for a, b, c, state in states},
    )


@dataclass(frozen=True, slots=True)
class _World:
    host: wiring.ExampleHost
    ticket: HostSession
    grants: SessionGrantSet
    database: Path
    layout: BookLayout
    physical: dict[str, str]
    registry: HostKeyRegistry
    read_provider: SecureQueryProvider
    reader: Principal
    grant: ReadGrant
    materializer: ObjectMaterializer
    gate: ObjectReadGate
    restricted_gate: ObjectReadGate

    def read(
        self,
        *,
        selected: tuple[str, ...] = ("label", "rank"),
        limit: int = 10,
        cursor: str | None = None,
        gate: ObjectReadGate | None = None,
    ) -> TypedPage[object]:
        return (self.gate if gate is None else gate).objects(
            provider=self.read_provider,
            principal=self.reader,
            grant=self.grant,
            schema=_BOOK_SCHEMA,
            request=ReadRequest(selected),
            order=OrderBy("label"),
            cursor=cursor,
            limit=limit,
            count_requested=True,
        )


def _read_provider(
    layout: BookLayout, physical: dict[str, str], database: Path
) -> SecureQueryProvider:
    if physical is STANDARD_PHYSICAL:
        return SQLiteProvider(database, SESSION, (book_binding(layout),))
    return FieldMappedProvider(
        database=database,
        session=SESSION,
        maps=(
            FieldMap(
                identity=BOOK.identity,
                definition_version=BOOK.version,
                table=physical["table"],
                fields={
                    "id": physical["key"],
                    "version": physical["revision"],
                    "tenant": physical["tenant"],
                    "scope": physical["scope"],
                    "label": physical["label"],
                    "rank": physical["rank"],
                },
                value_types={
                    "id": str,
                    "version": int,
                    "tenant": str,
                    "scope": str,
                    "label": str,
                    "rank": int,
                },
            ),
        ),
    )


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

    database = build_book_database(tmp_path / "books.sqlite3", layout)
    creation_provider = SQLiteProvider(database, SESSION, (book_binding(layout),))
    registry = HostKeyRegistry(creation_provider, (BOOK,))
    _seed_neighbors(database, physical, registry)

    proof = inspect_unique_key(
        database,
        BOOK,
        table=physical["table"],
        tenant_column=physical["tenant"],
        key_column=physical["key"],
    )
    codec = ValueCodec.bind(
        _BOOK_SCHEMA,
        types={"label": LogicalType.TEXT, "rank": LogicalType.INTEGER},
        columns={"label": physical["label"], "rank": physical["rank"]},
        table=physical["table"],
        passthrough=("id", "version", "tenant", "scope"),
    )
    full_authority = FieldGrant(BOOK, frozenset({"label", "rank"}))
    materializer = ObjectMaterializer((codec,), registry, authority=full_authority, proofs=(proof,))
    restricted = ObjectMaterializer(
        (codec,),
        registry,
        authority=FieldGrant(BOOK, frozenset({"label"})),
        proofs=(proof,),
    )
    reader = Principal(READER, TENANT, frozenset({READ_PERMISSION}))
    grant = ReadGrant(READER, BOOK, TENANT, (SCOPE,), READ_PERMISSION)
    return _World(
        host=host,
        ticket=ticket,
        grants=grants,
        database=database,
        layout=layout,
        physical=physical,
        registry=registry,
        read_provider=_read_provider(layout, physical, database),
        reader=reader,
        grant=grant,
        materializer=materializer,
        gate=ObjectReadGate(materializer),
        restricted_gate=ObjectReadGate(restricted),
    )


def _seed_neighbors(database: Path, physical: dict[str, str], registry: HostKeyRegistry) -> None:
    """Active neighbor Books plus out-of-permission canaries, all at revision 1."""
    rows = [(key, TENANT, SCOPE, label, rank, 1) for key, label, rank in NEIGHBORS]
    rows.extend(CANARIES)
    with closing(sqlite3.connect(database)) as connection:
        connection.executemany(
            f'INSERT INTO "{physical["table"]}" '
            f'("{physical["key"]}", "{physical["tenant"]}", "{physical["scope"]}", '
            f'"{physical["label"]}", "{physical["rank"]}", "{physical["revision"]}") '
            "VALUES (?, ?, ?, ?, ?, ?)",
            rows,
        )
        connection.commit()
    for key, _, _ in NEIGHBORS:
        registry.issue(KeyEntry(BOOK, TENANT, key))


def _create(world: _World) -> KeyEntry:
    """Create the manifest Book through admission and the atomic writer."""
    admission = admit_book_creation(
        boundary=PrincipalBoundary(world.host.policy),
        ticket=world.ticket,
        child=CREATOR_CHILD,
        channel=CREATOR_CHANNEL,
        grants=world.grants,
        values=normalize_book_creation({"label": CREATED_LABEL}),
        tenant=TENANT,
        scope=SCOPE,
    )
    provider = SQLiteProvider(world.database, SESSION, (book_binding(world.layout),))
    return create_book(
        admission=admission,
        key=CREATED_KEY,
        provider=provider,
        registry=world.registry,
        layout=world.layout,
    )


def _observed(page: TypedPage[object]) -> dict[str, object]:
    return {
        "keys": tuple(item.key for item in page.objects),
        "revisions": tuple(item.revision for item in page.objects),
        "values": tuple(dict(item.values) for item in page.objects),
        "count": page.count,
        "cursor": page.next_cursor is not None,
    }


def _resolve(world: _World, ref: VersionedRef[object]) -> dict[str, object]:
    provider = cast(_ResolvingProvider, world.read_provider)
    row = provider.resolve(ref, world.grant)
    if row is None:
        return {"resolved": False, "reason": "no_row"}
    projection = project_row(
        _BOOK_SCHEMA,
        row,
        ReadRequest(("label", "rank")),
        FieldGrant(BOOK, frozenset({"label", "rank"})),
    )
    try:
        resolved = world.materializer.from_projection(projection, ref, tenant=TENANT)
    except ObjectMaterializationError:
        return {"resolved": False, "reason": "lifecycle_refused"}
    return {
        "resolved": True,
        "key": resolved.key,
        "revision": resolved.revision,
        "values": dict(resolved.values),
    }


def _expected_values(
    books: tuple[tuple[str, str, int, int], ...], *, rank: bool = True
) -> tuple[dict[str, object], ...]:
    if rank:
        return tuple({"label": label, "rank": value} for _, label, value, _ in books)
    return tuple({"label": label} for _, label, _, _ in books)


@pytest.mark.parametrize(("layout", "physical"), LAYOUTS)
def test_created_book_reads_retires_and_refuses_as_active_set_shrinks(
    tmp_path: Path, layout: BookLayout, physical: dict[str, str]
) -> None:
    world = _world(tmp_path, layout, physical)
    baseline = _observe(world.database, physical)
    assert baseline.active_books() == tuple((key, label, rank, 1) for key, label, rank in NEIGHBORS)

    # The target arrives only through creation: default rank stored at
    # revision 1, with exactly one active registry record.
    entry = _create(world)
    assert entry == KeyEntry(BOOK, TENANT, CREATED_KEY)
    assert world.registry.permits(BOOK, TENANT, CREATED_KEY)
    created = _observe(world.database, physical)
    assert created.created_row() == (TENANT, CREATED_KEY, SCOPE, CREATED_LABEL, 0, 1)
    assert created.states[(BOOK.identity, TENANT, CREATED_KEY)] == "active"

    # The authorized consumer reads the created Book typed, with the
    # neighbors, under the oracle's label order and count.
    oracle = _observe(world.database, physical)
    expected_active = oracle.active_books()
    assert [book[0] for book in expected_active] == ["B-1", CREATED_KEY, "B-3"]
    page = world.read(limit=10)
    assert _observed(page) == {
        "keys": tuple(book[0] for book in expected_active),
        "revisions": tuple(book[3] for book in expected_active),
        "values": _expected_values(expected_active),
        "count": 3,
        "cursor": False,
    }
    issued = {item.key: item.ref for item in page.objects}

    # A projection that does not select rank never carries it.
    unprojected = world.read(selected=("label",), limit=10)
    assert _observed(unprojected)["values"] == _expected_values(expected_active, rank=False)
    assert all("rank" not in item.values for item in unprojected.objects)

    # Missing rank permission fails the whole read closed: no page, no
    # synthesized default, and no state movement.
    before_refusal = _observe(world.database, physical).digest()
    with pytest.raises(ProjectionRefused) as refusal:
        world.read(limit=10, gate=world.restricted_gate)
    assert str(refusal.value) == "the read request was refused by current field authority."
    assert CREATED_LABEL not in str(refusal.value)
    assert _observe(world.database, physical).digest() == before_refusal

    # First page returns before retirement; its cursor is real.
    first = world.read(limit=1)
    assert _observed(first) == {
        "keys": ("B-1",),
        "revisions": (1,),
        "values": _expected_values((expected_active[0],)),
        "count": 3,
        "cursor": True,
    }
    assert isinstance(first.next_cursor, str) and first.next_cursor

    # A stale expected revision retires nothing.
    before_stale = _observe(world.database, physical).digest()
    with pytest.raises(HostKeyRegistryError):
        world.registry.retire(entry, expected_revision=2)
    assert _observe(world.database, physical).digest() == before_stale
    assert world.registry.permits(BOOK, TENANT, CREATED_KEY)

    # The host retires at the current revision between requests. The
    # physical row — stored default included — stays, at revision +1,
    # and only the registry state turns retired.
    world.registry.retire(entry, expected_revision=1)
    retired = _observe(world.database, physical)
    assert retired.created_row() == (TENANT, CREATED_KEY, SCOPE, CREATED_LABEL, 0, 2)
    assert retired.states[(BOOK.identity, TENANT, CREATED_KEY)] == "retired"
    assert not world.registry.permits(BOOK, TENANT, CREATED_KEY)
    assert world.registry.is_retired(BOOK, TENANT, CREATED_KEY)
    for key, tenant, scope, label, rank, revision in CANARIES:
        assert (tenant, key, scope, label, rank, revision) in retired.rows

    expected_active = retired.active_books()
    assert [book[0] for book in expected_active] == ["B-1", "B-3"]

    # The pre-retirement cursor continues over the shrunken active set:
    # the retired Book is skipped, never replayed.
    continuation = world.read(limit=10, cursor=first.next_cursor)
    assert _observed(continuation) == {
        "keys": ("B-3",),
        "revisions": (1,),
        "values": _expected_values((expected_active[1],)),
        "count": 2,
        "cursor": False,
    }

    # A fresh read no longer lists the Book in page or count.
    fresh = world.read(limit=10)
    assert _observed(fresh) == {
        "keys": tuple(book[0] for book in expected_active),
        "revisions": tuple(book[3] for book in expected_active),
        "values": _expected_values(expected_active),
        "count": 2,
        "cursor": False,
    }
    assert CREATED_KEY not in cast(tuple[str, ...], _observed(fresh)["keys"])

    # The ref issued while active no longer resolves as active, while
    # the active neighbors' refs still resolve exactly.
    assert _resolve(world, issued[CREATED_KEY]) == {
        "resolved": False,
        "reason": "lifecycle_refused",
    }
    for key, label, rank in NEIGHBORS:
        assert _resolve(world, issued[key]) == {
            "resolved": True,
            "key": key,
            "revision": 1,
            "values": {"label": label, "rank": rank},
        }


__all__: tuple[str, ...] = ()
