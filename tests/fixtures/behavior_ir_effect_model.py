"""Linked declarations for the behavior IR Effect exporter tests."""

from __future__ import annotations

from typing import Literal

from codology.declarations import Action, Effect, Module, ObjectType, Value
from codology.model.loading import ModuleDeclarations
from codology.model.snapshot import DefinitionKey

PayloadTarget = Literal["valid", "missing", "wrong_kind"]


def build_effect_model(
    *,
    dedup_key: tuple[str, ...] = ("local_order_key",),
    effect_owner: str = "behavior.effect_owner",
    effect_exported: bool = True,
    payload_target: PayloadTarget = "valid",
    duplicate_effect: bool = False,
) -> tuple[tuple[ModuleDeclarations, ...], tuple[DefinitionKey, ...]]:
    class InventoryItem(ObjectType):
        identity = "behavior.effect_inventory"
        version = "1.0.0"
        name: str

    class OrderPayload(Value):
        identity = "behavior.order_payload"
        version = "1.0.0"
        local_order_key: str
        request_key: str

    if payload_target == "valid":
        payload_type: type[Value] | str = OrderPayload
    elif payload_target == "missing":
        payload_type = "behavior.missing_payload"
    else:
        payload_type = "behavior.effect_inventory"

    class SubmitOrder(Effect):
        identity = "behavior.submit_order"
        version = "1.0.0"
        payload = payload_type
        dedupKey = dedup_key

    effect_targets = (SubmitOrder, SubmitOrder) if duplicate_effect else (SubmitOrder,)

    class SendOrder(Action):
        identity = "behavior.send_order"
        version = "1.0.0"
        reads = ()
        writes = ()
        calls = ()
        permission = "behavior.orders.submit"
        effects = effect_targets

        def handler(self, ctx: object) -> None:
            raise AssertionError("Action handler must not execute during export.")

    class ActionOwner(Module):
        identity = "behavior.effect_action_owner"
        version = "1.0.0"
        exports = (InventoryItem, OrderPayload, SendOrder)

    class EffectOwner(Module):
        identity = effect_owner
        version = "1.0.0"
        exports = (SubmitOrder,) if effect_exported else ()

    action_group = ModuleDeclarations(ActionOwner, (InventoryItem, OrderPayload, SendOrder))
    effect_group = ModuleDeclarations(EffectOwner, (SubmitOrder,))
    return (
        (action_group, effect_group),
        (DefinitionKey("behavior.effect_inventory", "1.0.0"),),
    )
