"""Internal static extraction used by the bounded semantic diff.

Only metadata already published by Load, Link and Snapshot is read. No handler
is called, no backend is opened and no authority or data is consulted.
"""

from __future__ import annotations

import hashlib
import inspect
import types
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Union, cast, get_args, get_origin

from codology.author_diff_types import DiffRefused
from codology.declarations import (
    HANDLER_NAME,
    Action,
    Declaration,
    FieldSpec,
    Function,
    ObjectRef,
    ObjectType,
    Value,
)
from codology.model.linking import LinkedDefinition
from codology.model.manifest import ARTIFACT_DIGEST_PREFIX
from codology.model.snapshot import ApprovalView, DefinitionKey, SnapshotEntry
from codology.model.validation import AuthorValidation
from codology.read.mapping import ResourceBinding

MAX_PATH_EXPANSIONS = 20_000
_UNION_TYPES = (Union, types.UnionType)
_UNIT_TOKENS = (
    "money",
    "amount",
    "price",
    "currency",
    "unit",
    "scale",
    "rate",
    "epoch",
)


@dataclass(frozen=True, slots=True)
class _FieldShape:
    name: str
    core: str
    optional: bool
    has_default: bool
    value_shape: str


@dataclass(frozen=True, slots=True)
class ContractField:
    """One exact field pin published by a structural interface."""

    name: str
    logical_type: str
    required: bool
    nullable: bool
    unit: str | None


@dataclass(frozen=True, slots=True)
class ContractEdge:
    """One exact published edge on a shared contract or its consumer."""

    identity: str
    version: str
    kind: str | None = None


@dataclass(frozen=True, slots=True)
class LinkShape:
    target: DefinitionKey | None
    cardinality: str
    optionality: str | None
    visibility: str


@dataclass(frozen=True, slots=True)
class BehaviorShape:
    permission: str | None
    commit_requirement: str | None
    approval: ApprovalView | None
    result: str
    result_optional: bool
    reads: tuple[str, ...]
    writes: tuple[str, ...]
    calls: tuple[str, ...]
    effects: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class DefinitionState:
    key: DefinitionKey
    owner: str
    exported: bool
    kind: str
    key_type: str | None
    fields: tuple[_FieldShape, ...]
    links: tuple[tuple[str, LinkShape], ...]
    behavior: BehaviorShape | None
    entry: SnapshotEntry
    digest: str | None
    handler_covered: bool
    contract_fields: tuple[ContractField, ...]
    implements: tuple[ContractEdge, ...]
    composition_dependency: ContractEdge | None


@dataclass(frozen=True, slots=True)
class SideState:
    label: str
    definitions: tuple[DefinitionState, ...]
    bindings: Mapping[DefinitionKey, ResourceBinding]

    def find(self, identity: str) -> DefinitionState | None:
        for item in self.definitions:
            if item.key.identity == identity:
                return item
        return None


def _union_members(value: object) -> tuple[object, ...]:
    origin = get_origin(value)
    if origin in _UNION_TYPES:
        return tuple(cast(Sequence[object], get_args(value)))
    return (value,)


def _member_name(value: object) -> str:
    if value is type(None):
        return "None"
    if isinstance(value, type) and issubclass(value, ObjectRef):
        return f"ObjectRef<{_member_name(getattr(value, 'target', value))}>"
    if isinstance(value, type) and issubclass(value, Declaration):
        identity = getattr(value, "identity", None)
        version = getattr(value, "version", None)
        if isinstance(identity, str) and identity and isinstance(version, str) and version:
            return f"{identity}@{version}"
        return value.__qualname__
    if isinstance(value, type):
        return value.__name__
    name = getattr(value, "__name__", None)
    if isinstance(name, str) and name:
        return name
    return str(value)


def _annotation_state(value: object) -> tuple[str, bool]:
    members = _union_members(value)
    optional = any(member is type(None) for member in members)
    names = sorted({_member_name(member) for member in members if member is not type(None)})
    return (" | ".join(names) if names else "None", optional)


def _declared(value: object) -> type[Declaration] | None:
    if isinstance(value, type) and issubclass(value, ObjectRef):
        value = getattr(value, "target", None)
    if isinstance(value, type) and issubclass(value, Declaration):
        return value
    return None


def _value_shape(declaration: type[Declaration], seen: frozenset[type[Declaration]]) -> str:
    if not issubclass(declaration, Value) or declaration in seen:
        return ""
    seen = seen | {declaration}
    properties = cast(Mapping[str, object], getattr(declaration, "properties", {}))
    parts: list[str] = []
    for name, raw in properties.items():
        core, optional = _annotation_state(raw)
        nested = _declared(raw)
        suffix = f"{{{_value_shape(nested, seen)}}}" if nested is not None else ""
        parts.append(f"{name}:{core}{'?' if optional else ''}{suffix}")
    return ";".join(parts)


def unit_like(*values: str | None) -> bool:
    for value in values:
        if value is None:
            continue
        lowered = value.lower()
        if any(token in lowered for token in _UNIT_TOKENS):
            return True
    return False


def _handler_parameters(declaration: type[Declaration]) -> Mapping[str, inspect.Parameter]:
    raw = vars(declaration).get(HANDLER_NAME)
    if not inspect.isfunction(raw):
        return dict[str, inspect.Parameter]()
    return inspect.signature(raw).parameters


