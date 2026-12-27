"""Closed, typed parsing of non-executable Approval predicate trees."""

# pyright: reportPrivateUsage=false
from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Literal, cast

from codology.model._behavior_ir_types import (
    ApprovalAll,
    ApprovalAny,
    ApprovalComparison,
    ApprovalDefinition,
    ApprovalField,
    ApprovalLiteral,
    ApprovalNot,
    ApprovalOperand,
    ApprovalPredicate,
    BehaviorParameter,
    BehaviorTypeDescriptor,
    ComparisonOperator,
)
from codology.model._behavior_ir_validation import (
    boolean as _boolean,
)
from codology.model._behavior_ir_validation import (
    invalid as _invalid,
)
from codology.model._behavior_ir_validation import (
    object_record as _object,
)
from codology.model._behavior_ir_validation import (
    resolve_parameter_scalar as _resolve_parameter_scalar,
)
from codology.model._behavior_ir_validation import (
    string as _string,
)
from codology.model._behavior_ir_validation import (
    string_sequence as _string_sequence,
)
from codology.model._structural_ir_types import StructuralIrDocument, StructuralKey, _fail, _pointer

_LITERAL_NAMES = frozenset({"bool", "float", "int", "str"})
_MAX_SAFE_INTEGER = (1 << 53) - 1
_OPERATORS = frozenset({"!=", "<", "<=", "==", ">", ">="})


def parse_approval(
    raw: object,
    path: str,
    params: tuple[BehaviorParameter, ...],
    structural: StructuralIrDocument,
    identity: str,
    version: str,
    owner: StructuralKey,
) -> ApprovalDefinition:
    item = _object(
        raw,
        path=path,
        required=frozenset({"role", "selfApproval", "when"}),
        identity=identity,
        version=version,
        kind="Action",
        owner=owner,
        description="approval record",
    )
    role = _string(item["role"], _pointer(path, "role"), identity, version, "Action", owner)
    self_approval = _boolean(
        item["selfApproval"], _pointer(path, "selfApproval"), identity, version, owner
    )
    when = _predicate(
        item["when"], _pointer(path, "when"), params, structural, identity, version, owner
    )
    return ApprovalDefinition(role, self_approval, when)


