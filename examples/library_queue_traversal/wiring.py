"""Host wiring serving both read surfaces from one combined library file.

One authority store, one session, one key registry and one SQLite database
back a governed Link traversal out of ``Member`` and a whole-set queue read
over ``LibraryLoanQueue``. The consumer-facing surfaces are the host-issued
``GovernedReader`` for traversal and the queue view Function for the set
read; only this module knows a table, a column, a grant or a pin.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Generator, Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import cast

from codology import (
    DefinitionKey,
    LinkRouteDiscoveryLimits,
    LinkTraversalLimits,
    OrderBy,
    Principal,
    Snapshot,
    snapshot,
)
from codology.adapters.sqlite.link_routes import SQLiteLinkRouteAdapter
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.sqlite.set_read import (
    SetReadTableBinding,
    SQLiteSetReadBinding,
    SQLiteSetReadDriver,
)
from codology.adapters.value_codec import FieldCodec
from codology.host.authority.keys import HostKeyRegistry
from codology.host.authority.login import LoginIdentity
from codology.host.authority.policy import HostPolicyAuthority
from codology.host.authority.session import SessionRegistry
from codology.host.authority.store import AuthorityStore
from codology.host.read.authority import (
    HostFunctionGrant,
    HostLinkGrant,
    HostReadAuthority,
    HostReadResource,
)
from codology.host.read.function_call import (
    BoundFunction,
    FunctionContract,
    FunctionResult,
    bind_function,
    bind_function_contract,
    call_function,
)
from codology.host.read.function_set_read import (
    FunctionPageContract,
    FunctionSetPage,
    FunctionSetReads,
)
from codology.host.read.governed_read import GovernedReader
from codology.host.read.link import HostLinkReadToolset, LinkReadContract, LinkReadResource
from codology.host.read.set_read_gate import SetReadHost
from codology.model.linking import LinkedDeclarations
from codology.model.read_manifest import PinnedReadManifest, pin_read_manifest
from codology.model.value_types import LogicalType
from codology.read.mapping import ResourceBinding
from codology.read.query import QueryPage
from codology.read.set_read_compare import ExactStringComparator, UtcInstantComparator
from codology.read.set_read_contract import (
    SetBounds,
    SetFieldBinding,
    SetMemberBinding,
    SetReadCapability,
    SetReadDeployment,
)
from codology.read.typed_object import KeyEntry
from conformance.links import prove_link_mapping
from examples.domain_read.request import PROJECTION
from examples.library_queue_traversal import declarations
from examples.library_queue_traversal.declarations import (
    BR,
    ENTRY,
    ILL,
    LIBRARY_INVOKE,
    LIBRARY_QUEUE,
    LIBRARY_VIEW,
    MEMBER,
)
from examples.library_queue_traversal.mapping import (
    SCOPE,
    SESSION,
    TENANT,
    Layout,
    bindings,
    build_database,
    layout_for,
)

CHILD = "guide-queue-child"
CHANNEL = "guide-queue-channel"
SUBJECT = "guide-queue-reader"
ACCOUNT_EMAIL = "guide-queue-reader@example.test"

_OPERATIONS = frozenset({"projection", "predicate", "order", "count", "cursor"})
_POLICY: dict[str, tuple[str, ...]] = {
    "projection": ("status", "submitted_at"),
    "predicate": ("status", "submitted_at"),
    "order": ("submitted_at",),
}
_DEFINITIONS = (MEMBER, BR, ILL)
_TYPES: dict[str, type] = {
    MEMBER.identity: declarations.Member,
    BR.identity: declarations.BookReservation,
    ILL.identity: declarations.InterlibraryLoan,
}
_PROJECTIONS: dict[str, tuple[str, ...]] = {
    MEMBER.identity: ("label",),
    BR.identity: ("status", "submitted_at"),
    ILL.identity: ("status", "submitted_at"),
}


class _Catalog:
    def __init__(self, manifests: Mapping[str, PinnedReadManifest]) -> None:
        self._manifests = dict(manifests)

    def find(self, reference: str) -> PinnedReadManifest | None:
        return self._manifests.get(reference)


class _CountingProvider:
    """Count set-read fetches; a refused gate must leave the count unchanged."""

    def __init__(self, driver: SQLiteSetReadDriver) -> None:
        self.driver = driver
        self.calls = 0

    def fetch(self, request: object) -> QueryPage[object]:
        self.calls += 1
        return self.driver.fetch(request)


class _Observer:
    def __init__(self) -> None:
        self.opened = 0
        self.closed: list[str] = []

    def session_opened(self, function: DefinitionKey) -> None:
        self.opened += 1

    def session_closed(self, function: DefinitionKey, outcome: str) -> None:
        self.closed.append(outcome)


def _grant(authority: AuthorityStore, operation: str, definition: str, action: str) -> None:
    authority.grant_permission(
        SUBJECT, TENANT, operation, definition, action, SCOPE, actor="operator"
    )


def provision(authority: AuthorityStore) -> None:
    """Grant the exact traversal, queue and Function tuples of this host."""
    authority.initialize()
    authority.create_account(
        SUBJECT, ACCOUNT_EMAIL, actor="operator", credential_hash="local-test-hash"
    )
    authority.create_tenant(TENANT, "Guide tenant", actor="operator")
    authority.add_membership(SUBJECT, TENANT, actor="operator")
    _grant(authority, "query", MEMBER.identity, "read")
    _grant(authority, "projection", MEMBER.identity, "projection")
    _grant(authority, "projection", MEMBER.identity, "label")
    for definition in (BR, ILL):
        for operation, action in (
            ("query", "read"),
            ("projection", "projection"),
            ("projection", "status"),
            ("projection", "submitted_at"),
            ("predicate", "predicate"),
            ("predicate", "status"),
            ("order", "order"),
            ("order", "submitted_at"),
            ("count", "count"),
            ("cursor", "cursor"),
        ):
            _grant(authority, operation, definition.identity, action)
    _grant(authority, "edge", MEMBER.identity, "book_reservations")
    _grant(authority, "edge", MEMBER.identity, "interlibrary_loans")
    _grant(authority, "function", LIBRARY_VIEW.identity, "invoke")


@dataclass(slots=True)
class CombinedFixture:
    """One combined library: one file serving traversal and queue reads."""

    layout: Layout
    root: Path
    database: Path
    authority: AuthorityStore
    keys: HostKeyRegistry
    reader: GovernedReader
    linked: LinkedDeclarations
    set_host: SetReadHost
    reads: FunctionSetReads
    published: Snapshot
    bound_function: BoundFunction
    function_contract: FunctionContract
    provider: _CountingProvider
    connection: sqlite3.Connection

    @property
    def provider_calls(self) -> int:
        return self.provider.calls

    def principal(self) -> Principal:
        principal = self.reads.principal(self.set_host.snapshot({}))
        if principal is None:
            raise AssertionError("the fixture subject must hold a live read grant")
        return principal

    def invoke(self, cursor: str = "", *, principal: Principal | None = None) -> FunctionSetPage:
        """Run one governed queue Function page through the public call gate."""
        result = cast(
            FunctionResult[FunctionSetPage],
            call_function(
                published=self.published,
                bound=self.bound_function,
                linked=self.linked,
                principal=self.principal() if principal is None else principal,
                contract=self.function_contract,
                parameters={"cursor": cursor},
                set_reads=self.reads,
            ),
        )
        return result.value

    def revoke(self, operation: str, definition: str, action: str) -> None:
        self.authority.revoke_permission(
            SUBJECT, TENANT, operation, definition, action, SCOPE, actor="operator"
        )

    def retire(self, definition: DefinitionKey, key: str, tenant: str = TENANT) -> None:
        self.keys.retire(KeyEntry(definition, tenant, key), 1)

    def close(self) -> None:
        self.connection.close()


def _deployment(layout: Layout) -> SetReadDeployment:
    members: list[SetMemberBinding] = []
    for definition in (BR, ILL):
        members.append(
            SetMemberBinding.seal(
                definition=definition,
                contract=ENTRY,
                fields={
                    "status": SetFieldBinding(
                        layout.status_column, str, None, ExactStringComparator()
                    ),
                    "submitted_at": SetFieldBinding(
                        layout.submitted_column, datetime, "utc", UtcInstantComparator()
                    ),
                },
                bounds=SetBounds(20),
                capabilities=tuple(SetReadCapability),
            )
        )
    return SetReadDeployment(ENTRY, tuple(members))


def _table_bindings(
    layout: Layout, deployment: SetReadDeployment
) -> tuple[SetReadTableBinding, ...]:
    tables = {
        BR.identity: layout.book_reservation_table,
        ILL.identity: layout.interlibrary_loan_table,
    }
    return tuple(
        SetReadTableBinding.seal(
            definition=definition,
            member_binding=cast(SetMemberBinding, deployment.member(definition)),
            table=tables[definition.identity],
            key_column=layout.key_column,
            version_column=layout.version_column,
            tenant_column=layout.tenant_column,
            scope_column=layout.scope_column,
        )
        for definition in (BR, ILL)
    )


def _seed_key_registry(
    keys: HostKeyRegistry, database: Path, resource_bindings: tuple[ResourceBinding, ...]
) -> None:
    with closing(sqlite3.connect(database)) as connection:
        for binding in resource_bindings:
            table = binding.table.replace('"', '""')
            tenant_column = cast(str, binding.tenant_column).replace('"', '""')
            key_column = binding.key_column.replace('"', '""')
            definition = DefinitionKey(binding.identity, binding.version)
            rows = connection.execute(
                f'SELECT DISTINCT "{tenant_column}", "{key_column}" '
                f'FROM "{table}" ORDER BY "{tenant_column}", "{key_column}"'
            ).fetchall()
            for tenant_value, key_value in rows:
                keys.issue(KeyEntry(definition, str(tenant_value), str(key_value)))


def build(root: Path, layout_name: str = "primary") -> CombinedFixture:
    """Provision one combined traversal-and-queue fixture under ``root``."""
    layout = layout_for(layout_name)
    root.mkdir(parents=True, exist_ok=True)
    database = build_database(root, layout_name)
    authority = AuthorityStore(root / "authority.sqlite3")
    provision(authority)

    linked = declarations.linked_declarations()
    resource_bindings = bindings(layout_name)
    proof = prove_link_mapping(linked, resource_bindings, database)
    provider = SQLiteProvider(database, SESSION, resource_bindings)
    keys = HostKeyRegistry(provider, _DEFINITIONS)
    _seed_key_registry(keys, database, resource_bindings)

    resources = tuple(
        HostReadResource(
            definition,
            f"{definition.identity}.read",
            (SCOPE,),
            _OPERATIONS if definition in (BR, ILL) else frozenset({"projection"}),
            _POLICY if definition in (BR, ILL) else {"projection": ("label",)},
        )
        for definition in _DEFINITIONS
    )
    config = HostReadAuthority(
        resources,
        (
            HostLinkGrant(MEMBER, "book_reservations", BR, (SCOPE,)),
            HostLinkGrant(MEMBER, "interlibrary_loans", ILL, (SCOPE,)),
        ),
        (HostFunctionGrant(LIBRARY_VIEW, LIBRARY_INVOKE, (SCOPE,)),),
    )

    registry = SessionRegistry(authority)
    ticket = registry.open(LoginIdentity(SUBJECT, 1), tenant=TENANT, child=CHILD, channel=CHANNEL)
    grants = registry.authorize(ticket, child=CHILD, channel=CHANNEL)
    policy = HostPolicyAuthority(registry)

    link_resources = tuple(
        LinkReadResource(definition, _TYPES[definition.identity], _PROJECTIONS[definition.identity])
        for definition in _DEFINITIONS
    )
    link_contract = LinkReadContract(
        authority=config,
        keys=keys,
        provider=provider,
        graph=proof.graph,
        adapter=SQLiteLinkRouteAdapter(provider, proof),
        resources=link_resources,
        limits=LinkTraversalLimits(4, 64, 16, 100_000, 10.0),
        discovery_limits=LinkRouteDiscoveryLimits(4, 64, 100_000, 10.0),
        order=OrderBy("submitted_at"),
        mapping_fingerprint=proof.ddl_digest,
    )
    link_tools = HostLinkReadToolset(link_contract)
    link_tools.bind(ticket, child=CHILD, channel=CHANNEL, policy=policy)
    reader = GovernedReader(link_tools, grants)

    set_host = SetReadHost.bind(config, policy, ticket, child=CHILD, channel=CHANNEL, keys=keys)
    catalog = _Catalog(
        {
            "queue-composition-pin": pin_read_manifest(linked, LIBRARY_QUEUE),
            "queue-function-pin": pin_read_manifest(linked, LIBRARY_VIEW),
        }
    )
    deployment = _deployment(layout)
    connection = sqlite3.connect(database, isolation_level=None)
    driver = SQLiteSetReadDriver(
        database=database,
        connection=connection,
        binding=SQLiteSetReadBinding.seal(_table_bindings(layout, deployment), max_steps=1_000_000),
    )
    counting = _CountingProvider(driver)

    published = snapshot(linked)
    bound = bind_function(published, LIBRARY_VIEW)
    cursor_codec = FieldCodec(
        "cursor", LogicalType.TEXT, lambda value: isinstance(value, str), True, False
    )
    page_contract = FunctionPageContract(LIBRARY_QUEUE, PROJECTION, (BR, ILL), True)
    function_contract = bind_function_contract(
        linked, bound, {"cursor": cursor_codec}, page_contract
    )
    reads = FunctionSetReads(
        host=set_host,
        function=LIBRARY_VIEW,
        dependency=LIBRARY_QUEUE,
        permission=LIBRARY_INVOKE,
        function_reference="queue-function-pin",
        set_reference="queue-composition-pin",
        catalog=catalog,
        deployments=linked,
        deployment=deployment,
        provider=counting,
        page=page_contract,
        observer=_Observer(),
    )

    return CombinedFixture(
        layout=layout,
        root=root,
        database=database,
        authority=authority,
        keys=keys,
        reader=reader,
        linked=linked,
        set_host=set_host,
        reads=reads,
        published=published,
        bound_function=bound,
        function_contract=function_contract,
        provider=counting,
        connection=connection,
    )


@contextmanager
def combined_fixture(root: Path, layout_name: str = "primary") -> Generator[CombinedFixture]:
    """Build one combined fixture and always close its SQLite connection."""
    fixture = build(root, layout_name)
    try:
        yield fixture
    finally:
        fixture.close()


__all__ = [
    "CHANNEL",
    "CHILD",
    "SUBJECT",
    "CombinedFixture",
    "build",
    "combined_fixture",
    "provision",
]
