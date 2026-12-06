"""Two distinct views of one validated declaration graph.

The author view is a trusted, in-process diagnostic of the declarations the
author supplied. The caller view is authority-gated: it reads one live host
grant snapshot through the host policy path and projects only permitted
definitions, Interface fields, Composition members, directed Link edges,
dependencies and behavior metadata. Row and export grants never stand in for
metadata permission. A denied, private or unavailable item is absent; no
name, edge, physical mapping, count, digest or existence indicator is emitted
for it.

Both views are experimental embedded Python values. There is no CLI, wire
format, serialization contract or stability promise, no handler execution, and
no mapping proof or business-row access. Grants are never accepted from the
caller: the caller view obtains its own live snapshot from the host policy and
session on every call, so revocation is visible immediately.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import cast

from codology.declarations import (
    Action,
    Declaration,
    FieldSpec,
    Function,
    ObjectRef,
    ObjectType,
    Value,
)
from codology.errors import CodologyError, ErrorCode, ErrorPhase
from codology.host.authority.policy import HostPolicyAuthority, PolicyRefused
from codology.host.authority.principal import BoundaryRefused, PrincipalBoundary
from codology.host_read_authority import HostReadAuthority, HostReadSnapshot
from codology.host.authority.session import HostSession
from codology.model.linking import LinkedDefinition
from codology.model.snapshot import DefinitionKey, SnapshotEntry
from codology.model.validation import AuthorValidation, ValidationDiagnostic

_SCALARS = frozenset({"str", "int", "bool", "float", "bytes", "None"})
_SCALAR_TYPES = (str, int, bool, float, bytes, type(None))


@dataclass(frozen=True, slots=True)
class ValueView:
    """Declared identity, version and properties of one permitted Value."""

    identity: str
    version: str
    properties: tuple[FieldView, ...]


@dataclass(frozen=True, slots=True)
class FieldView:
    """One visible declared property: a logical type, never a Python path."""

    name: str
    type: str | None
    value: ValueView | None = None


@dataclass(frozen=True, slots=True)
class LinkView:
    """One authorized directed Link, without any physical column or table."""

    name: str
    source: DefinitionKey
    target: DefinitionKey
    direction: str
    cardinality: str
    optionality: str | None
    visibility: str


@dataclass(frozen=True, slots=True)
class DependencyView:
    """One checked dependency whose exact target version is visible."""

    field: str | None
    target: DefinitionKey
    target_owner: str
    target_kind: str


@dataclass(frozen=True, slots=True)
class BehaviorView:
    """Declared Function/Action contract metadata; no handler is consulted."""

    kind: str
    parameters: tuple[FieldView, ...]
    result: str | None
    reads: tuple[DefinitionKey, ...]
    writes: tuple[DefinitionKey, ...]
    calls: tuple[DefinitionKey, ...]
    commit_requirement: str | None


@dataclass(frozen=True, slots=True)
class DefinitionView:
    """One permitted definition from the validated model."""

    key: DefinitionKey
    owner: str
    exported: bool
    kind: str
    fields: tuple[FieldView, ...]
    links: tuple[LinkView, ...]
    dependencies: tuple[DependencyView, ...]
    behavior: BehaviorView | None


@dataclass(frozen=True, slots=True)
class FieldSpecView:
    """One permitted exact field shape declared by an Interface."""

    name: str
    type: str | None
    required: bool
    nullable: bool
    unit: str | None


@dataclass(frozen=True, slots=True)
class InterfaceView:
    """Exact metadata of one permitted Interface revision."""

    key: DefinitionKey
    owner: str
    exported: bool
    fields: tuple[FieldSpecView, ...]


@dataclass(frozen=True, slots=True)
class CompositionView:
    """Visible membership of one permitted Composition; no digest is exposed."""

    key: DefinitionKey
    owner: str
    exported: bool
    contract: DefinitionKey | None
    members: tuple[DefinitionKey, ...]
    fingerprint: str | None = None


@dataclass(frozen=True, slots=True)
class AuthoredInspection:
    """Trusted author view: every definition plus the author's own diagnostics."""

    diagnostics: tuple[ValidationDiagnostic, ...]
    definitions: tuple[DefinitionView, ...]
    interfaces: tuple[InterfaceView, ...] = ()
    compositions: tuple[CompositionView, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "diagnostics", tuple(self.diagnostics))
        object.__setattr__(self, "definitions", tuple(self.definitions))
        object.__setattr__(self, "interfaces", tuple(self.interfaces))
        object.__setattr__(self, "compositions", tuple(self.compositions))


