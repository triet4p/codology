"""Pinned consumer contract, host wiring and SQLite fixture for compatibility checks.

The module holds the *unchanged* consumer application's logical contract, its
two physical mapping profiles, the host wiring that binds them, and the real
file-backed SQLite fixture plus independent raw observation. It imports only the
public ``codology`` package and the standard library so the same bytes can run
inside separately installed artifact environments.
"""

from __future__ import annotations

import os
import sqlite3
import sys
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import cast

import codology
from codology import (
    Capability,
    DefinitionKey,
    Deployment,
    Enlistment,
    FieldSpec,
    LinkBinding,
    LinkedDeclarations,
    LinkRouteDiscoveryLimits,
    LinkTraversalLimits,
    LogicalSchema,
    LogicalType,
    ModuleDeclarations,
    OrderBy,
    Principal,
    Provider,
    QueryPolicy,
    ReadGrant,
    Snapshot,
    bind_action,
    discover_link_route,
    link,
    load,
    query,
    snapshot,
    validate_modules,
)
from codology.actions.binding import BoundAction
from codology.actions.engine import HandlerCtx
from codology.actions.results import ActionResult
from codology.adapters.sqlite.link_execution import LinkMappingProof, issue_link_mapping_proof
from codology.adapters.sqlite.link_routes import SQLiteLinkRouteAdapter
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.sqlite.typed_provider import TypedProvider
from codology.adapters.value_codec import (
    DecimalSpec,
    DecimalUnit,
    FieldCodec,
    StorageProfile,
    ValueCodec,
)
from codology.declarations import Action, Function, Link, Module, ObjectRef, ObjectType
from codology.host.read.function_call import (
    BoundFunction,
    FunctionContext,
    FunctionContract,
    bind_function,
    bind_function_contract,
    call_function,
)
from codology.model.validation import AuthorValidation
from codology.read.function_read import FunctionReads
from codology.read.link_graph import BoundLinkGraph, bind_link_graph
from codology.read.link_plan import LinkRoutePlan, plan_link_route
from codology.read.link_query import LinkRoutePage, query_link_route
from codology.read.mapping import ResourceBinding
from codology.read.query import QueryPage, QueryRow, VersionedRef

RECORD = DefinitionKey("compat.record", "1.0.0")
OWNER = DefinitionKey("compat.owner", "1.0.0")
TAG = DefinitionKey("compat.tag", "1.0.0")
SUMMARY = DefinitionKey("compat.summary", "1.0.0")
RECOUNT = DefinitionKey("compat.recount", "1.0.0")
TENANT = "tenant-compat"
OTHER_TENANT = "tenant-other"
SCOPE = "scope-compat"
SESSION = "sqlite:consumer-compat"
RECORD_READ = "compat.record.read"
OWNER_READ = "compat.owner.read"
TAG_READ = "compat.tag.read"
SUMMARY_INVOKE = "compat.summary.invoke"
RECOUNT_INVOKE = "compat.recount.invoke"
CANARY = "canary-other-tenant"
_DECIMAL_PIN = DecimalSpec(2, DecimalUnit.UNITLESS)
_MAX_DELTA = 1_000


def _shared_decimal(value: object) -> bool:
    """One reusable non-money validator bound to two independent fields."""
    if not _DECIMAL_PIN.accepts(value):
        return False
    return cast(Decimal, value) >= 0


class Record(ObjectType):
    """The old consumer's pinned source definition."""

    identity = RECORD.identity
    version = RECORD.version
    label: str
    rate: Decimal
    ceiling: Decimal
    note: str | None
    total: int
    owners = Link["compat.owner", "many", "navigable", "optional"]


class Owner(ObjectType):
    """The middle hop; its tag reference is an optional source FK."""

    identity = OWNER.identity
    version = OWNER.version
    label: str
    tag = Link["compat.tag", "one", "navigable", "optional"]


class Tag(ObjectType):
    """The route's distinct destination definition."""

    identity = TAG.identity
    version = TAG.version
    label: str
    rank: int
    effective: date


