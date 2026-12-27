from __future__ import annotations

import importlib.util
import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Literal, Protocol, cast

import pytest

from codology.author.compiler_api import CompilerExportError, export_behavior_ir
from codology.model.loading import ModuleDeclarations
from codology.model.snapshot import DefinitionKey
from codology.model.structural_ir import read_structural_ir

_MODEL_PATH = Path(__file__).parent / "fixtures" / "behavior_ir_function_model.py"
_QUERY_FIXTURE = Path(__file__).parent / "fixtures" / "behavior-ir-function-query.json"
_ACTION_QUERY_FIXTURE = Path(__file__).parent / "fixtures" / "behavior-ir-action-query.json"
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
