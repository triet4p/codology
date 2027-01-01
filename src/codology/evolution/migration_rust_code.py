"""Render generator-owned and application-owned Rust migration skeleton files."""

from __future__ import annotations

from codology.evolution.migration_rust_model import (
    GENERATOR_VERSION,
    MIGRATION_FORMAT,
    ContractPin,
    MappingObligation,
    RustField,
    RustLink,
    RustObject,
    SkeletonPlan,
    camel_case,
    constant_prefix,
    rust_string,
)


def mapping_method(field: RustField) -> str:
    return f"map_{field.name}"


def disposition_method(field: RustField) -> str:
    return f"dispose_{field.name}"


def presence_type(field: RustField) -> str:
    return f"{camel_case(field.name)}Presence"


def disposition_type(field: RustField) -> str:
    return f"{camel_case(field.name)}Disposition"


def presence_function(field: RustField) -> str:
    return f"{field.name}_presence"


def field_identity(plan: SkeletonPlan, field_name: str) -> str:
    return f"{plan.source.identity}.{field_name}"


def obligations(plan: SkeletonPlan) -> tuple[MappingObligation, ...]:
    items: list[MappingObligation] = []
    for field in plan.mapped_fields:
        items.append(
            MappingObligation(
                "destination_field",
                field.name,
                field_identity(plan, field.name),
                mapping_method(field),
            )
        )
    for field in plan.removed_optional_fields:
        items.append(
            MappingObligation(
                "removed_field_disposition",
                field.name,
                field_identity(plan, field.name),
                disposition_method(field),
            )
        )
    return tuple(items)


def _render_contract_constants(plan: SkeletonPlan, side: str, pin: ContractPin) -> list[str]:
    prefix = side.upper()
    lines = [
        f"pub const {prefix}_IDENTITY: &str = {rust_string(pin.identity)};",
        f"pub const {prefix}_VERSION: &str = {rust_string(pin.version)};",
        f"pub const {prefix}_IR_FORMAT: &str = {rust_string(pin.ir_format)};",
        f"pub const {prefix}_IR_SHA256: &str = {rust_string(pin.canonical_sha256)};",
        f"pub const {prefix}_FILE_SHA256: &str = {rust_string(pin.file_sha256)};",
        f"pub const {prefix}_CONTRACT_PIN: &str = {rust_string(pin.pin)};",
        f"pub const {prefix}_DOMAIN_CRATE: &str = {rust_string(pin.domain_crate)};",
        f"pub const {prefix}_DOMAIN_VERSION: &str = {rust_string(pin.domain_crate_version)};",
    ]
    targets = plan.source_link_targets if side == "source" else plan.destination_link_targets
    for target in targets:
        target_prefix = constant_prefix(target.rust_name)
        lines.extend(
            [
                f"pub const {prefix}_{target_prefix}_IDENTITY: &str = "
                f"{rust_string(target.identity)};",
                f"pub const {prefix}_{target_prefix}_VERSION: &str = "
                f"{rust_string(target.version)};",
            ]
        )
    return lines


def _render_presence_types(field: RustField) -> list[str]:
    presence = presence_type(field)
    disposition = disposition_type(field)
    function = presence_function(field)
    if field.logical_type == "int":
        variants = [
            "    Absent,",
            "    PresentZero,",
            "    PresentPositive(i64),",
            "    PresentNegative(i64),",
        ]
        scrutinee = f"source.{field.name}"
        match_lines = [
            f"        None => {presence}::Absent,",
            f"        Some(0) => {presence}::PresentZero,",
            f"        Some(value) if value > 0 => {presence}::PresentPositive(value),",
            f"        Some(value) => {presence}::PresentNegative(value),",
        ]
    elif field.logical_type == "str":
        variants = ["    Absent,", "    Present(String),"]
        scrutinee = f"&source.{field.name}"
        match_lines = [
            f"        None => {presence}::Absent,",
            f"        Some(value) => {presence}::Present(value.clone()),",
        ]
    else:
        variants = ["    Absent,", "    Present(bool),"]
        scrutinee = f"source.{field.name}"
        match_lines = [
            f"        None => {presence}::Absent,",
            f"        Some(value) => {presence}::Present(value),",
        ]
    return [
        "#[derive(Debug, Clone, PartialEq, Eq)]",
        f"pub enum {presence} {{",
        *variants,
        "}",
        "",
        f"pub fn {function}(source: &SourceProduct) -> {presence} {{",
        f"    match {scrutinee} {{",
        *match_lines,
        "    }",
        "}",
        "",
        "#[derive(Debug, Clone, Copy, PartialEq, Eq)]",
        f"pub enum {disposition} {{",
        "    Discarded,",
        "}",
        "",
    ]


