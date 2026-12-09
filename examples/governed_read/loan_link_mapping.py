"""Write-side storage binding proof for the two Library ``Loan`` links.

The governed-read preflight already proves the declared Library graph for
reading. Writing a ``Loan`` needs more, and this module is that extra seam:
it reuses the sealed read mapping proof for the exact file and DDL, then
additionally proves, for one explicit layout, that

- the ``loans`` edge is ``Member -> Loan``, ``many``/``optional``, with the
  owner foreign key stored on the ``Loan`` row (target side), declared
  ``NOT NULL`` so every loan holds exactly one member;
- the ``book`` edge is ``Loan -> Book``, ``one``/``optional``, with the title
  foreign key stored on the ``Loan`` row (source side), nullable so a draft
  without a book is legitimate, and not unique so many loans may name one
  book;
- both physical foreign keys are the composite ``(tenant, fk)`` pair to the
  exact parent table/key, with no ``ON DELETE``/``ON UPDATE`` action beyond
  ``NO ACTION`` — retire never cascades or rewrites a stored reference;
- the provider handed to the proof actually permits the binding: its own
  resource mappings and storage bindings name this exact file, tables and
  tenant/key/revision columns for ``Member``, ``Loan`` and ``Book``; and
- ``PRAGMA foreign_key_check`` finds no dangling loan reference in the file.

Nothing is inferred from a column name: every physical spelling comes from
the layout record, and any drift in declarations, bindings, DDL, data or
provider refuses with one value-free refusal. The returned proof is sealed
and rechecks the provider permit, the DDL digest and the foreign-key state
on every use, so drift after issuance — a new unique constraint, a dangling
row, a provider bound to another file — refuses at the use phase instead of
silently writing through a stale binding. The proof grants no authority and
performs no write itself.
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
from examples.governed_read.loan_mapping import (
    REMAPPED_LOAN_LAYOUT,
    STANDARD_LOAN_LAYOUT,
    LoanLayout,
)
from examples.governed_read.model import BOOK, LOAN, MEMBER

_REFUSAL = "loan link binding was refused."
_NO_ACTION = "NO ACTION"
_IDENTIFIER_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_0123456789")


class LoanLinkBindingRefused(Exception):
    """A uniform, value-free refusal of one ``Loan`` link storage binding."""


def _refuse() -> NoReturn:
    raise LoanLinkBindingRefused(_REFUSAL)


def _identifier(value: object, label: str) -> str:
    if (
        type(value) is not str
        or not value
        or not (value[0].isalpha() or value[0] == "_")
        or any(character not in _IDENTIFIER_CHARS for character in value)
    ):
        raise ValueError(f"a Loan link layout needs a plain {label}.")
    return value


@dataclass(frozen=True, slots=True)
class LoanLinkLayout:
    """The physical placement of both ``Loan`` links and their endpoints.

    The loan/member placement is the proven :class:`LoanLayout`; this record
    adds the exact ``Book`` endpoint. Every identifier is explicit — the
    proof never derives a table or column spelling from a logical name.
    """

    loan: LoanLayout
    book_table: str
    book_key_column: str
    book_tenant_column: str
    book_scope_column: str
    book_revision_column: str
    book_label_column: str
    book_rank_column: str

    def __post_init__(self) -> None:
        if type(self.loan) is not LoanLayout:
            raise ValueError("a Loan link layout needs an exact LoanLayout.")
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
            raise ValueError("a Loan link layout needs distinct Book columns.")
        if len(set(self.loan.columns)) != len(self.loan.columns):
            raise ValueError("a Loan link layout needs distinct Loan columns.")
        if len(set(self.loan.member_columns)) != len(self.loan.member_columns):
            raise ValueError("a Loan link layout needs distinct Member columns.")
        tables = (self.loan.table, self.loan.member_table, self.book_table)
        if len(set(tables)) != len(tables):
            raise ValueError("a Loan link layout needs distinct endpoint tables.")

    @property
    def owner_column(self) -> str:
        """The physical owner foreign-key column on the ``Loan`` row."""
        return self.loan.owner_column

    @property
    def title_column(self) -> str:
        """The physical title foreign-key column on the ``Loan`` row."""
        return self.loan.title_column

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


STANDARD_LOAN_LINK_LAYOUT = LoanLinkLayout(
    loan=STANDARD_LOAN_LAYOUT,
    book_table="lib_books",
    book_key_column="id",
    book_tenant_column="tenant",
    book_scope_column="scope",
    book_revision_column="version",
    book_label_column="label",
    book_rank_column="rank",
)

REMAPPED_LOAN_LINK_LAYOUT = LoanLinkLayout(
    loan=REMAPPED_LOAN_LAYOUT,
    book_table="book_record_v2",
    book_key_column="id",
    book_tenant_column="tenant",
    book_scope_column="scope",
    book_revision_column="version",
    book_label_column="label",
    book_rank_column="rank",
)


def expected_loans_edge(layout: LoanLinkLayout) -> BoundLink:
    """The exact declared ``Member.loans`` edge this binding must prove."""
    return BoundLink(
        MEMBER,
        "loans",
        LOAN,
        "many",
        "optional",
        "navigable",
        layout.owner_column,
        False,
        "target",
    )


def expected_book_edge(layout: LoanLinkLayout) -> BoundLink:
    """The exact declared ``Loan.book`` edge this binding must prove."""
    return BoundLink(
        LOAN,
        "book",
        BOOK,
        "one",
        "optional",
        "navigable",
        layout.title_column,
        False,
        "source",
    )


# Only :func:`prove_loan_link_write_binding` holds this token, so a write
# proof cannot be assembled from caller-declared mappings.
_PROOF_TOKEN = object()


@dataclass(frozen=True, slots=True)
class LoanLinkWriteProof:
    """Sealed evidence that both ``Loan`` links bind to one exact file.

    Carries no authority and performs no write; a later writer consumes it
    only after :meth:`permits` rechecks the live provider permit, the DDL
    digest of the underlying mapping proof, and the stored references.
    """

    layout: LoanLinkLayout
    loans_edge: BoundLink
    book_edge: BoundLink
    _mapping_proof: LinkMappingProof = field(repr=False, compare=False)
    _resources: tuple[ResourceBinding, ...] = field(repr=False, compare=False)
    _seal: object = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._seal is not _PROOF_TOKEN:
            raise LoanLinkBindingRefused(_REFUSAL)
        if type(self.layout) is not LoanLinkLayout:
            raise LoanLinkBindingRefused(_REFUSAL)
        if not isinstance(cast(object, self._mapping_proof), LinkMappingProof):
            raise LoanLinkBindingRefused(_REFUSAL)
        if self.loans_edge != expected_loans_edge(self.layout):
            raise LoanLinkBindingRefused(_REFUSAL)
        if self.book_edge != expected_book_edge(self.layout):
            raise LoanLinkBindingRefused(_REFUSAL)

    def permits(self, provider: object) -> bool:
        """Whether this provider still permits the proven write binding.

        Rechecks, on every call: the provider's storage bindings name the
        proven file and endpoint columns, the provider's resource mappings
        still equal the proven bindings, the mapped DDL is unchanged since
        issuance, and no stored loan reference dangles.
        """
        if not self._mapping_proof.binds(provider, self.loans_edge):
            return False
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
        return not _loan_fk_violations(Path(self._mapping_proof.storage.path), self.layout)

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


def _loan_fk_violations(database: Path, layout: LoanLinkLayout) -> list[tuple[object, ...]]:
    uri = f"{database.resolve().as_uri()}?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True)) as connection:
            connection.execute("PRAGMA query_only = ON")
            return [
                tuple(row)
                for row in connection.execute(
                    f"PRAGMA foreign_key_check({_quote(layout.loan.table)})"
                ).fetchall()
            ]
    except (sqlite3.Error, OSError):
        return [()]


def _check_physical_schema(connection: sqlite3.Connection, layout: LoanLinkLayout) -> None:
    loan = layout.loan
    loan_columns = _table_columns(connection, loan.table)
    member_columns = _table_columns(connection, loan.member_table)
    book_columns = _table_columns(connection, layout.book_table)
    if not loan_columns or not member_columns or not book_columns:
        _refuse()
    if any(column not in loan_columns for column in loan.columns):
        _refuse()
    if any(column not in member_columns for column in loan.member_columns):
        _refuse()
    if any(column not in book_columns for column in layout.book_columns):
        _refuse()
    # Optionality is physical: the owner reference is exactly one member per
    # loan (NOT NULL), the title reference is an optional draft absence
    # (nullable). Tenant/scope/key/revision columns are never nullable.
    not_null = (
        (loan_columns, loan.tenant_column),
        (loan_columns, loan.scope_column),
        (loan_columns, loan.key_column),
        (loan_columns, loan.revision_column),
        (loan_columns, loan.label_column),
        (loan_columns, loan.status_column),
        (loan_columns, loan.owner_column),
        (member_columns, loan.member_tenant_column),
        (member_columns, loan.member_scope_column),
        (member_columns, loan.member_key_column),
        (member_columns, loan.member_revision_column),
        (book_columns, layout.book_tenant_column),
        (book_columns, layout.book_scope_column),
        (book_columns, layout.book_key_column),
        (book_columns, layout.book_revision_column),
        (book_columns, layout.book_label_column),
        (book_columns, layout.book_rank_column),
    )
    if any(not columns[name] for columns, name in not_null):
        _refuse()
    if loan_columns[loan.title_column]:
        _refuse()
    if frozenset((loan.tenant_column, loan.key_column)) not in _unique_sets(connection, loan.table):
        _refuse()
    if frozenset((loan.member_tenant_column, loan.member_key_column)) not in _unique_sets(
        connection, loan.member_table
    ):
        _refuse()
    if frozenset((layout.book_tenant_column, layout.book_key_column)) not in _unique_sets(
        connection, layout.book_table
    ):
        _refuse()
    uniques = _unique_sets(connection, loan.table)
    if frozenset((loan.tenant_column, loan.title_column)) in uniques:
        _refuse()
    if frozenset((loan.tenant_column, loan.owner_column)) in uniques:
        _refuse()
    expected_fks = {
        (
            loan.member_table,
            (loan.tenant_column, loan.owner_column),
            (loan.member_tenant_column, loan.member_key_column),
            _NO_ACTION,
            _NO_ACTION,
        ),
        (
            layout.book_table,
            (loan.tenant_column, loan.title_column),
            (layout.book_tenant_column, layout.book_key_column),
            _NO_ACTION,
            _NO_ACTION,
        ),
    }
    if set(_fk_groups(connection, loan.table)) != expected_fks:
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


def prove_loan_link_write_binding(
    *,
    linked: LinkedDeclarations,
    bindings: Sequence[ResourceBinding],
    database: Path,
    provider: object,
    layout: LoanLinkLayout,
) -> LoanLinkWriteProof:
    """Prove both ``Loan`` links for later writing, or refuse uniformly.

    Phases, each refusing before any later phase runs: the layout record
    itself (at construction), exact versioned bindings and link placements
    against the layout, the provider permit for this exact file, the sealed
    read mapping proof over the declared graph, the physical schema
    (nullability, unique tenant keys, exact composite FK sides and
    ``NO ACTION`` delete/update behaviour, no unique title), and finally
    ``foreign_key_check`` over the stored loan references. No row is written
    and no authority is granted.
    """
    if type(layout) is not LoanLinkLayout:
        _refuse()
    if not isinstance(cast(object, database), Path) or not database.is_file():
        _refuse()
    resolved = database.resolve()
    loan = layout.loan
    try:
        by_definition = {
            DefinitionKey(binding.identity, binding.version): binding for binding in bindings
        }
    except Exception:
        _refuse()
    if len(by_definition) != len(tuple(bindings)):
        _refuse()
    member_binding = _binding_for(by_definition, MEMBER)
    loan_binding = _binding_for(by_definition, LOAN)
    book_binding = _binding_for(by_definition, BOOK)
    _check_binding(
        member_binding,
        version=MEMBER.version,
        table=loan.member_table,
        key_column=loan.member_key_column,
        revision_column=loan.member_revision_column,
        tenant_column=loan.member_tenant_column,
        scope_column=loan.member_scope_column,
        required_columns=frozenset(),
    )
    _check_binding(
        loan_binding,
        version=LOAN.version,
        table=loan.table,
        key_column=loan.key_column,
        revision_column=loan.revision_column,
        tenant_column=loan.tenant_column,
        scope_column=loan.scope_column,
        required_columns=frozenset(
            (loan.label_column, loan.status_column, loan.owner_column, loan.title_column)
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
        LinkBinding("loans", LOAN, "navigable", loan.owner_column, False, "target")
        not in member_binding.links
    ):
        _refuse()
    if (
        LinkBinding("book", BOOK, "navigable", loan.title_column, False, "source")
        not in loan_binding.links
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
                    loan.member_table,
                    loan.member_tenant_column,
                    loan.member_key_column,
                    loan.member_revision_column,
                ),
            ),
            (
                LOAN,
                loan_binding,
                StorageMapping(
                    loan.table, loan.tenant_column, loan.key_column, loan.revision_column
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
    loans_edge = expected_loans_edge(layout)
    book_edge = expected_book_edge(layout)
    if loans_edge not in graph.edges or book_edge not in graph.edges:
        _refuse()
    if graph.outgoing(LOAN) != (book_edge,) or graph.outgoing(BOOK) != ():
        _refuse()
    uri = f"{resolved.as_uri()}?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True)) as connection:
            connection.execute("PRAGMA query_only = ON")
            _check_physical_schema(connection, layout)
    except LoanLinkBindingRefused:
        raise
    except (sqlite3.Error, OSError):
        _refuse()
    if _loan_fk_violations(resolved, layout):
        _refuse()
    if not mapping_proof.binds(provider, loans_edge):
        _refuse()
    if not mapping_proof.binds(provider, book_edge):
        _refuse()
    return LoanLinkWriteProof(
        layout,
        loans_edge,
        book_edge,
        mapping_proof,
        (member_binding, loan_binding, book_binding),
        _PROOF_TOKEN,
    )


__all__ = [
    "REMAPPED_LOAN_LINK_LAYOUT",
    "STANDARD_LOAN_LINK_LAYOUT",
    "LoanLinkBindingRefused",
    "LoanLinkLayout",
    "LoanLinkWriteProof",
    "expected_book_edge",
    "expected_loans_edge",
    "prove_loan_link_write_binding",
]
