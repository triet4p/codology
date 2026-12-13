# Host tool consumer (reference client)

A separate distribution: a typed Python client for the tools a host
publishes through its tool catalog. It is a reference for consumer
authors, not part of the core wheel: install it as its own wheel, in its
own environment, next to `codology`. The client imports no core module
at runtime — the publication entries and the injected dispatcher's
plain reply data are the whole contract — so a base install pulls in
neither the host authority stack nor any integration dependency.

## Use it

The host owns the declarations, the session, the grants and the catalog.
It hands this client the catalog *publication* (plain JSON-shaped
entries) and a dispatcher that routes a call into the catalog on the host
side of the seam — grants never cross into the client:

```python
from host_tool_consumer import (
    HostToolClient,
    InvokeInput,
    PreviewInput,
    QueryInput,
)

client = HostToolClient(publication=catalog.publication(), dispatch=host_dispatch)

page = client.query(QueryInput(definition="procurement.purchase_order", limit=10))
order_handle = page["rows"][0]["handle"]

preview = client.preview(
    PreviewInput(
        order_handle=order_handle,
        budget_handle=budget_handle,
        reason="approved for the isolated case",
        amount_minor=40_000,
        limit_handle=limit_handle,
    )
)

committed = client.invoke(
    InvokeInput(
        order_handle=order_handle,
        budget_handle=budget_handle,
        reason="approved for the isolated case",
        request_key="req-1",
        amount_minor=40_000,
        limit_handle=limit_handle,
    )
)
```

Only the names in the publication can be dispatched, and every call is
validated against the published schema first: required fields, no
undeclared fields (`additionalProperties: false`), JSON types and declared
enums. A failure raises `ClientInputRefused` before anything is
dispatched. A dispatched call the host refuses raises `ToolCallRefused`
with the host's uniform reply.

## What this client is not

- It holds no session, grant, principal, tenant or scope, and it imports
  no core module at all. The host wraps its catalog dispatch behind the
  injected dispatcher; correlation ids, grants and wire types never
  cross into the client.
- Client validation is not enforcement. It grants nothing: each callback
  still passes the host's live session, policy, operation and
  result-read gates, and the host revalidates arguments that arrive by
  any other route.
- It writes nothing itself. Reads and previews observe only; an invoke
  commits through the host's pinned Action path or not at all.

## Optional pydantic integration

The base client needs only the standard library. Installing the
`integration` extra adds strict pydantic models that convert to the same
typed inputs:

```python
from host_tool_consumer.pydantic_inputs import InvokeRequest

request = InvokeRequest(
    order_handle=order_handle,
    budget_handle=budget_handle,
    reason="approved for the isolated case",
    request_key="req-1",
    amount_minor=40_000,
    limit_handle=limit_handle,
)
committed = client.invoke(request.to_input())
```
