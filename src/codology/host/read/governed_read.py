"""Host-issued, session-bound read surface for in-process Python consumers.

The host constructs one reader from an already-bound Link read toolset and the
session grant snapshot it obtained through its own policy boundary. A consumer
receives only the reader: it cannot supply a grant, provider, store, tenant,
principal or SQL statement, and every request reuses the same production
query/traverse/issue/resolve path as the host tool surface.

Failures raise :class:`codology.errors.CodologyError` with only the coarse
``code`` and ``phase`` fields. Hidden and absent resources share the same
denial, an authorized exact target that advanced reports ``CONFLICT``, and a
reader without host-configured durable support reports ``UNSUPPORTED`` before
touching any record or business row.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import cast, final

from codology.errors import CodologyError, ErrorCode, ErrorPhase
from codology.host.read.durable_issuer import DurableLocatorIssueUnknown
from codology.host.read.durable_resolver import DurableTargetStale
from codology.host.read.link import (
    LINK_DURABLE_RESOLVE_TOOL_NAME,
    LINK_QUERY_TOOL_NAME,
    MAX_LIMIT,
    MAX_LINKS,
    HostLinkReadToolset,
)
from codology.host.rpc import ToolReply
from codology.host.authority.session import SessionGrantSet
from codology.model.snapshot import DefinitionKey
from codology.read.query import VersionedRef

_MAX_HANDLE_LENGTH = 256
_MAX_LOCATOR_LENGTH = 512


@dataclass(frozen=True, slots=True)
class ReadRow:
    """One authorized projection row and its optional in-process handle."""

    key: str
    revision: int
    fields: Mapping[str, object]
    handle: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "fields", MappingProxyType(dict(self.fields)))


@dataclass(frozen=True, slots=True)
class ReadPage:
    """One governed page: whole-set count when requested, else ``None``."""

    rows: tuple[ReadRow, ...]
    count: int | None
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class DurableRow:
    """One opaque locator issued from an authorized row."""

    locator: str


@dataclass(frozen=True, slots=True)
class DurablePage:
    """One page of locators: whole-set count when requested, else ``None``."""

    rows: tuple[DurableRow, ...]
    count: int | None
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class ResolvedRow:
    """The exact authorized projection and fresh in-process ref for a locator."""

    definition: DefinitionKey
    key: str
    revision: int
    fields: Mapping[str, object]
    ref: VersionedRef[object]

    def __post_init__(self) -> None:
        object.__setattr__(self, "fields", MappingProxyType(dict(self.fields)))


@dataclass(frozen=True, slots=True)
class SurfaceTool:
    """One allowlisted tool name and its accepted argument names."""

    name: str
    arguments: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SurfaceInspection:
    """The caller-visible shape of one reader: no grants, store or SQL."""

    tools: tuple[SurfaceTool, ...]
    definitions: tuple[DefinitionKey, ...]
    durable_issue: bool
    durable_resolve: bool


def _refused(code: ErrorCode) -> CodologyError:
    return CodologyError(code, ErrorPhase.READ)


def _payload(reply: ToolReply) -> Mapping[str, object]:
    if reply.is_error or not reply.texts:
        raise _refused(ErrorCode.UNAVAILABLE)
    try:
        decoded: object = json.loads(reply.texts[0])
    except (TypeError, ValueError):
        raise _refused(ErrorCode.UNAVAILABLE) from None
    if not isinstance(decoded, dict):
        raise _refused(ErrorCode.UNAVAILABLE)
    return cast(Mapping[str, object], decoded)


def _text(value: object, maximum: int) -> str:
    if not isinstance(value, str) or not value or len(value) > maximum:
        raise _refused(ErrorCode.UNAVAILABLE)
    return value


def _revision(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise _refused(ErrorCode.UNAVAILABLE)
    return value


def _count(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise _refused(ErrorCode.UNAVAILABLE)
    return value


def _fields(value: object) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise _refused(ErrorCode.UNAVAILABLE)
    names = cast(Mapping[object, object], value)
    result: dict[str, object] = {}
    for name, field_value in names.items():
        if not isinstance(name, str):
            raise _refused(ErrorCode.UNAVAILABLE)
        result[name] = field_value
    return MappingProxyType(result)


def _row(value: object) -> ReadRow:
    if not isinstance(value, Mapping):
        raise _refused(ErrorCode.UNAVAILABLE)
    row = cast(Mapping[str, object], value)
    handle = row.get("handle")
    return ReadRow(
        _text(row.get("key"), _MAX_HANDLE_LENGTH),
        _revision(row.get("revision")),
        _fields(row.get("fields")),
        None if handle is None else _text(handle, _MAX_HANDLE_LENGTH),
    )


def _page(
    reply: ToolReply, *, durable: bool, count_requested: bool
) -> ReadPage | DurablePage:
    payload = _payload(reply)
    raw_rows = payload.get("rows")
    if isinstance(raw_rows, str | bytes) or not isinstance(raw_rows, Sequence):
        raise _refused(ErrorCode.UNAVAILABLE)
    raw_count = payload.get("count")
    count = None if raw_count is None else _count(raw_count)
    if count_requested and count is None:
        raise _refused(ErrorCode.UNAVAILABLE)
    rows = tuple(cast(Sequence[object], raw_rows))
    cursor = payload.get("next_cursor")
    if cursor is not None and not isinstance(cursor, str):
        raise _refused(ErrorCode.UNAVAILABLE)
    if durable:
        return DurablePage(
            tuple(DurableRow(_durable(item)) for item in rows),
            count,
            cursor,
        )
    return ReadPage(
        tuple(_row(item) for item in rows),
        count,
        cursor,
    )


def _durable(value: object) -> str:
    if not isinstance(value, Mapping):
        raise _refused(ErrorCode.UNAVAILABLE)
    return _text(cast(Mapping[str, object], value).get("locator"), _MAX_LOCATOR_LENGTH)


def _durable_issue(tools: HostLinkReadToolset) -> bool:
    query = next((tool for tool in tools.definitions() if tool.name == LINK_QUERY_TOOL_NAME), None)
    if query is None:
        return False
    properties = query.parameters.get("properties")
    return isinstance(properties, Mapping) and "durable" in properties


def _durable_resolve(tools: HostLinkReadToolset) -> bool:
    return any(tool.name == LINK_DURABLE_RESOLVE_TOOL_NAME for tool in tools.definitions())


@final
class GovernedReader:
    """One host-issued Python read surface bound to a live session snapshot."""

    __slots__ = ("_definitions", "_grants", "_tools")

    def __init__(self, tools: HostLinkReadToolset, grants: SessionGrantSet) -> None:
        if not isinstance(cast(object, tools), HostLinkReadToolset):
            raise TypeError("tools must be a HostLinkReadToolset.")
        if not isinstance(cast(object, grants), SessionGrantSet):
            raise TypeError("a host session grant snapshot is required.")
        self._tools = tools
        self._grants = grants
        self._definitions = frozenset(tools.exact_definitions())

    def __repr__(self) -> str:
        return "GovernedReader()"

    def inspect(self) -> SurfaceInspection:
        """Return only the allowlisted tools, exact keys and capabilities."""
        tools = tuple(
            SurfaceTool(
                tool.name,
                tuple(sorted(cast(Mapping[str, object], tool.parameters.get("properties", {})))),
            )
            for tool in self._tools.definitions()
        )
        return SurfaceInspection(
            tools,
            tuple(sorted(self._definitions)),
            _durable_issue(self._tools),
            _durable_resolve(self._tools),
        )

    def read(
        self,
        source: DefinitionKey,
        *,
        links: Sequence[str] | None = None,
        target: DefinitionKey | None = None,
        limit: int = 10,
        count: bool = True,
        cursor: str | None = None,
    ) -> ReadPage:
        """Read one explicit Link route or one unique discovered route.

        ``count=False`` returns ``count=None`` and does not compute the
        whole-set count; the page still carries its rows and cursor.
        """
        arguments = self._arguments(
            source, links=links, target=target, limit=limit, count=count, cursor=cursor
        )
        reply = self._call_query(arguments)
        page = _page(reply, durable=False, count_requested=count)
        assert isinstance(page, ReadPage)
        return page

    def issue(
        self,
        source: DefinitionKey,
        *,
        operation_ref: str,
        links: Sequence[str] | None = None,
        target: DefinitionKey | None = None,
        limit: int = 10,
        count: bool = True,
        cursor: str | None = None,
    ) -> DurablePage:
        """Persist and return opaque locators for one authorized page.

        ``operation_ref`` identifies this issuance operation for the host
        workflow. Reuse it only when retrying the same operation.
        ``count=False`` returns ``count=None`` and does not compute the
        whole-set count.
        """
        if not _durable_issue(self._tools):
            raise _refused(ErrorCode.UNSUPPORTED)
        arguments = self._arguments(
            source, links=links, target=target, limit=limit, count=count, cursor=cursor
        )
        arguments["durable"] = True
        arguments["operation_ref"] = _operation_ref(operation_ref)
        page = _page(self._call_query(arguments), durable=True, count_requested=count)
        assert isinstance(page, DurablePage)
        return page

    def resolve(self, definition: DefinitionKey, handle: str) -> ReadRow:
        """Resolve an opaque handle issued by an earlier authorized read."""
        key = self._definition(definition)
        if (
            not isinstance(cast(object, handle), str)
            or not handle
            or len(handle) > _MAX_HANDLE_LENGTH
        ):
            raise _refused(ErrorCode.INVALID_INPUT)
        reply = self._call(
            lambda: self._tools.resolve(
                {"definition": key.identity, "handle": handle}, self._grants
            )
        )
        return _row(_payload(reply))

    def resolve_durable(
        self,
        definition: DefinitionKey,
        locator: str,
        *,
        current_state: bool = False,
    ) -> ResolvedRow:
        """Resolve an opaque durable locator to its exact authorized row."""
        key = self._definition(definition)
        if not _durable_resolve(self._tools):
            raise _refused(ErrorCode.UNSUPPORTED)
        if (
            not isinstance(cast(object, locator), str)
            or not locator
            or len(locator) > _MAX_LOCATOR_LENGTH
        ):
            raise _refused(ErrorCode.INVALID_INPUT)
        if not isinstance(cast(object, current_state), bool):
            raise _refused(ErrorCode.INVALID_INPUT)
        try:
            resolved = self._tools.resolve_durable_object(
                {
                    "definition": key.identity,
                    "locator": locator,
                    "current_state": current_state,
                },
                self._grants,
            )
        except DurableTargetStale:
            raise _refused(ErrorCode.CONFLICT) from None
        except Exception:
            raise _refused(ErrorCode.DENIED) from None
        return ResolvedRow(
            resolved.definition,
            resolved.key,
            resolved.revision,
            resolved.values,
            resolved.ref,
        )

    def _definition(self, value: object) -> DefinitionKey:
        if type(value) is not DefinitionKey:
            raise _refused(ErrorCode.INVALID_INPUT)
        if value not in self._definitions:
            raise _refused(ErrorCode.DENIED)
        return value

    def _arguments(
        self,
        source: DefinitionKey,
        *,
        links: Sequence[str] | None,
        target: DefinitionKey | None,
        limit: int,
        count: bool,
        cursor: str | None,
    ) -> dict[str, object]:
        key = self._definition(source)
        if (links is None) == (target is None):
            raise _refused(ErrorCode.INVALID_INPUT)
        if (
            not isinstance(cast(object, limit), int)
            or isinstance(limit, bool)
            or not 1 <= limit <= MAX_LIMIT
        ):
            raise _refused(ErrorCode.INVALID_INPUT)
        if not isinstance(cast(object, count), bool):
            raise _refused(ErrorCode.INVALID_INPUT)
        if cursor is not None and (
            not isinstance(cast(object, cursor), str)
            or not cursor
            or len(cursor) > _MAX_HANDLE_LENGTH
        ):
            raise _refused(ErrorCode.INVALID_INPUT)
        arguments: dict[str, object] = {
            "source": key.identity,
            "limit": limit,
            "count": count,
        }
        if links is not None:
            if isinstance(links, str | bytes) or len(links) == 0 or len(links) > MAX_LINKS:
                raise _refused(ErrorCode.INVALID_INPUT)
            arguments["links"] = tuple(_link_name(name) for name in links)
        else:
            assert target is not None
            arguments["target"] = self._definition(target).identity
        if cursor is not None:
            arguments["cursor"] = cursor
        return arguments

    def _call_query(self, arguments: Mapping[str, object]) -> ToolReply:
        return self._call(lambda: self._tools.query(arguments, self._grants))

    @staticmethod
    def _call(call: Callable[[], ToolReply]) -> ToolReply:
        try:
            return call()
        except DurableLocatorIssueUnknown:
            raise _refused(ErrorCode.OUTCOME_UNKNOWN) from None
        except Exception:
            raise _refused(ErrorCode.DENIED) from None


def _link_name(value: object) -> str:
    if not isinstance(value, str) or not value or len(value) > _MAX_HANDLE_LENGTH:
        raise _refused(ErrorCode.INVALID_INPUT)
    return value


def _operation_ref(value: object) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > _MAX_HANDLE_LENGTH
        or value != value.strip()
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)
    ):
        raise _refused(ErrorCode.INVALID_INPUT)
    return value


__all__ = [
    "DurablePage",
    "DurableRow",
    "GovernedReader",
    "ReadPage",
    "ReadRow",
    "ResolvedRow",
    "SurfaceInspection",
    "SurfaceTool",
]
