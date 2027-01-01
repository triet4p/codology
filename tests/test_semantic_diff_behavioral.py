"""Tests for behavioral contract deltas over paired declared behavior IR."""

from __future__ import annotations

import copy
import json
from typing import cast

import pytest

from codology.evolution import (
    BEHAVIOR_EXTENSION,
    BehavioralDelta,
    BehavioralDiffResult,
    BehavioralGroup,
    DeclaredRevision,
    DiagnosticKind,
    Impact,
    MigrationNeed,
    ReadDirection,
    ReportStatus,
    diff_behavior,
    diff_structure,
)
from codology.model.structural_ir_export import canonical_structural_ir_bytes

type _Object = dict[str, object]
type _Objects = list[_Object]

_EXTENSION_POINTER = "/extensions/org.codology.behavior~11"


def _obj(value: object) -> _Object:
    return cast(_Object, value)


def _objs(value: object) -> _Objects:
    return cast(_Objects, value)


def _ref(kind: str, identity: str, version: str = "1.0.0") -> _Object:
    return {"kind": kind, "identity": identity, "version": version}


def _definition(identity: str, kind: str, **extra: object) -> _Object:
    return {
        "identity": identity,
        "version": "1.0.0",
        "kind": kind,
        "owner": {"identity": "behavior.catalog", "version": "1.0.0"},
        "exported": True,
        **extra,
    }


def _compare(operator: str, parameter: str, value: object, value_type: str = "int") -> _Object:
    return {
        "op": "compare",
        "operator": operator,
        "left": {"kind": "field", "parameter": parameter, "path": []},
        "right": {
            "kind": "literal",
            "type": {"kind": "scalar", "name": value_type},
            "value": value,
        },
    }


def _document() -> _Object:
    """A complete declared IR document with a behavior /1 extension."""
    return {
        "irFormat": "codology.ir.minimal/2",
        "modules": [
            {
                "identity": "behavior.catalog",
                "version": "1.0.0",
                "exports": [
                    _ref("ObjectType", "behavior.order"),
                    _ref("Value", "behavior.stock_request"),
                    _ref("Value", "behavior.order_payload"),
                    _ref("Composition", "behavior.stock_sources"),
                ],
            }
        ],
        "objectTypes": [
            _definition(
                "behavior.order",
                "ObjectType",
                fields=[
                    {
                        "name": "amount",
                        "type": {"kind": "scalar", "name": "int"},
                        "required": True,
                        "nullable": False,
                    },
                    {
                        "name": "note",
                        "type": {"kind": "scalar", "name": "str"},
                        "required": False,
                        "nullable": True,
                    },
                ],
            )
        ],
        "values": [
            _definition("behavior.stock_request", "Value"),
            _definition("behavior.order_payload", "Value"),
        ],
        "interfaces": [],
        "compositions": [
            _definition(
                "behavior.stock_sources",
                "Composition",
                contract=_ref("Interface", "behavior.source"),
                members=[_ref("ObjectType", "behavior.order")],
            )
        ],
        "extensions": {
            BEHAVIOR_EXTENSION: {
                "behaviorExports": [
                    _ref("Function", "behavior.available_stock"),
                    _ref("Action", "behavior.review_request"),
                    _ref("Effect", "behavior.submit_order"),
                ],
                "functions": [
                    {
                        "identity": "behavior.available_stock",
                        "version": "1.0.0",
                        "kind": "Function",
                        "owner": {"identity": "behavior.inventory", "version": "1.0.0"},
                        "params": [
                            {
                                "name": "request",
                                "type": _ref("Value", "behavior.stock_request"),
                            }
                        ],
                        "result": {"kind": "scalar", "name": "int"},
                        "reads": [_ref("ObjectType", "behavior.order")],
                        "calls": [_ref("Function", "behavior.compute_stock")],
                        "permission": "behavior.read_stock",
                        "dependency": _ref("Composition", "behavior.stock_sources"),
                    }
                ],
                "actions": [
                    {
                        "identity": "behavior.review_request",
                        "version": "1.0.0",
                        "kind": "Action",
                        "owner": {"identity": "behavior.approval_owner", "version": "1.0.0"},
                        "params": [
                            {"name": "amount", "type": {"kind": "scalar", "name": "int"}},
                            {"name": "note", "type": {"kind": "scalar", "name": "str"}},
                        ],
                        "reads": [_ref("ObjectType", "behavior.order")],
                        "writes": [],
                        "calls": [],
                        "permission": "behavior.requests.review",
                        "commitRequirement": "ATOMIC",
                        "approval": {
                            "role": "finance_director",
                            "selfApproval": False,
                            "when": {
                                "op": "all",
                                "parts": [
                                    _compare(">=", "amount", 100000),
                                    _compare("!=", "note", "", "str"),
                                ],
                            },
                        },
                        "effects": [_ref("Effect", "behavior.submit_order")],
                    }
                ],
                "effects": [
                    {
                        "identity": "behavior.submit_order",
                        "version": "1.0.0",
                        "kind": "Effect",
                        "owner": {"identity": "behavior.effect_owner", "version": "1.0.0"},
                        "payload": _ref("Value", "behavior.order_payload"),
                        "dedupKey": ["local_order_key"],
                    }
                ],
            }
        },
    }


