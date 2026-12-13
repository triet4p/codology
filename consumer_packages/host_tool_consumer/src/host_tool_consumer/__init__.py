"""Reference typed client for host-published tools, outside the core wheel.

A host builds a tool catalog, publishes its JSON entries, and injects a
dispatcher that routes calls into the catalog on the host side of the seam.
This package validates typed business input against the published schemas
and dispatches through that seam only: it imports no host session, policy
or wiring internals, holds no grants, and repeats no host policy. A client
refusal means the input never left the client; a host refusal means the
host's own live gates refused it — the two are never conflated.

The base client is stdlib-only. The optional ``integration`` extra adds
strict pydantic models (:mod:`host_tool_consumer.pydantic_inputs`) that
convert to the same typed inputs.
"""

from host_tool_consumer.client import (
    INVOKE_TOOL_NAME,
    PREVIEW_TOOL_NAME,
    QUERY_TOOL_NAME,
    RESOLVE_TOOL_NAME,
    HostToolClient,
    ToolCallRefused,
    ToolDispatcher,
    ToolReplyData,
)
from host_tool_consumer.inputs import (
    ClientInputRefused,
    InvokeInput,
    PreviewInput,
    QueryInput,
    ResolveInput,
)

__all__ = [
    "INVOKE_TOOL_NAME",
    "PREVIEW_TOOL_NAME",
    "QUERY_TOOL_NAME",
    "RESOLVE_TOOL_NAME",
    "ClientInputRefused",
    "HostToolClient",
    "InvokeInput",
    "PreviewInput",
    "QueryInput",
    "ResolveInput",
    "ToolCallRefused",
    "ToolDispatcher",
    "ToolReplyData",
]
