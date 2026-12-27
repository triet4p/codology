from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import cast

import pytest

from codology.author.compiler_api import CompilerExportError, export_behavior_ir
from codology.declarations import (
    Action,
    CommitRequirement,
    Function,
    Module,
    ObjectRef,
    ObjectType,
    Value,
)
from codology.model.behavior_ir import StructuralIrError, read_behavior_ir
from codology.model.loading import ModuleDeclarations
from codology.model.snapshot import DefinitionKey

_EXTENSION = "org.codology.behavior/1"
_FIXTURE_DIR = Path(__file__).parent / "fixtures"
_QUERY_FIXTURES = (
    "behavior-ir-reader.json",
    "behavior-ir-function-query.json",
    "behavior-ir-action-query.json",
    "behavior-ir-effect-query.json",
    "behavior-ir-approval-query.json",
)
_ALLOWED_STATIC_IR_KEYS = frozenset(
    {
        "action",
        "actions",
        "approval",
        "behaviorExports",
        "calls",
        "commitRequirement",
        "compositions",
        "contract",
        "dedupKey",
        "dependency",
        "effect",
        "effects",
        "exports",
        "extensions",
        "fields",
        "functions",
        "identity",
        "implements",
        "interfaces",
        "irFormat",
        "kind",
        "left",
        "links",
        "members",
        "modules",
        "name",
        "objectTypes",
        "op",
        "operand",
        "org.codology.behavior/1",
        "operator",
        "owner",
        "parameter",
        "params",
        "parts",
        "path",
        "payload",
        "payloadFields",
        "permission",
        "reads",
        "result",
        "right",
        "role",
        "selfApproval",
        "target",
        "type",
        "value",
        "values",
        "version",
        "when",
        "writes",
    }
)
_FORBIDDEN_IR_KEYS = frozenset(
    {
        "apiKey",
        "authorization",
        "code",
        "config",
        "configSecret",
        "connection",
        "connectionString",
        "credential",
        "credentials",
        "database",
        "db",
        "delivery",
        "execution",
        "grant",
        "grants",
        "handler",
        "intent",
        "ledger",
        "liveGrant",
        "password",
        "principal",
        "privateKey",
        "receipt",
        "roleBinding",
        "secret",
        "secrets",
        "session",
        "tenant",
        "token",
    }
)
_BEHAVIOR_RECORD_KEYS = {
    "functions": frozenset(
        {
            "identity",
            "version",
            "kind",
            "owner",
            "params",
            "result",
            "reads",
            "calls",
            "permission",
            "dependency",
        }
    ),
    "actions": frozenset(
        {
            "identity",
            "version",
            "kind",
            "owner",
            "params",
            "reads",
            "writes",
            "calls",
            "permission",
            "commitRequirement",
            "approval",
            "effects",
        }
    ),
    "effects": frozenset({"identity", "version", "kind", "owner", "payload", "dedupKey"}),
}


def _assert_closed_static_keys(value: object) -> None:
    if isinstance(value, Mapping):
        mapping = cast(Mapping[str, object], value)
        keys = set(mapping)
        assert keys <= _ALLOWED_STATIC_IR_KEYS
        assert keys.isdisjoint(_FORBIDDEN_IR_KEYS)
        for nested in mapping.values():
            _assert_closed_static_keys(nested)
    elif isinstance(value, list):
        for nested in cast(list[object], value):
            _assert_closed_static_keys(nested)


def _assert_closed_behavior_records(document: object) -> None:
    root = cast(Mapping[str, object], document)
    extensions = cast(Mapping[str, object], root["extensions"])
    behavior = cast(Mapping[str, object], extensions[_EXTENSION])
    assert set(behavior) == {"behaviorExports", "functions", "actions", "effects"}
    for section, expected_keys in _BEHAVIOR_RECORD_KEYS.items():
        for record in cast(list[Mapping[str, object]], behavior[section]):
            assert set(record) == expected_keys


