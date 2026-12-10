"""Preflight-ready fixture for the exact revision-to-execution binding gate.

The domain bundle supplies the pinned Procurement–Finance declarations.  This
module adds only the lab SQLite DDL that preflight can prove and the host
wiring already used by the fixed consumer.  It is app source, not an installed
package and not a production schema contract.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from codology import validate_modules
from codology.actions.binding import (
    BoundAction,
    Capability,
    Deployment,
    Enlistment,
    Provider,
    bind_action,
)
from codology.adapters.sqlite.preflight import HostPreflight
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.value_codec import StorageProfile
from codology.artifacts.revision_resolution import Compatibility
from codology.model.linking import LinkedDeclarations
from codology.model.loading import ModuleDeclarations
from codology.model.snapshot import DefinitionKey
from codology.model.validation import AuthorValidation
from codology.read.mapping import ResourceBinding
from examples.atomic_approval import wiring
from examples.procurement_finance import runtime

SCHEMA = """
CREATE TABLE purchase_orders (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    status TEXT NOT NULL,
    approved_amount INTEGER,
    settlement_amount INTEGER,
    created_at INTEGER NOT NULL,
    version INTEGER NOT NULL,
    PRIMARY KEY (tenant, id)
);
CREATE TABLE budgets (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    ceiling INTEGER NOT NULL,
    available_after_reservation INTEGER,
    available_source_key TEXT,
    available_source_revision INTEGER,
    available_source_ceiling_minor INTEGER,
    available_reserved_after_minor INTEGER,
    reserved INTEGER NOT NULL,
    version INTEGER NOT NULL,
    PRIMARY KEY (tenant, id)
);
CREATE TABLE budget_limits (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    budget_key TEXT NOT NULL,
    ceiling INTEGER NOT NULL,
    version INTEGER NOT NULL,
    PRIMARY KEY (tenant, id)
);
CREATE TABLE request_ledger (
    tenant TEXT NOT NULL,
    principal TEXT NOT NULL,
    action TEXT NOT NULL,
    request_key TEXT NOT NULL,
    intent_fingerprint TEXT NOT NULL,
    execution_id TEXT NOT NULL,
    action_version TEXT NOT NULL,
    status TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (tenant, principal, action, request_key)
);
"""

_ORDERS = (
    ("PO-1", wiring.TENANT_A, wiring.SCOPE, "PENDING_APPROVAL", None, 40_000, 1, 1),
    ("PO-2", wiring.TENANT_A, wiring.SCOPE, "PENDING_APPROVAL", None, 25_000, 2, 1),
    ("PO-9", wiring.TENANT_B, wiring.SCOPE, "PENDING_APPROVAL", None, 40_000, 3, 1),
)

_BUDGETS = (
    ("B-1", wiring.TENANT_A, wiring.SCOPE, 100_000, 0, 1),
    ("B-9", wiring.TENANT_B, wiring.SCOPE, 100_000, 0, 1),
)

_LIMITS = (
    ("BL-1", wiring.TENANT_A, wiring.SCOPE, "B-1", 100_000, 1),
    ("BL-9", wiring.TENANT_B, wiring.SCOPE, "B-9", 100_000, 1),
    ("BL-1", wiring.TENANT_B, "team-2", "B-1", 5_000, 7),
)

MAPPING = "sqlite/procurement-finance"
CODEC = "codec/minor-money-percent"

ORDER_KEY = DefinitionKey("procurement.purchase_order", "1.0.0")
BUDGET_KEY = DefinitionKey("finance.budget", "1.0.0")
LIMIT_KEY = DefinitionKey("finance.budget_limit", "1.0.0")
RESOURCES = (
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


def compatibility(version: str) -> Compatibility:
    """Return the lab compatibility axes for one candidate version."""
    return Compatibility(MAPPING, f"schema/procurement-finance/{version}", CODEC)


def build_database(path: Path, *, drifted: bool = False) -> Path:
    """Create the file-backed lab database, optionally with DDL drift."""
    target = Path(path)
    if target.exists():
        target.unlink()
    target.parent.mkdir(parents=True, exist_ok=True)
    schema = (
        SCHEMA.replace(
            "version INTEGER NOT NULL,\n    PRIMARY KEY (tenant, id)\n);\nCREATE TABLE budgets",
            "version INTEGER,\n    PRIMARY KEY (tenant, id)\n);\nCREATE TABLE budgets",
            1,
        )
        if drifted
        else SCHEMA
    )
    with closing(sqlite3.connect(target)) as connection:
        connection.executescript(schema)
        connection.executemany(
            "INSERT INTO purchase_orders "
            "(id, tenant, scope, status, approved_amount, settlement_amount, created_at, version) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            _ORDERS,
        )
        connection.executemany(
            "INSERT INTO budgets (id, tenant, scope, ceiling, reserved, version) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            _BUDGETS,
        )
        connection.executemany(
            "INSERT INTO budget_limits (id, tenant, scope, budget_key, ceiling, version) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            _LIMITS,
        )
        connection.commit()
    return target


def validation() -> AuthorValidation:
    """Validate the exact tier-2 Procurement–Finance graph."""
    return validate_modules(
        ModuleDeclarations(
            runtime.Procurement,
            (runtime.PurchaseOrder, runtime.ApprovePurchaseOrder),
        ),
        ModuleDeclarations(
            runtime.Finance,
            (runtime.Budget, runtime.BudgetLimit, runtime.ReserveBudget, runtime.SetBudgetLimit),
        ),
    )


def resources() -> tuple[ResourceBinding, ...]:
    """The host resource bindings for this lab database."""
    return RESOURCES


def provider(database: Path) -> SQLiteProvider:
    """Open the real file-backed provider for this lab database."""
    return SQLiteProvider(database, wiring.SESSION, RESOURCES)


def deployment_provider() -> Provider:
    """The declared provider used by the existing deployment plan."""
    return wiring.deployment().providers[0]


def host(database: Path, *, capabilities: frozenset[object] | None = None) -> HostPreflight:
    """Declare the exact SQLite scope the gate must preflight."""
    provider_spec = deployment_provider()
    if capabilities is not None:
        provider_spec = Provider(
            provider_spec.name,
            provider_spec.kind,
            frozenset(capabilities),  # type: ignore[arg-type]
            provider_spec.effect_dedup,
        )
    return HostPreflight(
        StorageProfile.SQLITE,
        database,
        RESOURCES,
        provider_spec,
    )


def linked() -> LinkedDeclarations:
    """Load and link the exact declarations from the trusted source bundle."""
    return wiring.linked_graph()


def bound() -> BoundAction:
    """Bind the exact Action against the existing shared-session deployment."""
    return wiring.bound_approval()


def lookalike_bound() -> BoundAction:
    """A valid binding whose provider name differs from the trusted plan."""
    provider = Provider(
        "approval-db-lookalike",
        "sqlite",
        frozenset({Capability.ATOMIC_TRANSACTION}),
    )
    deployment = Deployment(
        providers=(provider,),
        enlistments=(
            Enlistment(wiring.ORDER_KEY.identity, provider.name, wiring.SESSION),
            Enlistment(wiring.BUDGET_KEY.identity, provider.name, wiring.SESSION),
            Enlistment(wiring.LIMIT_KEY.identity, provider.name, wiring.SESSION),
        ),
        delegations=wiring.deployment().delegations,
    )
    return bind_action(wiring.published_snapshot(), deployment, wiring.APPROVE_KEY)


__all__ = [
    "CODEC",
    "MAPPING",
    "bound",
    "build_database",
    "compatibility",
    "deployment_provider",
    "host",
    "linked",
    "lookalike_bound",
    "provider",
    "resources",
    "validation",
]
