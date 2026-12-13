"""Optional pydantic models for the typed business inputs.

This module is the integration extra surface: it is importable only when
the ``integration`` dependency (pydantic) is installed, and the base client
needs none of it. The models are strict (no string-to-int coercion, no
undeclared fields) and convert to the stdlib typed inputs the client
dispatches, so both validation layers — pydantic here, the published
schema in the client, then the host — stay in that order.
"""

from __future__ import annotations

try:
    from pydantic import BaseModel, ConfigDict, StrictBool, StrictInt, StrictStr
except ImportError as exc:  # pragma: no cover - exercised by the base install
    raise ImportError(
        "host_tool_consumer.pydantic_inputs requires the 'integration' extra "
        "(pydantic); install codology-host-tool-consumer[integration]"
    ) from exc

from host_tool_consumer.inputs import (
    InvokeInput,
    PreviewInput,
    QueryInput,
    ResolveInput,
)


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class QueryRequest(_StrictModel):
    definition: StrictStr
    limit: StrictInt
    count: StrictBool = True
    cursor: StrictStr | None = None

    def to_input(self) -> QueryInput:
        """Return the stdlib typed input for this request."""
        return QueryInput(
            definition=self.definition,
            limit=self.limit,
            count=self.count,
            cursor=self.cursor,
        )


class ResolveRequest(_StrictModel):
    definition: StrictStr
    handle: StrictStr

    def to_input(self) -> ResolveInput:
        """Return the stdlib typed input for this request."""
        return ResolveInput(definition=self.definition, handle=self.handle)


class PreviewRequest(_StrictModel):
    order_handle: StrictStr
    budget_handle: StrictStr
    reason: StrictStr
    amount_minor: StrictInt | None = None
    limit_handle: StrictStr | None = None

    def to_input(self) -> PreviewInput:
        """Return the stdlib typed input for this request."""
        return PreviewInput(
            order_handle=self.order_handle,
            budget_handle=self.budget_handle,
            reason=self.reason,
            amount_minor=self.amount_minor,
            limit_handle=self.limit_handle,
        )


class InvokeRequest(_StrictModel):
    order_handle: StrictStr
    budget_handle: StrictStr
    reason: StrictStr
    request_key: StrictStr
    amount_minor: StrictInt | None = None
    limit_handle: StrictStr | None = None

    def to_input(self) -> InvokeInput:
        """Return the stdlib typed input for this request."""
        return InvokeInput(
            order_handle=self.order_handle,
            budget_handle=self.budget_handle,
            reason=self.reason,
            request_key=self.request_key,
            amount_minor=self.amount_minor,
            limit_handle=self.limit_handle,
        )
