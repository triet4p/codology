"""Shared data model for the pinned Rust migration skeleton generator."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

GENERATOR_VERSION: Final = "0.1.0"
MIGRATION_FORMAT: Final = "codology.migration.rust-skeleton/1"

SCALAR_TYPES: Final = {"str": "String", "int": "i64", "bool": "bool"}
RUST_KEYWORDS: Final = frozenset(
    {
        "as",
        "async",
        "await",
        "break",
        "const",
        "continue",
        "crate",
        "dyn",
        "else",
        "enum",
        "extern",
        "false",
        "fn",
        "for",
        "if",
        "impl",
        "in",
        "let",
        "loop",
        "match",
        "mod",
        "move",
        "mut",
        "pub",
        "ref",
        "return",
        "self",
        "Self",
        "static",
        "struct",
        "super",
        "trait",
        "true",
        "type",
        "unsafe",
        "use",
        "where",
        "while",
    }
)
TYPE_NAME: Final = re.compile(r"^[A-Za-z][A-Za-z0-9]*$")
FIELD_NAME: Final = re.compile(r"^[a-z_][a-z0-9_]*$")
CRATE_NAME: Final = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


class MigrationGenerationError(ValueError):
    """Pinned contracts cannot be projected into a safe Rust migration skeleton."""


@dataclass(frozen=True, slots=True)
class ContractPin:
    """Exact source or destination contract pinned by identity and IR digest."""

    identity: str
    version: str
    ir_format: str
    canonical_sha256: str
    file_sha256: str
    domain_crate: str
    domain_crate_version: str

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
            "domainCrate": self.domain_crate,
            "domainCrateVersion": self.domain_crate_version,
        }


@dataclass(frozen=True, slots=True)
class MappingObligation:
    """One application-owned mapping decision that the skeleton cannot synthesize."""

    requirement: Literal["destination_field", "removed_field_disposition"]
    field: str
    field_identity: str
    rust_method: str

    def to_dict(self) -> dict[str, object]:
        return {
            "requirement": self.requirement,
            "field": self.field,
            "fieldIdentity": self.field_identity,
            "rustMethod": self.rust_method,
        }


@dataclass(frozen=True, slots=True)
class GeneratedFile:
    """One file written or preserved by the generator with its byte digest."""

    path: str
    sha256: str

    def to_dict(self) -> dict[str, object]:
        return {"path": self.path, "sha256": self.sha256}


@dataclass(frozen=True, slots=True)
class RustMigrationGeneration:
    """Scaffolding result; never a claim that the migration is implemented."""

    output_dir: Path
    source: ContractPin
    destination: ContractPin
    generator_owned: tuple[GeneratedFile, ...]
    app_owned: tuple[GeneratedFile, ...]
    created_app_files: tuple[str, ...]
    preserved_app_files: tuple[str, ...]
    outstanding_mappings: tuple[MappingObligation, ...]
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
class RustField:
    name: str
    logical_type: str
    required: bool
    nullable: bool

    @property
    def optional(self) -> bool:
        return not self.required or self.nullable

    @property
    def rust_type(self) -> str:
        base = SCALAR_TYPES[self.logical_type]
        return f"Option<{base}>" if self.optional else base


@dataclass(frozen=True, slots=True)
class RustLink:
    name: str
    target_identity: str
    target_version: str
    required: bool
    nullable: bool

    @property
    def optional(self) -> bool:
        return not self.required or self.nullable


@dataclass(frozen=True, slots=True)
class RustObject:
    identity: str
    version: str
    rust_name: str
    fields: tuple[RustField, ...]
    links: tuple[RustLink, ...]

    def field(self, name: str) -> RustField | None:
        return next((item for item in self.fields if item.name == name), None)

    def link(self, name: str) -> RustLink | None:
        return next((item for item in self.links if item.name == name), None)


@dataclass(frozen=True, slots=True)
class SkeletonPlan:
    source: ContractPin
    destination: ContractPin
    source_object: RustObject
    destination_object: RustObject
    safe_fields: tuple[RustField, ...]
    mapped_fields: tuple[RustField, ...]
    removed_optional_fields: tuple[RustField, ...]
    removed_required_fields: tuple[RustField, ...]
    safe_links: tuple[tuple[RustLink, RustObject, RustObject], ...]
    source_link_targets: tuple[RustObject, ...]
    destination_link_targets: tuple[RustObject, ...]
    source_crate_ident: str
    destination_crate_ident: str
    source_dep_path: str
    destination_dep_path: str
    crate_name: str


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def rust_string(value: str) -> str:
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
        elif codepoint < 0x20 or codepoint == 0x7F:
            escaped.append(f"\\u{{{codepoint:x}}}")
        else:
            escaped.append(character)
    escaped.append('"')
    return "".join(escaped)


def rust_type_name(identity: str, path: str) -> str:
    final_segment = identity.rsplit(".", 1)[-1]
    parts = re.split(r"[^A-Za-z0-9]+", final_segment)
    rust_name = "".join(part[0].upper() + part[1:] for part in parts if part)
    if not TYPE_NAME.fullmatch(rust_name):
        raise MigrationGenerationError(f"{path}.identity does not produce a valid Rust type name.")
    return rust_name


def constant_prefix(rust_name: str) -> str:
    separated = re.sub(r"(?<=[A-Z0-9])(?=[A-Z][a-z])|(?<=[a-z0-9])(?=[A-Z])", "_", rust_name)
    return separated.upper()


def camel_case(name: str) -> str:
    return "".join(part[:1].upper() + part[1:] for part in name.split("_") if part)


def crate_ident(package_name: str) -> str:
    return package_name.replace("-", "_")


def same_field(left: RustField, right: RustField) -> bool:
    return (
        left.logical_type == right.logical_type
        and left.required == right.required
        and left.nullable == right.nullable
    )


def same_ref_schema(left: RustObject, right: RustObject) -> bool:
    if len(left.fields) != len(right.fields):
        return False
    return all(
        first.name == second.name and same_field(first, second)
        for first, second in zip(left.fields, right.fields, strict=True)
    )
