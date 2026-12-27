"""Strict UTF-8 JSON object handling for structural IR v2."""

# The parser uses these private helpers across a sibling module boundary.
# pyright: reportPrivateUsage=false
from __future__ import annotations

import math
from typing import cast

from codology.model._structural_ir_types import _fail, _pointer

_MAX_SAFE_INTEGER = 2**53 - 1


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


def _validate_json_tree(root: object) -> None:
    pending: list[tuple[object, str]] = [(root, "")]
    while pending:
        value, path = pending.pop()
        if isinstance(value, dict):
            if isinstance(value, _JsonObject) and value.duplicates:
                duplicate = value.duplicates[0]
                _fail(
                    "invalid_json",
                    "JSON object properties must not be repeated.",
                    path=_pointer(path, duplicate),
                    actual=duplicate,
                )
            items = list(cast(dict[str, object], value).items())
            for key, child in reversed(items):
                if not _valid_unicode(key):
                    _fail(
                        "invalid_json",
                        "JSON object property contains an unpaired Unicode surrogate.",
                        path=_pointer(path, key),
                        actual=key,
                    )
                pending.append((child, _pointer(path, key)))
        elif isinstance(value, list):
            items = cast(list[object], value)
            for index in range(len(items) - 1, -1, -1):
                pending.append((items[index], _pointer(path, index)))
        elif isinstance(value, str):
            if not _valid_unicode(value):
                _fail(
                    "invalid_json",
                    "JSON string contains an unpaired Unicode surrogate.",
                    path=path,
                    actual=value,
                )
        elif isinstance(value, float) and not math.isfinite(value):
            _fail(
                "invalid_json",
                "JSON numbers must have finite JCS representations.",
                path=path,
                expected="finite JSON number",
                actual=value,
            )
        elif (
            isinstance(value, int)
            and not isinstance(value, bool)
            and abs(value) > _MAX_SAFE_INTEGER
        ):
            _fail(
                "invalid_json",
                "JSON integers must be exactly representable by JCS.",
                path=path,
                expected=f"integer magnitude at most {_MAX_SAFE_INTEGER}",
                actual=value,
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


__all__ = ["_decode_constant", "_json_object", "_validate_json_tree"]
