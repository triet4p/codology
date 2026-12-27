"""Project linked Function declarations into the behavior IR extension."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import cast

from codology.declarations import Action, Effect, Function, ObjectRef, Value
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
_FUNCTION_SCALARS = ((bool, "bool"), (bytes, "bytes"), (float, "float"), (int, "int"), (str, "str"))
_STRUCTURAL_KINDS = frozenset({"Composition", "ObjectType", "Value"})


def project_behavior_ir(
    linked: LinkedDeclarations,
    roots: Iterable[DefinitionKey],
) -> dict[str, object]:
    """Project the structural roots plus exported Function facts in their modules.

    Structural references from those Functions extend the structural closure.
    Calls may target other exported Functions; Action and Effect export records
    remain unsupported until their behavior projection is implemented.
    """
    root_keys = tuple(roots)
    graph = build_projection_graph(linked)
    seed = project_structural_ir(linked, root_keys)
    selected_modules = {
        _module_key(record) for record in cast(list[dict[str, object]], seed["modules"])
    }
    functions: dict[DefinitionKey, LinkedDefinition] = {}

    while True:
        functions.update(_exported_functions(graph, selected_modules))
        structural_targets: set[DefinitionKey] = set()
        call_modules: set[DefinitionKey] = set()
        for item in functions.values():
            for reference in item.references:
                if reference.field == "calls":
                    target = graph.by_loaded.get(reference.target)
                    if target is None:
                        raise IrMissingFact(
                            "linked Function call target is absent from the projection graph.",
                            path=_definition_path(item, "calls"),
                            identity=item.definition.identity,
                            version=item.definition.version,
                        )
                    target_kind = definition_kind(target.definition.declaration)
                    if target_kind != "Function":
                        raise IrUnsupportedFact(
                            "Function calls to Action are not projected by this behavior exporter.",
                            path=_definition_path(item, "calls"),
                            identity=item.definition.identity,
                            version=item.definition.version,
                            expected="Function",
                            actual=target_kind,
                        )
                    owner = _owner_module(linked, target, _definition_path(item, "calls"))
                    if target.definition.declaration not in owner.exports:
                        target_key = projection_key_of(
                            target.definition, _definition_path(item, "calls")
                        )
                        raise IrNotExported(
                            "a Function call targets an unexported same-module definition.",
                            path=_definition_path(item, "calls"),
                            identity=target_key.identity,
                            version=target_key.version,
                            expected=f"{owner.identity}.exports",
                            actual=target.definition.declaration.__qualname__,
                        )
                    call_modules.add(DefinitionKey(owner.identity, owner.version))
                    continue

                if reference.field not in {"dependency", "reads", "result"} and not (
                    reference.field.startswith("params.")
                ):
                    raise IrUnsupportedFact(
                        "Function has a linked edge not represented by the behavior profile.",
                        path=_definition_path(item, reference.field),
                        identity=item.definition.identity,
                        version=item.definition.version,
                        expected="params, result, reads, calls, or dependency",
                        actual=reference.field,
                    )
                target_key = projection_key_of(
                    reference.target, _definition_path(item, reference.field)
                )
                target_kind = definition_kind(reference.target.declaration)
                expected = _expected_reference_kinds(reference.field)
                if target_kind not in expected:
                    raise IrWrongKind(
                        "linked Function edge has an unsupported target kind.",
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
        next_modules = structural_modules | call_modules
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
    behavior_exports = [
        {"kind": "Function", "identity": key.identity, "version": key.version}
        for key in sorted(functions)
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
                "actions": [],
                "effects": [],
            }
        },
    }


def _exported_functions(
    graph: ProjectionGraph,
    module_keys: set[DefinitionKey],
) -> dict[DefinitionKey, LinkedDefinition]:
    result: dict[DefinitionKey, LinkedDefinition] = {}
    for module_key in sorted(module_keys):
        module = graph.modules[module_key]
        exported = set(module.exports)
        for loaded in module.definitions:
            declaration = loaded.declaration
            if declaration not in exported:
                continue
            kind = definition_kind(declaration)
            if issubclass(declaration, Action | Effect):
                raise IrUnsupportedFact(
                    f"exported {kind} behavior records are not supported by this exporter.",
                    path=f"modules[{module.identity}@{module.version}].exports",
                    identity=module.identity,
                    version=module.version,
                    expected="Function exports only",
                    actual=kind,
                )
            if not issubclass(declaration, Function):
                continue
            item = graph.by_loaded.get(loaded)
            if item is None:
                raise IrMissingFact(
                    "exported Function is absent from the linked graph.",
                    path=f"modules[{module.identity}@{module.version}].exports",
                    identity=loaded.identity,
                    version=loaded.version,
                )
            key = projection_key_of(loaded, "behaviorExports")
            result[key] = item
    return result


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
    params: list[dict[str, object]] = []
    for name in declaration.properties:
        hint = item.hints.get(name)
        params.append(
            {
                "name": name,
                "type": _parameter_type(item, name, hint),
            }
        )
    result = _result_type(item, getattr(declaration, "result", None))
    reads = _edge_records(item, "reads", "ObjectType")
    calls = _edge_records(item, "calls", "Function")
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


def _parameter_type(
    item: LinkedDefinition,
    name: str,
    hint: object,
) -> dict[str, object]:
    field = f"params.{name}"
    scalar = _scalar_name(hint)
    if scalar is not None:
        if _optional_reference(item, field) is not None:
            raise IrUnsupportedFact(
                "scalar Function parameter unexpectedly has a linked definition edge.",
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
        "Function parameter type has no behavior IR descriptor.",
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
    expected_kind: str,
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
            raise IrUnsupportedFact(
                "Function set edge contains a duplicate exact target.",
                path=_definition_path(item, field),
                identity=item.definition.identity,
                version=item.definition.version,
                expected="each exact target at most once",
                actual=edge_key,
            )
        seen.add(edge_key)
        records.append(record)
    return records


def _reference_record(reference: ResolvedReference, expected_kind: str) -> dict[str, str]:
    actual_kind = definition_kind(reference.target.declaration)
    key = projection_key_of(reference.target, reference.field)
    if actual_kind != expected_kind:
        raise IrWrongKind(
            "linked behavior edge has the wrong target kind.",
            path=reference.field,
            identity=key.identity,
            version=key.version,
            expected=expected_kind,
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
        raise IrMissingFact(
            "Function has ambiguous linked references for a typed field.",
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
        raise IrMissingFact(
            "Function has a missing or ambiguous linked reference for a typed field.",
            path=_definition_path(item, field),
            identity=item.definition.identity,
            version=item.definition.version,
            expected="one exact linked reference",
            actual=len(matches),
        )
    return matches[0]


def _scalar_name(value: object) -> str | None:
    for candidate, name in _FUNCTION_SCALARS:
        if value is candidate:
            return name
    return None


def _expected_reference_kinds(field: str) -> tuple[str, ...]:
    if field == "reads":
        return ("ObjectType",)
    if field == "dependency":
        return ("Composition",)
    if field == "result":
        return ("ObjectType", "Value")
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
    return f"functions[{identity}@{version}].{field}"
