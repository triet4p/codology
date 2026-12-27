"""Project linked Function, Action, and Effect declarations into behavior IR."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import cast

from codology.declarations import Action, CommitRequirement, Effect, Function, ObjectRef, Value
from codology.model.ir import IrMissingFact, IrNotExported, IrUnsupportedFact, IrWrongKind
from codology.model.linking import LinkedDeclarations, LinkedDefinition, ResolvedReference
from codology.model.loading import LoadedModule
from codology.model.module_projection import (
    ProjectionGraph,
    build_projection_graph,
    project_module_boundaries,
    projection_key_of,
)
from codology.model.object_projection import project_object_values
from codology.model.snapshot import DefinitionKey, definition_kind
from codology.model.structural_ir_export import IR_FORMAT_V2, project_structural_ir

_BEHAVIOR_EXTENSION = "org.codology.behavior/1"
_BEHAVIOR_SCALARS = ((bool, "bool"), (bytes, "bytes"), (float, "float"), (int, "int"), (str, "str"))
_STRUCTURAL_KINDS = frozenset({"Composition", "ObjectType", "Value"})


def project_behavior_ir(
    linked: LinkedDeclarations,
    roots: Iterable[DefinitionKey],
) -> dict[str, object]:
    """Project linked behavior facts across the structural root closure.

    Structural references from behavior params, results, direct access sets, and
    Effect payloads extend the structural closure. Calls and Action Effect edges
    add their target behavior modules. Non-null approval expressions remain
    unsupported until their dedicated projection can preserve the full contract.
    """
    root_keys = tuple(roots)
    graph = build_projection_graph(linked)
    seed = project_structural_ir(linked, root_keys)
    selected_modules = {
        _module_key(record) for record in cast(list[dict[str, object]], seed["modules"])
    }
    functions: dict[DefinitionKey, LinkedDefinition] = {}
    actions: dict[DefinitionKey, LinkedDefinition] = {}
    effects: dict[DefinitionKey, LinkedDefinition] = {}

    while True:
        found_functions, found_actions, found_effects = _exported_behaviors(
            graph, selected_modules
        )
        functions.update(found_functions)
        actions.update(found_actions)
        effects.update(found_effects)
        structural_targets: set[DefinitionKey] = set()
        call_modules: set[DefinitionKey] = set()
        effect_modules: set[DefinitionKey] = set()
        for item in (*functions.values(), *actions.values(), *effects.values()):
            kind = definition_kind(item.definition.declaration)
            for reference in item.references:
                if reference.field in {"calls", "effects"}:
                    target = graph.by_loaded.get(reference.target)
                    if target is None:
                        raise IrMissingFact(
                            f"linked behavior {reference.field} target is absent from the "
                            "projection graph.",
                            path=_definition_path(item, reference.field),
                            identity=item.definition.identity,
                            version=item.definition.version,
                        )
                    target_kind = definition_kind(target.definition.declaration)
                    expected = (
                        {"Function", "Action"}
                        if reference.field == "calls"
                        else {"Effect"}
                    )
                    if target_kind not in expected:
                        raise IrWrongKind(
                            f"linked behavior {reference.field} has an unsupported target kind.",
                            path=_definition_path(item, reference.field),
                            identity=item.definition.identity,
                            version=item.definition.version,
                            expected=" or ".join(sorted(expected)),
                            actual=target_kind,
                        )
                    owner = _owner_module(
                        linked, target, _definition_path(item, reference.field)
                    )
                    if target.definition.declaration not in owner.exports:
                        target_key = projection_key_of(
                            target.definition, _definition_path(item, reference.field)
                        )
                        raise IrNotExported(
                            f"a behavior {reference.field} targets an unexported definition.",
                            path=_definition_path(item, reference.field),
                            identity=target_key.identity,
                            version=target_key.version,
                            expected=f"{owner.identity}.exports",
                            actual=target.definition.declaration.__qualname__,
                        )
                    target_module = DefinitionKey(owner.identity, owner.version)
                    if reference.field == "calls":
                        call_modules.add(target_module)
                    else:
                        effect_modules.add(target_module)
                    continue

                allowed_fields = {"reads"}
                if kind == "Action":
                    allowed_fields.update({"writes"})
                elif kind == "Function":
                    allowed_fields.update({"dependency", "result"})
                elif kind == "Effect":
                    allowed_fields = {"payload"}
                if reference.field not in allowed_fields and not reference.field.startswith(
                    "params."
                ):
                    raise IrUnsupportedFact(
                        "behavior declaration has a linked edge not represented by the "
                        "profile projection.",
                        path=_definition_path(item, reference.field),
                        identity=item.definition.identity,
                        version=item.definition.version,
                        expected="params, direct reads/writes, calls, Function result/"
                        "dependency, and Effect payload",
                        actual=reference.field,
                    )
                target_key = projection_key_of(
                    reference.target, _definition_path(item, reference.field)
                )
                target_kind = definition_kind(reference.target.declaration)
                expected = _expected_reference_kinds(reference.field)
                if target_kind not in expected:
                    raise IrWrongKind(
                        "linked behavior edge has an unsupported target kind.",
                        path=_definition_path(item, reference.field),
                        identity=target_key.identity,
                        version=target_key.version,
                        expected=" or ".join(expected),
                        actual=target_kind,
                    )
                structural_targets.add(target_key)

        definitions = project_object_values(
            linked,
            root_keys,
            additional_definitions=sorted(structural_targets),
        )
        definition_keys = tuple(
            DefinitionKey(cast(str, record["identity"]), cast(str, record["version"]))
            for section in ("objectTypes", "values", "interfaces", "compositions")
            for record in definitions[section]
        )
        module_records = project_module_boundaries(
            linked,
            root_keys,
            additional_definitions=definition_keys,
        )
        structural_modules = {_module_key(record) for record in module_records}
        next_modules = structural_modules | call_modules | effect_modules
        if next_modules == selected_modules:
            break
        selected_modules = next_modules

    module_records_by_key = {_module_key(record): record for record in module_records}
    for module_key in selected_modules - module_records_by_key.keys():
        module = graph.modules[module_key]
        module_records_by_key[module_key] = {
            "identity": module.identity,
            "version": module.version,
            "exports": [],
        }

    function_records = [
        _project_function(linked, item) for _, item in sorted(functions.items())
    ]
    action_records = [_project_action(linked, item) for _, item in sorted(actions.items())]
    effect_records = [_project_effect(linked, item) for _, item in sorted(effects.items())]
    behaviors = (*functions.values(), *actions.values(), *effects.values())
    behavior_exports = [
        {
            "kind": kind,
            "identity": key.identity,
            "version": key.version,
        }
        for kind, key, _item in sorted(
            (
                (
                    definition_kind(candidate.definition.declaration),
                    projection_key_of(candidate.definition, "behaviorExports"),
                    candidate,
                )
                for candidate in behaviors
            ),
            key=lambda entry: (entry[0], entry[1]),
        )
    ]
    modules = [module_records_by_key[key] for key in sorted(module_records_by_key)]
    return {
        "irFormat": IR_FORMAT_V2,
        "modules": modules,
        **definitions,
        "extensions": {
            _BEHAVIOR_EXTENSION: {
                "behaviorExports": behavior_exports,
                "functions": function_records,
                "actions": action_records,
                "effects": effect_records,
            }
        },
    }


def _exported_behaviors(
    graph: ProjectionGraph,
    module_keys: set[DefinitionKey],
) -> tuple[
    dict[DefinitionKey, LinkedDefinition],
    dict[DefinitionKey, LinkedDefinition],
    dict[DefinitionKey, LinkedDefinition],
]:
    functions: dict[DefinitionKey, LinkedDefinition] = {}
    actions: dict[DefinitionKey, LinkedDefinition] = {}
    effects: dict[DefinitionKey, LinkedDefinition] = {}
    for module_key in sorted(module_keys):
        module = graph.modules[module_key]
        exported = set(module.exports)
        for loaded in module.definitions:
            declaration = loaded.declaration
            if declaration not in exported:
                continue
            kind = definition_kind(declaration)
            if not issubclass(declaration, Function | Action | Effect):
                continue
            item = graph.by_loaded.get(loaded)
            if item is None:
                raise IrMissingFact(
                    f"exported {kind} is absent from the linked graph.",
                    path=f"modules[{module.identity}@{module.version}].exports",
                    identity=loaded.identity,
                    version=loaded.version,
                )
            key = projection_key_of(loaded, "behaviorExports")
            if issubclass(declaration, Function):
                functions[key] = item
            elif issubclass(declaration, Action):
                actions[key] = item
            else:
                effects[key] = item
    return functions, actions, effects


def _parameter_records(item: LinkedDefinition) -> list[dict[str, object]]:
    declaration = item.definition.declaration
    if not issubclass(declaration, Function | Action):
        raise TypeError("_parameter_records() expects a linked behavior definition.")
    return [
        {"name": name, "type": _parameter_type(item, name, item.hints.get(name))}
        for name in declaration.properties
    ]


def _project_function(
    linked: LinkedDeclarations,
    item: LinkedDefinition,
) -> dict[str, object]:
    declaration = item.definition.declaration
    if not issubclass(declaration, Function):
        raise TypeError("_project_function() expects a linked Function definition.")
    key = projection_key_of(item.definition, "functions")
    permission = getattr(declaration, "permission", None)
    if not isinstance(permission, str) or not permission.strip():
        raise IrMissingFact(
            "Function has no non-empty declared permission label.",
            path=f"functions[{key.identity}@{key.version}].permission",
            identity=key.identity,
            version=key.version,
        )
    owner = _owner_module(linked, item, f"functions[{key.identity}@{key.version}].owner")
    params = _parameter_records(item)
    result = _result_type(item, getattr(declaration, "result", None))
    reads = _edge_records(item, "reads", "ObjectType")
    calls = _edge_records(item, "calls", ("Function", "Action"))
    dependency_reference = _optional_reference(item, "dependency")
    dependency = (
        None
        if dependency_reference is None
        else _reference_record(dependency_reference, "Composition")
    )
    return {
        "identity": key.identity,
        "version": key.version,
        "kind": "Function",
        "owner": {"identity": owner.identity, "version": owner.version},
        "params": params,
        "result": result,
        "reads": reads,
        "calls": calls,
        "permission": permission,
        "dependency": dependency,
    }


def _project_action(
    linked: LinkedDeclarations,
    item: LinkedDefinition,
) -> dict[str, object]:
    declaration = item.definition.declaration
    if not issubclass(declaration, Action):
        raise TypeError("_project_action() expects a linked Action definition.")
    key = projection_key_of(item.definition, "actions")
    path = f"actions[{key.identity}@{key.version}]"
    permission = getattr(declaration, "permission", None)
    if not isinstance(permission, str) or not permission.strip():
        raise IrMissingFact(
            "Action has no non-empty declared permission label.",
            path=f"{path}.permission",
            identity=key.identity,
            version=key.version,
        )
    owner = _owner_module(linked, item, f"{path}.owner")
    commit_requirement = getattr(declaration, "commitRequirement", None)
    if commit_requirement is None:
        commit_value = None
    elif isinstance(commit_requirement, CommitRequirement):
        commit_value = commit_requirement.value
    else:
        raise IrUnsupportedFact(
            "Action commit requirement has no behavior IR descriptor.",
            path=f"{path}.commitRequirement",
            identity=key.identity,
            version=key.version,
            expected="ATOMIC or null",
            actual=commit_requirement,
        )
    if getattr(declaration, "approval", None) is not None:
        raise IrUnsupportedFact(
            "non-null Action approval expressions are not represented by this projection.",
            path=f"{path}.approval",
            identity=key.identity,
            version=key.version,
            expected="null",
            actual="approval expression",
        )
    return {
        "identity": key.identity,
        "version": key.version,
        "kind": "Action",
        "owner": {"identity": owner.identity, "version": owner.version},
        "params": _parameter_records(item),
        "reads": _edge_records(item, "reads", "ObjectType"),
        "writes": _edge_records(item, "writes", "ObjectType"),
        "calls": _edge_records(item, "calls", ("Function", "Action")),
        "permission": permission,
        "commitRequirement": commit_value,
        "approval": None,
        "effects": _edge_records(item, "effects", "Effect"),
    }


def _project_effect(
    linked: LinkedDeclarations,
    item: LinkedDefinition,
) -> dict[str, object]:
    declaration = item.definition.declaration
    if not issubclass(declaration, Effect):
        raise TypeError("_project_effect() expects a linked Effect definition.")
    key = projection_key_of(item.definition, "effects")
    path = f"effects[{key.identity}@{key.version}]"
    owner = _owner_module(linked, item, f"{path}.owner")
    payload_reference = _required_reference(item, "payload")
    payload = _reference_record(payload_reference, "Value")
    payload_declaration = payload_reference.target.declaration
    if not issubclass(payload_declaration, Value):
        raise IrWrongKind(
            "Effect payload target is not a Value declaration.",
            path=f"{path}.payload",
            identity=key.identity,
            version=key.version,
            expected="Value",
            actual=definition_kind(payload_declaration),
        )
    raw_dedup_key: object = getattr(declaration, "dedupKey", None)
    if not isinstance(raw_dedup_key, tuple):
        raise IrMissingFact(
            "Effect has no declared deduplication field sequence.",
            path=f"{path}.dedupKey",
            identity=key.identity,
            version=key.version,
            expected="an ordered sequence of payload field names",
            actual=raw_dedup_key,
        )
    dedup_fields = cast(tuple[object, ...], raw_dedup_key)
    if any(not isinstance(field, str) for field in dedup_fields):
        raise IrMissingFact(
            "Effect has no declared deduplication field sequence.",
            path=f"{path}.dedupKey",
            identity=key.identity,
            version=key.version,
            expected="an ordered sequence of payload field names",
            actual=dedup_fields,
        )
    dedup_key = cast(tuple[str, ...], dedup_fields)
    invalid_fields = tuple(
        field for field in dedup_key if field not in payload_declaration.properties
    )
    if invalid_fields:
        raise IrUnsupportedFact(
            "Effect deduplication key references a field absent from its payload Value.",
            path=f"{path}.dedupKey",
            identity=key.identity,
            version=key.version,
            expected="direct payload Value fields",
            actual=invalid_fields,
        )
    return {
        "identity": key.identity,
        "version": key.version,
        "kind": "Effect",
        "owner": {"identity": owner.identity, "version": owner.version},
        "payload": payload,
        "dedupKey": list(dedup_key),
    }


def _parameter_type(
    item: LinkedDefinition,
    name: str,
    hint: object,
) -> dict[str, object]:
    kind = definition_kind(item.definition.declaration)
    field = f"params.{name}"
    scalar = _scalar_name(hint)
    if scalar is not None:
        if _optional_reference(item, field) is not None:
            raise IrUnsupportedFact(
                f"scalar {kind} parameter unexpectedly has a linked definition edge.",
                path=_definition_path(item, field),
                identity=item.definition.identity,
                version=item.definition.version,
                expected="no linked target for scalar annotation",
                actual=scalar,
            )
        return {"kind": "scalar", "name": scalar}
    reference = _required_reference(item, field)
    target_kind = definition_kind(reference.target.declaration)
    if isinstance(hint, type) and issubclass(hint, ObjectRef):
        return _typed_reference(reference, "ObjectType", "objectRef")
    if isinstance(hint, type) and issubclass(hint, Value):
        return _typed_reference(reference, "Value", "valueRef")
    raise IrUnsupportedFact(
        f"{kind} parameter type has no behavior IR descriptor.",
        path=_definition_path(item, field),
        identity=item.definition.identity,
        version=item.definition.version,
        expected="scalar, Value, or ObjectRef[ObjectType]",
        actual=target_kind,
    )


def _result_type(item: LinkedDefinition, declared: object) -> dict[str, object]:
    scalar = _scalar_name(declared)
    if scalar is not None:
        if _optional_reference(item, "result") is not None:
            raise IrUnsupportedFact(
                "scalar Function result unexpectedly has a linked definition edge.",
                path=_definition_path(item, "result"),
                identity=item.definition.identity,
                version=item.definition.version,
                expected="no linked target for scalar result",
                actual=scalar,
            )
        return {"kind": "scalar", "name": scalar}
    reference = _required_reference(item, "result")
    target_kind = definition_kind(reference.target.declaration)
    if target_kind == "Value":
        return _typed_reference(reference, "Value", "valueRef")
    if target_kind == "ObjectType":
        return _typed_reference(reference, "ObjectType", "objectType")
    raise IrWrongKind(
        "Function result target kind is not supported by the behavior profile.",
        path=_definition_path(item, "result"),
        identity=reference.target.identity,
        version=reference.target.version,
        expected="Value or ObjectType",
        actual=target_kind,
    )


def _edge_records(
    item: LinkedDefinition,
    field: str,
    expected_kind: str | tuple[str, ...],
) -> list[dict[str, str]]:
    references = sorted(
        (reference for reference in item.references if reference.field == field),
        key=lambda reference: (
            definition_kind(reference.target.declaration),
            reference.target.identity or "",
            reference.target.version or "",
        ),
    )
    records: list[dict[str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for reference in references:
        record = _reference_record(reference, expected_kind)
        edge_key = (record["kind"], record["identity"], record["version"])
        if edge_key in seen:
            kind = definition_kind(item.definition.declaration)
            raise IrUnsupportedFact(
                f"{kind} set edge contains a duplicate exact target.",
                path=_definition_path(item, field),
                identity=item.definition.identity,
                version=item.definition.version,
                expected="each exact target at most once",
                actual=edge_key,
            )
        seen.add(edge_key)
        records.append(record)
    return records


def _reference_record(
    reference: ResolvedReference,
    expected_kind: str | tuple[str, ...],
) -> dict[str, str]:
    actual_kind = definition_kind(reference.target.declaration)
    key = projection_key_of(reference.target, reference.field)
    expected_kinds = (expected_kind,) if isinstance(expected_kind, str) else expected_kind
    if actual_kind not in expected_kinds:
        raise IrWrongKind(
            "linked behavior edge has the wrong target kind.",
            path=reference.field,
            identity=key.identity,
            version=key.version,
            expected=" or ".join(expected_kinds),
            actual=actual_kind,
        )
    return {"kind": actual_kind, "identity": key.identity, "version": key.version}


def _typed_reference(
    reference: ResolvedReference,
    expected_kind: str,
    descriptor_kind: str,
) -> dict[str, object]:
    target = _reference_record(reference, expected_kind)
    return {"kind": descriptor_kind, "target": target}


def _optional_reference(item: LinkedDefinition, field: str) -> ResolvedReference | None:
    matches = tuple(reference for reference in item.references if reference.field == field)
    if len(matches) > 1:
        kind = definition_kind(item.definition.declaration)
        raise IrMissingFact(
            f"{kind} has ambiguous linked references for a typed field.",
            path=_definition_path(item, field),
            identity=item.definition.identity,
            version=item.definition.version,
            expected="at most one exact reference",
            actual=len(matches),
        )
    return matches[0] if matches else None


def _required_reference(item: LinkedDefinition, field: str) -> ResolvedReference:
    matches = tuple(reference for reference in item.references if reference.field == field)
    if len(matches) != 1:
        kind = definition_kind(item.definition.declaration)
        raise IrMissingFact(
            f"{kind} has a missing or ambiguous linked reference for a typed field.",
            path=_definition_path(item, field),
            identity=item.definition.identity,
            version=item.definition.version,
            expected="one exact linked reference",
            actual=len(matches),
        )
    return matches[0]


def _scalar_name(value: object) -> str | None:
    for candidate, name in _BEHAVIOR_SCALARS:
        if value is candidate:
            return name
    return None


def _expected_reference_kinds(field: str) -> tuple[str, ...]:
    if field in {"reads", "writes"}:
        return ("ObjectType",)
    if field == "payload":
        return ("Value",)
    if field == "dependency":
        return ("Composition",)
    if field == "result":
        return ("ObjectType", "Value")
    if field == "calls":
        return ("Action", "Function")
    if field == "effects":
        return ("Effect",)
    if field.startswith("params."):
        return ("ObjectType", "Value")
    return tuple(sorted(_STRUCTURAL_KINDS))


def _owner_module(
    linked: LinkedDeclarations,
    item: LinkedDefinition,
    path: str,
) -> LoadedModule:
    module = linked.source.modules.get(item.definition.owner)
    if module is None:
        raise IrMissingFact(
            "linked definition owner module is absent.",
            path=path,
            identity=item.definition.identity,
            version=item.definition.version,
            expected=item.definition.owner,
            actual=None,
        )
    return module


def _module_key(record: Mapping[str, object]) -> DefinitionKey:
    return DefinitionKey(cast(str, record["identity"]), cast(str, record["version"]))


def _definition_path(item: LinkedDefinition, field: str) -> str:
    identity = item.definition.identity or "<anonymous>"
    version = item.definition.version or "<unversioned>"
    kind = definition_kind(item.definition.declaration)
    collection = {"Action": "actions", "Effect": "effects"}.get(kind, "functions")
    return f"{collection}[{identity}@{version}].{field}"
