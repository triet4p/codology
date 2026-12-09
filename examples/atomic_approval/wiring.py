"""Wiring for the executable Procurement/Finance example: graph, plan, principals.

This module is host configuration. It composes the tier-2 declarations from
``examples.procurement_finance.runtime`` through Load, Link, Snapshot and
deployment binding, then exposes the adapter, principals and host-issued read
grants a caller needs. It contains no business rule: permission checks, budget
arithmetic and writes live in the declared handlers and the engine.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

from codology import (
    EXECUTION_READ_PERMISSION,
    BoundAction,
    Capability,
    DefinitionKey,
    DelegationGrant,
    DelegationPrincipal,
    Deployment,
    Enlistment,
    FieldGrant,
    KeyAuthority,
    KeyEntry,
    LinkedDeclarations,
    ModuleDeclarations,
    ObjectMaterializationError,
    Principal,
    Provider,
    ReadGrant,
    Snapshot,
    bind_action,
    link,
    load,
    snapshot,
)
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.sqlite.storage import StorageBinding, StorageBoundProvider
from codology.adapters.sqlite.typed_provider import (
    ObjectMaterializer,
    ObjectReadGate,
    inspect_unique_key,
)
from codology.adapters.value_codec import (
    DecimalSpec,
    DecimalUnit,
    MoneySpec,
    ValueCodec,
)
from codology.host.authority.keys import HostKeyRegistry
from codology.model.value_types import LogicalType
from codology.read.mapping import ResourceBinding
from codology.read.query_policy import FieldQueryAuthority, QueryPolicy, issue_query_policy
from codology.read.schema import FieldSpec, LogicalSchema
from examples.procurement_finance import runtime

ORDER_KEY = DefinitionKey("procurement.purchase_order", "1.0.0")
BUDGET_KEY = DefinitionKey("finance.budget", "1.0.0")
RESERVE_KEY = DefinitionKey("finance.reserve_budget", "1.0.0")
APPROVE_KEY = DefinitionKey("procurement.approve_purchase_order", "1.1.0")
LIMIT_KEY = DefinitionKey("finance.budget_limit", "1.0.0")
SET_LIMIT_KEY = DefinitionKey("finance.set_budget_limit", "1.0.0")

TENANT_A = "tenant-a"
TENANT_B = "tenant-b"
SCOPE = "team-1"
SESSION = "sqlite:approval"

READ_ORDER = "purchase_order.read"
READ_BUDGET = "finance.budget.read"
APPROVE_PERMISSION = "purchase_order.approve"
RESERVE_PERMISSION = "budget.reserve"
READ_LIMIT = "finance.budget_limit.read"
LIMIT_WRITE_PERMISSION = "budget.limit.write"
MONEY_CURRENCY = "USD"
MONEY_EXPONENT = 2
DISCOUNT_SCALE = 2
DISCOUNT_UNIT = DecimalUnit.PERCENT_POINT

_RESOURCES = (
    ResourceBinding(
        ORDER_KEY.identity,
        ORDER_KEY.version,
        "purchase_orders",
        ("status", "approved_amount", "settlement_amount"),
        tenant_column="tenant",
        scope_column="scope",
    ),
    ResourceBinding(
        BUDGET_KEY.identity,
        BUDGET_KEY.version,
        "budgets",
        (
            "ceiling",
            "reserved",
            "available_after_reservation",
            "available_source_key",
            "available_source_revision",
            "available_source_ceiling_minor",
            "available_reserved_after_minor",
        ),
        tenant_column="tenant",
        scope_column="scope",
        currency="USD",
    ),
    ResourceBinding(
        LIMIT_KEY.identity,
        LIMIT_KEY.version,
        "budget_limits",
        ("budget_key", "ceiling"),
        tenant_column="tenant",
        scope_column="scope",
        currency="USD",
    ),
)


def typed_order_schema() -> LogicalSchema:
    """The logical order shape pinned with the typed codec binding."""
    money = MoneySpec(MONEY_CURRENCY, MONEY_EXPONENT)
    discount = DecimalSpec(DISCOUNT_SCALE, DISCOUNT_UNIT)
    return LogicalSchema(
        ORDER_KEY,
        runtime.PurchaseOrder,
        {
            "status": FieldSpec(
                lambda value: type(value) is str and value in ("PENDING_APPROVAL", "APPROVED")
            ),
            "active": FieldSpec(lambda value: type(value) is bool),
            "approved_amount": FieldSpec(
                lambda value: type(value) is int, required=False, nullable=True
            ),
            "created_at": FieldSpec(lambda value: type(value) is datetime),
            "effective_on": FieldSpec(lambda value: type(value) is date),
            "settlement_window": FieldSpec(lambda value: type(value) is timedelta),
            "settlement_amount": FieldSpec(money.accepts),
            "discount_rate": FieldSpec(discount.accepts),
        },
    )


def typed_budget_schema() -> LogicalSchema:
    """The logical budget shape pinned with the typed codec binding."""
    money = MoneySpec(MONEY_CURRENCY, MONEY_EXPONENT)
    return LogicalSchema(
        BUDGET_KEY,
        runtime.Budget,
        {
            "ceiling": FieldSpec(lambda value: type(value) is int),
            "reserved": FieldSpec(lambda value: type(value) is int),
            "commitment_limit": FieldSpec(money.accepts),
        },
    )


# The budget fields a consumer read may serve. This mirrors
# ``typed_budget_schema`` exactly: the persisted derived result of a
# reservation and its provenance group stay in the raw row for auditor
# reconciliation only and are never part of a consumer projection, so a
# raw query through the consumer surface must issue a policy over this
# grant or the provider would hand back every mapped column.
BUDGET_READ_FIELDS = ("ceiling", "reserved", "commitment_limit")


def budget_field_grant() -> FieldGrant:
    """Field authority for consumer budget reads: served fields plus the key.

    ``id`` is named only so a consumer may predicate and order by the row
    key; it is a system field the query redaction always keeps.
    """
    return FieldGrant(BUDGET_KEY, frozenset({*BUDGET_READ_FIELDS, "id"}))


def budget_read_policy(principal: Principal) -> QueryPolicy:
    """Fresh consumer policy for one budget read by ``principal``.

    Issued per call from ``budget_field_grant`` so a revocation of the
    served fields is observed on the next read and the projection never
    carries the persisted derived group.
    """
    return issue_query_policy(
        FieldQueryAuthority(budget_field_grant()),
        definition=BUDGET_KEY,
        principal=principal.identity,
        tenant=principal.tenant,
        candidates={
            "projection": BUDGET_READ_FIELDS,
            "predicate": ("id",),
            "order": ("id",),
            "count": (),
            "cursor": (),
        },
    )


def typed_budget_limit_schema() -> LogicalSchema:
    """The logical limit shape pinned with the typed codec binding."""
    money = MoneySpec(MONEY_CURRENCY, MONEY_EXPONENT)
    return LogicalSchema(
        LIMIT_KEY,
        runtime.BudgetLimit,
        {
            "budget_key": FieldSpec(lambda value: type(value) is str and bool(value.strip())),
            "ceiling": FieldSpec(money.accepts),
        },
    )


def budget_limit_codec() -> ValueCodec:
    """Codec binding for the limit fields on the renamed FIELD layout.

    The standard layout binds the same fields through ``_RESOURCES`` with
    plain column names; both pin USD at exponent 2 and never coerce units.
    """
    money = MoneySpec(MONEY_CURRENCY, MONEY_EXPONENT)
    return ValueCodec.bind(
        typed_budget_limit_schema(),
        types={"budget_key": LogicalType.TEXT, "ceiling": LogicalType.MONEY},
        specs={"ceiling": money},
        columns={"budget_key": "budget_ref", "ceiling": "ceiling_minor"},
        table="limit_doc",
        passthrough=("id", "version", "tenant", "scope"),
    )


def validate_budget_limit_binding(provider: StorageBoundProvider) -> StorageBinding:
    """Prove the limit and budget read from one exact SQLite file.

    Fails closed when either definition has no proven storage binding at
    its pinned version or the two bindings name different files.
    """
    limit = provider.storage_binding(LIMIT_KEY)
    budget = provider.storage_binding(BUDGET_KEY)
    if limit is None or budget is None or limit.identity != budget.identity:
        raise ObjectMaterializationError(
            "the budget limit cannot be proven in the budget's SQLite file."
        )
    return limit


def provision_typed_keys(provider: StorageBoundProvider) -> HostKeyRegistry:
    """Explicitly issue the example's host-owned order keys into SQLite."""
    registry = HostKeyRegistry(provider, (ORDER_KEY,))
    for entry in (
        KeyEntry(ORDER_KEY, TENANT_A, "PO-1"),
        KeyEntry(ORDER_KEY, TENANT_A, "PO-2"),
        KeyEntry(ORDER_KEY, TENANT_B, "PO-9"),
        KeyEntry(ORDER_KEY, TENANT_B, "PO-1"),
    ):
        registry.issue(entry)
    return registry


