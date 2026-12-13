"""Typed client over the host-published tool surface.

The client is built from a catalog *publication* — the JSON-shaped entries a
host publishes (name, description, parameters schema, pinned definitions) —
and an injected dispatcher. It validates typed business input against that
published schema before dispatching, so a malformed call, an undeclared
field or an authority-bearing argument (tenant, principal, scope, token,
self-built reference) is refused client-side and never reaches the host.

Client validation grants nothing and replaces no host enforcement: every
dispatched call still passes the host's live session, policy, operation and
result-read gates, and a host refusal comes back as :class:`ToolCallRefused`
carrying the host's own uniform reply text. The client imports no core
module at all: it speaks plain tool names, argument mappings and reply
texts across the injected dispatcher, so a base install needs neither the
host authority stack nor any integration dependency. The grants and the
wire call construction behind a dispatch stay entirely on the host side.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol, cast

from host_tool_consumer.inputs import (
    ClientInputRefused,
    InvokeInput,
    PreviewInput,
    QueryInput,
    ResolveInput,
)

QUERY_TOOL_NAME = "host_read_query"
RESOLVE_TOOL_NAME = "host_read_resolve"
PREVIEW_TOOL_NAME = "host_business_preview"
INVOKE_TOOL_NAME = "host_business_invoke"


@dataclass(frozen=True, slots=True)
class ToolReplyData:
    """One host reply as plain data: reply texts plus the error flag."""

    texts: tuple[str, ...]
    is_error: bool = False


class ToolCallRefused(Exception):
    """The host refused a dispatched call; ``reply`` is its uniform refusal."""

    def __init__(self, reply: ToolReplyData) -> None:
        text = reply.texts[0] if reply.texts else "tool refused"
        super().__init__(text)
        self.reply = reply


class ToolDispatcher(Protocol):
    """The host side of one dispatch: tool name plus arguments in, reply out."""

    def dispatch(self, tool_name: str, arguments: Mapping[str, object]) -> ToolReplyData: ...


def _refuse(field: str, expectation: str) -> None:
    raise ClientInputRefused(f"{field} must be {expectation}")


def _check_value(field: str, spec: Mapping[str, object], value: object) -> None:
    kind = spec.get("type")
    if kind == "string" and not isinstance(value, str):
        _refuse(field, "a string")
    elif kind == "integer" and (not isinstance(value, int) or isinstance(value, bool)):
        _refuse(field, "an integer")
    elif kind == "boolean" and not isinstance(value, bool):
        _refuse(field, "a boolean")
    allowed = spec.get("enum")
    if (
        isinstance(allowed, Sequence)
        and not isinstance(allowed, (str, bytes))
        and value not in allowed
    ):
        _refuse(field, "a published value")


class HostToolClient:
    """Schema-validating typed client over one host tool publication."""

    def __init__(
        self,
        publication: Sequence[Mapping[str, object]],
        dispatch: ToolDispatcher,
    ) -> None:
        if not callable(getattr(cast(object, dispatch), "dispatch", None)):
            raise ClientInputRefused("dispatch must route tool calls")
        schemas: dict[str, Mapping[str, object]] = {}
        for entry in publication:
            name = entry.get("name")
            parameters = entry.get("parameters")
            if (
                not isinstance(name, str)
                or not name
                or not isinstance(parameters, Mapping)
                or name in schemas
            ):
                raise ClientInputRefused("publication must name each tool schema once")
            schemas[name] = cast(Mapping[str, object], parameters)
        if not schemas:
            raise ClientInputRefused("publication must publish at least one tool")
        self._schemas = schemas
        self._dispatch = dispatch

    @property
    def tool_names(self) -> tuple[str, ...]:
        """The published tool names, in publication order."""
        return tuple(self._schemas)

    def __contains__(self, name: object) -> bool:
        return isinstance(name, str) and name in self._schemas

    def validate(self, tool_name: str, arguments: Mapping[str, object]) -> dict[str, object]:
        """Return a plain copy of ``arguments`` if it fits the published schema.

        Refuses an unpublished tool, a missing required field, any field the
        schema does not declare (``additionalProperties: false``), a value of
        the wrong JSON type, and a value outside a declared enum. This is
        the client-side schema gate only; the host validates again.
        """
        schema = self._schemas.get(tool_name) if isinstance(cast(object, tool_name), str) else None
        if schema is None:
            raise ClientInputRefused("tool is not in the host publication")
        raw = cast(object, arguments)
        if not isinstance(raw, Mapping):
            raise ClientInputRefused("arguments must be an object")
        supplied = cast(Mapping[str, object], raw)
        properties_raw = schema.get("properties")
        if not isinstance(properties_raw, Mapping):
            raise ClientInputRefused("tool is not in the host publication")
        properties = cast(Mapping[str, object], properties_raw)
        required_raw = schema.get("required")
        required = (
            tuple(cast(Sequence[object], required_raw))
            if isinstance(required_raw, Sequence) and not isinstance(required_raw, str)
            else ()
        )
        for field in required:
            if field not in supplied:
                _refuse(str(field), "present")
        for field, value in supplied.items():
            if not isinstance(cast(object, field), str) or field not in properties:
                raise ClientInputRefused("arguments carry an unpublished field")
            _check_value(field, cast(Mapping[str, object], properties[field]), value)
        return dict(supplied)

    def call(self, tool_name: str, arguments: Mapping[str, object]) -> ToolReplyData:
        """Validate against the publication, then dispatch exactly once."""
        checked = self.validate(tool_name, arguments)
        return self._dispatch.dispatch(tool_name, checked)

    def _body(self, reply: ToolReplyData) -> dict[str, object]:
        if reply.is_error:
            raise ToolCallRefused(reply)
        try:
            parsed = json.loads(reply.texts[0]) if reply.texts else None
        except (IndexError, ValueError):
            parsed = None
        if not isinstance(parsed, dict):
            raise ToolCallRefused(ToolReplyData(("tool refused",), is_error=True))
        return cast(dict[str, object], parsed)

    def query(self, source: QueryInput) -> dict[str, object]:
        """Read one page of an allowlisted business resource."""
        return self._body(self.call(QUERY_TOOL_NAME, source.arguments()))

    def resolve(self, source: ResolveInput) -> dict[str, object]:
        """Resolve one opaque handle to its current projection."""
        return self._body(self.call(RESOLVE_TOOL_NAME, source.arguments()))

    def preview(self, source: PreviewInput) -> dict[str, object]:
        """Return the typed planned outline of an action; writes nothing."""
        return self._body(self.call(PREVIEW_TOOL_NAME, source.arguments()))

    def invoke(self, source: InvokeInput) -> dict[str, object]:
        """Invoke one business action under its caller-issued request key."""
        return self._body(self.call(INVOKE_TOOL_NAME, source.arguments()))
