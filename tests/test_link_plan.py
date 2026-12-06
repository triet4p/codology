"""Caller-selected Link route planning over exact versioned graph edges."""

from __future__ import annotations

from dataclasses import replace

import pytest

from codology.declarations import Link, Module, ObjectType
from codology.model.linking import link
from codology.model.loading import ModuleDeclarations, load
from codology.model.snapshot import DefinitionKey
from codology.read.link_graph import BoundLink, BoundLinkGraph, bind_link_graph
from codology.read.link_plan import (
    InvalidLinkRoute,
    LinkRouteLimitExceeded,
    LinkRoutePlan,
    LinkRouteRejected,
    plan_link_route,
)
from codology.read.mapping import ResourceBinding
from codology.read.query import LinkBinding

_SOURCE = DefinitionKey("route.source", "1.0.0")
_MIDDLE = DefinitionKey("route.middle", "1.0.0")
_TARGET = DefinitionKey("route.target", "1.0.0")


class Source(ObjectType):
    identity = _SOURCE.identity
    version = _SOURCE.version
    next = Link["route.middle", "one", "navigable", "optional"]
    private = Link["route.middle", "one", "internal", "optional"]
    loop = Link["route.source", "one", "navigable", "optional"]


class Middle(ObjectType):
    identity = _MIDDLE.identity
    version = _MIDDLE.version
    next = Link["route.target", "one", "navigable", "required"]
    back = Link["route.source", "one", "navigable", "optional"]


class Target(ObjectType):
    identity = _TARGET.identity
    version = _TARGET.version
    label: str


class RouteModule(Module):
    identity = "route"
    version = "1.0.0"
    exports = (Source, Middle, Target)


_GRAPH = bind_link_graph(
    link(load(ModuleDeclarations(RouteModule, (Source, Middle, Target)))),
    (
        ResourceBinding(
            _SOURCE.identity,
            _SOURCE.version,
            "sources",
            ("middle_id", "private_id", "loop_id"),
            tenant_column="tenant",
            scope_column="scope",
            links=(
                LinkBinding("next", _MIDDLE, "navigable", "middle_id"),
                LinkBinding("private", _MIDDLE, "internal", "private_id"),
                LinkBinding("loop", _SOURCE, "navigable", "loop_id"),
            ),
        ),
        ResourceBinding(
            _MIDDLE.identity,
            _MIDDLE.version,
            "middles",
            ("target_id", "source_id"),
            tenant_column="tenant",
            scope_column="scope",
            links=(
                LinkBinding("next", _TARGET, "navigable", "target_id"),
                LinkBinding("back", _SOURCE, "navigable", "source_id"),
            ),
        ),
        ResourceBinding(
            _TARGET.identity,
            _TARGET.version,
            "targets",
            ("label",),
            tenant_column="tenant",
            scope_column="scope",
        ),
    ),
)


def _edge(source: DefinitionKey, name: str) -> BoundLink:
    return next(edge for edge in _GRAPH.outgoing(source) if edge.name == name)


class _Authority:
    def __init__(
        self,
        *,
        denied_definition: DefinitionKey | None = None,
        denied_link: tuple[DefinitionKey, str, DefinitionKey] | None = None,
        failure: str | None = None,
    ) -> None:
        self.denied_definition = denied_definition
        self.denied_link = denied_link
        self.failure = failure
        self.events: list[tuple[str, object]] = []

    def permits_definition(self, definition: DefinitionKey) -> bool:
        self.events.append(("definition", definition))
        if self.failure == "definition":
            raise RuntimeError("private definition policy detail")
        return definition != self.denied_definition

    def permits_link(self, source: DefinitionKey, name: str, target: DefinitionKey) -> bool:
        identity = (source, name, target)
        self.events.append(("link", identity))
        if self.failure == "link":
            raise RuntimeError("private link policy detail")
        return identity != self.denied_link


class _Capabilities:
    def __init__(self, *, supported: bool = True, failure: bool = False) -> None:
        self.supported = supported
        self.failure = failure
        self.plans: list[LinkRoutePlan] = []

    def supports_route(self, plan: LinkRoutePlan) -> bool:
        self.plans.append(plan)
        if self.failure:
            raise RuntimeError("private capability detail")
        return self.supported


