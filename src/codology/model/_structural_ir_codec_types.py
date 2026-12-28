# pyright: reportUnusedFunction=false
# pyright: reportPrivateUsage=false
"""Native values and typed descriptors for the portable structural payload codec.

Wire values use exact grammar from the numeric/unit/time and structural wire
profiles. The native Python mapping is deliberately exact and boring:

| Wire / logical type | Native Python value | Exactness boundary |
| --- | --- | --- |
| String | ``str`` | no coercion from numbers or booleans |
| Boolean | ``bool`` | exact type, ``0``/``1`` rejected |
| Int64 | ``int`` | explicit signed 64-bit range check |
| Decimal | ``decimal.Decimal`` | built from accepted text; coefficient/scale preserved |
| Money | ``Money`` dataclass | integer minor units, uppercase ASCII currency, 0..38 scale |
| Date | ``datetime.date`` | proleptic Gregorian calendar day, no timezone |
| Instant | aware UTC ``datetime.datetime`` | exact microsecond resolution, normalized to UTC |
| Duration | ``int`` | signed microsecond count; ``timedelta`` cannot cover the Int64 domain |
| Enum | ``str`` | exact member token; open enums retain unknown tokens verbatim |
| nested Value | ``dict[str, object]`` | declared fields only; ``MISSING`` for absent keys |
| Link ``one`` | ``WireRef`` | exact kind/identity/version plus typed key |
| Link ``many`` | ``tuple[WireRef, ...]`` | distinct refs in canonical byte order |
| ``sequence`` collection | ``tuple[object, ...]`` | order and duplicates preserved |
| ``set`` collection | ``tuple[object, ...]`` | distinct typed elements in canonical byte order |

Field state is carried by the record mapping itself: an absent key or ``MISSING``
means the property is absent, ``None`` means an explicit JSON null, and any other
value is a present value. ``UNDEFINED`` is a host-side encode sentinel rejected as
``undefined_not_json``; it is never a fourth wire state.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal, Never

from codology.model._structural_ir_types import (
    Cardinality,
    EnumFieldType,
    FieldType,
    InlineValueType,
    InterfaceDefinition,
    ObjectTypeDefinition,
    ScalarFieldType,
    StructuralDefinition,
    StructuralField,
    StructuralIrDocument,
    StructuralIrError,
    StructuralKey,
    StructuralLink,
    StructuralReference,
    ValueDefinition,
)


def _pointer(path: str, part: str | int) -> str:
    escaped = str(part).replace("~", "~0").replace("/", "~1")
    return f"{path}/{escaped}"


WIRE_FORMAT: Final = "codology.wire.structural/1"
_INT64_MIN: Final = -(2**63)
_INT64_MAX: Final = 2**63 - 1


@dataclass(frozen=True, slots=True)
class _PresenceSentinel:
    name: str

    def __repr__(self) -> str:
        return self.name


MISSING: Final = _PresenceSentinel("MISSING")
UNDEFINED: Final = _PresenceSentinel("UNDEFINED")


@dataclass(frozen=True, slots=True)
class Money:
    """Exact minor-unit count, currency code and decimal quantum scale."""

    minor_units: int
    currency: str
    minor_unit_scale: int


@dataclass(frozen=True, slots=True)
class WireRef:
    """Typed wire target key for a Link; never an in-process VersionedRef."""

    kind: str
    identity: str
    version: str
    key: object


@dataclass(frozen=True, slots=True)
class CodecEnumType:
    """Enum descriptor allowing an explicitly missing policy to fail closed."""

    open: bool | None
    members: tuple[str, ...] | None


@dataclass(frozen=True, slots=True)
class CodecValueType:
    """Nested inline or resolved named Value fields."""

    fields: tuple[CodecField, ...]


@dataclass(frozen=True, slots=True)
class CodecCollectionType:
    """Declared collection kind and exact element type."""

    kind: Literal["sequence", "set"] | None
    element: CodecFieldType | None


@dataclass(frozen=True, slots=True)
class ScalarKeyShape:
    """A Link target key expressed directly in one scalar wire grammar."""

    name: str


@dataclass(frozen=True, slots=True)
class CompositeKeyShape:
    """A Link target key with all and only these declared member wire types."""

    members: tuple[tuple[str, str], ...]


CodecKeyShape = ScalarKeyShape | CompositeKeyShape


@dataclass(frozen=True, slots=True)
class CodecLinkType:
    """Exact Link target, cardinality and required key shape."""

    target: StructuralReference
    cardinality: Cardinality | None
    key_shape: CodecKeyShape | None


type CodecFieldType = (
    ScalarFieldType | CodecEnumType | CodecValueType | CodecCollectionType | CodecLinkType
)


@dataclass(frozen=True, slots=True)
class CodecField:
    """One declared field with its own presence facts and exact type."""

    name: str
    type: CodecFieldType
    required: bool | None = None
    nullable: bool | None = None
    unit: str | None = None


@dataclass(frozen=True, slots=True)
class CodecDefinition:
    """Exact object/value/interface definition used by the payload codec."""

    identity: str
    version: str
    fields: tuple[CodecField, ...]


def codec_definition_from_structural(
    definition: StructuralDefinition,
    document: StructuralIrDocument | None = None,
    *,
    key_shapes: Mapping[StructuralKey, CodecKeyShape] | None = None,
) -> CodecDefinition:
    """Project a validated structural IR definition into an exact codec descriptor.

    Missing presence facts, unresolved Value targets, unexpressed key shapes and
    scalar grammars outside the portable profiles are rejected so the codec never
    guesses from a Python class or a JSON shape.
    """
    if not isinstance(definition, (ObjectTypeDefinition, ValueDefinition, InterfaceDefinition)):
        _unsupported("definition has no instance fields", "", definition.kind)
    if document is not None:
        exact = document.lookup(definition.identity, definition.version)
        if exact is not definition:
            _unsupported("definition is not part of the exact resolved document", "")
    shapes: Mapping[StructuralKey, CodecKeyShape] = {} if key_shapes is None else key_shapes
    links = definition.links if isinstance(definition, ObjectTypeDefinition) else ()
    fields = _codec_fields(
        definition.fields,
        links,
        "/fields",
        document,
        shapes,
        frozenset({StructuralKey(definition.identity, definition.version)}),
        0,
    )
    return CodecDefinition(definition.identity, definition.version, fields)


def _codec_fields(
    fields: Sequence[StructuralField],
    links: Sequence[StructuralLink],
    base_path: str,
    document: StructuralIrDocument | None,
    key_shapes: Mapping[StructuralKey, CodecKeyShape],
    active: frozenset[StructuralKey],
    depth: int,
) -> tuple[CodecField, ...]:
    if depth > 64:
        _unsupported("nested Value depth exceeds the supported bound", base_path)
    result: list[CodecField] = []
    for item in fields:
        path = item._path or _pointer(base_path, item.name)
        result.append(
            CodecField(
                item.name,
                _codec_field_type(item.type, path, document, key_shapes, active, depth),
                item.required,
                item.nullable,
                item.unit,
            )
        )
    for link in links:
        path = link._path or _pointer(base_path, link.name)
        shape = key_shapes.get(link.target.key)
        result.append(
            CodecField(
                link.name,
                CodecLinkType(link.target, link.cardinality, shape),
                link.required,
                False,
            )
        )
    return tuple(result)


def _codec_field_type(
    field_type: FieldType,
    path: str,
    document: StructuralIrDocument | None,
    key_shapes: Mapping[StructuralKey, CodecKeyShape],
    active: frozenset[StructuralKey],
    depth: int,
) -> CodecFieldType:
    if isinstance(field_type, ScalarFieldType):
        if field_type.name not in (
            "str",
            "bool",
            "int64",
            "decimal",
            "money",
            "date",
            "instant",
            "duration",
        ):
            _unsupported("scalar has no exact portable wire grammar", path, field_type.name)
        return field_type
    if isinstance(field_type, EnumFieldType):
        return CodecEnumType(field_type.open, field_type.members)
    if isinstance(field_type, InlineValueType):
        return CodecValueType(
            _codec_fields(field_type.fields, (), path, document, key_shapes, active, depth + 1)
        )
    else:
        target_key = field_type.target
        if document is None or target_key in active:
            _unsupported("named Value target cannot be resolved without a cycle", path)
        resolved = document.value(target_key.identity, target_key.version)
        if resolved is None:
            _unsupported("exact named Value target is absent from the document", path)
        nested = _codec_fields(
            resolved.fields,
            (),
            path,
            document,
            key_shapes,
            active | {target_key},
            depth + 1,
        )
        return CodecValueType(nested)
    _unsupported("field type has no exact codec descriptor", path)


def _unsupported(message: str, path: str, actual: object = "unsupported") -> Never:
    from codology.model._structural_ir_codec_json import _safe_actual

    raise StructuralIrError(
        "unsupported_descriptor",
        message,
        path=path,
        expected="exact portable structural descriptor",
        actual=_safe_actual(actual),
    )


__all__ = [
    "MISSING",
    "UNDEFINED",
    "WIRE_FORMAT",
    "CompositeKeyShape",
    "CodecCollectionType",
    "CodecDefinition",
    "CodecEnumType",
    "CodecField",
    "CodecFieldType",
    "CodecKeyShape",
    "CodecLinkType",
    "CodecValueType",
    "Money",
    "ScalarKeyShape",
    "WireRef",
    "codec_definition_from_structural",
]