def _extension(document: _Object) -> _Object:
    return _obj(_obj(document["extensions"])[BEHAVIOR_EXTENSION])


def _function(document: _Object) -> _Object:
    return _objs(_extension(document)["functions"])[0]


def _action(document: _Object) -> _Object:
    return _objs(_extension(document)["actions"])[0]


def _effect(document: _Object) -> _Object:
    return _objs(_extension(document)["effects"])[0]


def _diff(before: _Object, after: _Object) -> BehavioralDiffResult:
    return diff_behavior(DeclaredRevision("before", before), DeclaredRevision("after", after))


def _deltas(
    result: BehavioralDiffResult,
    delta_kind: str,
    directions: tuple[ReadDirection, ...] | None = None,
) -> tuple[BehavioralDelta, ...]:
    return tuple(
        delta
        for delta in result.deltas
        if delta.delta_kind == delta_kind
        and (directions is None or delta.read_direction in directions)
    )


def _assert_canonical(result: BehavioralDiffResult) -> None:
    before_revision = result.report.before_revision
    after_revision = result.report.after_revision

    def sort_key(item: BehavioralDelta) -> bytes:
        return canonical_structural_ir_bytes(
            {"d": item.to_diagnostic(before_revision, after_revision).to_dict()}
        )

    assert result.deltas == tuple(sorted(result.deltas, key=sort_key))
    assert result.report.diagnostics == tuple(
        sorted(
            result.report.diagnostics,
            key=lambda item: canonical_structural_ir_bytes({"d": item.to_dict()}),
        )
    )
    for diagnostic in result.report.diagnostics:
        assert diagnostic.read_impact is Impact.UNDETERMINED
        assert diagnostic.source_impact is Impact.UNDETERMINED
        assert diagnostic.migration_need is MigrationNeed.UNDETERMINED
        assert diagnostic.known_dependencies == ()
        assert diagnostic.known_consumers == ()


