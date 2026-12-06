"""Focused behavior tests for governed reads inside a Function call."""

from __future__ import annotations

# pyright: reportPrivateUsage=false
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import pytest

from codology import (
    DefinitionKey,
    FunctionReadRejected,
    FunctionReads,
    FunctionReadSession,
    LinkTraversalLimits,
    LogicalType,
    ModuleDeclarations,
    OrderBy,
    Principal,
    QueryPolicy,
    ReadGrant,
    Snapshot,
    link,
    load,
    query,
    snapshot,
)
from codology.adapters.sqlite.link_routes import SQLiteLinkRouteAdapter
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.value_codec import FieldCodec
from codology.declarations import Action, Function, Module, ObjectRef
from codology.host.read.function_call import (
    FunctionCallDenied,
    FunctionContext,
    FunctionRefSpec,
    FunctionResult,
    bind_function,
    bind_function_contract,
    call_function,
)
from codology.model.linking import LinkedDeclarations
from codology.read.link_graph import BoundLinkGraph
from conformance.link_routes import (
    ROUTE_BINDINGS,
    ROUTE_MIDDLE_KEY,
    ROUTE_SCOPE,
    ROUTE_SESSION,
    ROUTE_SOURCE_KEY,
    ROUTE_TARGET_KEY,
    ROUTE_TENANT,
    RouteMiddle,
    RouteMiddleModule,
    RouteObserver,
    RouteSource,
    RouteSourceModule,
    RouteTarget,
    RouteTargetModule,
    build_route_database,
    route_declarations,
)
from conformance.links import prove_link_mapping

ROUTE_SUMMARY_KEY = DefinitionKey("conformance.route_summary", "1.0.0")
UNDECLARED_QUERY_KEY = DefinitionKey("conformance.undeclared_query", "1.0.0")
UNDECLARED_ROUTE_KEY = DefinitionKey("conformance.undeclared_route", "1.0.0")
RESOLVE_FIELDS_KEY = DefinitionKey("conformance.resolve_fields", "1.0.0")
ROUTE_ONLY_KEY = DefinitionKey("conformance.route_only", "1.0.0")
FAILING_READ_KEY = DefinitionKey("conformance.failing_read", "1.0.0")
CANCELLING_READ_KEY = DefinitionKey("conformance.cancelling_read", "1.0.0")
FUNCTION_PERMISSION = "conformance.function_read.invoke"
_DEFINITIONS = (ROUTE_SOURCE_KEY, ROUTE_MIDDLE_KEY, ROUTE_TARGET_KEY)


def _read_permission(definition: DefinitionKey) -> str:
    return f"{definition.identity}.read"


class RouteSummary(Function):
    """Derived result from a real query, an issued ref and a two-hop route."""

    identity = ROUTE_SUMMARY_KEY.identity
    version = ROUTE_SUMMARY_KEY.version
    permission = FUNCTION_PERMISSION
    reads = (RouteSource, RouteMiddle, RouteTarget)
    result = int

    def handler(self, ctx: FunctionContext) -> int:
        page = ctx.query(RouteTarget, order=OrderBy("rank"))
        ranks = sum(cast(int, row.values["rank"]) for row in page.rows)
        resolved = ctx.resolve(page.rows[0].as_ref())
        assert resolved is not None
        route = ctx.traverse(
            source=ROUTE_SOURCE_KEY,
            links=("children", "target"),
            target_type=RouteTarget,
        )
        return ranks + cast(int, resolved.values["rank"]) + len(route.rows)


class UndeclaredQuery(Function):
    identity = UNDECLARED_QUERY_KEY.identity
    version = UNDECLARED_QUERY_KEY.version
    permission = FUNCTION_PERMISSION
    reads = (RouteTarget,)
    result = int

    def handler(self, ctx: FunctionContext) -> int:
        ctx.query(RouteSource, order=OrderBy("label"))
        return 0


class UndeclaredRoute(Function):
    identity = UNDECLARED_ROUTE_KEY.identity
    version = UNDECLARED_ROUTE_KEY.version
    permission = FUNCTION_PERMISSION
    reads = (RouteTarget,)
    result = int

    def handler(self, ctx: FunctionContext) -> int:
        ctx.traverse(
            source=ROUTE_SOURCE_KEY,
            links=("children", "target"),
            target_type=RouteTarget,
        )
        return 0


class RouteOnly(Function):
    identity = ROUTE_ONLY_KEY.identity
    version = ROUTE_ONLY_KEY.version
    permission = FUNCTION_PERMISSION
    reads = (RouteSource, RouteMiddle, RouteTarget)
    result = int

    def handler(self, ctx: FunctionContext) -> int:
        route = ctx.traverse(
            source=ROUTE_SOURCE_KEY,
            links=("children", "target"),
            target_type=RouteTarget,
        )
        return len(route.rows)