def typed_value_codecs() -> tuple[ValueCodec, ValueCodec]:
    """Host-pinned codec bindings for the typed fields of this example.

    One currency/exponent pair covers every money field in the active
    snapshot; the percent-point scale is never converted to a ratio.
    """
    money = MoneySpec(MONEY_CURRENCY, MONEY_EXPONENT)
    discount = DecimalSpec(DISCOUNT_SCALE, DISCOUNT_UNIT)
    order = ValueCodec.bind(
        typed_order_schema(),
        types={
            "status": LogicalType.TEXT,
            "active": LogicalType.BOOLEAN,
            "approved_amount": LogicalType.INTEGER,
            "created_at": LogicalType.INSTANT,
            "effective_on": LogicalType.DATE,
            "settlement_window": LogicalType.DURATION,
            "settlement_amount": LogicalType.MONEY,
            "discount_rate": LogicalType.DECIMAL,
        },
        specs={"settlement_amount": money, "discount_rate": discount},
        columns={
            "status": "po_status",
            "active": "po_active",
            "approved_amount": "approved_amt",
            "created_at": "created_epoch",
            "effective_on": "po_effective_day",
            "settlement_window": "po_window_us",
            "settlement_amount": "po_settlement_minor",
            "discount_rate": "po_discount_coeff",
        },
        table="po_doc",
        passthrough=("id", "version", "tenant", "scope"),
    )
    budget = ValueCodec.bind(
        typed_budget_schema(),
        types={
            "ceiling": LogicalType.INTEGER,
            "reserved": LogicalType.INTEGER,
            "commitment_limit": LogicalType.MONEY,
        },
        specs={"commitment_limit": money},
        columns={
            "ceiling": "ceiling_minor",
            "reserved": "reserved_minor",
            "commitment_limit": "budget_commitment_minor",
        },
        table="budget_doc",
        passthrough=("id", "version", "tenant", "scope"),
    )
    return order, budget