def _render_validation(plan: SkeletonPlan, side: str, targets: list[RustObject]) -> list[str]:
    prefix = side.upper()
    crate = plan.source_crate_ident if side == "source" else plan.destination_crate_ident
    function = "validate_source" if side == "source" else "validate_destination"
    parameter = "source" if side == "source" else "destination"
    parameter_type = "SourceProduct" if side == "source" else "DestinationProduct"
    lines = [f"pub fn {function}({parameter}: &{parameter_type}) -> Result<(), ValidationError> {{"]
    lines.append(f"    let _ = {parameter};")
    for target in targets:
        target_rust_prefix = constant_prefix(target.rust_name)
        if target.identity == plan.source.identity:
            expected_identity = f"{prefix}_IDENTITY"
            expected_version = f"{prefix}_VERSION"
        else:
            expected_identity = f"{prefix}_{target_rust_prefix}_IDENTITY"
            expected_version = f"{prefix}_{target_rust_prefix}_VERSION"
        lines.append(
            "    validate_contract(\n"
            f"        {rust_string(side)},\n"
            f"        {rust_string(target.identity)},\n"
            f"        {crate}::{target_rust_prefix}_IDENTITY,\n"
            f"        {crate}::{target_rust_prefix}_VERSION,\n"
            f"        {expected_identity},\n"
            f"        {expected_version},\n"
            "    )?;"
        )
    lines.extend(["    Ok(())", "}", ""])
    return lines


def _render_destination_ref(
    plan: SkeletonPlan,
    destination_link: RustLink,
    source_target: RustObject,
    destination_target: RustObject,
) -> str:
    ref_type = f"{plan.destination_crate_ident}::{destination_target.rust_name}Ref"
    access = f"source.{destination_link.name}"
    if destination_link.optional:
        assignments: list[str] = []
        for field in destination_target.fields:
            value = (
                f"value.{field.name}.clone()"
                if field.logical_type == "str"
                else (f"value.{field.name}")
            )
            assignments.append(f"{field.name}: {value}")
        return f"{access}.as_ref().map(|value| {ref_type} {{ {', '.join(assignments)} }})"
    assignments = []
    for field in source_target.fields:
        value = (
            f"{access}.{field.name}.clone()"
            if field.logical_type == "str"
            else (f"{access}.{field.name}")
        )
        assignments.append(f"{field.name}: {value}")
    return f"{ref_type} {{ {', '.join(assignments)} }}"


