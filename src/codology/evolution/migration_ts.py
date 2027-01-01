"""Generate a pinned TypeScript migration skeleton between two explicit contract IRs.

The caller supplies the exact pinned source and destination IR files and the
matching generated domain packages. The generator never resolves ``latest`` or a
version label; it pins contracts by canonical IR digest and verifies that each
domain package was generated from the same IR digest. Generated files are
separate from the application-owned mapping module, which regeneration never
overwrites. Only proven-safe field copies and reference copies are generated;
all other decisions stay in the application-owned mapping interface, and an
incomplete skeleton explicitly reports outstanding mappings without claiming a
completed migration.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from codology.evolution.migration_ts_code import (
    disposition_method,
    disposition_type,
    mapping_method,
    obligations,
    presence_function,
    presence_type,
    render_application_template,
    render_index,
    render_package_json,
    render_tsconfig,
)
from codology.evolution.migration_ts_model import (
    PACKAGE_NAME,
    PACKAGE_VERSION,
    SCALAR_TYPES,
    TS_IDENTIFIER,
    UNSAFE_PROPERTY_NAMES,
    SkeletonPlan,
    TsContractPin,
    TsField,
    TsGeneratedFile,
    TsLink,
    TsMappingObligation,
    TsMigrationGeneration,
    TsMigrationGenerationError,
    TsObject,
    same_field,
    same_ref_schema,
    sha256_bytes,
    ts_type_name,
)
from codology.model.ir import IR_FORMAT, canonical_ir_bytes

__all__ = [
    "TsContractPin",
    "TsGeneratedFile",
    "TsMappingObligation",
    "TsMigrationGeneration",
    "TsMigrationGenerationError",
    "generate_ts_migration",
]


def _string_mapping(value: object, path: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise TsMigrationGenerationError(f"{path} must be a JSON object.")
    mapping = cast(Mapping[object, object], value)
    if any(not isinstance(key, str) for key in mapping):
        raise TsMigrationGenerationError(f"{path} contains a non-string key.")
    return cast(Mapping[str, object], value)


def _required_text(mapping: Mapping[str, object], key: str, path: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value:
        raise TsMigrationGenerationError(f"{path}.{key} must be a non-empty string.")
    return value


def _optional_bool(mapping: Mapping[str, object], key: str, default: bool, path: str) -> bool:
    value = mapping.get(key, default)
    if not isinstance(value, bool):
        raise TsMigrationGenerationError(f"{path}.{key} must be a boolean.")
    return value


def _field_name(value: Mapping[str, object], path: str) -> str:
    name = _required_text(value, "name", path)
    if not TS_IDENTIFIER.fullmatch(name) or name in UNSAFE_PROPERTY_NAMES:
        raise TsMigrationGenerationError(f"{path}.name is not a valid TypeScript field name.")
    return name


def _parse_field(value: object, path: str) -> TsField:
    field = _string_mapping(value, path)
    name = _field_name(field, path)
    logical_type = _required_text(field, "logicalType", path)
    if logical_type not in SCALAR_TYPES:
        raise TsMigrationGenerationError(f"{path}.logicalType {logical_type!r} is unsupported.")
    nullable = _optional_bool(field, "nullable", False, path)
    required = _optional_bool(field, "required", True, path)
    if not required and nullable:
        raise TsMigrationGenerationError(
            f"{path} is optional and nullable; the skeleton cannot preserve the distinct "
            "missing, null, and value states."
        )
    return TsField(name, logical_type, required, nullable)


def _parse_link(value: object, path: str) -> TsLink:
    link = _string_mapping(value, path)
    name = _field_name(link, path)
    target = _string_mapping(link.get("target"), f"{path}.target")
    if _required_text(target, "kind", f"{path}.target") != "ObjectType":
        raise TsMigrationGenerationError(f"{path}.target.kind must be 'ObjectType'.")
    nullable = _optional_bool(link, "nullable", False, path)
    required = _optional_bool(link, "required", True, path)
    if not required and nullable:
        raise TsMigrationGenerationError(
            f"{path} is optional and nullable; the skeleton cannot preserve the distinct "
            "missing, null, and value states."
        )
    return TsLink(
        name,
        _required_text(target, "identity", f"{path}.target"),
        _required_text(target, "version", f"{path}.target"),
        required,
        nullable,
    )


def _parse_object(value: object, path: str) -> TsObject:
    definition = _string_mapping(value, path)
    identity = _required_text(definition, "identity", path)
    version = _required_text(definition, "version", path)
    raw_fields = definition.get("fields", [])
    if raw_fields is None:
        raw_fields = []
    if not isinstance(raw_fields, list):
        raise TsMigrationGenerationError(f"{path}.fields must be a list or null.")
    fields = tuple(
        _parse_field(item, f"{path}.fields[{index}]")
        for index, item in enumerate(cast(list[object], raw_fields))
    )
    raw_links = definition.get("links", [])
    if raw_links is None:
        raw_links = []
    if not isinstance(raw_links, list):
        raise TsMigrationGenerationError(f"{path}.links must be a list or null.")
    links = tuple(
        _parse_link(item, f"{path}.links[{index}]")
        for index, item in enumerate(cast(list[object], raw_links))
    )
    names: set[str] = set()
    for item in (*fields, *links):
        if item.name in names:
            raise TsMigrationGenerationError(f"{path} contains duplicate field or link name.")
        names.add(item.name)
    return TsObject(identity, version, ts_type_name(identity, path), fields, links)


def _read_pinned_ir(path: Path, side: str) -> tuple[dict[str, object], str, str]:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise TsMigrationGenerationError(f"{side} pinned IR cannot be read: {exc}") from exc
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TsMigrationGenerationError(f"{side} pinned IR is not valid UTF-8 JSON.") from exc
    if not isinstance(parsed, dict):
        raise TsMigrationGenerationError(f"{side} pinned IR must be a JSON object.")
    document = cast(dict[str, object], parsed)
    try:
        canonical = canonical_ir_bytes(document)
    except (TypeError, ValueError) as exc:
        raise TsMigrationGenerationError(f"{side} pinned IR cannot be canonicalized.") from exc
    return document, sha256_bytes(raw), sha256_bytes(canonical)


def _parse_ir_objects(
    document: Mapping[str, object], object_identity: str, side: str
) -> tuple[TsObject, dict[tuple[str, str], TsObject]]:
    if document.get("irFormat") != IR_FORMAT:
        raise TsMigrationGenerationError(f"{side} pinned IR must use {IR_FORMAT!r}.")
    raw_objects = document.get("objectTypes")
    if not isinstance(raw_objects, list):
        raise TsMigrationGenerationError(f"{side} pinned IR objectTypes must be a list.")
    objects: dict[tuple[str, str], TsObject] = {}
    type_names: dict[str, str] = {}
    for index, raw in enumerate(cast(list[object], raw_objects)):
        parsed = _parse_object(raw, f"{side}.objectTypes[{index}]")
        key = (parsed.identity, parsed.version)
        if key in objects:
            raise TsMigrationGenerationError(
                f"{side} pinned IR contains duplicate definition "
                f"{parsed.identity}@{parsed.version}."
            )
        prior_identity = type_names.get(parsed.ts_name)
        if prior_identity is not None:
            raise TsMigrationGenerationError(
                f"{side} pinned IR maps multiple identities to the TypeScript type name "
                f"{parsed.ts_name}."
            )
        objects[key] = parsed
        type_names[parsed.ts_name] = parsed.identity
    candidates = [item for item in objects.values() if item.identity == object_identity]
    if len(candidates) != 1:
        raise TsMigrationGenerationError(
            f"{side} pinned IR must contain exactly one {object_identity} definition."
        )
    return candidates[0], objects


def _read_domain_package(
    package_dir: Path, side: str, expected_canonical_sha256: str, object_type: TsObject
) -> tuple[str, str]:
    manifest_path = package_dir / "package.json"
    try:
        manifest_raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TsMigrationGenerationError(
            f"{side} pinned domain package manifest cannot be read: {package_dir}"
        ) from exc
    if not isinstance(manifest_raw, dict):
        raise TsMigrationGenerationError(
            f"{side} pinned domain package manifest must be a JSON object."
        )
    manifest = cast(dict[str, object], manifest_raw)
    name = manifest.get("name")
    version = manifest.get("version")
    if not isinstance(name, str) or not PACKAGE_NAME.fullmatch(name):
        raise TsMigrationGenerationError(f"{side} pinned domain package manifest name is invalid.")
    if not isinstance(version, str) or not PACKAGE_VERSION.fullmatch(version):
        raise TsMigrationGenerationError(
            f"{side} pinned domain package manifest version is not an exact version."
        )
    entry_path = package_dir / "src" / "index.ts"
    try:
        entry_text = entry_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise TsMigrationGenerationError(
            f"{side} pinned domain package source cannot be read: {package_dir}"
        ) from exc
    expected_header = f"// Source IR: {IR_FORMAT} sha256:{expected_canonical_sha256}"
    if expected_header not in entry_text.splitlines():
        raise TsMigrationGenerationError(
            f"{side} domain package {name}@{version} is not generated from the pinned "
            f"{side} contract IR digest {expected_canonical_sha256}."
        )
    if f"export interface {object_type.ts_name} {{" not in entry_text:
        raise TsMigrationGenerationError(
            f"{side} domain package {name}@{version} does not define {object_type.ts_name}."
        )
    return name, version


def _check_generated_names(
    plan: SkeletonPlan,
) -> None:
    methods = [mapping_method(field) for field in plan.mapped_fields]
    methods.extend(disposition_method(field) for field in plan.removed_optional_fields)
    if len(set(methods)) != len(methods):
        raise TsMigrationGenerationError(
            "generated mapping method names collide; rename the conflicting fields."
        )
    auxiliary: list[str] = []
    for field in plan.removed_optional_fields:
        auxiliary.extend(
            (
                presence_type(field),
                disposition_type(field),
                presence_function(field),
            )
        )
    if len(set(auxiliary)) != len(auxiliary):
        raise TsMigrationGenerationError(
            "generated presence identifiers collide; rename the conflicting fields."
        )


def _build_plan(
    *,
    source_ir: Path,
    destination_ir: Path,
    source_domain_package: Path,
    destination_domain_package: Path,
    object_identity: str,
    output_dir: Path,
) -> SkeletonPlan:
    del output_dir
    source_document, source_file_sha, source_canonical_sha = _read_pinned_ir(source_ir, "source")
    destination_document, destination_file_sha, destination_canonical_sha = _read_pinned_ir(
        destination_ir, "destination"
    )
    source_object, source_objects = _parse_ir_objects(source_document, object_identity, "source")
    destination_object, destination_objects = _parse_ir_objects(
        destination_document, object_identity, "destination"
    )
    source_package, source_package_version = _read_domain_package(
        source_domain_package, "source", source_canonical_sha, source_object
    )
    destination_package, destination_package_version = _read_domain_package(
        destination_domain_package, "destination", destination_canonical_sha, destination_object
    )
    if source_package == destination_package:
        raise TsMigrationGenerationError(
            "source and destination pinned domain packages must have distinct package names."
        )
    source_pin = TsContractPin(
        source_object.identity,
        source_object.version,
        IR_FORMAT,
        source_canonical_sha,
        source_file_sha,
        source_package,
        source_package_version,
    )
    destination_pin = TsContractPin(
        destination_object.identity,
        destination_object.version,
        IR_FORMAT,
        destination_canonical_sha,
        destination_file_sha,
        destination_package,
        destination_package_version,
    )

    safe_fields: list[TsField] = []
    mapped_fields: list[TsField] = []
    for destination_field in destination_object.fields:
        source_field = source_object.field(destination_field.name)
        if source_field is not None and same_field(source_field, destination_field):
            safe_fields.append(destination_field)
        else:
            mapped_fields.append(destination_field)
    removed_optional: list[TsField] = []
    removed_required: list[TsField] = []
    for source_field in source_object.fields:
        if destination_object.field(source_field.name) is not None:
            continue
        if source_field.optional:
            removed_optional.append(source_field)
        else:
            removed_required.append(source_field)

    safe_links: list[tuple[TsLink, TsObject, TsObject]] = []
    source_targets: dict[tuple[str, str], TsObject] = {}
    destination_targets: dict[tuple[str, str], TsObject] = {}
    for destination_link in destination_object.links:
        source_link = source_object.link(destination_link.name)
        if source_link is None:
            raise TsMigrationGenerationError(
                f"destination reference {destination_link.name!r} has no pinned source "
                "reference; reference mapping is application-owned and not synthesized."
            )
        if (source_link.target_identity, source_link.target_version) != (
            destination_link.target_identity,
            destination_link.target_version,
        ):
            raise TsMigrationGenerationError(
                f"reference {destination_link.name!r} targets different pinned contracts; "
                "reference retargeting is not synthesized."
            )
        if source_link.required != destination_link.required or (
            source_link.nullable != destination_link.nullable
        ):
            raise TsMigrationGenerationError(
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
            raise TsMigrationGenerationError(
                f"reference {destination_link.name!r} target is absent from a pinned IR."
            )
        if not same_ref_schema(source_target, destination_target):
            raise TsMigrationGenerationError(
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
            raise TsMigrationGenerationError(
                f"source reference {source_link.name!r} is removed; removed reference "
                "disposition is not synthesized."
            )

    package_name = f"{object_identity.replace('.', '-')}-migration"
    if not PACKAGE_NAME.fullmatch(package_name):
        raise TsMigrationGenerationError("object identity does not produce a valid package name.")
    plan = SkeletonPlan(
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
        package_name=package_name,
    )
    _check_generated_names(plan)
    return plan


def generate_ts_migration(
    *,
    source_ir: Path,
    destination_ir: Path,
    source_domain_package: Path,
    destination_domain_package: Path,
    object_identity: str,
    output_dir: Path,
) -> TsMigrationGeneration:
    """Write generator-owned TypeScript files and seed an untouched application module.

    ``source_ir`` and ``destination_ir`` are explicit pinned minimal-IR files;
    no version lookup or ``latest`` resolution is performed. Each domain package
    must carry the generated header for the same canonical IR digest. Existing
    application-owned files are preserved byte-for-byte.
    """
    plan = _build_plan(
        source_ir=source_ir,
        destination_ir=destination_ir,
        source_domain_package=source_domain_package,
        destination_domain_package=destination_domain_package,
        object_identity=object_identity,
        output_dir=output_dir,
    )
    generator_files = {
        "package.json": render_package_json(plan),
        "tsconfig.json": render_tsconfig(plan),
        "src/index.ts": render_index(plan),
    }
    application_template = render_application_template(plan)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "src").mkdir(parents=True, exist_ok=True)
    generated_records: list[TsGeneratedFile] = []
    for relative, text in generator_files.items():
        data = text.encode("utf-8")
        (output_dir / relative).write_bytes(data)
        generated_records.append(TsGeneratedFile(relative, sha256_bytes(data)))
    app_path = output_dir / "src" / "application.ts"
    if app_path.exists() and not app_path.is_file():
        raise TsMigrationGenerationError("application-owned mapping path is not a file.")
    created_app_files: list[str] = []
    preserved_app_files: list[str] = []
    if app_path.exists():
        preserved_app_files.append("src/application.ts")
    else:
        app_path.write_bytes(application_template.encode("utf-8"))
        created_app_files.append("src/application.ts")
    app_digest = sha256_bytes(app_path.read_bytes())
    return TsMigrationGeneration(
        output_dir=output_dir,
        source=plan.source,
        destination=plan.destination,
        generator_owned=tuple(generated_records),
        app_owned=(TsGeneratedFile("src/application.ts", app_digest),),
        created_app_files=tuple(created_app_files),
        preserved_app_files=tuple(preserved_app_files),
        outstanding_mappings=obligations(plan),
        removed_required_source_fields=tuple(field.name for field in plan.removed_required_fields),
    )