def _fields(
    item: LinkedDefinition,
    behavior: bool,
) -> tuple[_FieldShape, ...]:
    declaration = item.definition.declaration
    parameters: Mapping[str, inspect.Parameter] = (
        _handler_parameters(declaration) if behavior else {}
    )
    found: list[_FieldShape] = []
    for name, raw in declaration.properties.items():
        resolved = item.hints.get(name, raw)
        core, optional = _annotation_state(resolved)
        nested = _declared(resolved)
        parameter = parameters.get(name)
        found.append(
            _FieldShape(
                name=name,
                core=core,
                optional=optional,
                has_default=parameter is not None
                and parameter.default is not inspect.Parameter.empty,
                value_shape=_value_shape(nested, frozenset()) if nested is not None else "",
            )
        )
    return tuple(found)


def _links(item: LinkedDefinition) -> tuple[tuple[str, LinkShape], ...]:
    declaration = item.definition.declaration
    if not issubclass(declaration, ObjectType):
        return ()
    targets: dict[str, DefinitionKey] = {}
    for reference in item.references:
        if not reference.field.startswith("links."):
            continue
        identity = reference.target.identity
        version = reference.target.version
        if identity is not None and version is not None:
            targets[reference.field.split(".", 1)[1]] = DefinitionKey(identity, version)
    found: list[tuple[str, LinkShape]] = []
    for name, spec in declaration.links.items():
        found.append(
            (
                name,
                LinkShape(
                    target=targets.get(name),
                    cardinality=spec.cardinality,
                    optionality=spec.optionality,
                    visibility=spec.traversal,
                ),
            )
        )
    return tuple(found)


def _dependency_targets(entry: SnapshotEntry, field: str) -> tuple[str, ...]:
    found = {
        dependency.target_identity
        for dependency in entry.dependencies
        if dependency.field == field and dependency.target_identity is not None
    }
    return tuple(sorted(found))


def _contract_fields(item: LinkedDefinition) -> tuple[ContractField, ...]:
    """Read exact logical field pins, never Python defaults or physical columns."""
    specs = cast(Mapping[str, FieldSpec], getattr(item.definition.declaration, "fieldSpecs", {}))
    found: list[ContractField] = []
    for name, spec in sorted(specs.items()):
        logical = spec.logical_type
        if issubclass(logical, Declaration):
            identity = getattr(logical, "identity", None)
            version = getattr(logical, "version", None)
            if isinstance(identity, str) and isinstance(version, str):
                display = f"{identity}@{version}"
            else:
                display = logical.__qualname__
        else:
            display = getattr(logical, "__qualname__", str(logical))
        found.append(ContractField(name, display, spec.required, spec.nullable, spec.unit))
    return tuple(found)


def _contract_edges(entry: SnapshotEntry, field: str) -> tuple[ContractEdge, ...]:
    """Read only exact identity/version/kind edges published by Snapshot."""
    found = (
        ContractEdge(dependency.target_identity, dependency.target_version, dependency.target_kind)
        for dependency in entry.dependencies
        if dependency.field == field
        and dependency.target_identity is not None
        and dependency.target_version is not None
    )
    return tuple(sorted(found, key=lambda edge: (edge.identity, edge.version, edge.kind or "")))


def _behavior(
    item: LinkedDefinition,
    entry: SnapshotEntry,
) -> BehaviorShape | None:
    declaration = item.definition.declaration
    if not issubclass(declaration, Action | Function):
        return None
    result, result_optional = _annotation_state(getattr(declaration, "result", None))
    return BehaviorShape(
        permission=entry.permission,
        commit_requirement=entry.commit_requirement,
        approval=entry.approval,
        result=result,
        result_optional=result_optional,
        reads=_dependency_targets(entry, "reads"),
        writes=_dependency_targets(entry, "writes"),
        calls=_dependency_targets(entry, "calls"),
        effects=_dependency_targets(entry, "effects"),
    )


def _artifact_digest(declaration: type[Declaration]) -> tuple[str | None, bool]:
    try:
        source = inspect.getsourcefile(declaration)
    except (TypeError, OSError):
        return None, False
    if source is None:
        return None, False
    try:
        raw = Path(source).read_bytes()
    except OSError:
        return None, False
    normalized = raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    digest = ARTIFACT_DIGEST_PREFIX + hashlib.sha256(normalized).hexdigest()
    covered = True
    if issubclass(declaration, Action | Function):
        handler = vars(declaration).get(HANDLER_NAME)
        try:
            handler_source = inspect.getsourcefile(handler) if handler is not None else None
        except (TypeError, OSError):
            handler_source = None
        covered = (
            handler_source is not None and Path(handler_source).resolve() == Path(source).resolve()
        )
    return digest, covered


def definition_states(validation: AuthorValidation) -> tuple[DefinitionState, ...]:
    published = validation.snapshot
    linked = validation.linked
    if published is None or linked is None:
        raise DiffRefused(
            "validation_required",
            "the revision did not complete Load, Link and Snapshot; no diff was computed.",
        )
    found: list[DefinitionState] = []
    for key in sorted(published.entries):
        entry = published.entries[key]
        item = linked.definitions.get(key.identity)
        if item is None or item.definition.version != key.version:
            raise DiffRefused(
                "validation_required",
                f"the published entry {key.identity!r}@{key.version!r} has no linked definition.",
            )
        declaration = item.definition.declaration
        behavior = entry.kind in {"Action", "Function"}
        digest, covered = _artifact_digest(declaration)
        found.append(
            DefinitionState(
                key=key,
                owner=entry.owner,
                exported=entry.exported,
                kind=entry.kind,
                key_type=cast(str | None, getattr(declaration, "keyType", None)),
                fields=_fields(item, behavior),
                links=_links(item),
                behavior=_behavior(item, entry),
                entry=entry,
                digest=digest,
                handler_covered=covered,
                contract_fields=_contract_fields(item),
                implements=_contract_edges(entry, "implements"),
                composition_dependency=next(iter(_contract_edges(entry, "dependency")), None),
            )
        )
    return tuple(found)