def test_child_revision_change_reports_exact_edge_path_values_and_reason() -> None:
    before = _document()
    after = _document()
    _obj(_objs(_function(after)["calls"])[0])["version"] = "2.0.0"
    _obj(_objs(_action(after)["effects"])[0])["version"] = "2.0.0"
    _obj(_function(after)["dependency"])["version"] = "2.0.0"
    _obj(_effect(after)["payload"])["version"] = "2.0.0"
    _obj(_objs(_function(after)["reads"])[0])["version"] = "2.0.0"
    _action(before)["writes"] = [_ref("ObjectType", "behavior.order", "1.0.0")]
    _action(after)["writes"] = [_ref("ObjectType", "behavior.order", "2.0.0")]

    result = _diff(before, after)
    _assert_canonical(result)

    expected = (
        (
            "calls_version_changed",
            f"{_EXTENSION_POINTER}/functions/behavior.inventory/behavior.available_stock/"
            "calls/Function/behavior.compute_stock",
            "Function:behavior.compute_stock@1.0.0",
            "Function:behavior.compute_stock@2.0.0",
        ),
        (
            "effects_version_changed",
            f"{_EXTENSION_POINTER}/actions/behavior.approval_owner/behavior.review_request/"
            "effects/Effect/behavior.submit_order",
            "Effect:behavior.submit_order@1.0.0",
            "Effect:behavior.submit_order@2.0.0",
        ),
        (
            "dependency_version_changed",
            f"{_EXTENSION_POINTER}/functions/behavior.inventory/behavior.available_stock/dependency",
            "Composition:behavior.stock_sources@1.0.0",
            "Composition:behavior.stock_sources@2.0.0",
        ),
        (
            "payload_version_changed",
            f"{_EXTENSION_POINTER}/effects/behavior.effect_owner/behavior.submit_order/payload",
            "Value:behavior.order_payload@1.0.0",
            "Value:behavior.order_payload@2.0.0",
        ),
        (
            "reads_version_changed",
            f"{_EXTENSION_POINTER}/functions/behavior.inventory/behavior.available_stock/"
            "reads/ObjectType/behavior.order",
            "ObjectType:behavior.order@1.0.0",
            "ObjectType:behavior.order@2.0.0",
        ),
        (
            "writes_version_changed",
            f"{_EXTENSION_POINTER}/actions/behavior.approval_owner/behavior.review_request/"
            "writes/ObjectType/behavior.order",
            "ObjectType:behavior.order@1.0.0",
            "ObjectType:behavior.order@2.0.0",
        ),
    )
    for kind, path, old_pin, new_pin in expected:
        deltas = _deltas(result, kind)
        assert deltas, kind
        assert {delta.path for delta in deltas} == {path}
        assert {delta.read_direction for delta in deltas} == {
            ReadDirection.NEW_TO_OLD,
            ReadDirection.OLD_TO_NEW,
        }
        assert all(old_pin in delta.reason and new_pin in delta.reason for delta in deltas)
        assert all(delta.undetermined is False for delta in deltas)
        assert {cast(_Object, delta.before_value)["version"] for delta in deltas} == {"1.0.0"}
        assert {cast(_Object, delta.after_value)["version"] for delta in deltas} == {"2.0.0"}


def test_approval_role_operator_and_operand_changes_are_reported_at_exact_path() -> None:
    before = _document()
    after = _document()
    approval = _obj(_action(after)["approval"])
    approval["role"] = "compliance_lead"
    approval["selfApproval"] = True
    parts = _objs(_obj(approval["when"])["parts"])
    _obj(parts[0])["operator"] = ">"
    _obj(_obj(parts[1])["right"])["value"] = "pending"

    result = _diff(before, after)
    _assert_canonical(result)
    action_root = f"{_EXTENSION_POINTER}/actions/behavior.approval_owner/behavior.review_request"

    role = _deltas(result, "approval_role_changed")
    assert len(role) == 2
    assert {delta.path for delta in role} == {f"{action_root}/approval/role"}
    assert {delta.before_value for delta in role} == {"finance_director"}
    assert {delta.after_value for delta in role} == {"compliance_lead"}
    assert {delta.read_direction for delta in role} == {
        ReadDirection.NEW_TO_OLD,
        ReadDirection.OLD_TO_NEW,
    }
    assert all(
        "finance_director" in delta.reason and "compliance_lead" in delta.reason for delta in role
    )

    flag = _deltas(result, "approval_self_approval_changed")
    assert len(flag) == 2
    assert {delta.path for delta in flag} == {f"{action_root}/approval/selfApproval"}
    assert {delta.before_value for delta in flag} == {False}
    assert {delta.after_value for delta in flag} == {True}

    operator = _deltas(result, "approval_operator_changed")
    assert len(operator) == 2
    assert len({delta.path for delta in operator}) == 1
    operator_path = operator[0].path
    assert operator_path.startswith(f"{action_root}/approval/when/all/parts/")
    assert operator_path.endswith("/operator")
    assert {delta.before_value for delta in operator} == {">="}
    assert {delta.after_value for delta in operator} == {">"}
    assert all(delta.reason for delta in operator)

    operand = _deltas(result, "approval_operand_changed")
    assert len(operand) == 2
    assert len({delta.path for delta in operand}) == 1
    assert operand[0].path.endswith("/right")
    assert {cast(_Object, delta.before_value)["value"] for delta in operand} == {""}
    assert {cast(_Object, delta.after_value)["value"] for delta in operand} == {"pending"}