def _render_migrate(plan: SkeletonPlan) -> list[str]:
    lines = [
        "pub fn migrate(source: &SourceProduct) -> Result<DestinationProduct, MigrationError> {",
        "    migrate_with(source, &ApplicationMapping)",
        "}",
        "",
        "pub fn migrate_with<M: ProductMapping + ?Sized>(",
        "    source: &SourceProduct,",
        "    mapping: &M,",
        ") -> Result<DestinationProduct, MigrationError> {",
        "    validate_source(source).map_err(MigrationError::InvalidSource)?;",
    ]
    for field in plan.mapped_fields:
        lines.append(
            f"    let mapped_{field.name} = mapping\n"
            f"        .{mapping_method(field)}(source)\n"
            "        .map_err(|gap| MigrationError::MissingMapping("
            "MissingMapping::from_gap(gap)))?;"
        )
    for field in plan.removed_optional_fields:
        lines.append(
            f"    let presence_{field.name} = {presence_function(field)}(source);\n"
            f"    let _disposition_{field.name} = mapping\n"
            f"        .{disposition_method(field)}(presence_{field.name})\n"
            "        .map_err(|gap| MigrationError::MissingMapping("
            "MissingMapping::from_gap(gap)))?;"
        )
    lines.append("    let destination = DestinationProduct {")
    for field in plan.destination_object.fields:
        source_field = plan.source_object.field(field.name)
        if source_field is not None and (
            source_field.logical_type == field.logical_type
            and source_field.required == field.required
            and source_field.nullable == field.nullable
        ):
            expression = (
                f"source.{field.name}.clone()"
                if field.logical_type == "str"
                else f"source.{field.name}"
            )
            lines.append(f"        {field.name}: {expression},")
        else:
            lines.append(f"        {field.name}: mapped_{field.name},")
    for destination_link, source_target, destination_target in plan.safe_links:
        expression = _render_destination_ref(
            plan, destination_link, source_target, destination_target
        )
        lines.append(f"        {destination_link.name}: {expression},")
    lines.extend(
        [
            "    };",
            "    validate_destination(&destination).map_err(MigrationError::InvalidDestination)?;",
            "    Ok(destination)",
            "}",
        ]
    )
    return lines