class Summary(Function):
    """A typed read whose result depends on both shared-validator fields."""

    identity = SUMMARY.identity
    version = SUMMARY.version
    permission = SUMMARY_INVOKE
    reads = (Record,)
    result = int

    def handler(self, ctx: FunctionContext) -> int:
        page = ctx.query(Record, order=OrderBy("label"), count_requested=True)
        first = ctx.resolve(page.rows[0].as_ref())
        assert first is not None
        return (
            int(page.count or 0)
            + sum(int(cast(int, row.values["total"])) for row in page.rows)
            + int(cast(Decimal, first.values["rate"]) * 100)
            + int(cast(Decimal, first.values["ceiling"]) * 100)
        )


class Recount(Action):
    """One guarded write used to observe Action results and stale refs."""

    identity = RECOUNT.identity
    version = RECOUNT.version
    record: ObjectRef[Record]
    delta: int

    reads = (Record,)
    writes = (Record,)
    permission = RECOUNT_INVOKE

    def handler(self, ctx: HandlerCtx, record: Record, delta: int) -> None:
        ctx.require(0 < delta <= _MAX_DELTA, reason="delta_out_of_range")
        ctx.uow.register_mutation(
            record, total=record.total + delta, expectedVersion=record.version
        )


class CompatModule(Module):
    identity = "compat.domain"
    version = "1.0.0"
    exports = (Record, Owner, Tag, Summary, Recount)


def declarations() -> LinkedDeclarations:
    """Link the one pinned declaration set the consumer is written against."""
    return link(load(ModuleDeclarations(CompatModule, (Record, Owner, Tag, Summary, Recount))))


def validation() -> AuthorValidation:
    """Return the static validation result for the pinned declarations."""
    return validate_modules(
        ModuleDeclarations(CompatModule, (Record, Owner, Tag, Summary, Recount))
    )


# ---------------------------------------------------------------------------
# Physical mappings. The host chooses one; the consumer code never changes.
# ---------------------------------------------------------------------------

_V1 = {
    "record_table": "compat_records",
    "record_columns": ("label", "rate", "ceiling", "note", "total"),
    "record_key": "id",
    "record_version": "version",
    "record_tenant": "tenant",
    "record_scope": "scope",
    "record_owner_fk": "record_id",
    "owner_table": "compat_owners",
    "owner_columns": ("label", "record_id", "tag_id"),
    "owner_key": "id",
    "owner_version": "version",
    "owner_tenant": "tenant",
    "owner_scope": "scope",
    "owner_tag_fk": "tag_id",
    "tag_table": "compat_tags",
    "tag_columns": ("label", "rank", "effective"),
    "tag_key": "id",
    "tag_version": "version",
    "tag_tenant": "tenant",
    "tag_scope": "scope",
}

# The remapped deployment renames every table and the key/revision/tenant/scope
# roles, and adds one nullable column on the middle hop. Relationship columns
# and projected field names stay stable, so the typed boundary still serves the
# same logical contract; relationship/projected-column renames are not claimed.
_V2 = {
    "record_table": "compat_records_v2",
    "record_columns": ("label", "rate", "ceiling", "note", "total"),
    "record_key": "record_key",
    "record_version": "revision",
    "record_tenant": "tenant_id",
    "record_scope": "scope_id",
    "record_owner_fk": "record_id",
    "owner_table": "compat_owners_v2",
    "owner_columns": ("label", "record_id", "tag_id", "memo"),
    "owner_key": "owner_key",
    "owner_version": "revision",
    "owner_tenant": "tenant_id",
    "owner_scope": "scope_id",
    "owner_tag_fk": "tag_id",
    "tag_table": "compat_tags_v2",
    "tag_columns": ("label", "rank", "effective"),
    "tag_key": "tag_key",
    "tag_version": "revision",
    "tag_tenant": "tenant_id",
    "tag_scope": "scope_id",
}

MAPPINGS: Mapping[str, Mapping[str, object]] = {"v1": _V1, "v2": _V2}


def _mapping(name: str) -> Mapping[str, object]:
    found = MAPPINGS.get(name)
    if found is None:
        raise ValueError(f"unknown mapping profile {name!r}")
    return found


