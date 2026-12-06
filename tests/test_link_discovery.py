"""Bounded authorized discovery and real consumer reuse of Link routes."""

from __future__ import annotations

# pyright: reportPrivateUsage=false
from dataclasses import dataclass, field, replace
from pathlib import Path
from threading import Event

import pytest

from codology import (
    AmbiguousLinkRoute,
    LinkRouteDiscoveryCancelled,
    LinkRouteDiscoveryLimitExceeded,
    LinkRouteDiscoveryLimits,
    LinkRouteDiscoveryUnavailable,
    LinkTraversalRejected,
    NoLinkRoute,
    OrderBy,
    QueryPolicy,
    discover_link_route,
)
from codology.declarations import Link, Module, ObjectType
from codology.model.linking import link
from codology.model.loading import ModuleDeclarations, load
from codology.model.snapshot import DefinitionKey
from codology.read.link_graph import BoundLinkGraph, bind_link_graph
from codology.read.link_plan import LinkRoutePlan
from codology.read.mapping import ResourceBinding
from codology.read.query import LinkBinding
from conformance.link_routes import (
    ROUTE_MIDDLE_KEY,
    ROUTE_SOURCE_KEY,
    ROUTE_TARGET_KEY,
)
from tests.test_link_query import _query
from tests.test_link_query import _Setup as _QuerySetup
from tests.test_link_query import _setup as _query_setup
from tests.test_link_traversal import _Authority as _TraversalAuthority
from tests.test_link_traversal import _Measurements

_SOURCE = DefinitionKey("discovery.source", "1.0.0")
_BRANCH_B = DefinitionKey("discovery.branch_b", "1.0.0")
_BRANCH_C = DefinitionKey("discovery.branch_c", "1.0.0")
_PRIVATE = DefinitionKey("discovery.private", "1.0.0")
_TARGET = DefinitionKey("discovery.target", "1.0.0")


class Source(ObjectType):
    identity = _SOURCE.identity
    version = _SOURCE.version
    via_b = Link["discovery.branch_b", "one", "navigable", "optional"]
    via_c = Link["discovery.branch_c", "one", "navigable", "optional"]
    via_private = Link["discovery.private", "one", "navigable", "optional"]
    internal_direct = Link["discovery.target", "one", "internal", "optional"]
    self_loop = Link["discovery.source", "one", "navigable", "optional"]
    unbound_direct = Link["discovery.target", "one", "navigable", "optional"]


class BranchB(ObjectType):
    identity = _BRANCH_B.identity
    version = _BRANCH_B.version
    to_target = Link["discovery.target", "one", "navigable", "optional"]
    back = Link["discovery.source", "one", "navigable", "optional"]


class BranchC(ObjectType):
    identity = _BRANCH_C.identity
    version = _BRANCH_C.version
    to_target = Link["discovery.target", "one", "navigable", "optional"]


class Private(ObjectType):
    identity = _PRIVATE.identity
    version = _PRIVATE.version
    to_target = Link["discovery.target", "one", "navigable", "optional"]


class Target(ObjectType):
    identity = _TARGET.identity
    version = _TARGET.version
    label: str


class DiscoveryModule(Module):
    identity = "discovery.module"
    version = "1.0.0"
    exports = (Source, BranchB, BranchC, Target)


_DECLARATIONS = link(
    load(ModuleDeclarations(DiscoveryModule, (Source, BranchB, BranchC, Private, Target)))
)
_BINDINGS = (
    ResourceBinding(
        _SOURCE.identity,
        _SOURCE.version,
        "sources",
        ("via_b_id", "via_c_id", "via_private_id", "internal_id", "self_id"),
        tenant_column="tenant",
        scope_column="scope",
        links=(
            LinkBinding("via_b", _BRANCH_B, "navigable", "via_b_id"),
            LinkBinding("via_c", _BRANCH_C, "navigable", "via_c_id"),
            LinkBinding("via_private", _PRIVATE, "navigable", "via_private_id"),
            LinkBinding("internal_direct", _TARGET, "internal", "internal_id"),
            LinkBinding("self_loop", _SOURCE, "navigable", "self_id"),
        ),
    ),
    ResourceBinding(
        _BRANCH_B.identity,
        _BRANCH_B.version,
        "branch_b",
        ("to_target_id", "back_id"),
        tenant_column="tenant",
        scope_column="scope",
        links=(
            LinkBinding("to_target", _TARGET, "navigable", "to_target_id"),
            LinkBinding("back", _SOURCE, "navigable", "back_id"),
        ),
    ),
    ResourceBinding(
        _BRANCH_C.identity,
        _BRANCH_C.version,
        "branch_c",
        ("to_target_id",),
        tenant_column="tenant",
        scope_column="scope",
        links=(LinkBinding("to_target", _TARGET, "navigable", "to_target_id"),),
    ),
    ResourceBinding(
        _PRIVATE.identity,
        _PRIVATE.version,
        "private_objects",
        ("to_target_id",),
        tenant_column="tenant",
        scope_column="scope",
        links=(LinkBinding("to_target", _TARGET, "navigable", "to_target_id"),),
    ),
    ResourceBinding(
        _TARGET.identity,
        _TARGET.version,
        "targets",
        ("label",),
        tenant_column="tenant",
        scope_column="scope",
    ),
)