def _render_lib(plan: SkeletonPlan) -> str:
    lines: list[str] = [
        f"//! @generated by codology.evolution.migration_rust {GENERATOR_VERSION}",
        f"//! Source contract: {plan.source.identity}@{plan.source.version} ({plan.source.pin})",
        f"//! Source pinned domain dependency: {plan.source.domain_crate} "
        f"=={plan.source.domain_crate_version}",
        f"//! Destination contract: {plan.destination.identity}@{plan.destination.version} "
        f"({plan.destination.pin})",
        f"//! Destination pinned domain dependency: {plan.destination.domain_crate} "
        f"=={plan.destination.domain_crate_version}",
        "//!",
        "//! Generator-owned file. Do not edit; regeneration replaces it.",
        "//! Application-owned mapping lives in `src/application.rs`.",
        "",
        "pub mod application;",
        "",
        "use application::ApplicationMapping;",
        "",
        f"pub const MIGRATION_FORMAT: &str = {rust_string(MIGRATION_FORMAT)};",
        f"pub const GENERATOR_VERSION: &str = {rust_string(GENERATOR_VERSION)};",
        "",
        *_render_contract_constants(plan, "source", plan.source),
        "",
        *_render_contract_constants(plan, "destination", plan.destination),
        "",
        f"pub type SourceProduct = {plan.source_crate_ident}::{plan.source_object.rust_name};",
        "pub type DestinationProduct = "
        f"{plan.destination_crate_ident}::{plan.destination_object.rust_name};",
        "",
        "#[derive(Debug, Clone, Copy, PartialEq, Eq)]",
        "pub enum MappingRequirement {",
        "    DestinationField,",
        "    RemovedFieldDisposition,",
        "}",
        "",
        "#[derive(Debug, Clone, Copy, PartialEq, Eq)]",
        "pub struct MappingGap {",
        "    pub requirement: MappingRequirement,",
        "    pub field: &'static str,",
        "}",
        "",
        "impl MappingGap {",
        "    pub const fn destination_field(field: &'static str) -> Self {",
        "        Self {",
        "            requirement: MappingRequirement::DestinationField,",
        "            field,",
        "        }",
        "    }",
        "",
        "    pub const fn removed_field_disposition(field: &'static str) -> Self {",
        "        Self {",
        "            requirement: MappingRequirement::RemovedFieldDisposition,",
        "            field,",
        "        }",
        "    }",
        "}",
        "",
        "#[derive(Debug, Clone, Copy, PartialEq, Eq)]",
        "pub struct MissingMapping {",
        "    pub requirement: MappingRequirement,",
        "    pub field: &'static str,",
        "    pub source_identity: &'static str,",
        "    pub source_version: &'static str,",
        "    pub source_contract_pin: &'static str,",
        "    pub destination_identity: &'static str,",
        "    pub destination_version: &'static str,",
        "    pub destination_contract_pin: &'static str,",
        "}",
        "",
        "impl MissingMapping {",
        "    fn from_gap(gap: MappingGap) -> Self {",
        "        Self {",
        "            requirement: gap.requirement,",
        "            field: gap.field,",
        "            source_identity: SOURCE_IDENTITY,",
        "            source_version: SOURCE_VERSION,",
        "            source_contract_pin: SOURCE_CONTRACT_PIN,",
        "            destination_identity: DESTINATION_IDENTITY,",
        "            destination_version: DESTINATION_VERSION,",
        "            destination_contract_pin: DESTINATION_CONTRACT_PIN,",
        "        }",
        "    }",
        "}",
        "",
        "#[derive(Debug, Clone, PartialEq, Eq)]",
        "pub struct ValidationError {",
        "    pub side: &'static str,",
        "    pub field: &'static str,",
        "    pub detail: String,",
        "}",
        "",
        "#[derive(Debug, Clone, PartialEq, Eq)]",
        "pub enum MigrationError {",
        "    MissingMapping(MissingMapping),",
        "    InvalidSource(ValidationError),",
        "    InvalidDestination(ValidationError),",
        "}",
        "",
        "impl MigrationError {",
        "    pub fn kind(&self) -> &'static str {",
        "        match self {",
        '            MigrationError::MissingMapping(_) => "missing_mapping",',
        '            MigrationError::InvalidSource(_) => "invalid_source",',
        '            MigrationError::InvalidDestination(_) => "invalid_destination",',
        "        }",
        "    }",
        "",
        "    pub fn missing_mapping(&self) -> Option<&MissingMapping> {",
        "        match self {",
        "            MigrationError::MissingMapping(value) => Some(value),",
        "            _ => None,",
        "        }",
        "    }",
        "}",
        "",
        "impl std::fmt::Display for MigrationError {",
        "    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {",
        "        match self {",
        "            MigrationError::MissingMapping(item) => {",
        "                let requirement = match item.requirement {",
        '                    MappingRequirement::DestinationField => "destination field",',
        "                    MappingRequirement::RemovedFieldDisposition => {",
        '                        "removed source field disposition"',
        "                    }",
        "                };",
        "                write!(",
        "                    formatter,",
        '                    "missing_mapping: {} {} ({}@{} [{}] -> {}@{} [{}])",',
        "                    requirement,",
        "                    item.field,",
        "                    item.source_identity,",
        "                    item.source_version,",
        "                    item.source_contract_pin,",
        "                    item.destination_identity,",
        "                    item.destination_version,",
        "                    item.destination_contract_pin,",
        "                )",
        "            }",
        "            MigrationError::InvalidSource(item) => write!(",
        "                formatter,",
        '                "invalid_source: {} ({}): {}",',
        "                item.field,",
        "                item.side,",
        "                item.detail,",
        "            ),",
        "            MigrationError::InvalidDestination(item) => write!(",
        "                formatter,",
        '                "invalid_destination: {} ({}): {}",',
        "                item.field,",
        "                item.side,",
        "                item.detail,",
        "            ),",
        "        }",
        "    }",
        "}",
        "",
        "impl std::error::Error for MigrationError {}",
        "",
        "pub trait ProductMapping {",
    ]
    for field in plan.mapped_fields:
        lines.append(
            f"    fn {mapping_method(field)}(&self, source: &SourceProduct) -> "
            f"Result<{field.rust_type}, MappingGap>;"
        )
    for field in plan.removed_optional_fields:
        lines.append(
            f"    fn {disposition_method(field)}(\n"
            f"        &self,\n"
            f"        presence: {presence_type(field)},\n"
            f"    ) -> Result<{disposition_type(field)}, MappingGap>;"
        )
    lines.extend(["}", ""])
    for field in plan.removed_optional_fields:
        lines.extend(_render_presence_types(field))

    source_targets = [plan.source_object, *plan.source_link_targets]
    destination_targets = [plan.destination_object, *plan.destination_link_targets]
    lines.extend(
        [
            "fn validate_contract(",
            "    side: &'static str,",
            "    field: &'static str,",
            "    actual_identity: &str,",
            "    actual_version: &str,",
            "    expected_identity: &str,",
            "    expected_version: &str,",
            ") -> Result<(), ValidationError> {",
            "    if actual_identity != expected_identity || actual_version != expected_version {",
            "        return Err(ValidationError {",
            "            side,",
            "            field,",
            "            detail: format!(",
            '                "pinned domain crate reports {actual_identity}@{actual_version}, '
            'expected {expected_identity}@{expected_version}"',
            "            ),",
            "        });",
            "    }",
            "    Ok(())",
            "}",
            "",
        ]
    )
    lines.extend(_render_validation(plan, "source", source_targets))
    lines.extend(_render_validation(plan, "destination", destination_targets))
    lines.extend(_render_migrate(plan))
    return "\n".join(lines) + "\n"