def bindings(name: str, *, definition_version: str = RECORD.version) -> tuple[ResourceBinding, ...]:
    """Build the three resource bindings for one host profile."""
    mapping = _mapping(name)
    return (
        ResourceBinding(
            RECORD.identity,
            definition_version,
            cast(str, mapping["record_table"]),
            tuple(cast(Sequence[str], mapping["record_columns"])),
            key_column=cast(str, mapping["record_key"]),
            version_column=cast(str, mapping["record_version"]),
            tenant_column=cast(str, mapping["record_tenant"]),
            scope_column=cast(str, mapping["record_scope"]),
            links=(
                LinkBinding(
                    "owners",
                    OWNER,
                    "navigable",
                    cast(str, mapping["record_owner_fk"]),
                    foreign_key_side="target",
                ),
            ),
        ),
        ResourceBinding(
            OWNER.identity,
            OWNER.version,
            cast(str, mapping["owner_table"]),
            tuple(cast(Sequence[str], mapping["owner_columns"])),
            key_column=cast(str, mapping["owner_key"]),
            version_column=cast(str, mapping["owner_version"]),
            tenant_column=cast(str, mapping["owner_tenant"]),
            scope_column=cast(str, mapping["owner_scope"]),
            links=(
                LinkBinding(
                    "tag",
                    TAG,
                    "navigable",
                    cast(str, mapping["owner_tag_fk"]),
                ),
            ),
        ),
        ResourceBinding(
            TAG.identity,
            TAG.version,
            cast(str, mapping["tag_table"]),
            tuple(cast(Sequence[str], mapping["tag_columns"])),
            key_column=cast(str, mapping["tag_key"]),
            version_column=cast(str, mapping["tag_version"]),
            tenant_column=cast(str, mapping["tag_tenant"]),
            scope_column=cast(str, mapping["tag_scope"]),
        ),
    )


def record_codec(name: str) -> ValueCodec:
    mapping = _mapping(name)
    schema = LogicalSchema(
        RECORD,
        Record,
        {
            "label": FieldSpec(lambda value: type(value) is str),
            "rate": FieldSpec(_shared_decimal),
            "ceiling": FieldSpec(_shared_decimal),
            "note": FieldSpec(lambda value: type(value) is str, required=False, nullable=True),
            "total": FieldSpec(lambda value: type(value) is int),
        },
    )
    columns = cast(Sequence[str], mapping["record_columns"])
    return ValueCodec.bind(
        schema,
        types={
            "label": LogicalType.TEXT,
            "rate": LogicalType.DECIMAL,
            "ceiling": LogicalType.DECIMAL,
            "note": LogicalType.TEXT,
            "total": LogicalType.INTEGER,
        },
        columns={
            "label": columns[0],
            "rate": columns[1],
            "ceiling": columns[2],
            "note": columns[3],
            "total": columns[4],
        },
        table=cast(str, mapping["record_table"]),
        storage=StorageProfile.SQLITE,
        specs={"rate": _DECIMAL_PIN, "ceiling": _DECIMAL_PIN},
    )


def tag_codec(name: str) -> ValueCodec:
    mapping = _mapping(name)
    schema = LogicalSchema(
        TAG,
        Tag,
        {
            "label": FieldSpec(lambda value: type(value) is str),
            "rank": FieldSpec(lambda value: type(value) is int),
            "effective": FieldSpec(lambda value: type(value) is date),
        },
    )
    columns = cast(Sequence[str], mapping["tag_columns"])
    return ValueCodec.bind(
        schema,
        types={
            "label": LogicalType.TEXT,
            "rank": LogicalType.INTEGER,
            "effective": LogicalType.DATE,
        },
        columns={"label": columns[0], "rank": columns[1], "effective": columns[2]},
        table=cast(str, mapping["tag_table"]),
        storage=StorageProfile.SQLITE,
    )


# ---------------------------------------------------------------------------
# Host wiring the consumer owns beside its contract.
# ---------------------------------------------------------------------------


class ConsumerAuthority:
    """One fixed read authority; every operation re-checks the live maps."""

    def __init__(
        self,
        principal: Principal,
        grants: Mapping[DefinitionKey, ReadGrant],
        policies: Mapping[DefinitionKey, QueryPolicy],
    ) -> None:
        self.principal = principal
        self.grants = grants
        self.policies = policies
        self._permissions = principal.permissions

    def withdraw(self, permissions: frozenset[str]) -> None:
        """Drop live permissions while the captured host grants stay stale."""
        self.principal = Principal(
            self.principal.identity,
            self.principal.tenant,
            self._permissions - permissions,
        )

    def restore(self) -> None:
        """Re-issue the same principal permissions after an operator re-grant."""
        self.principal = Principal(
            self.principal.identity, self.principal.tenant, self._permissions
        )

    def read_grant(self, definition: DefinitionKey) -> ReadGrant | None:
        return self.grants.get(definition)

    def query_policy(self, definition: DefinitionKey) -> QueryPolicy | None:
        return self.policies.get(definition)

    def permits_definition(self, definition: DefinitionKey) -> bool:
        return definition in self.grants

    def permits_link(self, source: DefinitionKey, name: str, target: DefinitionKey) -> bool:
        return (source, name, target) in {
            (RECORD, "owners", OWNER),
            (OWNER, "tag", TAG),
        }


