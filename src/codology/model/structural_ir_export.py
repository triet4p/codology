"""Project linked declarations into complete structural IR v2 documents."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from math import isfinite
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

    Canonical documents use strings, booleans, finite floating-point values,
    arrays, and objects. Object properties are ordered by
    UTF-16 code units as required by JCS; semantic set arrays are already sorted
    by their profile keys during projection.
    """
    normalized = _canonical_value(document, "$")
    try:
        return _canonical_json(normalized).encode("utf-8")
    except (UnicodeEncodeError, ValueError) as error:
        raise IrNonCanonicalValue(
            "document contains a value without a byte-exact canonical JSON form.",
            path="$",
            expected="valid UTF-8 JSON structural facts",
            actual=type(error).__name__,
        ) from error


def _canonical_json(value: object) -> str:
    if value is None:
        return "null"
    if type(value) is bool:
        return "true" if value else "false"
    if type(value) is int:
        return str(value)
    if type(value) is float:
        return _jcs_float(value)
    if type(value) is str:
        return json.dumps(value, ensure_ascii=False)
    if type(value) is list:
        return "[" + ",".join(
            _canonical_json(child) for child in cast(list[object], value)
        ) + "]"
    if isinstance(value, Mapping):
        entries = cast(Mapping[str, object], value).items()
        return "{" + ",".join(
            f"{json.dumps(key, ensure_ascii=False)}:{_canonical_json(child)}"
            for key, child in entries
        ) + "}"
    raise TypeError("normalized canonical JSON value has an unsupported type.")


def _jcs_float(value: float) -> str:
    if value == 0.0:
        return "0"

    sign = "-" if value < 0 else ""
    source = repr(abs(value)).lower()
    mantissa, has_exponent, exponent_text = source.partition("e")
    exponent = int(exponent_text) if has_exponent else 0
    integer, _, fraction = mantissa.partition(".")
    digits = integer + fraction
    decimal_point = len(integer) + exponent
    leading_zeros = len(digits) - len(digits.lstrip("0"))
    digits = digits[leading_zeros:].rstrip("0")
    decimal_point -= leading_zeros
    digit_count = len(digits)

    if digit_count <= decimal_point <= 21:
        number = digits + ("0" * (decimal_point - digit_count))
    elif 0 < decimal_point <= 21:
        number = digits[:decimal_point] + "." + digits[decimal_point:]
    elif -6 < decimal_point <= 0:
        number = "0." + ("0" * -decimal_point) + digits
    else:
        scientific_exponent = decimal_point - 1
        significand = digits[0]
        if digit_count > 1:
            significand += "." + digits[1:]
        exponent_text = (
            f"+{scientific_exponent}" if scientific_exponent >= 0 else str(scientific_exponent)
        )
        number = f"{significand}e{exponent_text}"
    return sign + number


def _canonical_value(value: object, path: str) -> object:
    if value is None or type(value) is bool or type(value) is str:
        if type(value) is str:
            _ensure_utf8(value, path)
        return value
    if type(value) is float:
        if not isfinite(value):
            raise IrNonCanonicalValue(
                "floating-point value is not finite.",
                path=path,
                expected="finite float",
                actual="non-finite float",
            )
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
        expected="None, bool, finite float, safe int, str, list or string-keyed Mapping",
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
