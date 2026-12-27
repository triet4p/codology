from __future__ import annotations

import copy
import json
import math
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest

from codology.model._structural_ir_types import StructuralKey, StructuralReference
from codology.model.behavior_ir import (
    ActionDefinition,
    ApprovalAll,
    ApprovalAny,
    ApprovalComparison,
    ApprovalField,
    ApprovalLiteral,
    ApprovalNot,
    BehaviorReference,
    BehaviorReferenceType,
    BehaviorScalarType,
    EffectDefinition,
    FunctionDefinition,
    StructuralIrError,
    read_behavior_ir,
)
from codology.model.structural_ir import read_structural_ir

_FIXTURE = Path(__file__).parent / "fixtures" / "behavior-ir-reader.json"
_FUNCTION_ORACLE = Path(__file__).parent / "fixtures" / "behavior-ir-function-query.json"
_ACTION_ORACLE = Path(__file__).parent / "fixtures" / "behavior-ir-action-query.json"
_EFFECT_ORACLE = Path(__file__).parent / "fixtures" / "behavior-ir-effect-query.json"
_APPROVAL_ORACLE = Path(__file__).parent / "fixtures" / "behavior-ir-approval-query.json"
_NUMBERS_FIXTURE = Path(__file__).parent / "fixtures" / "behavior-ir-approval-jcs-numbers.json"
_EXTENSION = "org.codology.behavior/1"


def _raw_document() -> dict[str, object]:
    decoded = json.loads(_FIXTURE.read_text(encoding="utf-8"))
    assert isinstance(decoded, dict)
    return cast(dict[str, object], decoded)


def _payload(document: dict[str, object]) -> str:
    return json.dumps(document, ensure_ascii=False)


def _behavior(document: dict[str, object]) -> dict[str, object]:
    extensions = cast(Mapping[str, object], document["extensions"])
    return cast(dict[str, object], extensions[_EXTENSION])


def _records(document: dict[str, object], section: str) -> list[dict[str, object]]:
    return cast(list[dict[str, object]], _behavior(document)[section])


def _record(document: dict[str, object], section: str, identity: str) -> dict[str, object]:
    return next(record for record in _records(document, section) if record["identity"] == identity)


def _fixture_payload() -> str:
    return _payload(_raw_document())


def _numeric_literal_results(payload: str) -> list[tuple[str, bool | float | int | str]]:
    document = read_behavior_ir(payload)
    action = document.action("behavior.review_request", "1.0.0")
    assert action is not None and action.approval is not None
    assert isinstance(action.approval.when, ApprovalAll)
    results: list[tuple[str, bool | float | int | str]] = []
    for predicate in action.approval.when.parts:
        assert isinstance(predicate, ApprovalComparison)
        assert isinstance(predicate.right, ApprovalLiteral)
        results.append((predicate.right.type, predicate.right.value))
    return results


def _reference_wire(ref: StructuralReference | BehaviorReference) -> dict[str, str]:
    return {"kind": ref.kind, "identity": ref.identity, "version": ref.version}


def _owner_wire(owner: StructuralKey) -> dict[str, str]:
    return {"identity": owner.identity, "version": owner.version}


def _type_wire(descriptor: BehaviorScalarType | BehaviorReferenceType) -> dict[str, object]:
    if isinstance(descriptor, BehaviorScalarType):
        return {"kind": "scalar", "name": descriptor.name}
    return {"kind": descriptor.kind, "target": _reference_wire(descriptor.target)}


def _operand_wire(operand: ApprovalField | ApprovalLiteral) -> dict[str, object]:
    if isinstance(operand, ApprovalField):
        return {"kind": "field", "parameter": operand.parameter, "path": list(operand.path)}
    return {
        "kind": "literal",
        "type": {"kind": "scalar", "name": operand.type},
        "value": operand.value,
    }