def _plan(
    selected: tuple[BoundLink, ...],
    *,
    source: DefinitionKey = _SOURCE,
    max_hops: int = 2,
    authority: _Authority | None = None,
    capabilities: _Capabilities | None = None,
) -> LinkRoutePlan:
    return plan_link_route(
        _GRAPH,
        source,
        selected,
        authority=authority or _Authority(),
        capabilities=capabilities or _Capabilities(),
        max_hops=max_hops,
    )


def test_one_hop_and_multihop_use_the_same_versioned_plan_contract() -> None:
    first = _edge(_SOURCE, "next")
    second = _edge(_MIDDLE, "next")

    one_hop = _plan((first,), max_hops=1)
    multi_hop = _plan((first, second))

    assert type(one_hop) is type(multi_hop) is LinkRoutePlan
    assert (one_hop.source, one_hop.target, one_hop.hops, one_hop.max_hops) == (
        _SOURCE,
        _MIDDLE,
        1,
        1,
    )
    assert (multi_hop.source, multi_hop.target, multi_hop.hops, multi_hop.max_hops) == (
        _SOURCE,
        _TARGET,
        2,
        2,
    )
    assert tuple(edge.name for edge in multi_hop.edges) == ("next", "next")
    assert tuple(edge.optionality for edge in multi_hop.edges) == ("optional", "required")
    assert tuple(edge.cardinality for edge in multi_hop.edges) == ("one", "one")


def test_plan_checks_every_exact_node_and_edge_before_route_capability() -> None:
    selected = (_edge(_SOURCE, "next"), _edge(_MIDDLE, "next"))
    authority = _Authority()
    capabilities = _Capabilities()

    plan = _plan(selected, authority=authority, capabilities=capabilities)

    assert authority.events == [
        ("definition", _SOURCE),
        ("link", (_SOURCE, "next", _MIDDLE)),
        ("definition", _MIDDLE),
        ("link", (_MIDDLE, "next", _TARGET)),
        ("definition", _TARGET),
    ]
    assert capabilities.plans == [plan]


@pytest.mark.parametrize("denied_definition", (_SOURCE, _MIDDLE, _TARGET))
def test_plan_denies_each_source_intermediate_or_target_before_capability(
    denied_definition: DefinitionKey,
) -> None:
    authority = _Authority(denied_definition=denied_definition)
    capabilities = _Capabilities()

    with pytest.raises(LinkRouteRejected) as error:
        _plan(
            (_edge(_SOURCE, "next"), _edge(_MIDDLE, "next")),
            authority=authority,
            capabilities=capabilities,
        )

    assert str(error.value) == "the selected Link route is not available."
    assert capabilities.plans == []
    assert authority.events[-1] == ("definition", denied_definition)


@pytest.mark.parametrize(
    "denied_link",
    ((_SOURCE, "next", _MIDDLE), (_MIDDLE, "next", _TARGET)),
)
def test_plan_denies_each_selected_edge_before_capability(
    denied_link: tuple[DefinitionKey, str, DefinitionKey],
) -> None:
    authority = _Authority(denied_link=denied_link)
    capabilities = _Capabilities()

    with pytest.raises(LinkRouteRejected):
        _plan(
            (_edge(_SOURCE, "next"), _edge(_MIDDLE, "next")),
            authority=authority,
            capabilities=capabilities,
        )

    assert capabilities.plans == []
    assert authority.events[-1] == ("link", denied_link)


def test_policy_errors_are_redacted_and_fail_closed() -> None:
    authority = _Authority(failure="link")
    capabilities = _Capabilities()

    with pytest.raises(LinkRouteRejected) as error:
        _plan((_edge(_SOURCE, "next"),), authority=authority, capabilities=capabilities)

    assert str(error.value) == "the selected Link route is not available."
    assert "private link policy detail" not in str(error.value)
    assert capabilities.plans == []


