"""Strict decoding and exact-graph validation for behavior IR `/1`."""

# pyright: reportPrivateUsage=false
from __future__ import annotations

from types import MappingProxyType
from typing import Final, Literal, cast

from codology.model._behavior_ir_approval import parse_approval as _approval
from codology.model._behavior_ir_types import (
    ActionDefinition,
    BehaviorDefinition,
    BehaviorIrDocument,
    BehaviorKind,
    BehaviorParameter,
    BehaviorReference,
    BehaviorReferenceType,
    BehaviorScalarType,
    BehaviorTypeDescriptor,
    EffectDefinition,
    FunctionDefinition,
)
from codology.model._behavior_ir_validation import (
    array as _array,
)
from codology.model._behavior_ir_validation import (
    invalid as _invalid,
)
from codology.model._behavior_ir_validation import (
    object_record as _object,
)
from codology.model._behavior_ir_validation import (
    record_header as _record_header,
)
from codology.model._behavior_ir_validation import (
    string as _string,
)
from codology.model._behavior_ir_validation import (
    string_sequence as _string_sequence,
)
from codology.model._behavior_ir_validation import (
    validate_catalog as _validate_catalog,
)
from codology.model._structural_ir_parser import _read_structural_ir_with_root
from codology.model._structural_ir_types import (
    ScalarName,
    StructuralIrDocument,
    StructuralReference,
    _fail,
    _pointer,
)

_EXTENSION: Final = "org.codology.behavior/1"
_BEHAVIOR_PREFIX: Final = "org.codology.behavior/"
_BEHAVIOR_KINDS: Final = frozenset({"Action", "Effect", "Function"})

_SCALAR_NAMES: Final = frozenset({"bool", "bytes", "float", "int", "str"})


def read_behavior_ir(payload: str | bytes) -> BehaviorIrDocument:
    """Read a complete behavior `/1` catalog and validate every exact edge.

    The structural reader runs first. No catalog is returned unless the whole
    behavior extension, its owners, descriptors, expressions, and references
    are valid. No declaration module or handler is imported or executed.
    """
    structural, root = _read_structural_ir_with_root(payload)
    raw_extensions = root.get("extensions", {})
    if not isinstance(raw_extensions, dict):
        _invalid(
            "extensions must be an object.", "/extensions", "object", type(raw_extensions).__name__
        )
    extensions = cast(dict[str, object], raw_extensions)
    unsupported = sorted(
        key for key in extensions if key.startswith(_BEHAVIOR_PREFIX) and key != _EXTENSION
    )
    if unsupported:
        key = unsupported[0]
        _fail(
            "unsupported_behavior_extension",
            "the behavior reader accepts only the exact `/1` extension.",
            path=_pointer("/extensions", key),
            expected=_EXTENSION,
            actual=key,
        )
    if _EXTENSION not in extensions:
        _fail(
            "behavior_extension_missing",
            "a behavior-aware read requires the exact behavior `/1` extension.",
            path="/extensions",
            expected=_EXTENSION,
            actual="missing",
        )

    extension_path = _pointer("/extensions", _EXTENSION)
    extension = _object(
        extensions[_EXTENSION],
        path=extension_path,
        required=frozenset({"behaviorExports", "functions", "actions", "effects"}),
        description="behavior extension",
    )
    exports = _parse_behavior_exports(
        extension["behaviorExports"], _pointer(extension_path, "behaviorExports")
    )
    functions = _parse_functions(extension["functions"], _pointer(extension_path, "functions"))
    actions = _parse_actions(extension["actions"], _pointer(extension_path, "actions"), structural)
    effects = _parse_effects(extension["effects"], _pointer(extension_path, "effects"))
    records: dict[BehaviorReference, BehaviorDefinition] = {
        record.key: record for record in (*functions, *actions, *effects)
    }
    _validate_catalog(structural, exports, functions, actions, effects, records)
    return BehaviorIrDocument(
        structural=structural,
        behavior_exports=exports,
        functions=functions,
        actions=actions,
        effects=effects,
        _records=MappingProxyType(records),
    )


