"""Render generator-owned TypeScript boundary validation for a pinned migration skeleton."""

from __future__ import annotations

from codology.evolution.migration_ts_model import (
    SkeletonPlan,
    TsField,
    TsLink,
    TsObject,
    constant_prefix,
    ts_string,
)

Side = str


def _root_object_name(side: Side) -> str:
    return "SourceProduct" if side == "source" else "DestinationProduct"


def _ref_validator_name(side: Side, target: TsObject) -> str:
    return f"check{side.capitalize()}{target.ts_name}Ref"


def _object_validator_name(side: Side, root: TsObject) -> str:
    return f"check{side.capitalize()}{root.ts_name}"


def _render_validation_helpers() -> list[str]:
    return [
        "function isRecord(value: unknown): value is Record<string, unknown> {",
        '  return typeof value === "object" && value !== null && !Array.isArray(value);',
        "}",
        "",
        "function validateContract(",
        '  side: "source" | "destination",',
        "  field: string,",
        "  actualIdentity: string,",
        "  actualVersion: string,",
        "  expectedIdentity: string,",
        "  expectedVersion: string,",
        "): ValidationError | undefined {",
        "  if (actualIdentity !== expectedIdentity || actualVersion !== expectedVersion) {",
        "    return {",
        "      side,",
        "      field,",
        "      detail:",
        "        `pinned domain package reports ${actualIdentity}@${actualVersion}, ` +",
        "        `expected ${expectedIdentity}@${expectedVersion}`,",
        "    };",
        "  }",
        "  return undefined;",
        "}",
        "",
        "function checkScalar(",
        '  side: "source" | "destination",',
        "  field: string,",
        '  logicalType: "str" | "int" | "bool",',
        "  value: unknown,",
        "  nullable: boolean,",
        "): ValidationError | undefined {",
        "  if (value === null) {",
        "    return nullable",
        "      ? undefined",
        '      : { side, field, detail: "null is not allowed" };',
        "  }",
        '  if (logicalType === "str" && typeof value !== "string") {',
        '    return { side, field, detail: "expected a string" };',
        "  }",
        '  if (logicalType === "int" && typeof value !== "bigint") {',
        '    return { side, field, detail: "expected a bigint" };',
        "  }",
        '  if (logicalType === "bool" && typeof value !== "boolean") {',
        '    return { side, field, detail: "expected a boolean" };',
        "  }",
        "  return undefined;",
        "}",
        "",
    ]


def _render_field_check(side_literal: str, field: TsField, indent: str = "  ") -> list[str]:
    key = ts_string(field.name)
    access = f"value[{key}]"
    path_expr = f"`${{field}}.{field.name}`"
    variable = f"{field.name}Error"
    if not field.required:
        return [
            f"{indent}if (Object.prototype.hasOwnProperty.call(value, {key})) {{",
            f"{indent}  const {variable} = checkScalar(",
            f"{indent}    {side_literal},",
            f"{indent}    {path_expr},",
            f"{indent}    {ts_string(field.logical_type)},",
            f"{indent}    {access},",
            f"{indent}    {'true' if field.nullable else 'false'},",
            f"{indent}  );",
            f"{indent}  if ({variable} !== undefined) {{",
            f"{indent}    return {variable};",
            f"{indent}  }}",
            f"{indent}}}",
        ]
    return [
        f"{indent}if (!Object.prototype.hasOwnProperty.call(value, {key})) {{",
        f"{indent}  return {{",
        f"{indent}    side: {side_literal},",
        f"{indent}    field: {path_expr},",
        f'{indent}    detail: "missing required field",',
        f"{indent}  }};",
        f"{indent}}}",
        f"{indent}const {variable} = checkScalar(",
        f"{indent}  {side_literal},",
        f"{indent}  {path_expr},",
        f"{indent}  {ts_string(field.logical_type)},",
        f"{indent}  {access},",
        f"{indent}  {'true' if field.nullable else 'false'},",
        f"{indent});",
        f"{indent}if ({variable} !== undefined) {{",
        f"{indent}  return {variable};",
        f"{indent}}}",
    ]


def _render_link_check(
    plan: SkeletonPlan,
    side: Side,
    link: TsLink,
    objects: dict[tuple[str, str], TsObject],
    indent: str = "  ",
) -> list[str]:
    del plan
    side_literal = ts_string(side)
    key = ts_string(link.name)
    access = f"value[{key}]"
    path_expr = f"`${{field}}.{link.name}`"
    target = objects[(link.target_identity, link.target_version)]
    validator = _ref_validator_name(side, target)
    variable = f"{link.name}Error"
    if not link.required:
        return [
            f"{indent}if (Object.prototype.hasOwnProperty.call(value, {key})) {{",
            f"{indent}  const {variable} = {validator}({access}, {path_expr});",
            f"{indent}  if ({variable} !== undefined) {{",
            f"{indent}    return {variable};",
            f"{indent}  }}",
            f"{indent}}}",
        ]
    lines = [
        f"{indent}if (!Object.prototype.hasOwnProperty.call(value, {key})) {{",
        f"{indent}  return {{",
        f"{indent}    side: {side_literal},",
        f"{indent}    field: {path_expr},",
        f'{indent}    detail: "missing required link",',
        f"{indent}  }};",
        f"{indent}}}",
    ]
    if link.nullable:
        lines.extend(
            [
                f"{indent}if ({access} !== null) {{",
                f"{indent}  const {variable} = {validator}({access}, {path_expr});",
                f"{indent}  if ({variable} !== undefined) {{",
                f"{indent}    return {variable};",
                f"{indent}  }}",
                f"{indent}}}",
            ]
        )
    else:
        lines.extend(
            [
                f"{indent}const {variable} = {validator}({access}, {path_expr});",
                f"{indent}if ({variable} !== undefined) {{",
                f"{indent}  return {variable};",
                f"{indent}}}",
            ]
        )
    return lines


