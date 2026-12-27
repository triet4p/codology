from __future__ import annotations

import importlib.util
import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Literal, Protocol, cast

import pytest

from codology.author.compiler_api import CompilerExportError, export_behavior_ir
from codology.declarations import Approval, Comparison, Param, all_of, any_of, not_
from codology.declarations import Literal as ApprovalLiteral
from codology.model.loading import ModuleDeclarations
from codology.model.snapshot import DefinitionKey
from codology.model.structural_ir import read_structural_ir
from codology.model.structural_ir_export import canonical_structural_ir_bytes

_MODEL_PATH = Path(__file__).parent / "fixtures" / "behavior_ir_function_model.py"
_QUERY_FIXTURE = Path(__file__).parent / "fixtures" / "behavior-ir-function-query.json"
_ACTION_QUERY_FIXTURE = Path(__file__).parent / "fixtures" / "behavior-ir-action-query.json"
_EFFECT_IDENTITY = "behavior.submit_order"
_EFFECT_ACTION_IDENTITY = "behavior.send_order"
_EFFECT_QUERY_FIXTURE = Path(__file__).parent / "fixtures" / "behavior-ir-effect-query.json"
_APPROVAL_MODEL_PATH = Path(__file__).parent / "fixtures" / "behavior_ir_approval_model.py"
_APPROVAL_QUERY_FIXTURE = Path(__file__).parent / "fixtures" / "behavior-ir-approval-query.json"
_APPROVAL_NUMBERS_FIXTURE = (
    Path(__file__).parent / "fixtures" / "behavior-ir-approval-jcs-numbers.json"
)
_APPROVAL_ACTION_IDENTITY = "behavior.review_request"
_FUNCTION_IDENTITY = "behavior.available_stock"
_ACTION_PARENT_IDENTITY = "behavior.place_order"
_ACTION_CHILD_IDENTITY = "behavior.create_order"
_EXTENSION = "org.codology.behavior/1"
type _GroupsAndRoots = tuple[tuple[ModuleDeclarations, ...], tuple[DefinitionKey, ...]]


class _FunctionFixture(Protocol):
    def build_function_model(
        self,
        *,
        alternate_read: bool = False,
        include_helper_call: bool = False,
        duplicate_read: bool = False,
        duplicate_call: bool = False,
        permission: str = "behavior.read_stock",
    ) -> _GroupsAndRoots: ...

    def build_invalid_dependency_model(
        self,
        target_kind: Literal["wrong_kind", "not_exported"],
    ) -> _GroupsAndRoots: ...


class _ActionFixture(Protocol):
    def build_action_model(
        self,
        *,
        call_target: str | None = None,
        duplicate_read: bool = False,
        duplicate_write: bool = False,
        duplicate_call: bool = False,
    ) -> _GroupsAndRoots: ...


class _EffectFixture(Protocol):
    def build_effect_model(
        self,
        *,
        dedup_key: tuple[str, ...] = ("local_order_key",),
        effect_owner: str = "behavior.effect_owner",
        effect_exported: bool = True,
        payload_target: Literal["valid", "missing", "wrong_kind"] = "valid",
        duplicate_effect: bool = False,
    ) -> _GroupsAndRoots: ...


class _ApprovalFixture(Protocol):
    def build_approval_model(self, *, approval: Approval | None) -> _GroupsAndRoots: ...