def _graph(bindings: tuple[ResourceBinding, ...] = _BINDINGS) -> BoundLinkGraph:
    return bind_link_graph(_DECLARATIONS, bindings)


_GRAPH = _graph()


@dataclass
class _DiscoveryAuthority:
    denied_definitions: frozenset[DefinitionKey] = frozenset()
    denied_links: frozenset[tuple[DefinitionKey, str, DefinitionKey]] = frozenset()
    failed_definition: DefinitionKey | None = None
    failed_link: tuple[DefinitionKey, str, DefinitionKey] | None = None
    events: list[tuple[str, object]] = field(init=False)

    def __post_init__(self) -> None:
        self.events = []

    def permits_definition(self, definition: DefinitionKey) -> bool:
        self.events.append(("definition", definition))
        if definition == self.failed_definition:
            raise RuntimeError("private definition policy detail")
        return definition not in self.denied_definitions

    def permits_link(self, source: DefinitionKey, name: str, target: DefinitionKey) -> bool:
        identity = (source, name, target)
        self.events.append(("link", identity))
        if identity == self.failed_link:
            raise RuntimeError("private edge policy detail")
        return identity not in self.denied_links


@dataclass
class _Capabilities:
    denied_paths: frozenset[tuple[str, ...]] = frozenset()
    failure: bool = False
    paths: list[tuple[str, ...]] = field(init=False)

    def __post_init__(self) -> None:
        self.paths = []

    def supports_route(self, plan: LinkRoutePlan) -> bool:
        path = tuple(edge.name for edge in plan.edges)
        self.paths.append(path)
        if self.failure:
            raise RuntimeError("private capability detail")
        return path not in self.denied_paths


def _limits(
    *,
    max_depth: int = 2,
    max_expansions: int = 100,
    max_work_units: int = 1_000,
    timeout_seconds: float = 5,
    cancel: Event | None = None,
) -> LinkRouteDiscoveryLimits:
    return LinkRouteDiscoveryLimits(
        max_depth=max_depth,
        max_expansions=max_expansions,
        max_work_units=max_work_units,
        timeout_seconds=timeout_seconds,
        cancel=cancel,
    )


def _discover(
    *,
    graph: BoundLinkGraph = _GRAPH,
    authority: _DiscoveryAuthority | None = None,
    capabilities: _Capabilities | None = None,
    source: DefinitionKey = _SOURCE,
    target: DefinitionKey = _TARGET,
    limits: LinkRouteDiscoveryLimits | None = None,
) -> LinkRoutePlan:
    return discover_link_route(
        graph,
        source,
        target,
        authority=authority if authority is not None else _DiscoveryAuthority(),
        capabilities=capabilities if capabilities is not None else _Capabilities(),
        limits=limits if limits is not None else _limits(),
    )


def test_diamond_is_ambiguous_without_exposing_or_preferring_either_path() -> None:
    capabilities = _Capabilities()

    with pytest.raises(AmbiguousLinkRoute) as raised:
        _discover(capabilities=capabilities)
    assert type(raised.value) is AmbiguousLinkRoute
    assert str(raised.value) == (
        "multiple available Link routes match the requested endpoints; "
        "select an explicit Link sequence."
    )
    assert set(capabilities.paths) == {("via_b", "to_target"), ("via_c", "to_target")}
    assert "via_b" not in str(raised.value) and "via_c" not in str(raised.value)
    assert _SOURCE.identity not in str(raised.value) and _TARGET.identity not in str(raised.value)