def test_added_and_removed_edges_and_definitions_have_opposite_directions() -> None:
    before = _document()
    after = _document()
    _objs(_function(after)["calls"]).append(_ref("Function", "behavior.reserve_stock", "2.0.0"))
    _objs(_action(after)["effects"]).clear()
    _action(after)["permission"] = ""
    _action(after)["approval"] = None
    _objs(_extension(after)["behaviorExports"]).append(_ref("Effect", "behavior.extra_effect"))
    _objs(_extension(after)["functions"]).append(
        {
            "identity": "behavior.new_function",
            "version": "1.0.0",
            "kind": "Function",
            "owner": {"identity": "behavior.inventory", "version": "1.0.0"},
            "params": [],
            "result": {"kind": "scalar", "name": "int"},
            "reads": [],
            "calls": [],
            "permission": "behavior.read_new",
            "dependency": None,
        }
    )
    _objs(_extension(after)["effects"]).clear()

    result = _diff(before, after)
    _assert_canonical(result)
    root = f"{_EXTENSION_POINTER}/functions/behavior.inventory/behavior.available_stock"
    action_root = f"{_EXTENSION_POINTER}/actions/behavior.approval_owner/behavior.review_request"

    assert {d.path for d in _deltas(result, "calls_added")} == {
        f"{root}/calls/Function/behavior.reserve_stock"
    }
    assert all(d.read_direction is ReadDirection.NEW_TO_OLD for d in _deltas(result, "calls_added"))
    assert {d.path for d in _deltas(result, "effects_removed")} == {
        f"{action_root}/effects/Effect/behavior.submit_order"
    }
    assert all(
        d.read_direction is ReadDirection.OLD_TO_NEW for d in _deltas(result, "effects_removed")
    )
    assert {d.path for d in _deltas(result, "permission_removed")} == {f"{action_root}/permission"}
    assert all(
        d.read_direction is ReadDirection.OLD_TO_NEW for d in _deltas(result, "permission_removed")
    )
    assert {d.path for d in _deltas(result, "approval_removed")} == {f"{action_root}/approval"}
    assert all(
        d.read_direction is ReadDirection.OLD_TO_NEW for d in _deltas(result, "approval_removed")
    )
    assert {d.path for d in _deltas(result, "behavior_export_added")} == {
        f"{_EXTENSION_POINTER}/behaviorExports/Effect/behavior.extra_effect"
    }
    assert all(
        d.read_direction is ReadDirection.NEW_TO_OLD
        for d in _deltas(result, "behavior_export_added")
    )
    assert {d.path for d in _deltas(result, "function_added")} == {
        f"{_EXTENSION_POINTER}/functions/behavior.inventory/behavior.new_function"
    }
    assert {d.path for d in _deltas(result, "effect_removed")} == {
        f"{_EXTENSION_POINTER}/effects/behavior.effect_owner/behavior.submit_order"
    }
    assert all(
        d.read_direction is ReadDirection.NEW_TO_OLD for d in _deltas(result, "function_added")
    )
    assert all(
        d.read_direction is ReadDirection.OLD_TO_NEW for d in _deltas(result, "effect_removed")
    )


