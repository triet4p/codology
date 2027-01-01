"""Tests for cycle-safe dependency impact over declared structural and behavior IR."""

from __future__ import annotations

import copy
import json
from typing import cast

from codology.evolution import (
    BEHAVIOR_EXTENSION,
    DeclaredRevision,
    DependencyImpact,
    ExternalConsumerState,
    PairingKey,
    collect_dependency_edges,
    diff_dependency_impact,
)
from codology.evolution.report import ImpactEdge
from codology.model.behavior_projection import project_behavior_ir
from codology.model.structural_ir_export import canonical_structural_ir_bytes
from examples.replenishment.action import (
    PURCHASE_ORDER_SUBMISSION_PAYLOAD,
    link_order_model,
)
from examples.replenishment.model import PRODUCT, PURCHASE_ORDER

type _Object = dict[str, object]
type _Objects = list[_Object]

_CATALOG = "replenishment.catalog"
_ORDER_ACTIONS = "replenishment.order_actions"
_ORDER_CATALOG = "replenishment.purchase_order_catalog"


def _obj(value: object) -> _Object:
    return cast(_Object, value)


def _objs(value: object) -> _Objects:
    return cast(_Objects, value)


def _ref(kind: str, identity: str, version: str = "1.0.0") -> _Object:
    return {"kind": kind, "identity": identity, "version": version}


def _real_ir() -> _Object:
    """Real projected IR of the replenishment example and its order actions."""
    document = link_order_model()
    return dict(
        project_behavior_ir(document, (PRODUCT, PURCHASE_ORDER, PURCHASE_ORDER_SUBMISSION_PAYLOAD))
    )


def _extension(document: _Object) -> _Object:
    return _obj(_obj(document["extensions"])[BEHAVIOR_EXTENSION])


def _behavior(document: _Object, kind: str, identity: str) -> _Object:
    section = {"Function": "functions", "Action": "actions", "Effect": "effects"}[kind]
    for record in _objs(_extension(document)[section]):
        if _obj(record)["identity"] == identity:
            return _obj(record)
    raise AssertionError(f"missing {kind} {identity}")


def _structural(document: _Object, section: str, identity: str) -> _Object:
    for record in _objs(document[section]):
        if _obj(record)["identity"] == identity:
            return _obj(record)
    raise AssertionError(f"missing {section} {identity}")


def _add_action_caller(document: _Object, identity: str, callee: str) -> None:
    """Add an exported Action that calls an existing Action, extending the real graph."""
    extension = _extension(document)
    _objs(extension["actions"]).append(
        {
            "identity": identity,
            "version": "1.0.0",
            "kind": "Action",
            "owner": {"identity": _CATALOG, "version": "1.0.0"},
            "params": [],
            "reads": [],
            "writes": [],
            "calls": [_ref("Action", callee)],
            "permission": f"{identity}.invoke",
            "commitRequirement": "ATOMIC",
            "approval": None,
            "effects": [],
        }
    )
    _objs(extension["behaviorExports"]).append(_ref("Action", identity))


def _add_function(
    document: _Object,
    identity: str,
    *,
    calls: tuple[str, ...] = (),
    reads: tuple[str, ...] = (),
) -> None:
    extension = _extension(document)
    _objs(extension["functions"]).append(
        {
            "identity": identity,
            "version": "1.0.0",
            "kind": "Function",
            "owner": {"identity": _CATALOG, "version": "1.0.0"},
            "params": [],
            "result": {"kind": "scalar", "name": "int"},
            "reads": [_ref("ObjectType", target) for target in reads],
            "calls": [_ref("Function", target) for target in calls],
            "permission": f"{identity}.invoke",
            "dependency": None,
        }
    )
    _objs(extension["behaviorExports"]).append(_ref("Function", identity))


def _keys(impact: DependencyImpact) -> set[PairingKey]:
    return {item.definition for item in impact.affected}


def test_action_dependency_change_reports_direct_and_transitive_affected_with_paths() -> None:
    before = _real_ir()
    _add_action_caller(
        before, "replenishment.review_order", "replenishment.place_purchase_order_from_proposal"
    )
    _add_action_caller(before, "replenishment.audit_order", "replenishment.review_order")
    after = copy.deepcopy(before)

    # Change one declared dependency of an Action: its `calls` child pin.
    place = _behavior(after, "Action", "replenishment.place_purchase_order_from_proposal")
    place["calls"] = [_ref("Function", "replenishment.available_stock_shortage")]

    result = diff_dependency_impact(
        DeclaredRevision("before", before), DeclaredRevision("after", after)
    )
    impact = result.impact
    changed = PairingKey(
        _ORDER_ACTIONS, "replenishment.place_purchase_order_from_proposal", "Action"
    )
    review = PairingKey(_CATALOG, "replenishment.review_order", "Action")
    audit = PairingKey(_CATALOG, "replenishment.audit_order", "Action")

    assert set(impact.changed) == {changed}
    assert {item.definition: item.direct for item in impact.affected} == {
        review: True,
        audit: False,
    }
    # Unrelated isolated node and structural definitions are never marked affected.
    assert PairingKey(_CATALOG, "replenishment.replenishment_quantity", "Function") not in _keys(
        impact
    )
    assert PairingKey(_CATALOG, "replenishment.supply_head", "Interface") not in _keys(impact)

    by_definition = {item.definition: item.paths[0].edges for item in impact.affected}
    assert [(edge.source, edge.target, edge.edge_kind) for edge in by_definition[review]] == [
        (review, changed, "calls")
    ]
    assert [(edge.source, edge.target, edge.edge_kind) for edge in by_definition[audit]] == [
        (audit, review, "calls"),
        (review, changed, "calls"),
    ]
    assert all(
        path.edges[-1].target == changed for path in (item.paths[0] for item in impact.affected)
    )
    assert result.report.to_dict()["dependencyImpact"] == impact.to_dict()
    assert json.loads(result.report.canonical_bytes()) == result.report.to_dict()


