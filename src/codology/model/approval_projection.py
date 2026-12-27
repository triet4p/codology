"""Project linked Approval declarations as closed, non-executable IR metadata."""

from __future__ import annotations

from collections.abc import Mapping
from math import isfinite
from typing import NoReturn, cast

from codology.declarations import (
    AllOf,
    AnyOf,
    Approval,
    Comparison,
    FieldRef,
    FieldSpec,
    Literal,
    Negate,
    ObjectRef,
    ObjectType,
    Param,
    Value,
)
from codology.model.ir import IrUnsupportedFact
from codology.model.linking import LinkedDeclarations, LinkedDefinition, ResolvedReference
from codology.model.loading import LoadedDefinition
from codology.model.snapshot import definition_kind

_APPROVAL_OPERATORS = (">", ">=", "<", "<=", "==", "!=")
_ORDERED_APPROVAL_OPERATORS = (">", ">=", "<", "<=")


def project_approval(
    linked: LinkedDeclarations,
    item: LinkedDefinition,
    value: object,
    path: str,
) -> dict[str, object]:
    """Validate and project one declared approval without evaluating it."""
    if type(value) is not Approval:
        _approval_error(
            item,
            path,
            "Action approval has no closed Approval descriptor.",
            "Approval or null",
            type(value).__name__,
        )
    role = value.role
    if type(role) is not str or not role.strip():
        _approval_error(
            item,
            f"{path}.role",
            "Approval role is empty or invalid.",
            "non-empty string",
            type(role).__name__,
        )
    self_approval = value.self_approval
    if type(self_approval) is not bool:
        _approval_error(
            item,
            f"{path}.selfApproval",
            "Approval self-approval fact must be explicit.",
            "bool",
            type(value.self_approval).__name__,
        )
    by_loaded = {candidate.definition: candidate for candidate in linked.all_definitions}
    when = _approval_expression(linked, item, value.when, f"{path}.when", by_loaded)
    return {
        "role": role,
        "selfApproval": self_approval,
        "when": when,
    }


def _approval_expression(
    linked: LinkedDeclarations,
    item: LinkedDefinition,
    node: object,
    path: str,
    by_loaded: Mapping[LoadedDefinition, LinkedDefinition],
) -> dict[str, object]:
    if type(node) is Comparison:
        operator = node.operator
        if operator not in _APPROVAL_OPERATORS:
            _approval_error(
                item,
                f"{path}.operator",
                "Approval comparison operator is not in the closed profile.",
                ">, >=, <, <=, ==, or !=",
                type(operator).__name__,
            )
        if type(node.left) not in (FieldRef, Param):
            _approval_error(
                item,
                f"{path}.left",
                "Approval comparison left operand must be a field path.",
                "field",
                type(node.left).__name__,
            )
        left, left_type = _approval_field_operand(
            linked, item, node.left, f"{path}.left", by_loaded
        )
        if isinstance(node.right, FieldRef):
            if type(node.right) not in (FieldRef, Param):
                _approval_error(
                    item,
                    f"{path}.right",
                    "Approval field operand has no closed FieldRef descriptor.",
                    "FieldRef or Param",
                    type(node.right).__name__,
                )
            right, right_type = _approval_field_operand(
                linked, item, node.right, f"{path}.right", by_loaded
            )
        else:
            if type(node.right) is not Literal:
                _approval_error(
                    item,
                    f"{path}.right",
                    "Approval comparison right operand must be a field path or typed literal.",
                    "field or literal",
                    type(node.right).__name__,
                )
            right, right_type = _approval_literal(item, node.right, f"{path}.right")
        if left_type != right_type:
            _approval_error(
                item,
                path,
                "Approval comparison operands have different scalar types.",
                left_type,
                right_type,
            )
        if operator in _ORDERED_APPROVAL_OPERATORS and left_type not in {"int", "float"}:
            _approval_error(
                item,
                f"{path}.operator",
                "Ordered Approval comparison requires an int or float field.",
                "int or float",
                left_type,
            )
        return {"op": "compare", "operator": operator, "left": left, "right": right}
    if type(node) is AllOf or type(node) is AnyOf:
        if type(node.parts) is not tuple or len(node.parts) < 2:
            _approval_error(
                item,
                path,
                "Approval boolean node requires at least two predicates.",
                "2+ predicates",
                type(node.parts).__name__,
            )
        operation = "all" if type(node) is AllOf else "any"
        return {
            "op": operation,
            "parts": [
                _approval_expression(linked, item, part, f"{path}.parts[{index}]", by_loaded)
                for index, part in enumerate(node.parts)
            ],
        }
    if type(node) is Negate:
        return {
            "op": "not",
            "operand": _approval_expression(
                linked, item, node.operand, f"{path}.operand", by_loaded
            ),
        }
    _approval_error(
        item,
        path,
        "Approval expression node has no closed behavior IR representation.",
        "compare, all, any, or not",
        type(node).__name__,
    )