def _predicate_wire(predicate: object) -> dict[str, object]:
    if isinstance(predicate, ApprovalComparison):
        return {
            "op": "compare",
            "operator": predicate.operator,
            "left": _operand_wire(predicate.left),
            "right": _operand_wire(predicate.right),
        }
    if isinstance(predicate, ApprovalAll):
        return {"op": "all", "parts": [_predicate_wire(part) for part in predicate.parts]}
    if isinstance(predicate, ApprovalAny):
        return {"op": "any", "parts": [_predicate_wire(part) for part in predicate.parts]}
    assert isinstance(predicate, ApprovalNot)
    return {"op": "not", "operand": _predicate_wire(predicate.operand)}


def _approval_wire(approval: object) -> dict[str, object] | None:
    if approval is None:
        return None
    from codology.model.behavior_ir import ApprovalDefinition

    assert isinstance(approval, ApprovalDefinition)
    return {
        "role": approval.role,
        "selfApproval": approval.self_approval,
        "when": _predicate_wire(approval.when),
    }


def _function_wire(function: FunctionDefinition) -> dict[str, object]:
    return {
        "identity": function.identity,
        "version": function.version,
        "kind": "Function",
        "owner": _owner_wire(function.owner),
        "params": [{"name": item.name, "type": _type_wire(item.type)} for item in function.params],
        "result": _type_wire(function.result),
        "reads": [_reference_wire(item) for item in function.reads],
        "calls": [_reference_wire(item) for item in function.calls],
        "permission": function.permission,
        "dependency": None if function.dependency is None else _reference_wire(function.dependency),
    }


def _action_wire(action: ActionDefinition) -> dict[str, object]:
    return {
        "identity": action.identity,
        "version": action.version,
        "kind": "Action",
        "owner": _owner_wire(action.owner),
        "params": [{"name": item.name, "type": _type_wire(item.type)} for item in action.params],
        "reads": [_reference_wire(item) for item in action.reads],
        "writes": [_reference_wire(item) for item in action.writes],
        "calls": [_reference_wire(item) for item in action.calls],
        "permission": action.permission,
        "commitRequirement": action.commit_requirement,
        "approval": _approval_wire(action.approval),
        "effects": [_reference_wire(item) for item in action.effects],
    }


def _effect_wire(effect: EffectDefinition) -> dict[str, object]:
    return {
        "identity": effect.identity,
        "version": effect.version,
        "kind": "Effect",
        "owner": _owner_wire(effect.owner),
        "payload": _reference_wire(effect.payload),
        "dedupKey": list(effect.dedup_key),
    }


