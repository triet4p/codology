"""Approval-bearing Procurement–Finance lab for pending-closure recovery.

The evolution fixtures name the same tier-2 Action without an approval rule.
This module adds only the declared condition that parks the existing handler at
the invoke gate, so a lab can observe a real ``AWAITING_APPROVAL`` row.  The
schema, resources and provider stay those of the evolution lab.
"""

from __future__ import annotations

from pathlib import Path
from typing import cast

from codology import link, load, snapshot, validate_modules
from codology.actions.binding import BoundAction, Provider, bind_action
from codology.actions.engine import HandlerCtx
from codology.adapters.sqlite.preflight import HostPreflight
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.artifacts.revision_resolution import Compatibility
from codology.declarations import (
    Action,
    Approval,
    CommitRequirement,
    Module,
    ObjectRef,
    Param,
)
from codology.model.linking import LinkedDeclarations
from codology.model.loading import ModuleDeclarations
from codology.model.validation import AuthorValidation
from codology.money import MinorMoney
from codology.read.mapping import ResourceBinding
from examples.atomic_approval import wiring
from examples.evolution_binding import lab as evolution_lab
from examples.procurement_finance import runtime

APPROVE_KEY = wiring.APPROVE_KEY
ORDER_KEY = wiring.ORDER_KEY
BUDGET_KEY = wiring.BUDGET_KEY


class WaitingApprove(Action):
    """The evolution tier-2 Action with a declared finance approval condition."""

    identity = APPROVE_KEY.identity
    version = APPROVE_KEY.version
    order: ObjectRef[runtime.PurchaseOrder]
    budget: ObjectRef[runtime.Budget]
    reason: str
    amount: MinorMoney
    reads = (runtime.PurchaseOrder, runtime.Budget)
    writes = (runtime.PurchaseOrder,)
    calls = (wiring.RESERVE_KEY.identity,)
    permission = wiring.APPROVE_PERMISSION
    commitRequirement = CommitRequirement.ATOMIC
    approval = Approval.conditional(
        when=Param("reason") != "",
        role="finance_director",
        self_approval=False,
    )

    def handler(
        self,
        ctx: HandlerCtx,
        order: runtime.PurchaseOrder,
        budget: runtime.Budget,
        reason: str,
        amount: MinorMoney,
    ) -> None:
        runtime.ApprovePurchaseOrder.handler(
            cast(runtime.ApprovePurchaseOrder, self), ctx, order, budget, reason, amount
        )


class Procurement(Module):
    identity = "procurement"
    version = "1.0.0"
    exports = (runtime.PurchaseOrder, WaitingApprove)


class Finance(Module):
    identity = "finance"
    version = "1.0.0"
    exports = (runtime.Budget, runtime.ReserveBudget)


def linked() -> LinkedDeclarations:
    """Link the approval-bearing graph from the verified source bundle."""
    return link(
        load(
            ModuleDeclarations(Procurement, (runtime.PurchaseOrder, WaitingApprove)),
            ModuleDeclarations(Finance, (runtime.Budget, runtime.ReserveBudget)),
        )
    )


def validation() -> AuthorValidation:
    """Validate the approval-bearing graph at the exact tier-2 declarations."""
    return validate_modules(
        ModuleDeclarations(Procurement, (runtime.PurchaseOrder, WaitingApprove)),
        ModuleDeclarations(Finance, (runtime.Budget, runtime.ReserveBudget)),
    )


def bound() -> BoundAction:
    """Bind the approval-bearing Action against the existing deployment."""
    return bind_action(snapshot(linked()), wiring.deployment(), APPROVE_KEY)


def build_database(path: Path, *, drifted: bool = False) -> Path:
    """Create the same lab database the evolution fixture uses."""
    return evolution_lab.build_database(path, drifted=drifted)


def resources() -> tuple[ResourceBinding, ...]:
    return evolution_lab.resources()


def provider(database: Path) -> SQLiteProvider:
    return evolution_lab.provider(database)


def host(
    database: Path, *, capabilities: frozenset[object] | None = None
) -> HostPreflight:
    return evolution_lab.host(database, capabilities=capabilities)


def compatibility(version: str) -> Compatibility:
    return evolution_lab.compatibility(version)


def deployment_provider() -> Provider:
    return evolution_lab.deployment_provider()


__all__ = [
    "APPROVE_KEY",
    "BUDGET_KEY",
    "Finance",
    "ORDER_KEY",
    "Procurement",
    "WaitingApprove",
    "bound",
    "build_database",
    "compatibility",
    "deployment_provider",
    "host",
    "linked",
    "provider",
    "resources",
    "validation",
]
