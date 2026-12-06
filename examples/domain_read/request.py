"""The logical queue request shared by every domain and physical layout.

The Function handler and the Python consumer build the same normalized
request. It names contract fields, never a table, column, grant or member.
"""

from __future__ import annotations

from codology.host.read.function_call import FunctionContext
from codology.host.read.function_set_read import FunctionSetPage
from codology.read.query import Comparison, OrderBy
from codology.read.set_read_contract import SetReadRequest

PROJECTION = ("status", "submitted_at")
PENDING = "PENDING_REVIEW"
LIMIT = 2


def queue_request(
    cursor: str | None = None,
    *,
    status: str = PENDING,
    limit: int = LIMIT,
    count_requested: bool = True,
) -> SetReadRequest:
    """Build one logical whole-set request over the exact pinned members."""
    return SetReadRequest(
        projection=PROJECTION,
        order=OrderBy("submitted_at", "asc"),
        predicate=Comparison("status", "==", status),
        limit=limit,
        count_requested=count_requested,
        cursor=cursor,
    )


def read_declared_queue(ctx: FunctionContext, cursor: str) -> FunctionSetPage:
    """Read one Function page through the context's pinned whole-set gate."""
    return ctx.read_set(queue_request(cursor or None))


__all__ = ["PROJECTION", "PENDING", "queue_request", "read_declared_queue"]
