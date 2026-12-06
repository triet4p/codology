"""Consumer surface for governed reads.

The consumer receives only its host-issued :class:`GovernedReader` for reads
and resolves; it has no SQL, no provider, no principal and no grant creation.
The Function call still uses the host's allowlisted callback tool, which is a
separate read surface.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import cast

from codology import DefinitionKey
from codology.errors import CodologyError
from codology.host_function_read import FUNCTION_TOOL_NAME
from codology.host_link_read import HANDLE_TTL_SECONDS, MAX_LIMIT, MAX_LINKS
from codology.host.rpc import HostToolCall
from examples.governed_read import wiring
from examples.governed_read.wiring import ExampleHost


class RouteUnavailable(Exception):
    """A uniform, value-free refusal from one governed read tool."""


@dataclass(frozen=True, slots=True)
class ReadRow:
    """One typed destination row and its opaque resolution handle."""

    key: str
    fields: Mapping[str, object]
    handle: str


@dataclass(frozen=True, slots=True)
class LinkPage:
    """One governed page: authorized rows, optional whole-set count, cursor."""

    rows: tuple[ReadRow, ...]
    count: int | None
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class ResolvedRow:
    """The currently authorized projection of an issued destination ref."""

    key: str
    fields: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class FunctionCall:
    """A redacted Function result with value-free provenance."""

    function: str
    result: object
    call_id: str


@dataclass(frozen=True, slots=True)
class ToolInspect:
    name: str
    arguments: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Inspection:
    domain: str
    tools: tuple[ToolInspect, ...]
    limits: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class FlowReport:
    """The observable outcome of one reproducible consumer flow."""

    domain: str
    inspect: Inspection
    explicit: LinkPage
    discovered: LinkPage
    resolved: ResolvedRow
    ambiguity: Mapping[str, object]
    no_path: Mapping[str, object]
    function: FunctionCall | None


@dataclass(slots=True)
class GovernedReadConsumer:
    """One session-bound consumer; safe to reuse across pages and domains."""

    host: ExampleHost
    _call_count: int = field(default=0, repr=False, compare=False)

    def _call_function(self, arguments: Mapping[str, object]) -> dict[str, object]:
        assert self.host.function_tools is not None
        call_id = f"guide-{self._next_call()}"
        call = HostToolCall(call_id, "toolu-" + call_id, FUNCTION_TOOL_NAME, dict(arguments))
        reply = self.host.function_tools.dispatch(call, self.host.grants)
        if reply.is_error or not reply.texts:
            raise RouteUnavailable("the requested read is not available.")
        body = json.loads(reply.texts[0])
        if not isinstance(body, dict):
            raise RouteUnavailable("the requested read is not available.")
        return cast(dict[str, object], body)

    def _next_call(self) -> int:
        self._call_count += 1
        return self._call_count

    def read(
        self,
        source: DefinitionKey,
        *,
        links: Sequence[str] | None = None,
        target: DefinitionKey | None = None,
        limit: int = 10,
        count: bool = True,
        cursor: str | None = None,
    ) -> LinkPage:
        """Read one page by an explicit Link chain or by source/target discovery."""
        try:
            page = self.host.reader.read(
                source,
                links=links,
                target=target,
                limit=limit,
                count=count,
                cursor=cursor,
            )
        except CodologyError:
            raise RouteUnavailable("the requested read is not available.") from None
        return LinkPage(
            tuple(ReadRow(row.key, row.fields, row.handle or "") for row in page.rows),
            page.count,
            page.next_cursor,
        )

    def resolve(self, definition: DefinitionKey, handle: str) -> ResolvedRow:
        """Resolve an opaque handle issued by an earlier authorized read."""
        try:
            row = self.host.reader.resolve(definition, handle)
        except CodologyError:
            raise RouteUnavailable("the requested read is not available.") from None
        return ResolvedRow(row.key, row.fields)

    def call_function(self, **arguments: object) -> FunctionCall:
        """Call the one exported Function allowlisted by this host."""
        if self.host.function_tools is None:
            raise RouteUnavailable("the requested tool is not available.")
        payload = self._call_function({"arguments": dict(arguments)})
        return FunctionCall(
            cast(str, payload["function"]),
            payload["result"],
            cast(str, payload["call_id"]),
        )

    def inspect(self) -> Inspection:
        """Disclose only the allowlisted tool names, arguments and hard limits."""
        tools = [
            ToolInspect(tool.name, tool.arguments) for tool in self.host.reader.inspect().tools
        ]
        if self.host.function_tools is not None:
            tools.extend(
                ToolInspect(
                    tool.name,
                    tuple(
                        sorted(cast(Mapping[str, object], tool.parameters.get("properties", {})))
                    ),
                )
                for tool in self.host.function_tools.definitions()
            )
        return Inspection(
            self.host.spec.name,
            tuple(tools),
            {
                "max_limit": MAX_LIMIT,
                "max_links": MAX_LINKS,
                "handle_ttl_seconds": HANDLE_TTL_SECONDS,
                "max_depth": self.host.limits.max_depth,
                "max_rows": self.host.limits.max_rows,
                "discovery_max_depth": self.host.discovery_limits.max_depth,
            },
        )

    def run_flow(self) -> FlowReport:
        """Reproduce the author/wiring-to-consumer flow for either domain."""
        spec = self.host.spec
        explicit = self.read(spec.source, links=spec.links, count=True)
        discovered = self.read(spec.source, target=spec.target, count=True)
        resolved = self.resolve(spec.target, explicit.rows[0].handle)

        ambiguity: dict[str, object] = {"declared": spec.alternate is not None}
        if spec.alternate is not None:
            wiring.grant_alternate(self.host)
            try:
                self.read(spec.source, target=spec.target)
                ambiguity["discovery"] = "unexpected-unique-route"
            except RouteUnavailable:
                ambiguity["discovery"] = "refused"
            retry = self.read(spec.source, links=spec.alternate)
            ambiguity["retry"] = tuple(row.key for row in retry.rows)
            wiring.revoke_alternate(self.host)

        no_path: dict[str, object] = {}
        try:
            self.read(spec.no_path_source, target=spec.no_path_target)
            no_path["result"] = "unexpected-route"
        except RouteUnavailable as refusal:
            no_path["result"] = "refused"
            no_path["detail"] = str(refusal)

        function = self.call_function() if self.host.function_tools is not None else None
        return FlowReport(
            spec.name,
            self.inspect(),
            explicit,
            discovered,
            resolved,
            ambiguity,
            no_path,
            function,
        )


def run(host: ExampleHost) -> FlowReport:
    """Run the flow for one already wired host."""
    return GovernedReadConsumer(host).run_flow()


__all__ = [
    "FlowReport",
    "FunctionCall",
    "GovernedReadConsumer",
    "Inspection",
    "LinkPage",
    "ReadRow",
    "ResolvedRow",
    "RouteUnavailable",
    "ToolInspect",
    "run",
]
