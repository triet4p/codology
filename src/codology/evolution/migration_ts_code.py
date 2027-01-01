"""Render generator-owned and application-owned TypeScript migration skeleton files."""

from __future__ import annotations

import json

from codology.evolution.migration_ts_check import render_validation
from codology.evolution.migration_ts_model import (
    GENERATOR_VERSION,
    MIGRATION_FORMAT,
    SkeletonPlan,
    TsContractPin,
    TsField,
    TsLink,
    TsMappingObligation,
    TsObject,
    camel_case,
    constant_prefix,
    lower_camel_case,
    ts_string,
)

Side = str


def mapping_method(field: TsField) -> str:
    return f"map{camel_case(field.name)}"


def disposition_method(field: TsField) -> str:
    return f"dispose{camel_case(field.name)}"


def presence_type(field: TsField) -> str:
    return f"{camel_case(field.name)}Presence"


def disposition_type(field: TsField) -> str:
    return f"{camel_case(field.name)}Disposition"


def presence_function(field: TsField) -> str:
    return f"{lower_camel_case(field.name)}Presence"


def field_identity(plan: SkeletonPlan, field_name: str) -> str:
    return f"{plan.source.identity}.{field_name}"


def obligations(plan: SkeletonPlan) -> tuple[TsMappingObligation, ...]:
    items: list[TsMappingObligation] = []
    for field in plan.mapped_fields:
        items.append(
            TsMappingObligation(
                "destination_field",
                field.name,
                field_identity(plan, field.name),
                mapping_method(field),
            )
        )
    for field in plan.removed_optional_fields:
        items.append(
            TsMappingObligation(
                "removed_field_disposition",
                field.name,
                field_identity(plan, field.name),
                disposition_method(field),
            )
        )
    return tuple(items)


def _side_objects(plan: SkeletonPlan, side: Side) -> list[TsObject]:
    root = plan.source_object if side == "source" else plan.destination_object
    targets = plan.source_link_targets if side == "source" else plan.destination_link_targets
    ordered = [root]
    seen = {(root.identity, root.version)}
    for target in targets:
        key = (target.identity, target.version)
        if key not in seen:
            seen.add(key)
            ordered.append(target)
    return ordered


def _side_pin(plan: SkeletonPlan, side: Side) -> TsContractPin:
    return plan.source if side == "source" else plan.destination


def _root_ref_name(side: Side, ts_name: str) -> str:
    return f"_{side}{ts_name}"


def _render_contract_constants(plan: SkeletonPlan, side: Side, pin: TsContractPin) -> list[str]:
    prefix = side.upper()
    lines = [
        f"export const {prefix}_IDENTITY = {ts_string(pin.identity)};",
        f"export const {prefix}_VERSION = {ts_string(pin.version)};",
        f"export const {prefix}_IR_FORMAT = {ts_string(pin.ir_format)};",
        f"export const {prefix}_IR_SHA256 = {ts_string(pin.canonical_sha256)};",
        f"export const {prefix}_FILE_SHA256 = {ts_string(pin.file_sha256)};",
        f"export const {prefix}_CONTRACT_PIN = {ts_string(pin.pin)};",
        f"export const {prefix}_DOMAIN_PACKAGE = {ts_string(pin.domain_package)};",
        f"export const {prefix}_DOMAIN_VERSION = {ts_string(pin.domain_package_version)};",
    ]
    targets = plan.source_link_targets if side == "source" else plan.destination_link_targets
    for target in targets:
        target_prefix = constant_prefix(target.ts_name)
        lines.extend(
            [
                f"export const {prefix}_{target_prefix}_IDENTITY = {ts_string(target.identity)};",
                f"export const {prefix}_{target_prefix}_VERSION = {ts_string(target.version)};",
            ]
        )
    return lines


def _render_domain_imports(plan: SkeletonPlan, side: Side) -> list[str]:
    pin = _side_pin(plan, side)
    root = plan.source_object if side == "source" else plan.destination_object
    lines = [
        f"import type {{ {root.ts_name} as {_root_ref_name(side, root.ts_name)} }} "
        f"from {ts_string(pin.domain_package)};",
        "import {",
    ]
    for target in _side_objects(plan, side):
        prefix = constant_prefix(target.ts_name)
        lines.append(f"  {prefix}_IDENTITY as _{side}{target.ts_name}Identity,")
        lines.append(f"  {prefix}_VERSION as _{side}{target.ts_name}Version,")
    lines.append(f"}} from {ts_string(pin.domain_package)};")
    return lines