def _parse_behavior_exports(raw: object, path: str) -> tuple[BehaviorReference, ...]:
    values = _array(raw, path, "behaviorExports")
    refs: list[BehaviorReference] = []
    seen: set[BehaviorReference] = set()
    for index, value in enumerate(values):
        item_path = _pointer(path, index)
        ref = _behavior_reference(value, item_path, _BEHAVIOR_KINDS)
        if ref in seen:
            _fail(
                "duplicate_behavior_reference",
                "behaviorExports is a set and cannot contain duplicate references.",
                path=item_path,
                kind=ref.kind,
                identity=ref.identity,
                version=ref.version,
                expected="unique exact behavior reference",
                actual=ref,
            )
        seen.add(ref)
        refs.append(ref)
    return tuple(sorted(refs, key=lambda ref: ref.key))


def _parse_functions(raw: object, path: str) -> tuple[FunctionDefinition, ...]:
    values = _array(raw, path, "functions")
    records: list[FunctionDefinition] = []
    seen: set[BehaviorReference] = set()
    required = frozenset(
        {
            "identity",
            "version",
            "kind",
            "owner",
            "params",
            "result",
            "reads",
            "calls",
            "permission",
            "dependency",
        }
    )
    for index, raw_record in enumerate(values):
        record_path = _pointer(path, index)
        record = _object(raw_record, path=record_path, required=required, description="Function")
        identity, version, owner = _record_header(record, record_path, "Function")
        params = _parameters(record["params"], _pointer(record_path, "params"))
        result = _descriptor(
            record["result"],
            _pointer(record_path, "result"),
            frozenset({"scalar", "valueRef", "objectType"}),
        )
        reads = _structural_set(
            record["reads"], _pointer(record_path, "reads"), frozenset({"ObjectType"})
        )
        calls = _behavior_set(
            record["calls"], _pointer(record_path, "calls"), frozenset({"Action", "Function"})
        )
        permission = _string(record["permission"], _pointer(record_path, "permission"))
        dependency_raw = record["dependency"]
        dependency = (
            None
            if dependency_raw is None
            else _structural_reference(
                dependency_raw, _pointer(record_path, "dependency"), frozenset({"Composition"})
            )
        )
        result_record = FunctionDefinition(
            identity=identity,
            version=version,
            owner=owner,
            params=params,
            result=result,
            reads=reads,
            calls=calls,
            permission=permission,
            dependency=dependency,
            _path=record_path,
        )
        _unique_record(result_record.key, seen, record_path)
        records.append(result_record)
    return tuple(sorted(records, key=lambda item: (item.identity, item.version)))


def _parse_actions(
    raw: object, path: str, document: StructuralIrDocument
) -> tuple[ActionDefinition, ...]:
    values = _array(raw, path, "actions")
    records: list[ActionDefinition] = []
    seen: set[BehaviorReference] = set()
    required = frozenset(
        {
            "identity",
            "version",
            "kind",
            "owner",
            "params",
            "reads",
            "writes",
            "calls",
            "permission",
            "commitRequirement",
            "approval",
            "effects",
        }
    )
    for index, raw_record in enumerate(values):
        record_path = _pointer(path, index)
        record = _object(raw_record, path=record_path, required=required, description="Action")
        identity, version, owner = _record_header(record, record_path, "Action")
        params = _parameters(record["params"], _pointer(record_path, "params"))
        reads = _structural_set(
            record["reads"], _pointer(record_path, "reads"), frozenset({"ObjectType"})
        )
        writes = _structural_set(
            record["writes"], _pointer(record_path, "writes"), frozenset({"ObjectType"})
        )
        calls = _behavior_set(
            record["calls"], _pointer(record_path, "calls"), frozenset({"Action", "Function"})
        )
        permission = _string(record["permission"], _pointer(record_path, "permission"))
        commit_raw = record["commitRequirement"]
        if commit_raw is not None and commit_raw != "ATOMIC":
            _fail(
                "invalid_behavior_value",
                "commitRequirement must be `ATOMIC` or explicit null.",
                path=_pointer(record_path, "commitRequirement"),
                kind="Action",
                identity=identity,
                version=version,
                owner=owner,
                expected=("ATOMIC", None),
                actual=commit_raw,
            )
        approval_raw = record["approval"]
        approval = (
            None
            if approval_raw is None
            else _approval(
                approval_raw,
                _pointer(record_path, "approval"),
                params,
                document,
                identity,
                version,
                owner,
            )
        )
        effects = _behavior_set(
            record["effects"], _pointer(record_path, "effects"), frozenset({"Effect"})
        )
        commit_requirement: LiteralCommit = None if commit_raw is None else "ATOMIC"
        result_record = ActionDefinition(
            identity=identity,
            version=version,
            owner=owner,
            params=params,
            reads=reads,
            writes=writes,
            calls=calls,
            permission=permission,
            commit_requirement=commit_requirement,
            approval=approval,
            effects=effects,
            _path=record_path,
        )
        _unique_record(result_record.key, seen, record_path)
        records.append(result_record)
    return tuple(sorted(records, key=lambda item: (item.identity, item.version)))


