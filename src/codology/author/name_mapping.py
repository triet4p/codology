"""Target-specific native naming projection from a validated IR document.

The projection is the single naming authority shared by Rust and TypeScript domain
generation: it resolves exact IR identity/version/owner facts and wire field names
into valid native identifiers, escapes target keywords and unsafe property names,
and rejects post-normalization collisions with diagnostics naming every source.
Wire names are read-only facts and are never rewritten.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Final, Literal, cast

from codology.model.ir import IR_FORMAT
from codology.model.structural_ir import IR_FORMAT_V2

Target = Literal["rust", "typescript"]
NameCategory = Literal["field", "type", "module"]
NameKind = Literal[
    "field",
    "link",
    "object_type",
    "value_type",
    "interface_type",
    "composition_type",
    "ref_type",
    "constant_prefix",
    "module",
]

_TARGET_LABEL: Final[Mapping[Target, str]] = {"rust": "Rust", "typescript": "TypeScript"}
_SUPPORTED_FORMATS: Final = frozenset({IR_FORMAT, IR_FORMAT_V2})
_WORD_SEPARATOR: Final = re.compile(r"[^A-Za-z0-9]+")
_CAMEL_BOUNDARY: Final = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_TYPE_NAME: Final = re.compile(r"^[A-Za-z][A-Za-z0-9]*$")
_RUST_FIELD_NAME: Final = re.compile(r"^[a-z_][a-z0-9_]*$")
_TS_FIELD_NAME: Final = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_RUST_NON_RAW_KEYWORDS: Final = frozenset({"crate", "self", "super"})
_RUST_KEYWORDS: Final = frozenset(
    {
        "abstract",
        "as",
        "async",
        "await",
        "become",
        "box",
        "break",
        "class",
        "const",
        "continue",
        "crate",
        "do",
        "dyn",
        "else",
        "enum",
        "extern",
        "false",
        "final",
        "fn",
        "for",
        "gen",
        "if",
        "impl",
        "in",
        "let",
        "loop",
        "macro",
        "macro_rules",
        "match",
        "mod",
        "move",
        "mut",
        "override",
        "priv",
        "pub",
        "ref",
        "return",
        "self",
        "static",
        "struct",
        "super",
        "trait",
        "true",
        "try",
        "type",
        "typeof",
        "union",
        "unsafe",
        "unsized",
        "use",
        "virtual",
        "where",
        "while",
        "yield",
    }
)
_UNSAFE_PROPERTY_NAMES: Final = frozenset({"__proto__", "constructor", "prototype"})
_MAX_INLINE_VALUE_DEPTH: Final = 128
_PRELUDE_TYPE_NAMES: Final = frozenset({"Option", "Self", "String"})
_DEFINITION_KINDS: Final[Mapping[str, NameKind]] = {
    "objectTypes": "object_type",
    "values": "value_type",
    "interfaces": "interface_type",
    "compositions": "composition_type",
}
_VALUE_TOKEN: Final = "<redacted>"


class NameMappingError(ValueError):
    """An IR document cannot be projected into valid native names for a target."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "name_mapping_error",
        path: str | None = None,
        value_free: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.path = path
        self.value_free = value_free


@dataclass(frozen=True, slots=True, order=True)
class NameSource:
    """One IR fact claiming a native name, sorted without declaration-order bias."""

    owner: str
    identity: str
    version: str
    module: str
    wire_name: str
    kind: NameKind
    path: str
    scope: str = ""


@dataclass(frozen=True, slots=True)
class NameConflict:
    """Two or more distinct IR sources normalize to one native identifier."""

    target: Target
    category: NameCategory
    native_name: str
    sources: tuple[NameSource, ...]

    @property
    def message(self) -> str:
        label = _TARGET_LABEL[self.target]
        first, second = self.sources[0], self.sources[1]
        extra = f" (+{len(self.sources) - 2} more)" if len(self.sources) > 2 else ""
        if self.category == "type":
            if any(source.kind == "constant_prefix" for source in self.sources):
                return (
                    f"{label} constant prefix {self.native_name!r} is shared by "
                    f"{first.owner!r} and {second.owner!r}{extra}."
                )
            if any(source.kind == "ref_type" for source in self.sources):
                return (
                    f"{label} type name {self.native_name!r} is emitted for both "
                    f"{first.owner!r} and {second.owner!r}{extra}."
                )
            return (
                f"{label} type name {self.native_name!r} is shared by "
                f"{first.owner!r} and {second.owner!r}{extra}."
            )
        details = ", ".join(
            f"{source.kind} {source.wire_name!r} from {source.owner} "
            f"(module {source.module}, {source.path}"
            + (f", scope {_format_scope(source.scope)!r}" if source.scope else "")
            + ")"
            for source in self.sources
        )
        noun = "field name" if self.category == "field" else "module name"
        return f"{label} {noun} {self.native_name!r} is claimed by {details}."