def test_declaration_order_does_not_change_unique_or_ambiguous_discovery() -> None:
    reversed_graph = _graph(tuple(reversed(_BINDINGS)))
    blocked = _DiscoveryAuthority(denied_links=frozenset({(_SOURCE, "via_c", _BRANCH_C)}))

    first = _discover(authority=blocked)
    second = _discover(
        graph=reversed_graph,
        authority=_DiscoveryAuthority(denied_links=blocked.denied_links),
    )

    assert tuple(edge.name for edge in first.edges) == ("via_b", "to_target")
    assert tuple(edge.name for edge in second.edges) == ("via_b", "to_target")
    with pytest.raises(AmbiguousLinkRoute) as first_ambiguous:
        _discover()
    with pytest.raises(AmbiguousLinkRoute) as second_ambiguous:
        _discover(graph=reversed_graph)
    assert str(first_ambiguous.value) == str(second_ambiguous.value)


def test_hidden_unexported_internal_and_denied_paths_do_not_create_ambiguity() -> None:
    authority = _DiscoveryAuthority(denied_links=frozenset({(_SOURCE, "via_c", _BRANCH_C)}))
    capabilities = _Capabilities()

    plan = _discover(authority=authority, capabilities=capabilities)

    assert tuple(edge.name for edge in plan.edges) == ("via_b", "to_target")
    assert ("via_private", "to_target") not in capabilities.paths
    assert ("internal_direct",) not in capabilities.paths
    assert ("unbound_direct",) not in capabilities.paths
    assert all(
        definition != _PRIVATE for kind, definition in authority.events if kind == "definition"
    )
    assert capabilities.paths == [("via_b", "to_target")]


def test_capability_denials_are_filtered_before_ambiguity_and_no_path() -> None:
    one_supported = _Capabilities(denied_paths=frozenset({("via_c", "to_target")}))

    plan = _discover(capabilities=one_supported)

    assert tuple(edge.name for edge in plan.edges) == ("via_b", "to_target")
    assert set(one_supported.paths) == {("via_b", "to_target"), ("via_c", "to_target")}

    none_supported = _Capabilities(
        denied_paths=frozenset({("via_b", "to_target"), ("via_c", "to_target")})
    )
    with pytest.raises(NoLinkRoute):
        _discover(capabilities=none_supported)
    assert set(none_supported.paths) == {("via_b", "to_target"), ("via_c", "to_target")}


def test_hidden_only_routes_produce_the_same_safe_no_path_error() -> None:
    authority = _DiscoveryAuthority(
        denied_definitions=frozenset({_BRANCH_B, _BRANCH_C}),
    )

    with pytest.raises(NoLinkRoute) as raised:
        _discover(authority=authority)

    assert type(raised.value).__name__ == "NoLinkRoute"
    assert str(raised.value) == "no available Link route matches the requested endpoints."
    assert _SOURCE.identity not in str(raised.value)
    assert _BRANCH_B.identity not in str(raised.value)
    assert _TARGET.identity not in str(raised.value)


def test_unexported_endpoint_and_same_type_cycle_are_not_routes() -> None:
    with pytest.raises(NoLinkRoute) as private_target:
        _discover(target=_PRIVATE)
    with pytest.raises(NoLinkRoute) as cycle_to_source:
        _discover(target=_SOURCE)

    assert str(private_target.value) == str(cycle_to_source.value)
    assert "private" not in str(private_target.value)


def test_authority_or_capability_unavailability_is_not_reported_as_no_path() -> None:
    authority = _DiscoveryAuthority(failed_link=(_SOURCE, "via_b", _BRANCH_B))
    with pytest.raises(LinkRouteDiscoveryUnavailable) as policy_error:
        _discover(authority=authority)
    with pytest.raises(LinkRouteDiscoveryUnavailable) as capability_error:
        _discover(capabilities=_Capabilities(failure=True))

    assert str(policy_error.value) == "Link route discovery could not complete."
    assert str(capability_error.value) == str(policy_error.value)
    assert "private" not in str(policy_error.value)


def test_cycles_and_self_loops_are_skipped_under_the_shared_simple_route_rule() -> None:
    authority = _DiscoveryAuthority(denied_links=frozenset({(_SOURCE, "via_c", _BRANCH_C)}))
    capabilities = _Capabilities()

    plan = _discover(authority=authority, capabilities=capabilities)

    assert tuple(edge.name for edge in plan.edges) == ("via_b", "to_target")
    assert capabilities.paths == [("via_b", "to_target")]