def _approval_field_operand(
    linked: LinkedDeclarations,
    item: LinkedDefinition,
    field: FieldRef,
    path: str,
    by_loaded: Mapping[LoadedDefinition, LinkedDefinition],
) -> tuple[dict[str, object], str]:
    scalar = _approval_field_scalar_type(linked, item, field, path, by_loaded)
    return {
        "kind": "field",
        "parameter": field.parameter,
        "path": list(field.path),
    }, scalar


def _approval_field_scalar_type(
    linked: LinkedDeclarations,
    item: LinkedDefinition,
    field: FieldRef,
    path: str,
    by_loaded: Mapping[LoadedDefinition, LinkedDefinition],
) -> str:
    if (
        type(field.parameter) is not str
        or not field.parameter.isidentifier()
        or field.parameter not in item.definition.declaration.properties
    ):
        _approval_error(
            item,
            path,
            "Approval references an undeclared parameter.",
            "declared parameter",
            "unknown parameter",
        )
    if type(field.path) is not tuple or any(
        type(segment) is not str or not segment.isidentifier() for segment in field.path
    ):
        _approval_error(
            item,
            path,
            "Approval field path is malformed.",
            "field-name sequence",
            "invalid path",
        )
    parameter = field.parameter
    segments = field.path
    if parameter not in item.hints:
        _approval_error(
            item,
            path,
            "Approval parameter type is missing from Link.",
            "linked parameter",
            "missing",
        )
    hint = item.hints[parameter]
    scalar = _scalar_name(hint)
    if scalar is not None:
        if segments:
            _approval_error(
                item,
                path,
                "Approval path continues beyond a scalar parameter.",
                "empty path",
                "nested path",
            )
        return scalar

    root_reference = _approval_reference(item, f"params.{parameter}", path)
    target_kind = definition_kind(root_reference.target.declaration)
    if isinstance(hint, type) and issubclass(hint, ObjectRef):
        if target_kind != "ObjectType":
            _approval_error(
                item,
                path,
                "ObjectRef approval parameter resolved to a non-ObjectType.",
                "ObjectType",
                target_kind,
            )
    elif isinstance(hint, type) and issubclass(hint, Value):
        if target_kind != "Value":
            _approval_error(
                item,
                path,
                "Value approval parameter resolved to a non-Value.",
                "Value",
                target_kind,
            )
    else:
        _approval_error(
            item,
            path,
            "Approval parameter has no scalar, ObjectRef, or Value descriptor.",
            "scalar, ObjectRef[ObjectType], or Value",
            target_kind,
        )
    current = by_loaded.get(root_reference.target)
    if current is None:
        _approval_error(
            item,
            path,
            "Approval parameter target is absent from Link.",
            "linked definition",
            "missing",
        )
    for index, segment in enumerate(segments):
        declaration = current.definition.declaration
        if not issubclass(declaration, (ObjectType, Value)):
            _approval_error(
                item,
                path,
                "Approval field path reached an unsupported definition.",
                "ObjectType or Value",
                definition_kind(declaration),
            )
        raw_specs: object = getattr(declaration, "fieldSpecs", {})
        specs: Mapping[str, FieldSpec] = (
            cast(Mapping[str, FieldSpec], raw_specs) if isinstance(raw_specs, Mapping) else {}
        )
        own_spec = declaration.__dict__.get(segment)
        spec = specs.get(segment)
        if spec is None and isinstance(own_spec, FieldSpec):
            spec = own_spec
        properties = set(declaration.properties) | set(specs)
        if isinstance(own_spec, FieldSpec):
            properties.add(segment)
        if segment not in properties:
            _approval_error(
                item,
                path,
                "Approval field path names an undeclared field.",
                "declared field",
                "unknown field",
            )
        if spec is not None:
            field_hint: object = spec.logical_type
        elif segment in current.hints:
            field_hint = current.hints[segment]
        else:
            _approval_error(
                item,
                path,
                "Approval field type is missing from Link.",
                "resolved field type",
                "missing",
            )
        field_scalar = _scalar_name(field_hint)
        if field_scalar is not None:
            if index != len(segments) - 1:
                _approval_error(
                    item,
                    path,
                    "Approval path continues beyond a scalar field.",
                    "scalar final segment",
                    "nested path",
                )
            return field_scalar
        if isinstance(field_hint, type) and issubclass(field_hint, Value):
            target_reference = _approval_reference(current, f"params.{segment}", path)
            if target_reference.target.declaration is not field_hint:
                _approval_error(
                    item,
                    path,
                    "Approval nested Value ref differs from its declaration.",
                    field_hint.__qualname__,
                    target_reference.target.declaration.__qualname__,
                )
            current = by_loaded.get(target_reference.target)
            if current is None:
                _approval_error(
                    item,
                    path,
                    "Approval nested Value target is absent from Link.",
                    "linked definition",
                    "missing",
                )
            continue
        _approval_error(
            item,
            path,
            "Approval field path crosses an unsupported structural type.",
            "scalar or Value field",
            type(cast(object, field_hint)).__name__,
        )
    _approval_error(
        item,
        path,
        "Approval field path does not end at a scalar.",
        "scalar field",
        "structured value",
    )