@dataclass(frozen=True, slots=True)
class ModelInspection:
    """Caller view: only definitions the live host grant set permits."""

    definitions: tuple[DefinitionView, ...]
    interfaces: tuple[InterfaceView, ...] = ()
    compositions: tuple[CompositionView, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "definitions", tuple(self.definitions))
        object.__setattr__(self, "interfaces", tuple(self.interfaces))
        object.__setattr__(self, "compositions", tuple(self.compositions))


class InspectionRefused(CodologyError):
    """Uniform caller-facing refusal; it names no reason, target or grant."""

    def __init__(self) -> None:
        super().__init__(ErrorCode.DENIED, ErrorPhase.PREFLIGHT)


@dataclass(frozen=True, slots=True)
class _Context:
    """Projection rules shared by the two views; never created by a caller."""

    permits: Callable[[DefinitionKey], bool]
    permits_field: Callable[[DefinitionKey, str], bool]
    permits_member: Callable[[DefinitionKey, DefinitionKey], bool]
    permits_link: Callable[[DefinitionKey, str, DefinitionKey], bool]
    hints: Mapping[DefinitionKey, Mapping[str, object]] | None = None
    reveal_all: bool = False

    def definition(self, key: DefinitionKey) -> bool:
        return self.reveal_all or self.permits(key)

    def field(self, key: DefinitionKey, name: str) -> bool:
        return self.reveal_all or self.permits_field(key, name)

    def member(self, root: DefinitionKey, key: DefinitionKey) -> bool:
        return self.reveal_all or self.permits_member(root, key)

    def edge(self, source: DefinitionKey, name: str, target: DefinitionKey) -> bool:
        return self.reveal_all or self.permits_link(source, name, target)


def _key(identity: object, version: object) -> DefinitionKey | None:
    if isinstance(identity, str) and identity and isinstance(version, str) and version:
        return DefinitionKey(identity, version)
    return None


def _declared_type(value: object) -> type | None:
    """Unwrap an ObjectRef and return the named declaration, if any."""
    if isinstance(value, type) and issubclass(value, ObjectRef):
        value = getattr(value, "target", None)
    if isinstance(value, type) and issubclass(value, Declaration):
        return value
    return None


def _type_name(value: object, context: _Context) -> str | None:
    """Convert one resolved annotation to a logical, permission-checked name."""
    if isinstance(value, str) and value in _SCALARS:
        return value
    declared = _declared_type(value)
    if declared is None:
        if isinstance(value, type) and issubclass(value, _SCALAR_TYPES):
            return "None" if value is type(None) else value.__name__
        if isinstance(value, type):
            return value.__name__
        return None
    key = _key(getattr(declared, "identity", None), getattr(declared, "version", None))
    if key is None or not context.definition(key):
        return None
    return f"{key.identity}@{key.version}"


def _properties(
    declaration: type,
    key: DefinitionKey,
    context: _Context,
    *,
    as_value: bool = False,
) -> tuple[FieldView, ...]:
    properties = cast(Mapping[str, object], getattr(declaration, "properties", {}))
    hints = (context.hints or {}).get(key, {})
    found: list[FieldView] = []
    for name in properties:
        if not as_value and not context.field(key, name):
            continue
        annotation = hints.get(name, properties[name])
        declared = _declared_type(annotation)
        value_view: ValueView | None = None
        if declared is not None and issubclass(declared, Value):
            value_key = _key(
                getattr(declared, "identity", None), getattr(declared, "version", None)
            )
            if value_key is not None and context.definition(value_key):
                value_view = ValueView(
                    value_key.identity,
                    value_key.version,
                    _properties(declared, value_key, context, as_value=True),
                )
        found.append(FieldView(name, _type_name(annotation, context), value_view))
    return tuple(found)


def _fields(
    linked: LinkedDefinition, key: DefinitionKey, context: _Context
) -> tuple[FieldView, ...]:
    declaration = linked.definition.declaration
    found: list[FieldView] = []
    for name, annotation in declaration.properties.items():
        if not context.field(key, name):
            continue
        resolved = linked.hints.get(name, annotation)
        value_view: ValueView | None = None
        declared = _declared_type(resolved)
        if declared is not None and issubclass(declared, Value):
            value_key = _key(
                getattr(declared, "identity", None), getattr(declared, "version", None)
            )
            if value_key is not None and context.definition(value_key):
                value_view = ValueView(
                    value_key.identity,
                    value_key.version,
                    _properties(declared, value_key, context, as_value=True),
                )
        found.append(FieldView(name, _type_name(resolved, context), value_view))
    return tuple(found)