def _render_mapping_types() -> list[str]:
    return [
        'export type MappingRequirement = "destination_field" | "removed_field_disposition";',
        "",
        "export interface MappingGap {",
        "  readonly requirement: MappingRequirement;",
        "  readonly field: string;",
        "}",
        "",
        "export type MappingResult<T> =",
        "  | { readonly ok: true; readonly value: T }",
        "  | { readonly ok: false; readonly gap: MappingGap };",
        "",
        "export function mapped<T>(value: T): MappingResult<T> {",
        "  return { ok: true, value };",
        "}",
        "",
        "export function mappingGap(",
        "  requirement: MappingRequirement,",
        "  field: string,",
        "): MappingGap {",
        "  return { requirement, field };",
        "}",
        "",
        "export interface MissingMapping {",
        '  readonly kind: "missing_mapping";',
        "  readonly requirement: MappingRequirement;",
        "  readonly field: string;",
        "  readonly sourceIdentity: string;",
        "  readonly sourceVersion: string;",
        "  readonly sourceContractPin: string;",
        "  readonly destinationIdentity: string;",
        "  readonly destinationVersion: string;",
        "  readonly destinationContractPin: string;",
        "  readonly message: string;",
        "}",
        "",
        "export interface ValidationError {",
        '  readonly side: "source" | "destination";',
        "  readonly field: string;",
        "  readonly detail: string;",
        "}",
        "",
        "export interface InvalidSource {",
        '  readonly kind: "invalid_source";',
        '  readonly side: "source";',
        "  readonly field: string;",
        "  readonly detail: string;",
        "  readonly message: string;",
        "}",
        "",
        "export interface InvalidDestination {",
        '  readonly kind: "invalid_destination";',
        '  readonly side: "destination";',
        "  readonly field: string;",
        "  readonly detail: string;",
        "  readonly message: string;",
        "}",
        "",
        "export type MigrationError = MissingMapping | InvalidSource | InvalidDestination;",
        "",
        "export type MigrationResult =",
        "  | { readonly ok: true; readonly destination: DestinationProduct }",
        "  | { readonly ok: false; readonly error: MigrationError };",
        "",
        'export function migrationErrorKind(error: MigrationError): MigrationError["kind"] {',
        "  return error.kind;",
        "}",
        "",
        "export function missingMappingOf(",
        "  error: MigrationError,",
        "): MissingMapping | undefined {",
        '  return error.kind === "missing_mapping" ? error : undefined;',
        "}",
        "",
        "function missingMapping(gap: MappingGap): MissingMapping {",
        "  const requirement =",
        '    gap.requirement === "destination_field"',
        '      ? "destination field"',
        '      : "removed source field disposition";',
        "  return {",
        '    kind: "missing_mapping",',
        "    requirement: gap.requirement,",
        "    field: gap.field,",
        "    sourceIdentity: SOURCE_IDENTITY,",
        "    sourceVersion: SOURCE_VERSION,",
        "    sourceContractPin: SOURCE_CONTRACT_PIN,",
        "    destinationIdentity: DESTINATION_IDENTITY,",
        "    destinationVersion: DESTINATION_VERSION,",
        "    destinationContractPin: DESTINATION_CONTRACT_PIN,",
        "    message:",
        "      `missing_mapping: ${requirement} ${gap.field} ` +",
        "      `(${SOURCE_IDENTITY}@${SOURCE_VERSION} [${SOURCE_CONTRACT_PIN}] -> ` +",
        "      `${DESTINATION_IDENTITY}@${DESTINATION_VERSION} [${DESTINATION_CONTRACT_PIN}])`,",
        "  };",
        "}",
        "",
        "function invalidSource(error: ValidationError): InvalidSource {",
        "  return {",
        '    kind: "invalid_source",',
        '    side: "source",',
        "    field: error.field,",
        "    detail: error.detail,",
        "    message: `invalid_source: ${error.field} (${error.side}): ${error.detail}`,",
        "  };",
        "}",
        "",
        "function invalidDestination(error: ValidationError): InvalidDestination {",
        "  return {",
        '    kind: "invalid_destination",',
        '    side: "destination",',
        "    field: error.field,",
        "    detail: error.detail,",
        "    message: `invalid_destination: ${error.field} (${error.side}): ${error.detail}`,",
        "  };",
        "}",
        "",
    ]


