"""Host-owned Link read and ref tools bound to one verified session.

A callback emits only a registered source identity, an ordered list of Link
names or a destination identity, a page size, a count flag and an opaque
cursor. The host maps identities to exact pinned definition versions, reads one
live authority snapshot through the principal boundary, plans the caller's
route or discovers a unique route, and executes the existing governed route
query with per-node read grants and field policies.

Rows stay in this process; the callback receives a selected projection and
opaque, session-bound handles and cursors. A handle retains the exact route
that issued it; resolving re-plans and re-executes that route under a fresh
authority snapshot and the same per-node lifecycle proof as page reads, before
the exact provider read. When a durable resolver is configured, an opaque
durable locator resolves through the narrow exact lookup instead, still under
a fresh snapshot and the same live enrolment and policy checks. Each request
reads a new snapshot, so revocation of a source,
applies on the next call. Nothing here is a Python sandbox, a new OMP protocol
tool claim or an authentication decision.
"""

from __future__ import annotations

import json
import secrets
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import cast, final

from codology.host.authority.policy import HostPolicyAuthority, PolicyRefused
from codology.host.authority.principal import BoundaryRefused, PrincipalBoundary
from codology.host.authority.session import HostSession, SessionGrantSet
from codology.host.read.authority import (
    HostReadSnapshot,
)
from codology.host.read.durable_issuer import HostDurableLocatorIssuer
from codology.host.read.durable_resolver import (
    DurableResolvedObject,
    DurableTargetStale,
    HostDurableLocatorResolver,
)
from codology.host.read.link_contract import LinkReadContract, LinkReadResource, RowResolver
from codology.host.rpc import HostToolCall, HostToolDefinition, ToolReply
from codology.model.snapshot import DefinitionKey
from codology.read.link_discovery import (
    discover_link_route,
)
from codology.read.link_graph import BoundLink
from codology.read.link_plan import LinkRoutePlan, plan_link_route
from codology.read.link_query import LinkRoutePage, query_link_route
from codology.read.link_traversal import (
    LinkNodeLifecycleProof,
    execute_link_route,
    issue_link_node_lifecycle,
)
from codology.read.query import (
    ActiveSetFilter,
    QueryRow,
    ReadGrant,
    issued_provenance,
)
from codology.read.query_policy import QueryPolicy

LINK_QUERY_TOOL_NAME = "host_link_query"
LINK_RESOLVE_TOOL_NAME = "host_link_resolve"
LINK_DURABLE_RESOLVE_TOOL_NAME = "host_link_durable_resolve"
MAX_LIMIT = 50
MAX_LINKS = 16
MAX_HANDLE_LENGTH = 256
MAX_HANDLES = 256
HANDLE_TTL_SECONDS = 600.0
_SYSTEM_FIELDS = frozenset({"id", "key", "version", "tenant", "scope"})


class LinkReadRefused(Exception):
    """A uniform refusal; the reason stays on the protected host side."""

    def __init__(self, reason: str = "refused") -> None:
        super().__init__("link read refused")
        self.reason = reason


def _text(value: object, *, maximum: int = MAX_HANDLE_LENGTH) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > maximum
        or value != value.strip()
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)
    ):
        raise LinkReadRefused("arguments")
    return value


