"""Supply-head Interface membership and pinned whole-set read.

Warehouse and Supplier declare the same versioned name contract, and one
composition pins exactly those two concrete types. Reading the composition
through the pinned whole-set gate returns both declared types over the
expanded fixture; a shape twin that never declares the contract stays out,
a wrong contract version or a missing member permission refuses the whole
operation before any fetch, and ordinary product refs keep naming the
concrete types. Expectations come from the expanded seed itself, checked
with an independent read-only SQL observer over the same file.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Generator, Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest

from codology.adapters.sqlite.set_read import (
    SetReadTableBinding,
    SQLiteSetReadBinding,
    SQLiteSetReadDriver,
)
from codology.declarations import (
    Composition,
    DeclarationError,
    Link,
    Module,
    ObjectRef,
    ObjectType,
)
from codology.errors import CodologyError, ErrorCode
from codology.host.authority.login import LoginIdentity
from codology.host.authority.policy import HostPolicyAuthority
from codology.host.authority.session import SessionRegistry
from codology.host.authority.store import AuthorityStore
from codology.host.read.authority import HostReadAuthority, HostReadResource
from codology.host.read.set_read_gate import SetReadHost
from codology.host.read.set_read_query import PinnedSetReadQuery
from codology.model.linking import InvalidComposition, UnresolvedReference, link
from codology.model.loading import ModuleDeclarations, load
from codology.model.read_manifest import PinnedReadManifest, pin_read_manifest
from codology.model.snapshot import DefinitionKey, snapshot
from codology.read.query import OrderBy, QueryPage
from codology.read.set_read_compare import ExactStringComparator
from codology.read.set_read_contract import (
    AdmittedSetRead,
    SetBounds,
    SetFieldBinding,
    SetMemberBinding,
    SetReadCapability,
    SetReadDeployment,
    SetReadRequest,
)
from examples.replenishment.expanded_fixture import create_expanded_fixture_database
from examples.replenishment.model import (
    HEAD_NAME,
    PRODUCT,
    REPLENISHMENT_GROUP,
    SUPPLIER,
    SUPPLY_HEAD,
    SUPPLY_HEADS,
    WAREHOUSE,
    SupplyHead,
    Warehouse,
    link_model,
)

SUBJECT = "head-reader"
TENANT = "lab"
SCOPE = "lab"
CHILD = "child-head-read"
CHANNEL = "pipe-head-read"
PIN_REFERENCE = "supply-heads-pin"
MEMBERS = (WAREHOUSE, SUPPLIER)
_OPERATIONS = frozenset({"projection", "predicate", "order", "count", "cursor"})
_POLICY: Mapping[str, tuple[str, ...]] = {
    "projection": ("name",),
    "predicate": ("name",),
    "order": ("name",),
}
_ALL_CAPABILITIES = tuple(sorted(SetReadCapability, key=lambda item: item.value))

EXPECTED_HEADS: tuple[tuple[DefinitionKey, str, str], ...] = (
    (SUPPLIER, "supplier-1", "Acme Supply Co."),
    (WAREHOUSE, "warehouse-1", "Central Warehouse"),
    (SUPPLIER, "supplier-2", "Globex Supply"),
    (SUPPLIER, "supplier-3", "Initech Supply"),
    (WAREHOUSE, "warehouse-2", "North Warehouse"),
    (WAREHOUSE, "warehouse-3", "South Warehouse"),
)


class ShapeOnlyHead(ObjectType):
    """Same name shape as a member, but no declaration of conformance."""

    identity = "replenishment.shape_only_head"
    version = "1.0.0"
    name = HEAD_NAME


class ShapeCatalog(Module):
    identity = "replenishment.shape_catalog"
    version = "1.0.0"
    exports = (ShapeOnlyHead,)


SHAPE_GROUP = ModuleDeclarations(ShapeCatalog, (ShapeOnlyHead,))


class TwinHeads(Composition):
    """Refused at Link: field shape is not a membership declaration."""

    identity = "replenishment.twin_heads"
    version = "1.0.0"
    contract = SupplyHead
    members = (Warehouse, ShapeOnlyHead)


class TwinCatalog(Module):
    identity = "replenishment.twin_catalog"
    version = "1.0.0"
    exports = (TwinHeads,)


class FutureSupplier(ObjectType):
    identity = "replenishment.future_supplier"
    version = "1.0.0"
    implements = ("replenishment.supply_head@9.0.0",)
    name = HEAD_NAME


class FutureCatalog(Module):
    identity = "replenishment.future_catalog"
    version = "1.0.0"
    exports = (FutureSupplier,)


class _Catalog:
    def __init__(self, manifest: PinnedReadManifest) -> None:
        self._manifest = manifest

    def find(self, reference: str) -> PinnedReadManifest | None:
        return self._manifest if reference == PIN_REFERENCE else None


class _CountingProvider:
    """Count provider fetches; a refusal must leave the count at zero."""

    def __init__(self, inner: SQLiteSetReadDriver) -> None:
        self.inner = inner
        self.calls = 0

    def fetch(self, request: AdmittedSetRead) -> QueryPage[object]:
        self.calls += 1
        return self.inner.fetch(request)


@dataclass(slots=True)
class _Case:
    database: Path
    connection: sqlite3.Connection
    provider: _CountingProvider
    query: PinnedSetReadQuery


def _grant(authority: AuthorityStore, operation: str, identity: str, action: str) -> None:
    authority.grant_permission(
        SUBJECT, TENANT, operation, identity, action, SCOPE, actor="operator"
    )


def _deployment(contract: DefinitionKey = SUPPLY_HEAD) -> SetReadDeployment:
    fields = {"name": SetFieldBinding("name", str, None, ExactStringComparator())}
    bindings = tuple(
        SetMemberBinding.seal(
            definition=definition,
            contract=contract,
            fields=fields,
            bounds=SetBounds(50),
            capabilities=_ALL_CAPABILITIES,
        )
        for definition in MEMBERS
    )
    return SetReadDeployment(contract, bindings)


def _tables(deployment: SetReadDeployment) -> tuple[SetReadTableBinding, ...]:
    return (
        SetReadTableBinding.seal(
            definition=WAREHOUSE,
            member_binding=cast(SetMemberBinding, deployment.member(WAREHOUSE)),
            table="warehouses",
            key_column="id",
            version_column="version",
            tenant_column="tenant",
            scope_column="scope",
        ),
        SetReadTableBinding.seal(
            definition=SUPPLIER,
            member_binding=cast(SetMemberBinding, deployment.member(SUPPLIER)),
            table="suppliers",
            key_column="id",
            version_column="version",
            tenant_column="tenant",
            scope_column="scope",
        ),
    )


@contextmanager
def _case(
    root: Path,
    *,
    omit: frozenset[DefinitionKey] = frozenset(),
    contract: DefinitionKey = SUPPLY_HEAD,
) -> Generator[_Case]:
    root.mkdir(parents=True, exist_ok=True)
    authority = AuthorityStore(root / "authority.sqlite3")
    authority.initialize()
    authority.create_account(
        SUBJECT, SUBJECT + "@example.test", actor="operator", credential_hash="hash"
    )
    authority.create_tenant(TENANT, "Lab tenant", actor="operator")
    authority.add_membership(SUBJECT, TENANT, actor="operator")
    for definition in MEMBERS:
        _grant(authority, "query", definition.identity, "read")
        for operation in ("projection", "predicate", "order"):
            _grant(authority, operation, definition.identity, operation)
            for field in _POLICY[operation]:
                _grant(authority, operation, definition.identity, field)
        _grant(authority, "count", definition.identity, "count")
        _grant(authority, "cursor", definition.identity, "cursor")

    registry = SessionRegistry(authority)
    ticket = registry.open(LoginIdentity(SUBJECT, 1), tenant=TENANT, child=CHILD, channel=CHANNEL)
    resources = tuple(
        HostReadResource(definition, f"{definition.identity}.read", (SCOPE,), _OPERATIONS, _POLICY)
        for definition in MEMBERS
        if definition not in omit
    )
    host = SetReadHost.bind(
        HostReadAuthority(resources, ()),
        HostPolicyAuthority(registry),
        ticket,
        child=CHILD,
        channel=CHANNEL,
    )
    linked = link_model()
    deployment = _deployment(contract)
    database = create_expanded_fixture_database(root / "inventory-expanded.sqlite")
    connection = sqlite3.connect(database, isolation_level=None)
    provider = _CountingProvider(
        SQLiteSetReadDriver(
            database=database,
            connection=connection,
            binding=SQLiteSetReadBinding.seal(_tables(deployment), max_steps=1_000_000),
        )
    )
    query = PinnedSetReadQuery(
        host=host,
        reference=PIN_REFERENCE,
        expected_root=SUPPLY_HEADS,
        catalog=_Catalog(pin_read_manifest(linked, SUPPLY_HEADS)),
        deployments=linked,
        deployment=deployment,
        provider=provider,
    )
    try:
        yield _Case(database, connection, provider, query)
    finally:
        connection.close()


def _request() -> SetReadRequest:
    return SetReadRequest(
        projection=("name",),
        order=OrderBy("name", "asc"),
        predicate=None,
        limit=10,
        count_requested=True,
    )


def _refused(call: Callable[[], object]) -> CodologyError:
    with pytest.raises(CodologyError) as caught:
        call()
    return caught.value


def test_both_declared_heads_read_through_the_pinned_interface_set(tmp_path: Path) -> None:
    with _case(tmp_path) as case:
        page = case.query.query(_request())

        assert page.count == len(EXPECTED_HEADS)
        assert page.next_cursor is None
        assert (
            tuple((row.definition, row.key, row.values["name"]) for row in page.rows)
            == EXPECTED_HEADS
        )

        # Independent observer: the same lab/lab keys and names, name-ordered.
        observer_sql = (
            "SELECT id, name FROM warehouses WHERE tenant = 'lab' AND scope = 'lab'"
            " UNION ALL"
            " SELECT id, name FROM suppliers WHERE tenant = 'lab' AND scope = 'lab'"
            " ORDER BY name"
        )
        with closing(
            sqlite3.connect(f"file:{case.database.as_posix()}?mode=ro", uri=True)
        ) as observed:
            expected = tuple((key, name) for _definition, key, name in EXPECTED_HEADS)
            assert tuple(observed.execute(observer_sql)) == expected


def test_missing_member_permission_refuses_the_whole_set_before_fetch(
    tmp_path: Path,
) -> None:
    with _case(tmp_path, omit=frozenset({SUPPLIER})) as case:
        refusal = _refused(lambda: case.query.query(_request()))

    assert refusal.code is ErrorCode.DENIED
    assert case.provider.calls == 0


def test_wrong_contract_version_refuses_before_fetch(tmp_path: Path) -> None:
    wrong = DefinitionKey(SUPPLY_HEAD.identity, "2.0.0")
    with _case(tmp_path, contract=wrong) as case:
        refusal = _refused(lambda: case.query.query(_request()))

    assert refusal.code is ErrorCode.UNSUPPORTED
    assert case.provider.calls == 0


def test_link_pins_exactly_the_two_declared_members_and_runs_no_query() -> None:
    # No database, provider or host authority exists in this test: linking is
    # static only, and the loaded shape twin does not join the composition.
    linked = link(load(REPLENISHMENT_GROUP, SHAPE_GROUP))
    composition = linked.definitions[SUPPLY_HEADS.identity]

    contract = tuple(
        (reference.target.identity, reference.target.version)
        for reference in composition.references
        if reference.field == "contract"
    )
    members = tuple(
        (reference.target.identity, reference.target.version)
        for reference in composition.references
        if reference.field == "member"
    )
    assert contract == ((SUPPLY_HEAD.identity, SUPPLY_HEAD.version),)
    assert members == (
        (WAREHOUSE.identity, WAREHOUSE.version),
        (SUPPLIER.identity, SUPPLIER.version),
    )
    for definition in MEMBERS:
        implemented = tuple(
            (reference.target.identity, reference.target.version)
            for reference in linked.definitions[definition.identity].references
            if reference.field == "implements"
        )
        assert implemented == ((SUPPLY_HEAD.identity, SUPPLY_HEAD.version),)
    assert snapshot(linked) is not None


def test_shape_twin_composition_refuses_link() -> None:
    with pytest.raises(InvalidComposition, match="does not declare implements"):
        link(
            load(
                REPLENISHMENT_GROUP,
                SHAPE_GROUP,
                ModuleDeclarations(TwinCatalog, (TwinHeads,)),
            )
        )


def test_wrong_pinned_interface_version_refuses_link() -> None:
    with pytest.raises(UnresolvedReference, match="version"):
        link(load(REPLENISHMENT_GROUP, ModuleDeclarations(FutureCatalog, (FutureSupplier,))))


def test_product_refs_stay_concrete_and_the_interface_is_no_ref_target() -> None:
    linked = link_model()
    product = linked.definitions[PRODUCT.identity]
    targets = {
        reference.field: (reference.target.identity, reference.target.version)
        for reference in product.references
    }
    assert targets["links.warehouse"] == (WAREHOUSE.identity, WAREHOUSE.version)
    assert targets["links.supplier"] == (SUPPLIER.identity, SUPPLIER.version)

    with pytest.raises(DeclarationError, match="ObjectType"):
        Link[SupplyHead, "one", "navigable", "required"]
    with pytest.raises(DeclarationError, match="ObjectType"):
        ObjectRef[SupplyHead]
