"""Consumer surface for governed reads.

The consumer calls only allowlisted host tools through their public dispatch
entry point. It has no SQL, no provider, no principal and no grant creation.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import cast

from codology import DefinitionKey
from codology.host_function_read import FUNCTION_TOOL_NAME
from codology.host_link_read import (
    HANDLE_TTL_SECONDS,
    LINK_QUERY_TOOL_NAME,
    LINK_RESOLVE_TOOL_NAME,
    MAX_LIMIT,
    MAX_LINKS,
)
from codology.host_rpc import HostToolCall, HostToolDefinition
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
    """One governed page: authorized rows, whole-set count and opaque cursor."""

    rows: tuple[ReadRow, ...]
    count: int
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

    def _dispatch(self, tool_name: str, arguments: Mapping[str, object]) -> dict[str, object]:
        call_id = f"guide-{self._next_call()}"
        call = HostToolCall(call_id, "toolu-" + call_id, tool_name, dict(arguments))
        toolset = (
            self.host.function_tools if tool_name == FUNCTION_TOOL_NAME else self.host.link_tools
        )
        if toolset is None:
            raise RouteUnavailable("the requested tool is not available.")
        reply = toolset.dispatch(call, self.host.grants)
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
        if (links is None) == (target is None):
            raise ValueError("supply either a Link chain or a target type.")
        arguments: dict[str, object] = {
            "source": source.identity,
            "limit": limit,
            "count": count,
        }
        if links is not None:
            arguments["links"] = tuple(links)
        if target is not None:
            arguments["target"] = target.identity
        if cursor is not None:
            arguments["cursor"] = cursor
        return self._page(self._dispatch(LINK_QUERY_TOOL_NAME, arguments))

    @staticmethod
    def _page(payload: Mapping[str, object]) -> LinkPage:
        rows = tuple(
            ReadRow(
                cast(str, cast(Mapping[str, object], row)["key"]),
                cast(Mapping[str, object], cast(Mapping[str, object], row)["fields"]),
                cast(str, cast(Mapping[str, object], row)["handle"]),
            )
            for row in cast(Sequence[object], payload["rows"])
        )
        cursor = payload["next_cursor"]
        return LinkPage(
            rows,
            cast(int, payload["count"]),
            None if cursor is None else cast(str, cursor),
        )

    def resolve(self, definition: DefinitionKey, handle: str) -> ResolvedRow:
        """Resolve an opaque handle issued by an earlier authorized read."""
        payload = self._dispatch(
            LINK_RESOLVE_TOOL_NAME,
            {"definition": definition.identity, "handle": handle},
        )
        return ResolvedRow(cast(str, payload["key"]), cast(Mapping[str, object], payload["fields"]))

    def call_function(self, **arguments: object) -> FunctionCall:
        """Call the one exported Function allowlisted by this host."""
        payload = self._dispatch(FUNCTION_TOOL_NAME, {"arguments": dict(arguments)})
        return FunctionCall(
            cast(str, payload["function"]),
            payload["result"],
            cast(str, payload["call_id"]),
        )

    def inspect(self) -> Inspection:
        """Disclose only the allowlisted tool names, arguments and hard limits."""
        tools: list[HostToolDefinition] = list(self.host.link_tools.definitions())
        if self.host.function_tools is not None:
            tools.extend(self.host.function_tools.definitions())
        return Inspection(
            self.host.spec.name,
            tuple(
                ToolInspect(
                    tool.name,
                    tuple(
                        sorted(cast(Mapping[str, object], tool.parameters.get("properties", {})))
                    ),
                )
                for tool in tools
            ),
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