def _parse_effects(raw: object, path: str) -> tuple[EffectDefinition, ...]:
    values = _array(raw, path, "effects")
    records: list[EffectDefinition] = []
    seen: set[BehaviorReference] = set()
    required = frozenset({"identity", "version", "kind", "owner", "payload", "dedupKey"})
    for index, raw_record in enumerate(values):
        record_path = _pointer(path, index)
        record = _object(raw_record, path=record_path, required=required, description="Effect")
        identity, version, owner = _record_header(record, record_path, "Effect")
        payload = _structural_reference(
            record["payload"], _pointer(record_path, "payload"), frozenset({"Value"})
        )
        dedup_key = _string_sequence(record["dedupKey"], _pointer(record_path, "dedupKey"))
        result_record = EffectDefinition(
            identity=identity,
            version=version,
            owner=owner,
            payload=payload,
            dedup_key=dedup_key,
            _path=record_path,
        )
        _unique_record(result_record.key, seen, record_path)
        records.append(result_record)
    return tuple(sorted(records, key=lambda item: (item.identity, item.version)))


def _parameters(raw: object, path: str) -> tuple[BehaviorParameter, ...]:
    values = _array(raw, path, "params")
    params: list[BehaviorParameter] = []
    seen: set[str] = set()
    for index, raw_param in enumerate(values):
        param_path = _pointer(path, index)
        item = _object(
            raw_param,
            path=param_path,
            required=frozenset({"name", "type"}),
            description="behavior parameter",
        )
        name = _string(item["name"], _pointer(param_path, "name"))
        if name in seen:
            _fail(
                "duplicate_parameter",
                "parameter names must be unique within a signature.",
                path=_pointer(param_path, "name"),
                expected="unique parameter name",
                actual=name,
            )
        seen.add(name)
        descriptor = _descriptor(
            item["type"],
            _pointer(param_path, "type"),
            frozenset({"scalar", "valueRef", "objectRef"}),
        )
        params.append(BehaviorParameter(name, descriptor))
    return tuple(params)


def _descriptor(raw: object, path: str, allowed: frozenset[str]) -> BehaviorTypeDescriptor:
    if not isinstance(raw, dict):
        _invalid("behavior type descriptor must be an object.", path, "object", type(raw).__name__)
    raw_item = cast(dict[str, object], raw)
    item = _object(
        raw_item,
        path=path,
        required=frozenset({"kind", "name"})
        if raw_item.get("kind") == "scalar"
        else frozenset({"kind", "target"}),
        description="behavior type descriptor",
    )
    kind = item["kind"]
    if not isinstance(kind, str) or kind not in allowed:
        _fail(
            "unsupported_behavior_descriptor",
            "the descriptor kind is not supported in this position.",
            path=_pointer(path, "kind"),
            expected=tuple(sorted(allowed)),
            actual=kind,
        )
    if kind == "scalar":
        name = item["name"]
        if not isinstance(name, str) or name not in _SCALAR_NAMES:
            _fail(
                "unsupported_scalar_type",
                "the scalar descriptor has an unknown name.",
                path=_pointer(path, "name"),
                expected=tuple(sorted(_SCALAR_NAMES)),
                actual=name,
            )
        return BehaviorScalarType(cast(ScalarName, name))
    target_kind = {"valueRef": "Value", "objectRef": "ObjectType", "objectType": "ObjectType"}[kind]
    target = _structural_reference(
        item["target"], _pointer(path, "target"), frozenset({target_kind})
    )
    return BehaviorReferenceType(cast(ReferenceDescriptorKind, kind), target)