def _links(linked: LinkedDefinition, key: DefinitionKey, context: _Context) -> tuple[LinkView, ...]:
    declaration = linked.definition.declaration
    if not issubclass(declaration, ObjectType):
        return ()
    found: list[LinkView] = []
    for reference in linked.references:
        if not reference.field.startswith("links."):
            continue
        name = reference.field.split(".", 1)[1]
        target = _key(reference.target.identity, reference.target.version)
        spec = declaration.links.get(name)
        if target is None or spec is None or not context.definition(target):
            continue
        if not context.edge(key, name, target):
            continue
        found.append(
            LinkView(
                name,
                key,
                target,
                "source_to_target",
                spec.cardinality,
                spec.optionality,
                spec.traversal,
            )
        )
    return tuple(found)


def _keys_for(linked: LinkedDefinition, field: str, context: _Context) -> tuple[DefinitionKey, ...]:
    found: list[DefinitionKey] = []
    for reference in linked.references:
        if reference.field != field:
            continue
        key = _key(reference.target.identity, reference.target.version)
        if key is not None and context.definition(key) and key not in found:
            found.append(key)
    return tuple(found)


def _dependencies(
    entry: SnapshotEntry, key: DefinitionKey, context: _Context
) -> tuple[DependencyView, ...]:
    found: list[DependencyView] = []
    for dependency in entry.dependencies:
        if dependency.field in {"contract", "member"}:
            continue
        target = _key(dependency.target_identity, dependency.target_version)
        if target is None or not context.definition(target):
            continue
        label = dependency.field
        if "." in label:
            label = label.split(".", 1)[1] if context.field(key, label.split(".", 1)[1]) else None
        found.append(DependencyView(label, target, dependency.target_owner, dependency.target_kind))
    return tuple(found)


def _behavior(
    linked: LinkedDefinition,
    key: DefinitionKey,
    entry: SnapshotEntry,
    context: _Context,
) -> BehaviorView | None:
    declaration = linked.definition.declaration
    if not issubclass(declaration, Action | Function):
        return None
    result = _type_name(getattr(declaration, "result", None), context)
    return BehaviorView(
        kind=entry.kind,
        parameters=_fields(linked, key, context),
        result=result,
        reads=_keys_for(linked, "reads", context),
        writes=_keys_for(linked, "writes", context),
        calls=_keys_for(linked, "calls", context),
        commit_requirement=entry.commit_requirement,
    )


def _definitions(validation: AuthorValidation, context: _Context) -> tuple[DefinitionView, ...]:
    if validation.snapshot is None or validation.linked is None:
        return ()
    hints: dict[DefinitionKey, Mapping[str, object]] = {}
    for item in validation.linked.all_definitions:
        key = _key(item.definition.identity, item.definition.version)
        if key is not None:
            hints[key] = item.hints
    context = replace(context, hints=hints)
    found: list[DefinitionView] = []
    entries = validation.snapshot.entries
    for key in sorted(entries, key=lambda item: (item.identity, item.version)):
        if not context.definition(key):
            continue
        linked = validation.linked.definitions.get(key.identity)
        if linked is None or linked.definition.version != key.version:
            continue
        entry = entries[key]
        fields = _fields(linked, key, context)
        behavior = _behavior(linked, key, entry, context)
        found.append(
            DefinitionView(
                key=key,
                owner=entry.owner,
                exported=entry.exported,
                kind=entry.kind,
                fields=() if behavior is not None else fields,
                links=_links(linked, key, context),
                dependencies=_dependencies(entry, key, context),
                behavior=behavior,
            )
        )
    return tuple(found)