def _fixture_module() -> _FunctionFixture:
    spec = importlib.util.spec_from_file_location("_behavior_ir_function_model", _MODEL_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return cast(_FunctionFixture, module)


def _action_fixture_module() -> _ActionFixture:
    model_path = Path(__file__).parent / "fixtures" / "behavior_ir_action_model.py"
    spec = importlib.util.spec_from_file_location("_behavior_ir_action_model", model_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return cast(_ActionFixture, module)


def _approval_fixture_module() -> _ApprovalFixture:
    spec = importlib.util.spec_from_file_location(
        "_behavior_ir_approval_model", _APPROVAL_MODEL_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return cast(_ApprovalFixture, module)


def _approval(
    *,
    operator: str = ">=",
    role: str = "finance_director",
    self_approval: bool = False,
    field_name: str = "amount",
    literal: object = 100_000,
) -> Approval:
    comparison = getattr(Param("order"), field_name) >= literal
    if operator != ">=":
        object.__setattr__(comparison, "operator", operator)
    when = all_of(
        comparison,
        Param("details").note != "",
        any_of(
            Param("details").inline.reason == "urgent",
            Comparison("==", Param("enabled"), ApprovalLiteral(True)),
        ),
        not_(Param("minimum") <= 0),
        Param("ratio") <= 1.0,
    )
    return Approval.conditional(when=when, role=role, self_approval=self_approval)


def _numeric_approval() -> Approval:
    when = all_of(
        Param("ratio") == 1.0,
        Param("ratio") == 1e20,
        Param("ratio") == 1e-7,
        Param("ratio") == -0.0,
        Param("minimum") == 1,
        Param("minimum") == -7,
        Param("minimum") == 9007199254740991,
    )
    return Approval.conditional(when=when, role="finance_director", self_approval=False)


def _projected_approval_payload(approval: Approval | None) -> bytes:
    fixture = _approval_fixture_module()
    groups, roots = fixture.build_approval_model(approval=approval)
    return export_behavior_ir(groups, roots)


def _function_record(payload: bytes) -> dict[str, object]:
    document = cast(dict[str, object], json.loads(payload))
    extensions = cast(Mapping[str, object], document["extensions"])
    behavior = cast(Mapping[str, object], extensions[_EXTENSION])
    functions = cast(list[dict[str, object]], behavior["functions"])
    return next(record for record in functions if record["identity"] == _FUNCTION_IDENTITY)


def _action_records(payload: bytes) -> list[dict[str, object]]:
    document = cast(dict[str, object], json.loads(payload))
    extensions = cast(Mapping[str, object], document["extensions"])
    behavior = cast(Mapping[str, object], extensions[_EXTENSION])
    return cast(list[dict[str, object]], behavior["actions"])


def _action_record(payload: bytes, identity: str) -> dict[str, object]:
    return next(record for record in _action_records(payload) if record["identity"] == identity)


def _effect_fixture_module() -> _EffectFixture:
    model_path = Path(__file__).parent / "fixtures" / "behavior_ir_effect_model.py"
    spec = importlib.util.spec_from_file_location("_behavior_ir_effect_model", model_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return cast(_EffectFixture, module)


def _effect_records(payload: bytes) -> list[dict[str, object]]:
    document = cast(dict[str, object], json.loads(payload))
    extensions = cast(Mapping[str, object], document["extensions"])
    behavior = cast(Mapping[str, object], extensions[_EXTENSION])
    return cast(list[dict[str, object]], behavior["effects"])


def _effect_record(payload: bytes, identity: str = _EFFECT_IDENTITY) -> dict[str, object]:
    return next(record for record in _effect_records(payload) if record["identity"] == identity)


def _projected_effect_payload(
    *,
    dedup_key: tuple[str, ...] = ("local_order_key",),
    effect_owner: str = "behavior.effect_owner",
    effect_exported: bool = True,
    payload_target: Literal["valid", "missing", "wrong_kind"] = "valid",
    duplicate_effect: bool = False,
) -> bytes:
    fixture = _effect_fixture_module()
    groups, roots = fixture.build_effect_model(
        dedup_key=dedup_key,
        effect_owner=effect_owner,
        effect_exported=effect_exported,
        payload_target=payload_target,
        duplicate_effect=duplicate_effect,
    )
    return export_behavior_ir(groups, roots)


def _projected_action_payload(
    *,
    call_target: str | None = None,
    duplicate_read: bool = False,
    duplicate_write: bool = False,
    duplicate_call: bool = False,
) -> bytes:
    fixture = _action_fixture_module()
    groups, roots = fixture.build_action_model(
        call_target=call_target,
        duplicate_read=duplicate_read,
        duplicate_write=duplicate_write,
        duplicate_call=duplicate_call,
    )
    return export_behavior_ir(groups, roots)


def _projected_payload(
    *,
    alternate_read: bool = False,
    include_helper_call: bool = False,
    permission: str = "behavior.read_stock",
) -> bytes:
    fixture = _fixture_module()
    groups, roots = fixture.build_function_model(
        alternate_read=alternate_read,
        include_helper_call=include_helper_call,
        permission=permission,
    )
    return export_behavior_ir(groups, roots)


def test_function_behavior_export_matches_hand_authored_query_fixture() -> None:
    payload = _projected_payload()
    expected = json.loads(_QUERY_FIXTURE.read_bytes())

    assert _function_record(payload) == expected
    assert read_structural_ir(payload).module("behavior.inventory", "1.0.0") is not None
    behavior = cast(
        Mapping[str, object],
        cast(Mapping[str, object], cast(dict[str, object], json.loads(payload))["extensions"])[
            _EXTENSION
        ],
    )
    assert behavior["behaviorExports"] == [
        {"kind": "Function", "identity": _FUNCTION_IDENTITY, "version": "1.0.0"}
    ]
    assert behavior["actions"] == []
    assert behavior["effects"] == []


def test_linked_function_calls_resolve_to_exported_function_records() -> None:
    payload = _projected_payload(include_helper_call=True)
    available = _function_record(payload)
    document = read_structural_ir(payload)
    assert document.module("behavior.read_helpers", "1.0.0") is not None
    raw = cast(dict[str, object], json.loads(payload))
    behavior = cast(
        Mapping[str, object],
        cast(Mapping[str, object], raw["extensions"])[_EXTENSION],
    )
    functions = cast(list[dict[str, object]], behavior["functions"])
    helper = next(record for record in functions if record["identity"] == "behavior.read_helper")

    assert available["calls"] == [
        {"kind": "Function", "identity": "behavior.read_helper", "version": "1.0.0"}
    ]
    assert helper["calls"] == []
    assert behavior["behaviorExports"] == [
        {"kind": "Function", "identity": "behavior.available_stock", "version": "1.0.0"},
        {"kind": "Function", "identity": "behavior.read_helper", "version": "1.0.0"},
    ]


def test_duplicate_read_edge_is_rejected_before_export() -> None:
    fixture = _fixture_module()
    groups, roots = fixture.build_function_model(duplicate_read=True)

    with pytest.raises(CompilerExportError) as raised:
        export_behavior_ir(groups, roots)

    diagnostic = raised.value.diagnostics[0]
    assert diagnostic.group == "ir-unsupported-fact"
    assert diagnostic.location == f"functions[{_FUNCTION_IDENTITY}@1.0.0].reads"


def test_duplicate_call_edge_is_rejected_before_export() -> None:
    fixture = _fixture_module()
    groups, roots = fixture.build_function_model(duplicate_call=True)

    with pytest.raises(CompilerExportError) as raised:
        export_behavior_ir(groups, roots)

    diagnostic = raised.value.diagnostics[0]
    assert diagnostic.group == "ir-unsupported-fact"
    assert diagnostic.location == f"functions[{_FUNCTION_IDENTITY}@1.0.0].calls"


def test_one_read_source_edge_changes_only_the_function_reads_query() -> None:
    baseline = _function_record(_projected_payload())
    changed = _function_record(_projected_payload(alternate_read=True))

    assert baseline["reads"] == [
        {"kind": "ObjectType", "identity": "behavior.primary_source", "version": "1.0.0"}
    ]
    assert changed["reads"] == [
        {"kind": "ObjectType", "identity": "behavior.backup_source", "version": "1.0.0"}
    ]
    assert {key: value for key, value in baseline.items() if key != "reads"} == {
        key: value for key, value in changed.items() if key != "reads"
    }


def test_one_permission_label_change_changes_only_the_permission_query() -> None:
    baseline = _function_record(_projected_payload())
    changed = _function_record(_projected_payload(permission="behavior.read_stock.alt"))

    assert baseline["permission"] == "behavior.read_stock"
    assert changed["permission"] == "behavior.read_stock.alt"
    assert {key: value for key, value in baseline.items() if key != "permission"} == {
        key: value for key, value in changed.items() if key != "permission"
    }


@pytest.mark.parametrize(
    ("target_kind", "expected_group"),
    (("wrong_kind", "wrong-kind"), ("not_exported", "not-exported")),
)
def test_invalid_function_dependency_has_no_distributable_ir(
    target_kind: Literal["wrong_kind", "not_exported"],
    expected_group: str,
) -> None:
    fixture = _fixture_module()
    groups, roots = fixture.build_invalid_dependency_model(target_kind)

    with pytest.raises(CompilerExportError) as raised:
        export_behavior_ir(groups, roots)

    assert raised.value.diagnostics[0].group == expected_group


def test_canonical_float_numbers_match_jcs_bytes_and_preserve_nonfloat_encoding() -> None:
    encoded = canonical_structural_ir_bytes(
        {
            "bool": True,
            "float": [1.0, 1e20, 1e-7, -0.0],
            "int": 7,
            "str": "same",
        }
    )

    assert encoded == (
        b'{"bool":true,"float":[1,100000000000000000000,1e-7,0],"int":7,"str":"same"}'
    )


def test_exporter_jcs_numeric_literals_match_shared_reader_fixture() -> None:
    payload = _projected_approval_payload(_numeric_approval())

    assert payload == _APPROVAL_NUMBERS_FIXTURE.read_bytes()
    assert b'"name":"float"},"value":1}' in payload
    assert b'"name":"float"},"value":100000000000000000000}' in payload
    assert b'"name":"float"},"value":1e-7}' in payload
    assert b'"name":"float"},"value":0}' in payload
    assert b'"name":"int"},"value":1}' in payload
    assert b'"name":"int"},"value":-7}' in payload
    assert b'"name":"int"},"value":9007199254740991}' in payload


def test_approval_projection_matches_hand_authored_typed_ast_fixture() -> None:
    payload = _projected_approval_payload(_approval())
    actual = _action_record(payload, _APPROVAL_ACTION_IDENTITY)["approval"]
    expected = json.loads(_APPROVAL_QUERY_FIXTURE.read_bytes())

    assert actual == expected
    record = _action_record(payload, _APPROVAL_ACTION_IDENTITY)
    assert record["permission"] == "behavior.requests.review"
    assert set(cast(Mapping[str, object], actual)) == {"role", "selfApproval", "when"}
    assert "grant" not in record
    assert "principal" not in record


def test_approval_operator_role_and_self_approval_facts_are_observable() -> None:
    baseline = cast(
        dict[str, object],
        _action_record(_projected_approval_payload(_approval()), _APPROVAL_ACTION_IDENTITY)[
            "approval"
        ],
    )
    strict = cast(
        dict[str, object],
        _action_record(
            _projected_approval_payload(_approval(operator=">")),
            _APPROVAL_ACTION_IDENTITY,
        )["approval"],
    )
    baseline_when = cast(dict[str, object], baseline["when"])
    strict_when = cast(dict[str, object], strict["when"])
    baseline_parts = cast(list[dict[str, object]], baseline_when["parts"])
    strict_parts = cast(list[dict[str, object]], strict_when["parts"])
    baseline_first = baseline_parts[0]
    strict_first = strict_parts[0]

    assert baseline_first["operator"] == ">="
    assert strict_first["operator"] == ">"
    assert {key: value for key, value in baseline_first.items() if key != "operator"} == {
        key: value for key, value in strict_first.items() if key != "operator"
    }
    role_changed = cast(
        dict[str, object],
        _action_record(
            _projected_approval_payload(_approval(role="audit_lead")),
            _APPROVAL_ACTION_IDENTITY,
        )["approval"],
    )
    self_changed = cast(
        dict[str, object],
        _action_record(
            _projected_approval_payload(_approval(self_approval=True)),
            _APPROVAL_ACTION_IDENTITY,
        )["approval"],
    )
    absent = _action_record(_projected_approval_payload(None), _APPROVAL_ACTION_IDENTITY)[
        "approval"
    ]

    assert baseline["role"] == "finance_director"
    assert role_changed["role"] == "audit_lead"
    assert {key: value for key, value in baseline.items() if key != "role"} == {
        key: value for key, value in role_changed.items() if key != "role"
    }
    assert baseline["selfApproval"] is False
    assert self_changed["selfApproval"] is True
    assert {key: value for key, value in baseline.items() if key != "selfApproval"} == {
        key: value for key, value in self_changed.items() if key != "selfApproval"
    }
    assert absent is None
    assert baseline is not None


def test_bytes_field_to_field_approval_comparison_fails_closed() -> None:
    when = all_of(
        Param("order").fingerprint == Param("order").signature,
        Param("minimum") > 0,
    )
    approval = Approval.conditional(when=when, role="finance_director", self_approval=False)

    with pytest.raises(CompilerExportError) as raised:
        _projected_approval_payload(approval)

    diagnostic = raised.value.diagnostics[0]
    assert diagnostic.group == "ir-unsupported-fact"
    assert diagnostic.location is not None
    assert f"actions[{_APPROVAL_ACTION_IDENTITY}@1.0.0].approval.when" in diagnostic.location


@pytest.mark.parametrize(
    ("operator", "field_name", "literal"),
    (
        ("unknown", "amount", 100_000),
        (">=", "missing_amount", 100_000),
        (">=", "amount", "100000"),
        (">=", "amount", True),
    ),
)
def test_invalid_approval_operator_path_or_literal_fails_before_export(
    operator: str,
    field_name: str,
    literal: object,
) -> None:
    with pytest.raises(CompilerExportError) as raised:
        _projected_approval_payload(
            _approval(operator=operator, field_name=field_name, literal=literal)
        )

    diagnostic = raised.value.diagnostics[0]
    assert diagnostic.group == "ir-unsupported-fact"
    assert diagnostic.location is not None
    assert f"actions[{_APPROVAL_ACTION_IDENTITY}@1.0.0].approval.when" in diagnostic.location


def test_approval_rejects_callable_expressions_without_invoking_or_dumping_them() -> None:
    fixture = _approval_fixture_module()
    groups, roots = fixture.build_approval_model(approval=_approval())
    action = groups[0].definitions[-1]
    invalid_approval = _approval()

    def private_rule() -> bool:
        raise AssertionError("approval expression must not execute")

    object.__setattr__(invalid_approval, "when", private_rule)
    type.__setattr__(action, "approval", invalid_approval)
    with pytest.raises(CompilerExportError) as raised:
        export_behavior_ir(groups, roots)

    diagnostic = raised.value.diagnostics[0]
    assert diagnostic.group == "ir-unsupported-fact"
    assert "private_rule" not in diagnostic.message


@pytest.mark.parametrize("literal", (float("nan"), float("inf")))
def test_non_finite_approval_float_fails_before_export(literal: float) -> None:
    when = all_of(Param("ratio") >= literal, Param("minimum") > 0)
    approval = Approval.conditional(when=when, role="finance_director", self_approval=False)

    with pytest.raises(CompilerExportError) as raised:
        _projected_approval_payload(approval)

    assert raised.value.diagnostics[0].group == "ir-unsupported-fact"


def test_action_projection_matches_hand_authored_query_and_separates_direct_sets() -> None:
    payload = _projected_action_payload()
    expected = json.loads(_ACTION_QUERY_FIXTURE.read_bytes())
    parent = _action_record(payload, _ACTION_PARENT_IDENTITY)
    child = _action_record(payload, _ACTION_CHILD_IDENTITY)

    assert parent == expected
    assert parent["writes"] == []
    assert parent["calls"] == [
        {"kind": "Action", "identity": _ACTION_CHILD_IDENTITY, "version": "1.0.0"}
    ]
    assert child["writes"] == [
        {"kind": "ObjectType", "identity": "behavior.purchase_order", "version": "1.0.0"}
    ]
    assert child["calls"] == []
    assert read_structural_ir(payload).module("behavior.action_inventory", "1.0.0") is not None


@pytest.mark.parametrize(
    ("call_target", "expected_group"),
    (
        ("behavior.create_order@2.0.0", "unresolved-reference"),
        ("behavior.inventory_item", "wrong-kind"),
    ),
)
def test_action_call_revision_or_kind_failure_returns_no_metadata(
    call_target: str,
    expected_group: str,
) -> None:
    fixture = _action_fixture_module()
    groups, roots = fixture.build_action_model(call_target=call_target)

    with pytest.raises(CompilerExportError) as raised:
        export_behavior_ir(groups, roots)

    assert raised.value.diagnostics[0].group == expected_group


@pytest.mark.parametrize(
    ("duplicate_field", "expected_location"),
    (
        ("reads", f"actions[{_ACTION_PARENT_IDENTITY}@1.0.0].reads"),
        ("writes", f"actions[{_ACTION_CHILD_IDENTITY}@1.0.0].writes"),
        ("calls", f"actions[{_ACTION_PARENT_IDENTITY}@1.0.0].calls"),
    ),
)
def test_duplicate_action_set_edges_are_rejected_before_export(
    duplicate_field: str,
    expected_location: str,
) -> None:
    fixture = _action_fixture_module()
    groups, roots = fixture.build_action_model(
        duplicate_read=duplicate_field == "reads",
        duplicate_write=duplicate_field == "writes",
        duplicate_call=duplicate_field == "calls",
    )

    with pytest.raises(CompilerExportError) as raised:
        export_behavior_ir(groups, roots)

    diagnostic = raised.value.diagnostics[0]
    assert diagnostic.group == "ir-unsupported-fact"
    assert diagnostic.location == expected_location


def test_effect_projection_matches_query_oracle_and_keeps_payload_metadata_static() -> None:
    payload = _projected_effect_payload()
    expected = json.loads(_EFFECT_QUERY_FIXTURE.read_bytes())
    action = _action_record(payload, _EFFECT_ACTION_IDENTITY)
    effect = _effect_record(payload)

    assert read_structural_ir(payload).module("behavior.effect_action_owner", "1.0.0") is not None

    raw = cast(dict[str, object], json.loads(payload))
    values = cast(list[dict[str, object]], raw["values"])
    payload_value = next(
        record for record in values if record["identity"] == "behavior.order_payload"
    )
    fields = cast(list[dict[str, object]], payload_value["fields"])
    assert {"action": action, "effect": effect, "payloadFields": fields} == expected

    extensions = cast(Mapping[str, object], raw["extensions"])
    behavior = cast(Mapping[str, object], extensions[_EXTENSION])
    assert behavior["behaviorExports"] == [
        {"kind": "Action", "identity": _EFFECT_ACTION_IDENTITY, "version": "1.0.0"},
        {"kind": "Effect", "identity": _EFFECT_IDENTITY, "version": "1.0.0"},
    ]
    assert read_structural_ir(payload).module("behavior.effect_owner", "1.0.0") is not None


def test_effect_dedup_key_changes_only_its_query_fact() -> None:
    baseline = _effect_record(_projected_effect_payload())
    changed = _effect_record(_projected_effect_payload(dedup_key=("request_key",)))

    assert baseline["dedupKey"] == ["local_order_key"]
    assert changed["dedupKey"] == ["request_key"]
    assert {key: value for key, value in baseline.items() if key != "dedupKey"} == {
        key: value for key, value in changed.items() if key != "dedupKey"
    }


def test_effect_owner_change_changes_only_its_owner_query_fact() -> None:
    baseline_payload = _projected_effect_payload()
    changed_payload = _projected_effect_payload(effect_owner="behavior.effect_owner_alt")
    baseline = _effect_record(baseline_payload)
    changed = _effect_record(changed_payload)

    assert baseline["owner"] == {"identity": "behavior.effect_owner", "version": "1.0.0"}
    assert changed["owner"] == {"identity": "behavior.effect_owner_alt", "version": "1.0.0"}
    assert {key: value for key, value in baseline.items() if key != "owner"} == {
        key: value for key, value in changed.items() if key != "owner"
    }
    assert (
        _action_record(baseline_payload, _EFFECT_ACTION_IDENTITY)["effects"]
        == _action_record(changed_payload, _EFFECT_ACTION_IDENTITY)["effects"]
    )


@pytest.mark.parametrize(
    ("payload_target", "effect_exported", "expected_group"),
    (
        ("missing", True, "unresolved-reference"),
        ("wrong_kind", True, "wrong-kind"),
        ("valid", False, "not-exported"),
    ),
)
def test_effect_payload_and_owner_edges_fail_closed(
    payload_target: Literal["valid", "missing", "wrong_kind"],
    effect_exported: bool,
    expected_group: str,
) -> None:
    fixture = _effect_fixture_module()
    groups, roots = fixture.build_effect_model(
        payload_target=payload_target,
        effect_exported=effect_exported,
    )

    with pytest.raises(CompilerExportError) as raised:
        export_behavior_ir(groups, roots)

    assert raised.value.diagnostics[0].group == expected_group


def test_effect_dedup_key_must_name_a_payload_field() -> None:
    fixture = _effect_fixture_module()
    groups, roots = fixture.build_effect_model(dedup_key=("missing_field",))

    with pytest.raises(CompilerExportError) as raised:
        export_behavior_ir(groups, roots)

    diagnostic = raised.value.diagnostics[0]
    assert diagnostic.group == "ir-unsupported-fact"
    assert diagnostic.location == f"effects[{_EFFECT_IDENTITY}@1.0.0].dedupKey"


def test_duplicate_action_effect_edges_are_rejected_before_export() -> None:
    fixture = _effect_fixture_module()
    groups, roots = fixture.build_effect_model(duplicate_effect=True)

    with pytest.raises(CompilerExportError) as raised:
        export_behavior_ir(groups, roots)

    diagnostic = raised.value.diagnostics[0]
    assert diagnostic.group == "ir-unsupported-fact"
    assert diagnostic.location == f"actions[{_EFFECT_ACTION_IDENTITY}@1.0.0].effects"
