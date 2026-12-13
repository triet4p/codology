"""Host-side business read tools served over one session-bound RPC channel.

The trusted parent registers a small allowlist of read tools with the pinned
OMP child. A ``host_tool_call`` emitted by a real child turn is served here:
the bound session and current host policy are checked before any business
read, the engine answers the query or resolves a stored ref, and only a
bounded projection plus opaque, session-bound handles and cursors go back to
the child. Rows and ``VersionedRef`` objects stay in this process.

A handle is a random token for a ref issued by an authorized query row. It is
bound to the session ticket, child, channel, subject and tenant that created
it, expires on a monotonic clock, and is discarded when the session closes.
Resolution never parses a ref out of tool arguments: it looks the stored ref
up, rechecks the live grant, tenant, scope and row revision, and then asks the
adapter to resolve it. Cursors are handled the same way, so an agent cannot
combine one query's cursor with another query or session.

Every refusal is one uniform text, so a denied caller learns nothing about
rows, counts, cursors, grants or backend errors. The dispatcher accepts no
principal, tenant, scope, permission or storage handle from the agent; those
come only from the session binding and the host-selected operation target.

This module is a host business gate, not an OS sandbox, an authentication
mechanism or a complete S8-T13 conformance result.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol, cast

from codology.host.authority.policy import (
    HostAuthorityDecision,
    HostPolicyAuthority,
    OperationTarget,
    PermissionClaim,
    PolicyRefused,
)
from codology.host.authority.principal import BoundaryRefused, PrincipalBoundary
from codology.host.authority.session import HostSession, SessionGrantSet
from codology.host.rpc import HostToolCall, HostToolDefinition, ToolReply
from codology.model.snapshot import DefinitionKey
from codology.read.query import (
    InvalidCursor,
    OrderBy,
    QueryPage,
    QueryRow,
    ReadDenied,
    ReadGrant,
    SecureQueryProvider,
    UnsupportedSecureQuery,
    VersionedRef,
    issued_provenance,
    query,
)

QUERY_TOOL_NAME = "host_read_query"
RESOLVE_TOOL_NAME = "host_read_resolve"

MAX_PAGE_SIZE = 50
MAX_HANDLE_LENGTH = 256
MAX_HANDLES = 256
HANDLE_TTL_SECONDS = 600.0

ReadRefusalReason = Literal[
    "arguments",
    "binding",
    "definition",
    "grant",
    "handle",
    "cursor",
    "projection",
    "revision",
    "scope",
    "tool",
    "unavailable",
]


class ReadRefused(Exception):
    """A uniform refusal; the reason is for host-side diagnosis only."""

    def __init__(self, reason: ReadRefusalReason) -> None:
        super().__init__("business read refused")
        self.reason = reason


class ResolvableProvider(SecureQueryProvider, Protocol):
    """A read port that also resolves a ref under its live read grant."""

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None:
        """Return the current row for ``ref`` inside the grant, or ``None``."""
        ...


@dataclass(frozen=True, slots=True)
class ReadResource:
    """One host-selected read operation for one pinned resource version.

    ``projection`` names declared, non-link properties of ``target``. The
    adapter mapping backing this toolset is the declared binding, so those
    names are also the row value keys. ``scopes`` are the host-selected scopes
    of the operation; the tenant always comes from the bound host session.
    """

    definition: DefinitionKey
    target: type[object]
    claims: tuple[PermissionClaim, ...]
    scopes: tuple[str, ...]
    projection: tuple[str, ...]
    order: OrderBy

    def __post_init__(self) -> None:
        if type(self.definition) is not DefinitionKey:
            raise TypeError("definition must be a version-explicit DefinitionKey.")
        if not isinstance(cast(object, self.target), type):
            raise TypeError("target must be a declared object type.")
        identity = getattr(self.target, "identity", None)
        version = getattr(self.target, "version", None)
        if identity != self.definition.identity or version != self.definition.version:
            raise ValueError("target does not match the pinned definition.")
        claims = tuple(self.claims)
        if not claims or any(type(claim) is not PermissionClaim for claim in claims):
            raise ValueError("claims must hold at least one PermissionClaim.")
        scopes = tuple(self.scopes)
        if not scopes or len(set(scopes)) != len(scopes):
            raise ValueError("scopes must hold distinct, explicit scope names.")
        projection = tuple(self.projection)
        if not projection or len(set(projection)) != len(projection):
            raise ValueError("projection must hold distinct property names.")
        properties = getattr(self.target, "properties", None)
        if not isinstance(properties, Mapping):
            raise ValueError("target must expose declared properties.")
        if any(name not in properties for name in projection):
            raise ValueError("projection names a property the target does not declare.")
        if not isinstance(cast(object, self.order), OrderBy):
            raise TypeError("order must be an explicit OrderBy.")
        object.__setattr__(self, "claims", claims)
        object.__setattr__(self, "scopes", scopes)
        object.__setattr__(self, "projection", projection)


@dataclass(frozen=True, slots=True)
class _Handle:
    ref: VersionedRef[object]
    ticket: HostSession
    child: str
    channel: str
    subject: str
    tenant: str
    definition: str
    issued_at: float


@dataclass(frozen=True, slots=True)
class _Cursor:
    cursor: str
    ticket: HostSession
    child: str
    channel: str
    subject: str
    tenant: str
    definition: str
    limit: int
    count: bool
    issued_at: float


_REFUSED = ToolReply(("read refused",), is_error=True)


def _checked_arguments(arguments: Mapping[str, object]) -> set[str]:
    return set(arguments)


def _argument_text(value: object, *, maximum: int = MAX_HANDLE_LENGTH) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > maximum
        or value != value.strip()
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)
    ):
        raise ReadRefused("arguments")
    return value


def _argument_limit(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= MAX_PAGE_SIZE:
        raise ReadRefused("arguments")
    return value


def _argument_bool(value: object) -> bool:
    if not isinstance(value, bool):
        raise ReadRefused("arguments")
    return value


class HostReadToolset:
    """Read-only business tools bound to one operator session and child channel.

    The set is created by the trusted parent from host configuration and a
    real query provider. It registers only the declared read tools, binds to
    the session ticket/child/channel on open, and serves callbacks until the
    session closes. It owns no credential and never decides a principal from
    tool arguments.
    """

    def __init__(
        self,
        provider: ResolvableProvider,
        resources: Sequence[ReadResource],
        *,
        clock: Callable[[], float] = time.monotonic,
        handle_ttl: float = HANDLE_TTL_SECONDS,
        max_handles: int = MAX_HANDLES,
    ) -> None:
        if not callable(getattr(provider, "fetch", None)) or not callable(
            getattr(provider, "resolve", None)
        ):
            raise TypeError("provider must implement fetch and resolve.")
        declared = tuple(resources)
        if not declared or any(type(resource) is not ReadResource for resource in declared):
            raise TypeError("resources must hold at least one ReadResource.")
        by_identity = {resource.definition.identity: resource for resource in declared}
        if len(by_identity) != len(declared):
            raise ValueError("each definition may be registered once.")
        if not callable(clock):
            raise TypeError("clock must be callable.")
        if (
            not isinstance(cast(object, handle_ttl), (int, float))
            or isinstance(handle_ttl, bool)
            or not 0 < handle_ttl <= 3600
        ):
            raise ValueError("handle lifetime must be a positive number of seconds.")
        if (
            not isinstance(cast(object, max_handles), int)
            or isinstance(max_handles, bool)
            or not 1 <= max_handles <= 4096
        ):
            raise ValueError("handle capacity must be a positive bounded integer.")
        identities = tuple(resource.definition.identity for resource in declared)
        self._provider = provider
        self._resources = by_identity
        self._clock = clock
        self._handle_ttl = float(handle_ttl)
        self._max_handles = max_handles
        self._definitions: tuple[HostToolDefinition, ...] = (
            HostToolDefinition(
                name=QUERY_TOOL_NAME,
                description=(
                    "Read one page of an allowlisted business resource for the bound "
                    "host session, with an optional count and continuation cursor."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "definition": {"type": "string", "enum": list(identities)},
                        "limit": {"type": "integer"},
                        "count": {"type": "boolean"},
                        "cursor": {"type": "string"},
                    },
                    "required": ["definition", "limit", "count"],
                    "additionalProperties": False,
                },
            ),
            HostToolDefinition(
                name=RESOLVE_TOOL_NAME,
                description=(
                    "Resolve an opaque handle issued by a prior read of the bound "
                    "host session to its current allowlisted projection."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "definition": {"type": "string", "enum": list(identities)},
                        "handle": {"type": "string"},
                    },
                    "required": ["definition", "handle"],
                    "additionalProperties": False,
                },
            ),
        )
        self._ticket: HostSession | None = None
        self._policy: HostPolicyAuthority | None = None
        self._boundary: PrincipalBoundary | None = None
        self._child = ""
        self._channel = ""
        self._handles: dict[str, _Handle] = {}
        self._cursors: dict[str, _Cursor] = {}

    def definitions(self) -> tuple[HostToolDefinition, ...]:
        """The exact read tool surface registered with the child channel."""
        return self._definitions

    def exact_definitions(self) -> tuple[DefinitionKey, ...]:
        """The exact pinned resource keys this read surface may name."""
        return tuple(resource.definition for resource in self._resources.values())

    def bind(
        self,
        ticket: HostSession,
        *,
        child: str,
        channel: str,
        policy: HostPolicyAuthority,
    ) -> None:
        """Bind this toolset to one live session and channel before any read."""
        if self._ticket is not None:
            raise RuntimeError("read toolset is already bound to one session.")
        if not isinstance(cast(object, ticket), HostSession):
            raise TypeError("a host session ticket is required.")
        if (
            not isinstance(cast(object, child), str)
            or not child
            or not isinstance(cast(object, channel), str)
            or not channel
        ):
            raise ValueError("child and channel ids are required.")
        if not isinstance(cast(object, policy), HostPolicyAuthority):
            raise TypeError("a host policy authority is required.")
        self._ticket = ticket
        self._child = child
        self._channel = channel
        self._policy = policy
        self._boundary = PrincipalBoundary(policy)

    def close(self) -> None:
        """Discard every issued handle and cursor; repeated close is harmless."""
        self._handles.clear()
        self._cursors.clear()
        self._ticket = None
        self._child = ""
        self._channel = ""
        self._policy = None
        self._boundary = None

    def dispatch(self, call: HostToolCall, grants: SessionGrantSet) -> ToolReply:
        """Answer one accepted callback; never leak rows, counts or errors on refusal."""
        try:
            return self._dispatch(call, grants)
        except ReadRefused:
            return _REFUSED
        except (
            BoundaryRefused,
            PolicyRefused,
            ReadDenied,
            InvalidCursor,
            UnsupportedSecureQuery,
            sqlite3.Error,
            ValueError,
            KeyError,
            TypeError,
        ):
            return _REFUSED
        except Exception:
            return _REFUSED

    def _dispatch(self, call: object, grants: object) -> ToolReply:
        if not isinstance(call, HostToolCall) or not isinstance(grants, SessionGrantSet):
            raise ReadRefused("arguments")
        if self._ticket is None or self._policy is None:
            raise ReadRefused("binding")
        if call.tool_name == QUERY_TOOL_NAME:
            return self._query(call.arguments, grants)
        if call.tool_name == RESOLVE_TOOL_NAME:
            return self._resolve(call.arguments, grants)
        raise ReadRefused("tool")

    def _resource(self, identity: object) -> ReadResource:
        if not isinstance(identity, str):
            raise ReadRefused("definition")
        resource = self._resources.get(identity)
        if resource is None:
            raise ReadRefused("definition")
        return resource

    def _authorize(
        self,
        resource: ReadResource,
        grants: SessionGrantSet,
        arguments: Mapping[str, object],
    ) -> HostAuthorityDecision:
        assert self._boundary is not None
        assert self._ticket is not None
        target = OperationTarget(
            operation="query",
            definition=resource.definition,
            claims=resource.claims,
            scopes=resource.scopes,
        )
        decision = self._boundary.decide(
            self._ticket,
            child=self._child,
            channel=self._channel,
            target=target,
            declared=arguments,
            grants=grants,
        )
        return decision.authority

    def ref_for(
        self, token: str, definition: DefinitionKey, grants: SessionGrantSet
    ) -> VersionedRef[object]:
        """Return a stored ref to a host invoke gate after a fresh read check.

        This is the only way another host tool obtains an issued ref: the token
        must still be a live, bound handle for the pinned definition, and the
        live read grant is rechecked before the ref leaves this boundary. No ref
        is ever constructed from tool arguments.
        """
        resource = (
            self._resources.get(definition.identity) if type(definition) is DefinitionKey else None
        )
        if resource is None or resource.definition != definition:
            raise ReadRefused("definition")
        decision = self._authorize(resource, grants, {})
        return self._handle(_argument_text(token), resource, decision).ref

    def _query(self, arguments: Mapping[str, object], grants: SessionGrantSet) -> ToolReply:
        keys = _checked_arguments(arguments)
        if not {"definition", "limit", "count"} <= keys or keys - {
            "definition",
            "limit",
            "count",
            "cursor",
        }:
            raise ReadRefused("arguments")
        resource = self._resource(arguments["definition"])
        limit = _argument_limit(arguments["limit"])
        count = _argument_bool(arguments["count"])
        cursor_token = None
        if "cursor" in arguments:
            cursor_token = _argument_text(arguments["cursor"])
        decision = self._authorize(resource, grants, arguments)
        after = (
            None
            if cursor_token is None
            else self._cursor(cursor_token, resource, decision, limit, count)
        )
        page: QueryPage[object] = query(
            provider=self._provider,
            principal=decision.principal,
            grant=decision.read_grant,
            from_=resource.definition,
            target=resource.target,
            order=resource.order,
            cursor=after,
            limit=limit,
            count_requested=count,
        )
        now = self._now()
        rows = [self._rendered(resource, row, decision, now, with_handle=True) for row in page.rows]
        next_cursor = (
            None
            if page.next_cursor is None
            else self._issue_cursor(page.next_cursor, resource, decision, limit, count, now)
        )
        return _reply({"rows": rows, "count": page.count, "next_cursor": next_cursor})

    def _resolve(self, arguments: Mapping[str, object], grants: SessionGrantSet) -> ToolReply:
        keys = _checked_arguments(arguments)
        if keys != {"definition", "handle"}:
            raise ReadRefused("arguments")
        resource = self._resource(arguments["definition"])
        token = _argument_text(arguments["handle"])
        decision = self._authorize(resource, grants, arguments)
        handle = self._handle(token, resource, decision)
        row = self._provider.resolve(handle.ref, decision.read_grant)
        if row is None:
            raise ReadRefused("grant")
        if (
            row.definition != resource.definition
            or row.key != handle.ref.key
            or row.instance_version != handle.ref.instance_version
        ):
            raise ReadRefused("revision")
        provenance = issued_provenance(row)
        if (
            provenance is None
            or provenance.tenant != decision.read_grant.tenant
            or not (set(provenance.scopes) & set(decision.read_grant.scopes))
        ):
            raise ReadRefused("scope")
        return _reply(
            {"row": self._rendered(resource, row, decision, self._now(), with_handle=False)}
        )

    def _rendered(
        self,
        resource: ReadResource,
        row: QueryRow[object],
        decision: HostAuthorityDecision,
        now: float,
        *,
        with_handle: bool,
    ) -> dict[str, object]:
        fields: dict[str, object] = {}
        for name in resource.projection:
            if name not in row.values:
                raise ReadRefused("projection")
            fields[name] = row.values[name]
        rendered: dict[str, object] = {
            "definition": row.definition.identity,
            "revision": row.instance_version,
            "key": row.key,
            "fields": fields,
        }
        if with_handle:
            rendered["handle"] = self._issue_handle(resource, row, decision, now)
        return rendered

    def _issue_handle(
        self,
        resource: ReadResource,
        row: QueryRow[object],
        decision: HostAuthorityDecision,
        now: float,
    ) -> str:
        token = "href_" + secrets.token_urlsafe(24)
        self._prune()
        while len(self._handles) >= self._max_handles:
            self._handles.pop(next(iter(self._handles)), None)
        self._handles[token] = _Handle(
            ref=row.as_ref(),
            ticket=cast(HostSession, self._ticket),
            child=self._child,
            channel=self._channel,
            subject=decision.principal.identity,
            tenant=decision.principal.tenant,
            definition=resource.definition.identity,
            issued_at=now,
        )
        return token

    def _issue_cursor(
        self,
        cursor: str,
        resource: ReadResource,
        decision: HostAuthorityDecision,
        limit: int,
        count: bool,
        now: float,
    ) -> str:
        token = "hcur_" + secrets.token_urlsafe(24)
        self._prune()
        while len(self._cursors) >= self._max_handles:
            self._cursors.pop(next(iter(self._cursors)), None)
        self._cursors[token] = _Cursor(
            cursor=cursor,
            ticket=cast(HostSession, self._ticket),
            child=self._child,
            channel=self._channel,
            subject=decision.principal.identity,
            tenant=decision.principal.tenant,
            definition=resource.definition.identity,
            limit=limit,
            count=count,
            issued_at=now,
        )
        return token

    def _handle(
        self, token: str, resource: ReadResource, decision: HostAuthorityDecision
    ) -> _Handle:
        self._prune()
        handle = self._handles.get(token)
        if handle is None or not self._bound(handle, resource, decision):
            raise ReadRefused("handle")
        return handle

    def _cursor(
        self,
        token: str,
        resource: ReadResource,
        decision: HostAuthorityDecision,
        limit: int,
        count: bool,
    ) -> str:
        self._prune()
        cursor = self._cursors.get(token)
        if (
            cursor is None
            or not self._bound(cursor, resource, decision)
            or cursor.limit != limit
            or cursor.count is not count
        ):
            raise ReadRefused("cursor")
        return cursor.cursor

    def _bound(
        self, item: _Handle | _Cursor, resource: ReadResource, decision: HostAuthorityDecision
    ) -> bool:
        return (
            item.ticket is self._ticket
            and item.child == self._child
            and item.channel == self._channel
            and item.subject == decision.principal.identity
            and item.tenant == decision.principal.tenant
            and item.definition == resource.definition.identity
        )

    def _prune(self) -> None:
        now = self._now()
        for store in (self._handles, self._cursors):
            for token, item in tuple(store.items()):
                if now - item.issued_at >= self._handle_ttl:
                    store.pop(token, None)

    def _now(self) -> float:
        try:
            now = float(self._clock())
        except (TypeError, ValueError, OverflowError):
            raise ReadRefused("unavailable") from None
        if now != now or now in (float("inf"), float("-inf")):
            raise ReadRefused("unavailable")
        return now


def _reply(payload: Mapping[str, object]) -> ToolReply:
    try:
        text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    except (TypeError, ValueError, UnicodeEncodeError):
        raise ReadRefused("projection") from None
    return ToolReply((text,))


__all__ = [
    "HANDLE_TTL_SECONDS",
    "MAX_HANDLES",
    "MAX_HANDLE_LENGTH",
    "MAX_PAGE_SIZE",
    "QUERY_TOOL_NAME",
    "RESOLVE_TOOL_NAME",
    "HostReadToolset",
    "ReadRefused",
    "ReadRefusalReason",
    "ReadResource",
    "ResolvableProvider",
]