def typed_read_gate(provider: StorageBoundProvider, *, keys: KeyAuthority) -> ObjectReadGate:
    """Host-bound typed read gate with explicitly provisioned key authority."""
    binding = provider.storage_binding(ORDER_KEY)
    if binding is None:
        raise ObjectMaterializationError("the provider has no proven storage binding for orders.")
    codec = typed_value_codecs()[0]
    proof = inspect_unique_key(
        Path(binding.identity.path),
        ORDER_KEY,
        table=binding.mapping.table,
        tenant_column=binding.mapping.tenant_column,
        key_column=binding.mapping.key_column,
    )
    materializer = ObjectMaterializer(
        (codec,),
        keys,
        authority=FieldGrant(ORDER_KEY, frozenset(codec.fields)),
        proofs=(proof,),
    )
    return ObjectReadGate(materializer)


def linked_graph() -> LinkedDeclarations:
    """Load and link the tier-2 declarations; no static tier-3 class participates."""
    return link(
        load(
            ModuleDeclarations(
                runtime.Procurement, (runtime.PurchaseOrder, runtime.ApprovePurchaseOrder)
            ),
            ModuleDeclarations(
                runtime.Finance,
                (
                    runtime.Budget,
                    runtime.BudgetLimit,
                    runtime.ReserveBudget,
                    runtime.SetBudgetLimit,
                ),
            ),
        )
    )


def published_snapshot() -> Snapshot:
    """Publish the linked graph; binding looks actions up at exact versions."""
    return snapshot(linked_graph())


def deployment() -> Deployment:
    """One provider session hosts both resources and the request ledger."""
    return Deployment(
        providers=(Provider("approval-db", "sqlite", frozenset({Capability.ATOMIC_TRANSACTION})),),
        enlistments=(
            Enlistment(ORDER_KEY.identity, "approval-db", SESSION),
            Enlistment(BUDGET_KEY.identity, "approval-db", SESSION),
            Enlistment(LIMIT_KEY.identity, "approval-db", SESSION),
        ),
        delegations=(
            DelegationGrant(
                APPROVE_KEY.identity,
                RESERVE_KEY.identity,
                RESERVE_PERMISSION,
                DelegationPrincipal.REQUESTER,
            ),
        ),
    )


