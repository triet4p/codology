"""Approval-bearing Procurement–Finance candidate bindings for lab recovery."""

from __future__ import annotations

import importlib
import os
from dataclasses import replace
from pathlib import Path
from typing import cast

from codology import link, load, snapshot, validate_modules
from codology.actions.binding import BoundAction, Provider, bind_action
from codology.actions.engine import HandlerCtx
from codology.adapters.sqlite.preflight import HostPreflight
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.value_codec import StorageProfile
from codology.artifacts.revision_resolution import Compatibility
from codology.declarations import Action, Approval, CommitRequirement, Module, ObjectRef, Param
from codology.model.snapshot import DefinitionKey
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

_candidate_directory = Path(__file__).resolve().parents[1] / "evolution_candidate"
_candidate_modules = sorted(_candidate_directory.glob("b*.py"))
if len(_candidate_modules) != 1:
    raise RuntimeError("the candidate bundle must contain exactly one B1/B2 module")
_candidate = importlib.import_module(
    f"examples.evolution_candidate.{_candidate_modules[0].stem}"
)
_order_type = cast(type[runtime.PurchaseOrder], _candidate.PurchaseOrder)
_is_b2 = str(_candidate.VERSION) == "2.0.0"


class WaitingApprove(Action):
    """The selected candidate Action with a declared finance approval condition."""

    identity = APPROVE_KEY.identity
    version = APPROVE_KEY.version
    order: ObjectRef[_order_type]
    budget: ObjectRef[runtime.Budget]
    reason: str
    amount: MinorMoney
    reads = (_order_type, runtime.Budget)
    writes = (_order_type,)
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
        order: _order_type,
        budget: runtime.Budget,
        reason: str,
        amount: MinorMoney,
    ) -> None:
        trace = os.environ.get("CODOLOGY_EVOLUTION_HANDLER_TRACE")
        if trace:
            trace_path = Path(trace)
            trace_path.parent.mkdir(parents=True, exist_ok=True)
            with trace_path.open("a", encoding="utf-8") as stream:
                stream.write("called\n")
        runtime.ApprovePurchaseOrder.handler(
            cast(runtime.ApprovePurchaseOrder, self),
            ctx,
            cast(runtime.PurchaseOrder, order),
            budget,
            reason,
            amount,
        )


class Procurement(Module):
    identity = "procurement"
    version = str(_candidate.VERSION)
    exports = (_order_type, WaitingApprove)


class Finance(Module):
    identity = "finance"
    version = "1.0.0"
    exports = (runtime.Budget, runtime.ReserveBudget)


def _declarations() -> tuple[ModuleDeclarations, ModuleDeclarations]:
    return (
        ModuleDeclarations(Procurement, (_order_type, WaitingApprove)),
        ModuleDeclarations(Finance, (runtime.Budget, runtime.ReserveBudget)),
    )


def linked() -> LinkedDeclarations:
    """Link the approval graph to the single verified candidate in this bundle."""
    return link(load(*_declarations()))


def validation() -> AuthorValidation:
    """Validate the candidate-specific approval graph."""
    return validate_modules(*_declarations())


def bound() -> BoundAction:
    """Bind the candidate-specific Action against the existing host deployment."""
    return bind_action(snapshot(linked()), wiring.deployment(), APPROVE_KEY)


def build_database(path: Path, *, drifted: bool = False) -> Path:
    """Create the B1 source database; forward migration adds B2's nullable field."""
    return evolution_lab.build_database(path, drifted=drifted)


def resources() -> tuple[ResourceBinding, ...]:
    """Return mappings for the candidate's exact schema and logical definition."""
    base = evolution_lab.resources()
    order = replace(
        base[0],
        version=str(_candidate.VERSION),
        columns=(*base[0].columns, "source_reference") if _is_b2 else base[0].columns,
    )
    return (order, *base[1:])


def provider(database: Path) -> SQLiteProvider:
    """Open the candidate-specific file-backed SQLite binding."""
    return SQLiteProvider(database, wiring.SESSION, resources())


def host(
    database: Path, *, capabilities: frozenset[object] | None = None
) -> HostPreflight:
    """Describe the selected candidate's exact bindings for host preflight."""
    deployment_provider = evolution_lab.deployment_provider()
    if capabilities is not None:
        deployment_provider = Provider(
            deployment_provider.name,
            deployment_provider.kind,
            frozenset(capabilities),  # type: ignore[arg-type]
            deployment_provider.effect_dedup,
        )
    return HostPreflight(
        StorageProfile.SQLITE, database, resources(), deployment_provider
    )


def compatibility(version: str | None = None) -> Compatibility:
    """Return the compatibility axes for this candidate or a named peer."""
    return evolution_lab.compatibility(version or str(_candidate.VERSION))


def deployment_provider() -> Provider:
    """Return the shared-session SQLite provider declared by the host deployment."""
    return evolution_lab.deployment_provider()

def order_type() -> type[runtime.PurchaseOrder]:
    """Return the exact PurchaseOrder declaration shipped in this candidate."""
    return _order_type


def order_key() -> DefinitionKey:
    """Return the exact resource key for this candidate's PurchaseOrder."""
    return DefinitionKey(ORDER_KEY.identity, str(_candidate.VERSION))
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
