"""Delivery phases for the installed-candidate receipt lane.

This script runs only inside a fresh child of the installed candidate
environment, against a byte-pinned staged copy of the conditional-approval
application. It commits one declared warehouse-notification intent through
the public consumer ports, then relays committed intents to a receiver on
its own database file through the locked relay entry point. Faults are
injected at the receiver's named ``before_write`` / ``after_write`` barriers.
The parent judges every outcome through independent read-only observers;
nothing this script prints is a verdict.

Quarantine is an operator procedure of the lab host, not a product gate:
when the operator supplies a quarantined dedup ID, the relay store view for
this run excludes that one intent while every other committed intent still
delivers. The locked relay entry point itself takes no principal; effect
state reads go through the separate effect-read gate.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import cast

import codology
from codology.actions.relay import (
    Delivery,
    DeliveryStatus,
    EffectState,
    OutboxMessage,
    TransientDelivery,
    read_effect_status,
)
from codology.adapters.sqlite.relay import (
    SQLiteLocalReceiver,
    SQLiteRelayStore,
    create_relay_schema,
)
from codology.read.query import Principal

_APP = Path(__file__).resolve().parent
if str(_APP) not in sys.path:
    sys.path.insert(0, str(_APP))

from examples.conditional_approval import consumer, wiring  # noqa: E402
from examples.conditional_approval import declarations as d  # noqa: E402

ORDER_AMOUNTS = {"PO-1": 99_999, "PO-2": 50_000}
REQUEST_KEYS = {
    "PO-1": "tenant-a:alice:approve:PO-1:001",
    "PO-2": "tenant-a:alice:approve:PO-2:001",
}


def _delivery_row(delivery: Delivery) -> dict[str, object]:
    return {
        "id": delivery.id,
        "dedup_id": delivery.dedup_id,
        "status": delivery.status,
        "replayed": delivery.replayed,
        "recorded": delivery.recorded,
        "detail": delivery.detail,
    }


def _state_row(state: EffectState) -> dict[str, object]:
    return {
        "id": state.id,
        "dedup_id": state.dedup_id,
        "status": state.status,
        "attempts": state.attempts,
        "detail": state.detail,
    }


class QuarantineFilterStore:
    """Operator relay-store view that withholds one quarantined intent."""

    def __init__(self, delegate: SQLiteRelayStore, quarantined_dedup_id: str) -> None:
        self._delegate = delegate
        self._quarantined = quarantined_dedup_id

    def committed_messages(self, limit: int = 20) -> tuple[OutboxMessage, ...]:
        return tuple(
            message
            for message in self._delegate.committed_messages(limit)
            if message.dedup_id != self._quarantined
        )

    def record_attempt(
        self, message: OutboxMessage, status: DeliveryStatus, detail: str | None
    ) -> bool:
        return self._delegate.record_attempt(message, status, detail)

    def effect_states(self, execution_id: str, tenant: str) -> tuple[EffectState, ...]:
        return self._delegate.effect_states(execution_id, tenant)


def _receiver(path: Path, fault: str) -> SQLiteLocalReceiver:
    path.parent.mkdir(parents=True, exist_ok=True)
    create_relay_schema(path)

    def before_write(message: OutboxMessage) -> Exception | None:
        if fault == "before_write":
            return TransientDelivery("receiver unavailable before write")
        return None

    def after_write(message: OutboxMessage) -> Exception | None:
        if fault == "after_write":
            return TransientDelivery("acknowledgement lost after durable write")
        return None

    return SQLiteLocalReceiver(
        path,
        before_write=before_write if fault == "before_write" else None,
        after_write=after_write if fault == "after_write" else None,
    )


def _invoke_order(host: wiring.Host, order_key: str) -> dict[str, object]:
    order = consumer.typed_ref(host, wiring.ORDER_KEY, d.PurchaseOrder, order_key)
    budget = consumer.typed_ref(host, wiring.BUDGET_KEY, d.Budget, "B-1")
    result = consumer.request_approval(
        host,
        order=order,  # type: ignore[arg-type]
        budget=budget,  # type: ignore[arg-type]
        request_key=REQUEST_KEYS[order_key],
        reason=wiring.REASON,
    )
    return {
        "code": result.attempt.code,
        "execution_id": result.execution.execution_id if result.execution else None,
        "request_key": REQUEST_KEYS[order_key],
    }


def _seed_second_order(business: Path) -> None:
    with closing(sqlite3.connect(business, timeout=5)) as connection:
        connection.execute(
            "INSERT INTO purchase_orders (id, tenant, scope, status, amount, created_at, version) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("PO-2", "tenant-a", "team-1", "PENDING", 50_000, 3, 1),
        )
        connection.commit()


def _principal(host: wiring.Host, choice: str) -> Principal:
    if choice == "reader":
        return host.reader
    if choice == "outsider":
        return wiring.outsider()
    return wiring.requester()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("phase")
    parser.add_argument("--business", required=True)
    parser.add_argument("--receiver", required=True)
    parser.add_argument("--order", default="PO-1")
    parser.add_argument("--fault", default="none")
    parser.add_argument("--execution-id", default="")
    parser.add_argument("--principal-choice", default="reader")
    parser.add_argument("--quarantine-dedup", default="")
    parser.add_argument("--seed-second", action="store_true")
    args = parser.parse_args()

    business = Path(args.business)
    receiver_path = Path(args.receiver)
    report: dict[str, object] = {
        "phase": args.phase,
        "fault_barrier": args.fault,
        "order": args.order,
        "codology_origin": codology.__file__,
        "origin_in_site_packages": "site-packages" in str(codology.__file__),
    }

    if args.phase == "seed_commit":
        business.parent.mkdir(parents=True, exist_ok=True)
        wiring.install(business, amount=ORDER_AMOUNTS[args.order])
        if args.seed_second:
            _seed_second_order(business)
        receiver_path.parent.mkdir(parents=True, exist_ok=True)
        create_relay_schema(receiver_path)
        host = wiring.open_host(business, receiver=_receiver(receiver_path, "none"))
        report["commit"] = _invoke_order(host, args.order)
    elif args.phase == "commit":
        host = wiring.open_host(business, receiver=_receiver(receiver_path, "none"))
        report["commit"] = _invoke_order(host, args.order)
    elif args.phase == "relay":
        delegate = SQLiteRelayStore(business)
        store: SQLiteRelayStore | QuarantineFilterStore = (
            QuarantineFilterStore(delegate, args.quarantine_dedup)
            if args.quarantine_dedup
            else delegate
        )
        host = wiring.open_host(
            business,
            store=cast(wiring.RelayStore, store),
            receiver=_receiver(receiver_path, args.fault),
        )
        deliveries = consumer.relay_once(
            host, store=cast(wiring.RelayStore, store), receiver=host.receiver
        )
        report["deliveries"] = [_delivery_row(item) for item in deliveries]
        report["quarantined_dedup_id"] = args.quarantine_dedup or None
        if args.execution_id:
            states = read_effect_status(delegate, host.reader, args.execution_id)
            report["effect_states"] = [_state_row(item) for item in states]
    elif args.phase == "effect_status":
        host = wiring.open_host(business, receiver=_receiver(receiver_path, "none"))
        principal = _principal(host, args.principal_choice)
        try:
            states = consumer.effect_status_for(
                host, args.execution_id, principal=principal, store=SQLiteRelayStore(business)
            )
            report["effect_states"] = [_state_row(item) for item in states]
            report["denied"] = False
        except Exception as exc:  # report the gate outcome; the parent judges it
            report["denied"] = True
            report["error_type"] = type(exc).__name__
    else:
        raise ValueError(f"unknown phase {args.phase!r}")

    # Inventory is judged by the parent against the installed candidate set.
    import importlib.metadata as metadata

    report["inventory"] = sorted(
        (dist.metadata["Name"].lower(), dist.version) for dist in metadata.distributions()
    )
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
