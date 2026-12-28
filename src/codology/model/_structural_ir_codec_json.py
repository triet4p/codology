# pyright: reportUnusedFunction=false
# pyright: reportPrivateUsage=false
"""Unique-JSON parsing, canonical wire bytes and diagnostics for the payload codec."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Final, Never, cast

from codology.model._structural_ir_codec_types import _pointer
from codology.model._structural_ir_types import StructuralIrError

_WS: Final = " \t\r\n"
_SURROGATE: Final = re.compile("[\ud800-\udfff]")
_SIMPLE_ESCAPES: Final = {
    '"': '\\"',
    "\\": "\\\\",
    "\b": "\\b",
    "\f": "\\f",
    "\n": "\\n",
    "\r": "\\r",
    "\t": "\\t",
}


def _canonical_bytes(wire: object, path: str = "") -> bytes:
    return _canonical_text(wire, path).encode("utf-8")


def _canonical_string(wire: str, path: str) -> str:
    """Escape from decoded characters, preserving exact values and lower control hex."""
    if _SURROGATE.search(wire) is not None:
        _fail(
            "invalid_value",
            "string contains invalid Unicode",
            path,
            "well-formed Unicode string",
            wire,
        )
    parts = ['"']
    for ch in wire:
        escaped = _SIMPLE_ESCAPES.get(ch)
        if escaped is not None:
            parts.append(escaped)
        elif ord(ch) < 0x20:
            parts.append(f"\\u{ord(ch):04x}")
        else:
            parts.append(ch)
    parts.append('"')
    return "".join(parts)


def _canonical_text(wire: object, path: str = "") -> str:
    if wire is None:
        return "null"
    if wire is True:
        return "true"
    if wire is False:
        return "false"
    if isinstance(wire, str):
        return _canonical_string(wire, path)
    if isinstance(wire, int):
        return str(wire)
    if isinstance(wire, float):
        return json.dumps(wire, allow_nan=False)
    if isinstance(wire, Mapping):
        mapping = cast(Mapping[str, object], wire)
        items: list[tuple[str, object]] = sorted(
            mapping.items(), key=lambda pair: pair[0].encode("utf-16-be")
        )
        return (
            "{"
            + ",".join(
                f"{_canonical_text(key, path)}:{_canonical_text(value, _pointer(path, key))}"
                for key, value in items
            )
            + "}"
        )
    if isinstance(wire, (list, tuple)):
        sequence = cast(Sequence[object], wire)
        return (
            "["
            + ",".join(
                _canonical_text(item, _pointer(path, index)) for index, item in enumerate(sequence)
            )
            + "]"
        )
    _fail("invalid_value", "value has no canonical wire form", path, "JSON-safe value", wire)


def _loads_unique(payload: str | bytes) -> object:
    text = payload.decode("utf-8") if isinstance(payload, bytes) else payload
    decoder = json.JSONDecoder()
    pos = _skip_ws(text, 0)
    if pos >= len(text):
        _fail("invalid_json", "JSON input is empty", "", "single JSON value", "empty input")
    value, end = _parse_at(text, pos, "", decoder, 0)
    if _skip_ws(text, end) != len(text):
        _fail(
            "invalid_json",
            "trailing content after JSON value",
            "",
            "single JSON value",
            "trailing content",
        )
    return value


def _skip_ws(text: str, pos: int) -> int:
    while pos < len(text) and text[pos] in _WS:
        pos += 1
    return pos


def _parse_at(
    text: str, pos: int, path: str, decoder: json.JSONDecoder, depth: int
) -> tuple[object, int]:
    if depth > 1024:
        _fail(
            "invalid_json",
            "JSON nesting exceeds the supported bound",
            path,
            "at most 1024 levels",
            "deeper",
        )
    if pos >= len(text):
        _fail(
            "invalid_json",
            "unexpected end of JSON input",
            path,
            "complete JSON value",
            "end of input",
        )
    char = text[pos]
    if char == "{":
        pos = _skip_ws(text, pos + 1)
        result: dict[str, object] = {}
        seen: set[str] = set()
        if pos < len(text) and text[pos] == "}":
            return result, pos + 1
        while True:
            try:
                key, key_end = decoder.raw_decode(text, pos)
            except json.JSONDecodeError as exc:
                _fail(
                    "invalid_json", "malformed JSON object member", path, "string member", exc.msg
                )
            if type(key) is not str:
                _fail(
                    "invalid_json",
                    "object member must be a string",
                    path,
                    "string member",
                    key,
                )
            if _SURROGATE.search(key) is not None:
                _fail(
                    "invalid_json",
                    "JSON string contains invalid Unicode",
                    path,
                    "well-formed Unicode string",
                    key,
                )
            key_text = key
            child_path = _pointer(path, key_text)
            pos = _skip_ws(text, key_end)
            if pos >= len(text) or text[pos] != ":":
                _fail(
                    "invalid_json",
                    "expected colon after object member",
                    child_path,
                    "':'",
                    "unexpected token",
                )
            if key_text in seen:
                _fail(
                    "duplicate_json_member",
                    "duplicate JSON object member",
                    child_path,
                    "unique member",
                    key_text,
                )
            seen.add(key_text)
            child, pos = _parse_at(text, _skip_ws(text, pos + 1), child_path, decoder, depth + 1)
            result[key_text] = child
            pos = _skip_ws(text, pos)
            if pos >= len(text):
                _fail("invalid_json", "unterminated JSON object", path, "'}'", "end of input")
            if text[pos] == "}":
                return result, pos + 1
            if text[pos] != ",":
                _fail("invalid_json", "expected ',' or '}'", path, "',' or '}'", "unexpected token")
            pos = _skip_ws(text, pos + 1)
    if char == "[":
        pos = _skip_ws(text, pos + 1)
        items: list[object] = []
        if pos < len(text) and text[pos] == "]":
            return items, pos + 1
        while True:
            item_path = _pointer(path, len(items))
            item, pos = _parse_at(text, pos, item_path, decoder, depth + 1)
            items.append(item)
            pos = _skip_ws(text, pos)
            if pos >= len(text):
                _fail("invalid_json", "unterminated JSON array", path, "']'", "end of input")
            if text[pos] == "]":
                return items, pos + 1
            if text[pos] != ",":
                _fail("invalid_json", "expected ',' or ']'", path, "',' or ']'", "unexpected token")
            pos = _skip_ws(text, pos + 1)
    try:
        scalar, end = decoder.raw_decode(text, pos)
    except json.JSONDecodeError as exc:
        _fail("invalid_json", "malformed JSON value", path, "valid JSON value", exc.msg)
    if isinstance(scalar, str) and _SURROGATE.search(scalar) is not None:
        _fail(
            "invalid_json",
            "JSON string contains invalid Unicode",
            path,
            "well-formed Unicode string",
            scalar,
        )
    return scalar, end


def _safe_actual(value: object) -> str:
    """Describe only the rejected value's type; never embed input data."""
    return type(value).__name__


def _exc_description(exc: StructuralIrError) -> str:
    """Return the concise reason from a scalar validation diagnostic."""
    prefix = f"{exc.code} at JSON Pointer {exc.path!r}: "
    detail = str(exc)
    return detail[len(prefix) :] if detail.startswith(prefix) else "value violates its exact domain"


def _recode(exc: StructuralIrError, code: str, message: str) -> Never:
    """Re-emit an already sanitized diagnostic under another code."""
    raise StructuralIrError(
        code,
        message,
        path=exc.path,
        expected=exc.expected,
        actual=exc.actual,
    )


def _fail(
    code: str,
    message: str,
    path: str,
    expected: object,
    actual: object,
) -> Never:
    raise StructuralIrError(
        code,
        message,
        path=path,
        expected=expected,
        actual=_safe_actual(actual),
    )