def test_out_of_ir_handler_change_produces_no_delta_and_no_safety_verdict() -> None:
    before = _document()
    after = _document()
    _obj(_action(after))["handlerSource"] = "def handler(self, ctx):\n    return 2\n"
    after["handlerCodeDigest"] = "sha256:changed-handler-only"
    _obj(_action(after))["pythonClass"] = "ReviewHandlerV2"

    result = _diff(before, after)
    control = _diff(before, _document())
    _assert_canonical(result)

    assert result.report.status is ReportStatus.EVALUATED
    assert result.deltas == ()
    assert result.report.canonical_bytes() == control.report.canonical_bytes()
    out_of_scope = tuple(
        item
        for item in result.report.diagnostics
        if item.diagnostic_kind is DiagnosticKind.OUT_OF_SCOPE
    )
    assert len(out_of_scope) == 1
    assert out_of_scope[0].undetermined is True
    assert out_of_scope[0].path == _EXTENSION_POINTER
    assert "not a business-safety conclusion" in out_of_scope[0].reason
    serialized = json.loads(result.report.canonical_bytes())
    assert all(
        item["readImpact"] == "undetermined" and item["sourceImpact"] == "undetermined"
        for item in serialized["diagnostics"]
    )
    assert not any(item["migrationNeed"] == "none" for item in serialized["diagnostics"])


@pytest.mark.parametrize("group", list(BehavioralGroup))
def test_every_behavioral_group_emits_deltas_from_real_ir_fields(group: BehavioralGroup) -> None:
    before = _document()
    after = _document()
    if group is BehavioralGroup.FUNCTION_CONTRACT:
        _obj(_function(after)["result"])["name"] = "str"
    elif group is BehavioralGroup.ACTION_CONTRACT:
        _action(after)["commitRequirement"] = None
    elif group is BehavioralGroup.EFFECT_CONTRACT:
        _effect(after)["dedupKey"] = ["local_order_key", "tenant"]
    elif group is BehavioralGroup.BEHAVIOR_EDGE:
        _obj(_function(after)["dependency"])["version"] = "2.0.0"
    elif group is BehavioralGroup.APPROVAL:
        _obj(_action(after)["approval"])["role"] = "audit"
    elif group is BehavioralGroup.PERMISSION:
        _action(after)["permission"] = "behavior.requests.audit"
    elif group is BehavioralGroup.BEHAVIOR_EXPORT:
        _obj(_objs(_extension(after)["behaviorExports"])[0])["version"] = "2.0.0"
    elif group is BehavioralGroup.BEHAVIOR_DEFINITION:
        _objs(_extension(after)["actions"]).clear()

    result = _diff(before, after)
    _assert_canonical(result)
    assert {delta.group for delta in result.deltas} == {group}
    assert all("[" not in delta.path and "]" not in delta.path for delta in result.deltas)


def test_array_reordering_does_not_create_fake_deltas_or_change_canonical_bytes() -> None:
    before = _document()
    after = _document()
    _obj(_objs(_function(after)["calls"])[0])["version"] = "2.0.0"
    _obj(_action(after)["approval"])["role"] = "finance_lead"
    reordered = copy.deepcopy(after)
    ext = _extension(reordered)
    for field in ("behaviorExports", "functions", "actions", "effects"):
        ext[field] = list(reversed(_objs(ext[field])))
    for record in _objs(ext["functions"]) + _objs(ext["actions"]):
        for field in ("reads", "writes", "calls", "effects"):
            if field in record and isinstance(record[field], list):
                record[field] = list(reversed(cast(list[object], record[field])))
    when = _obj(_obj(_action(reordered)["approval"])["when"])
    when["parts"] = list(reversed(_objs(when["parts"])))

    first = _diff(before, after)
    second = _diff(before, reordered)
    assert first.deltas == second.deltas
    assert first.report.canonical_bytes() == second.report.canonical_bytes()
    assert all("[" not in delta.path and "]" not in delta.path for delta in first.deltas)


