"""Linked Action fixture with typed, nested Approval metadata."""

from __future__ import annotations

from codology.declarations import Action, Approval, Module, ObjectRef, ObjectType, Value
from codology.model.loading import ModuleDeclarations
from codology.model.snapshot import DefinitionKey


class InlineDetails(Value):
    reason: str


class RequestDetails(Value):
    identity = "behavior.request_details"
    version = "1.0.0"
    note: str
    inline: InlineDetails


class Order(ObjectType):
    identity = "behavior.review_order"
    version = "1.0.0"
    amount: int
    fingerprint: bytes
    signature: bytes


def build_approval_model(
    *, approval: Approval | None
) -> tuple[tuple[ModuleDeclarations, ...], tuple[DefinitionKey, ...]]:
    approval_rule = approval

    class ReviewRequest(Action):
        identity = "behavior.review_request"
        version = "1.0.0"
        order: ObjectRef[Order]
        details: RequestDetails
        minimum: int
        enabled: bool
        ratio: float
        reads = (Order,)
        writes = ()
        calls = ()
        permission = "behavior.requests.review"
        commitRequirement = None
        approval = approval_rule
        effects = ()

        def handler(
            self,
            ctx: object,
            order: Order,
            details: RequestDetails,
            minimum: int,
            enabled: bool,
            ratio: float,
        ) -> None:
            raise AssertionError("Action handler must not execute during export.")

    class ReviewModule(Module):
        identity = "behavior.approval_owner"
        version = "1.0.0"
        exports = (Order, RequestDetails, ReviewRequest)

    definitions = (Order, InlineDetails, RequestDetails, ReviewRequest)
    groups = (ModuleDeclarations(ReviewModule, definitions),)
    roots = (DefinitionKey("behavior.review_order", "1.0.0"),)
    return groups, roots