@dataclass(frozen=True, slots=True)
class Context:
    """One fully wired host view over an exact file and mapping."""

    database: Path
    mapping: str
    provider: TypedProvider
    raw: SQLiteProvider
    linked: LinkedDeclarations
    published: Snapshot
    bound: BoundFunction
    contract: FunctionContract
    action: BoundAction
    graph: BoundLinkGraph
    proof: LinkMappingProof
    adapter: SQLiteLinkRouteAdapter
    authority: ConsumerAuthority
    codec: ValueCodec

    def page(self, *, limit: int = 2, cursor: str | None = None) -> QueryPage[object]:
        return query(
            provider=self.provider,
            principal=self.authority.principal,
            grant=self.grant_for(RECORD),
            from_=RECORD,
            target=Record,
            order=OrderBy("label"),
            limit=limit,
            count_requested=True,
            cursor=cursor,
            policy=self.authority.policies[RECORD],
        )

    def grant_for(self, definition: DefinitionKey) -> ReadGrant:
        return self.authority.grants[definition]

    def explicit(self) -> LinkRoutePage[object]:
        first = next(edge for edge in self.graph.outgoing(RECORD) if edge.name == "owners")
        second = next(edge for edge in self.graph.outgoing(OWNER) if edge.name == "tag")
        plan = plan_link_route(
            self.graph,
            RECORD,
            (first, second),
            authority=self.authority,
            capabilities=self.adapter,
            max_hops=2,
        )
        return self._reply_route(plan)

    def discovered(self) -> LinkRoutePage[object]:
        plan = discover_link_route(
            self.graph,
            RECORD,
            TAG,
            authority=self.authority,
            capabilities=self.adapter,
            limits=LinkRouteDiscoveryLimits(3, 64, 100_000, 10),
        )
        return self._reply_route(plan)

    def _reply_route(self, plan: LinkRoutePlan) -> LinkRoutePage[object]:
        return query_link_route(
            adapter=self.adapter,
            plan=plan,
            principal=self.authority.principal,
            grants=self.authority.grants,
            policies=self.authority.policies,
            target_type=Tag,
            authority=self.authority,
            limits=LinkTraversalLimits(2, 64, 16, 100_000, 10),
            mapping_fingerprint=self.proof.ddl_digest,
            order=OrderBy("rank"),
            limit=10,
            count_requested=True,
            codec=tag_codec(self.mapping),
        )

    def resolve(self, ref: VersionedRef[object], definition: DefinitionKey = RECORD) -> object:
        row = self.provider.resolve(ref, self.grant_for(definition))
        return None if row is None else typed_row(row)

    def summary(self) -> int:
        result = call_function(
            published=self.published,
            bound=self.bound,
            linked=self.linked,
            principal=self.authority.principal,
            contract=self.contract,
            parameters={},
            reads=FunctionReads(provider=self.provider, authority=self.authority),
        )
        return int(cast(int, result.value))


def principal_for(*permissions: str) -> Principal:
    return Principal(
        "consumer",
        TENANT,
        frozenset(permissions),
    )


def grant_for(principal: Principal, definition: DefinitionKey) -> ReadGrant:
    return ReadGrant(
        principal.identity,
        definition,
        principal.tenant,
        (SCOPE,),
        f"{definition.identity}.read",
    )


