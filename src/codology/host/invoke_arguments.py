"""Invoke callback argument validation and the uniform invoke refusal.

The host invoke toolset accepts only host-issued handles and pinned text
arguments from a callback. This module owns that narrow validation plus the
single refusal reply every invalid or unauthorized invoke returns, so no
backend detail crosses the wire. The invoke toolset re-exports these names
to preserve its established import surface.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Literal

from codology.host.rpc import ToolReply

MAX_AMOUNT_MINOR = 1_000_000_000

InvokeRefusalReason = Literal[
    "arguments",
    "binding",
    "definition",
    "grant",
    "scope",
    "authority",
    "tool",
    "unavailable",
]

REFUSED_REPLY = ToolReply(("invoke refused",), is_error=True)


class InvokeRefused(Exception):
    """A uniform refusal; the reason belongs to the protected host audit only."""

    def __init__(self, reason: InvokeRefusalReason) -> None:
        super().__init__("business invoke refused")
        self.reason = reason


def invoke_text(value: object, maximum: int) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > maximum
        or value != value.strip()
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)
    ):
        raise InvokeRefused("arguments")
    return value


def invoke_amount(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= MAX_AMOUNT_MINOR:
        raise InvokeRefused("arguments")
    return value


def invoke_reply(payload: Mapping[str, object]) -> ToolReply:
    try:
        text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    except (TypeError, ValueError, UnicodeEncodeError):
        raise InvokeRefused("authority") from None
    return ToolReply((text,))
