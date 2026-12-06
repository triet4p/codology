"""A shipped consumer of the logical read schema on a real SQLite query result.

The field grant in this module is an in-process fixture policy. It is an input
to the public projection API, not evidence of a host authority integration, a
query-gate field policy or typed-object materialization.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import cast

from codology import (
    Capability,
    Deployment,
    Enlistment,
    FieldAuthority,
    FieldGrant,
    FieldSpec,
    LogicalSchema,
    OrderBy,
    Principal,
    ProjectedPage,
    Provider,
    ReadGrant,
    ReadRequest,
    project_resolved,
    query_projection,
)
from codology.actions.binding import BoundAction, bind_action
from codology.actions.engine import HandlerCtx, ResolvedObject, invoke
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.declarations import Action, Module, ObjectRef, ObjectType
from codology.model.linking import LinkedDeclarations, link
from codology.model.loading import ModuleDeclarations, load
from codology.model.snapshot import DefinitionKey, Snapshot, snapshot
from codology.read.mapping import ResourceBinding

ORDER = DefinitionKey("logical.purchase_order", "1.0.0")
READ = DefinitionKey("logical.read_order", "1.0.0")
SESSION = "sqlite:logical"
TENANT = "tenant-a"
SCOPE = "team-1"
PERMISSION = "logical.read"

_SCHEMA = """
CREATE TABLE purchase_orders (
    id TEXT PRIMARY KEY,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    status TEXT NOT NULL,
    note TEXT,
    tax_id TEXT NOT NULL,
    version INTEGER NOT NULL
);
"""

_ROWS = (
    ("PO-1", TENANT, SCOPE, "PENDING_APPROVAL", None, "TAX-1", 1),
    ("PO-2", TENANT, SCOPE, "APPROVED", "ready", "TAX-2", 1),
    ("PO-9", "tenant-b", SCOPE, "PENDING_APPROVAL", None, "TAX-9", 1),
)


class PurchaseOrder(ObjectType):
    """One logical order; the restricted tax field is declared, not granted."""

    identity = "logical.purchase_order"
    version = "1.0.0"
    status: str
    note: str | None
    tax_id: str


ORDER_SCHEMA = LogicalSchema(
    ORDER,
    PurchaseOrder,
    {
        "status": FieldSpec(
            lambda value: type(value) is str,
            descriptive={"description": "order state"},
        ),
        "note": FieldSpec(lambda value: type(value) is str, required=False, nullable=True),
        "tax_id": FieldSpec(
            lambda value: type(value) is str,
            descriptive={"sensitivity": "restricted"},
        ),
    },
)


class ReadOrder(Action):
    """A declared action whose handler consumes the projected view of a row."""

    identity = "logical.read_order"
    version = "1.0.0"
    order: ObjectRef[PurchaseOrder]
    reads = (PurchaseOrder,)
    writes = (PurchaseOrder,)
    permission = PERMISSION

    def handler(self, ctx: HandlerCtx, order: PurchaseOrder) -> None:
        resolved = cast(ResolvedObject[PurchaseOrder], order)
        view = project_resolved(
            ORDER_SCHEMA,
            resolved,
            ReadRequest(("status", "note")),
            fixture_authority(),
        )
        ctx.require(view.status == "PENDING_APPROVAL", reason="not_pending")
        ctx.require(view.note is None, reason="nullable_null_lost")
        ctx.require(
            view.describe()["status"]["description"] == "order state",
            reason="projection_metadata_lost",
        )
        ctx.require(not hasattr(view, "tax_id"), reason="hidden_field_exposed")
        ctx.uow.register_mutation(
            order,
            status=view.status,
            expectedVersion=resolved.version,
        )


class Logical(Module):
    """Owner of the example definitions."""

    identity = "logical"
    version = "1.0.0"
    exports = (PurchaseOrder, ReadOrder)


def fixture_authority() -> FieldGrant:
    """The fixture's in-process field policy; never a substitute for host policy."""
    return FieldGrant(ORDER, frozenset({"status", "note"}))


def build_database(path: Path) -> Path:
    """Create a fresh, file-backed SQLite fixture with a row from another tenant."""
    target = Path(path)
    if target.exists():
        target.unlink()
    target.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(target)) as connection:
        connection.executescript(_SCHEMA)
        connection.executemany(
            "INSERT INTO purchase_orders (id, tenant, scope, status, note, tax_id, version) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            _ROWS,
        )
        connection.commit()
    return target


def provider(database: Path) -> SQLiteProvider:
    """Open the real file-backed adapter with the declared resource binding."""
    return SQLiteProvider(
        database,
        SESSION,
        (
            ResourceBinding(
                ORDER.identity,
                ORDER.version,
                "purchase_orders",
                ("status", "note", "tax_id"),
                tenant_column="tenant",
                scope_column="scope",
            ),
        ),
    )


def principal() -> Principal:
    """A reader who holds the declared invoke permission."""
    return Principal("reader", TENANT, frozenset({PERMISSION}))


def read_grant() -> ReadGrant:
    """The narrow, version-explicit read grant issued for this request."""
    return ReadGrant(principal().identity, ORDER, TENANT, (SCOPE,), PERMISSION)


def linked_graph() -> LinkedDeclarations:
    """Load and link the example definitions without running a handler."""
    return link(load(ModuleDeclarations(Logical, (PurchaseOrder, ReadOrder))))


def published_snapshot() -> Snapshot:
    """Publish the linked graph so binding can look up the exact revision."""
    return snapshot(linked_graph())


def bound_read() -> BoundAction:
    """Bind the action against a deployment that owns the resource."""
    deployment = Deployment(
        providers=(Provider("logical-db", "sqlite", frozenset({Capability.ATOMIC_TRANSACTION})),),
        enlistments=(Enlistment(ORDER.identity, "logical-db", SESSION),),
        delegations=(),
    )
    return bind_action(published_snapshot(), deployment, READ)


def read_projection(database: Path, authority: FieldAuthority | None) -> ProjectedPage:
    """Public read consumer: authorized query rows projected through the schema."""
    return query_projection(
        provider=provider(database),
        principal=principal(),
        grant=read_grant(),
        schema=ORDER_SCHEMA,
        request=ReadRequest(("status", "note")),
        authority=authority,
        order=OrderBy("status"),
        count_requested=True,
    )


def invoke_read(database: Path, ref: object) -> str:
    """Public handler consumer: invoke the declared action on a query-issued ref."""
    result = invoke(
        linked=linked_graph(),
        action=READ,
        bound=bound_read(),
        provider=provider(database),
        principal=principal(),
        grants={ORDER: read_grant()},
        parameters={"order": ref},
    )
    return str(result.attempt.code)


__all__ = [
    "ORDER",
    "ORDER_SCHEMA",
    "READ",
    "ReadOrder",
    "build_database",
    "fixture_authority",
    "invoke_read",
    "linked_graph",
    "principal",
    "provider",
    "read_grant",
    "read_projection",
]