def policy_for(principal: Principal, definition: DefinitionKey) -> QueryPolicy:
    operations = frozenset({"projection"})
    fields: dict[str, frozenset[str]] = {"projection": frozenset({"label"})}
    if definition is RECORD:
        operations = frozenset({"projection", "predicate", "order", "count", "cursor"})
        fields = {
            "projection": frozenset({"label", "rate", "ceiling", "note", "total"}),
            "predicate": frozenset({"rate", "ceiling", "total"}),
            "order": frozenset({"label"}),
        }
    elif definition is TAG:
        operations = frozenset({"projection", "predicate", "order", "count", "cursor"})
        fields = {
            "projection": frozenset({"label", "rank", "effective"}),
            "predicate": frozenset({"label", "rank", "effective"}),
            "order": frozenset({"rank"}),
        }
    return QueryPolicy(
        definition=definition,
        principal=principal.identity,
        tenant=principal.tenant,
        operations=operations,
        fields=fields,
        revision="consumer-policy-1",
    )


def context(
    database: Path,
    mapping: str,
    *,
    definition_version: str = RECORD.version,
    permissions: Sequence[str] | None = None,
) -> Context:
    """Wire one host view; every refusal happens in the public gates."""
    links = bindings(mapping, definition_version=definition_version)
    raw = SQLiteProvider(database, SESSION, links)
    codec = record_codec(mapping)
    provider = TypedProvider(raw, (codec,), database=database)
    linked = declarations()
    published = snapshot(linked)
    bound = bind_function(published, SUMMARY)
    contract = bind_function_contract(
        linked,
        bound,
        {},
        FieldCodec("result", LogicalType.INTEGER, lambda value: type(value) is int, True, False),
        storage=StorageProfile.SQLITE,
    )
    graph = bind_link_graph(linked, links)
    proof = issue_link_mapping_proof(graph, links, database)
    adapter = SQLiteLinkRouteAdapter(raw, proof)
    granted = (
        tuple(permissions)
        if permissions is not None
        else (RECORD_READ, OWNER_READ, TAG_READ, SUMMARY_INVOKE, RECOUNT_INVOKE)
    )
    principal = principal_for(*granted)
    grants = {definition: grant_for(principal, definition) for definition in (RECORD, OWNER, TAG)}
    policies = {
        definition: policy_for(principal, definition) for definition in (RECORD, OWNER, TAG)
    }
    deployment = Deployment(
        providers=(Provider("compat-db", "sqlite", frozenset({Capability.ATOMIC_TRANSACTION})),),
        enlistments=(Enlistment(RECORD.identity, "compat-db", SESSION),),
        delegations=(),
    )
    action = bind_action(published, deployment, RECOUNT)
    return Context(
        database=database,
        mapping=mapping,
        provider=provider,
        raw=raw,
        linked=linked,
        published=published,
        bound=bound,
        contract=contract,
        action=action,
        graph=graph,
        proof=proof,
        adapter=adapter,
        authority=ConsumerAuthority(principal, grants, policies),
        codec=codec,
    )


# ---------------------------------------------------------------------------
# DDL and seed used by the harness and the focused tests.
# ---------------------------------------------------------------------------

SCHEMA_V1 = """
CREATE TABLE compat_records (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    label TEXT NOT NULL,
    rate INTEGER NOT NULL,
    ceiling INTEGER NOT NULL,
    note TEXT,
    total INTEGER NOT NULL,
    version INTEGER NOT NULL,
    PRIMARY KEY (tenant, id)
);
CREATE TABLE compat_tags (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    label TEXT NOT NULL,
    rank INTEGER NOT NULL,
    effective INTEGER NOT NULL,
    version INTEGER NOT NULL,
    PRIMARY KEY (tenant, id)
);
CREATE TABLE compat_owners (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    label TEXT NOT NULL,
    version INTEGER NOT NULL,
    record_id TEXT NOT NULL,
    tag_id TEXT,
    PRIMARY KEY (tenant, id),
    FOREIGN KEY (tenant, record_id) REFERENCES compat_records (tenant, id),
    FOREIGN KEY (tenant, tag_id) REFERENCES compat_tags (tenant, id)
);
"""