def _render_object_validator(
    plan: SkeletonPlan,
    side: Side,
    target: TsObject,
    function_name: str,
    include_links: bool,
    objects: dict[tuple[str, str], TsObject],
) -> list[str]:
    side_literal = ts_string(side)
    allowed = [ts_string(field.name) for field in target.fields]
    if include_links:
        allowed.extend(ts_string(link.name) for link in target.links)
    lines = [
        f"function {function_name}(value: unknown, field: string): ValidationError | undefined {{",
        "  if (!isRecord(value)) {",
        f'    return {{ side: {side_literal}, field, detail: "expected an object" }};',
        "  }",
        "  for (const key of Object.keys(value)) {",
        f"    if (![{', '.join(allowed)}].includes(key)) {{",
        "      return {",
        f"        side: {side_literal},",
        "        field: `${field}.${key}`,",
        '        detail: "unknown field",',
        "      };",
        "    }",
        "  }",
    ]
    for field in target.fields:
        lines.extend(_render_field_check(side_literal, field))
    if include_links:
        for link in target.links:
            lines.extend(_render_link_check(plan, side, link, objects))
    lines.extend(["  return undefined;", "}", ""])
    return lines


def _render_contract_check(
    side: Side,
    target: TsObject,
    expected_identity: str,
    expected_version: str,
) -> list[str]:
    variable = f"{side}{target.ts_name}Contract"
    return [
        f"  const {variable} = validateContract(",
        f"    {ts_string(side)},",
        f"    {ts_string(target.identity)},",
        f"    _{side}{target.ts_name}Identity,",
        f"    _{side}{target.ts_name}Version,",
        f"    {expected_identity},",
        f"    {expected_version},",
        "  );",
        f"  if ({variable} !== undefined) {{",
        f"    return {variable};",
        "  }",
    ]


def _render_validate_side(plan: SkeletonPlan, side: Side) -> list[str]:
    function = "validateSource" if side == "source" else "validateDestination"
    parameter = "source" if side == "source" else "destination"
    parameter_type = _root_object_name(side)
    prefix = side.upper()
    root = plan.source_object if side == "source" else plan.destination_object
    targets = plan.source_link_targets if side == "source" else plan.destination_link_targets
    lines = [
        f"export function {function}({parameter}: {parameter_type}): ValidationError | undefined {{"
    ]
    lines.extend(_render_contract_check(side, root, f"{prefix}_IDENTITY", f"{prefix}_VERSION"))
    for target in targets:
        target_prefix = constant_prefix(target.ts_name)
        lines.extend(
            _render_contract_check(
                side,
                target,
                f"{prefix}_{target_prefix}_IDENTITY",
                f"{prefix}_{target_prefix}_VERSION",
            )
        )
    call = (
        f"  return {_object_validator_name(side, root)}({parameter}, {ts_string(root.identity)});"
    )
    lines.extend([call, "}", ""])
    return lines


def render_validation(plan: SkeletonPlan) -> list[str]:
    """Render boundary validators and both side validation entry points."""
    root_source = plan.source_object
    root_destination = plan.destination_object
    source_objects = {(root_source.identity, root_source.version): root_source}
    source_objects.update(
        {(item.identity, item.version): item for item in plan.source_link_targets}
    )
    destination_objects = {(root_destination.identity, root_destination.version): root_destination}
    destination_objects.update(
        {(item.identity, item.version): item for item in plan.destination_link_targets}
    )
    lines: list[str] = _render_validation_helpers()
    lines.extend(
        _render_object_validator(
            plan,
            "source",
            root_source,
            _object_validator_name("source", root_source),
            True,
            source_objects,
        )
    )
    for target in plan.source_link_targets:
        lines.extend(
            _render_object_validator(
                plan,
                "source",
                target,
                _ref_validator_name("source", target),
                False,
                source_objects,
            )
        )
    lines.extend(
        _render_object_validator(
            plan,
            "destination",
            root_destination,
            _object_validator_name("destination", root_destination),
            True,
            destination_objects,
        )
    )
    for target in plan.destination_link_targets:
        lines.extend(
            _render_object_validator(
                plan,
                "destination",
                target,
                _ref_validator_name("destination", target),
                False,
                destination_objects,
            )
        )
    lines.extend(_render_validate_side(plan, "source"))
    lines.extend(_render_validate_side(plan, "destination"))
    return lines