def split_deployment() -> Deployment:
    """Two file-backed sessions that look alike but cannot share a transaction."""
    return Deployment(
        providers=(
            Provider("orders-db", "sqlite", frozenset({Capability.ATOMIC_TRANSACTION})),
            Provider("budget-db", "sqlite", frozenset({Capability.ATOMIC_TRANSACTION})),
        ),
        enlistments=(
            Enlistment(LIMIT_KEY.identity, "budget-db", "sqlite:budget"),
            Enlistment(ORDER_KEY.identity, "orders-db", "sqlite:orders"),
            Enlistment(BUDGET_KEY.identity, "budget-db", "sqlite:budget"),
        ),
        delegations=(
            DelegationGrant(
                APPROVE_KEY.identity,
                RESERVE_KEY.identity,
                RESERVE_PERMISSION,
                DelegationPrincipal.REQUESTER,
            ),
        ),
    )


def bound_approval() -> BoundAction:
    """Bind the example action against the shared-session deployment."""
    return bind_action(published_snapshot(), deployment(), APPROVE_KEY)


def bound_set_budget_limit() -> BoundAction:
    """Bind the Finance limit writer against the shared-session deployment."""
    return bind_action(published_snapshot(), deployment(), SET_LIMIT_KEY)


def sqlite_provider(database: Path) -> SQLiteProvider:
    """Open the example session through the real adapter; never a mock."""
    return SQLiteProvider(database, SESSION, _RESOURCES)


def alice() -> Principal:
    """Requester holding read, approve, reserve and execution-record authority."""
    return Principal(
        "alice",
        TENANT_A,
        frozenset(
            {
                READ_ORDER,
                READ_BUDGET,
                APPROVE_PERMISSION,
                READ_LIMIT,
                RESERVE_PERMISSION,
                EXECUTION_READ_PERMISSION,
            }
        ),
    )


def bob() -> Principal:
    """Reader without the live invoke permission; read authority is not write authority."""
    return Principal("bob", TENANT_A, frozenset({READ_ORDER, READ_BUDGET}))


def outsider() -> Principal:
    """Principal with no permissions at all."""
    return Principal("mallory", TENANT_A, frozenset())


def finance_officer() -> Principal:
    """Finance principal holding the live limit-write permission and limit reads."""
    return Principal(
        "frank",
        TENANT_A,
        frozenset({READ_LIMIT, READ_BUDGET, LIMIT_WRITE_PERMISSION}),
    )


def limit_grant(principal: Principal, *, scopes: tuple[str, ...] = (SCOPE,)) -> ReadGrant:
    """Host-issued read grant for the budget limit resource."""
    return ReadGrant(principal.identity, LIMIT_KEY, principal.tenant, scopes, READ_LIMIT)


def grants_for(
    principal: Principal, *, scopes: tuple[str, ...] = (SCOPE,)
) -> dict[DefinitionKey, ReadGrant]:
    """Host-issued read grants for both resources, scoped to the given scopes."""
    return {
        ORDER_KEY: ReadGrant(principal.identity, ORDER_KEY, principal.tenant, scopes, READ_ORDER),
        BUDGET_KEY: ReadGrant(
            principal.identity, BUDGET_KEY, principal.tenant, scopes, READ_BUDGET
        ),
        LIMIT_KEY: ReadGrant(principal.identity, LIMIT_KEY, principal.tenant, scopes, READ_LIMIT),
    }


__all__ = [
    "APPROVE_KEY",
    "APPROVE_PERMISSION",
    "BUDGET_KEY",
    "ORDER_KEY",
    "READ_BUDGET",
    "READ_ORDER",
    "RESERVE_KEY",
    "RESERVE_PERMISSION",
    "SCOPE",
    "provision_typed_keys",
    "typed_read_gate",
    "SESSION",
    "TENANT_A",
    "TENANT_B",
    "alice",
    "bob",
    "bound_approval",
    "deployment",
    "typed_budget_schema",
    "BUDGET_READ_FIELDS",
    "budget_field_grant",
    "budget_read_policy",
    "typed_order_schema",
    "grants_for",
    "linked_graph",
    "outsider",
    "published_snapshot",
    "split_deployment",
    "sqlite_provider",
    "MONEY_CURRENCY",
    "MONEY_EXPONENT",
    "DISCOUNT_SCALE",
    "DISCOUNT_UNIT",
    "typed_value_codecs",
    "LIMIT_KEY",
    "SET_LIMIT_KEY",
    "READ_LIMIT",
    "LIMIT_WRITE_PERMISSION",
    "bound_set_budget_limit",
    "budget_limit_codec",
    "finance_officer",
    "limit_grant",
    "typed_budget_limit_schema",
    "validate_budget_limit_binding",
]
