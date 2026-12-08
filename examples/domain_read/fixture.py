"""Real host wiring for the two independent governed queue-read fixtures.

Each fixture owns its own authority store, session, grants, pins, physical
SQLite layout and oracle rows. Only this module knows a domain or a column
name; the shared consumer receives typed surfaces and never sees a provider,
grant, SQL statement or member inventory.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Generator, Mapping, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from codology import DefinitionKey, Principal, Snapshot, link, load, snapshot
from codology.adapters.sqlite.exact_read import SQLiteExactReader
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.sqlite.set_read import (
    SetReadTableBinding,
    SQLiteSetReadBinding,
    SQLiteSetReadDriver,
)
from codology.adapters.sqlite.typed_provider import (
    KeyUniquenessProof,
    inspect_unique_key,
)
from codology.adapters.value_codec import FieldCodec, ValueCodec
from codology.declarations import ObjectType
from codology.host.authority.keys import HostKeyRegistry
from codology.host.authority.login import LoginIdentity
from codology.host.authority.policy import HostPolicyAuthority
from codology.host.authority.session import SessionRegistry
from codology.host.authority.store import AuthorityStore
from codology.host.read.authority import (
    HostFunctionGrant,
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
    FunctionSetEntitlement,
    FunctionSetPage,
    FunctionSetReads,
)
from codology.host.read.set_read_gate import SetReadHost, admit_set_read
from codology.host.read.set_read_handoff import (
    HandoffBinding,
    HandoffPage,
    HandoffResource,
    ResolvedHandoff,
    SetReadHandoff,
)
from codology.host.read.set_read_query import PinnedSetReadQuery, SetReadPage
from codology.model.linking import LinkedDeclarations
from codology.model.read_manifest import (
    PinnedReadManifest,
    ReadClosureCatalog,
    ResolvedReadClosure,
    pin_read_manifest,
    resolve_read_closure,
)
from codology.model.value_types import LogicalType
from codology.read.mapping import ResourceBinding
from codology.read.query import QueryPage
from codology.read.schema import FieldSpec, LogicalSchema
from codology.read.set_read_compare import (
    ExactStringComparator,
    UtcInstantComparator,
    decode_utc_instant,
)
from codology.read.set_read_contract import (
    AdmittedSetRead,
    SetBounds,
    SetFieldBinding,
    SetMemberBinding,
    SetReadCapability,
    SetReadDeployment,
    SetReadProvider,
    SetReadRequest,
)
from codology.read.typed_object import KeyEntry
from examples.domain_read import declarations
from examples.domain_read.manifest import DomainSpec, LayoutSpec, TableSpec, load_manifest
from examples.domain_read.request import PROJECTION

_OPERATIONS = frozenset({"projection", "predicate", "order", "count", "cursor"})
_POLICY = {
    "projection": ("status", "submitted_at"),
    "predicate": ("status", "submitted_at"),
    "order": ("submitted_at",),
}


class TypedPurchaseOrder(ObjectType):
    identity = declarations.PO.identity
    version = declarations.PO.version
    status: str
    submitted_at: datetime


class TypedExpenseRequest(ObjectType):
    identity = declarations.EX.identity
    version = declarations.EX.version
    status: str
    submitted_at: datetime


class TypedBookReservation(ObjectType):
    identity = declarations.BR.identity
    version = declarations.BR.version
    status: str
    submitted_at: datetime


class TypedInterlibraryLoan(ObjectType):
    identity = declarations.ILL.identity
    version = declarations.ILL.version
    status: str
    submitted_at: datetime


_TARGETS: Mapping[str, type[ObjectType]] = {
    declarations.PO.identity: TypedPurchaseOrder,
    declarations.EX.identity: TypedExpenseRequest,
    declarations.BR.identity: TypedBookReservation,
    declarations.ILL.identity: TypedInterlibraryLoan,
}


def _is_instant(value: object) -> bool:
    return (
        isinstance(value, datetime)
        and value.tzinfo is not None
        and value.utcoffset() == UTC.utcoffset(None)
    )


class _Catalog:
    def __init__(self, manifests: Mapping[str, PinnedReadManifest]) -> None:
        self._manifests = dict(manifests)

    def find(self, reference: str) -> PinnedReadManifest | None:
        return self._manifests.get(reference)


class _Provider:
    """Count every business fetch; a refused gate must leave this at zero."""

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


class _InstantDecoder:
    """Decode the UTC instant token back to the exact logical type."""

    def decode_value(self, name: str, physical: object) -> object:
        if name == "submitted_at":
            return decode_utc_instant(physical)
        return physical


@dataclass(slots=True)
class QueueFixture:
    """One bound domain fixture; the host owns every object inside it."""

    spec: DomainSpec
    layout: str
    root: Path
    database: Path
    authority: AuthorityStore
    keys: HostKeyRegistry
    host: SetReadHost
    linked: LinkedDeclarations
    published: Snapshot
    bound_function: BoundFunction
    function_contract: FunctionContract
    deployment: SetReadDeployment
    catalog: _Catalog
    provider: _Provider
    query: PinnedSetReadQuery
    reads: FunctionSetReads
    handoff: SetReadHandoff
    observer: _Observer
    connection: sqlite3.Connection

    @property
    def composition(self) -> DefinitionKey:
        return declarations.COMPOSITIONS[self.spec.name]

    @property
    def function(self) -> DefinitionKey:
        return declarations.FUNCTIONS[self.spec.name]

    @property
    def member_keys(self) -> tuple[DefinitionKey, ...]:
        return tuple(member.key for member in self.spec.members)

    @property
    def provider_calls(self) -> int:
        return self.provider.calls

    def principal(self) -> Principal:
        principal = self.reads.principal(self.host.snapshot({}))
        if principal is None:
            raise AssertionError("the fixture subject must hold a live read grant")
        return principal

    def _closure(self, reference: str, root: DefinitionKey) -> ResolvedReadClosure:
        return resolve_read_closure(reference, root, self.catalog, self.linked)

    def admit(self, request: SetReadRequest) -> AdmittedSetRead:
        """Admit one request through the same gate the public query uses."""
        closure = self._closure(self.spec.composition_pin, self.composition)
        return admit_set_read(
            host=self.host,
            closure=closure,
            deployment=self.deployment,
            request=request,
        )

    def read(self, request: SetReadRequest) -> SetReadPage:
        """Run one host-issued pinned public query page."""
        return self.query.query(request)

    def query_for(
        self,
        *,
        deployment: SetReadDeployment | None = None,
        provider: SetReadProvider | None = None,
        catalog: ReadClosureCatalog | None = None,
        root: DefinitionKey | None = None,
    ) -> PinnedSetReadQuery:
        """Build one alternate host query surface for a refusal probe."""
        return PinnedSetReadQuery(
            host=self.host,
            reference=self.spec.composition_pin,
            expected_root=self.composition if root is None else root,
            catalog=self.catalog if catalog is None else catalog,
            deployments=self.linked,
            deployment=self.deployment if deployment is None else deployment,
            provider=self.provider if provider is None else provider,
        )

    def invoke(
        self, cursor: str = "", *, principal: Principal | None = None
    ) -> FunctionResult[FunctionSetPage]:
        """Run one governed read-only Function through the public call gate."""
        return cast(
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

    def prepare_function(self) -> FunctionSetEntitlement:
        """Prove the Function entry decision before a handler read."""
        return self.reads.prepare(self.function, f"{self.function.identity}.invoke")

    def materialize(self, request: SetReadRequest) -> HandoffPage:
        """Admit, execute and materialize one concrete typed page."""
        admitted = self.admit(request)
        page = self.provider.fetch(admitted)
        return self.handoff.materialize(admitted, page)

    def resolve(self, ref: object, expected: DefinitionKey) -> ResolvedHandoff:
        return self.handoff.resolve(ref, expected_definition=expected)

    def revoke(self, operation: str, definition: str, action: str) -> None:
        self.authority.revoke_permission(
            self.spec.subject,
            self.spec.tenant,
            operation,
            definition,
            action,
            self.spec.scope,
            actor="operator",
        )

    def bump_revision(self, table: TableSpec, key: str) -> None:
        with closing(sqlite3.connect(self.database)) as connection:
            connection.execute(
                f"UPDATE {table.table} SET {table.revision} = {table.revision} + 1 "
                f"WHERE {table.key} = ?",
                (key,),
            )
            connection.commit()

    def insert(self, table: TableSpec, key: str, status: str, instant: str) -> None:
        with closing(sqlite3.connect(self.database)) as connection:
            connection.execute(
                f"INSERT INTO {table.table} ({table.key}, {table.revision}, {table.tenant}, "
                f"{table.scope}, {table.status}, {table.submitted_at}) "
                "VALUES (?, 1, ?, ?, ?, ?)",
                (key, self.spec.tenant, self.spec.scope, status, instant),
            )
            connection.commit()
        definition = next(
            member.key
            for member in self.spec.members
            if self.spec.layouts[self.layout].tables[member.key.identity] == table
        )
        self.keys.issue(KeyEntry(definition, self.spec.tenant, key))

    def observe(self) -> tuple[object, ...]:
        """Read business rows and protected state through a separate connection."""
        with closing(sqlite3.connect(self.database)) as connection:
            tables = tuple(
                connection.execute(f"SELECT * FROM {spec.table} ORDER BY 1, 2").fetchall()
                for spec in self._all_tables()
            )
            ledger = connection.execute("SELECT * FROM ledger ORDER BY id").fetchall()
            outbox = connection.execute("SELECT * FROM outbox ORDER BY id").fetchall()
            states = connection.execute(
                "SELECT definition_identity, tenant, canonical_key, state "
                "FROM codology_host_key_registry ORDER BY 1, 2, 3"
            ).fetchall()
        return tables, ledger, outbox, states

    def _all_tables(self) -> tuple[TableSpec, ...]:
        layout = self.spec.layouts[self.layout]
        return (
            *(layout.tables[member.key.identity] for member in self.spec.members),
            TableSpec(
                layout.shape_twin,
                "status_text",
                "submitted_at",
                "id",
                "revision",
                "tenant",
                "scope",
            ),
        )

    def close(self) -> None:
        self.connection.close()


def _schema(items: Sequence[object]) -> str:
    return ";".join(str(item) for item in items) + ";"


def _create_database(fixture_spec: DomainSpec, layout: LayoutSpec, database: Path) -> None:
    statements: list[str] = []
    for table in (*layout.tables.values(), _shape_table(layout)):
        statements.append(
            f"CREATE TABLE {table.table} ("
            f"{table.key} TEXT NOT NULL, {table.revision} INTEGER NOT NULL, "
            f"{table.tenant} TEXT NOT NULL, {table.scope} TEXT NOT NULL, "
            f"{table.status} TEXT NOT NULL, {table.submitted_at} TEXT NOT NULL, "
            "note TEXT NOT NULL DEFAULT 'canary', "
            f"PRIMARY KEY ({table.tenant}, {table.key}))"
        )
    statements.append("CREATE TABLE ledger (id TEXT PRIMARY KEY)")
    statements.append("CREATE TABLE outbox (id TEXT PRIMARY KEY)")
    with closing(sqlite3.connect(database)) as connection:
        connection.executescript(_schema(statements))
        for row in fixture_spec.rows:
            table = layout.tables[row.member]
            connection.execute(
                f"INSERT INTO {table.table} ({table.key}, {table.revision}, {table.tenant}, "
                f"{table.scope}, {table.status}, {table.submitted_at}) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    row.key,
                    row.revision,
                    row.tenant or fixture_spec.tenant,
                    row.scope or fixture_spec.scope,
                    row.status,
                    row.submitted_at,
                ),
            )
        shape = _shape_table(layout)
        for row in fixture_spec.shape_rows:
            connection.execute(
                f"INSERT INTO {shape.table} ({shape.key}, {shape.revision}, {shape.tenant}, "
                f"{shape.scope}, {shape.status}, {shape.submitted_at}) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    row.key,
                    row.revision,
                    fixture_spec.tenant,
                    fixture_spec.scope,
                    row.status,
                    row.submitted_at,
                ),
            )
        connection.commit()


def _shape_table(layout: LayoutSpec) -> TableSpec:
    return TableSpec(
        layout.shape_twin, "status_text", "submitted_at", "id", "revision", "tenant", "scope"
    )


def _apply_grants(authority: AuthorityStore, spec: DomainSpec) -> None:
    for member in spec.members:
        identity = member.key.identity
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
            authority.grant_permission(
                spec.subject, spec.tenant, operation, identity, action, spec.scope, actor="operator"
            )
    authority.grant_permission(
        spec.subject,
        spec.tenant,
        "function",
        declarations.FUNCTIONS[spec.name].identity,
        "invoke",
        spec.scope,
        actor="operator",
    )


def _deployment(spec: DomainSpec, layout: LayoutSpec) -> SetReadDeployment:
    members: list[SetMemberBinding] = []
    for member in spec.members:
        table = layout.tables[member.key.identity]
        members.append(
            SetMemberBinding.seal(
                definition=member.key,
                contract=declarations.ENTRY,
                fields={
                    "status": SetFieldBinding(table.status, str, None, ExactStringComparator()),
                    "submitted_at": SetFieldBinding(
                        table.submitted_at, datetime, "utc", UtcInstantComparator()
                    ),
                },
                bounds=SetBounds(20),
                capabilities=tuple(SetReadCapability),
            )
        )
    return SetReadDeployment(declarations.ENTRY, tuple(members))


def _table_bindings(
    spec: DomainSpec, layout: LayoutSpec, deployment: SetReadDeployment
) -> tuple[SetReadTableBinding, ...]:
    return tuple(
        SetReadTableBinding.seal(
            definition=member.key,
            member_binding=cast(SetMemberBinding, deployment.member(member.key)),
            table=layout.tables[member.key.identity].table,
            key_column=layout.tables[member.key.identity].key,
            version_column=layout.tables[member.key.identity].revision,
            tenant_column=layout.tables[member.key.identity].tenant,
            scope_column=layout.tables[member.key.identity].scope,
        )
        for member in spec.members
    )


def _handoff_binding(
    spec: DomainSpec,
    layout: LayoutSpec,
    database: Path,
    reader: SQLiteExactReader,
    keys: HostKeyRegistry,
) -> HandoffBinding:
    resources: list[HandoffResource] = []
    proofs: list[KeyUniquenessProof] = []
    for member in spec.members:
        key = member.key
        table = layout.tables[key.identity]
        schema = LogicalSchema(
            key,
            _TARGETS[key.identity],
            {
                "status": FieldSpec(lambda value: type(value) is str),
                "submitted_at": FieldSpec(_is_instant),
            },
        )
        codec = ValueCodec.bind(
            schema,
            types={"status": LogicalType.TEXT, "submitted_at": LogicalType.INSTANT},
            columns={"status": table.status, "submitted_at": table.submitted_at},
            table=table.table,
        )
        resources.append(HandoffResource(key, schema, PROJECTION, codec, reader, _InstantDecoder()))
        proofs.append(
            inspect_unique_key(
                database,
                key,
                table=table.table,
                tenant_column=table.tenant,
                key_column=table.key,
            )
        )
    return HandoffBinding(tuple(resources), keys, tuple(proofs))


def build(
    domain: str, layout: str, root: Path, *, manifest_path: Path | None = None
) -> QueueFixture:
    """Provision one real domain/layout fixture under ``root``."""
    manifest = load_manifest() if manifest_path is None else load_manifest(manifest_path)
    spec = manifest.domain(domain)
    if layout not in manifest.layouts:
        raise ValueError(f"unknown layout: {layout}")
    layout_spec = spec.layouts[layout]
    root.mkdir(parents=True, exist_ok=True)
    authority = AuthorityStore(root / "authority.sqlite3")
    authority.initialize()
    authority.create_account(
        spec.subject, f"{spec.subject}@example.test", actor="operator", credential_hash="hash"
    )
    authority.create_tenant(spec.tenant, spec.label, actor="operator")
    authority.create_tenant(spec.other_tenant, f"{spec.label} other", actor="operator")
    authority.add_membership(spec.subject, spec.tenant, actor="operator")
    _apply_grants(authority, spec)

    registry = SessionRegistry(authority)
    ticket = registry.open(
        LoginIdentity(spec.subject, 1),
        tenant=spec.tenant,
        child=spec.child,
        channel=spec.channel,
    )
    function = declarations.FUNCTIONS[domain]
    resources = tuple(
        HostReadResource(
            member.key,
            spec.read_permission,
            (spec.scope,),
            _OPERATIONS,
            _POLICY,
        )
        for member in spec.members
    )
    config = HostReadAuthority(
        resources,
        (),
        (HostFunctionGrant(function, f"{function.identity}.invoke", (spec.scope,)),),
    )
    database = root / f"{domain}-{layout}.sqlite3"
    _create_database(spec, layout_spec, database)
    session = f"domain-read:{domain}:{layout}"
    exact_bindings = tuple(
        ResourceBinding(
            member.key.identity,
            member.key.version,
            layout_spec.tables[member.key.identity].table,
            (
                layout_spec.tables[member.key.identity].status,
                layout_spec.tables[member.key.identity].submitted_at,
            ),
            key_column=layout_spec.tables[member.key.identity].key,
            version_column=layout_spec.tables[member.key.identity].revision,
            tenant_column=layout_spec.tables[member.key.identity].tenant,
            scope_column=layout_spec.tables[member.key.identity].scope,
        )
        for member in spec.members
    )
    storage_provider = SQLiteProvider(database, session, exact_bindings)
    key_registry = HostKeyRegistry(storage_provider, tuple(member.key for member in spec.members))
    for row in spec.rows:
        key_registry.issue(
            KeyEntry(
                DefinitionKey(row.member, spec.member(row.member).key.version),
                row.tenant or spec.tenant,
                row.key,
            )
        )

    host = SetReadHost.bind(
        config,
        HostPolicyAuthority(registry),
        ticket,
        child=spec.child,
        channel=spec.channel,
        keys=key_registry,
    )

    linked = link(load(*declarations.groups(domain)))
    composition = declarations.COMPOSITIONS[domain]
    catalog = _Catalog(
        {
            spec.composition_pin: pin_read_manifest(linked, composition),
            spec.function_pin: pin_read_manifest(linked, function),
        }
    )
    deployment = _deployment(spec, layout_spec)
    connection = sqlite3.connect(database, isolation_level=None)
    driver = SQLiteSetReadDriver(
        database=database,
        connection=connection,
        binding=SQLiteSetReadBinding.seal(
            _table_bindings(spec, layout_spec, deployment), max_steps=1_000_000
        ),
    )
    provider = _Provider(driver)
    query = PinnedSetReadQuery(
        host=host,
        reference=spec.composition_pin,
        expected_root=composition,
        catalog=catalog,
        deployments=linked,
        deployment=deployment,
        provider=provider,
    )

    published = snapshot(linked)
    bound = bind_function(published, function)
    cursor_codec = FieldCodec(
        "cursor", LogicalType.TEXT, lambda value: isinstance(value, str), True, False
    )
    page_contract = FunctionPageContract(
        composition, PROJECTION, tuple(member.key for member in spec.members), True
    )
    function_contract = bind_function_contract(
        linked, bound, {"cursor": cursor_codec}, page_contract
    )
    observer = _Observer()
    reads = FunctionSetReads(
        host=host,
        function=function,
        dependency=composition,
        permission=f"{function.identity}.invoke",
        function_reference=spec.function_pin,
        set_reference=spec.composition_pin,
        catalog=catalog,
        deployments=linked,
        deployment=deployment,
        provider=provider,
        page=page_contract,
        observer=observer,
    )

    reader = SQLiteExactReader(storage_provider)
    handoff = SetReadHandoff(
        host, _handoff_binding(spec, layout_spec, database, reader, key_registry)
    )

    return QueueFixture(
        spec=spec,
        layout=layout,
        root=root,
        database=database,
        authority=authority,
        keys=key_registry,
        host=host,
        linked=linked,
        published=published,
        bound_function=bound,
        function_contract=function_contract,
        deployment=deployment,
        catalog=catalog,
        provider=provider,
        query=query,
        reads=reads,
        handoff=handoff,
        observer=observer,
        connection=connection,
    )


@contextmanager
def queue_fixture(
    domain: str, layout: str, root: Path, *, manifest_path: Path | None = None
) -> Generator[QueueFixture]:
    """Build one fixture and always close its SQLite read connection."""
    fixture = build(domain, layout, root, manifest_path=manifest_path)
    try:
        yield fixture
    finally:
        fixture.close()


__all__ = ["QueueFixture", "build", "queue_fixture"]
