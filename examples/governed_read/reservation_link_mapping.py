"""Write-side storage binding proof for the Library ``Reservation.book`` link.

The governed-read preflight already proves the declared Library graph for
reading. Writing a ``Reservation`` book reference needs more, and this module
is that extra seam for the single ``book`` edge: it reuses the sealed read
mapping proof for the exact file and DDL, then additionally proves, for one
explicit layout, that

- the ``book`` edge is ``Reservation -> Book``, ``one``/``optional``, with
  the title foreign key stored on the ``Reservation`` row (source side),
  nullable so a reservation without a book is legitimate, and not unique so
  many reservations may name one book;
- the physical foreign keys are the composite ``(tenant, fk)`` pairs to the
  exact parent tables/keys, with no ``ON DELETE``/``ON UPDATE`` action
  beyond ``NO ACTION`` — retire never cascades or rewrites a stored
  reference;
- the provider handed to the proof actually permits the binding: its own
  resource mappings and storage bindings name this exact file, tables and
  tenant/key/revision columns for ``Member``, ``Reservation`` and ``Book``;
  and
- ``PRAGMA foreign_key_check`` finds no dangling reservation reference in
  the file.

Nothing is inferred from a column name: every physical spelling comes from
the layout record, and any drift in declarations, bindings, DDL, data or
provider refuses with one value-free refusal. The returned proof is sealed
and rechecks the provider permit, the DDL digest and the foreign-key state
on every use, so drift after issuance — a new unique constraint, a dangling
row, a provider bound to another file — refuses at the use phase instead of
silently writing through a stale binding. The proof grants no authority and
performs no write itself. It proves only the ``Reservation.book`` edge; the
inverse ``Member.reservations`` edge is a different declared relation and is
not claimed here.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import NoReturn, cast

from codology.adapters.sqlite.link_execution import (
    LinkMappingProof,
)
from codology.adapters.sqlite.storage import (
    StorageBinding,
    StorageIdentity,
    StorageIdentityError,
    StorageMapping,
)
from codology.model.linking import LinkedDeclarations
from codology.model.snapshot import DefinitionKey
from codology.read.link_graph import BoundLink
from codology.read.mapping import ResourceBinding
from codology.read.query import LinkBinding
from conformance.links import prove_link_mapping
from examples.governed_read.model import BOOK, MEMBER, RESERVATION
from examples.governed_read.reservation_mapping import ReservationLayout

_REFUSAL = "reservation link binding was refused."
_NO_ACTION = "NO ACTION"
_IDENTIFIER_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_0123456789")


class ReservationLinkBindingRefused(Exception):
    """A uniform, value-free refusal of one ``Reservation`` link storage binding."""


def _refuse() -> NoReturn:
    raise ReservationLinkBindingRefused(_REFUSAL)


def _identifier(value: object, label: str) -> str:
    if (
        type(value) is not str
        or not value
        or not (value[0].isalpha() or value[0] == "_")
        or any(character not in _IDENTIFIER_CHARS for character in value)
    ):
        raise ValueError(f"a Reservation link layout needs a plain {label}.")
    return value


@dataclass(frozen=True, slots=True)
class ReservationLinkLayout:
    """The physical placement of the ``Reservation.book`` link and endpoints.

    The reservation placement is the proven :class:`ReservationLayout`
    record; this record adds the exact ``Book`` label/rank columns the
    binding reads. Every identifier is explicit — the proof never derives a
    table or column spelling from a logical name.
    """

    reservation: ReservationLayout
    book_table: str
    book_key_column: str
    book_tenant_column: str
    book_scope_column: str
    book_revision_column: str
    book_label_column: str
    book_rank_column: str

    def __post_init__(self) -> None:
        if type(self.reservation) is not ReservationLayout:
            raise ValueError("a Reservation link layout needs an exact ReservationLayout.")
        for label, name in (
            ("book table", self.book_table),
            ("book key column", self.book_key_column),
            ("book tenant column", self.book_tenant_column),
            ("book scope column", self.book_scope_column),
            ("book revision column", self.book_revision_column),
            ("book label column", self.book_label_column),
            ("book rank column", self.book_rank_column),
        ):
            _identifier(name, label)
        book_columns = (
            self.book_key_column,
            self.book_tenant_column,
            self.book_scope_column,
            self.book_label_column,
            self.book_rank_column,
            self.book_revision_column,
        )
        if len(set(book_columns)) != len(book_columns):
            raise ValueError("a Reservation link layout needs distinct Book columns.")
        if len(set(self.reservation.columns)) != len(self.reservation.columns):
            raise ValueError("a Reservation link layout needs distinct Reservation columns.")
        if len(set(self.reservation.member_columns)) != len(self.reservation.member_columns):
            raise ValueError("a Reservation link layout needs distinct Member columns.")
        tables = (
            self.reservation.table,
            self.reservation.member_table,
            self.book_table,
        )
        if len(set(tables)) != len(tables):
            raise ValueError("a Reservation link layout needs distinct endpoint tables.")

    @property
    def owner_column(self) -> str:
        """The physical owner foreign-key column on the ``Reservation`` row."""
        return self.reservation.owner_column

    @property
    def title_column(self) -> str:
        """The physical title foreign-key column on the ``Reservation`` row."""
        return self.reservation.title_column

    @property
    def book_columns(self) -> tuple[str, ...]:
        """Every physical ``Book`` column the link binding reads or writes."""
        return (
            self.book_key_column,
            self.book_tenant_column,
            self.book_scope_column,
            self.book_label_column,
            self.book_rank_column,
            self.book_revision_column,
        )


def _standard_layout() -> ReservationLinkLayout:
    from examples.governed_read.reservation_mapping import STANDARD_RESERVATION_LAYOUT

    return ReservationLinkLayout(
        reservation=STANDARD_RESERVATION_LAYOUT,
        book_table="lib_books",
        book_key_column="id",
        book_tenant_column="tenant",
        book_scope_column="scope",
        book_revision_column="version",
        book_label_column="label",
        book_rank_column="rank",
    )


def _remapped_layout() -> ReservationLinkLayout:
    from examples.governed_read.reservation_mapping import REMAPPED_RESERVATION_LAYOUT

    return ReservationLinkLayout(
        reservation=REMAPPED_RESERVATION_LAYOUT,
        book_table="book_record_v2",
        book_key_column="id",
        book_tenant_column="tenant",
        book_scope_column="scope",
        book_revision_column="version",
        book_label_column="label",
        book_rank_column="rank",
    )


STANDARD_RESERVATION_LINK_LAYOUT = _standard_layout()
REMAPPED_RESERVATION_LINK_LAYOUT = _remapped_layout()


def expected_book_edge(layout: ReservationLinkLayout) -> BoundLink:
    """The exact declared ``Reservation.book`` edge this binding must prove."""
    return BoundLink(
        RESERVATION,
        "book",
        BOOK,
        "one",
        "optional",
        "navigable",
        layout.title_column,
        False,
        "source",
    )


# Only :func:`prove_reservation_link_write_binding` holds this token, so a
# write proof cannot be assembled from caller-declared mappings.
_PROOF_TOKEN = object()


@dataclass(frozen=True, slots=True)
class ReservationLinkWriteProof:
    """Sealed evidence that the ``Reservation.book`` link binds to one exact file.

    Carries no authority and performs no write; a later writer consumes it
    only after :meth:`permits` rechecks the live provider permit, the DDL
    digest of the underlying mapping proof, and the stored references.
    """

    layout: ReservationLinkLayout
    book_edge: BoundLink
    _mapping_proof: LinkMappingProof = field(repr=False, compare=False)
    _resources: tuple[ResourceBinding, ...] = field(repr=False, compare=False)
    _seal: object = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._seal is not _PROOF_TOKEN:
            raise ReservationLinkBindingRefused(_REFUSAL)
        if type(self.layout) is not ReservationLinkLayout:
            raise ReservationLinkBindingRefused(_REFUSAL)
        if not isinstance(cast(object, self._mapping_proof), LinkMappingProof):
            raise ReservationLinkBindingRefused(_REFUSAL)
        if self.book_edge != expected_book_edge(self.layout):
            raise ReservationLinkBindingRefused(_REFUSAL)

    def permits(self, provider: object) -> bool:
        """Whether this provider still permits the proven write binding.

        Rechecks, on every call: the provider's storage bindings name the
        proven file and endpoint columns, the provider's resource mappings
        still equal the proven bindings, the mapped DDL is unchanged since
        issuance, and no stored reservation reference dangles.
        """
        if not self._mapping_proof.binds(provider, self.book_edge):
            return False
        resources = getattr(provider, "resources", None)
        if not isinstance(resources, Mapping):
            return False
        resource_map = cast(Mapping[str, ResourceBinding], resources)
        for expected in self._resources:
            found = resource_map.get(expected.identity)
            if not isinstance(found, ResourceBinding) or found != expected:
                return False
        return not _reservation_fk_violations(Path(self._mapping_proof.storage.path), self.layout)

    def require_permits(self, provider: object) -> None:
        """Refuse uniformly unless :meth:`permits` holds for this provider."""
        if not self.permits(provider):
            _refuse()


def _quote(table: str) -> str:
    return '"' + table.replace('"', '""') + '"'


def _table_columns(connection: sqlite3.Connection, table: str) -> dict[str, bool]:
    return {
        str(row[1]): bool(int(cast(int, row[3])))
        for row in connection.execute(f"PRAGMA table_info({_quote(table)})").fetchall()
    }


def _unique_sets(connection: sqlite3.Connection, table: str) -> tuple[frozenset[str], ...]:
    found: list[frozenset[str]] = []
    for row in connection.execute(f"PRAGMA index_list({_quote(table)})").fetchall():
        if int(cast(int, row[2])) != 1:
            continue
        if len(row) > 4 and int(cast(int, row[4])) != 0:
            continue
        index = str(row[1])
        found.append(
            frozenset(
                str(entry[2])
                for entry in connection.execute(f"PRAGMA index_info({_quote(index)})").fetchall()
                if entry[2] is not None
            )
        )
    return tuple(found)


def _fk_groups(
    connection: sqlite3.Connection, table: str
) -> tuple[tuple[str, tuple[str, ...], tuple[str, ...], str, str], ...]:
    """Each FK as (parent, from-columns, to-columns, on-update, on-delete)."""
    grouped: dict[int, list[tuple[int, str, str, str, str, str]]] = {}
    for row in connection.execute(f"PRAGMA foreign_key_list({_quote(table)})").fetchall():
        key = int(cast(int, row[0]))
        grouped.setdefault(key, []).append(
            (
                int(cast(int, row[1])),
                str(row[2]),
                str(row[3]),
                str(row[4]),
                str(row[5]).upper(),
                str(row[6]).upper(),
            )
        )
    groups: list[tuple[str, tuple[str, ...], tuple[str, ...], str, str]] = []
    for entries in grouped.values():
        ordered = sorted(entries)
        groups.append(
            (
                ordered[0][1],
                tuple(item[2] for item in ordered),
                tuple(item[3] for item in ordered),
                ordered[0][4],
                ordered[0][5],
            )
        )
    return tuple(groups)


def _reservation_fk_violations(
    database: Path, layout: ReservationLinkLayout
) -> list[tuple[object, ...]]:
    uri = f"{database.resolve().as_uri()}?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True)) as connection:
            connection.execute("PRAGMA query_only = ON")
            return [
                tuple(row)
                for row in connection.execute(
                    f"PRAGMA foreign_key_check({_quote(layout.reservation.table)})"
                ).fetchall()
            ]
    except (sqlite3.Error, OSError):
        return [()]


def _check_physical_schema(connection: sqlite3.Connection, layout: ReservationLinkLayout) -> None:
    reservation = layout.reservation
    reservation_columns = _table_columns(connection, reservation.table)
    member_columns = _table_columns(connection, reservation.member_table)
    book_columns = _table_columns(connection, layout.book_table)
    if not reservation_columns or not member_columns or not book_columns:
        _refuse()
    if any(column not in reservation_columns for column in reservation.columns):
        _refuse()
    if any(column not in member_columns for column in reservation.member_columns):
        _refuse()
    if any(column not in book_columns for column in layout.book_columns):
        _refuse()
    # Optionality is physical: the owner reference is exactly one member per
    # reservation (NOT NULL), the title reference is an optional absence
    # (nullable). Tenant/scope/key/revision columns are never nullable.
    not_null = (
        (reservation_columns, reservation.tenant_column),
        (reservation_columns, reservation.scope_column),
        (reservation_columns, reservation.key_column),
        (reservation_columns, reservation.revision_column),
        (reservation_columns, reservation.label_column),
        (reservation_columns, reservation.owner_column),
        (member_columns, reservation.member_tenant_column),
        (member_columns, reservation.member_scope_column),
        (member_columns, reservation.member_key_column),
        (member_columns, reservation.member_revision_column),
        (book_columns, layout.book_tenant_column),
        (book_columns, layout.book_scope_column),
        (book_columns, layout.book_key_column),
        (book_columns, layout.book_revision_column),
        (book_columns, layout.book_label_column),
        (book_columns, layout.book_rank_column),
    )
    if any(not columns[name] for columns, name in not_null):
        _refuse()
    if reservation_columns[reservation.title_column]:
        _refuse()
    if frozenset((reservation.tenant_column, reservation.key_column)) not in _unique_sets(
        connection, reservation.table
    ):
        _refuse()
    if frozenset(
        (reservation.member_tenant_column, reservation.member_key_column)
    ) not in _unique_sets(connection, reservation.member_table):
        _refuse()
    if frozenset((layout.book_tenant_column, layout.book_key_column)) not in _unique_sets(
        connection, layout.book_table
    ):
        _refuse()
    uniques = _unique_sets(connection, reservation.table)
    if frozenset((reservation.tenant_column, reservation.title_column)) in uniques:
        _refuse()
    if frozenset((reservation.tenant_column, reservation.owner_column)) in uniques:
        _refuse()
    expected_fks = {
        (
            reservation.member_table,
            (reservation.tenant_column, reservation.owner_column),
            (reservation.member_tenant_column, reservation.member_key_column),
            _NO_ACTION,
            _NO_ACTION,
        ),
        (
            layout.book_table,
            (reservation.tenant_column, reservation.title_column),
            (layout.book_tenant_column, layout.book_key_column),
            _NO_ACTION,
            _NO_ACTION,
        ),
    }
    if set(_fk_groups(connection, reservation.table)) != expected_fks:
        _refuse()


def _binding_for(
    by_definition: Mapping[DefinitionKey, ResourceBinding], definition: DefinitionKey
) -> ResourceBinding:
    binding = by_definition.get(definition)
    if binding is None:
        _refuse()
    return binding


def _check_binding(
    binding: ResourceBinding,
    *,
    version: str,
    table: str,
    key_column: str,
    revision_column: str,
    tenant_column: str,
    scope_column: str,
    required_columns: frozenset[str],
) -> None:
    if (
        binding.version != version
        or binding.table != table
        or binding.key_column != key_column
        or binding.version_column != revision_column
        or binding.tenant_column != tenant_column
        or binding.scope_column != scope_column
        or not required_columns.issubset(binding.columns)
    ):
        _refuse()


def _check_provider_permit(
    provider: object,
    *,
    database: Path,
    identity: StorageIdentity,
    expected: tuple[tuple[DefinitionKey, ResourceBinding, StorageMapping], ...],
) -> None:
    provider_database = getattr(provider, "database", None)
    if not isinstance(provider_database, Path | str):
        _refuse()
    if Path(provider_database).resolve() != database:
        _refuse()
    resources = getattr(provider, "resources", None)
    storage_binding = getattr(provider, "storage_binding", None)
    if not isinstance(resources, Mapping) or not callable(storage_binding):
        _refuse()
    resource_map = cast(Mapping[str, ResourceBinding], resources)
    for definition, binding, mapping in expected:
        if resource_map.get(binding.identity) != binding:
            _refuse()
        try:
            found = cast(StorageBinding | None, storage_binding(definition))
        except Exception:
            _refuse()
        if found is None or found.identity != identity or found.mapping != mapping:
            _refuse()


def prove_reservation_link_write_binding(
    *,
    linked: LinkedDeclarations,
    bindings: Sequence[ResourceBinding],
    database: Path,
    provider: object,
    layout: ReservationLinkLayout,
) -> ReservationLinkWriteProof:
    """Prove the ``Reservation.book`` link for later writing, or refuse uniformly.

    Phases, each refusing before any later phase runs: the layout record
    itself (at construction), exact versioned bindings and link placement
    against the layout, the provider permit for this exact file, the sealed
    read mapping proof over the declared graph, the physical schema
    (nullability, unique tenant keys, exact composite FK sides and
    ``NO ACTION`` delete/update behaviour, no unique title), and finally
    ``foreign_key_check`` over the stored reservation references. No row is
    written and no authority is granted.
    """
    if type(layout) is not ReservationLinkLayout:
        _refuse()
    if not isinstance(cast(object, database), Path) or not database.is_file():
        _refuse()
    resolved = database.resolve()
    reservation = layout.reservation
    try:
        by_definition = {
            DefinitionKey(binding.identity, binding.version): binding for binding in bindings
        }
    except Exception:
        _refuse()
    if len(by_definition) != len(tuple(bindings)):
        _refuse()
    member_binding = _binding_for(by_definition, MEMBER)
    reservation_binding = _binding_for(by_definition, RESERVATION)
    book_binding = _binding_for(by_definition, BOOK)
    _check_binding(
        member_binding,
        version=MEMBER.version,
        table=reservation.member_table,
        key_column=reservation.member_key_column,
        revision_column=reservation.member_revision_column,
        tenant_column=reservation.member_tenant_column,
        scope_column=reservation.member_scope_column,
        required_columns=frozenset(),
    )
    _check_binding(
        reservation_binding,
        version=RESERVATION.version,
        table=reservation.table,
        key_column=reservation.key_column,
        revision_column=reservation.revision_column,
        tenant_column=reservation.tenant_column,
        scope_column=reservation.scope_column,
        required_columns=frozenset(
            (
                reservation.label_column,
                reservation.owner_column,
                reservation.title_column,
            )
        ),
    )
    _check_binding(
        book_binding,
        version=BOOK.version,
        table=layout.book_table,
        key_column=layout.book_key_column,
        revision_column=layout.book_revision_column,
        tenant_column=layout.book_tenant_column,
        scope_column=layout.book_scope_column,
        required_columns=frozenset((layout.book_label_column, layout.book_rank_column)),
    )
    if (
        LinkBinding("book", BOOK, "navigable", reservation.title_column, False, "source")
        not in reservation_binding.links
    ):
        _refuse()
    try:
        identity = StorageIdentity.of(resolved)
    except StorageIdentityError:
        _refuse()
    _check_provider_permit(
        provider,
        database=resolved,
        identity=identity,
        expected=(
            (
                MEMBER,
                member_binding,
                StorageMapping(
                    reservation.member_table,
                    reservation.member_tenant_column,
                    reservation.member_key_column,
                    reservation.member_revision_column,
                ),
            ),
            (
                RESERVATION,
                reservation_binding,
                StorageMapping(
                    reservation.table,
                    reservation.tenant_column,
                    reservation.key_column,
                    reservation.revision_column,
                ),
            ),
            (
                BOOK,
                book_binding,
                StorageMapping(
                    layout.book_table,
                    layout.book_tenant_column,
                    layout.book_key_column,
                    layout.book_revision_column,
                ),
            ),
        ),
    )
    try:
        mapping_proof = prove_link_mapping(linked, tuple(bindings), resolved)
    except Exception:
        _refuse()
    graph = mapping_proof.graph
    book_edge = expected_book_edge(layout)
    if book_edge not in graph.edges:
        _refuse()
    if graph.outgoing(RESERVATION) != (book_edge,) or graph.outgoing(BOOK) != ():
        _refuse()
    uri = f"{resolved.as_uri()}?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True)) as connection:
            connection.execute("PRAGMA query_only = ON")
            _check_physical_schema(connection, layout)
    except ReservationLinkBindingRefused:
        raise
    except (sqlite3.Error, OSError):
        _refuse()
    if _reservation_fk_violations(resolved, layout):
        _refuse()
    if not mapping_proof.binds(provider, book_edge):
        _refuse()
    return ReservationLinkWriteProof(
        layout,
        book_edge,
        mapping_proof,
        (member_binding, reservation_binding, book_binding),
        _PROOF_TOKEN,
    )


__all__ = [
    "REMAPPED_RESERVATION_LINK_LAYOUT",
    "STANDARD_RESERVATION_LINK_LAYOUT",
    "ReservationLinkBindingRefused",
    "ReservationLinkLayout",
    "ReservationLinkWriteProof",
    "expected_book_edge",
    "prove_reservation_link_write_binding",
]
