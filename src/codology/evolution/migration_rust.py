"""Generate a pinned Rust migration skeleton between two explicit contract IRs.

The caller supplies the exact pinned source and destination IR files and the
matching generated domain crates. The generator never resolves ``latest`` or a
version label; it pins contracts by canonical IR digest and verifies that each
domain crate was generated from the same IR digest. Generated files are
separate from the application-owned mapping module, which regeneration never
overwrites. Only proven-safe field copies and reference copies are generated;
all other decisions stay in the application-owned mapping interface, and an
incomplete skeleton explicitly reports outstanding mappings without claiming a
completed migration.
"""

from __future__ import annotations

import json
import os
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Final, cast

from codology.evolution.migration_rust_code import (
    obligations,
    render_application_template,
    render_cargo_toml,
    render_lib,
)
from codology.evolution.migration_rust_model import (
    CRATE_NAME,
    FIELD_NAME,
    GENERATOR_VERSION,
    MIGRATION_FORMAT,
    RUST_KEYWORDS,
    SCALAR_TYPES,
    ContractPin,
    GeneratedFile,
    MappingObligation,
    MigrationGenerationError,
    RustField,
    RustLink,
    RustMigrationGeneration,
    RustObject,
    SkeletonPlan,
    crate_ident,
    rust_type_name,
    same_field,
    same_ref_schema,
    sha256_bytes,
)
from codology.model.ir import IR_FORMAT, canonical_ir_bytes

__all__ = [
    "ContractPin",
    "GeneratedFile",
    "MappingObligation",
    "MigrationGenerationError",
    "RustMigrationGeneration",
    "generate_rust_migration",
]

_GENERATOR_VERSION: Final = GENERATOR_VERSION
_MIGRATION_FORMAT: Final = MIGRATION_FORMAT