_RECORDS = (
    ("R-1", TENANT, SCOPE, "alpha", 1_250, 10_000, "first", 1, 1),
    ("R-2", TENANT, SCOPE, "beta", 0, 0, None, 2, 1),
    ("R-3", TENANT, SCOPE, "gamma", 250, 999, None, 3, 1),
    ("R-1", OTHER_TENANT, SCOPE, CANARY, 777, 888, "other", 9, 4),
)
_TAGS = (
    ("T-1", TENANT, SCOPE, "shared", 2, 19_732, 1),
    ("T-2", TENANT, SCOPE, "second", 1, 19_692, 1),
)
_OWNERS = (
    ("O-1", TENANT, SCOPE, "branch-one", 1, "R-1", "T-1"),
    ("O-2", TENANT, SCOPE, "branch-two", 1, "R-1", "T-1"),
    ("O-3", TENANT, SCOPE, "branch-three", 1, "R-2", "T-2"),
    ("O-4", TENANT, SCOPE, "optional-absent", 1, "R-1", None),
)


def build_database(path: Path, *, corrupt: str | None = None) -> Path:
    """Create one real, constrained SQLite consumer fixture at a fresh path."""
    database = Path(path)
    database.parent.mkdir(parents=True, exist_ok=True)
    if database.exists():
        raise FileExistsError("the consumer database destination must be new.")
    records = _RECORDS
    if corrupt == "rate":
        records = (("R-1", TENANT, SCOPE, "alpha", -1, 10_000, "first", 1, 1), *records[1:])
    elif corrupt == "ceiling":
        records = (("R-1", TENANT, SCOPE, "alpha", 1_250, -7, "first", 1, 1), *records[1:])
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(SCHEMA_V1)
        connection.executemany(
            "INSERT INTO compat_records VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", records
        )
        connection.executemany("INSERT INTO compat_tags VALUES (?, ?, ?, ?, ?, ?, ?)", _TAGS)
        connection.executemany("INSERT INTO compat_owners VALUES (?, ?, ?, ?, ?, ?, ?)", _OWNERS)
        connection.commit()
    return database


def raw_rows(
    database: Path, *, mapping: str = "v1"
) -> Mapping[str, tuple[tuple[object, ...], ...]]:
    """Observe raw fixture rows through a fresh read-only connection."""
    names = (
        (
            "compat_records",
            "compat_tags",
            "compat_owners",
        )
        if mapping == "v1"
        else (
            "compat_records_v2",
            "compat_tags_v2",
            "compat_owners_v2",
        )
    )
    uri = database.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        return {
            table: tuple(connection.execute(f"SELECT * FROM {table} ORDER BY 1, 2").fetchall())
            for table in names
        }


def refusal(action: object) -> dict[str, object]:
    """Record one refusal without its values, keys, tenants or row detail."""
    error = action if isinstance(action, BaseException) else cast(BaseException, action)
    return {
        "refused": True,
        "type": type(error).__name__,
        "message": str(error),
    }


def typed_row(row: object) -> dict[str, object]:
    typed = cast(QueryRow[object], row)
    values = typed.values
    rate = values.get("rate")
    ceiling = values.get("ceiling")
    return {
        "key": typed.key,
        "revision": typed.instance_version,
        "label": values.get("label"),
        "rate": str(rate) if isinstance(rate, Decimal) else None,
        "ceiling": str(ceiling) if isinstance(ceiling, Decimal) else None,
        "note": values.get("note"),
        "total": values.get("total"),
    }


def route_report(page: LinkRoutePage[object]) -> dict[str, object]:
    return {
        "keys": [row.key for row in page.rows],
        "count": page.count,
        "rank": [row.values.get("rank") for row in page.rows],
        "effective": [_date_text(row.values.get("effective")) for row in page.rows],
    }


def _date_text(value: object) -> str | None:
    return value.isoformat() if isinstance(value, date) else None


def action_report(result: object) -> dict[str, object]:
    action = cast(ActionResult, result)
    execution = action.execution
    committed: list[dict[str, object]] = []
    if execution is not None:
        for change in execution.committed:
            committed.append(
                {
                    "resource": change.resource,
                    "key": change.key,
                    "version": change.version,
                }
            )
    return {
        "code": action.attempt.code,
        "detail": action.attempt.detail,
        "committed": committed if execution is not None else None,
        "execution": execution is not None,
    }


def provenance_of() -> dict[str, object]:
    return {
        "version": codology.__version__,
        "module_file": str(Path(codology.__file__).resolve()),
        "interpreter": str(Path(sys.executable).resolve()),
        "cwd": str(Path.cwd().resolve()),
        "pythonpath": bool(os.environ.get("PYTHONPATH") or os.environ.get("PYTHONHOME")),
    }