def _predicate(
    raw: object,
    path: str,
    params: tuple[BehaviorParameter, ...],
    structural: StructuralIrDocument,
    identity: str,
    version: str,
    owner: StructuralKey,
) -> ApprovalPredicate:
    by_name = {param.name: param.type for param in params}
    stack: list[tuple[str, object, str, object]] = [("visit", raw, path, None)]
    results: list[ApprovalPredicate] = []
    while stack:
        phase, node_raw, node_path, context = stack.pop()
        if phase == "build-group":
            count = cast(int, context)
            parts = tuple(results[-count:])
            del results[-count:]
            op = cast(str, node_raw)
            results.append(ApprovalAll(parts) if op == "all" else ApprovalAny(parts))
            continue
        if phase == "build-not":
            results.append(ApprovalNot(results.pop()))
            continue

        if not isinstance(node_raw, dict):
            _invalid(
                "approval predicate must be an object.",
                node_path,
                "object",
                type(node_raw).__name__,
                identity,
                version,
                owner,
            )
        node = cast(dict[str, object], node_raw)
        if "op" not in node:
            _fail(
                "missing_behavior_field",
                "required property is missing from approval predicate.",
                path=_pointer(node_path, "op"),
                identity=identity,
                version=version,
                kind="Action",
                owner=owner,
                expected="present property",
                actual="missing",
            )
        op = node["op"]
        if not isinstance(op, str):
            _invalid(
                "approval op must be a string.",
                _pointer(node_path, "op"),
                "predicate tag",
                op,
                identity,
                version,
                owner,
            )
        if op == "compare":
            node = _object(
                node,
                path=node_path,
                required=frozenset({"op", "operator", "left", "right"}),
                identity=identity,
                version=version,
                kind="Action",
                owner=owner,
                description="approval comparison",
            )
            operator_raw = node["operator"]
            if not isinstance(operator_raw, str) or operator_raw not in _OPERATORS:
                _invalid(
                    "unknown approval comparison operator.",
                    _pointer(node_path, "operator"),
                    tuple(sorted(_OPERATORS)),
                    operator_raw,
                    identity,
                    version,
                    owner,
                )
            left = _field_operand(
                node["left"],
                _pointer(node_path, "left"),
                by_name,
                structural,
                identity,
                version,
                owner,
            )
            right_raw = node["right"]
            right_kind = _operand_kind(
                right_raw, _pointer(node_path, "right"), identity, version, owner
            )
            if right_kind == "field":
                right: ApprovalOperand = _field_operand(
                    right_raw,
                    _pointer(node_path, "right"),
                    by_name,
                    structural,
                    identity,
                    version,
                    owner,
                )
            else:
                right = _literal_operand(
                    right_raw, _pointer(node_path, "right"), identity, version, owner
                )
            right_scalar = right.scalar_type if isinstance(right, ApprovalField) else right.type
            if left.scalar_type != right_scalar:
                _invalid(
                    "approval operands must have the same exact scalar type.",
                    _pointer(node_path, "right"),
                    left.scalar_type,
                    right_scalar,
                    identity,
                    version,
                    owner,
                )
            if operator_raw in {">", ">=", "<", "<="} and left.scalar_type not in {"int", "float"}:
                _invalid(
                    "ordered approval operators require int or float operands.",
                    _pointer(node_path, "operator"),
                    ("float", "int"),
                    left.scalar_type,
                    identity,
                    version,
                    owner,
                )
            results.append(ApprovalComparison(cast(ComparisonOperator, operator_raw), left, right))
        elif op in {"all", "any"}:
            node = _object(
                node,
                path=node_path,
                required=frozenset({"op", "parts"}),
                identity=identity,
                version=version,
                kind="Action",
                owner=owner,
                description="approval predicate group",
            )
            parts = _array(node["parts"], _pointer(node_path, "parts"), identity, version, owner)
            if len(parts) < 2:
                _invalid(
                    "all and any require at least two predicate parts.",
                    _pointer(node_path, "parts"),
                    "at least two predicates",
                    len(parts),
                    identity,
                    version,
                    owner,
                )
            stack.append(("build-group", op, node_path, len(parts)))
            for index in range(len(parts) - 1, -1, -1):
                stack.append(
                    ("visit", parts[index], _pointer(_pointer(node_path, "parts"), index), None)
                )
        elif op == "not":
            node = _object(
                node,
                path=node_path,
                required=frozenset({"op", "operand"}),
                identity=identity,
                version=version,
                kind="Action",
                owner=owner,
                description="approval negation",
            )
            stack.append(("build-not", None, node_path, None))
            stack.append(("visit", node["operand"], _pointer(node_path, "operand"), None))
        else:
            _invalid(
                "unknown approval predicate operator.",
                _pointer(node_path, "op"),
                ("all", "any", "compare", "not"),
                op,
                identity,
                version,
                owner,
            )
    return results[0]


def _operand_kind(raw: object, path: str, identity: str, version: str, owner: StructuralKey) -> str:
    if not isinstance(raw, dict):
        _invalid(
            "approval operand must be an object.",
            path,
            "object",
            type(raw).__name__,
            identity,
            version,
            owner,
        )
    item = cast(dict[str, object], raw)
    if "kind" not in item:
        _fail(
            "missing_behavior_field",
            "required property is missing from approval operand.",
            path=_pointer(path, "kind"),
            identity=identity,
            version=version,
            kind="Action",
            owner=owner,
            expected="present property",
            actual="missing",
        )
    kind = item["kind"]
    if not isinstance(kind, str) or kind not in {"field", "literal"}:
        _invalid(
            "unknown approval operand kind.",
            _pointer(path, "kind"),
            ("field", "literal"),
            kind,
            identity,
            version,
            owner,
        )
    return kind


