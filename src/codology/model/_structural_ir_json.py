"""Strict UTF-8 JSON object handling for structural IR v2."""

# The parser uses these private helpers across a sibling module boundary.
# pyright: reportPrivateUsage=false
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from typing import Literal, cast

from codology.model._structural_ir_types import _fail, _pointer

_MAX_JSON_CONTAINER_DEPTH = 1024
_JSON_NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")


@dataclass(slots=True)
class _JsonPath:
    parent: _JsonPath | None
    segment: str


@dataclass(slots=True)
class _JsonScanFrame:
    kind: Literal["array", "object"]
    path: _JsonPath | None
    state: str
    key: str | None = None
    index: int = 0


def _read_json_string(source: str, start: int) -> tuple[str, int] | None:
    offset = start + 1
    while offset < len(source):
        character = source[offset]
        if character == '"':
            end = offset + 1
            try:
                value = json.loads(source[start:end])
            except json.JSONDecodeError:
                return None
            return cast(str, value), end
        if ord(character) < 0x20:
            return None
        offset += 2 if character == "\\" else 1
    return None


class _JsonObject(dict[str, object]):
    def __init__(self, pairs: list[tuple[str, object]]) -> None:
        super().__init__()
        self.duplicates: list[str] = []
        for key, value in pairs:
            if key in self:
                self.duplicates.append(key)
            self[key] = value


def _json_object(pairs: list[tuple[str, object]]) -> _JsonObject:
    return _JsonObject(pairs)


def _decode_constant(value: str) -> float:
    if value == "NaN":
        return math.nan
    return -math.inf if value.startswith("-") else math.inf


def _first_excess_json_container(source: str) -> tuple[str, int] | None:
    """Locate the first excessive container with a bounded, iterative JSON scan."""
    offset = 0
    frames: list[_JsonScanFrame] = []
    root_done = False
    source_length = len(source)

    while True:
        while offset < source_length and source[offset] in " \t\n\r":
            offset += 1
        if not frames:
            if root_done:
                return None
            value_path = None
        else:
            frame = frames[-1]
            character = source[offset] if offset < source_length else ""
            if frame.kind == "object" and frame.state in {"key-or-end", "key"}:
                if frame.state == "key-or-end" and character == "}":
                    offset += 1
                    frames.pop()
                    if not frames:
                        root_done = True
                    continue
                if character != '"':
                    return None
                scanned = _read_json_string(source, offset)
                if scanned is None:
                    return None
                frame.key, offset = scanned
                frame.state = "colon"
                continue
            if frame.kind == "array" and frame.state == "value-or-end" and character == "]":
                offset += 1
                frames.pop()
                if not frames:
                    root_done = True
                continue
            if frame.kind == "object" and frame.state == "colon":
                if character != ":":
                    return None
                offset += 1
                frame.state = "object-value"
                continue
            if frame.state == "after-value":
                closing = "}" if frame.kind == "object" else "]"
                if character == ",":
                    offset += 1
                    frame.state = "key" if frame.kind == "object" else "value"
                    continue
                if character == closing:
                    offset += 1
                    frames.pop()
                    if not frames:
                        root_done = True
                    continue
                return None
            if frame.kind == "object" and frame.state == "object-value":
                if frame.key is None:
                    return None
                value_path = _JsonPath(frame.path, frame.key)
                frame.state = "after-value"
            elif frame.kind == "array" and frame.state in {"value-or-end", "value"}:
                value_path = _JsonPath(frame.path, str(frame.index))
                frame.index += 1
                frame.state = "after-value"
            else:
                return None

        if offset >= source_length:
            return None
        character = source[offset]
        if character in "[{":
            depth = len(frames) + 1
            if depth > _MAX_JSON_CONTAINER_DEPTH:
                segments: list[str] = []
                node = value_path
                while node is not None:
                    segments.append(node.segment)
                    node = node.parent
                path = ""
                for segment in reversed(segments):
                    path = _pointer(path, segment)
                return path, depth
            offset += 1
            frame_path = value_path
            frames.append(
                _JsonScanFrame(
                    "array" if character == "[" else "object",
                    frame_path,
                    "value-or-end" if character == "[" else "key-or-end",
                )
            )
            continue
        if character == '"':
            scanned = _read_json_string(source, offset)
            if scanned is None:
                return None
            _, offset = scanned
        elif source.startswith("true", offset):
            offset += 4
        elif source.startswith("false", offset):
            offset += 5
        elif source.startswith("null", offset):
            offset += 4
        elif source.startswith("NaN", offset):
            offset += 3
        elif source.startswith("Infinity", offset):
            offset += 8
        elif source.startswith("-Infinity", offset):
            offset += 9
        else:
            number = _JSON_NUMBER.match(source, offset)
            if number is None:
                return None
            offset = number.end()
        if not frames:
            root_done = True