def _render_presence_types(field: TsField) -> list[str]:
    presence = presence_type(field)
    disposition = disposition_type(field)
    function = presence_function(field)
    if field.logical_type == "int":
        variants = [
            '  | { readonly kind: "absent" }',
            '  | { readonly kind: "present_zero" }',
            '  | { readonly kind: "present_positive"; readonly value: bigint }',
            '  | { readonly kind: "present_negative"; readonly value: bigint };',
        ]
        body = [
            f"export type {presence} =",
            *variants,
            "",
            f"export function {function}(source: SourceProduct): {presence} {{",
            f"  if (!Object.prototype.hasOwnProperty.call(source, {ts_string(field.name)})) {{",
            '    return { kind: "absent" };',
            "  }",
            f"  const value: unknown = source.{field.name};",
            '  if (typeof value !== "bigint") {',
            f'    throw new TypeError("{field.name} must be a bigint when present.");',
            "  }",
            "  if (value === 0n) {",
            '    return { kind: "present_zero" };',
            "  }",
            "  return value > 0n",
            '    ? { kind: "present_positive", value }',
            '    : { kind: "present_negative", value };',
            "}",
            "",
        ]
    elif field.logical_type == "str":
        body = [
            f"export type {presence} =",
            '  | { readonly kind: "absent" }',
            '  | { readonly kind: "present"; readonly value: string };',
            "",
            f"export function {function}(source: SourceProduct): {presence} {{",
            f"  if (!Object.prototype.hasOwnProperty.call(source, {ts_string(field.name)})) {{",
            '    return { kind: "absent" };',
            "  }",
            f"  const value: unknown = source.{field.name};",
            '  if (typeof value !== "string") {',
            f'    throw new TypeError("{field.name} must be a string when present.");',
            "  }",
            '  return { kind: "present", value };',
            "}",
            "",
        ]
    else:
        body = [
            f"export type {presence} =",
            '  | { readonly kind: "absent" }',
            '  | { readonly kind: "present"; readonly value: boolean };',
            "",
            f"export function {function}(source: SourceProduct): {presence} {{",
            f"  if (!Object.prototype.hasOwnProperty.call(source, {ts_string(field.name)})) {{",
            '    return { kind: "absent" };',
            "  }",
            f"  const value: unknown = source.{field.name};",
            '  if (typeof value !== "boolean") {',
            f'    throw new TypeError("{field.name} must be a boolean when present.");',
            "  }",
            '  return { kind: "present", value };',
            "}",
            "",
        ]
    return [
        *body,
        f'export type {disposition} = "discarded";',
        "",
    ]


def _render_mapping_interface(plan: SkeletonPlan) -> list[str]:
    lines = ["export interface ProductMapping {"]
    for field in plan.mapped_fields:
        lines.append(
            f"  {mapping_method(field)}(source: SourceProduct): MappingResult<{field.ts_type}>;"
        )
    for field in plan.removed_optional_fields:
        lines.append(
            f"  {disposition_method(field)}("
            f"presence: {presence_type(field)}"
            f"): MappingResult<{disposition_type(field)}>;"
        )
    lines.extend(["}", ""])
    return lines


def _ref_literal_inline(target: TsObject, access: str) -> str:
    entries: list[str] = []
    for field in target.fields:
        field_access = f"{access}.{field.name}"
        if not field.required:
            entries.append(
                f"...({field_access} === undefined ? {{}} : {{ {field.name}: {field_access} }})"
            )
        else:
            entries.append(f"{field.name}: {field_access}")
    return "{ " + ", ".join(entries) + " }"


def _render_destination_field_expression(
    plan: SkeletonPlan, destination_field: TsField
) -> list[str]:
    source_field = plan.source_object.field(destination_field.name)
    safe = (
        source_field is not None
        and source_field.logical_type == destination_field.logical_type
        and source_field.required == destination_field.required
        and source_field.nullable == destination_field.nullable
    )
    name = destination_field.name
    if safe:
        if not destination_field.required:
            return [f"    ...(source.{name} === undefined ? {{}} : {{ {name}: source.{name} }}),"]
        return [f"    {name}: source.{name},"]
    variable = f"mapped{camel_case(destination_field.name)}"
    return [f"    {name}: {variable}.value,"]