class ResolveFields(Function):
    identity = RESOLVE_FIELDS_KEY.identity
    version = RESOLVE_FIELDS_KEY.version
    permission = FUNCTION_PERMISSION
    target: ObjectRef[RouteTarget]
    reads = (RouteTarget,)
    result = int

    def handler(self, ctx: FunctionContext, target: RouteTarget) -> int:
        row = ctx.resolve(target)
        return 0 if row is None else int("rank" in row.values)


class FailingRead(Function):
    identity = FAILING_READ_KEY.identity
    version = FAILING_READ_KEY.version
    permission = FUNCTION_PERMISSION
    reads = (RouteTarget,)
    result = int

    def handler(self, ctx: FunctionContext) -> int:
        ctx.query(RouteTarget, order=OrderBy("rank"))
        raise RuntimeError("SECRET_HANDLER_CANARY")


class CancellingRead(Function):
    identity = CANCELLING_READ_KEY.identity
    version = CANCELLING_READ_KEY.version
    permission = FUNCTION_PERMISSION
    reads = (RouteTarget,)
    result = int

    def handler(self, ctx: FunctionContext) -> int:
        ctx.query(RouteTarget, order=OrderBy("rank"))
        raise KeyboardInterrupt


_PROBES = (
    RouteSummary,
    UndeclaredQuery,
    UndeclaredRoute,
    RouteOnly,
    ResolveFields,
    FailingRead,
    CancellingRead,
)


class FunctionReadModule(Module):
    identity = "conformance.function_read"
    version = "1.0.0"
    exports = _PROBES


@dataclass
class _Authority:
    """Mutable live authority so a test can revoke between two reads."""

    grants: dict[DefinitionKey, ReadGrant]
    policies: dict[DefinitionKey, QueryPolicy]
    denied_definitions: frozenset[DefinitionKey] = frozenset()
    denied_links: frozenset[tuple[DefinitionKey, str, DefinitionKey]] = frozenset()
    unavailable: bool = False
    grant_calls: list[DefinitionKey] = field(default_factory=list[DefinitionKey])

    def _check(self) -> None:
        if self.unavailable:
            raise RuntimeError("the authority source is unavailable")

    def read_grant(self, definition: DefinitionKey) -> ReadGrant | None:
        self._check()
        self.grant_calls.append(definition)
        return self.grants.get(definition)

    def query_policy(self, definition: DefinitionKey) -> QueryPolicy | None:
        self._check()
        return self.policies.get(definition)

    def permits_definition(self, definition: DefinitionKey) -> bool:
        self._check()
        return definition not in self.denied_definitions

    def permits_link(self, source: DefinitionKey, name: str, target: DefinitionKey) -> bool:
        self._check()
        return (source, name, target) not in self.denied_links


@dataclass
class _Lifecycle:
    events: list[tuple[str, str]] = field(default_factory=list[tuple[str, str]])

    def session_opened(self, function: DefinitionKey) -> None:
        self.events.append(("opened", function.identity))

    def session_closed(self, function: DefinitionKey, outcome: str) -> None:
        self.events.append(("closed", outcome))


@dataclass
class _Setup:
    provider: SQLiteProvider
    adapter: SQLiteLinkRouteAdapter
    graph: BoundLinkGraph
    linked: LinkedDeclarations
    published: Snapshot
    principal: Principal
    authority: _Authority
    lifecycle: _Lifecycle
    observer: RouteObserver


def _target_policy(principal: Principal, *, projection: frozenset[str]) -> QueryPolicy:
    return QueryPolicy(
        definition=ROUTE_TARGET_KEY,
        principal=principal.identity,
        tenant=principal.tenant,
        operations=frozenset({"projection", "predicate", "order", "cursor", "count"}),
        fields={
            "projection": projection,
            "predicate": frozenset({"label", "rank"}),
            "order": frozenset({"rank", "label"}),
        },
        revision="route-target-policy",
    )


