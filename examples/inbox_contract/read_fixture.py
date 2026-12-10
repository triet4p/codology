"""Host read fixture for the baseline and extended queue contracts.

This lane serves exact contract pins on a database that already went through
the forward migration: the baseline contract on the expanded schema, the
additive contract, and the breaking contract once its member table exists.
The fixture owns authority, grants, pins, the set-read deployment, the
counting provider and exact reader, and the handoff surface. It knows the
domains and columns; a consumer bound to it sees only typed pages, cursors
and concrete refs.

The breaking member table and its interleaved seed rows are provisioned
here, after migration, as part of this read fixture: creation is idempotent
per file and the mapping marker keeps its migrated version with a refreshed
DDL digest. The additive canary note is seeded on the anchor member's first
pending row so an explicit extended projection can observe the new field
while the baseline projection never names it.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import cast

from codology import DefinitionKey, ModuleDeclarations, Principal, Snapshot, link, load, snapshot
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
    pin_read_manifest,
    resolve_read_closure,
)
from codology.model.value_types import LogicalType
from codology.read.mapping import ResourceBinding
from codology.read.query import QueryPage, QueryRow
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
    SetReadRequest,
)
from codology.read.typed_object import KeyEntry
from examples.domain_read.manifest import DomainSpec, load_manifest
from examples.domain_read.request import PROJECTION
from examples.inbox_contract import baseline, extended
from examples.inbox_contract import contract as descriptor
from examples.inbox_contract.breaking_member import BREAKING_SEED
from examples.inbox_contract.handoff_targets import TARGETS, is_instant
from examples.inbox_contract.migration import (
    additive_bindings,
    anchor_identity,
    breaking_bindings,
    expanded_bindings,
)

_OPERATIONS = frozenset({"projection", "predicate", "order", "count", "cursor"})

CONTRACTS = ("baseline", "additive", "breaking")


def _composition(domain: str, contract: str) -> DefinitionKey:
    if domain == "procurement_finance":
        return {
            "baseline": baseline.FINANCE_QUEUE,
            "additive": extended.FINANCE_QUEUE,
            "breaking": extended.FINANCE_QUEUE_V2,
        }[contract]
    return {
        "baseline": baseline.LIBRARY_QUEUE,
        "additive": extended.LIBRARY_QUEUE,
        "breaking": extended.LIBRARY_QUEUE_V2,
    }[contract]


def _view(domain: str, contract: str) -> DefinitionKey:
    if domain == "procurement_finance":
        return {
            "baseline": baseline.FINANCE_VIEW,
            "additive": extended.FINANCE_VIEW,
            "breaking": extended.FINANCE_VIEW_V2,
        }[contract]
    return {
        "baseline": baseline.LIBRARY_VIEW,
        "additive": extended.LIBRARY_VIEW,
        "breaking": extended.LIBRARY_VIEW_V2,
    }[contract]


def _members(domain: str, contract: str) -> tuple[DefinitionKey, ...]:
    if domain == "procurement_finance":
        pairs = {
            "baseline": (baseline.PO, baseline.EX),
            "additive": (extended.PO, extended.EX),
            "breaking": (extended.PO, extended.EX, extended.SUPPLIER_INVOICE),
        }
    else:
        pairs = {
            "baseline": (baseline.BR, baseline.ILL),
            "additive": (extended.BR, extended.ILL),
            "breaking": (extended.BR, extended.ILL, extended.BOOK_ACQUISITION),
        }
    return pairs[contract]


def _new_member(domain: str) -> DefinitionKey:
    if domain == "procurement_finance":
        return extended.SUPPLIER_INVOICE
    return extended.BOOK_ACQUISITION


def _groups(domain: str, contract: str) -> tuple[ModuleDeclarations, ...]:
    if contract == "baseline":
        return baseline.groups(domain)
    return extended.contracts(domain)[contract]


def _exact_bindings(domain: str, layout: str, contract: str) -> tuple[ResourceBinding, ...]:
    if contract == "baseline":
        return expanded_bindings(domain, layout)
    if contract == "additive":
        return additive_bindings(domain, layout)
    return breaking_bindings(domain, layout)


def _text(binding: Mapping[str, object], name: str) -> str:
    return cast(str, binding[name])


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


class _CountingExactReader:
    """Count exact lookups behind resolve; a refused gate stays at zero."""

    def __init__(self, reader: SQLiteExactReader) -> None:
        self._reader = reader
        self.calls = 0

    def read_exact(
        self,
        definition: DefinitionKey,
        key: str,
        *,
        tenant: str,
        scope: str,
        fields: tuple[str, ...],
    ) -> QueryRow[object] | None:
        self.calls += 1
        return self._reader.read_exact(definition, key, tenant=tenant, scope=scope, fields=fields)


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
class ContractFixture:
    """One exact contract pin served over one migrated database file."""

    domain: str
    layout: str
    contract: str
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
    exact_reader: _CountingExactReader
    query: PinnedSetReadQuery
    reads: FunctionSetReads
    handoff: SetReadHandoff
    connection: sqlite3.Connection
    composition_pin: str
    function_pin: str
    _composition: DefinitionKey
    _function: DefinitionKey
    _members: tuple[DefinitionKey, ...]

    @property
    def composition(self) -> DefinitionKey:
        return self._composition

    @property
    def function(self) -> DefinitionKey:
        return self._function

    @property
    def member_keys(self) -> tuple[DefinitionKey, ...]:
        return self._members

    @property
    def provider_calls(self) -> int:
        return self.provider.calls

    @property
    def exact_calls(self) -> int:
        return self.exact_reader.calls

    def principal(self) -> Principal:
        principal = self.reads.principal(self.host.snapshot({}))
        if principal is None:
            raise AssertionError("the fixture subject must hold a live read grant")
        return principal

    def admit(self, request: SetReadRequest) -> AdmittedSetRead:
        closure = resolve_read_closure(
            self.composition_pin, self._composition, self.catalog, self.linked
        )
        return admit_set_read(
            host=self.host,
            closure=closure,
            deployment=self.deployment,
            request=request,
        )

    def read(self, request: SetReadRequest) -> SetReadPage:
        return self.query.query(request)

    def query_for(
        self,
        *,
        deployment: SetReadDeployment | None = None,
        root: DefinitionKey | None = None,
    ) -> PinnedSetReadQuery:
        """Build one alternate host query surface for a refusal probe."""
        return PinnedSetReadQuery(
            host=self.host,
            reference=self.composition_pin,
            expected_root=self._composition if root is None else root,
            catalog=self.catalog,
            deployments=self.linked,
            deployment=self.deployment if deployment is None else deployment,
            provider=self.provider,
        )

    def invoke(
        self, cursor: str = "", *, principal: Principal | None = None
    ) -> FunctionResult[FunctionSetPage]:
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

    def materialize(self, request: SetReadRequest) -> HandoffPage:
        admitted = self.admit(request)
        page = self.provider.fetch(admitted)
        return self.handoff.materialize(admitted, page)

    def resolve(self, ref: object, expected: DefinitionKey) -> ResolvedHandoff:
        return self.handoff.resolve(ref, expected_definition=expected)

    def read_exact(
        self,
        definition: DefinitionKey,
        key: str,
        *,
        tenant: str,
        scope: str,
        fields: tuple[str, ...],
    ) -> QueryRow[object] | None:
        """Read one concrete row by exact key through the counting reader."""
        return self.exact_reader.read_exact(
            definition, key, tenant=tenant, scope=scope, fields=fields
        )

    def revoke_permission(self, operation: str, definition: DefinitionKey, action: str) -> None:
        self.authority.revoke_permission(
            self._spec.subject,
            self._spec.tenant,
            operation,
            definition.identity,
            action,
            self._spec.scope,
            actor="operator",
        )

    def retire_member(self, definition: DefinitionKey, key: str, tenant: str) -> None:
        self.keys.retire(KeyEntry(definition, tenant, key), 1)

    _spec: DomainSpec

    def close(self) -> None:
        self.connection.close()


def _bindings_for(domain: str, layout: str, contract: str) -> Mapping[str, Mapping[str, object]]:
    group = "baseline" if contract == "baseline" else "extended"
    return descriptor.BINDINGS[group][domain][layout]


def _deployment(
    domain: str, layout: str, contract: str, members: Sequence[DefinitionKey]
) -> SetReadDeployment:
    raw = _bindings_for(domain, layout, contract)
    anchor = anchor_identity(domain)
    include_extra = contract != "baseline"
    result: list[SetMemberBinding] = []
    for member in members:
        binding = raw[member.identity]
        fields: dict[str, SetFieldBinding] = {
            "status": SetFieldBinding(_text(binding, "status"), str, None, ExactStringComparator()),
            "submitted_at": SetFieldBinding(
                _text(binding, "submitted_at"), datetime, "utc", UtcInstantComparator()
            ),
        }
        if include_extra and member.identity == anchor:
            extra = cast(dict[str, str], binding["extra"])
            for name, column in sorted(extra.items()):
                fields[name] = SetFieldBinding(column, str, None, ExactStringComparator())
        result.append(
            SetMemberBinding.seal(
                definition=member,
                contract=baseline.ENTRY,
                fields=fields,
                bounds=SetBounds(20),
                capabilities=tuple(SetReadCapability),
            )
        )
    return SetReadDeployment(baseline.ENTRY, tuple(result))


def _table_bindings(
    domain: str,
    layout: str,
    contract: str,
    members: Sequence[DefinitionKey],
    deployment: SetReadDeployment,
) -> tuple[SetReadTableBinding, ...]:
    raw = _bindings_for(domain, layout, contract)
    result: list[SetReadTableBinding] = []
    for member in members:
        binding = raw[member.identity]
        result.append(
            SetReadTableBinding.seal(
                definition=member,
                member_binding=cast(SetMemberBinding, deployment.member(member)),
                table=_text(binding, "table"),
                key_column=_text(binding, "key"),
                version_column=_text(binding, "revision"),
                tenant_column=_text(binding, "tenant"),
                scope_column=_text(binding, "scope"),
            )
        )
    return tuple(result)


def _handoff_binding(
    domain: str,
    layout: str,
    contract: str,
    members: Sequence[DefinitionKey],
    database: Path,
    reader: _CountingExactReader,
    keys: HostKeyRegistry,
) -> HandoffBinding:
    raw = _bindings_for(domain, layout, contract)
    resources: list[HandoffResource] = []
    proofs: list[KeyUniquenessProof] = []
    for member in members:
        binding = raw[member.identity]
        schema = LogicalSchema(
            member,
            TARGETS[member],
            {
                "status": FieldSpec(lambda value: type(value) is str),
                "submitted_at": FieldSpec(is_instant),
            },
        )
        codec = ValueCodec.bind(
            schema,
            types={"status": LogicalType.TEXT, "submitted_at": LogicalType.INSTANT},
            columns={
                "status": _text(binding, "status"),
                "submitted_at": _text(binding, "submitted_at"),
            },
            table=_text(binding, "table"),
        )
        resources.append(
            HandoffResource(member, schema, PROJECTION, codec, reader, _InstantDecoder())
        )
        proofs.append(
            inspect_unique_key(
                database,
                member,
                table=_text(binding, "table"),
                tenant_column=_text(binding, "tenant"),
                key_column=_text(binding, "key"),
            )
        )
    return HandoffBinding(tuple(resources), keys, tuple(proofs))


def _apply_grants(
    authority: AuthorityStore,
    spec: DomainSpec,
    members: Sequence[DefinitionKey],
    domain: str,
    contract: str,
    *,
    grant_new_member: bool,
) -> None:
    new_member = _new_member(domain)
    extra_field: str | None = None
    if contract != "baseline":
        extra_field = "review_note" if domain == "procurement_finance" else "hold_note"
    for member in members:
        if contract == "breaking" and member == new_member and not grant_new_member:
            continue
        identity = member.identity
        actions: list[tuple[str, str]] = [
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
        ]
        if extra_field is not None and identity == anchor_identity(domain):
            actions.append(("projection", extra_field))
        for operation, action in actions:
            authority.grant_permission(
                spec.subject,
                spec.tenant,
                operation,
                identity,
                action,
                spec.scope,
                actor="operator",
            )


def build_read_fixture(
    domain: str,
    layout: str,
    contract: str,
    root: Path,
    database: Path,
    *,
    grant_new_member: bool = True,
) -> ContractFixture:
    """Serve one exact contract pin over one already-migrated database file."""
    if contract not in CONTRACTS:
        raise ValueError(f"unknown contract: {contract}")
    spec = load_manifest().domain(domain)
    members = _members(domain, contract)
    composition = _composition(domain, contract)
    function = _view(domain, contract)
    root.mkdir(parents=True, exist_ok=True)
    authority = AuthorityStore(root / "authority.sqlite3")
    authority.initialize()
    authority.create_account(
        spec.subject, f"{spec.subject}@example.test", actor="operator", credential_hash="hash"
    )
    authority.create_tenant(spec.tenant, spec.label, actor="operator")
    authority.create_tenant(spec.other_tenant, f"{spec.label} other", actor="operator")
    authority.add_membership(spec.subject, spec.tenant, actor="operator")
    _apply_grants(authority, spec, members, domain, contract, grant_new_member=grant_new_member)
    authority.grant_permission(
        spec.subject,
        spec.tenant,
        "function",
        function.identity,
        "invoke",
        spec.scope,
        actor="operator",
    )

    registry = SessionRegistry(authority)
    ticket = registry.open(
        LoginIdentity(spec.subject, 1),
        tenant=spec.tenant,
        child=spec.child,
        channel=spec.channel,
    )
    extra_field = "review_note" if domain == "procurement_finance" else "hold_note"
    policy: dict[str, tuple[str, ...]] = {
        "projection": ("status", "submitted_at")
        + ((extra_field,) if contract != "baseline" else ()),
        "predicate": ("status", "submitted_at"),
        "order": ("submitted_at",),
    }
    # The anchor member carries the extra projection field; other members
    # declare the resource policy per member below.
    resources = tuple(
        HostReadResource(
            member,
            spec.read_permission,
            (spec.scope,),
            _OPERATIONS,
            policy
            if contract == "baseline" or member.identity == anchor_identity(domain)
            else {
                "projection": ("status", "submitted_at"),
                "predicate": ("status", "submitted_at"),
                "order": ("submitted_at",),
            },
        )
        for member in members
    )
    config = HostReadAuthority(
        resources,
        (),
        (HostFunctionGrant(function, f"{function.identity}.invoke", (spec.scope,)),),
    )

    exact = _exact_bindings(domain, layout, contract)
    session = f"contract-read:{domain}:{layout}:{contract}"
    storage_provider = SQLiteProvider(database, session, exact)
    key_registry = HostKeyRegistry(storage_provider, members)
    member_by_identity = {member.identity: member for member in members}
    for row in spec.rows:
        member = member_by_identity.get(row.member)
        if member is not None:
            key_registry.issue(KeyEntry(member, row.tenant or spec.tenant, row.key))
    if contract == "breaking":
        new_member = _new_member(domain)
        for key, _submitted in BREAKING_SEED[domain]:
            key_registry.issue(KeyEntry(new_member, spec.tenant, key))

    host = SetReadHost.bind(
        config,
        HostPolicyAuthority(registry),
        ticket,
        child=spec.child,
        channel=spec.channel,
        keys=key_registry,
    )

    linked = link(load(*_groups(domain, contract)))
    composition_pin = f"{spec.composition_pin}-{contract}"
    function_pin = f"{spec.function_pin}-{contract}"
    catalog = _Catalog(
        {
            composition_pin: pin_read_manifest(linked, composition),
            function_pin: pin_read_manifest(linked, function),
        }
    )
    deployment = _deployment(domain, layout, contract, members)
    connection = sqlite3.connect(database, isolation_level=None)
    driver = SQLiteSetReadDriver(
        database=database,
        connection=connection,
        binding=SQLiteSetReadBinding.seal(
            _table_bindings(domain, layout, contract, members, deployment),
            max_steps=1_000_000,
        ),
    )
    provider = _Provider(driver)
    query = PinnedSetReadQuery(
        host=host,
        reference=composition_pin,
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
    page_contract = FunctionPageContract(composition, PROJECTION, members, True)
    function_contract = bind_function_contract(
        linked, bound, {"cursor": cursor_codec}, page_contract
    )
    reads = FunctionSetReads(
        host=host,
        function=function,
        dependency=composition,
        permission=f"{function.identity}.invoke",
        function_reference=function_pin,
        set_reference=composition_pin,
        catalog=catalog,
        deployments=linked,
        deployment=deployment,
        provider=provider,
        page=page_contract,
        observer=_Observer(),
    )

    exact_reader = _CountingExactReader(SQLiteExactReader(storage_provider))
    handoff = SetReadHandoff(
        host,
        _handoff_binding(domain, layout, contract, members, database, exact_reader, key_registry),
    )

    fixture = ContractFixture(
        domain=domain,
        layout=layout,
        contract=contract,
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
        exact_reader=exact_reader,
        query=query,
        reads=reads,
        handoff=handoff,
        connection=connection,
        composition_pin=composition_pin,
        function_pin=function_pin,
        _composition=composition,
        _function=function,
        _members=members,
        _spec=spec,
    )
    return fixture


__all__ = [
    "BREAKING_SEED",
    "CONTRACTS",
    "ContractFixture",
    "build_read_fixture",
]
