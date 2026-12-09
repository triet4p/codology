"""Real SQLite consumer calls for filtered, paged and typed Link-route results."""

# pyright: reportPrivateUsage=false
from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import cast

import pytest

from codology import (
    AllOf,
    BoundAction,
    Capability,
    Comparison,
    Deployment,
    Enlistment,
    InvalidCursor,
    LinkedDeclarations,
    LinkRoutePage,
    LinkTraversalLimits,
    LinkTraversalRejected,
    ModuleDeclarations,
    OrderBy,
    Principal,
    Provider,
    QueryPolicy,
    ReadDenied,
    ReadGrant,
    RouteValueCodec,
    UnsupportedSecureQuery,
    bind_action,
    is_issued_ref,
    link,
    link_route_aggregate,
    load,
    query_link_route,
    snapshot,
)
from codology.actions.engine import HandlerCtx, ResolvedObject, invoke
from codology.actions.results import ActionResult
from codology.adapters.sqlite.link_execution import LinkMappingProof
from codology.adapters.sqlite.link_routes import SQLiteLinkRouteAdapter
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.declarations import Action, Module, ObjectRef
from codology.model.snapshot import DefinitionKey
from codology.read.link_plan import LinkRoutePlan, plan_link_route
from conformance.link_routes import (
    ROUTE_BINDINGS,
    ROUTE_MIDDLE_KEY,
    ROUTE_SCOPE,
    ROUTE_SESSION,
    ROUTE_SOURCE_KEY,
    ROUTE_TARGET_KEY,
    ROUTE_TENANT,
    RouteObserver,
    RouteTarget,
    build_route_database,
    route_declarations,
    route_target_codec,
)
from conformance.links import prove_link_mapping
from tests.test_link_traversal import _Authority, _FetchSpy, _Measurements

ROUTE_INSPECT_KEY = DefinitionKey("conformance.route_inspect", "1.0.0")
ROUTE_INSPECT_PERMISSION = "conformance.route_inspect.invoke"


class InspectRouteTarget(Action):
    """Declared guarded Action that consumes a route-issued typed ref."""

    identity = ROUTE_INSPECT_KEY.identity
    version = ROUTE_INSPECT_KEY.version
    target: ObjectRef[RouteTarget]
    reads = (RouteTarget,)
    writes = (RouteTarget,)
    permission = ROUTE_INSPECT_PERMISSION

    def handler(self, ctx: HandlerCtx, target: RouteTarget) -> None:
        resolved = cast(ResolvedObject[RouteTarget], target)
        ctx.require(resolved.key in ("C-1", "C-2"), reason="unexpected_target")
        ctx.require(type(resolved.values.get("label")) is str, reason="untyped_target")
        ctx.uow.register_mutation(
            target,
            label=resolved.values["label"],
            expectedVersion=resolved.version,
        )


class RouteInvokeModule(Module):
    identity = "conformance.route_invoke"
    version = "1.0.0"
    exports = (RouteTarget, InspectRouteTarget)


def _route_action_graph() -> LinkedDeclarations:
    return link(load(ModuleDeclarations(RouteInvokeModule, (RouteTarget, InspectRouteTarget))))


def _bound_route_action() -> BoundAction:
    deployment = Deployment(
        providers=(Provider("route-db", "sqlite", frozenset({Capability.ATOMIC_TRANSACTION})),),
        enlistments=(Enlistment(ROUTE_TARGET_KEY.identity, "route-db", ROUTE_SESSION),),
        delegations=(),
    )
    return bind_action(snapshot(_route_action_graph()), deployment, ROUTE_INSPECT_KEY)


@dataclass
class _Setup:
    database: Path
    proof: LinkMappingProof
    provider: _FetchSpy
    adapter: SQLiteLinkRouteAdapter
    plan: LinkRoutePlan
    principal: Principal
    grants: dict[DefinitionKey, ReadGrant]
    policies: dict[DefinitionKey, QueryPolicy]
    fingerprint: str
    observer: RouteObserver


