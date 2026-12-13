"""Typed business inputs for the host-published tool surface.

Each input is a frozen dataclass whose runtime checks reject a value of the
wrong shape before anything is dispatched. These checks are a client-side
convenience only: they grant nothing, and the host revalidates every
argument against its published schema and live policy at dispatch time.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast


class ClientInputRefused(ValueError):
    """A typed input failed client-side validation; nothing was dispatched.

    The message names the offending field only. It never echoes a value,
    so a refusal cannot leak a handle, an authority value or host wiring.
    """


def _refuse(field: str, expectation: str) -> None:
    raise ClientInputRefused(f"{field} must be {expectation}")


def _text(field: str, value: object) -> str:
    if not isinstance(value, str) or not value:
        _refuse(field, "a non-empty string")
    return cast(str, value)


def _integer(field: str, value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        _refuse(field, "an integer")
    return cast(int, value)


def _optional_text(field: str, value: object) -> str | None:
    if value is None:
        return None
    return _text(field, value)


def _optional_integer(field: str, value: object) -> int | None:
    if value is None:
        return None
    return _integer(field, value)


@dataclass(frozen=True, slots=True)
class QueryInput:
    """One page of an allowlisted business resource."""

    definition: str
    limit: int
    count: bool = True
    cursor: str | None = None

    def __post_init__(self) -> None:
        _text("definition", self.definition)
        limit = _integer("limit", self.limit)
        if limit < 1:
            _refuse("limit", "a positive integer")
        if not isinstance(cast(object, self.count), bool):
            _refuse("count", "a boolean")
        _optional_text("cursor", self.cursor)

    def arguments(self) -> dict[str, object]:
        """Return the tool arguments, omitting unset optional fields."""
        result: dict[str, object] = {
            "definition": self.definition,
            "limit": self.limit,
            "count": self.count,
        }
        if self.cursor is not None:
            result["cursor"] = self.cursor
        return result


@dataclass(frozen=True, slots=True)
class ResolveInput:
    """Resolve one opaque handle issued by an earlier authorized read."""

    definition: str
    handle: str

    def __post_init__(self) -> None:
        _text("definition", self.definition)
        _text("handle", self.handle)

    def arguments(self) -> dict[str, object]:
        return {"definition": self.definition, "handle": self.handle}


@dataclass(frozen=True, slots=True)
class PreviewInput:
    """Preview the planned writes of one business action; writes nothing."""

    order_handle: str
    budget_handle: str
    reason: str
    amount_minor: int | None = None
    limit_handle: str | None = None

    def __post_init__(self) -> None:
        _text("order_handle", self.order_handle)
        _text("budget_handle", self.budget_handle)
        _text("reason", self.reason)
        _optional_integer("amount_minor", self.amount_minor)
        _optional_text("limit_handle", self.limit_handle)

    def arguments(self) -> dict[str, object]:
        result: dict[str, object] = {
            "order_handle": self.order_handle,
            "budget_handle": self.budget_handle,
            "reason": self.reason,
        }
        if self.amount_minor is not None:
            result["amount_minor"] = self.amount_minor
        if self.limit_handle is not None:
            result["limit_handle"] = self.limit_handle
        return result


@dataclass(frozen=True, slots=True)
class InvokeInput:
    """Invoke one business action under a caller-issued request identity."""

    order_handle: str
    budget_handle: str
    reason: str
    request_key: str
    amount_minor: int | None = None
    limit_handle: str | None = None

    def __post_init__(self) -> None:
        _text("order_handle", self.order_handle)
        _text("budget_handle", self.budget_handle)
        _text("reason", self.reason)
        _text("request_key", self.request_key)
        _optional_integer("amount_minor", self.amount_minor)
        _optional_text("limit_handle", self.limit_handle)

    def arguments(self) -> dict[str, object]:
        result: dict[str, object] = {
            "order_handle": self.order_handle,
            "budget_handle": self.budget_handle,
            "reason": self.reason,
            "request_key": self.request_key,
        }
        if self.amount_minor is not None:
            result["amount_minor"] = self.amount_minor
        if self.limit_handle is not None:
            result["limit_handle"] = self.limit_handle
        return result