def _structural_reference(
    raw: object, path: str, allowed_kinds: frozenset[str]
) -> StructuralReference:
    item = _object(
        raw,
        path=path,
        required=frozenset({"kind", "identity", "version"}),
        description="structural reference",
    )
    kind = item["kind"]
    if not isinstance(kind, str) or kind not in allowed_kinds:
        _fail(
            "invalid_reference_kind",
            "the structural reference kind is not allowed for this edge.",
            path=_pointer(path, "kind"),
            expected=tuple(sorted(allowed_kinds)),
            actual=kind,
        )
    return StructuralReference(
        cast(StructuralKind, kind),
        _string(item["identity"], _pointer(path, "identity")),
        _string(item["version"], _pointer(path, "version")),
    )


def _behavior_reference(raw: object, path: str, allowed_kinds: frozenset[str]) -> BehaviorReference:
    item = _object(
        raw,
        path=path,
        required=frozenset({"kind", "identity", "version"}),
        description="behavior reference",
    )
    kind = item["kind"]
    if not isinstance(kind, str) or kind not in allowed_kinds:
        _fail(
            "invalid_reference_kind",
            "the behavior reference kind is not allowed for this edge.",
            path=_pointer(path, "kind"),
            expected=tuple(sorted(allowed_kinds)),
            actual=kind,
        )
    return BehaviorReference(
        cast(BehaviorKind, kind),
        _string(item["identity"], _pointer(path, "identity")),
        _string(item["version"], _pointer(path, "version")),
    )


def _structural_set(
    raw: object, path: str, allowed_kinds: frozenset[str]
) -> tuple[StructuralReference, ...]:
    values = _array(raw, path, "structural set")
    refs: list[StructuralReference] = []
    seen: set[StructuralReference] = set()
    for index, value in enumerate(values):
        item_path = _pointer(path, index)
        ref = _structural_reference(value, item_path, allowed_kinds)
        if ref in seen:
            _fail(
                "duplicate_behavior_reference",
                "behavior edge arrays are sets and cannot contain duplicate references.",
                path=item_path,
                kind=ref.kind,
                identity=ref.identity,
                version=ref.version,
                expected="unique exact reference",
                actual=ref,
            )
        seen.add(ref)
        refs.append(ref)
    return tuple(sorted(refs, key=lambda ref: (ref.kind, ref.identity, ref.version)))


def _behavior_set(
    raw: object, path: str, allowed_kinds: frozenset[str]
) -> tuple[BehaviorReference, ...]:
    values = _array(raw, path, "behavior set")
    refs: list[BehaviorReference] = []
    seen: set[BehaviorReference] = set()
    for index, value in enumerate(values):
        item_path = _pointer(path, index)
        ref = _behavior_reference(value, item_path, allowed_kinds)
        if ref in seen:
            _fail(
                "duplicate_behavior_reference",
                "behavior edge arrays are sets and cannot contain duplicate references.",
                path=item_path,
                kind=ref.kind,
                identity=ref.identity,
                version=ref.version,
                expected="unique exact reference",
                actual=ref,
            )
        seen.add(ref)
        refs.append(ref)
    return tuple(sorted(refs, key=lambda ref: ref.key))


def _unique_record(ref: BehaviorReference, seen: set[BehaviorReference], path: str) -> None:
    if ref in seen:
        _fail(
            "duplicate_behavior_definition",
            "behavior definition arrays are sets and cannot contain duplicate records.",
            path=path,
            kind=ref.kind,
            identity=ref.identity,
            version=ref.version,
            expected="unique definition key",
            actual=ref,
        )
    seen.add(ref)


# Local type aliases keep the casts narrow while retaining the public schema literals.
type LiteralCommit = Literal["ATOMIC"] | None
type ReferenceDescriptorKind = Literal["valueRef", "objectRef", "objectType"]
type StructuralKind = Literal["Composition", "ObjectType", "Value"]