class NameConflictError(NameMappingError):
    """A post-normalization collision with every conflicting IR source attached."""

    def __init__(self, conflict: NameConflict, *, value_free: bool = False) -> None:
        self.conflict = conflict
        super().__init__(conflict.message, value_free=value_free)


def _redacted_conflict(conflict: NameConflict) -> NameConflict:
    """Tokenize conflict values while retaining kind, source count, and scope presence."""
    sources = tuple(
        replace(
            source,
            owner=_VALUE_TOKEN,
            identity=_VALUE_TOKEN,
            version=_VALUE_TOKEN,
            module=_VALUE_TOKEN,
            wire_name=_VALUE_TOKEN,
            path=_VALUE_TOKEN,
            scope=_VALUE_TOKEN if source.scope else "",
        )
        for source in conflict.sources
    )
    return NameConflict(conflict.target, conflict.category, _VALUE_TOKEN, sources)


def sanitized_name_mapping_error(error: NameMappingError) -> NameMappingError:
    """Rebuild a naming failure without caller values, preserving its type and code."""
    if error.value_free:
        return error
    if isinstance(error, NameConflictError):
        return NameConflictError(_redacted_conflict(error.conflict), value_free=True)
    return NameMappingError(
        "checked IR cannot be projected into valid native names.",
        code=error.code,
        path=None,
        value_free=True,
    )


def checked_name_mapping(target: Target, ir_doc: object) -> NameMapping:
    """Build a name mapping at a direct entry, where authority errors are value-free."""
    return build_name_mapping(target, ir_doc)


@dataclass(frozen=True, slots=True, order=True)
class NameEntry:
    """A published native name bound back to its exact IR identity and wire name."""

    category: NameCategory
    native_name: str
    owner: str
    identity: str
    version: str
    module: str
    wire_name: str
    kind: NameKind
    path: str
    scope: str = ""