def _field_operand(
    raw: object,
    path: str,
    params: Mapping[str, BehaviorTypeDescriptor],
    structural: StructuralIrDocument,
    identity: str,
    version: str,
    owner: StructuralKey,
) -> ApprovalField:
    item = _object(
        raw,
        path=path,
        required=frozenset({"kind", "parameter", "path"}),
        identity=identity,
        version=version,
        kind="Action",
        owner=owner,
        description="approval field operand",
    )
    if item["kind"] != "field":
        _invalid(
            "approval left operand must be a field.",
            _pointer(path, "kind"),
            "field",
            item["kind"],
            identity,
            version,
            owner,
        )
    parameter = _string(
        item["parameter"], _pointer(path, "parameter"), identity, version, "Action", owner
    )
    if parameter not in params:
        _invalid(
            "approval field names an undeclared parameter.",
            _pointer(path, "parameter"),
            tuple(sorted(params)),
            parameter,
            identity,
            version,
            owner,
        )
    path_values = _string_sequence(item["path"], _pointer(path, "path"))
    scalar = _resolve_parameter_scalar(
        params[parameter], path_values, structural, path, identity, version, owner
    )
    return ApprovalField(parameter, path_values, scalar)


def _literal_operand(
    raw: object, path: str, identity: str, version: str, owner: StructuralKey
) -> ApprovalLiteral:
    item = _object(
        raw,
        path=path,
        required=frozenset({"kind", "type", "value"}),
        identity=identity,
        version=version,
        kind="Action",
        owner=owner,
        description="approval literal operand",
    )
    if item["kind"] != "literal":
        _invalid(
            "approval right operand kind is invalid.",
            _pointer(path, "kind"),
            "literal",
            item["kind"],
            identity,
            version,
            owner,
        )
    type_path = _pointer(path, "type")
    descriptor = _object(
        item["type"],
        path=type_path,
        required=frozenset({"kind", "name"}),
        identity=identity,
        version=version,
        kind="Action",
        owner=owner,
        description="approval literal type",
    )
    name = descriptor["name"]
    if descriptor["kind"] != "scalar" or not isinstance(name, str) or name not in _LITERAL_NAMES:
        _invalid(
            "approval literal type is unsupported.",
            type_path,
            tuple(sorted(_LITERAL_NAMES)),
            name,
            identity,
            version,
            owner,
        )
    scalar = cast(LiteralScalar, name)
    value = item["value"]
    if scalar == "bool":
        valid = isinstance(value, bool)
    elif scalar == "int":
        if isinstance(value, bool):
            valid = False
        elif isinstance(value, int):
            valid = -_MAX_SAFE_INTEGER <= value <= _MAX_SAFE_INTEGER
        elif isinstance(value, float):
            valid = (
                math.isfinite(value)
                and value.is_integer()
                and -_MAX_SAFE_INTEGER <= value <= _MAX_SAFE_INTEGER
            )
            if valid:
                value = int(value)
        else:
            valid = False
    elif scalar == "float":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            valid = False
        else:
            try:
                value = float(value)
            except OverflowError:
                valid = False
            else:
                valid = math.isfinite(value)
                if valid and value == 0.0:
                    value = 0.0
    else:
        valid = isinstance(value, str)
    if not valid:
        _invalid(
            "approval literal value must have exactly its declared JSON scalar type.",
            _pointer(path, "value"),
            scalar,
            type(value).__name__,
            identity,
            version,
            owner,
        )
    return ApprovalLiteral(scalar, cast(bool | float | int | str, value))


def _array(
    raw: object,
    path: str,
    identity: str,
    version: str,
    owner: StructuralKey,
) -> list[object]:
    if not isinstance(raw, list):
        _invalid(
            "approval parts must be an array.",
            path,
            "array",
            type(raw).__name__,
            identity,
            version,
            owner,
        )
    return cast(list[object], raw)


type LiteralScalar = Literal["bool", "float", "int", "str"]