def render_cargo_toml(plan: SkeletonPlan) -> str:
    source = plan.source
    destination = plan.destination
    return (
        f"# @generated by codology.evolution.migration_rust {GENERATOR_VERSION}\n"
        f"# Source contract: {source.identity}@{source.version} ({source.pin})\n"
        f"# Destination contract: {destination.identity}@{destination.version} "
        f"({destination.pin})\n"
        "# Do not edit this file; regeneration replaces it.\n"
        "[package]\n"
        f'name = "{plan.crate_name}"\n'
        'version = "0.1.0"\n'
        'edition = "2021"\n'
        "publish = false\n"
        "\n"
        "[dependencies]\n"
        f'{source.domain_crate} = {{ path = "{plan.source_dep_path}", '
        f'version = "={source.domain_crate_version}" }}\n'
        f'{destination.domain_crate} = {{ path = "{plan.destination_dep_path}", '
        f'version = "={destination.domain_crate_version}" }}\n'
    )


def render_application_template(plan: SkeletonPlan) -> str:
    imports = ["MappingGap", "ProductMapping", "SourceProduct"]
    for field in plan.removed_optional_fields:
        imports.extend([presence_type(field), disposition_type(field)])
    source_label = f"{plan.source.identity}@{plan.source.version}"
    destination_label = f"{plan.destination.identity}@{plan.destination.version}"
    lines = [
        f"//! Application-owned mapping for {plan.source.identity}: "
        f"{source_label} -> {destination_label}.",
        "//!",
        "//! This file is never overwritten by codology.evolution.migration_rust.",
        "//! Complete the handwritten decisions below and keep returning",
        "//! `MappingGap` until each required mapping is resolved.",
        "",
        "use crate::{",
        *[f"    {name}," for name in imports],
        "};",
        "",
        "/// Handwritten decisions for this pinned migration.",
        "pub struct ApplicationMapping;",
        "",
        "impl ProductMapping for ApplicationMapping {",
    ]
    for field in plan.mapped_fields:
        obligation_identity = field_identity(plan, field.name)
        lines.extend(
            [
                f"    fn {mapping_method(field)}(&self, _source: &SourceProduct) "
                f"-> Result<{field.rust_type}, MappingGap> {{",
                "        Err(MappingGap::destination_field(",
                f"            {rust_string(obligation_identity)},",
                "        ))",
                "    }",
            ]
        )
    for field in plan.removed_optional_fields:
        obligation_identity = field_identity(plan, field.name)
        lines.extend(
            [
                f"    fn {disposition_method(field)}(",
                "        &self,",
                f"        _presence: {presence_type(field)},",
                f"    ) -> Result<{disposition_type(field)}, MappingGap> {{",
                "        Err(MappingGap::removed_field_disposition(",
                f"            {rust_string(obligation_identity)},",
                "        ))",
                "    }",
            ]
        )
    lines.extend(["}", ""])
    return "\n".join(lines)


def render_lib(plan: SkeletonPlan) -> str:
    return _render_lib(plan)
