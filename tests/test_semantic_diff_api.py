"""Behavior tests for the single public Python diff API."""

from __future__ import annotations

import copy
import json
from typing import Any, cast

import pytest

from codology.evolution import (
    BEHAVIOR_EXTENSION,
    DeclaredRevision,
    DiagnosticKind,
    DiffResult,
    DiffStatus,
    ExternalConsumerState,
    Impact,
    ReportStatus,
    diff_ir,
)
from codology.model.behavior_projection import project_behavior_ir
from examples.replenishment.action import (
    PURCHASE_ORDER_SUBMISSION_PAYLOAD,
    link_order_model,
)
from examples.replenishment.model import PRODUCT, PURCHASE_ORDER

type _Object = dict[str, object]
type _Objects = list[_Object]

_CATALOG = "replenishment.catalog"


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


def _changed_pair() -> tuple[_Object, _Object]:
    before = _real_ir()
    _add_action_caller(
        before, "replenishment.review_order", "replenishment.place_purchase_order_from_proposal"
    )
    _add_action_caller(before, "replenishment.audit_order", "replenishment.review_order")
    after = copy.deepcopy(before)

    # Observed structural/wire difference on one paired definition.
    product = _structural(after, "objectTypes", "replenishment.product")
    _objs(product["fields"]).append(
        {
            "name": "safety_stock",
            "type": {"kind": "scalar", "name": "int64"},
            "required": False,
            "nullable": False,
        }
    )
    # Observed behavioral contract difference on a dependency of the added callers.
    place = _behavior(after, "Action", "replenishment.place_purchase_order_from_proposal")
    place["calls"] = [_ref("Function", "replenishment.available_stock_shortage")]
    return before, after


def _reorder_definitions(document: _Object) -> None:
    for section in ("objectTypes", "values", "interfaces", "compositions"):
        _objs(document[section]).reverse()
    for module in _objs(document["modules"]):
        _objs(module["exports"]).reverse()
    extension = _extension(document)
    for key in ("functions", "actions", "effects", "behaviorExports"):
        _objs(extension[key]).reverse()
    for product in _objs(document["objectTypes"]):
        _objs(product["fields"]).reverse()


def _assert_canonical(result: DiffResult) -> None:
    payload = result.to_dict()
    assert payload == json.loads(result.canonical_bytes())
    assert payload["status"] == result.status.value
    assert payload["report"] == result.report.to_dict()
    assert result.report.to_dict() == json.loads(result.report.canonical_bytes())


def test_diff_ir_reports_structural_behavioral_and_impact_in_one_call() -> None:
    before, after = _changed_pair()
    result = diff_ir(DeclaredRevision("before", before), DeclaredRevision("after", after))

    assert result.status is DiffStatus.CHANGED
    assert result.report.evaluated
    assert result.structural_deltas
    assert result.behavioral_deltas
    assert result.impact is not None
    assert result.impact.changed
    assert result.impact.affected
    kinds = {item.diagnostic_kind for item in result.report.diagnostics}
    assert DiagnosticKind.STRUCTURAL_DELTA in kinds
    assert DiagnosticKind.BEHAVIORAL_DELTA in kinds
    assert result.report.to_dict()["dependencyImpact"] == result.impact.to_dict()
    # Observed deltas carry no compatibility or policy verdict.
    assert all(
        item.read_impact is Impact.UNDETERMINED
        for item in result.report.diagnostics
        if item.diagnostic_kind
        in (DiagnosticKind.STRUCTURAL_DELTA, DiagnosticKind.BEHAVIORAL_DELTA)
    )
    _assert_canonical(result)


def test_diff_ir_distinguishes_unchanged_from_changed_and_not_evaluated() -> None:
    document = _real_ir()
    unchanged = diff_ir(DeclaredRevision("before", document), DeclaredRevision("after", document))
    before, after = _changed_pair()
    changed = diff_ir(DeclaredRevision("before", before), DeclaredRevision("after", after))
    refused = diff_ir(DeclaredRevision("before", document), DeclaredRevision("after", {}))

    assert unchanged.status is DiffStatus.UNCHANGED
    assert unchanged.report.evaluated
    assert unchanged.structural_deltas == ()
    assert unchanged.behavioral_deltas == ()
    assert unchanged.impact is not None
    assert unchanged.impact.changed == ()
    assert unchanged.impact.affected == ()
    assert changed.status is DiffStatus.CHANGED
    assert refused.status is DiffStatus.NOT_EVALUATED
    assert refused.report.status is ReportStatus.NOT_EVALUATED
    assert refused.impact is None
    assert len({unchanged.status, changed.status, refused.status}) == 3
    assert (
        len({unchanged.canonical_bytes(), changed.canonical_bytes(), refused.canonical_bytes()})
        == 3
    )
    _assert_canonical(unchanged)
    _assert_canonical(changed)
    _assert_canonical(refused)