def _setup(tmp_path: Path) -> _Setup:
    database = build_route_database(tmp_path / "function-read.sqlite3")
    proof = prove_link_mapping(route_declarations(), ROUTE_BINDINGS, database)
    provider = SQLiteProvider(database, ROUTE_SESSION, ROUTE_BINDINGS)
    adapter = SQLiteLinkRouteAdapter(provider, proof)
    linked = link(
        load(
            ModuleDeclarations(RouteSourceModule, (RouteSource,)),
            ModuleDeclarations(RouteMiddleModule, (RouteMiddle,)),
            ModuleDeclarations(RouteTargetModule, (RouteTarget,)),
            ModuleDeclarations(FunctionReadModule, _PROBES),
        )
    )
    permissions = frozenset(
        {FUNCTION_PERMISSION, *(_read_permission(definition) for definition in _DEFINITIONS)}
    )
    principal = Principal("function-reader", ROUTE_TENANT, permissions)
    grants = {
        definition: ReadGrant(
            principal.identity,
            definition,
            principal.tenant,
            (ROUTE_SCOPE,),
            _read_permission(definition),
        )
        for definition in _DEFINITIONS
    }
    policies = {
        definition: QueryPolicy(
            definition=definition,
            principal=principal.identity,
            tenant=principal.tenant,
            operations=frozenset({"projection"}),
            fields={"projection": frozenset()},
            revision=f"route-policy-{definition.identity}",
        )
        for definition in (ROUTE_SOURCE_KEY, ROUTE_MIDDLE_KEY)
    }
    policies[ROUTE_TARGET_KEY] = _target_policy(
        principal, projection=frozenset({"label", "rank", "effective"})
    )
    return _Setup(
        provider,
        adapter,
        proof.graph,
        linked,
        snapshot(linked),
        principal,
        _Authority(grants, policies),
        _Lifecycle(),
        RouteObserver(database),
    )


def _reads(setup: _Setup) -> FunctionReads:
    return FunctionReads(
        provider=setup.provider,
        authority=setup.authority,
        graph=setup.graph,
        adapter=setup.adapter,
        limits=LinkTraversalLimits(2, 64, 16, 100_000, 10),
        observer=setup.lifecycle,
    )


def _int_codec(name: str) -> FieldCodec:
    return FieldCodec(name, LogicalType.INTEGER, lambda value: type(value) is int, True, False)


def _call(
    setup: _Setup,
    key: DefinitionKey,
    *,
    parameters: dict[str, object] | None = None,
    reads: FunctionReads | None = None,
) -> FunctionResult[object]:
    entry = setup.linked.definitions[key.identity]
    declaration = entry.definition.declaration
    parameter_specs = {
        name: (FunctionRefSpec(ROUTE_TARGET_KEY) if name == "target" else _int_codec(name))
        for name in declaration.properties
    }
    bound = bind_function(setup.published, key)
    contract = bind_function_contract(setup.linked, bound, parameter_specs, _int_codec("result"))
    return call_function(
        published=setup.published,
        bound=bound,
        linked=setup.linked,
        principal=setup.principal,
        contract=contract,
        parameters=parameters or {},
        reads=reads,
    )


def _issued_ref(setup: _Setup, *, projection: frozenset[str] | None = None) -> object:
    policy = _target_policy(
        setup.principal,
        projection=frozenset({"label", "rank"}) if projection is None else projection,
    )
    grant = setup.authority.grants[ROUTE_TARGET_KEY]
    page = query(
        provider=setup.provider,
        principal=setup.principal,
        grant=grant,
        from_=ROUTE_TARGET_KEY,
        target=RouteTarget,
        order=OrderBy("rank"),
        policy=policy,
    )
    return page.rows[0].as_ref()