def _validate_json_tree(root: object) -> None:
    pending: list[tuple[object, str, int]] = [(root, "", 0)]
    while pending:
        value, path, depth = pending.pop()
        if isinstance(value, dict):
            depth += 1
            if depth > _MAX_JSON_CONTAINER_DEPTH:
                _fail(
                    "invalid_json",
                    "JSON nesting exceeds the supported depth",
                    path=path,
                    expected=f"at most {_MAX_JSON_CONTAINER_DEPTH} JSON container levels",
                    actual=str(depth),
                )
            if isinstance(value, _JsonObject) and value.duplicates:
                duplicate = value.duplicates[0]
                _fail(
                    "invalid_json",
                    "JSON object properties must not be repeated.",
                    path=_pointer(path, duplicate),
                    actual="str",
                )
            items = list(cast(dict[str, object], value).items())
            for key, child in reversed(items):
                if not _valid_unicode(key):
                    _fail(
                        "invalid_json",
                        "JSON object property contains an unpaired Unicode surrogate.",
                        path=_pointer(path, key),
                        actual="str",
                    )
                pending.append((child, _pointer(path, key), depth))
        elif isinstance(value, list):
            depth += 1
            if depth > _MAX_JSON_CONTAINER_DEPTH:
                _fail(
                    "invalid_json",
                    "JSON nesting exceeds the supported depth",
                    path=path,
                    expected=f"at most {_MAX_JSON_CONTAINER_DEPTH} JSON container levels",
                    actual=str(depth),
                )
            items = cast(list[object], value)
            for index in range(len(items) - 1, -1, -1):
                pending.append((items[index], _pointer(path, index), depth))
        elif isinstance(value, str):
            if not _valid_unicode(value):
                _fail(
                    "invalid_json",
                    "JSON string contains an unpaired Unicode surrogate.",
                    path=path,
                    actual="str",
                )
        elif isinstance(value, float) and not math.isfinite(value):
            _fail(
                "invalid_json",
                "JSON numbers must have finite JCS representations.",
                path=path,
                expected="finite JSON number",
                actual=type(value).__name__,
            )
        elif isinstance(value, int) and not isinstance(value, bool):
            try:
                finite = math.isfinite(float(value))
            except OverflowError:
                finite = False
            if not finite:
                _fail(
                    "invalid_json",
                    "JSON numbers must have finite JCS representations.",
                    path=path,
                    expected="finite JSON number",
                    actual=type(value).__name__,
                )


def _valid_unicode(value: str) -> bool:
    index = 0
    while index < len(value):
        codepoint = ord(value[index])
        if 0xD800 <= codepoint <= 0xDBFF:
            if index + 1 >= len(value) or not 0xDC00 <= ord(value[index + 1]) <= 0xDFFF:
                return False
            index += 2
        elif 0xDC00 <= codepoint <= 0xDFFF:
            return False
        else:
            index += 1
    return True


__all__ = [
    "_decode_constant",
    "_first_excess_json_container",
    "_json_object",
    "_validate_json_tree",
]