def test_replenishment_target_dependency_change_yields_direct_and_transitive_chain() -> None:
    before = _real_ir()
    _add_action_caller(
        before, "replenishment.review_order", "replenishment.place_purchase_order_from_proposal"
    )
    after = copy.deepcopy(before)

    # Change a Link target on Product, a definition read by Replenishment Actions.
    product = _structural(after, "objectTypes", "replenishment.product")
    _obj(_objs(product["links"])[0]["target"])["version"] = "1.0.1"

    impact = diff_dependency_impact(
        DeclaredRevision("before", before), DeclaredRevision("after", after)
    ).impact
    product_key = PairingKey(_CATALOG, "replenishment.product", "ObjectType")
    order_key = PairingKey(_ORDER_CATALOG, "replenishment.purchase_order", "ObjectType")
    create_key = PairingKey(_ORDER_ACTIONS, "replenishment.create_purchase_order", "Action")
    place_key = PairingKey(
        _ORDER_ACTIONS, "replenishment.place_purchase_order_from_proposal", "Action"
    )
    review_key = PairingKey(_CATALOG, "replenishment.review_order", "Action")

    assert set(impact.changed) == {product_key}
    assert _keys(impact) == {order_key, create_key, place_key, review_key}
    direct = {item.definition for item in impact.affected if item.direct}
    transitive = {item.definition for item in impact.affected if not item.direct}
    assert direct == {order_key, create_key, place_key}
    assert transitive == {review_key}
    review_paths = next(item for item in impact.affected if item.definition == review_key).paths
    assert [edge.source for edge in review_paths[0].edges] == [review_key, place_key]
    assert [edge.target for edge in review_paths[0].edges] == [place_key, product_key]
    assert "calls" in {edge.edge_kind for edge in review_paths[0].edges}
    assert {"param_type", "reads"} & {edge.edge_kind for edge in review_paths[0].edges}
    assert PairingKey(_CATALOG, "replenishment.replenishment_quantity", "Function") not in _keys(
        impact
    )


def test_cycle_edges_are_terminating_and_retained_in_path_evidence() -> None:
    before = _real_ir()
    _add_function(before, "replenishment.cycle_a", calls=("replenishment.cycle_b",))
    _add_function(before, "replenishment.cycle_b", calls=("replenishment.cycle_c",))
    _add_function(before, "replenishment.cycle_c", calls=("replenishment.cycle_a",))
    after = copy.deepcopy(before)

    # Change an unrelated contract field on a cycle member.
    _behavior(after, "Function", "replenishment.cycle_a")["permission"] = "cycle.a.changed"

    impact = diff_dependency_impact(
        DeclaredRevision("before", before), DeclaredRevision("after", after)
    ).impact
    a = PairingKey(_CATALOG, "replenishment.cycle_a", "Function")
    b = PairingKey(_CATALOG, "replenishment.cycle_b", "Function")
    c = PairingKey(_CATALOG, "replenishment.cycle_c", "Function")
    assert set(impact.changed) == {a}
    assert _keys(impact) == {b, c}

    paths = {item.definition: item.paths[0] for item in impact.affected}
    assert [edge.source for edge in paths[c].edges] == [c]
    assert paths[c].edges[0].target == a
    assert [edge.source for edge in paths[b].edges] == [b, c]
    assert [edge.target for edge in paths[b].edges] == [c, a]
    # Closing cycle edge stays visible in the path evidence without looping.
    assert (a, b) in {(edge.source, edge.target) for edge in paths[b].cycle_edges}