def test_function_reads_query_ref_and_route_and_returns_derived_result(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    before = setup.observer.snapshot()

    outcome = _call(setup, ROUTE_SUMMARY_KEY, reads=_reads(setup))

    assert outcome.value == 6  # ranks 1+2, resolved first rank 1, two route targets
    assert setup.lifecycle.events == [
        ("opened", ROUTE_SUMMARY_KEY.identity),
        ("closed", "completed"),
    ]
    assert setup.observer.snapshot() == before


def test_missing_grant_denies_the_read_and_leaves_no_side_effect(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    del setup.authority.grants[ROUTE_MIDDLE_KEY]
    before = setup.observer.snapshot()

    with pytest.raises(FunctionCallDenied) as denied:
        _call(setup, ROUTE_SUMMARY_KEY, reads=_reads(setup))

    assert "SECRET" not in str(denied.value)
    assert setup.lifecycle.events[-1] == ("closed", "error")
    assert setup.authority.grant_calls[-1] == ROUTE_MIDDLE_KEY
    assert setup.observer.snapshot() == before


def test_cross_tenant_grant_and_unavailable_authority_fail_closed(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    before = setup.observer.snapshot()
    setup.authority.grants[ROUTE_TARGET_KEY] = ReadGrant(
        setup.principal.identity,
        ROUTE_TARGET_KEY,
        "tenant-other",
        (ROUTE_SCOPE,),
        _read_permission(ROUTE_TARGET_KEY),
    )
    with pytest.raises(FunctionCallDenied):
        _call(setup, ROUTE_SUMMARY_KEY, reads=_reads(setup))
    assert setup.lifecycle.events[-1] == ("closed", "error")

    setup.authority.unavailable = True
    with pytest.raises(FunctionCallDenied):
        _call(setup, ROUTE_SUMMARY_KEY, reads=_reads(setup))
    assert setup.lifecycle.events[-1] == ("closed", "error")
    assert setup.observer.snapshot() == before


def test_edge_authority_and_missing_hop_policy_block_the_route(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    before = setup.observer.snapshot()
    setup.authority.denied_links = frozenset({(ROUTE_SOURCE_KEY, "children", ROUTE_MIDDLE_KEY)})
    with pytest.raises(FunctionCallDenied):
        _call(setup, ROUTE_ONLY_KEY, reads=_reads(setup))

    setup.authority.denied_links = frozenset()
    del setup.authority.policies[ROUTE_MIDDLE_KEY]
    with pytest.raises(FunctionCallDenied):
        _call(setup, ROUTE_ONLY_KEY, reads=_reads(setup))

    setup.authority.policies[ROUTE_MIDDLE_KEY] = QueryPolicy(
        definition=ROUTE_MIDDLE_KEY,
        principal=setup.principal.identity,
        tenant=setup.principal.tenant,
        operations=frozenset({"projection"}),
        fields={"projection": frozenset()},
        revision="route-policy-middle",
    )
    setup.authority.unavailable = True
    with pytest.raises(FunctionCallDenied):
        _call(setup, ROUTE_ONLY_KEY, reads=_reads(setup))

    assert setup.observer.snapshot() == before


def test_only_declared_dependencies_are_readable(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    before = setup.observer.snapshot()
    setup.authority.grant_calls.clear()

    with pytest.raises(FunctionCallDenied):
        _call(setup, UNDECLARED_QUERY_KEY, reads=_reads(setup))
    with pytest.raises(FunctionCallDenied):
        _call(setup, UNDECLARED_ROUTE_KEY, reads=_reads(setup))

    assert ROUTE_SOURCE_KEY not in setup.authority.grant_calls
    assert setup.observer.snapshot() == before


def test_resolve_uses_the_issued_ref_and_the_current_field_policy(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    ref = _issued_ref(setup)
    allowed = _call(setup, RESOLVE_FIELDS_KEY, parameters={"target": ref}, reads=_reads(setup))
    assert allowed.value == 1

    hidden = _target_policy(setup.principal, projection=frozenset({"label"}))
    setup.authority.policies[ROUTE_TARGET_KEY] = hidden
    filtered = _call(setup, RESOLVE_FIELDS_KEY, parameters={"target": ref}, reads=_reads(setup))
    assert filtered.value == 0


def test_revocation_between_two_reads_is_observed(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    original = setup.authority.read_grant

    def revoke_after_first(definition: DefinitionKey) -> ReadGrant | None:
        grant = original(definition)
        setup.authority.grants.pop(ROUTE_TARGET_KEY, None)
        return grant

    setup.authority.read_grant = revoke_after_first  # type: ignore[method-assign]

    with pytest.raises(FunctionCallDenied):
        _call(setup, ROUTE_SUMMARY_KEY, reads=_reads(setup))


def test_handler_error_and_cancellation_close_the_session_without_side_effect(
    tmp_path: Path,
) -> None:
    setup = _setup(tmp_path)
    before = setup.observer.snapshot()

    with pytest.raises(FunctionCallDenied) as denied:
        _call(setup, FAILING_READ_KEY, reads=_reads(setup))
    assert "SECRET_HANDLER_CANARY" not in str(denied.value)
    assert setup.lifecycle.events[-1] == ("closed", "error")
    assert setup.observer.snapshot() == before

    with pytest.raises(KeyboardInterrupt):
        _call(setup, CANCELLING_READ_KEY, reads=_reads(setup))
    assert setup.lifecycle.events[-1] == ("closed", "cancelled")
    assert setup.observer.snapshot() == before


def test_context_is_a_narrow_read_surface_without_write_or_action_ports(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    session = FunctionReadSession(
        _reads(setup),
        setup.principal,
        (ROUTE_TARGET_KEY,),
        function=ROUTE_SUMMARY_KEY,
    )
    try:
        context = FunctionContext(setup.principal, (ROUTE_TARGET_KEY,), session)
        for forbidden in (
            "uow",
            "call",
            "provider",
            "writes",
            "require",
            "grants",
            "adapter",
            "graph",
            "connection",
            "begin",
            "ledger",
            "enqueue_effect",
            "approve",
        ):
            assert not hasattr(context, forbidden)
        for read in ("query", "resolve", "traverse"):
            assert callable(getattr(context, read))
        for name in ("uow", "call", "provider", "writes", "require", "grants", "adapter"):
            assert not hasattr(session, name)
        assert not issubclass(RouteSummary, Action)
        assert not any(
            name in call_function.__code__.co_varnames
            for name in ("provider", "request_key", "ledger", "action")
        )
    finally:
        session.close()
    assert session.closed
    with pytest.raises(FunctionReadRejected):
        session.resolve(_issued_ref(setup))