@pytest.mark.parametrize("failure", (False, True))
def test_route_capability_denial_or_unavailability_uses_one_redacted_error(
    failure: bool,
) -> None:
    capabilities = _Capabilities(supported=False, failure=failure)

    with pytest.raises(LinkRouteRejected) as error:
        _plan((_edge(_SOURCE, "next"),), capabilities=capabilities)

    assert str(error.value) == "the selected Link route is not available."
    assert len(capabilities.plans) == 1
    assert "private capability detail" not in str(error.value)


def test_route_depth_limit_is_required_and_checked_before_authority() -> None:
    authority = _Authority()
    capabilities = _Capabilities()

    with pytest.raises(LinkRouteLimitExceeded) as error:
        _plan(
            (_edge(_SOURCE, "next"), _edge(_MIDDLE, "next")),
            max_hops=1,
            authority=authority,
            capabilities=capabilities,
        )

    assert str(error.value) == "the selected route exceeds the configured hop limit."
    assert authority.events == []
    assert capabilities.plans == []

    with pytest.raises(ValueError, match="max_hops must be a positive integer"):
        _plan((_edge(_SOURCE, "next"),), max_hops=0)


def test_plan_rejects_identity_or_version_discontinuity_as_caller_input() -> None:
    first = _edge(_SOURCE, "next")
    second = _edge(_MIDDLE, "next")
    wrong_source_version = replace(second, source=DefinitionKey(_MIDDLE.identity, "2.0.0"))
    authority = _Authority()
    capabilities = _Capabilities()

    with pytest.raises(InvalidLinkRoute):
        _plan((first, wrong_source_version), authority=authority, capabilities=capabilities)

    with pytest.raises(InvalidLinkRoute):
        _plan(
            (first,),
            source=DefinitionKey(_SOURCE.identity, "2.0.0"),
            authority=authority,
            capabilities=capabilities,
        )

    assert authority.events == []
    assert capabilities.plans == []


def test_unmapped_or_wrong_target_version_is_indistinguishable_from_denial() -> None:
    selected = replace(_edge(_SOURCE, "next"), target=DefinitionKey(_MIDDLE.identity, "2.0.0"))
    authority = _Authority()
    capabilities = _Capabilities()

    with pytest.raises(LinkRouteRejected) as error:
        _plan((selected,), authority=authority, capabilities=capabilities)

    assert str(error.value) == "the selected Link route is not available."
    assert _MIDDLE.identity not in str(error.value)
    assert authority.events == []
    assert capabilities.plans == []


def test_plan_accepts_only_explicitly_declared_inverse_direction() -> None:
    declared_inverse = _edge(_MIDDLE, "back")
    inverse_plan = _plan((declared_inverse,), source=_MIDDLE, max_hops=1)
    unsupported_reverse = BoundLink(
        source=_TARGET,
        name="back",
        target=_MIDDLE,
        cardinality="one",
        optionality="optional",
        visibility="navigable",
        foreign_key="middle_id",
        unique_target=False,
    )

    assert inverse_plan.target == _SOURCE
    with pytest.raises(LinkRouteRejected):
        _plan((unsupported_reverse,), source=_TARGET, max_hops=1)


def test_internal_edge_is_not_a_public_route() -> None:
    with pytest.raises(LinkRouteRejected) as error:
        _plan((_edge(_SOURCE, "private"),), max_hops=1)

    assert str(error.value) == "the selected Link route is not available."


def test_plan_rejects_cycles_and_repeated_route_edges() -> None:
    cycle = (_edge(_SOURCE, "next"), _edge(_MIDDLE, "back"))
    repeated_edge = (_edge(_SOURCE, "loop"), _edge(_SOURCE, "loop"))

    with pytest.raises(InvalidLinkRoute, match="repeat a definition or form a cycle"):
        _plan(cycle)
    with pytest.raises(InvalidLinkRoute, match="cannot appear more than once"):
        _plan(repeated_edge)


def test_graph_rejects_duplicate_names_for_one_exact_source_version() -> None:
    edge = _edge(_SOURCE, "next")
    duplicate = replace(edge, target=_TARGET)

    with pytest.raises(ValueError):
        BoundLinkGraph(resources=_GRAPH.resources, edges=(*_GRAPH.edges, duplicate))