def test_diff_ir_is_reproducible_under_repeat_and_definition_permutation() -> None:
    before, after = _changed_pair()
    first = diff_ir(DeclaredRevision("before", before), DeclaredRevision("after", after))
    repeat = diff_ir(DeclaredRevision("before", before), DeclaredRevision("after", after))

    permuted_before = copy.deepcopy(before)
    permuted_after = copy.deepcopy(after)
    _reorder_definitions(permuted_before)
    _reorder_definitions(permuted_after)
    permuted = diff_ir(
        DeclaredRevision("before", permuted_before), DeclaredRevision("after", permuted_after)
    )

    assert first.status is DiffStatus.CHANGED
    assert permuted.status is DiffStatus.CHANGED
    assert first.to_dict() == repeat.to_dict() == permuted.to_dict()
    assert first.canonical_bytes() == repeat.canonical_bytes() == permuted.canonical_bytes()
    assert first.impact == permuted.impact


def test_diff_ir_accepts_raw_mappings_with_declared_revisions() -> None:
    before, after = _changed_pair()
    result = diff_ir(
        before,
        after,
        before_revision="before",
        after_revision="after",
        external_consumer_state=ExternalConsumerState.VERIFIED_EMPTY,
    )

    assert result.status is DiffStatus.CHANGED
    assert result.report.before_revision == "before"
    assert result.report.after_revision == "after"
    assert result.report.external_consumer_state is ExternalConsumerState.VERIFIED_EMPTY
    _assert_canonical(result)


def test_diff_ir_reports_clean_added_definition_as_changed() -> None:
    before = _real_ir()
    after = copy.deepcopy(before)
    _objs(after["objectTypes"]).append(
        {
            "identity": "replenishment.shipping_note",
            "version": "1.0.0",
            "kind": "ObjectType",
            "owner": {"identity": _CATALOG, "version": "1.0.0"},
            "exported": True,
            "fields": [],
        }
    )

    result = diff_ir(DeclaredRevision("before", before), DeclaredRevision("after", after))
    assert result.status is DiffStatus.CHANGED
    assert DiagnosticKind.DEFINITION_ADDED in {
        item.diagnostic_kind for item in result.report.diagnostics
    }
    _assert_canonical(result)


@pytest.mark.parametrize(
    "case",
    [
        "missing_before",
        "missing_after",
        "missing_revision",
        "empty_document",
        "non_mapping_document",
        "invalid_section",
        "kind_change_refused",
        "malformed_behavior",
    ],
)
def test_diff_ir_returns_not_evaluated_diagnostics_without_raising(case: str) -> None:
    document = _real_ir()
    before: Any = DeclaredRevision("before", document)
    after: Any = DeclaredRevision("after", document)
    if case == "missing_before":
        before = None
    elif case == "missing_after":
        after = None
    elif case == "missing_revision":
        before = document
    elif case == "empty_document":
        after = DeclaredRevision("after", {})
    elif case == "non_mapping_document":
        before = DeclaredRevision("before", cast(Any, []))
    elif case == "invalid_section":
        before = DeclaredRevision("before", {"irFormat": "codology.ir.minimal/2", "modules": []})
        after = DeclaredRevision("after", {"irFormat": "codology.ir.minimal/2", "modules": []})
    elif case == "kind_change_refused":
        after = copy.deepcopy(document)
        _structural(after, "objectTypes", "replenishment.product")["kind"] = "Value"
    elif case == "malformed_behavior":
        after = copy.deepcopy(document)
        _behavior(after, "Action", "replenishment.create_purchase_order")["permission"] = 42

    result = diff_ir(before, after)
    assert result.status is DiffStatus.NOT_EVALUATED
    assert result.report.status is ReportStatus.NOT_EVALUATED
    assert result.structural_deltas == ()
    assert result.behavioral_deltas == ()
    assert result.impact is None
    assert result.report.diagnostics
    assert any(
        item.diagnostic_kind in (DiagnosticKind.NOT_EVALUATED, DiagnosticKind.PAIRING_REFUSED)
        for item in result.report.diagnostics
    )
    _assert_canonical(result)


def test_diff_ir_missing_behavior_extension_is_not_evaluated_not_unchanged() -> None:
    before = _real_ir()
    after = copy.deepcopy(before)
    del _obj(after["extensions"])[BEHAVIOR_EXTENSION]

    result = diff_ir(DeclaredRevision("before", before), DeclaredRevision("after", after))
    assert result.status is DiffStatus.NOT_EVALUATED
    assert result.report.status is ReportStatus.NOT_EVALUATED
    assert result.structural_deltas == ()
    assert result.impact is None
    assert any(
        item.diagnostic_kind is DiagnosticKind.NOT_EVALUATED for item in result.report.diagnostics
    )
    _assert_canonical(result)
