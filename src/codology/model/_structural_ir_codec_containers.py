# pyright: reportUnusedFunction=false
# pyright: reportPrivateUsage=false
"""Recursive collections, typed refs, Link cardinality and exact key shapes."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Final, cast

from codology.model._structural_ir_codec_json import (
    _canonical_bytes,
    _exc_description,
    _fail,
    _recode,
)
from codology.model._structural_ir_codec_types import (
    CodecCollectionType,
    CodecKeyShape,
    CodecLinkType,
    ScalarKeyShape,
    WireRef,
    _pointer,
)
from codology.model._structural_ir_types import (
    ScalarFieldType,
    StructuralIrError,
    StructuralScalarName,
)

_REF_KEYS: Final = frozenset({"kind", "identity", "version", "key"})


def _decode_collection(field_type: CodecCollectionType, wire: object, path: str) -> object:
    from codology.model._structural_ir_codec import _decode_field_type, _encode_field_type

    if field_type.kind is None or field_type.element is None:
        _fail(
            "unsupported_descriptor",
            "collection kind and element type are required",
            path,
            "sequence or set with element type",
            "missing",
        )
    if not isinstance(wire, list):
        _fail(
            "invalid_cardinality",
            "collection wire value must be an array",
            path,
            "array",
            wire,
        )
    native_items: list[object] = []
    canonical_items: list[bytes] = []
    seen: set[bytes] = set()
    items = cast(list[object], wire)
    for index, item in enumerate(items):
        item_path = _pointer(path, index)
        try:
            native = _decode_field_type(field_type.element, item, item_path)
        except StructuralIrError as exc:
            if exc.code in ("payload_invalid", "invalid_value"):
                _recode(exc, "invalid_collection_item", _exc_description(exc))
            raise
        native_items.append(native)
        if field_type.kind == "set":
            digest = _canonical_bytes(
                _encode_field_type(field_type.element, native, item_path), item_path
            )
            if digest in seen:
                _fail(
                    "duplicate_collection_item",
                    "set contains duplicate exact wire values",
                    item_path,
                    "distinct elements",
                    item,
                )
            seen.add(digest)
            canonical_items.append(digest)
    if field_type.kind == "set":
        return tuple(item for _, item in sorted(zip(canonical_items, native_items, strict=True)))
    return tuple(native_items)


def _encode_collection(field_type: CodecCollectionType, native: object, path: str) -> list[object]:
    from codology.model._structural_ir_codec import _encode_field_type

    if field_type.kind is None or field_type.element is None:
        _fail(
            "unsupported_descriptor",
            "collection kind and element type are required",
            path,
            "sequence or set with element type",
            "missing",
        )
    if field_type.kind == "sequence":
        if not isinstance(native, (list, tuple)):
            _fail(
                "invalid_cardinality",
                "sequence native value must be an ordered list or tuple",
                path,
                "list or tuple",
                native,
            )
    elif isinstance(native, (str, bytes, Mapping)) or not isinstance(
        native, (list, tuple, set, frozenset)
    ):
        _fail(
            "invalid_cardinality",
            "set collection native value must be a list, tuple, set or frozenset",
            path,
            "list, tuple, set or frozenset",
            cast(object, native),
        )
    items = list(cast(Sequence[object], native))
    wire_items: list[object] = []
    canonical_items: list[bytes] = []
    seen: set[bytes] = set()
    for index, item in enumerate(items):
        item_path = _pointer(path, index)
        try:
            wire_item = _encode_field_type(field_type.element, item, item_path)
        except StructuralIrError as exc:
            if exc.code in ("payload_invalid", "invalid_value"):
                _recode(exc, "invalid_collection_item", _exc_description(exc))
            raise
        wire_items.append(wire_item)
        if field_type.kind == "set":
            digest = _canonical_bytes(wire_item, item_path)
            if digest in seen:
                _fail(
                    "duplicate_collection_item",
                    "set contains duplicate exact wire values",
                    item_path,
                    "distinct elements",
                    item,
                )
            seen.add(digest)
            canonical_items.append(digest)
    if field_type.kind == "set":
        return [item for _, item in sorted(zip(canonical_items, wire_items, strict=True))]
    return wire_items


def _decode_link(field_type: CodecLinkType, wire: object, path: str) -> object:
    if field_type.cardinality is None:
        _fail(
            "unsupported_descriptor", "Link cardinality is required", path, "one or many", "missing"
        )
    if field_type.cardinality == "one":
        if not isinstance(wire, Mapping):
            _fail(
                "invalid_cardinality",
                "Link with cardinality one requires one ref object",
                path,
                "ref object",
                wire,
            )
        return _decode_ref(field_type, cast(Mapping[str, object], wire), path)
    if not isinstance(wire, list):
        _fail(
            "invalid_cardinality",
            "Link with cardinality many requires an array of refs",
            path,
            "array of refs",
            wire,
        )
    native_refs: list[WireRef] = []
    canonical_items: list[bytes] = []
    seen: set[bytes] = set()
    for index, item in enumerate(cast(list[object], wire)):
        item_path = _pointer(path, index)
        native = _decode_ref(field_type, cast(Mapping[str, object], item), item_path)
        digest = _canonical_bytes(_encode_ref(field_type, native, item_path), item_path)
        if digest in seen:
            _fail(
                "duplicate_collection_item",
                "Link with cardinality many requires distinct refs",
                item_path,
                "distinct refs",
                item,
            )
        seen.add(digest)
        native_refs.append(native)
        canonical_items.append(digest)
    return tuple(ref for _, ref in sorted(zip(canonical_items, native_refs, strict=True)))


def _encode_link(field_type: CodecLinkType, native: object, path: str) -> object:
    if field_type.cardinality is None:
        _fail(
            "unsupported_descriptor", "Link cardinality is required", path, "one or many", "missing"
        )
    if field_type.cardinality == "one":
        if not isinstance(native, WireRef):
            _fail(
                "invalid_value",
                "Link with cardinality one requires a WireRef",
                path,
                "WireRef",
                native,
            )
        return _encode_ref(field_type, native, path)
    if isinstance(native, (str, bytes, Mapping)) or not isinstance(
        native, (list, tuple, set, frozenset)
    ):
        _fail(
            "invalid_cardinality",
            "Link with cardinality many requires a collection of refs",
            path,
            "collection of WireRef",
            cast(object, native),
        )
    wire_refs: list[dict[str, object]] = []
    canonical_items: list[bytes] = []
    seen: set[bytes] = set()
    for index, item in enumerate(cast(Sequence[object], native)):
        item_path = _pointer(path, index)
        if not isinstance(item, WireRef):
            _fail(
                "invalid_value",
                "Link with cardinality many requires WireRef elements",
                item_path,
                "WireRef",
                item,
            )
        wire_ref = _encode_ref(field_type, item, item_path)
        digest = _canonical_bytes(wire_ref, item_path)
        if digest in seen:
            _fail(
                "duplicate_collection_item",
                "Link with cardinality many requires distinct refs",
                item_path,
                "distinct refs",
                item,
            )
        seen.add(digest)
        wire_refs.append(wire_ref)
        canonical_items.append(digest)
    return [ref for _, ref in sorted(zip(canonical_items, wire_refs, strict=True))]


def _decode_ref(field_type: CodecLinkType, wire: object, path: str) -> WireRef:
    from codology.model._structural_ir_codec import _check_unknown

    if not isinstance(wire, Mapping):
        _fail("invalid_value", "typed ref must be a JSON object", path, "ref object", wire)
    ref = cast(Mapping[str, object], wire)
    _check_unknown(ref, _REF_KEYS, path)
    target = field_type.target
    for member, expected, code in (
        ("kind", target.kind, "wrong_ref_kind"),
        ("identity", target.identity, "wrong_ref_identity"),
        ("version", target.version, "wrong_ref_version"),
    ):
        actual = ref.get(member, "missing")
        if actual != expected:
            _fail(
                code,
                f"typed ref {member} does not match the exact target",
                _pointer(path, member),
                expected,
                actual,
            )
    if "key" not in ref:
        _fail(
            "invalid_key_shape",
            "typed ref key is required",
            f"{path}/key",
            "exact target key",
            "missing",
        )
    native_key = _decode_key(field_type.key_shape, ref["key"], f"{path}/key")
    return WireRef(target.kind, target.identity, target.version, native_key)


def _encode_ref(field_type: CodecLinkType, native: WireRef, path: str) -> dict[str, object]:
    target = field_type.target
    if (native.kind, native.identity, native.version) != (
        target.kind,
        target.identity,
        target.version,
    ):
        if native.kind != target.kind:
            _fail(
                "wrong_ref_kind",
                "native ref kind does not match the exact target",
                f"{path}/kind",
                target.kind,
                native.kind,
            )
        if native.identity != target.identity:
            _fail(
                "wrong_ref_identity",
                "native ref identity does not match the exact target",
                f"{path}/identity",
                target.identity,
                native.identity,
            )
        _fail(
            "wrong_ref_version",
            "native ref version does not match the exact target",
            f"{path}/version",
            target.version,
            native.version,
        )
    wire_key = _encode_key(field_type.key_shape, native.key, f"{path}/key")
    wire = {
        "kind": target.kind,
        "identity": target.identity,
        "version": target.version,
        "key": wire_key,
    }
    _decode_ref(field_type, wire, path)
    return wire


def _decode_key(shape: CodecKeyShape | None, wire: object, path: str) -> object:
    from codology.model._structural_ir_codec_scalars import _decode_scalar

    if shape is None:
        _fail(
            "unsupported_descriptor",
            "target key shape is required by the exact definition",
            path,
            "declared key shape",
            "missing",
        )
    if isinstance(shape, ScalarKeyShape):
        field_type = ScalarFieldType(cast(StructuralScalarName, shape.name))
        try:
            return _decode_scalar(field_type, wire, path)
        except StructuralIrError as exc:
            if exc.code in ("payload_invalid", "invalid_value"):
                _recode(exc, "invalid_value", _exc_description(exc))
            raise
    if not isinstance(wire, Mapping):
        _fail(
            "invalid_key_shape",
            "composite key must be a JSON object",
            path,
            "declared key members",
            wire,
        )
    members = cast(Mapping[str, object], wire)
    declared = {name for name, _ in shape.members}
    if set(members) != declared:
        _fail(
            "invalid_key_shape",
            "composite key members must match the exact declared shape",
            path,
            "exact key members",
            "mismatch",
        )
    native: dict[str, object] = {}
    for name, scalar_name in shape.members:
        member_path = _pointer(path, name)
        field_type = ScalarFieldType(cast(StructuralScalarName, scalar_name))
        try:
            native[name] = _decode_scalar(field_type, members[name], member_path)
        except StructuralIrError as exc:
            if exc.code in ("payload_invalid", "invalid_value"):
                _recode(exc, "invalid_value", _exc_description(exc))
            raise
    return native


def _encode_key(shape: CodecKeyShape | None, native: object, path: str) -> object:
    from codology.model._structural_ir_codec_scalars import _encode_scalar

    if shape is None:
        _fail(
            "unsupported_descriptor",
            "target key shape is required by the exact definition",
            path,
            "declared key shape",
            "missing",
        )
    if isinstance(shape, ScalarKeyShape):
        field_type = ScalarFieldType(cast(StructuralScalarName, shape.name))
        try:
            return _encode_scalar(field_type, native, path)
        except StructuralIrError as exc:
            if exc.code in ("payload_invalid", "invalid_value"):
                _recode(exc, "invalid_value", _exc_description(exc))
            raise
    if not isinstance(native, Mapping):
        _fail(
            "invalid_key_shape",
            "composite key must be a native mapping",
            path,
            "declared key members",
            native,
        )
    members = cast(Mapping[str, object], native)
    declared = {name for name, _ in shape.members}
    if set(members) != declared:
        _fail(
            "invalid_key_shape",
            "composite key members must match the exact declared shape",
            path,
            "exact key members",
            "mismatch",
        )
    wire: dict[str, object] = {}
    for name, scalar_name in shape.members:
        member_path = _pointer(path, name)
        field_type = ScalarFieldType(cast(StructuralScalarName, scalar_name))
        try:
            wire[name] = _encode_scalar(field_type, members[name], member_path)
        except StructuralIrError as exc:
            if exc.code in ("payload_invalid", "invalid_value"):
                _recode(exc, "invalid_value", _exc_description(exc))
            raise
    return wire