def _string_mapping(value: object, path: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise MigrationGenerationError(f"{path} must be a JSON object.")
    mapping = cast(Mapping[object, object], value)
    if any(not isinstance(key, str) for key in mapping):
        raise MigrationGenerationError(f"{path} contains a non-string key.")
    return cast(Mapping[str, object], value)


def _required_text(mapping: Mapping[str, object], key: str, path: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value:
        raise MigrationGenerationError(f"{path}.{key} must be a non-empty string.")
    return value


def _optional_bool(mapping: Mapping[str, object], key: str, default: bool, path: str) -> bool:
    value = mapping.get(key, default)
    if not isinstance(value, bool):
        raise MigrationGenerationError(f"{path}.{key} must be a boolean.")
    return value


def _parse_field(value: object, path: str) -> RustField:
    field = _string_mapping(value, path)
    name = _required_text(field, "name", path)
    if name == "_" or not FIELD_NAME.fullmatch(name) or name in RUST_KEYWORDS:
        raise MigrationGenerationError(f"{path}.name is not a valid Rust field name.")
    logical_type = _required_text(field, "logicalType", path)
    if logical_type not in SCALAR_TYPES:
        raise MigrationGenerationError(f"{path}.logicalType {logical_type!r} is unsupported.")
    nullable = _optional_bool(field, "nullable", False, path)
    required = _optional_bool(field, "required", True, path)
    if not required and nullable:
        raise MigrationGenerationError(
            f"{path} is optional and nullable; the skeleton cannot preserve the distinct "
            "missing, null, and value states."
        )
    return RustField(name, logical_type, required, nullable)


def _parse_link(value: object, path: str) -> RustLink:
    link = _string_mapping(value, path)
    name = _required_text(link, "name", path)
    if name == "_" or not FIELD_NAME.fullmatch(name) or name in RUST_KEYWORDS:
        raise MigrationGenerationError(f"{path}.name is not a valid Rust field name.")
    target = _string_mapping(link.get("target"), f"{path}.target")
    if _required_text(target, "kind", f"{path}.target") != "ObjectType":
        raise MigrationGenerationError(f"{path}.target.kind must be 'ObjectType'.")
    nullable = _optional_bool(link, "nullable", False, path)
    required = _optional_bool(link, "required", True, path)
    if not required and nullable:
        raise MigrationGenerationError(
            f"{path} is optional and nullable; the skeleton cannot preserve the distinct "
            "missing, null, and value states."
        )
    return RustLink(
        name,
        _required_text(target, "identity", f"{path}.target"),
        _required_text(target, "version", f"{path}.target"),
        required,
        nullable,
    )


def _parse_object(value: object, path: str) -> RustObject:
    definition = _string_mapping(value, path)
    identity = _required_text(definition, "identity", path)
    version = _required_text(definition, "version", path)
    raw_fields = definition.get("fields", [])
    if raw_fields is None:
        raw_fields = []
    if not isinstance(raw_fields, list):
        raise MigrationGenerationError(f"{path}.fields must be a list or null.")
    fields = tuple(
        _parse_field(item, f"{path}.fields[{index}]")
        for index, item in enumerate(cast(list[object], raw_fields))
    )
    raw_links = definition.get("links", [])
    if raw_links is None:
        raw_links = []
    if not isinstance(raw_links, list):
        raise MigrationGenerationError(f"{path}.links must be a list or null.")
    links = tuple(
        _parse_link(item, f"{path}.links[{index}]")
        for index, item in enumerate(cast(list[object], raw_links))
    )
    names: set[str] = set()
    for item in (*fields, *links):
        if item.name in names:
            raise MigrationGenerationError(f"{path} contains duplicate field or link name.")
        names.add(item.name)
    return RustObject(identity, version, rust_type_name(identity, path), fields, links)


def _read_pinned_ir(path: Path, side: str) -> tuple[dict[str, object], str, str]:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise MigrationGenerationError(f"{side} pinned IR cannot be read: {exc}") from exc
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MigrationGenerationError(f"{side} pinned IR is not valid UTF-8 JSON.") from exc
    if not isinstance(parsed, dict):
        raise MigrationGenerationError(f"{side} pinned IR must be a JSON object.")
    document = cast(dict[str, object], parsed)
    try:
        canonical = canonical_ir_bytes(document)
    except (TypeError, ValueError) as exc:
        raise MigrationGenerationError(f"{side} pinned IR cannot be canonicalized.") from exc
    return document, sha256_bytes(raw), sha256_bytes(canonical)


def _parse_ir_objects(
    document: Mapping[str, object], object_identity: str, side: str
) -> tuple[RustObject, dict[tuple[str, str], RustObject]]:
    if document.get("irFormat") != IR_FORMAT:
        raise MigrationGenerationError(f"{side} pinned IR must use {IR_FORMAT!r}.")
    raw_objects = document.get("objectTypes")
    if not isinstance(raw_objects, list):
        raise MigrationGenerationError(f"{side} pinned IR objectTypes must be a list.")
    objects: dict[tuple[str, str], RustObject] = {}
    for index, raw in enumerate(cast(list[object], raw_objects)):
        parsed = _parse_object(raw, f"{side}.objectTypes[{index}]")
        key = (parsed.identity, parsed.version)
        if key in objects:
            raise MigrationGenerationError(
                f"{side} pinned IR contains duplicate definition "
                f"{parsed.identity}@{parsed.version}."
            )
        objects[key] = parsed
    candidates = [item for item in objects.values() if item.identity == object_identity]
    if len(candidates) != 1:
        raise MigrationGenerationError(
            f"{side} pinned IR must contain exactly one {object_identity} definition."
        )
    return candidates[0], objects


def _read_domain_crate(
    crate_dir: Path, side: str, expected_canonical_sha256: str, object_type: RustObject
) -> tuple[str, str]:
    manifest_path = crate_dir / "Cargo.toml"
    try:
        manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise MigrationGenerationError(
            f"{side} pinned domain crate manifest cannot be read: {crate_dir}"
        ) from exc
    package_raw = manifest.get("package")
    if not isinstance(package_raw, dict):
        raise MigrationGenerationError(f"{side} pinned domain crate manifest lacks [package].")
    package = cast(dict[str, object], package_raw)
    name = package.get("name")
    version = package.get("version")
    if not isinstance(name, str) or not CRATE_NAME.fullmatch(name):
        raise MigrationGenerationError(f"{side} pinned domain crate package.name is invalid.")
    if not isinstance(version, str) or not version:
        raise MigrationGenerationError(f"{side} pinned domain crate package.version is missing.")
    lib_path = crate_dir / "src" / "lib.rs"
    try:
        lib_text = lib_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise MigrationGenerationError(
            f"{side} pinned domain crate source cannot be read: {crate_dir}"
        ) from exc
    expected_header = f"//! Source IR: {IR_FORMAT} sha256:{expected_canonical_sha256}"
    if expected_header not in lib_text.splitlines():
        raise MigrationGenerationError(
            f"{side} domain crate {name}@{version} is not generated from the pinned "
            f"{side} contract IR digest {expected_canonical_sha256}."
        )
    if f"pub struct {object_type.rust_name} {{" not in lib_text:
        raise MigrationGenerationError(
            f"{side} domain crate {name}@{version} does not define {object_type.rust_name}."
        )
    return name, version


def _rel_dependency_path(domain_dir: Path, output_dir: Path) -> str:
    try:
        relative = os.path.relpath(domain_dir.resolve(), output_dir.resolve())
    except ValueError as exc:
        raise MigrationGenerationError(
            "pinned domain crate and output directory must share a filesystem volume."
        ) from exc
    return Path(relative).as_posix()


def _build_plan(
    *,
    source_ir: Path,
    destination_ir: Path,
    source_domain_crate: Path,
    destination_domain_crate: Path,
    object_identity: str,
    output_dir: Path,
) -> SkeletonPlan:
    source_document, source_file_sha, source_canonical_sha = _read_pinned_ir(source_ir, "source")
    destination_document, destination_file_sha, destination_canonical_sha = _read_pinned_ir(
        destination_ir, "destination"
    )
    source_object, source_objects = _parse_ir_objects(source_document, object_identity, "source")
    destination_object, destination_objects = _parse_ir_objects(
        destination_document, object_identity, "destination"
    )
    source_crate, source_crate_version = _read_domain_crate(
        source_domain_crate, "source", source_canonical_sha, source_object
    )
    destination_crate, destination_crate_version = _read_domain_crate(
        destination_domain_crate, "destination", destination_canonical_sha, destination_object
    )
    if source_crate == destination_crate:
        raise MigrationGenerationError(
            "source and destination pinned domain crates must have distinct package names."
        )
    source_pin = ContractPin(
        source_object.identity,
        source_object.version,
        IR_FORMAT,
        source_canonical_sha,
        source_file_sha,
        source_crate,
        source_crate_version,
    )
    destination_pin = ContractPin(
        destination_object.identity,
        destination_object.version,
        IR_FORMAT,
        destination_canonical_sha,
        destination_file_sha,
        destination_crate,
        destination_crate_version,
    )

    safe_fields: list[RustField] = []
    mapped_fields: list[RustField] = []
    for destination_field in destination_object.fields:
        source_field = source_object.field(destination_field.name)
        if source_field is not None and same_field(source_field, destination_field):
            safe_fields.append(destination_field)
        else:
            mapped_fields.append(destination_field)
    removed_optional: list[RustField] = []
    removed_required: list[RustField] = []
    for source_field in source_object.fields:
        if destination_object.field(source_field.name) is not None:
            continue
        if source_field.optional:
            removed_optional.append(source_field)
        else:
            removed_required.append(source_field)

    safe_links: list[tuple[RustLink, RustObject, RustObject]] = []
    source_targets: dict[tuple[str, str], RustObject] = {}
    destination_targets: dict[tuple[str, str], RustObject] = {}
    for destination_link in destination_object.links:
        source_link = source_object.link(destination_link.name)
        if source_link is None:
            raise MigrationGenerationError(
                f"destination reference {destination_link.name!r} has no pinned source "
                "reference; reference mapping is application-owned and not synthesized."
            )
        if (source_link.target_identity, source_link.target_version) != (
            destination_link.target_identity,
            destination_link.target_version,
        ):
            raise MigrationGenerationError(
                f"reference {destination_link.name!r} targets different pinned contracts; "
                "reference retargeting is not synthesized."
            )
        if source_link.required != destination_link.required or (
            source_link.nullable != destination_link.nullable
        ):
            raise MigrationGenerationError(
                f"reference {destination_link.name!r} changes presence; the skeleton cannot "
                "preserve the distinct missing, null, and value states."
            )
        source_target = source_objects.get(
            (source_link.target_identity, source_link.target_version)
        )
        destination_target = destination_objects.get(
            (destination_link.target_identity, destination_link.target_version)
        )
        if source_target is None or destination_target is None:
            raise MigrationGenerationError(
                f"reference {destination_link.name!r} target is absent from a pinned IR."
            )
        if not same_ref_schema(source_target, destination_target):
            raise MigrationGenerationError(
                f"reference {destination_link.name!r} target schema differs; key-preserving "
                "reference copy is not proven safe."
            )
        safe_links.append((destination_link, source_target, destination_target))
        source_targets[(source_target.identity, source_target.version)] = source_target
        destination_targets[(destination_target.identity, destination_target.version)] = (
            destination_target
        )
    for source_link in source_object.links:
        if destination_object.link(source_link.name) is None:
            raise MigrationGenerationError(
                f"source reference {source_link.name!r} is removed; removed reference "
                "disposition is not synthesized."
            )

    crate_name = f"{object_identity.replace('.', '-')}-migration"
    if not CRATE_NAME.fullmatch(crate_name):
        raise MigrationGenerationError("object identity does not produce a valid crate name.")
    return SkeletonPlan(
        source=source_pin,
        destination=destination_pin,
        source_object=source_object,
        destination_object=destination_object,
        safe_fields=tuple(safe_fields),
        mapped_fields=tuple(mapped_fields),
        removed_optional_fields=tuple(removed_optional),
        removed_required_fields=tuple(removed_required),
        safe_links=tuple(safe_links),
        source_link_targets=tuple(source_targets.values()),
        destination_link_targets=tuple(destination_targets.values()),
        source_crate_ident=crate_ident(source_crate),
        destination_crate_ident=crate_ident(destination_crate),
        source_dep_path=_rel_dependency_path(source_domain_crate, output_dir),
        destination_dep_path=_rel_dependency_path(destination_domain_crate, output_dir),
        crate_name=crate_name,
    )


def generate_rust_migration(
    *,
    source_ir: Path,
    destination_ir: Path,
    source_domain_crate: Path,
    destination_domain_crate: Path,
    object_identity: str,
    output_dir: Path,
) -> RustMigrationGeneration:
    """Write generator-owned Rust files and seed an untouched application module.

    ``source_ir`` and ``destination_ir`` are explicit pinned minimal-IR files;
    no version lookup or ``latest`` resolution is performed. Each domain crate
    must carry the generated header for the same canonical IR digest. Existing
    application-owned files are preserved byte-for-byte.
    """
    plan = _build_plan(
        source_ir=source_ir,
        destination_ir=destination_ir,
        source_domain_crate=source_domain_crate,
        destination_domain_crate=destination_domain_crate,
        object_identity=object_identity,
        output_dir=output_dir,
    )
    generator_files = {
        "Cargo.toml": render_cargo_toml(plan),
        "src/lib.rs": render_lib(plan),
    }
    application_template = render_application_template(plan)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "src").mkdir(parents=True, exist_ok=True)
    generated_records: list[GeneratedFile] = []
    for relative, text in generator_files.items():
        data = text.encode("utf-8")
        (output_dir / relative).write_bytes(data)
        generated_records.append(GeneratedFile(relative, sha256_bytes(data)))
    app_path = output_dir / "src" / "application.rs"
    if app_path.exists() and not app_path.is_file():
        raise MigrationGenerationError("application-owned mapping path is not a file.")
    created_app_files: list[str] = []
    preserved_app_files: list[str] = []
    if app_path.exists():
        preserved_app_files.append("src/application.rs")
    else:
        app_path.write_bytes(application_template.encode("utf-8"))
        created_app_files.append("src/application.rs")
    app_digest = sha256_bytes(app_path.read_bytes())
    return RustMigrationGeneration(
        output_dir=output_dir,
        source=plan.source,
        destination=plan.destination,
        generator_owned=tuple(generated_records),
        app_owned=(GeneratedFile("src/application.rs", app_digest),),
        created_app_files=tuple(created_app_files),
        preserved_app_files=tuple(preserved_app_files),
        outstanding_mappings=obligations(plan),
        removed_required_source_fields=tuple(field.name for field in plan.removed_required_fields),
    )