def test_external_consumer_state_distinguishes_unknown_from_verified_empty() -> None:
    before = _real_ir()
    after = copy.deepcopy(before)
    _behavior(after, "Action", "replenishment.place_purchase_order_from_proposal")["calls"] = [
        _ref("Function", "replenishment.available_stock_shortage")
    ]
    revisions = (DeclaredRevision("before", before), DeclaredRevision("after", after))

    unknown = diff_dependency_impact(*revisions)
    verified = diff_dependency_impact(
        *revisions, external_consumer_state=ExternalConsumerState.VERIFIED_EMPTY
    )

    assert unknown.impact.external_consumer_state is ExternalConsumerState.UNKNOWN
    assert unknown.impact.undetermined is True
    assert unknown.report.external_consumer_state is ExternalConsumerState.UNKNOWN
    assert unknown.report.to_dict()["externalConsumerState"] == "unknown"
    assert unknown.impact.to_dict()["externalConsumerState"] == "unknown"

    assert verified.impact.external_consumer_state is ExternalConsumerState.VERIFIED_EMPTY
    assert verified.impact.undetermined is False
    assert verified.report.external_consumer_state is ExternalConsumerState.VERIFIED_EMPTY
    assert verified.report.to_dict()["externalConsumerState"] == "verified_empty"
    assert verified.report.canonical_bytes() != unknown.report.canonical_bytes()
    assert _keys(unknown.impact) == _keys(verified.impact)


def test_collected_edges_cover_structural_and_behavior_sources() -> None:
    document = _real_ir()
    _add_function(
        document,
        "replenishment.stock_guard",
        reads=("replenishment.product",),
        calls=("replenishment.replenishment_quantity",),
    )
    _behavior(document, "Function", "replenishment.stock_guard")["dependency"] = _ref(
        "Composition", "replenishment.supply_heads"
    )
    _objs(document["values"]).append(
        {
            "identity": "replenishment.stock_request",
            "version": "1.0.0",
            "kind": "Value",
            "owner": {"identity": _CATALOG, "version": "1.0.0"},
            "exported": True,
            "fields": [],
        }
    )
    _objs(_structural(document, "objectTypes", "replenishment.product")["fields"]).append(
        {
            "name": "request",
            "type": {"kind": "valueRef", "target": _ref("Value", "replenishment.stock_request")},
        }
    )
    graph = collect_dependency_edges(document)
    kinds = {edge.edge_kind for edge in graph.edges}
    assert {
        "link",
        "implements",
        "composition_contract",
        "composition_member",
        "field_value_ref",
        "param_type",
        "reads",
        "writes",
        "calls",
        "effects",
        "payload",
        "dependency",
    } <= kinds
    assert graph.unresolved == ()
    assert tuple(graph.edges) == tuple(
        sorted(graph.edges, key=lambda e: canonical_structural_ir_bytes({"v": e.to_dict()}))
    )


def test_array_reordering_keeps_impact_edges_and_canonical_bytes_stable() -> None:
    before = _real_ir()
    after = copy.deepcopy(before)
    _behavior(after, "Action", "replenishment.place_purchase_order_from_proposal")["calls"] = [
        _ref("Function", "replenishment.available_stock_shortage")
    ]
    reordered = copy.deepcopy(after)
    for section in ("objectTypes", "values", "interfaces", "compositions"):
        reordered[section] = list(reversed(_objs(reordered[section])))
    for module in _objs(reordered["modules"]):
        module["exports"] = list(reversed(_objs(module["exports"])))
    for key in ("functions", "actions", "effects", "behaviorExports"):
        _extension(reordered)[key] = list(reversed(_objs(_extension(reordered)[key])))
    _behavior(reordered, "Action", "replenishment.place_purchase_order_from_proposal")["reads"] = (
        list(
            reversed(
                _objs(
                    _behavior(
                        reordered, "Action", "replenishment.place_purchase_order_from_proposal"
                    )["reads"]
                )
            )
        )
    )

    first = diff_dependency_impact(
        DeclaredRevision("before", before), DeclaredRevision("after", after)
    )
    second = diff_dependency_impact(
        DeclaredRevision("before", before), DeclaredRevision("after", reordered)
    )
    assert first.impact == second.impact
    assert first.report.canonical_bytes() == second.report.canonical_bytes()
    assert collect_dependency_edges(after) == collect_dependency_edges(reordered)


def test_unresolved_reference_keeps_impact_undetermined_without_fabricating_node() -> None:
    before = _real_ir()
    after = copy.deepcopy(before)
    _behavior(after, "Action", "replenishment.create_purchase_order")["writes"] = [
        _ref("ObjectType", "replenishment.unknown_order")
    ]
    impact = diff_dependency_impact(
        DeclaredRevision("before", before), DeclaredRevision("after", after)
    ).impact
    assert impact.undetermined is True
    assert "Unresolved references" in impact.reason
    assert PairingKey(_CATALOG, "replenishment.unknown_order", "ObjectType") not in _keys(impact)
    assert all(
        edge.target != PairingKey(_CATALOG, "replenishment.unknown_order", "ObjectType")
        for edge in impact.edges
    )


def test_report_default_external_consumer_state_is_unknown() -> None:
    document = _real_ir()
    result = diff_dependency_impact(
        DeclaredRevision("before", document), DeclaredRevision("after", document)
    )
    assert result.impact.affected == ()
    assert result.impact.external_consumer_state is ExternalConsumerState.UNKNOWN
    assert result.report.to_dict()["externalConsumerState"] == "unknown"
    assert isinstance(result.impact.edges[0], ImpactEdge)
