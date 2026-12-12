"""Entry point for the replenishment example commands."""

from __future__ import annotations

import argparse
import sqlite3
import sys
from collections.abc import Sequence
from pathlib import Path

from codology.actions.gate_support import request_scope
from examples.replenishment.action import CREATE_PURCHASE_ORDER
from examples.replenishment.binding import BindingRefused
from examples.replenishment.decision import run_decide
from examples.replenishment.read import (
    read_purchase_order,
    render_purchase_order,
    run_read,
    run_read_order,
)
from examples.replenishment.runtime import OrderRefused, create_order_context, place_order


def _stored_committed_result_exists(database: Path, request_key: str) -> bool:
    """Whether a committed ledger result already exists for this scoped key.

    The probe reads through the order wiring's own provider lookup — the
    same scoped ledger the engine claims — before this process invokes
    anything. It opens no transaction and writes nothing. A probe failure
    (unreadable file, refused binding) only means "not proven stored"; the
    invoke still runs afterwards and reports its own outcome. When the
    probe finds a committed entry and the invoke then commits, the engine
    can only have returned that stored result: a differing intent is
    refused and a matching intent replays instead of writing again.
    """
    try:
        context = create_order_context(database)
        stored = context.wiring.provider.lookup(
            request_scope(context.principal, CREATE_PURCHASE_ORDER),
            request_key,
        )
    except (LookupError, ValueError, sqlite3.Error):
        return False
    return stored is not None and stored.status == "COMMITTED"


def _run_order_with_readback(database: Path, request_key: str) -> int:
    """Place an order, then present the purchase order read back from the file.

    The order is committed through the engine first; a fresh reader is then
    bound over the same file and the committed order is fetched by its
    identity, so the printed report carries only fields read back from
    storage, never the action result. Rerunning the same command with the
    same request key and intent is the retry path: the engine returns the
    stored result with the same identity, and a ``replay:`` line before the
    report says so. Returns 0 only when the order was committed (or its
    stored result replayed) and read back, 2 when the file is missing or
    is not a regular file, and 1 when the order is refused, when its
    outcome is unknown, or — with a distinct message — when a committed
    order cannot be read back.
    """
    target = Path(database)
    if not target.exists():
        print(f"error: database file does not exist: {target}", file=sys.stderr)
        print(
            "hint: create it first with python -m examples.replenishment.fixture --db <path>",
            file=sys.stderr,
        )
        return 2
    if not target.is_file():
        print(f"error: database path is not a file: {target}", file=sys.stderr)
        return 2
    replayed = _stored_committed_result_exists(target, request_key)
    try:
        report = place_order(target, request_key)
    except OrderRefused as exc:
        if exc.code == "UNKNOWN":
            print(f"error: order outcome unknown for {target}: {exc}", file=sys.stderr)
            print(
                "hint: do not retry with a new request key; keep the original key, "
                "intent and scope, and reconcile against the stored result first",
                file=sys.stderr,
            )
            return 1
        print(f"error: order refused for {target}: {exc}", file=sys.stderr)
        if exc.code == "DENIED":
            print(
                "hint: this request key is already stored with a different intent; "
                "reuse the original intent with this key, or use a new key only "
                "for a genuinely new order",
                file=sys.stderr,
            )
        return 1
    except (BindingRefused, LookupError, ValueError) as exc:
        print(f"error: order refused for {target}: {exc}", file=sys.stderr)
        return 1
    try:
        order = read_purchase_order(target, report.order_id)
    except (BindingRefused, LookupError, ValueError) as exc:
        print(
            f"error: order {report.order_id} was committed but could not be "
            f"read back from {target}: {exc}",
            file=sys.stderr,
        )
        return 1
    if replayed:
        print(
            f"replay: stored result returned for request key {request_key!r} "
            f"(order {report.order_id})"
        )
    print(render_purchase_order(order))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m examples.replenishment",
        description="Run a replenishment example command.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    read_parser = subparsers.add_parser(
        "read",
        help="read typed products and traverse their warehouse and supplier links",
    )
    read_parser.add_argument(
        "--db",
        type=Path,
        required=True,
        help="path of the existing replenishment database file to read",
    )
    read_order_parser = subparsers.add_parser(
        "read-order",
        help="read back one committed purchase order by its identity",
    )
    read_order_parser.add_argument(
        "--db",
        type=Path,
        required=True,
        help="path of the existing replenishment database file to read the order from",
    )
    read_order_parser.add_argument(
        "--order-id",
        required=True,
        help="identity of the committed purchase order to read back",
    )
    decide_parser = subparsers.add_parser(
        "decide",
        help="propose replenishment quantities from the declared Function (read-only)",
    )
    decide_parser.add_argument(
        "--db",
        type=Path,
        required=True,
        help="path of the existing replenishment database file to read",
    )
    order_parser = subparsers.add_parser(
        "order",
        help=(
            "create a purchase order for the first replenishment shortage and read it back; "
            "rerunning with the same request key and intent replays the stored result"
        ),
    )
    order_parser.add_argument(
        "--db",
        type=Path,
        required=True,
        help="path of the existing replenishment database file to order against",
    )
    order_parser.add_argument(
        "--request-key",
        required=True,
        help="scoped request key identifying this order attempt",
    )
    args = parser.parse_args(argv)
    if args.command == "read":
        return run_read(args.db)
    if args.command == "read-order":
        return run_read_order(args.db, args.order_id)
    if args.command == "decide":
        return run_decide(args.db)
    if args.command == "order":
        return _run_order_with_readback(args.db, args.request_key)
    parser.error(f"unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