def test_missing_or_ambiguity_in_behavior_ir_refuses_without_guessing() -> None:
    without_extension = _document()
    del without_extension["extensions"]
    refused = _diff(without_extension, _document())
    assert refused.report.status is ReportStatus.NOT_EVALUATED
    assert refused.deltas == ()
    assert any(
        item.diagnostic_kind is DiagnosticKind.NOT_EVALUATED for item in refused.report.diagnostics
    )

    duplicate = _document()
    _objs(_extension(duplicate)["actions"]).append(copy.deepcopy(_action(duplicate)))
    refused_duplicate = _diff(_document(), duplicate)
    assert refused_duplicate.report.status is ReportStatus.NOT_EVALUATED
    assert refused_duplicate.deltas == ()

    rename = _document()
    _function(rename)["identity"] = "behavior.available_stock_renamed"
    refused_rename = _diff(_document(), rename)
    assert refused_rename.report.status is ReportStatus.NOT_EVALUATED
    assert refused_rename.deltas == ()


def test_not_evaluated_pairing_produces_no_behavioral_delta() -> None:
    before = _document()
    after = _document()
    del after["modules"]
    result = _diff(before, after)
    assert result.report.status is ReportStatus.NOT_EVALUATED
    assert result.deltas == ()


def test_diff_structure_wiring_is_additive_and_preserves_structural_report() -> None:
    before = _document()
    after = _document()
    _obj(_function(after)["dependency"])["version"] = "2.0.0"
    result = diff_structure(DeclaredRevision("before", before), DeclaredRevision("after", after))
    behavioral = _diff(before, after)
    assert result.behavioral_deltas == behavioral.deltas
    assert all(
        item.diagnostic_kind is DiagnosticKind.BEHAVIORAL_DELTA
        for item in result.report.diagnostics
        if item.path.startswith(_EXTENSION_POINTER) and item.delta_kind is not None
    )
    assert any(
        item.diagnostic_kind is DiagnosticKind.OUT_OF_SCOPE for item in result.report.diagnostics
    )
    without_before = copy.deepcopy(before)
    without_after = copy.deepcopy(after)
    del without_before["extensions"]
    del without_after["extensions"]
    plain = diff_structure(
        DeclaredRevision("before", without_before), DeclaredRevision("after", without_after)
    )
    assert result.deltas == plain.deltas
    assert plain.behavioral_deltas == ()
    assert not any(
        item.diagnostic_kind is DiagnosticKind.OUT_OF_SCOPE for item in plain.report.diagnostics
    )


def test_declared_order_changes_are_reported_without_read_direction() -> None:
    before = _document()
    after = _document()
    _action(after)["params"] = list(reversed(_objs(_action(after)["params"])))
    _effect(before)["dedupKey"] = ["local_order_key", "tenant"]
    _effect(after)["dedupKey"] = ["tenant", "local_order_key"]

    result = _diff(before, after)
    _assert_canonical(result)
    action_root = f"{_EXTENSION_POINTER}/actions/behavior.approval_owner/behavior.review_request"
    effect_root = f"{_EXTENSION_POINTER}/effects/behavior.effect_owner/behavior.submit_order"

    params = _deltas(result, "param_order_changed")
    assert len(params) == 1
    assert params[0].path == f"{action_root}/params"
    assert params[0].before_value == ["amount", "note"]
    assert params[0].after_value == ["note", "amount"]
    assert params[0].read_direction is ReadDirection.NOT_APPLICABLE
    assert params[0].undetermined is True

    dedup = _deltas(result, "dedup_key_order_changed")
    assert len(dedup) == 1
    assert dedup[0].path == f"{effect_root}/dedupKey"
    assert dedup[0].read_direction is ReadDirection.NOT_APPLICABLE
    assert dedup[0].undetermined is True