def _spy_boundary_model(
    *, wrong_kind: bool = False
) -> tuple[tuple[ModuleDeclarations, ...], tuple[DefinitionKey, ...], list[str]]:
    handler_calls: list[str] = []

    class BoundaryStock(ObjectType):
        identity = "boundary.stock"
        version = "1.0.0"
        quantity: int

    class BoundaryRequest(Value):
        identity = "boundary.request"
        version = "1.0.0"
        quantity: int

    class ReadBoundaryStock(Function):
        identity = "boundary.read_stock"
        version = "1.0.0"
        stock: ObjectRef[BoundaryStock]
        request: BoundaryRequest
        result = int
        reads = (BoundaryStock,)
        calls = ()
        permission = "boundary.read"

        def handler(self, ctx: object, stock: BoundaryStock, request: BoundaryRequest) -> int:
            handler_calls.append("Function")
            raise AssertionError("Function handler must not execute during static export.")

    class SubmitBoundaryRequest(Action):
        identity = "boundary.submit_request"
        version = "1.0.0"
        request: BoundaryRequest
        reads = (BoundaryStock,)
        writes = ()
        calls = ("boundary.stock" if wrong_kind else "boundary.read_stock",)
        permission = "boundary.submit"
        commitRequirement = CommitRequirement.ATOMIC
        approval = None
        effects = ()

        def handler(self, ctx: object, request: BoundaryRequest) -> None:
            handler_calls.append("Action")
            raise AssertionError("Action handler must not execute during static export.")

    class BoundaryModule(Module):
        identity = "boundary.module"
        version = "1.0.0"
        exports = (BoundaryStock, BoundaryRequest, ReadBoundaryStock, SubmitBoundaryRequest)

    definitions = (BoundaryStock, BoundaryRequest, ReadBoundaryStock, SubmitBoundaryRequest)
    groups = (ModuleDeclarations(BoundaryModule, definitions),)
    roots = (DefinitionKey("boundary.stock", "1.0.0"),)
    return groups, roots, handler_calls


def test_behavior_export_and_reader_never_call_handlers_on_valid_or_invalid_ir() -> None:
    groups, roots, handler_calls = _spy_boundary_model()
    payload = export_behavior_ir(groups, roots)
    catalog = read_behavior_ir(payload)
    assert catalog.function("boundary.read_stock", "1.0.0") is not None
    assert catalog.action("boundary.submit_request", "1.0.0") is not None
    assert handler_calls == []

    invalid_groups, invalid_roots, invalid_handler_calls = _spy_boundary_model(wrong_kind=True)
    with pytest.raises(CompilerExportError):
        export_behavior_ir(invalid_groups, invalid_roots)
    assert invalid_handler_calls == []

    invalid_document = cast(dict[str, object], json.loads(payload))
    invalid_behavior = cast(
        dict[str, object],
        cast(Mapping[str, object], invalid_document["extensions"])[_EXTENSION],
    )
    invalid_action = cast(dict[str, object], cast(list[object], invalid_behavior["actions"])[0])
    cast(list[dict[str, object]], invalid_action["calls"])[0]["kind"] = "Effect"
    with pytest.raises(StructuralIrError) as raised:
        read_behavior_ir(json.dumps(invalid_document))
    assert raised.value.code == "invalid_reference_kind"
    assert handler_calls == []


def test_candidate_behavior_ir_and_generated_payloads_have_closed_static_keys() -> None:
    for name in _QUERY_FIXTURES:
        candidate = json.loads((_FIXTURE_DIR / name).read_bytes())
        _assert_closed_static_keys(candidate)
        if isinstance(candidate, dict) and "extensions" in candidate:
            _assert_closed_behavior_records(cast(object, candidate))

    groups, roots, handler_calls = _spy_boundary_model()
    generated = json.loads(export_behavior_ir(groups, roots))
    _assert_closed_static_keys(generated)
    _assert_closed_behavior_records(generated)
    read_behavior_ir(json.dumps(generated))
    assert handler_calls == []
