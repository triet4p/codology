"""The logical queue request shared by the baseline and extended contracts.

The Function handlers and any host consumer build the same normalized
request. It names contract fields only, never a table, column, grant or
member, so the additive fields of the extended contract can never enter the
projection, predicate, order, count or Function input through this module.
"""

from __future__ import annotations

from codology.host.read.function_call import FunctionContext
from codology.host.read.function_set_read import FunctionSetPage
from codology.read.query import Comparison, OrderBy
from codology.read.set_read_contract import SetReadRequest

PROJECTION = ("status", "submitted_at")
PREDICATE_FIELD = "status"
PREDICATE_VALUE = "PENDING_REVIEW"
ORDER_FIELD = "submitted_at"
ORDER_DIRECTION = "asc"
LIMIT = 2


def queue_request(
    cursor: str | None = None,
    *,
    status: str = PREDICATE_VALUE,
    limit: int = LIMIT,
    count_requested: bool = True,
) -> SetReadRequest:
    """Build one logical whole-set request over the exact pinned contract."""
    return SetReadRequest(
        projection=PROJECTION,
        order=OrderBy(ORDER_FIELD, ORDER_DIRECTION),
        predicate=Comparison(PREDICATE_FIELD, "==", status),
        limit=limit,
        count_requested=count_requested,
        cursor=cursor,
    )


def read_declared_queue(ctx: FunctionContext, cursor: str) -> FunctionSetPage:
    """Read one Function page through the context's pinned whole-set gate."""
    return ctx.read_set(queue_request(cursor or None))


__all__ = [
    "LIMIT",
    "ORDER_DIRECTION",
    "ORDER_FIELD",
    "PREDICATE_FIELD",
    "PREDICATE_VALUE",
    "PROJECTION",
    "queue_request",
    "read_declared_queue",
]