def _setup(tmp_path: Path) -> _Setup:
    database = build_route_database(tmp_path / "route-query.sqlite3")
    proof = prove_link_mapping(route_declarations(), ROUTE_BINDINGS, database)
    provider = _FetchSpy(database)
    adapter = SQLiteLinkRouteAdapter(provider, proof)
    first = next(edge for edge in proof.graph.outgoing(ROUTE_SOURCE_KEY) if edge.name == "children")
    second = next(edge for edge in proof.graph.outgoing(ROUTE_MIDDLE_KEY) if edge.name == "target")
    authority = _Authority()
    plan = plan_link_route(
        proof.graph,
        ROUTE_SOURCE_KEY,
        (first, second),
        authority=authority,
        capabilities=adapter,
        max_hops=2,
    )
    permissions = frozenset(
        f"{definition.identity}.read"
        for definition in (ROUTE_SOURCE_KEY, ROUTE_MIDDLE_KEY, ROUTE_TARGET_KEY)
    )
    principal = Principal("route-reader", ROUTE_TENANT, permissions)
    definitions = (ROUTE_SOURCE_KEY, ROUTE_MIDDLE_KEY, ROUTE_TARGET_KEY)
    grants = {
        definition: ReadGrant(
            principal.identity,
            definition,
            principal.tenant,
            (ROUTE_SCOPE,),
            f"{definition.identity}.read",
        )
        for definition in definitions
    }
    target_operations = frozenset({"projection", "predicate", "order", "cursor", "count"})
    policies = {
        definition: QueryPolicy(
            definition=definition,
            principal=principal.identity,
            tenant=principal.tenant,
            operations=(
                target_operations if definition == ROUTE_TARGET_KEY else frozenset({"projection"})
            ),
            fields=(
                {
                    "projection": frozenset({"label", "rank", "effective"}),
                    "predicate": frozenset({"label", "rank", "effective"}),
                    "order": frozenset({"label", "rank", "effective"}),
                }
                if definition == ROUTE_TARGET_KEY
                else {"projection": frozenset()}
            ),
            revision=f"query-policy-{definition.identity}",
        )
        for definition in definitions
    }
    return _Setup(
        database,
        proof,
        provider,
        adapter,
        plan,
        principal,
        grants,
        policies,
        proof.ddl_digest,
        RouteObserver(database),
    )


def _query(
    setup: _Setup,
    *,
    authority: _Authority | None = None,
    grants: Mapping[DefinitionKey, ReadGrant] | None = None,
    policies: Mapping[DefinitionKey, QueryPolicy] | None = None,
    plan: LinkRoutePlan | None = None,
    fingerprint: str | None = None,
    measurements: _Measurements | None = None,
    predicate: Comparison | AllOf | None = None,
    order: OrderBy | None = None,
    cursor: str | None = None,
    limit: int = 20,
    count_requested: bool = False,
    filter_node: DefinitionKey | None = None,
    codec: RouteValueCodec | None = None,
) -> LinkRoutePage[RouteTarget]:
    return query_link_route(
        adapter=setup.adapter,
        plan=plan if plan is not None else setup.plan,
        principal=setup.principal,
        grants=grants if grants is not None else setup.grants,
        policies=policies if policies is not None else setup.policies,
        target_type=RouteTarget,
        authority=authority if authority is not None else _Authority(),
        limits=LinkTraversalLimits(2, 64, 16, 100_000, 10),
        mapping_fingerprint=fingerprint if fingerprint is not None else setup.fingerprint,
        observer=measurements,
        predicate=predicate,
        order=order,
        cursor=cursor,
        limit=limit,
        count_requested=count_requested,
        filter_node=filter_node,
        codec=codec,
    )


