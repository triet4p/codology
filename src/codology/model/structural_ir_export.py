"""Project linked declarations into complete structural IR v2 documents."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from typing import Final, cast

from codology.model.ir import IrNonCanonicalValue
from codology.model.linking import LinkedDeclarations
from codology.model.module_projection import project_module_boundaries
from codology.model.object_projection import project_object_values
from codology.model.snapshot import DefinitionKey

IR_FORMAT_V2: Final = "codology.ir.minimal/2"
_MAX_SAFE_INTEGER: Final = 2**53 - 1


def project_structural_ir(
    linked: LinkedDeclarations,
    roots: Iterable[DefinitionKey],
) -> dict[str, object]:
    """Project selected roots and their complete structural dependency closure.

    The definition projection collects exact Links, Interface and Composition
    edges, and named Value references. Module exports are then projected over
    those same definitions, including Values reached through fields.
    """
    if not isinstance(cast(object, linked), LinkedDeclarations):
        raise TypeError("project_structural_ir() expects LinkedDeclarations produced by link().")

    root_keys = tuple(roots)
    definitions = project_object_values(linked, root_keys)
    definition_keys = tuple(
        DefinitionKey(cast(str, record["identity"]), cast(str, record["version"]))
        for section in ("objectTypes", "values", "interfaces", "compositions")
        for record in definitions[section]
    )
    modules = project_module_boundaries(
        linked,
        root_keys,
        additional_definitions=definition_keys,
    )
    return {"irFormat": IR_FORMAT_V2, "modules": modules, **definitions}


def canonical_structural_ir_bytes(document: Mapping[str, object]) -> bytes:
    """Encode a projected structural document as compact canonical UTF-8 JSON.

    Structural IR facts emitted from declarations use strings, booleans, arrays,
    and objects (never floating-point values). Object properties are ordered by
    UTF-16 code units as required by JCS; semantic set arrays are already sorted
    by their profile keys during projection.
    """
    normalized = _canonical_value(document, "$")
    try:
        return json.dumps(
            normalized,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")
    except (UnicodeEncodeError, ValueError) as error:
        raise IrNonCanonicalValue(
            "document contains a value without a byte-exact canonical JSON form.",
            path="$",
            expected="valid UTF-8 JSON structural facts",
            actual=type(error).__name__,
        ) from error


def _canonical_value(value: object, path: str) -> object:
    if value is None or type(value) is bool or type(value) is str:
        if type(value) is str:
            _ensure_utf8(value, path)
        return value
    if type(value) is int:
        if abs(value) > _MAX_SAFE_INTEGER:
            raise IrNonCanonicalValue(
                "integer is outside the exact JCS-safe range.",
                path=path,
                expected=f"integer magnitude at most {_MAX_SAFE_INTEGER}",
                actual=value,
            )
        return value
    if isinstance(value, Mapping):
        members = cast(Mapping[object, object], value)
        entries: list[tuple[str, object]] = []
        seen: set[str] = set()
        for key in members:
            if type(key) is not str:
                raise IrNonCanonicalValue(
                    "object key is not a string; canonical structural IR requires string keys.",
                    path=path,
                    expected="str object property",
                    actual=type(key).__name__,
                )
            text_key = key
            _ensure_utf8(text_key, f"{path}.{text_key}")
            if text_key in seen:
                raise IrNonCanonicalValue(
                    "object property is repeated.",
                    path=f"{path}.{text_key}",
                    expected="unique object property",
                    actual=text_key,
                )
            seen.add(text_key)
            entries.append((text_key, members[key]))
        entries.sort(key=lambda entry: entry[0].encode("utf-16-be"))
        return {key: _canonical_value(child, f"{path}.{key}") for key, child in entries}
    if type(value) is list:
        return [
            _canonical_value(child, f"{path}[{index}]")
            for index, child in enumerate(cast(list[object], value))
        ]
    raise IrNonCanonicalValue(
        "value has no byte-exact canonical JSON form.",
        path=path,
        expected="None, bool, safe int, str, list or string-keyed Mapping",
        actual=type(value).__name__,
    )


def _ensure_utf8(value: str, path: str) -> None:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as error:
        raise IrNonCanonicalValue(
            "text contains an unpaired Unicode surrogate.",
            path=path,
            expected="Unicode scalar values",
            actual=value,
        ) from error


__all__ = ["IR_FORMAT_V2", "canonical_structural_ir_bytes", "project_structural_ir"]
