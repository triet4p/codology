"""Approval-bearing Procurement–Finance candidate bindings for lab recovery."""

from __future__ import annotations

import importlib
import os
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

from codology import link, load, payload_of, snapshot, validate_modules
from codology.actions.binding import (
    OUTBOX_RESOURCE,
    BoundAction,
    Capability,
    Deployment,
    Enlistment,
    Provider,
    bind_action,
)
from codology.actions.engine import HandlerCtx, ResolvedObject
from codology.adapters.sqlite.preflight import HostPreflight
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.value_codec import StorageProfile
from codology.artifacts.revision_resolution import Compatibility
from codology.declarations import (
    Action,
    Approval,
    CommitRequirement,
    Effect,
    Module,
    ObjectRef,
    Param,
    Value,
)
from codology.model.linking import LinkedDeclarations
from codology.model.loading import ModuleDeclarations
from codology.model.snapshot import DefinitionKey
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
_candidate = importlib.import_module(f"examples.evolution_candidate.{_candidate_modules[0].stem}")
_order_type = cast(type[runtime.PurchaseOrder], _candidate.PurchaseOrder)
_is_b2 = str(_candidate.VERSION) == "2.0.0"


class PurchaseOrderApprovedPayload(Value):
    """Typed snapshot carried by the post-commit approval notification."""

    identity = "procurement.purchase_order_approved_payload"
    version = "1.0.0"

    order: ObjectRef[_order_type]
    approved_amount: int


class PurchaseOrderApproved(Effect):
    """Outbox intent shape; delivery is owned by the relay, not this handler."""

    identity = "procurement.purchase_order_approved"
    version = "1.0.0"
    payload = PurchaseOrderApprovedPayload
    dedupKey = ("order",)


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
    effects = (PurchaseOrderApproved,)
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
        order_obj = cast(ResolvedObject[Any], order)
        ctx.require(
            cast(runtime.PurchaseOrder, order).status == "PENDING_APPROVAL",
            reason="order_not_pending",
        )
        ctx.require(bool(reason.strip()), reason="reason_required")
        ctx.call(
            wiring.RESERVE_KEY.identity,
            budget=budget,
            amount=amount,
            expectedVersion=budget.version,
        )
        ctx.uow.register_mutation(
            order_obj,
            status="APPROVED",
            approved_amount=amount.minor,
            expectedVersion=order_obj.version,
        )
        # _order_type is chosen at import time, so it cannot name a static cast target.
        order_ref = order_obj.ref
        ctx.uow.enqueue_effect(
            PurchaseOrderApproved,
            payload=payload_of(
                PurchaseOrderApprovedPayload,
                order=order_ref,
                approved_amount=amount.minor,
            ),
        )


class Procurement(Module):
    identity = "procurement"
    version = str(_candidate.VERSION)
    exports = (
        _order_type,
        WaitingApprove,
        PurchaseOrderApprovedPayload,
        PurchaseOrderApproved,
    )


class LocalReserve(Action):
    """The lab-local child reservation: the candidate pins its own revision."""

    identity = wiring.RESERVE_KEY.identity
    version = wiring.RESERVE_KEY.version
    budget: ObjectRef[runtime.Budget]
    amount: MinorMoney
    expectedVersion: int
    reads = (runtime.Budget,)
    writes = (runtime.Budget,)
    permission = wiring.RESERVE_PERMISSION

    def handler(
        self,
        ctx: HandlerCtx,
        budget: runtime.Budget,
        amount: MinorMoney,
        expectedVersion: int,
    ) -> None:
        ctx.require(
            budget.reserved + amount.minor <= budget.ceiling,
            reason="budget_insufficient",
        )
        ctx.uow.register_mutation(
            budget,
            reserved=budget.reserved + amount.minor,
            expectedVersion=expectedVersion,
        )


class Finance(Module):
    identity = "finance"
    version = "1.0.0"
    exports = (runtime.Budget, LocalReserve)


def _declarations() -> tuple[ModuleDeclarations, ModuleDeclarations]:
    return (
        ModuleDeclarations(
            Procurement,
            (
                _order_type,
                WaitingApprove,
                PurchaseOrderApprovedPayload,
                PurchaseOrderApproved,
            ),
        ),
        ModuleDeclarations(Finance, (runtime.Budget, LocalReserve)),
    )


def linked() -> LinkedDeclarations:
    """Link the approval graph to the single verified candidate in this bundle."""
    return link(load(*_declarations()))


def validation() -> AuthorValidation:
    """Validate the candidate-specific approval graph."""
    return validate_modules(*_declarations())


def deployment() -> Deployment:
    """One shared SQLite session for both business writes and the approval outbox."""
    base = wiring.deployment()
    outbox_provider = replace(
        base.providers[0],
        capabilities=frozenset({Capability.ATOMIC_TRANSACTION, Capability.OUTBOX}),
        effect_dedup=wiring.SESSION,
    )
    return replace(
        base,
        providers=(outbox_provider,),
        enlistments=(
            *base.enlistments,
            Enlistment(OUTBOX_RESOURCE, outbox_provider.name, wiring.SESSION),
        ),
    )


def bound() -> BoundAction:
    """Bind the candidate-specific Action against the outbox-capable deployment."""
    return bind_action(snapshot(linked()), deployment(), APPROVE_KEY)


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
    rest = tuple(item for item in base[1:] if item.identity != evolution_lab.LIMIT_KEY.identity)
    return (order, *rest)


def provider(database: Path) -> SQLiteProvider:
    """Open the candidate-specific file-backed SQLite binding."""
    return SQLiteProvider(
        database,
        wiring.SESSION,
        resources(),
        effect_dedup=wiring.SESSION,
        outbox_table="approval_outbox",
    )


def host(database: Path, *, capabilities: frozenset[object] | None = None) -> HostPreflight:
    """Describe the selected candidate's exact bindings for host preflight."""
    deployment_provider = deployment().providers[0]
    if capabilities is not None:
        deployment_provider = Provider(
            deployment_provider.name,
            deployment_provider.kind,
            frozenset(capabilities),  # type: ignore[arg-type]
            deployment_provider.effect_dedup,
        )
    return HostPreflight(StorageProfile.SQLITE, database, resources(), deployment_provider)


def compatibility(version: str | None = None) -> Compatibility:
    """Return the compatibility axes for this candidate or a named peer."""
    return evolution_lab.compatibility(version or str(_candidate.VERSION))


def deployment_provider() -> Provider:
    """Return the shared-session SQLite provider declared by the host deployment."""
    return deployment().providers[0]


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
    "deployment",
    "deployment_provider",
    "host",
    "linked",
    "provider",
    "resources",
    "validation",
]