def _render_destination_link_entries(
    plan: SkeletonPlan,
    destination_link: TsLink,
    source_target: TsObject,
    destination_target: TsObject,
) -> list[str]:
    access = f"source.{destination_link.name}"
    del destination_target
    if not destination_link.required:
        inline = _ref_literal_inline(source_target, access)
        return [
            f"    ...({access} === undefined ? {{}} : {{ {destination_link.name}: {inline} }}),"
        ]
    if destination_link.nullable:
        inline = _ref_literal_inline(source_target, access)
        return [f"    {destination_link.name}: {access} === null ? null : {inline},"]
    lines = [f"    {destination_link.name}: {{"]
    for field in source_target.fields:
        field_access = f"{access}.{field.name}"
        if not field.required:
            lines.append(
                f"      ...({field_access} === undefined ? {{}} : "
                f"{{ {field.name}: {field_access} }}),"
            )
        else:
            lines.append(f"      {field.name}: {field_access},")
    lines.append("    },")
    return lines


def _render_migrate(plan: SkeletonPlan) -> list[str]:
    lines = [
        "export function migrate(source: SourceProduct): MigrationResult {",
        "  return migrateWith(source, new ApplicationMapping());",
        "}",
        "",
        "export function migrateWith<M extends ProductMapping>(",
        "  source: SourceProduct,",
        "  mapping: M,",
        "): MigrationResult {",
        "  const sourceError = validateSource(source);",
        "  if (sourceError !== undefined) {",
        "    return { ok: false, error: invalidSource(sourceError) };",
        "  }",
    ]
    for field in plan.mapped_fields:
        variable = f"mapped{camel_case(field.name)}"
        lines.extend(
            [
                f"  const {variable} = mapping.{mapping_method(field)}(source);",
                f"  if (!{variable}.ok) {{",
                f"    return {{ ok: false, error: missingMapping({variable}.gap) }};",
                "  }",
            ]
        )
    for field in plan.removed_optional_fields:
        presence_variable = f"presence{camel_case(field.name)}"
        variable = f"disposition{camel_case(field.name)}"
        lines.extend(
            [
                f"  const {presence_variable} = {presence_function(field)}(source);",
                f"  const {variable} = mapping.{disposition_method(field)}({presence_variable});",
                f"  if (!{variable}.ok) {{",
                f"    return {{ ok: false, error: missingMapping({variable}.gap) }};",
                "  }",
                f"  void {variable}.value;",
            ]
        )
    lines.append("  const destination: DestinationProduct = {")
    for field in plan.destination_object.fields:
        lines.extend(_render_destination_field_expression(plan, field))
    for destination_link, source_target, destination_target in plan.safe_links:
        lines.extend(
            _render_destination_link_entries(
                plan, destination_link, source_target, destination_target
            )
        )
    lines.extend(
        [
            "  };",
            "  const destinationError = validateDestination(destination);",
            "  if (destinationError !== undefined) {",
            "    return { ok: false, error: invalidDestination(destinationError) };",
            "  }",
            "  return { ok: true, destination };",
            "}",
        ]
    )
    return lines


def render_index(plan: SkeletonPlan) -> str:
    source_root = plan.source_object
    destination_root = plan.destination_object
    lines: list[str] = [
        f"// @generated by codology.evolution.migration_ts {GENERATOR_VERSION}",
        f"// Source contract: {plan.source.identity}@{plan.source.version} ({plan.source.pin})",
        f"// Source pinned domain dependency: {plan.source.domain_package} "
        f"=={plan.source.domain_package_version}",
        f"// Destination contract: {plan.destination.identity}@{plan.destination.version} "
        f"({plan.destination.pin})",
        f"// Destination pinned domain dependency: {plan.destination.domain_package} "
        f"=={plan.destination.domain_package_version}",
        "//",
        "// Generator-owned file. Do not edit; regeneration replaces it.",
        "// Application-owned mapping lives in `src/application.ts`.",
        "",
        *_render_domain_imports(plan, "source"),
        *_render_domain_imports(plan, "destination"),
        'import { ApplicationMapping } from "./application.js";',
        "",
        f"export const MIGRATION_FORMAT = {ts_string(MIGRATION_FORMAT)};",
        f"export const GENERATOR_VERSION = {ts_string(GENERATOR_VERSION)};",
        "",
        *_render_contract_constants(plan, "source", plan.source),
        "",
        *_render_contract_constants(plan, "destination", plan.destination),
        "",
        f"export type SourceProduct = {_root_ref_name('source', source_root.ts_name)};",
        f"export type DestinationProduct = "
        f"{_root_ref_name('destination', destination_root.ts_name)};",
        "",
        *_render_mapping_types(),
    ]
    for field in plan.removed_optional_fields:
        lines.extend(_render_presence_types(field))
    lines.extend(_render_mapping_interface(plan))
    lines.extend(render_validation(plan))
    lines.extend(_render_migrate(plan))
    return "\n".join(lines) + "\n"