@dataclass(frozen=True, slots=True)
class NameMapping:
    """Deterministic native-name index for one target and one IR document."""

    target: Target
    entries: tuple[NameEntry, ...]
    _by_native: Mapping[tuple[NameCategory, str], tuple[NameEntry, ...]] = field(
        init=False, repr=False, compare=False
    )
    _by_wire: Mapping[tuple[NameCategory, str, str, str, NameKind], str] = field(
        init=False, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        by_native: dict[tuple[NameCategory, str], list[NameEntry]] = defaultdict(list)
        by_wire: dict[tuple[NameCategory, str, str, str, NameKind], str] = {}
        for entry in self.entries:
            by_native[(entry.category, entry.native_name)].append(entry)
            key = (entry.category, entry.owner, entry.scope, entry.wire_name, entry.kind)
            if key in by_wire and by_wire[key] != entry.native_name:
                raise NameMappingError("ambiguous native name for IR source.", value_free=True)
            by_wire[key] = entry.native_name
        object.__setattr__(
            self,
            "_by_native",
            {key: tuple(sorted(value)) for key, value in by_native.items()},
        )
        object.__setattr__(self, "_by_wire", dict(by_wire))

    def resolve(
        self,
        native_name: str,
        *,
        category: NameCategory,
        owner: str | None = None,
        scope: str | None = None,
    ) -> tuple[NameEntry, ...]:
        """Look up native -> (identity, wire name); unscoped lookup reports every source."""
        matches = self._by_native.get((category, native_name), ())
        if owner is not None:
            matches = tuple(entry for entry in matches if entry.owner == owner)
        if scope is not None:
            matches = tuple(entry for entry in matches if entry.scope == scope)
        return matches

    def entries_for(
        self,
        *,
        category: NameCategory | None = None,
        owner: str | None = None,
        scope: str | None = None,
    ) -> tuple[NameEntry, ...]:
        """Return all published entries in deterministic order, optionally scoped."""
        return tuple(
            entry
            for entry in self.entries
            if (category is None or entry.category == category)
            and (owner is None or entry.owner == owner)
            and (scope is None or entry.scope == scope)
        )

    def native_for(
        self,
        owner: str,
        wire_name: str,
        *,
        category: NameCategory,
        kind: NameKind,
        scope: str = "",
    ) -> str:
        """Return the native identifier emitted for one exact IR source."""
        direct = self._by_wire.get((category, owner, scope, wire_name, kind))
        if direct is not None:
            return direct
        raise NameMappingError(
            f"no {self.target} {category} name for {_VALUE_TOKEN} from {_VALUE_TOKEN} "
            f"(scope {_VALUE_TOKEN if scope else ''}, {kind}).",
            value_free=True,
        )


def build_name_mapping(
    target: Target,
    ir_doc: object,
    *,
    referenced: Sequence[tuple[str, str]] | None = None,
) -> NameMapping:
    """Project ``ir_doc`` into target-native names with exact reverse lookup."""
    if target not in _TARGET_LABEL:
        raise NameMappingError("unsupported target.", value_free=True)
    document = _string_key_mapping(ir_doc, "IR document")
    ir_format = document.get("irFormat")
    if not isinstance(ir_format, str) or ir_format not in _SUPPORTED_FORMATS:
        raise NameMappingError(
            f"irFormat must be one of {sorted(_SUPPORTED_FORMATS)!r}.", value_free=True
        )

    claims: dict[tuple[NameCategory, str, str, str], list[tuple[str, NameSource]]] = defaultdict(
        list
    )
    identities: dict[str, set[str]] = defaultdict(set)
    named_types: dict[tuple[str, str], str] = {}
    object_type_keys: set[tuple[str, str]] = set()

    for collection, kind in _DEFINITION_KINDS.items():
        raw_definitions = document.get(collection, [])
        if not isinstance(raw_definitions, list):
            raise NameMappingError(f"{collection} must be a list.", value_free=True)
        for index, value in enumerate(cast(list[object], raw_definitions)):
            path = _source_path(f"{collection}[{index}]")
            definition = _string_key_mapping(value, path)
            identity = _required_text(definition, "identity", path)
            version = _required_text(definition, "version", path)
            owner_key = f"{identity}@{version}"
            module = _module_of(definition, owner_key)
            identities[identity].add(version)
            named_types[(identity, version)] = _native_type_name(target, identity, path)
            if kind == "object_type":
                object_type_keys.add((identity, version))
            source = NameSource(owner_key, identity, version, module, identity, kind, path)
            claims[("type", "", "type_name", named_types[(identity, version)])].append(
                (named_types[(identity, version)], source)
            )
            prefix = _constant_prefix(named_types[(identity, version)])
            prefix_source = NameSource(
                source.owner,
                source.identity,
                source.version,
                source.module,
                source.wire_name,
                "constant_prefix",
                source.path,
            )
            claims[("type", "", "constant_prefix", prefix)].append((prefix, prefix_source))
            _claim_members(claims, target, definition, owner_key, module, path)

    for versions in sorted(identities.values()):
        if len(versions) > 1:
            rendered = ", ".join(_VALUE_TOKEN for _ in sorted(versions))
            raise NameMappingError(
                f"an identity has multiple versions: {rendered}.", value_free=True
            )

    raw_modules = document.get("modules", [])
    if not isinstance(raw_modules, list):
        raise NameMappingError("modules must be a list.", value_free=True)
    for index, value in enumerate(cast(list[object], raw_modules)):
        path = _source_path(f"modules[{index}]")
        module_def = _string_key_mapping(value, path)
        identity = _required_text(module_def, "identity", path)
        version = _required_text(module_def, "version", path)
        owner_key = f"{identity}@{version}"
        module_name = _native_module_name(target, identity, path)
        source = NameSource(owner_key, identity, version, owner_key, identity, "module", path)
        claims[("module", "", "module_name", module_name)].append((module_name, source))

    if referenced is None:
        referenced_keys = tuple(sorted(object_type_keys))
    else:
        referenced_keys = tuple(sorted(set(referenced)))
    for identity, version in referenced_keys:
        if (identity, version) not in named_types:
            continue
        type_name = named_types[(identity, version)]
        ref_name = f"{type_name}Ref"
        owner_key = f"{identity}@{version}"
        module = _module_of(_definition_by_key(document, identity, version), owner_key)
        source = NameSource(owner_key, identity, version, module, identity, "ref_type", "")
        claims[("type", "", "type_name", ref_name)].append((ref_name, source))

    entries: list[NameEntry] = []
    for (category, _scope, namespace, native_name), claimed in sorted(claims.items()):
        sources: tuple[NameSource, ...] = tuple(sorted({item[1] for item in claimed}))
        if len(sources) > 1:
            raise NameConflictError(
                _redacted_conflict(NameConflict(target, category, native_name, sources)),
                value_free=True,
            )
        if (
            category == "type"
            and namespace == "type_name"
            and target == "rust"
            and native_name in _PRELUDE_TYPE_NAMES
        ):
            raise NameMappingError(
                f"Rust type name {_VALUE_TOKEN} from {_VALUE_TOKEN} "
                "shadows a prelude or reserved type.",
                value_free=True,
            )
        for source in sources:
            entry_kind: NameKind = (
                "constant_prefix" if namespace == "constant_prefix" else source.kind
            )
            entries.append(
                NameEntry(
                    category=category,
                    native_name=native_name,
                    owner=source.owner,
                    identity=source.identity,
                    version=source.version,
                    module=source.module,
                    wire_name=source.wire_name,
                    kind=entry_kind,
                    path=source.path,
                    scope=source.scope,
                )
            )
    return NameMapping(target=target, entries=tuple(sorted(entries)))


def _claim_members(
    claims: dict[tuple[NameCategory, str, str, str], list[tuple[str, NameSource]]],
    target: Target,
    definition: Mapping[str, object],
    owner_key: str,
    module: str,
    path: str,
) -> None:
    identity = _required_text(definition, "identity", path)
    version = _required_text(definition, "version", path)
    raw_links = definition.get("links", [])
    if not isinstance(raw_links, list):
        raise NameMappingError(f"{path}.links must be a list.", value_free=True)
    for index, value in enumerate(cast(list[object], raw_links)):
        member_path = _source_path(f"{path}.links[{index}]")
        member = _string_key_mapping(value, member_path)
        wire_name = _required_text(member, "name", member_path)
        native_name = _native_member_name(target, wire_name, member_path)
        source = NameSource(owner_key, identity, version, module, wire_name, "link", member_path)
        claims[("field", "", owner_key, native_name)].append((native_name, source))
    raw_fields = definition.get("fields", [])
    if not isinstance(raw_fields, list):
        raise NameMappingError(f"{path}.fields must be a list.", value_free=True)
    _claim_fields(
        claims,
        target,
        cast(list[object], raw_fields),
        f"{path}.fields",
        owner_key,
        identity,
        version,
        module,
        scope="",
        depth=0,
    )


def _claim_fields(
    claims: dict[tuple[NameCategory, str, str, str], list[tuple[str, NameSource]]],
    target: Target,
    raw_fields: list[object],
    path: str,
    owner_key: str,
    identity: str,
    version: str,
    module: str,
    *,
    scope: str,
    depth: int,
) -> None:
    if depth > _MAX_INLINE_VALUE_DEPTH:
        raise NameMappingError(
            f"{path} exceeds inlineValue nesting limit {_MAX_INLINE_VALUE_DEPTH}.",
            value_free=True,
        )
    for index, value in enumerate(raw_fields):
        member_path = _source_path(f"{path}[{index}]")
        member = _string_key_mapping(value, member_path)
        wire_name = _required_text(member, "name", member_path)
        native_name = _native_member_name(target, wire_name, member_path)
        source = NameSource(
            owner_key, identity, version, module, wire_name, "field", member_path, scope
        )
        claims[("field", scope, owner_key, native_name)].append((native_name, source))
        member_type = member.get("type")
        if not isinstance(member_type, Mapping):
            continue
        typed = cast(Mapping[str, object], member_type)
        if typed.get("kind") != "inlineValue":
            continue
        nested_fields = typed.get("fields", [])
        if not isinstance(nested_fields, list):
            raise NameMappingError(f"{member_path}.type.fields must be a list.", value_free=True)
        child_scope = f"{scope}{len(wire_name)}:{wire_name}"
        _claim_fields(
            claims,
            target,
            cast(list[object], nested_fields),
            f"{member_path}.type.fields",
            owner_key,
            identity,
            version,
            module,
            scope=child_scope,
            depth=depth + 1,
        )


def _native_member_name(target: Target, wire_name: str, path: str) -> str:
    base = _WORD_SEPARATOR.sub("_", wire_name).strip("_")
    if not base or base[0].isdigit():
        expected = "valid Rust field name" if target == "rust" else "valid TypeScript identifier"
        raise NameMappingError(
            f"{path}.name {_VALUE_TOKEN} is not a {expected}.",
            code="invalid_member_name",
            value_free=True,
        )
    if target == "rust":
        snake = _CAMEL_BOUNDARY.sub("_", base).lower()
        if not _RUST_FIELD_NAME.fullmatch(snake):
            raise NameMappingError(
                f"{path}.name {_VALUE_TOKEN} is not a valid Rust field name.",
                code="invalid_member_name",
                value_free=True,
            )
        if snake in _RUST_KEYWORDS:
            return f"{snake}_" if snake in _RUST_NON_RAW_KEYWORDS else f"r#{snake}"
        return snake
    if not _TS_FIELD_NAME.fullmatch(base):
        raise NameMappingError(
            f"{path}.name {_VALUE_TOKEN} is not a valid TypeScript identifier.",
            code="invalid_member_name",
            value_free=True,
        )
    if base in _UNSAFE_PROPERTY_NAMES:
        return f"{base}_"
    return base


def _native_module_name(target: Target, identity: str, path: str) -> str:
    final_segment = identity.rsplit(".", 1)[-1]
    separator = "_" if target == "rust" else "-"
    base = separator.join(
        part.lower() for part in re.split(r"[^A-Za-z0-9]+", final_segment) if part
    )
    if not base or base[0].isdigit():
        expected = "valid Rust module name" if target == "rust" else "valid TypeScript module name"
        raise NameMappingError(
            f"{path}.identity {_VALUE_TOKEN} is not a {expected}.", value_free=True
        )
    if target == "rust" and base in _RUST_KEYWORDS:
        return f"{base}_" if base in _RUST_NON_RAW_KEYWORDS else f"r#{base}"
    return base


def _native_type_name(target: Target, identity: str, path: str) -> str:
    final_segment = identity.rsplit(".", 1)[-1]
    parts = re.split(r"[^A-Za-z0-9]+", final_segment)
    native_name = "".join(part[0].upper() + part[1:] for part in parts if part)
    if not _TYPE_NAME.fullmatch(native_name):
        raise NameMappingError(
            f"{path}.identity {_VALUE_TOKEN} does not produce a valid "
            f"{_TARGET_LABEL[target]} type name.",
            value_free=True,
        )
    return native_name


def _format_scope(scope: str) -> str:
    """Decode a length-prefixed scope key into wire-name segments for diagnostics."""
    segments: list[str] = []
    index = 0
    while index < len(scope):
        colon = scope.find(":", index)
        if colon < 0:
            return scope
        try:
            length = int(scope[index:colon])
        except ValueError:
            return scope
        end = colon + 1 + length
        if end > len(scope):
            return scope
        segments.append(scope[colon + 1 : end])
        index = end
    return "/".join(segments)


def _source_path(path: str) -> str:
    """Drop declaration indices so diagnostics stay stable under declaration shuffles."""
    return re.sub(r"\[\d+\]", "[]", path)


def _constant_prefix(type_name: str) -> str:
    separated = re.sub(r"(?<=[A-Z0-9])(?=[A-Z][a-z])|(?<=[a-z0-9])(?=[A-Z])", "_", type_name)
    return separated.upper()


def _required_text(mapping: Mapping[str, object], key: str, path: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value:
        raise NameMappingError(f"{path}.{key} must be a non-empty string.", value_free=True)
    return value


def _string_key_mapping(value: object, path: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise NameMappingError(f"{path} must be a string-keyed object.", value_free=True)
    mapping = cast(Mapping[object, object], value)
    if any(not isinstance(key, str) for key in mapping):
        raise NameMappingError(f"{path} must be a string-keyed object.", value_free=True)
    return cast(Mapping[str, object], mapping)


def _module_of(definition: Mapping[str, object], fallback: str) -> str:
    owner = definition.get("owner")
    if not isinstance(owner, Mapping):
        return fallback
    owner_mapping = cast(Mapping[object, object], owner)
    identity = owner_mapping.get("identity")
    version = owner_mapping.get("version")
    if isinstance(identity, str) and identity and isinstance(version, str) and version:
        return f"{identity}@{version}"
    return fallback


def _definition_by_key(
    ir_doc: Mapping[str, object], identity: str, version: str
) -> Mapping[str, object]:
    for collection in _DEFINITION_KINDS:
        raw_definitions = ir_doc.get(collection, [])
        if isinstance(raw_definitions, list):
            for item in cast(list[object], raw_definitions):
                definition = _string_key_mapping(item, collection)
                if definition.get("identity") == identity and definition.get("version") == version:
                    return definition
    return {}


__all__ = [
    "NameCategory",
    "NameConflict",
    "NameConflictError",
    "NameEntry",
    "NameKind",
    "NameMapping",
    "NameMappingError",
    "NameSource",
    "Target",
    "build_name_mapping",
    "checked_name_mapping",
    "sanitized_name_mapping_error",
]
