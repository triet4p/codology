"""Immutable value types and low-level validation helpers for structural IR v2."""

# Private validation helpers are intentionally shared with sibling reader modules.
# pyright: reportUnusedFunction=false
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final, Literal, NoReturn, cast

IR_FORMAT_V2: Final = "codology.ir.minimal/2"
DESCRIPTOR_FORMAT_V1: Final = "codology.ir.descriptor/1"
DESCRIPTOR_FORMAT_V2: Final = "codology.ir.descriptor/2"
type StructuralKind = Literal["ObjectType", "Value", "Interface", "Composition"]
type ScalarName = Literal["bool", "bytes", "float", "int", "str"]
type DescriptorScalarName = Literal["int64", "decimal", "money", "date", "instant", "duration"]
type StructuralScalarName = ScalarName | DescriptorScalarName
type Cardinality = Literal["one", "many"]
type Visibility = Literal["exported", "internal"]
type DescriptorFormat = Literal["codology.ir.descriptor/1", "codology.ir.descriptor/2"]
_UNSET: Final = object()


@dataclass(frozen=True, slots=True, order=True)
class StructuralKey:
    """An exact identity/version pair used for definitions and modules."""

    identity: str
    version: str


class StructuralIrError(ValueError):
    """An untrusted structural IR document is malformed or has an invalid graph."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        path: str,
        identity: str | None = None,
        version: str | None = None,
        kind: str | None = None,
        owner: StructuralKey | None = None,
        expected: object = _UNSET,
        actual: object = _UNSET,
    ) -> None:
        detail = f"{code} at JSON Pointer {path!r}: {message}"
        if identity is not None:
            label = identity if version is None else f"{identity}@{version}"
            detail += f" (identity {label!r}"
            if kind is not None:
                detail += f", kind {kind!r}"
            if owner is not None:
                detail += f", owner {owner.identity}@{owner.version}"
            detail += ")"
        if expected is not _UNSET or actual is not _UNSET:
            expected_text = "unspecified" if expected is _UNSET else repr(expected)
            actual_text = "unspecified" if actual is _UNSET else repr(actual)
            detail += f"; expected {expected_text}, got {actual_text}"
        super().__init__(detail)
        self.code = code
        self.path = path
        self.identity = identity
        self.version = version
        self.kind = kind
        self.owner = owner
        self.expected = None if expected is _UNSET else expected
        self.actual = None if actual is _UNSET else actual


@dataclass(frozen=True, slots=True, order=True)
class StructuralReference:
    """A typed, exact reference to one structural definition."""

    kind: StructuralKind
    identity: str
    version: str

    @property
    def key(self) -> StructuralKey:
        return StructuralKey(self.identity, self.version)


@dataclass(frozen=True, slots=True)
class StructuralModule:
    """A module revision and the exact exported definitions in this document."""

    identity: str
    version: str
    exports: tuple[StructuralReference, ...]

    @property
    def key(self) -> StructuralKey:
        return StructuralKey(self.identity, self.version)


@dataclass(frozen=True, slots=True)
class ScalarFieldType:
    """One supported logical scalar type and its required exact constraints."""

    name: StructuralScalarName
    precision: int | None = None
    scale: int | None = None
    currency: str | None = None
    minor_unit_scale: int | None = None
    kind: Literal["scalar"] = field(default="scalar", init=False)


@dataclass(frozen=True, slots=True)
class EnumFieldType:
    """An open or closed enum with its exact member tokens."""

    open: bool
    members: tuple[str, ...]
    kind: Literal["enum"] = field(default="enum", init=False)


@dataclass(frozen=True, slots=True)
class ValueReferenceType:
    """An exact reference to a named Value definition."""

    target: StructuralKey
    kind: Literal["valueRef"] = field(default="valueRef", init=False)


@dataclass(frozen=True, slots=True)
class InlineValueType:
    """A context-local anonymous Value with no identity of its own."""

    fields: tuple[StructuralField, ...]
    kind: Literal["inlineValue"] = field(default="inlineValue", init=False)


type FieldType = ScalarFieldType | EnumFieldType | ValueReferenceType | InlineValueType


@dataclass(frozen=True, slots=True)
class StructuralField:
    """A named field with its declared type and only supplied presence facts."""

    name: str
    type: FieldType
    required: bool | None = None
    nullable: bool | None = None
    unit: str | None = None
    _path: str = field(default="", repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class StructuralLink:
    """A named ObjectType edge with exact target and relationship metadata."""

    name: str
    target: StructuralReference
    cardinality: Cardinality
    required: bool
    navigable: bool
    visibility: Visibility
    _path: str = field(default="", repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class ObjectTypeDefinition:
    """An ObjectType definition, including fields, links, key, and implements edges."""

    identity: str
    version: str
    owner: StructuralKey
    fields: tuple[StructuralField, ...]
    links: tuple[StructuralLink, ...]
    implements: tuple[StructuralKey, ...]
    key_type: str | None = None
    kind: Literal["ObjectType"] = field(default="ObjectType", init=False)

    @property
    def key(self) -> StructuralKey:
        return StructuralKey(self.identity, self.version)


@dataclass(frozen=True, slots=True)
class ValueDefinition:
    """A named Value definition with its complete typed field structure."""

    identity: str
    version: str
    owner: StructuralKey
    fields: tuple[StructuralField, ...]
    kind: Literal["Value"] = field(default="Value", init=False)

    @property
    def key(self) -> StructuralKey:
        return StructuralKey(self.identity, self.version)


@dataclass(frozen=True, slots=True)
class InterfaceDefinition:
    """An Interface contract and its field metadata."""

    identity: str
    version: str
    owner: StructuralKey
    fields: tuple[StructuralField, ...]
    kind: Literal["Interface"] = field(default="Interface", init=False)

    @property
    def key(self) -> StructuralKey:
        return StructuralKey(self.identity, self.version)


@dataclass(frozen=True, slots=True)
class CompositionDefinition:
    """A pinned Interface contract and explicit ObjectType membership set."""

    identity: str
    version: str
    owner: StructuralKey
    contract: StructuralKey
    members: tuple[StructuralKey, ...]
    kind: Literal["Composition"] = field(default="Composition", init=False)

    @property
    def key(self) -> StructuralKey:
        return StructuralKey(self.identity, self.version)


type StructuralDefinition = (
    ObjectTypeDefinition | ValueDefinition | InterfaceDefinition | CompositionDefinition
)


@dataclass(frozen=True, slots=True)
class StructuralIrDocument:
    """A fully validated /2 document with deterministic, exact typed queries."""

    descriptor_format: DescriptorFormat
    modules: tuple[StructuralModule, ...]
    object_types: tuple[ObjectTypeDefinition, ...]
    values: tuple[ValueDefinition, ...]
    interfaces: tuple[InterfaceDefinition, ...]
    compositions: tuple[CompositionDefinition, ...]
    _definitions: Mapping[StructuralKey, StructuralDefinition] = field(repr=False, compare=False)
    _modules: Mapping[StructuralKey, StructuralModule] = field(repr=False, compare=False)

    def lookup(self, identity: str, version: str) -> StructuralDefinition | None:
        """Return only the exact requested definition revision, or ``None``."""
        return self._definitions.get(StructuralKey(identity, version))

    def object_type(self, identity: str, version: str) -> ObjectTypeDefinition | None:
        """Look up an exact ObjectType revision without a nearby-version fallback."""
        result = self.lookup(identity, version)
        return result if isinstance(result, ObjectTypeDefinition) else None

    def value(self, identity: str, version: str) -> ValueDefinition | None:
        """Look up an exact named Value revision."""
        result = self.lookup(identity, version)
        return result if isinstance(result, ValueDefinition) else None

    def interface(self, identity: str, version: str) -> InterfaceDefinition | None:
        """Look up an exact Interface revision."""
        result = self.lookup(identity, version)
        return result if isinstance(result, InterfaceDefinition) else None

    def composition(self, identity: str, version: str) -> CompositionDefinition | None:
        """Look up an exact Composition revision."""
        result = self.lookup(identity, version)
        return result if isinstance(result, CompositionDefinition) else None

    def module(self, identity: str, version: str) -> StructuralModule | None:
        """Look up an exact module revision."""
        return self._modules.get(StructuralKey(identity, version))


@dataclass(frozen=True, slots=True)
class _PendingEdge:
    target: StructuralKey
    expected_kind: StructuralKind
    source_owner: StructuralKey
    path: str
    source_identity: str
    source_version: str
    visibility: Visibility | None = None
    visibility_path: str | None = None


@dataclass(frozen=True, slots=True)
class _ParsedModule:
    module: StructuralModule
    path: str
    export_paths: Mapping[StructuralReference, str]


def _array(
    value: object, path: str, identity: str | None = None, version: str | None = None
) -> list[object]:
    if not isinstance(value, list):
        _fail(
            "invalid_document",
            "structural collection must be a JSON array.",
            path=path,
            identity=identity,
            version=version,
            expected="array",
            actual=type(value).__name__,
        )
    return cast(list[object], value)


def _object(
    value: object,
    *,
    path: str,
    required: frozenset[str],
    optional: frozenset[str] = frozenset(),
    identity: str | None = None,
    version: str | None = None,
) -> dict[str, object]:
    if not isinstance(value, dict):
        _fail(
            "invalid_document",
            "structural record must be a JSON object.",
            path=path,
            identity=identity,
            version=version,
            expected="object",
            actual=type(value).__name__,
        )
    item = cast(dict[str, object], value)
    allowed = required | optional
    unknown = sorted(set(item).difference(allowed))
    if unknown:
        key = unknown[0]
        _fail(
            "invalid_document",
            "unknown core properties are not allowed.",
            path=_pointer(path, key),
            identity=identity,
            version=version,
            expected=tuple(sorted(allowed)),
            actual="str",
        )
    missing = sorted(required.difference(item))
    if missing:
        key = missing[0]
        _fail(
            "invalid_document",
            "required structural property is missing.",
            path=_pointer(path, key),
            identity=identity,
            version=version,
            expected="present property",
            actual="missing",
        )
    return item


def _text(value: object, path: str, identity: str | None = None, version: str | None = None) -> str:
    if not isinstance(value, str) or not value.strip():
        _fail(
            "invalid_document",
            "structural string must be non-empty.",
            path=path,
            identity=identity,
            version=version,
            expected="non-empty string",
            actual=type(value).__name__,
        )
    return value


def _boolean(
    value: object, path: str, identity: str | None = None, version: str | None = None
) -> bool:
    if not isinstance(value, bool):
        _fail(
            "invalid_document",
            "structural presence metadata must be a boolean.",
            path=path,
            identity=identity,
            version=version,
            expected="boolean",
            actual=type(value).__name__,
        )
    return value


def _optional_bool(
    item: Mapping[str, object], key: str, path: str, identity: str, version: str
) -> bool | None:
    return _boolean(item[key], _pointer(path, key), identity, version) if key in item else None


def _pointer(path: str, part: str | int) -> str:
    escaped = str(part).replace("~", "~0").replace("/", "~1")
    return f"{path}/{escaped}"


def _fail(
    code: str,
    message: str,
    *,
    path: str,
    identity: str | None = None,
    version: str | None = None,
    kind: str | None = None,
    owner: StructuralKey | None = None,
    expected: object = _UNSET,
    actual: object = _UNSET,
) -> NoReturn:
    raise StructuralIrError(
        code,
        message,
        path=path,
        identity=identity,
        version=version,
        kind=kind,
        owner=owner,
        expected=expected,
        actual=actual,
    )
