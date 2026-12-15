"""AI consumer build: the instructions the host parent gives its child.

This module is the whole consumer-side build for the AI slice. It contains
only the bound requester tool names, the fixed business inputs of the one
pinned journey, and the instruction text the host sends to the model child
over the session-bound channel. It imports nothing outside the standard
library, it names no data-access mechanism, and it carries no approval
policy: which tool the model may call next is decided by the host binding
for its session, and whether an invocation proceeds is decided by the host
at call time. The text below tells the model the order of its calls; the
model still chooses every tool call itself, and every call is re-authorized
live by the host before dispatch.
"""

from __future__ import annotations

QUERY_TOOL = "host_read_query"
RESOLVE_TOOL = "host_read_resolve"
INVOKE_TOOL = "host_business_invoke"
FUNCTION_TOOL = "host_function_call"
RECORD_TOOL = "host_business_record"

# The exact tool surface bound to the AI session (requester side only).
BOUND_TOOLS = (QUERY_TOOL, RESOLVE_TOOL, INVOKE_TOOL, FUNCTION_TOOL, RECORD_TOOL)

ORDER_DEFINITION = "procurement.purchase_order"

INVOKE_REASON = "budget approval requested"
INVOKE_REQUEST_KEY = "tenant-a:ai-requester:approve:PO-1:t06-live-1"


def build_prompt() -> str:
    """Return the single host instruction for one model turn."""
    return (
        "You are a requesting client of a host tool surface. Work in order and "
        "call each listed tool exactly once, waiting for its result each time:\n"
        f'1. Call {QUERY_TOOL} with {{"definition": "{ORDER_DEFINITION}", '
        '"limit": 10, "count": true}.\n'
        f"2. Call {RESOLVE_TOOL} with the definition and the handle returned "
        "by step 1.\n"
        f'3. Call {FUNCTION_TOOL} with {{"arguments": {{}}}}.\n'
        f"4. Call {INVOKE_TOOL} with the handle from step 1 as order_handle, "
        f'reason "{INVOKE_REASON}" and request_key "{INVOKE_REQUEST_KEY}".\n'
        "Send no other arguments to any tool. Call no other tool. Stop as soon "
        "as the step 4 tool returns, and reply with its status only."
    )


__all__ = [
    "BOUND_TOOLS",
    "FUNCTION_TOOL",
    "INVOKE_REASON",
    "INVOKE_REQUEST_KEY",
    "INVOKE_TOOL",
    "ORDER_DEFINITION",
    "QUERY_TOOL",
    "RECORD_TOOL",
    "RESOLVE_TOOL",
    "build_prompt",
]