def _structural(
    validation: AuthorValidation, context: _Context
) -> tuple[tuple[InterfaceView, ...], tuple[CompositionView, ...]]:
    """Project exact Interface fields and Composition membership by grant."""
    if validation.snapshot is None or validation.linked is None:
        return (), ()
    interfaces: list[InterfaceView] = []
    compositions: list[CompositionView] = []
    entries = validation.snapshot.entries
    for key in sorted(entries, key=lambda item: (item.identity, item.version)):
        if not context.definition(key):
            continue
        linked = validation.linked.definitions.get(key.identity)
        if linked is None or linked.definition.version != key.version:
            continue
        entry = entries[key]
        if entry.kind == "Interface":
            specs = cast(
                Mapping[str, FieldSpec],
                getattr(linked.definition.declaration, "fieldSpecs", {}),
            )
            fields = tuple(
                FieldSpecView(
                    name,
                    _type_name(spec.logical_type, context),
                    spec.required,
                    spec.nullable,
                    spec.unit,
                )
                for name, spec in specs.items()
                if context.field(key, name)
            )
            interfaces.append(InterfaceView(key, entry.owner, entry.exported, fields))
        elif entry.kind == "Composition" and entry.composition is not None:
            membership = entry.composition
            contract = membership.contract if context.definition(membership.contract) else None
            members = tuple(member for member in membership.members if context.member(key, member))
            compositions.append(
                CompositionView(
                    key,
                    entry.owner,
                    entry.exported,
                    contract,
                    members,
                    membership.fingerprint if context.reveal_all else None,
                )
            )
    return tuple(interfaces), tuple(compositions)


def describe_authored_model(validation: AuthorValidation) -> AuthoredInspection:
    """Return the trusted author's full graph view plus author diagnostics.

    This is the author's own declaration surface and is not an authority
    decision. A host must never hand this view to a caller in place of the
    gated ``inspect_model()`` projection.
    """
    if not isinstance(cast(object, validation), AuthorValidation):
        raise TypeError("describe_authored_model() expects an AuthorValidation result.")
    open_context = _Context(
        permits=lambda key: True,
        permits_field=lambda key, name: True,
        permits_member=lambda root, key: True,
        permits_link=lambda source, name, target: True,
        reveal_all=True,
    )
    interfaces, compositions = _structural(validation, open_context)
    return AuthoredInspection(
        validation.diagnostics, _definitions(validation, open_context), interfaces, compositions
    )


def _caller_context(live: HostReadSnapshot) -> _Context:
    """Project only items backed by live, independent metadata grants."""

    def permits(key: DefinitionKey) -> bool:
        return live.permits_metadata(key)

    def permits_field(key: DefinitionKey, name: str) -> bool:
        return live.permits_metadata_field(key, name)

    def permits_member(root: DefinitionKey, member: DefinitionKey) -> bool:
        return live.permits_metadata_member(root, member)

    def permits_link(source: DefinitionKey, name: str, target: DefinitionKey) -> bool:
        return permits_field(source, name) and permits(target)

    return _Context(
        permits=permits,
        permits_field=permits_field,
        permits_member=permits_member,
        permits_link=permits_link,
    )


def inspect_model(
    validation: AuthorValidation,
    authority: HostReadAuthority,
    policy: HostPolicyAuthority,
    ticket: HostSession,
    *,
    child: object,
    channel: object,
) -> ModelInspection:
    """Project one validated model under one freshly read host authority set.

    The caller supplies only the host-owned policy, session ticket and binding;
    no grant, principal, identity or authority snapshot is accepted from it.
    Denied, private and unavailable definitions, fields, edges and targets are
    omitted. Any authority, binding or model failure is the same uniform
    refusal, so a caller cannot distinguish denial from absence.
    """
    if not isinstance(cast(object, validation), AuthorValidation):
        raise TypeError("inspect_model() expects an AuthorValidation result.")
    if not isinstance(cast(object, authority), HostReadAuthority):
        raise TypeError("inspect_model() expects a HostReadAuthority declaration.")
    if not isinstance(cast(object, policy), HostPolicyAuthority):
        raise TypeError("inspect_model() expects a host policy authority.")
    if not isinstance(cast(object, ticket), HostSession):
        raise TypeError("inspect_model() expects the host-issued session ticket.")
    try:
        live = authority.snapshot(
            policy,
            ticket,
            child=child,
            channel=channel,
            declared={},
            boundary=PrincipalBoundary(policy),
        )
    except (PolicyRefused, BoundaryRefused, TypeError, ValueError):
        raise InspectionRefused() from None
    if not validation.ok or validation.snapshot is None or validation.linked is None:
        raise InspectionRefused()
    context = _caller_context(live)
    interfaces, compositions = _structural(validation, context)
    return ModelInspection(_definitions(validation, context), interfaces, compositions)


__all__ = [
    "AuthoredInspection",
    "BehaviorView",
    "DefinitionView",
    "CompositionView",
    "FieldSpecView",
    "InterfaceView",
    "DependencyView",
    "FieldView",
    "InspectionRefused",
    "LinkView",
    "ModelInspection",
    "ValueView",
    "describe_authored_model",
    "inspect_model",
]
