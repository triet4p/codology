"""Shared data model for the pinned TypeScript migration skeleton generator."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

GENERATOR_VERSION: Final = "0.1.0"
MIGRATION_FORMAT: Final = "codology.migration.ts-skeleton/1"

SCALAR_TYPES: Final = {"str": "string", "int": "bigint", "bool": "boolean"}
TS_IDENTIFIER: Final = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*$")
UNSAFE_PROPERTY_NAMES: Final = frozenset({"__proto__", "constructor", "prototype"})
TYPE_NAME: Final = re.compile(r"^[A-Za-z][A-Za-z0-9]*$")
PACKAGE_NAME: Final = re.compile(r"^(?:@[a-z0-9][a-z0-9._-]*/)?[a-z0-9][a-z0-9._-]*$")
PACKAGE_VERSION: Final = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+(?:[-+][0-9A-Za-z.-]+)?$")


class TsMigrationGenerationError(ValueError):
    """Pinned contracts cannot be projected into a safe TypeScript migration skeleton."""


@dataclass(frozen=True, slots=True)
class TsContractPin:
    """Exact source or destination contract pinned by identity and IR digest."""

    identity: str
    version: str
    ir_format: str
    canonical_sha256: str
    file_sha256: str
    domain_package: str
    domain_package_version: str

    @property
    def pin(self) -> str:
        """Return the digest-bound contract pin recorded in generated code."""
        return f"{self.ir_format} sha256:{self.canonical_sha256}"

    def to_dict(self) -> dict[str, object]:
        return {
            "identity": self.identity,
            "version": self.version,
            "irFormat": self.ir_format,
            "contractPin": self.pin,
            "canonicalIrSha256": self.canonical_sha256,
            "pinnedFileSha256": self.file_sha256,
            "domainPackage": self.domain_package,
            "domainPackageVersion": self.domain_package_version,
        }


@dataclass(frozen=True, slots=True)
class TsMappingObligation:
    """One application-owned mapping decision that the skeleton cannot synthesize."""

    requirement: Literal["destination_field", "removed_field_disposition"]
    field: str
    field_identity: str
    typescript_method: str

    def to_dict(self) -> dict[str, object]:
        return {
            "requirement": self.requirement,
            "field": self.field,
            "fieldIdentity": self.field_identity,
            "typescriptMethod": self.typescript_method,
        }


@dataclass(frozen=True, slots=True)
class TsGeneratedFile:
    """One file written or preserved by the generator with its byte digest."""

    path: str
    sha256: str

    def to_dict(self) -> dict[str, object]:
        return {"path": self.path, "sha256": self.sha256}


@dataclass(frozen=True, slots=True)
class TsMigrationGeneration:
    """Scaffolding result; never a claim that the migration is implemented."""

    output_dir: Path
    source: TsContractPin
    destination: TsContractPin
    generator_owned: tuple[TsGeneratedFile, ...]
    app_owned: tuple[TsGeneratedFile, ...]
    created_app_files: tuple[str, ...]
    preserved_app_files: tuple[str, ...]
    outstanding_mappings: tuple[TsMappingObligation, ...]
    removed_required_source_fields: tuple[str, ...]

    @property
    def migration_ready(self) -> bool:
        """The skeleton is always scaffolding; application mapping is never inferred."""
        return False

    def to_dict(self) -> dict[str, object]:
        return {
            "format": MIGRATION_FORMAT,
            "status": "scaffolding_only",
            "migrationReady": False,
            "source": self.source.to_dict(),
            "destination": self.destination.to_dict(),
            "generatorOwned": [item.to_dict() for item in self.generator_owned],
            "appOwned": [item.to_dict() for item in self.app_owned],
            "createdAppFiles": list(self.created_app_files),
            "preservedAppFiles": list(self.preserved_app_files),
            "outstandingMappings": [item.to_dict() for item in self.outstanding_mappings],
            "removedSourceFields": list(self.removed_required_source_fields),
        }


@dataclass(frozen=True, slots=True)
class TsField:
    name: str
    logical_type: str
    required: bool
    nullable: bool

    @property
    def optional(self) -> bool:
        return not self.required or self.nullable

    @property
    def ts_type(self) -> str:
        base = SCALAR_TYPES[self.logical_type]
        return f"{base} | null" if self.nullable else base


@dataclass(frozen=True, slots=True)
class TsLink:
    name: str
    target_identity: str
    target_version: str
    required: bool
    nullable: bool

    @property
    def optional(self) -> bool:
        return not self.required or self.nullable


@dataclass(frozen=True, slots=True)
class TsObject:
    identity: str
    version: str
    ts_name: str
    fields: tuple[TsField, ...]
    links: tuple[TsLink, ...]

    def field(self, name: str) -> TsField | None:
        return next((item for item in self.fields if item.name == name), None)

    def link(self, name: str) -> TsLink | None:
        return next((item for item in self.links if item.name == name), None)


@dataclass(frozen=True, slots=True)
class SkeletonPlan:
    source: TsContractPin
    destination: TsContractPin
    source_object: TsObject
    destination_object: TsObject
    safe_fields: tuple[TsField, ...]
    mapped_fields: tuple[TsField, ...]
    removed_optional_fields: tuple[TsField, ...]
    removed_required_fields: tuple[TsField, ...]
    safe_links: tuple[tuple[TsLink, TsObject, TsObject], ...]
    source_link_targets: tuple[TsObject, ...]
    destination_link_targets: tuple[TsObject, ...]
    package_name: str


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def ts_string(value: str) -> str:
    escaped: list[str] = ['"']
    for character in value:
        codepoint = ord(character)
        if character == "\\":
            escaped.append("\\\\")
        elif character == '"':
            escaped.append('\\"')
        elif character == "\n":
            escaped.append("\\n")
        elif character == "\r":
            escaped.append("\\r")
        elif character == "\t":
            escaped.append("\\t")
        elif codepoint < 0x20 or codepoint == 0x7F or codepoint in (0x2028, 0x2029):
            escaped.append(f"\\u{codepoint:04x}")
        else:
            escaped.append(character)
    escaped.append('"')
    return "".join(escaped)


def ts_type_name(identity: str, path: str) -> str:
    final_segment = identity.rsplit(".", 1)[-1]
    parts = re.split(r"[^A-Za-z0-9]+", final_segment)
    ts_name = "".join(part[0].upper() + part[1:] for part in parts if part)
    if not TYPE_NAME.fullmatch(ts_name):
        raise TsMigrationGenerationError(
            f"{path}.identity does not produce a valid TypeScript type name."
        )
    return ts_name


def constant_prefix(ts_name: str) -> str:
    separated = re.sub(r"(?<=[A-Z0-9])(?=[A-Z][a-z])|(?<=[a-z0-9])(?=[A-Z])", "_", ts_name)
    return separated.upper()


def camel_case(name: str) -> str:
    parts = re.split(r"[^A-Za-z0-9]+", name)
    return "".join(part[:1].upper() + part[1:] for part in parts if part)


def lower_camel_case(name: str) -> str:
    pascal = camel_case(name)
    return pascal[:1].lower() + pascal[1:]


def same_field(left: TsField, right: TsField) -> bool:
    return (
        left.logical_type == right.logical_type
        and left.required == right.required
        and left.nullable == right.nullable
    )


def same_ref_schema(left: TsObject, right: TsObject) -> bool:
    if len(left.fields) != len(right.fields):
        return False
    return all(
        first.name == second.name and same_field(first, second)
        for first, second in zip(left.fields, right.fields, strict=True)
    )