def test_paged_route_returns_distinct_targets_count_and_stable_keyset(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    before = setup.observer.snapshot()
    measurements = _Measurements([])

    first = _query(
        setup,
        order=OrderBy("rank", "asc"),
        limit=1,
        count_requested=True,
        measurements=measurements,
    )
    second = _query(
        setup,
        order=OrderBy("rank", "asc"),
        limit=1,
        count_requested=True,
        cursor=first.next_cursor,
        measurements=measurements,
    )

    assert tuple(row.key for row in first.rows) == ("C-2",)
    assert tuple(row.key for row in second.rows) == ("C-1",)
    assert first.count == 2 and second.count == 2
    assert first.next_cursor and second.next_cursor is None
    assert tuple(row.values["rank"] for row in (*first.rows, *second.rows)) == (1, 2)
    assert setup.provider.fetch_calls == 0
    assert setup.observer.snapshot() == before
    assert len(measurements.entries) == 2
    assert all(entry.read_statements == 1 and entry.rows == 2 for entry in measurements.entries)


def test_fan_in_paths_do_not_inflate_count_or_result_rows(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    page = _query(setup, count_requested=True)

    assert tuple(row.key for row in page.rows) == ("C-1", "C-2")
    assert page.count == 2
    assert len({(row.definition, row.key) for row in page.rows}) == 2
    assert page.next_cursor is None


def test_typed_target_predicate_and_order_use_the_exact_codec(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    codec = route_target_codec()

    later = _query(
        setup,
        predicate=Comparison("effective", ">", date(2023, 12, 15)),
        codec=codec,
        count_requested=True,
    )
    ranked = _query(
        setup,
        predicate=AllOf((Comparison("rank", "==", 2), Comparison("label", "!=", "no-match"))),
        order=OrderBy("rank", "desc"),
        codec=codec,
    )
    assert tuple(row.key for row in later.rows) == ("C-1",)
    assert later.count == 1
    assert tuple(row.key for row in ranked.rows) == ("C-1",)
    assert ranked.rows[0].values["effective"] == date(2024, 1, 10)

    with pytest.raises(UnsupportedSecureQuery):
        _query(setup, predicate=Comparison("rank", "==", "2"), codec=codec)
    with pytest.raises(UnsupportedSecureQuery):
        _query(setup, predicate=Comparison("effective", ">", date(2024, 1, 1)))
    assert setup.provider.fetch_calls == 0


def test_filter_node_must_be_the_route_target(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    measurements = _Measurements([])
    with pytest.raises(UnsupportedSecureQuery):
        _query(
            setup,
            filter_node=ROUTE_MIDDLE_KEY,
            measurements=measurements,
        )
    assert measurements.entries == []
    assert setup.provider.fetch_calls == 0


def test_predicate_and_order_need_live_policy_operations(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    target = setup.policies[ROUTE_TARGET_KEY]
    no_predicate = dict(setup.policies)
    no_predicate[ROUTE_TARGET_KEY] = replace(
        target, operations=frozenset({"projection", "order", "cursor", "count"})
    )
    with pytest.raises(ReadDenied):
        _query(setup, policies=no_predicate, predicate=Comparison("rank", "==", 2))

    no_order = dict(setup.policies)
    no_order[ROUTE_TARGET_KEY] = replace(
        target, operations=frozenset({"projection", "predicate", "cursor", "count"})
    )
    with pytest.raises(ReadDenied):
        _query(setup, policies=no_order, order=OrderBy("rank", "asc"))

    narrow_projection = dict(setup.policies)
    narrow_projection[ROUTE_TARGET_KEY] = replace(
        target,
        fields={"projection": frozenset({"label"}), "order": frozenset({"rank"})},
    )
    with pytest.raises(UnsupportedSecureQuery):
        _query(setup, policies=narrow_projection, order=OrderBy("rank", "asc"))
    assert setup.provider.fetch_calls == 0


def test_cursor_invalidates_when_query_shape_changes(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    page = _query(setup, order=OrderBy("rank", "asc"), limit=1, count_requested=True)
    cursor = page.next_cursor
    assert cursor is not None
    measurements = _Measurements([])

    with pytest.raises(InvalidCursor):
        _query(setup, order=OrderBy("rank", "desc"), cursor=cursor, measurements=measurements)
    with pytest.raises(InvalidCursor):
        _query(
            setup,
            predicate=Comparison("rank", "==", 2),
            cursor=cursor,
            measurements=measurements,
        )
    with pytest.raises(InvalidCursor):
        _query(setup, limit=2, cursor=cursor, measurements=measurements)
    with pytest.raises(InvalidCursor):
        _query(setup, count_requested=False, cursor=cursor, measurements=measurements)
    assert measurements.entries == []
    assert setup.provider.fetch_calls == 0  # the route adapter never uses legacy query


def test_cursor_invalidates_when_target_codec_changes(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    codec = route_target_codec()
    page = _query(setup, codec=codec, order=OrderBy("rank", "asc"), limit=1, count_requested=True)
    cursor = page.next_cursor
    assert cursor is not None
    field, column = next(iter(codec.columns.items()))
    changed_codec = replace(codec, columns={**codec.columns, field: f"{column}_alternate"})
    with pytest.raises(InvalidCursor):
        _query(setup, codec=changed_codec, cursor=cursor)


def test_cursor_invalidates_on_grant_policy_route_and_mapping_changes(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    cursor = _query(setup, order=OrderBy("rank", "asc"), limit=1, count_requested=True).next_cursor
    assert cursor is not None

    other_scope = dict(setup.grants)
    other_scope[ROUTE_TARGET_KEY] = replace(setup.grants[ROUTE_TARGET_KEY], scopes=("scope-other",))
    with pytest.raises(InvalidCursor):
        _query(setup, grants=other_scope, cursor=cursor)

    other_permission = dict(setup.grants)
    other_permission[ROUTE_TARGET_KEY] = replace(
        setup.grants[ROUTE_TARGET_KEY], permission="conformance.route_target.revoked"
    )
    with pytest.raises(InvalidCursor):
        _query(setup, grants=other_permission, cursor=cursor)

    revised = dict(setup.policies)
    revised[ROUTE_TARGET_KEY] = replace(
        setup.policies[ROUTE_TARGET_KEY], revision="query-policy-revoked"
    )
    with pytest.raises(InvalidCursor):
        _query(setup, policies=revised, cursor=cursor)

    with pytest.raises(InvalidCursor):
        _query(setup, fingerprint="different-mapping", cursor=cursor)

    one_hop = plan_link_route(
        setup.proof.graph,
        ROUTE_MIDDLE_KEY,
        (
            next(
                edge
                for edge in setup.proof.graph.outgoing(ROUTE_MIDDLE_KEY)
                if edge.name == "target"
            ),
        ),
        authority=_Authority(),
        capabilities=setup.adapter,
        max_hops=2,
    )
    with pytest.raises(InvalidCursor):
        _query(setup, plan=one_hop, cursor=cursor)


def test_page_after_schema_drift_and_intermediate_revocation_do_not_leak(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    cursor = _query(setup, order=OrderBy("rank", "asc"), limit=1, count_requested=True).next_cursor
    assert cursor is not None
    before = setup.observer.snapshot()

    with closing(sqlite3.connect(setup.database)) as connection:
        connection.execute("ALTER TABLE route_targets ADD COLUMN drift TEXT")
        connection.commit()
    with pytest.raises(LinkTraversalRejected):
        _query(setup, cursor=cursor, order=OrderBy("rank", "asc"), limit=1, count_requested=True)
    assert all(
        setup.observer.snapshot()[table] == before[table]
        for table in ("route_sources", "route_middles", "request_ledger", "outbox")
    )

    with closing(sqlite3.connect(setup.database)) as connection:
        connection.execute("ALTER TABLE route_targets DROP COLUMN drift")
        connection.commit()
    before_revocation = setup.observer.snapshot()
    with pytest.raises(LinkTraversalRejected) as raised:
        _query(
            setup,
            authority=_Authority(denied_definitions=frozenset({ROUTE_MIDDLE_KEY})),
            order=OrderBy("rank", "asc"),
            limit=1,
            count_requested=True,
        )
    assert "C-1" not in str(raised.value)
    assert "shared-target" not in str(raised.value)
    assert setup.observer.snapshot() == before_revocation


def test_typed_destination_ref_resolves_only_under_live_grant(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    page = _query(setup, predicate=Comparison("label", "==", "shared-target"))
    row = page.rows[0]
    ref = row.as_ref()
    assert row.definition == ROUTE_TARGET_KEY and is_issued_ref(ref)
    assert ref.definition == ROUTE_TARGET_KEY and ref.instance_version == 1

    resolved = setup.provider.resolve(ref, setup.grants[ROUTE_TARGET_KEY])
    assert resolved is not None
    assert (resolved.key, resolved.instance_version) == ("C-1", 1)
    assert resolved.values["label"] == "shared-target"

    revoked = replace(setup.grants[ROUTE_TARGET_KEY], scopes=("scope-other",))
    assert setup.provider.resolve(ref, revoked) is None
    other_tenant = replace(setup.grants[ROUTE_TARGET_KEY], tenant="other-tenant")
    assert setup.provider.resolve(ref, other_tenant) is None
    assert not is_issued_ref(replace(ref, key="C-2"))


def test_route_aggregate_counts_the_filtered_authorized_set(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    codec = route_target_codec()
    count = link_route_aggregate(
        operation="count",
        adapter=setup.adapter,
        plan=setup.plan,
        principal=setup.principal,
        grants=setup.grants,
        policies=setup.policies,
        target_type=RouteTarget,
        authority=_Authority(),
        limits=LinkTraversalLimits(2, 64, 16, 100_000, 10),
        mapping_fingerprint=setup.fingerprint,
        predicate=Comparison("rank", ">", 1),
        codec=codec,
    )
    assert count == 1
    with pytest.raises(UnsupportedSecureQuery):
        link_route_aggregate(
            operation="sum",
            adapter=setup.adapter,
            plan=setup.plan,
            principal=setup.principal,
            grants=setup.grants,
            policies=setup.policies,
            target_type=RouteTarget,
            authority=_Authority(),
            limits=LinkTraversalLimits(2, 64, 16, 100_000, 10),
            mapping_fingerprint=setup.fingerprint,
        )
    assert setup.provider.fetch_calls == 0


def test_route_query_never_falls_back_to_legacy_query(tmp_path: Path) -> None:
    assert issubclass(_FetchSpy, SQLiteProvider)
    setup = _setup(tmp_path)
    measurements = _Measurements([])
    page = _query(
        setup,
        predicate=Comparison("label", "==", "does-not-exist"),
        count_requested=True,
        measurements=measurements,
    )
    assert page.rows == () and page.count == 0
    assert setup.provider.fetch_calls == 0
    assert len(measurements.entries) == 1
    assert measurements.entries[0].read_statements == 1


def _invoke_route(
    setup: _Setup,
    ref: object,
    grants: Mapping[DefinitionKey, ReadGrant],
    *,
    permission: bool = True,
) -> ActionResult:
    permissions = set(setup.principal.permissions)
    if permission:
        permissions.add(ROUTE_INSPECT_PERMISSION)
    else:
        permissions.discard(ROUTE_INSPECT_PERMISSION)
    principal = Principal(setup.principal.identity, setup.principal.tenant, frozenset(permissions))
    return invoke(
        linked=_route_action_graph(),
        action=ROUTE_INSPECT_KEY,
        bound=_bound_route_action(),
        provider=setup.provider,
        principal=principal,
        grants=grants,
        parameters={"target": ref},
    )


def test_destination_ref_invokes_declared_action_under_live_authority(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    before = setup.observer.snapshot()
    measurements = _Measurements([])
    page = _query(
        setup,
        predicate=Comparison("label", "==", "shared-target"),
        measurements=measurements,
    )
    row = page.rows[0]
    ref = row.as_ref()
    assert is_issued_ref(ref) and ref.definition == ROUTE_TARGET_KEY

    result = _invoke_route(setup, ref, {ROUTE_TARGET_KEY: setup.grants[ROUTE_TARGET_KEY]})

    assert result.attempt.code == "COMMITTED"
    after = setup.observer.snapshot()
    before_target = {entry[0]: entry for entry in before["route_targets"]}
    after_target = {entry[0]: entry for entry in after["route_targets"]}
    assert after_target["C-1"][3] == before_target["C-1"][3]
    assert after_target["C-1"][6] == cast(int, before_target["C-1"][6]) + 1
    assert after_target["C-2"] == before_target["C-2"]
    assert after["request_ledger"] == before["request_ledger"] == ()
    assert after["outbox"] == before["outbox"] == ()
    assert setup.provider.fetch_calls == 0
    assert len(measurements.entries) == 1


def test_action_invocation_refuses_revoked_cross_tenant_and_tampered_refs(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    page = _query(setup, predicate=Comparison("label", "==", "shared-target"))
    ref = page.rows[0].as_ref()
    before = setup.observer.snapshot()
    grant = setup.grants[ROUTE_TARGET_KEY]

    denied = _invoke_route(setup, ref, {})
    assert denied.attempt.code == "DENIED"
    denied_scope = _invoke_route(
        setup, ref, {ROUTE_TARGET_KEY: replace(grant, scopes=("scope-other",))}
    )
    assert denied_scope.attempt.code == "DENIED"
    denied_tenant = _invoke_route(
        setup, ref, {ROUTE_TARGET_KEY: replace(grant, tenant="other-tenant")}
    )
    assert denied_tenant.attempt.code == "DENIED"
    denied_permission = _invoke_route(setup, ref, {ROUTE_TARGET_KEY: grant}, permission=False)
    assert denied_permission.attempt.code == "DENIED"
    denied_ref = _invoke_route(setup, replace(ref, key="C-2"), {ROUTE_TARGET_KEY: grant})
    assert denied_ref.attempt.code == "DENIED"
    assert all(
        "shared-target" not in str(item)
        for item in (denied, denied_scope, denied_tenant, denied_permission, denied_ref)
    )

    assert setup.observer.snapshot() == before


def test_revocation_between_page_and_invoke_denies_and_keeps_no_partial_effect(
    tmp_path: Path,
) -> None:
    setup = _setup(tmp_path)
    before = setup.observer.snapshot()
    page = _query(setup, predicate=Comparison("label", "==", "second-target"))
    ref = page.rows[0].as_ref()
    revoked = replace(
        setup.grants[ROUTE_TARGET_KEY],
        scopes=("scope-other",),
    )
    denied = _invoke_route(setup, ref, {ROUTE_TARGET_KEY: revoked})
    assert denied.attempt.code == "DENIED"
    assert "second-target" not in str(denied)
    assert setup.observer.snapshot() == before