def _approval_reference(
    item: LinkedDefinition,
    field: str,
    path: str,
) -> ResolvedReference:
    matches = [reference for reference in item.references if reference.field == field]
    if len(matches) != 1:
        _approval_error(
            item,
            path,
            "Approval path has no unique linked declaration reference.",
            "one exact Link reference",
            f"{len(matches)} references",
        )
    return matches[0]


def _approval_literal(
    item: LinkedDefinition,
    literal: Literal,
    path: str,
) -> tuple[dict[str, object], str]:
    value = literal.value
    scalar = _scalar_name(type(value))
    if scalar is None or scalar not in {"bool", "int", "float", "str"}:
        _approval_error(
            item,
            path,
            "Approval literal has no supported exact scalar type.",
            "bool, int, finite float, or str",
            type(value).__name__,
        )
    if scalar == "float" and not isfinite(cast(float, value)):
        _approval_error(
            item,
            path,
            "Approval float literal must be finite.",
            "finite float",
            "non-finite float",
        )
    return {
        "kind": "literal",
        "type": {"kind": "scalar", "name": scalar},
        "value": value,
    }, scalar


def _scalar_name(value: object) -> str | None:
    for candidate, name in (
        (bool, "bool"),
        (float, "float"),
        (int, "int"),
        (str, "str"),
    ):
        if value is candidate:
            return name
    return None


def _approval_error(
    item: LinkedDefinition,
    path: str,
    message: str,
    expected: object,
    actual: object,
) -> NoReturn:
    raise IrUnsupportedFact(
        message,
        path=path,
        identity=item.definition.identity,
        version=item.definition.version,
        expected=expected,
        actual=actual,
    )