def test_depth_expansion_work_time_and_cancel_limits_never_claim_uniqueness_or_no_path() -> None:
    with pytest.raises(LinkRouteDiscoveryLimitExceeded):
        _discover(limits=_limits(max_depth=1))

    first_candidate_cap = _Capabilities()
    with pytest.raises(LinkRouteDiscoveryLimitExceeded):
        _discover(capabilities=first_candidate_cap, limits=_limits(max_expansions=2))
    assert first_candidate_cap.paths == [("via_b", "to_target")]

    with pytest.raises(LinkRouteDiscoveryLimitExceeded):
        _discover(limits=_limits(max_work_units=1))
    with pytest.raises(LinkRouteDiscoveryLimitExceeded):
        _discover(limits=_limits(timeout_seconds=1e-12))

    cancelled = Event()
    cancelled.set()
    with pytest.raises(LinkRouteDiscoveryCancelled):
        _discover(limits=_limits(cancel=cancelled))


def test_real_sqlite_consumer_uses_the_discovered_plan_and_existing_policy_boundary(
    tmp_path: Path,
) -> None:
    setup: _QuerySetup = _query_setup(tmp_path)
    plan = discover_link_route(
        setup.proof.graph,
        ROUTE_SOURCE_KEY,
        ROUTE_TARGET_KEY,
        authority=_DiscoveryAuthority(),
        capabilities=setup.adapter,
        limits=_limits(),
    )
    before = setup.observer.snapshot()

    page = _query(setup, plan=plan, order=OrderBy("key"), count_requested=True)

    assert plan == setup.plan
    assert tuple(row.key for row in page.rows) == ("C-1", "C-2")
    assert page.count == 2
    assert setup.provider.fetch_calls == 0
    assert setup.observer.snapshot() == before


@pytest.mark.parametrize("revoked", (ROUTE_SOURCE_KEY, ROUTE_MIDDLE_KEY, ROUTE_TARGET_KEY))
def test_consumer_rechecks_live_node_authority_after_discovery(
    tmp_path: Path, revoked: DefinitionKey
) -> None:
    setup: _QuerySetup = _query_setup(tmp_path)
    authority = _TraversalAuthority()
    plan = discover_link_route(
        setup.proof.graph,
        ROUTE_SOURCE_KEY,
        ROUTE_TARGET_KEY,
        authority=authority,
        capabilities=setup.adapter,
        limits=_limits(),
    )
    authority.denied_definitions = frozenset({revoked})
    measurements = _Measurements([])
    before = setup.observer.snapshot()

    with pytest.raises(LinkTraversalRejected):
        _query(setup, plan=plan, authority=authority, measurements=measurements)

    assert measurements.entries == []
    assert setup.provider.fetch_calls == 0
    assert setup.observer.snapshot() == before


@pytest.mark.parametrize("revoked", (ROUTE_SOURCE_KEY, ROUTE_MIDDLE_KEY, ROUTE_TARGET_KEY))
def test_consumer_rechecks_each_hop_query_policy_after_discovery(
    tmp_path: Path, revoked: DefinitionKey
) -> None:
    setup: _QuerySetup = _query_setup(tmp_path)
    plan = discover_link_route(
        setup.proof.graph,
        ROUTE_SOURCE_KEY,
        ROUTE_TARGET_KEY,
        authority=_DiscoveryAuthority(),
        capabilities=setup.adapter,
        limits=_limits(),
    )
    policies: dict[DefinitionKey, QueryPolicy] = dict(setup.policies)
    policies[revoked] = replace(policies[revoked], operations=frozenset())
    measurements = _Measurements([])
    before = setup.observer.snapshot()

    with pytest.raises((LinkTraversalRejected, PermissionError)):
        _query(setup, plan=plan, policies=policies, measurements=measurements)

    assert measurements.entries == []
    assert setup.provider.fetch_calls == 0
    assert setup.observer.snapshot() == before


@pytest.mark.parametrize(
    "revoked",
    (
        (ROUTE_SOURCE_KEY, "children", ROUTE_MIDDLE_KEY),
        (ROUTE_MIDDLE_KEY, "target", ROUTE_TARGET_KEY),
    ),
)
def test_consumer_rechecks_each_link_after_discovery(
    tmp_path: Path, revoked: tuple[DefinitionKey, str, DefinitionKey]
) -> None:
    setup: _QuerySetup = _query_setup(tmp_path)
    authority = _TraversalAuthority()
    plan = discover_link_route(
        setup.proof.graph,
        ROUTE_SOURCE_KEY,
        ROUTE_TARGET_KEY,
        authority=authority,
        capabilities=setup.adapter,
        limits=_limits(),
    )
    authority.denied_links = frozenset({revoked})
    measurements = _Measurements([])
    before = setup.observer.snapshot()

    with pytest.raises(LinkTraversalRejected):
        _query(setup, plan=plan, authority=authority, measurements=measurements)

    assert measurements.entries == []
    assert setup.provider.fetch_calls == 0
    assert setup.observer.snapshot() == before