def _limit(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= MAX_LIMIT:
        raise LinkReadRefused("arguments")
    return value


def _boolean(value: object) -> bool:
    if not isinstance(value, bool):
        raise LinkReadRefused("arguments")
    return value


@dataclass(frozen=True, slots=True)
class _Handle:
    row: QueryRow[object]
    plan: LinkRoutePlan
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
    source: str
    target: str
    limit: int
    count: bool
    issued_at: float


_REFUSED = ToolReply(("link read refused",), is_error=True)
_STALE = ToolReply(("durable target stale",), is_error=True)


@final
class HostLinkReadToolset:
    """One Link page/resolve surface bound to one host session and channel."""

    def __init__(
        self,
        contract: LinkReadContract,
        *,
        durable_issuer: HostDurableLocatorIssuer | None = None,
        durable_resolver: HostDurableLocatorResolver | None = None,
        clock: Callable[[], float] = time.monotonic,
        handle_ttl: float = HANDLE_TTL_SECONDS,
        max_handles: int = MAX_HANDLES,
    ) -> None:
        if not isinstance(cast(object, contract), LinkReadContract):
            raise TypeError("a LinkReadContract is required.")
        if durable_issuer is not None and not isinstance(
            cast(object, durable_issuer), HostDurableLocatorIssuer
        ):
            raise TypeError("durable_issuer must be a HostDurableLocatorIssuer.")
        if durable_resolver is not None and not isinstance(
            cast(object, durable_resolver), HostDurableLocatorResolver
        ):
            raise TypeError("durable_resolver must be a HostDurableLocatorResolver.")
        if durable_resolver is not None and durable_resolver.authority is not contract.authority:
            raise ValueError("durable_resolver must share the contract authority.")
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
        self._contract = contract
        self._clock = clock
        self._handle_ttl = float(handle_ttl)
        self._max_handles = max_handles
        self._durable_issuer = durable_issuer
        self._durable_resolver = durable_resolver
        self._durable_origin = None if durable_issuer is None else durable_issuer.bind_origin()
        identities = tuple(resource.definition.identity for resource in contract.resources)
        query_definition = HostToolDefinition(
            name=LINK_QUERY_TOOL_NAME,
            description=(
                "Read one page of an allowlisted Link route for the bound host "
                "session, selecting an ordered Link sequence or a destination."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "source": {"type": "string", "enum": list(identities)},
                    "links": {"type": "array", "items": {"type": "string"}},
                    "target": {"type": "string", "enum": list(identities)},
                    "limit": {"type": "integer"},
                    "count": {"type": "boolean"},
                    "cursor": {"type": "string"},
                    **(
                        {
                            "durable": {"type": "boolean"},
                            "operation_ref": {"type": "string"},
                        }
                        if durable_issuer is not None
                        else {}
                    ),
                },
                "required": ["source", "limit", "count"],
                "additionalProperties": False,
            },
        )
        resolve_definition = HostToolDefinition(
            name=LINK_RESOLVE_TOOL_NAME,
            description=(
                "Resolve an opaque handle issued by an earlier authorized "
                "Link read only while its exact route and target policy remain live."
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
        )
        if durable_resolver is None:
            self._definitions = (query_definition, resolve_definition)
        else:
            self._definitions = (
                query_definition,
                resolve_definition,
                HostToolDefinition(
                    name=LINK_DURABLE_RESOLVE_TOOL_NAME,
                    description=(
                        "Resolve an opaque durable locator to its exact authorized "
                        "projection while current host enrollment and read policy allow it."
                    ),
                    parameters={
                        "type": "object",
                        "properties": {
                            "definition": {"type": "string", "enum": list(identities)},
                            "locator": {"type": "string"},
                            "current_state": {"type": "boolean"},
                        },
                        "required": ["definition", "locator"],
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
        """The exact Link read tool surface this host may register."""
        return self._definitions

    def exact_definitions(self) -> tuple[DefinitionKey, ...]:
        """The exact host-bound keys a direct consumer may name."""
        return tuple(resource.definition for resource in self._contract.resources)

    def bind(
        self,
        ticket: HostSession,
        *,
        child: str,
        channel: str,
        policy: HostPolicyAuthority,
    ) -> None:
        """Bind to one live session and channel before any Link read."""
        if self._ticket is not None:
            raise RuntimeError("Link read toolset is already bound to one session.")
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
        """Answer one accepted callback without leaking detail on refusal."""
        try:
            return self._dispatch(call, grants)
        except Exception:
            return _REFUSED

    def _dispatch(self, call: object, grants: object) -> ToolReply:
        if not isinstance(call, HostToolCall) or not isinstance(grants, SessionGrantSet):
            raise LinkReadRefused("arguments")
        if self._ticket is None or self._policy is None or self._boundary is None:
            raise LinkReadRefused("binding")
        if call.tool_name == LINK_QUERY_TOOL_NAME:
            return self.query(call.arguments, grants)
        if call.tool_name == LINK_RESOLVE_TOOL_NAME:
            return self.resolve(call.arguments, grants)
        if call.tool_name == LINK_DURABLE_RESOLVE_TOOL_NAME:
            return self.resolve_durable(call.arguments, grants)
        raise LinkReadRefused("tool")

    def _snapshot(
        self, arguments: Mapping[str, object], grants: SessionGrantSet
    ) -> HostReadSnapshot:
        assert self._ticket is not None and self._policy is not None
        assert self._boundary is not None
        try:
            snapshot = self._contract.authority.snapshot(
                self._policy,
                self._ticket,
                child=self._child,
                channel=self._channel,
                declared=arguments,
                boundary=self._boundary,
            )
        except (PolicyRefused, BoundaryRefused, TypeError, ValueError):
            raise LinkReadRefused("authority") from None
        if snapshot.live.subject != grants.subject or snapshot.live.tenant != grants.tenant:
            raise LinkReadRefused("binding")
        return snapshot

    def _resource(self, identity: object) -> LinkReadResource:
        if not isinstance(identity, str):
            raise LinkReadRefused("definition")
        for resource in self._contract.resources:
            if resource.definition.identity == identity:
                return resource
        raise LinkReadRefused("definition")

    def _lifecycle(self, definitions: tuple[DefinitionKey, ...]) -> LinkNodeLifecycleProof:
        active_set = getattr(self._contract.keys, "active_set", None)
        if not callable(active_set):
            raise LinkReadRefused("lifecycle")
        try:
            claims: dict[DefinitionKey, ActiveSetFilter] = {}
            for definition in definitions:
                claims[definition] = cast(ActiveSetFilter, active_set(definition))
            return issue_link_node_lifecycle(claims)
        except Exception:
            raise LinkReadRefused("lifecycle") from None

    def query(self, arguments: Mapping[str, object], grants: SessionGrantSet) -> ToolReply:
        """Read one governed page through the shared host query path."""
        keys = set(arguments)
        if not {"source", "limit", "count"} <= keys or keys - {
            "source",
            "links",
            "target",
            "limit",
            "count",
            "cursor",
            "durable",
            "operation_ref",
        }:
            raise LinkReadRefused("arguments")
        durable = _boolean(arguments["durable"]) if "durable" in arguments else False
        if durable and self._durable_issuer is None:
            raise LinkReadRefused("issuer")
        if durable:
            if "operation_ref" not in arguments:
                raise LinkReadRefused("arguments")
            operation_ref = _text(arguments["operation_ref"])
        elif "operation_ref" in arguments:
            raise LinkReadRefused("arguments")
        else:
            operation_ref = None
        source_resource = self._resource(arguments["source"])
        limit = _limit(arguments["limit"])
        count = _boolean(arguments["count"])
        has_links, has_target = "links" in arguments, "target" in arguments
        if has_links == has_target:
            raise LinkReadRefused("arguments")
        cursor_token = _text(arguments["cursor"]) if "cursor" in arguments else None
        snapshot = self._snapshot(arguments, grants)
        selected: list[BoundLink] = []
        if has_links:
            raw_links = arguments["links"]
            if isinstance(raw_links, str | bytes) or not isinstance(raw_links, Sequence):
                raise LinkReadRefused("arguments")
            links = tuple(_text(name) for name in cast(Sequence[object], raw_links))
            if not links or len(links) > MAX_LINKS:
                raise LinkReadRefused("arguments")
            selected = []
            current = source_resource.definition
            for name in links:
                matches = tuple(
                    edge for edge in self._contract.graph.outgoing(current) if edge.name == name
                )
                if len(matches) != 1:
                    raise LinkReadRefused("route")
                selected.append(matches[0])
                current = matches[0].target
            plan = plan_link_route(
                self._contract.graph,
                source_resource.definition,
                tuple(selected),
                authority=snapshot,
                capabilities=self._contract.adapter,
                max_hops=len(selected),
            )
        else:
            target_resource = self._resource(arguments["target"])
            plan = discover_link_route(
                self._contract.graph,
                source_resource.definition,
                target_resource.definition,
                authority=snapshot,
                capabilities=self._contract.adapter,
                limits=self._contract.discovery_limits,
            )
        target_resource = self._contract.resource(plan.target)
        if target_resource is None:
            raise LinkReadRefused("definition")
        definitions = (plan.source, *(edge.target for edge in plan.edges))
        grants_by_definition: dict[DefinitionKey, ReadGrant] = {}
        policies: dict[DefinitionKey, QueryPolicy] = {}
        for definition in definitions:
            grant, policy = snapshot.read_grant(definition), snapshot.query_policy(definition)
            if grant is None or policy is None:
                raise LinkReadRefused("authority")
            grants_by_definition[definition], policies[definition] = grant, policy
        principal = snapshot.principal(definitions)
        lifecycle = self._lifecycle(definitions)
        if principal is None:
            raise LinkReadRefused("authority")
        raw_cursor = (
            None
            if cursor_token is None
            else self._cursor(
                cursor_token, source_resource.definition, plan.target, limit, count, snapshot
            )
        )

        page: LinkRoutePage[object] = query_link_route(
            adapter=self._contract.adapter,
            plan=plan,
            principal=principal,
            grants=grants_by_definition,
            policies=policies,
            target_type=target_resource.target,
            authority=snapshot,
            limits=self._contract.limits,
            mapping_fingerprint=self._contract.mapping_fingerprint,
            observer=self._contract.observer,
            order=self._contract.order,
            cursor=raw_cursor,
            limit=limit,
            count_requested=count,
            codec=self._contract.codec,
            lifecycle=lifecycle,
        )
        issue_snapshot = snapshot
        if durable:
            issue_snapshot = self._snapshot(arguments, grants)
            if has_links:
                current_plan = plan_link_route(
                    self._contract.graph,
                    source_resource.definition,
                    tuple(selected),
                    authority=issue_snapshot,
                    capabilities=self._contract.adapter,
                    max_hops=len(selected),
                )
            else:
                current_plan = discover_link_route(
                    self._contract.graph,
                    source_resource.definition,
                    plan.target,
                    authority=issue_snapshot,
                    capabilities=self._contract.adapter,
                    limits=self._contract.discovery_limits,
                )
            if (
                current_plan.source != plan.source
                or current_plan.target != plan.target
                or current_plan.edges != plan.edges
            ):
                raise LinkReadRefused("route")
        for row in page.rows:
            self._authorized_row(row, target_resource, issue_snapshot)
        now = self._now()
        if durable:
            assert self._durable_issuer is not None and self._durable_origin is not None
            locators = self._durable_issuer.issue_page(
                page.rows,
                issue_snapshot,
                origin=self._durable_origin,
                operation_ref=cast(str, operation_ref),
            )
            rows = [{"locator": locator} for locator in locators]
        else:
            rows = [
                self._rendered(row, target_resource, issue_snapshot, now, plan) for row in page.rows
            ]
        next_cursor = (
            None
            if page.next_cursor is None
            else self._issue_cursor(
                page.next_cursor,
                source_resource.definition,
                plan.target,
                limit,
                count,
                issue_snapshot,
                now,
            )
        )
        return _reply({"rows": rows, "count": page.count, "next_cursor": next_cursor})

    def resolve(self, arguments: Mapping[str, object], grants: SessionGrantSet) -> ToolReply:
        """Resolve one opaque handle through the shared host route path."""
        if set(arguments) != {"definition", "handle"}:
            raise LinkReadRefused("arguments")
        resource = self._resource(arguments["definition"])
        token = _text(arguments["handle"])
        snapshot = self._snapshot(arguments, grants)
        handle = self._handle(token, resource.definition, snapshot)
        if handle.plan.target != resource.definition:
            raise LinkReadRefused("route")
        plan = plan_link_route(
            self._contract.graph,
            handle.plan.source,
            handle.plan.edges,
            authority=snapshot,
            capabilities=self._contract.adapter,
            max_hops=handle.plan.max_hops,
        )
        definitions = (plan.source, *(edge.target for edge in plan.edges))
        route_grants: dict[DefinitionKey, ReadGrant] = {}
        route_policies: dict[DefinitionKey, QueryPolicy] = {}
        for definition in definitions:
            grant, policy = snapshot.read_grant(definition), snapshot.query_policy(definition)
            if grant is None or policy is None:
                raise LinkReadRefused("authority")
            route_grants[definition], route_policies[definition] = grant, policy
        principal = snapshot.principal(definitions)
        lifecycle = self._lifecycle(definitions)
        if principal is None:
            raise LinkReadRefused("authority")
        try:
            route = execute_link_route(
                adapter=self._contract.adapter,
                plan=plan,
                principal=principal,
                grants=route_grants,
                policies=route_policies,
                target_type=resource.target,
                authority=snapshot,
                limits=self._contract.limits,
                observer=self._contract.observer,
                lifecycle=lifecycle,
            )
        except Exception:
            raise LinkReadRefused("route") from None
        if not any(
            route_row.definition == resource.definition
            and route_row.key == handle.row.key
            and route_row.instance_version == handle.row.instance_version
            for route_row in route.rows
        ):
            raise LinkReadRefused("route")
        grant, policy = route_grants[resource.definition], route_policies[resource.definition]
        row = self._contract.provider.resolve(handle.row.as_ref(), grant)
        if row is None:
            raise LinkReadRefused("grant")
        if (
            row.definition != resource.definition
            or row.key != handle.row.key
            or row.instance_version != handle.row.instance_version
        ):
            raise LinkReadRefused("revision")
        provenance = issued_provenance(row)
        if (
            provenance is None
            or provenance.tenant != snapshot.live.tenant
            or not (set(provenance.scopes) & set(grant.scopes))
        ):
            raise LinkReadRefused("scope")
        try:
            permitted = self._contract.keys.permits(row.definition, provenance.tenant, row.key)
        except Exception:
            raise LinkReadRefused("scope") from None
        if permitted is not True:
            raise LinkReadRefused("scope")
        visible = set(policy.visible_fields("projection")) | _SYSTEM_FIELDS
        try:
            logical = (
                row.values
                if self._contract.codec is None
                else self._contract.codec.decode_values(row.values)
            )
        except Exception:
            raise LinkReadRefused("projection") from None
        fields = {
            name: logical[name]
            for name in resource.projection
            if name in logical and name in visible
        }
        return _reply(
            {
                "definition": row.definition.identity,
                "key": row.key,
                "revision": row.instance_version,
                "fields": fields,
            }
        )

    def resolve_durable(
        self, arguments: Mapping[str, object], grants: SessionGrantSet
    ) -> ToolReply:
        """Resolve a locator through the host path and render its projection."""
        try:
            resolved = self.resolve_durable_object(arguments, grants)
        except DurableTargetStale:
            return _STALE
        resource = self._resource(arguments["definition"])
        fields = {
            name: resolved.values[name] for name in resource.projection if name in resolved.values
        }
        return _reply(
            {
                "definition": resolved.definition.identity,
                "key": resolved.key,
                "revision": resolved.revision,
                "fields": fields,
            }
        )

    def resolve_durable_object(
        self, arguments: Mapping[str, object], grants: SessionGrantSet
    ) -> DurableResolvedObject:
        """Resolve one locator to the fresh ref issued from its exact row."""
        keys = set(arguments)
        if not {"definition", "locator"} <= keys or keys - {
            "definition",
            "locator",
            "current_state",
        }:
            raise LinkReadRefused("arguments")
        resolver = self._durable_resolver
        if resolver is None:
            raise LinkReadRefused("tool")
        resource = self._resource(arguments["definition"])
        locator = _text(arguments["locator"])
        current_state = (
            _boolean(arguments["current_state"]) if "current_state" in arguments else False
        )
        snapshot = self._snapshot(arguments, grants)
        try:
            return resolver.resolve(
                locator,
                snapshot=snapshot,
                expected_definition=resource.definition,
                revision="current" if current_state else "exact",
            )
        except DurableTargetStale:
            raise
        except Exception:
            raise LinkReadRefused("resolve") from None

    def _authorized_row(
        self, row: QueryRow[object], resource: LinkReadResource, snapshot: HostReadSnapshot
    ) -> None:
        if row.definition != resource.definition:
            raise LinkReadRefused("definition")
        grant = snapshot.read_grant(resource.definition)
        provenance = issued_provenance(row)
        if (
            grant is None
            or provenance is None
            or provenance.tenant != snapshot.live.tenant
            or not (set(provenance.scopes) & set(grant.scopes))
        ):
            raise LinkReadRefused("scope")
        try:
            permitted = self._contract.keys.permits(row.definition, provenance.tenant, row.key)
        except Exception:
            raise LinkReadRefused("scope") from None
        if permitted is not True:
            raise LinkReadRefused("scope")

    def _rendered(
        self,
        row: QueryRow[object],
        resource: LinkReadResource,
        snapshot: HostReadSnapshot,
        now: float,
        plan: LinkRoutePlan,
    ) -> dict[str, object]:
        fields = {name: row.values[name] for name in resource.projection if name in row.values}
        return {
            "definition": row.definition.identity,
            "key": row.key,
            "revision": row.instance_version,
            "fields": fields,
            "handle": self._issue_handle(row, resource.definition, plan, snapshot, now),
        }

    def _issue_handle(
        self,
        row: QueryRow[object],
        definition: DefinitionKey,
        plan: LinkRoutePlan,
        snapshot: HostReadSnapshot,
        now: float,
    ) -> str:
        token = "hlref_" + secrets.token_urlsafe(24)
        self._prune()
        while len(self._handles) >= self._max_handles:
            self._handles.pop(next(iter(self._handles)), None)
        self._handles[token] = _Handle(
            row,
            plan,
            cast(HostSession, self._ticket),
            self._child,
            self._channel,
            snapshot.live.subject,
            snapshot.live.tenant,
            definition.identity,
            now,
        )
        return token

    def _issue_cursor(
        self,
        cursor: str,
        source: DefinitionKey,
        target: DefinitionKey,
        limit: int,
        count: bool,
        snapshot: HostReadSnapshot,
        now: float,
    ) -> str:
        token = "hlcur_" + secrets.token_urlsafe(24)
        self._prune()
        while len(self._cursors) >= self._max_handles:
            self._cursors.pop(next(iter(self._cursors)), None)
        self._cursors[token] = _Cursor(
            cursor,
            cast(HostSession, self._ticket),
            self._child,
            self._channel,
            snapshot.live.subject,
            snapshot.live.tenant,
            source.identity,
            target.identity,
            limit,
            count,
            now,
        )
        return token

    def _handle(self, token: str, definition: DefinitionKey, snapshot: HostReadSnapshot) -> _Handle:
        self._prune()
        handle = self._handles.get(token)
        if (
            handle is None
            or not self._bound_common(handle, snapshot)
            or handle.definition != definition.identity
        ):
            raise LinkReadRefused("handle")
        return handle

    def _cursor(
        self,
        token: str,
        source: DefinitionKey,
        target: DefinitionKey,
        limit: int,
        count: bool,
        snapshot: HostReadSnapshot,
    ) -> str:
        self._prune()
        cursor = self._cursors.get(token)
        if (
            cursor is None
            or not self._bound_common(cursor, snapshot)
            or cursor.source != source.identity
            or cursor.target != target.identity
            or cursor.limit != limit
            or cursor.count is not count
        ):
            raise LinkReadRefused("cursor")
        return cursor.cursor

    def _bound_common(self, item: _Handle | _Cursor, snapshot: HostReadSnapshot) -> bool:
        return (
            item.ticket is self._ticket
            and item.child == self._child
            and item.channel == self._channel
            and item.subject == snapshot.live.subject
            and item.tenant == snapshot.live.tenant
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
            raise LinkReadRefused("unavailable") from None
        if now != now or now in (float("inf"), float("-inf")):
            raise LinkReadRefused("unavailable")
        return now


def _reply(payload: Mapping[str, object]) -> ToolReply:
    try:
        text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    except (TypeError, ValueError, UnicodeEncodeError):
        raise LinkReadRefused("projection") from None
    return ToolReply((text,))


__all__ = [
    "HANDLE_TTL_SECONDS",
    "LINK_DURABLE_RESOLVE_TOOL_NAME",
    "LINK_QUERY_TOOL_NAME",
    "LINK_RESOLVE_TOOL_NAME",
    "LinkReadContract",
    "LinkReadRefused",
    "LinkReadResource",
    "HostLinkReadToolset",
    "MAX_HANDLES",
    "MAX_HANDLE_LENGTH",
    "MAX_LIMIT",
    "MAX_LINKS",
    "RowResolver",
]