def test_nested_approval_predicate_change_and_permission_addition_are_reported() -> None:
    before = _document()
    after = _document()
    action = _action(after)
    action["permission"] = "behavior.requests.audit"
    when = _obj(_obj(action["approval"])["when"])
    parts = _objs(when["parts"])
    parts.append({"op": "not", "operand": _compare("==", "amount", 0)})

    result = _diff(before, after)
    _assert_canonical(result)
    action_root = f"{_EXTENSION_POINTER}/actions/behavior.approval_owner/behavior.review_request"

    permission = _deltas(result, "permission_changed")
    assert {d.path for d in permission} == {f"{action_root}/permission"}
    assert {d.before_value for d in permission} == {"behavior.requests.review"}
    assert {d.after_value for d in permission} == {"behavior.requests.audit"}
    assert {d.read_direction for d in permission} == {
        ReadDirection.NEW_TO_OLD,
        ReadDirection.OLD_TO_NEW,
    }

    added = _deltas(result, "approval_predicate_added")
    assert {d.read_direction for d in added} == {ReadDirection.NEW_TO_OLD}
    assert {d.path for d in added} == {f"{action_root}/approval/when/all/parts/not"}
    assert all("[" not in d.path and "]" not in d.path for d in added)


@pytest.mark.parametrize(
    "probe",
    [
        "duplicate_calls_ref",
        "unknown_approval_op",
        "non_string_permission",
        "missing_params",
        "missing_approval_role",
        "duplicate_dedup_key",
    ],
)
def test_malformed_compare_phase_ir_yields_not_evaluated_without_raising(probe: str) -> None:
    before = _document()
    after = _document()
    if probe == "duplicate_calls_ref":
        _objs(_function(after)["calls"]).append(_ref("Function", "behavior.compute_stock"))
    elif probe == "unknown_approval_op":
        _obj(_action(after)["approval"])["when"] = {"op": "xor", "parts": []}
    elif probe == "non_string_permission":
        _action(after)["permission"] = 42
    elif probe == "missing_params":
        del _action(after)["params"]
    elif probe == "missing_approval_role":
        del _obj(_action(after)["approval"])["role"]
    elif probe == "duplicate_dedup_key":
        _effect(after)["dedupKey"] = ["local_order_key", "local_order_key"]

    result = _diff(before, after)
    assert result.report.status is ReportStatus.NOT_EVALUATED
    assert result.deltas == ()
    assert any(
        item.diagnostic_kind is DiagnosticKind.NOT_EVALUATED for item in result.report.diagnostics
    )
    assert any(
        item.diagnostic_kind is DiagnosticKind.OUT_OF_SCOPE for item in result.report.diagnostics
    )

    structural = diff_structure(
        DeclaredRevision("before", before), DeclaredRevision("after", after)
    )
    assert structural.report.status is ReportStatus.NOT_EVALUATED
    assert structural.deltas == ()
    assert structural.behavioral_deltas == ()


def test_pure_param_addition_does_not_emit_param_order_change() -> None:
    before = _document()
    after = _document()
    _objs(_action(after)["params"]).append(
        {"name": "limit", "type": {"kind": "scalar", "name": "int"}}
    )

    result = _diff(before, after)
    _assert_canonical(result)
    assert {delta.delta_kind for delta in result.deltas} == {"param_added"}
    assert _deltas(result, "param_order_changed") == ()


def test_report_diagnostics_match_canonical_delta_projection() -> None:
    before = _document()
    after = _document()
    _obj(_action(after)["approval"])["role"] = "audit"
    _obj(_objs(_function(after)["calls"])[0])["version"] = "2.0.0"
    result = _diff(before, after)
    projected = tuple(
        delta.to_diagnostic(result.report.before_revision, result.report.after_revision)
        for delta in result.deltas
    )
    report_deltas = tuple(
        item
        for item in result.report.diagnostics
        if item.diagnostic_kind is DiagnosticKind.BEHAVIORAL_DELTA
    )
    assert report_deltas == projected
    _assert_canonical(result)