def _oracle(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def test_exporter_jcs_numeric_bytes_roundtrip_as_typed_query_values() -> None:
    canonical = _NUMBERS_FIXTURE.read_text(encoding="utf-8")
    expected = [
        ("float", 1.0),
        ("float", 1e20),
        ("float", 1e-7),
        ("float", 0.0),
        ("int", 1),
        ("int", -7),
        ("int", 9007199254740991),
    ]
    expected_value_types = [float, float, float, float, int, int, int]

    for payload in (canonical, _noncanonical_jcs_numeric_payload(canonical)):
        actual = _numeric_literal_results(payload)
        assert actual == expected
        assert [type(value) for _, value in actual] == expected_value_types
        assert isinstance(actual[3][1], float)
        assert math.copysign(1.0, actual[3][1]) == 1.0


def _noncanonical_jcs_numeric_payload(payload: str) -> str:
    replacements = (
        ('"name":"float"},"value":1}', '"name":"float"},"value":1.0}'),
        (
            '"name":"float"},"value":100000000000000000000}',
            '"name":"float"},"value":1e20}',
        ),
        ('"name":"float"},"value":1e-7}', '"name":"float"},"value":0.0000001}'),
        ('"name":"float"},"value":0}', '"name":"float"},"value":-0.0}'),
        ('"name":"int"},"value":1}', '"name":"int"},"value":1e0}'),
        ('"name":"int"},"value":-7}', '"name":"int"},"value":-7.0}'),
    )
    for canonical, handwritten in replacements:
        assert canonical in payload
        payload = payload.replace(canonical, handwritten, 1)
    return payload


def test_numeric_reader_rejects_nonintegral_unsafe_and_nonfinite_values() -> None:
    canonical = _NUMBERS_FIXTURE.read_text(encoding="utf-8")
    nonintegral = canonical.replace('"name":"int"},"value":1}', '"name":"int"},"value":1.5}', 1)
    with pytest.raises(StructuralIrError) as raised:
        read_behavior_ir(nonintegral)
    assert raised.value.code == "invalid_behavior_value"
    assert raised.value.path.endswith("/approval/when/parts/4/right/value")

    unsafe = canonical.replace(
        '"name":"int"},"value":9007199254740991}',
        '"name":"int"},"value":9007199254740992}',
        1,
    )
    with pytest.raises(StructuralIrError) as raised:
        read_behavior_ir(unsafe)
    assert raised.value.code == "invalid_behavior_value"
    assert raised.value.path.endswith("/approval/when/parts/6/right/value")

    nonfinite = canonical.replace('"name":"float"},"value":1}', '"name":"float"},"value":1e400}', 1)
    with pytest.raises(StructuralIrError) as raised:
        read_behavior_ir(nonfinite)
    assert raised.value.code == "invalid_json"


def test_hand_authored_queries_match_exporter_oracles_and_expose_typed_results() -> None:
    payload = _fixture_payload()
    document = read_behavior_ir(payload)

    function = document.function("behavior.available_stock", "1.0.0")
    assert function is not None
    assert _function_wire(function) == _oracle(_FUNCTION_ORACLE)
    assert [param.name for param in function.params] == ["source", "request"]
    assert function.result == BehaviorScalarType("int")
    assert function.permission == "behavior.read_stock"
    assert function.dependency == StructuralReference(
        "Composition", "behavior.stock_sources", "1.0.0"
    )

    action = document.action("behavior.place_order", "1.0.0")
    assert action is not None
    assert _action_wire(action) == _oracle(_ACTION_ORACLE)
    assert action.writes == ()
    assert action.calls == (BehaviorReference("Action", "behavior.create_order", "1.0.0"),)
    assert document.action("behavior.place_order", "1.0") is None

    effect_action = document.action("behavior.send_order", "1.0.0")
    effect = document.effect("behavior.submit_order", "1.0.0")
    assert effect_action is not None and effect is not None
    effect_oracle = cast(Mapping[str, object], _oracle(_EFFECT_ORACLE))
    assert _action_wire(effect_action) == effect_oracle["action"]
    assert _effect_wire(effect) == effect_oracle["effect"]
    payload_value = document.structural.value("behavior.order_payload", "1.0.0")
    assert payload_value is not None
    assert [field.name for field in payload_value.fields] == ["local_order_key", "request_key"]
    assert effect.owner == StructuralKey("behavior.effect_owner", "1.0.0")
    assert effect.dedup_key == ("local_order_key",)

    approval_action = document.action("behavior.review_request", "1.0.0")
    assert approval_action is not None and approval_action.approval is not None
    assert _approval_wire(approval_action.approval) == _oracle(_APPROVAL_ORACLE)
    assert approval_action.approval.role == "finance_director"
    assert approval_action.approval.self_approval is False
    tree = approval_action.approval.when
    assert isinstance(tree, ApprovalAll)
    assert isinstance(tree.parts[0], ApprovalComparison)
    assert tree.parts[0].operator == ">="
    assert isinstance(tree.parts[2], ApprovalAny)
    assert isinstance(tree.parts[3], ApprovalNot)
    assert isinstance(tree.parts[0].left, ApprovalField)
    assert tree.parts[0].left.scalar_type == "int"
    assert isinstance(tree.parts[0].right, ApprovalLiteral)
    assert tree.parts[0].right.value == 100_000

    assert read_structural_ir(payload).module("behavior.inventory", "1.0.0") is not None


def test_single_attribute_mutations_are_visible_in_exact_queries() -> None:
    baseline = read_behavior_ir(_fixture_payload())

    changed_permission = _raw_document()
    _record(changed_permission, "functions", "behavior.available_stock")["permission"] = (
        "behavior.inspect_stock"
    )
    function = read_behavior_ir(_payload(changed_permission)).function(
        "behavior.available_stock", "1.0.0"
    )
    original_function = baseline.function("behavior.available_stock", "1.0.0")
    assert function is not None and original_function is not None
    assert function.permission == "behavior.inspect_stock"
    assert replace(function, permission=original_function.permission) == original_function

    changed_read = _raw_document()
    parent = _record(changed_read, "actions", "behavior.place_order")
    parent["reads"] = [
        {"kind": "ObjectType", "identity": "behavior.purchase_order", "version": "1.0.0"}
    ]
    action = read_behavior_ir(_payload(changed_read)).action("behavior.place_order", "1.0.0")
    original_action = baseline.action("behavior.place_order", "1.0.0")
    assert action is not None and original_action is not None
    assert action.reads == (StructuralReference("ObjectType", "behavior.purchase_order", "1.0.0"),)
    assert action.writes == ()
    assert replace(action, reads=original_action.reads) == original_action

    changed_owner = _raw_document()
    _record(changed_owner, "effects", "behavior.submit_order")["owner"] = {
        "identity": "behavior.action_inventory",
        "version": "1.0.0",
    }
    effect = read_behavior_ir(_payload(changed_owner)).effect("behavior.submit_order", "1.0.0")
    original_effect = baseline.effect("behavior.submit_order", "1.0.0")
    assert effect is not None and original_effect is not None
    assert effect.owner == StructuralKey("behavior.action_inventory", "1.0.0")
    assert replace(effect, owner=original_effect.owner) == original_effect

    changed_dedup = _raw_document()
    _record(changed_dedup, "effects", "behavior.submit_order")["dedupKey"] = ["request_key"]
    effect = read_behavior_ir(_payload(changed_dedup)).effect("behavior.submit_order", "1.0.0")
    original_effect = baseline.effect("behavior.submit_order", "1.0.0")
    assert effect is not None and original_effect is not None
    assert effect.dedup_key == ("request_key",)
    assert replace(effect, dedup_key=original_effect.dedup_key) == original_effect

    changed_operator = _raw_document()
    review = _record(changed_operator, "actions", "behavior.review_request")
    approval = cast(dict[str, object], review["approval"])
    when = cast(dict[str, object], approval["when"])
    first = cast(dict[str, object], cast(list[object], when["parts"])[0])
    first["operator"] = ">"
    action = read_behavior_ir(_payload(changed_operator)).action("behavior.review_request", "1.0.0")
    assert action is not None and action.approval is not None
    assert isinstance(action.approval.when, ApprovalAll)
    assert isinstance(action.approval.when.parts[0], ApprovalComparison)
    assert action.approval.when.parts[0].operator == ">"
    baseline_approval_action = baseline.action("behavior.review_request", "1.0.0")
    assert baseline_approval_action is not None and baseline_approval_action.approval is not None
    original_tree = baseline_approval_action.approval.when
    assert isinstance(original_tree, ApprovalAll)
    original_first = original_tree.parts[0]
    assert isinstance(original_first, ApprovalComparison)
    changed_first = replace(action.approval.when.parts[0], operator=original_first.operator)
    restored_tree = replace(
        action.approval.when, parts=(changed_first, *action.approval.when.parts[1:])
    )
    assert restored_tree == original_tree

    assert baseline.function("behavior.available_stock", "1.0.0") is not None


Mutation = Callable[[dict[str, object]], None]


def _unknown_extension_field(document: dict[str, object]) -> None:
    _behavior(document)["future"] = True


def _unknown_record_field(document: dict[str, object]) -> None:
    _record(document, "functions", "behavior.available_stock")["future"] = True


def _unknown_descriptor(document: dict[str, object]) -> None:
    params = cast(
        list[dict[str, object]],
        _record(document, "functions", "behavior.available_stock")["params"],
    )
    cast(dict[str, object], params[0]["type"])["kind"] = "opaque"


def _duplicate_reads(document: dict[str, object]) -> None:
    reads = cast(list[object], _record(document, "functions", "behavior.available_stock")["reads"])
    reads.append(copy.deepcopy(reads[0]))


def _bad_record_kind(document: dict[str, object]) -> None:
    _record(document, "functions", "behavior.available_stock")["kind"] = "Unknown"


def _bad_descriptor_target_kind(document: dict[str, object]) -> None:
    params = cast(
        list[dict[str, object]],
        _record(document, "functions", "behavior.available_stock")["params"],
    )
    target = cast(dict[str, object], cast(dict[str, object], params[0]["type"])["target"])
    target["kind"] = "Value"


def _bad_descriptor_target_revision(document: dict[str, object]) -> None:
    params = cast(
        list[dict[str, object]],
        _record(document, "functions", "behavior.available_stock")["params"],
    )
    target = cast(dict[str, object], cast(dict[str, object], params[1]["type"])["target"])
    target["version"] = "2.0.0"


def _bad_call_kind(document: dict[str, object]) -> None:
    call = cast(
        dict[str, object],
        cast(list[object], _record(document, "actions", "behavior.place_order")["calls"])[0],
    )
    call["kind"] = "Effect"


def _duplicate_calls(document: dict[str, object]) -> None:
    calls = cast(list[object], _record(document, "actions", "behavior.place_order")["calls"])
    calls.append(copy.deepcopy(calls[0]))


def _duplicate_exports(document: dict[str, object]) -> None:
    behavior = _behavior(document)
    exports = cast(list[object], behavior["behaviorExports"])
    exports.append(copy.deepcopy(exports[0]))


def _unknown_operator(document: dict[str, object]) -> None:
    approval = cast(
        dict[str, object], _record(document, "actions", "behavior.review_request")["approval"]
    )
    when = cast(dict[str, object], approval["when"])
    first = cast(dict[str, object], cast(list[object], when["parts"])[0])
    first["operator"] = "contains"


def _wrong_literal_type(document: dict[str, object]) -> None:
    approval = cast(
        dict[str, object], _record(document, "actions", "behavior.review_request")["approval"]
    )
    when = cast(dict[str, object], approval["when"])
    first = cast(dict[str, object], cast(list[object], when["parts"])[0])
    right = cast(dict[str, object], first["right"])
    right["value"] = True


def _missing_field_path(document: dict[str, object]) -> None:
    approval = cast(
        dict[str, object], _record(document, "actions", "behavior.review_request")["approval"]
    )
    when = cast(dict[str, object], approval["when"])
    first = cast(dict[str, object], cast(list[object], when["parts"])[0])
    left = cast(dict[str, object], first["left"])
    left["path"] = ["missing"]


def _bad_dependency_revision(document: dict[str, object]) -> None:
    dependency = cast(
        dict[str, object], _record(document, "functions", "behavior.available_stock")["dependency"]
    )
    dependency["version"] = "9.0.0"


def _bad_dependency_kind(document: dict[str, object]) -> None:
    dependency = cast(
        dict[str, object], _record(document, "functions", "behavior.available_stock")["dependency"]
    )
    dependency["kind"] = "Value"


def _missing_nullable_field(document: dict[str, object]) -> None:
    del _record(document, "actions", "behavior.place_order")["commitRequirement"]


def _bad_dedup_field(document: dict[str, object]) -> None:
    _record(document, "effects", "behavior.submit_order")["dedupKey"] = ["request_id"]


def _bad_call_revision(document: dict[str, object]) -> None:
    call = cast(
        dict[str, object],
        cast(list[object], _record(document, "actions", "behavior.place_order")["calls"])[0],
    )
    call["version"] = "2.0.0"


@pytest.mark.parametrize(
    ("mutate", "code", "path_suffix"),
    (
        (_unknown_extension_field, "unknown_behavior_field", "/future"),
        (_unknown_record_field, "unknown_behavior_field", "/future"),
        (_unknown_descriptor, "unsupported_behavior_descriptor", "/params/0/type/kind"),
        (_duplicate_reads, "duplicate_behavior_reference", "/reads/1"),
        (_duplicate_calls, "duplicate_behavior_reference", "/calls/1"),
        (_bad_record_kind, "invalid_behavior_kind", "/kind"),
        (_bad_descriptor_target_kind, "invalid_reference_kind", "/params/0/type/target/kind"),
        (_bad_descriptor_target_revision, "missing_structural_reference", "/params/1/type/target"),
        (_bad_call_kind, "invalid_reference_kind", "/calls/0/kind"),
        (_duplicate_exports, "duplicate_behavior_reference", "/behaviorExports/6"),
        (_unknown_operator, "invalid_behavior_value", "/approval/when/parts/0/operator"),
        (_wrong_literal_type, "invalid_behavior_value", "/approval/when/parts/0/right/value"),
        (_missing_field_path, "invalid_behavior_value", "/approval/when/parts/0/left/path"),
        (_bad_dependency_revision, "missing_structural_reference", "/dependency"),
        (_bad_dependency_kind, "invalid_reference_kind", "/dependency/kind"),
        (_missing_nullable_field, "missing_behavior_field", "/commitRequirement"),
        (_bad_dedup_field, "invalid_dedup_key", "/dedupKey/0"),
        (_bad_call_revision, "missing_behavior_reference", "/calls"),
    ),
)
def test_invalid_behavior_facts_fail_closed_before_catalog(
    mutate: Mutation, code: str, path_suffix: str
) -> None:
    document = _raw_document()
    mutate(document)
    with pytest.raises(StructuralIrError) as raised:
        read_behavior_ir(_payload(document))
    assert raised.value.code == code
    assert raised.value.path.endswith(path_suffix)


@pytest.mark.parametrize(
    ("location", "field_name"),
    (
        ("extension", "handler"),
        ("function", "code"),
        ("action", "credentials"),
        ("action", "session"),
        ("action", "grants"),
        ("effect", "connection"),
        ("effect", "configSecret"),
        ("extension", "password"),
        ("extension", "secret"),
        ("extension", "token"),
        ("extension", "apiKey"),
        ("extension", "privateKey"),
        ("extension", "principal"),
        ("extension", "database"),
        ("extension", "connectionString"),
        ("extension", "liveGrant"),
        ("extension", "roleBinding"),
        ("extension", "authorization"),
        ("extension", "intent"),
        ("extension", "ledger"),
        ("extension", "receipt"),
        ("extension", "execution"),
    ),
)
def test_behavior_reader_rejects_executable_and_live_authority_fields(
    location: str, field_name: str
) -> None:
    document = _raw_document()
    if location == "extension":
        target = _behavior(document)
    elif location == "function":
        target = _record(document, "functions", "behavior.available_stock")
    elif location == "action":
        target = _record(document, "actions", "behavior.place_order")
    else:
        target = _record(document, "effects", "behavior.submit_order")
    target[field_name] = "inert test data"

    with pytest.raises(StructuralIrError) as raised:
        read_behavior_ir(_payload(document))
    assert raised.value.code == "unknown_behavior_field"
    assert raised.value.path.endswith(f"/{field_name}")


def test_structural_only_and_unknown_behavior_versions_do_not_yield_catalogs() -> None:
    structural_only = _raw_document()
    del structural_only["extensions"]
    assert read_structural_ir(_payload(structural_only)).modules
    with pytest.raises(StructuralIrError) as missing:
        read_behavior_ir(_payload(structural_only))
    assert missing.value.code == "behavior_extension_missing"

    future_version = _raw_document()
    extensions = cast(dict[str, object], future_version["extensions"])
    extensions["org.codology.behavior/2"] = extensions.pop(_EXTENSION)
    with pytest.raises(StructuralIrError) as unsupported:
        read_behavior_ir(_payload(future_version))
    assert unsupported.value.code == "unsupported_behavior_extension"
    assert unsupported.value.path == "/extensions/org.codology.behavior~12"


def test_structural_reader_still_ignores_behavior_extension_contents() -> None:
    document = _raw_document()
    _unknown_extension_field(document)
    structural = read_structural_ir(_payload(document))
    assert structural.module("behavior.inventory", "1.0.0") is not None
