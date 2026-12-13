"""Assemble the order Action binding over one preflighted fixture file.

The order mapping (including the purchase-order write target and the
product reservation source) is preflighted against the exact file before
any provider is created; binding then pins the declared order Action, or
the coordinating root with its checked delegation to the child creation,
to the demo deployment over the same file. A file that fails preflight is
refused exactly as found — never seeded, reset or migrated.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from codology import LinkedDeclarations, Snapshot, snapshot
from codology.actions.binding import (
    OUTBOX_RESOURCE,
    BoundAction,
    Capability,
    DelegationGrant,
    DelegationPrincipal,
    Deployment,
    Enlistment,
    Provider,
    bind_action,
)
from codology.adapters.sqlite.preflight import HostPreflight, PreflightReport, preflight_binding
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.value_codec import StorageProfile
from codology.model.validation import validate_modules
from examples.replenishment.action import (
    CREATE_PURCHASE_ORDER,
    CREATE_PURCHASE_ORDER_PERMISSION,
    ORDER_GROUP,
    PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
    link_order_model,
)
from examples.replenishment.binding import (
    ORDER_BINDINGS,
    PROVIDER_NAME,
    SESSION,
    BindingRefused,
)
from examples.replenishment.model import (
    PURCHASE_ORDER,
    PURCHASE_ORDER_GROUP,
    REPLENISHMENT_GROUP,
)


def check_order_binding(database: Path) -> PreflightReport:
    """Preflight the order mapping, including the purchase-order write target."""
    return preflight_binding(
        validate_modules(REPLENISHMENT_GROUP, PURCHASE_ORDER_GROUP, ORDER_GROUP),
        HostPreflight(
            StorageProfile.SQLITE,
            Path(database),
            ORDER_BINDINGS,
            Provider(
                PROVIDER_NAME,
                "sqlite",
                frozenset({Capability.ATOMIC_TRANSACTION, Capability.OUTBOX}),
                EFFECT_DEDUP,
            ),
        ),
    )


def order_deployment() -> Deployment:
    """The demo deployment enlisting the purchase-order write in one session."""
    return Deployment(
        providers=(Provider(PROVIDER_NAME, "sqlite", frozenset({Capability.ATOMIC_TRANSACTION})),),
        enlistments=(Enlistment(PURCHASE_ORDER.identity, PROVIDER_NAME, SESSION),),
    )


EFFECT_DEDUP = "sqlite:outbox"


def composed_order_deployment() -> Deployment:
    """The composed-root deployment: one atomic outbox session plus a delegation.

    The child's purchase-order write (reached transitively through the
    root's declared call) and the root's declared submission effect are
    enlisted in the same session the provider serves, so the order row,
    the ledger entry and the outbox intent commit in one transaction; the
    provider claims the outbox capability and names its durable dedup
    store. The sole delegation grant repeats the child's declared
    permission exactly under the requester principal.
    """
    return Deployment(
        providers=(
            Provider(
                PROVIDER_NAME,
                "sqlite",
                frozenset({Capability.ATOMIC_TRANSACTION, Capability.OUTBOX}),
                EFFECT_DEDUP,
            ),
        ),
        enlistments=(
            Enlistment(PURCHASE_ORDER.identity, PROVIDER_NAME, SESSION),
            Enlistment(OUTBOX_RESOURCE, PROVIDER_NAME, SESSION),
        ),
        delegations=(
            DelegationGrant(
                PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity,
                CREATE_PURCHASE_ORDER.identity,
                CREATE_PURCHASE_ORDER_PERMISSION,
                DelegationPrincipal.REQUESTER,
            ),
        ),
    )


@dataclass(frozen=True, slots=True)
class OrderWiring:
    """Assembled write authority over one preflighted file for ``order``.

    ``bind_order`` is the only constructor callers should need: it refuses
    files that fail preflight before any provider is created, and binds the
    declared order Action to the demo deployment over the same file.
    """

    database: Path
    provider: SQLiteProvider
    linked: LinkedDeclarations
    published: Snapshot
    bound: BoundAction


def bind_order(database: Path) -> OrderWiring:
    """Preflight ``database`` and assemble the order wiring over it.

    Raises:
        BindingRefused: If preflight reports any diagnostic; the file is
            left exactly as found — never seeded, reset or migrated.
    """
    report = check_order_binding(database)
    if not report.ok or report.graph is None or report.proof is None:
        raise BindingRefused(report.diagnostics)
    linked = link_order_model()
    published = snapshot(linked)
    return OrderWiring(
        database=Path(database),
        provider=SQLiteProvider(database, SESSION, ORDER_BINDINGS),
        linked=linked,
        published=published,
        bound=bind_action(published, order_deployment(), CREATE_PURCHASE_ORDER),
    )


def bind_composed_order(database: Path) -> OrderWiring:
    """Preflight ``database`` and bind the composed root over the same file.

    The wiring shape is the order wiring's; only the bound action differs —
    the root, whose deployment carries the checked delegation to the child.
    """
    report = check_order_binding(database)
    if not report.ok or report.graph is None or report.proof is None:
        raise BindingRefused(report.diagnostics)
    linked = link_order_model()
    published = snapshot(linked)
    return OrderWiring(
        database=Path(database),
        provider=SQLiteProvider(database, SESSION, ORDER_BINDINGS, effect_dedup=EFFECT_DEDUP),
        linked=linked,
        published=published,
        bound=bind_action(
            published, composed_order_deployment(), PLACE_PURCHASE_ORDER_FROM_PROPOSAL
        ),
    )


__all__ = [
    "EFFECT_DEDUP",
    "OrderWiring",
    "bind_composed_order",
    "bind_order",
    "check_order_binding",
    "composed_order_deployment",
    "order_deployment",
]