def render_package_json(plan: SkeletonPlan) -> str:
    source = plan.source
    destination = plan.destination
    manifest: dict[str, object] = {
        "name": plan.package_name,
        "version": "0.1.0",
        "private": True,
        "type": "module",
        "main": "./dist/index.js",
        "types": "./dist/index.d.ts",
        "exports": {
            ".": {
                "types": "./dist/index.d.ts",
                "import": "./dist/index.js",
            }
        },
        "dependencies": {
            source.domain_package: source.domain_package_version,
            destination.domain_package: destination.domain_package_version,
        },
        "scripts": {"build": "tsc -p tsconfig.json"},
    }
    return json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"


def render_tsconfig(plan: SkeletonPlan) -> str:
    del plan
    config: dict[str, object] = {
        "compilerOptions": {
            "target": "ES2022",
            "module": "NodeNext",
            "moduleResolution": "NodeNext",
            "strict": True,
            "exactOptionalPropertyTypes": True,
            "noUncheckedIndexedAccess": True,
            "forceConsistentCasingInFileNames": True,
            "skipLibCheck": True,
            "declaration": True,
            "sourceMap": True,
            "rootDir": "src",
            "outDir": "dist",
            "noEmitOnError": True,
        },
        "include": ["src/**/*.ts"],
    }
    return json.dumps(config, indent=2, ensure_ascii=False) + "\n"


def render_application_template(plan: SkeletonPlan) -> str:
    imports = ["MappingResult", "ProductMapping", "SourceProduct"]
    for field in plan.removed_optional_fields:
        imports.extend([presence_type(field), disposition_type(field)])
    source_label = f"{plan.source.identity}@{plan.source.version}"
    destination_label = f"{plan.destination.identity}@{plan.destination.version}"
    lines = [
        f"// Application-owned mapping for {plan.source.identity}: "
        f"{source_label} -> {destination_label}.",
        "//",
        "// This file is never overwritten by codology.evolution.migration_ts.",
        "// Complete the handwritten decisions below and keep returning failed",
        "// MappingResult gaps until each required mapping is resolved.",
        "",
        "import type {",
        *[f"  {name}," for name in imports],
        '} from "./index.js";',
        "",
        "/** Handwritten decisions for this pinned migration. */",
        "export class ApplicationMapping implements ProductMapping {",
    ]
    for field in plan.mapped_fields:
        obligation_identity = field_identity(plan, field.name)
        lines.extend(
            [
                f"  {mapping_method(field)}(_source: SourceProduct): "
                f"MappingResult<{field.ts_type}> {{",
                "    return {",
                "      ok: false,",
                "      gap: {",
                '        requirement: "destination_field",',
                f"        field: {ts_string(obligation_identity)},",
                "      },",
                "    };",
                "  }",
            ]
        )
    for field in plan.removed_optional_fields:
        obligation_identity = field_identity(plan, field.name)
        lines.extend(
            [
                f"  {disposition_method(field)}(",
                f"    _presence: {presence_type(field)},",
                f"  ): MappingResult<{disposition_type(field)}> {{",
                "    return {",
                "      ok: false,",
                "      gap: {",
                '        requirement: "removed_field_disposition",',
                f"        field: {ts_string(obligation_identity)},",
                "      },",
                "    };",
                "  }",
            ]
        )
    lines.extend(["}", ""])
    return "\n".join(lines)
