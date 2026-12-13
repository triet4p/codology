"""Entry point for the replenishment example commands."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from codology.actions.gate_support import request_scope
from codology.actions.planning import PreviewResult
from codology.actions.ports import Assignment
from codology.actions.results import KEY_MISUSE_DETAIL
from codology.adapters.databricks.declaration import DatabricksBindingError
from codology.adapters.sqlite.preflight import PreflightReport
from examples.replenishment.action import CREATE_PURCHASE_ORDER
from examples.replenishment.available_stock import check_reserved_binding
from examples.replenishment.binding import (
    BindingRefused,
    check_binding,
    check_purchase_order_binding,
)
from examples.replenishment.databricks_profile import bind_databricks_lab_order
from examples.replenishment.decision import run_decide, run_decide_wiring
from examples.replenishment.explained_proposals import product_selection, run_propose
from examples.replenishment.order_binding import check_order_binding
from examples.replenishment.read import (
    read_purchase_order,
    render_purchase_order,
    run_read,
    run_read_order,
    run_read_wiring,
)
from examples.replenishment.read_profile import (
    DATABRICKS_LAB_PROFILE,
    POSTGRES_LAB_PROFILE,
    ProfileRefused,
    bind_read_profile,
)
from examples.replenishment.runtime import (
    OrderReadbackError,
    OrderRefused,
    create_order_context,
    place_order,
    place_postgres_order,
    preview_order,
)

_FIXTURE_HINT = (
    "hint: use a fixture database created with "
    "python -m examples.replenishment.fixture --db <path>; "
    "existing files are never seeded, reset or migrated"
)
_RESERVED_FIXTURE_HINT = (
    "hint: use a reserved fixture database created with "
    "python -m examples.replenishment.reserved_fixture --db <path>; "
    "existing files are never seeded, reset or migrated"
)
_DATABASE_HINT = (
    "hint: point --db at a valid replenishment SQLite fixture file "
    "and make sure no other process is holding it"
)


def _check_database_file(target: Path) -> int | None:
    """Report a missing or non-regular database file and return 2, else None."""
    if not target.exists():
        print(f"error: database file does not exist: {target}", file=sys.stderr)
        print(
            "hint: create it first with python -m examples.replenishment.fixture --db <path>",
            file=sys.stderr,
        )
        return 2
    if not target.is_file():
        print(f"error: database path is not a file: {target}", file=sys.stderr)
        print("hint: --db must name an existing regular file", file=sys.stderr)
        return 2
    return None


def _check_binding(
    target: Path,
    before: str,
    check: Callable[[Path], PreflightReport],
    hint: str = _FIXTURE_HINT,
) -> int | None:
    """Report a binding failure before ``before`` and return 1, else None.

    The caller must already have confirmed the file exists: preflighting a
    missing path would let SQLite create it. A refused preflight means no
    read or invoke has run yet, so the failure is the binding step, never
    a refused write or an unknown outcome.
    """
    try:
        report = check(target)
    except sqlite3.Error as exc:
        print(
            f"error: database file {target} could not be checked at the "
            f"binding step before {before}: {exc}",
            file=sys.stderr,
        )
        print(_DATABASE_HINT, file=sys.stderr)
        return 1
    if not report.ok or report.graph is None or report.proof is None:
        refused = BindingRefused(report.diagnostics)
        print(
            f"error: binding refused for {target} before {before}: {refused}",
            file=sys.stderr,
        )
        print(hint, file=sys.stderr)
        return 1
    return None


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
    stored result replayed) and read back, 2 when the file is missing, is
    not a regular file, or the request key is blank, and 1 when binding is
    refused before ordering, when the engine refuses the write or its
    outcome is unknown, or — with a distinct message — when a committed
    order cannot be read back. Engine outcomes are reported as the engine
    classified them; no outcome is reclassified here.
    """
    target = Path(database)
    file_error = _check_database_file(target)
    if file_error is not None:
        return file_error
    if not request_key.strip():
        print("error: request key is empty at the order step", file=sys.stderr)
        print("hint: pass a non-empty --request-key", file=sys.stderr)
        return 2
    binding_error = _check_binding(target, "ordering", check_order_binding)
    if binding_error is not None:
        return binding_error
    replayed = _stored_committed_result_exists(target, request_key)
    try:
        order_report = place_order(target, request_key)
    except OrderRefused as exc:
        if exc.code == "UNKNOWN":
            print(f"error: order outcome UNKNOWN for {target}: {exc}", file=sys.stderr)
            if exc.reason == "NOT_COMMITTED":
                print(
                    "hint: the provider confirmed no commit was attempted, so nothing "
                    "was committed by this attempt; retry explicitly with the same "
                    "key and intent — never mint a new key to retry",
                    file=sys.stderr,
                )
            else:
                print(
                    "hint: UNKNOWN means neither confirmed committed nor confirmed refused; "
                    "do not retry with a new key — reconcile the original key, intent and "
                    "scope against the stored ledger and purchase orders first, and only "
                    "then retry with that same key and intent",
                    file=sys.stderr,
                )
            return 1
        print(f"error: order write refused for {target}: {exc}", file=sys.stderr)
        if exc.code == "DENIED" and KEY_MISUSE_DETAIL in str(exc):
            print(
                "hint: this request key is already stored with a different intent; "
                "reuse the original intent with this key, or use a new key only "
                "for a genuinely new order",
                file=sys.stderr,
            )
        else:
            print(
                "hint: no order was reported as placed by this attempt; "
                "inspect the stored ledger for this request key before retrying",
                file=sys.stderr,
            )
        return 1
    except BindingRefused as exc:
        print(
            f"error: binding refused for {target} before ordering: {exc}",
            file=sys.stderr,
        )
        print(_FIXTURE_HINT, file=sys.stderr)
        return 1
    except LookupError as exc:
        print(f"error: order could not be placed for {target}: {exc}", file=sys.stderr)
        print(
            "hint: run decide on this file first; ordering needs a readable "
            "product with a positive shortage quantity",
            file=sys.stderr,
        )
        return 1
    except ValueError as exc:
        print(
            f"error: order could not be placed for {target} at the "
            f"read/validation step before writing: {exc}",
            file=sys.stderr,
        )
        print(_FIXTURE_HINT, file=sys.stderr)
        return 1
    except sqlite3.Error as exc:
        print(
            f"error: order failed for {target} with a database error "
            f"before a confirmed outcome: {exc}",
            file=sys.stderr,
        )
        print(
            "hint: inspect the stored ledger for this request key before "
            "retrying with the same key and intent",
            file=sys.stderr,
        )
        return 1
    try:
        order = read_purchase_order(target, order_report.order_id)
    except (BindingRefused, LookupError, ValueError, sqlite3.Error) as exc:
        print(
            f"error: order {order_report.order_id} was committed but could not be "
            f"read back from {target}: {exc}",
            file=sys.stderr,
        )
        print(
            "hint: the order is committed; fix the file or its link data and "
            "retry read-order with this order id — do not place a new order "
            "for a readback failure",
            file=sys.stderr,
        )
        return 1
    if replayed:
        print(
            f"replay: stored result returned for request key {request_key!r} "
            f"(order {order_report.order_id})"
        )
    print(render_purchase_order(order))
    return 0


def _render_preview(result: PreviewResult, database: Path, request_key: str) -> str:
    """Render a planned preview as JSON that cannot be read as a commit.

    The report states ``committed: false`` and carries no order identity;
    planned creates/writes appear as ``would_create`` business values, and
    ``invoke_separately`` is the exact ``order`` command that commits the
    same proposal under the same request key when the developer chooses to.
    """

    def assignments(values: tuple[Assignment, ...]) -> dict[str, object]:
        rendered: dict[str, object] = {}
        for assignment in values:
            if assignment.op == "set":
                rendered[assignment.column] = assignment.value
            else:
                rendered[assignment.column] = {
                    "op": assignment.op,
                    "value": assignment.value,
                }
        return rendered

    return json.dumps(
        {
            "preview": True,
            "committed": False,
            "status": "would_create" if result.would_create else "planned",
            "kind": result.kind,
            "action": f"{CREATE_PURCHASE_ORDER.identity}@{CREATE_PURCHASE_ORDER.version}",
            "creates": [
                {"resource": create.resource, "values": assignments(create.values)}
                for create in result.creates
            ],
            "writes": [
                {"resource": write.resource, "values": assignments(write.changes)}
                for write in result.writes
            ],
            "invoke_separately": (
                "python -m examples.replenishment order "
                f"--db {database} --request-key {request_key}"
            ),
        },
        indent=2,
    )


def _run_preview(database: Path, request_key: str) -> int:
    """Preview the first shortage proposal's order; never commit it.

    Plans the same proposal ``order`` would invoke on this exact file and
    prints the expected creation with separate invoke guidance. Returns 0
    only when a plan was produced, 2 when the file is missing, is not a
    regular file, or the request key is blank, and 1 when binding is
    refused before previewing, no proposal needs an order, or the planner
    refused the preview.
    """
    target = Path(database)
    file_error = _check_database_file(target)
    if file_error is not None:
        return file_error
    if not request_key.strip():
        print("error: request key is empty at the preview step", file=sys.stderr)
        print("hint: pass a non-empty --request-key", file=sys.stderr)
        return 2
    binding_error = _check_binding(target, "previewing", check_order_binding)
    if binding_error is not None:
        return binding_error
    try:
        result = preview_order(target, request_key)
    except LookupError as exc:
        print(f"error: preview could not be computed for {target}: {exc}", file=sys.stderr)
        print(
            "hint: run decide on this file first; preview needs a readable "
            "product with a positive shortage quantity",
            file=sys.stderr,
        )
        return 1
    if result.kind != "planned":
        print(
            f"error: preview refused ({result.kind}) for {target}: {result.detail}",
            file=sys.stderr,
        )
        print(
            "hint: no order was created; fix the cause and preview again — "
            "invoke separately with order only after a preview plans",
            file=sys.stderr,
        )
        return 1
    print(_render_preview(result, target, request_key))
    return 0


def _run_preview_profile(profile: str) -> int:
    """Refuse preview on a named lab profile; never fall back.

    Neither lab profile exposes the read port preview planning requires:
    their read providers carry no engine resource map, and their write
    providers are exactly the writer surface a preview must not receive.
    The selection itself refuses before any binding is attempted, and no
    other backend is tried.
    """
    print(
        f"error: profile {profile!r} carries no preview path for the order "
        "Action; no preview was computed and no fallback backend is tried",
        file=sys.stderr,
    )
    print(
        "hint: use --db with a fixture database for preview, then invoke "
        "separately with order on the same --db and --request-key; "
        "read/decide remain available on this profile",
        file=sys.stderr,
    )
    return 1


def _run_read_profile(command: str, profile: str) -> int:
    """Run one read-only command over a named profile; never fall back."""
    try:
        wiring = bind_read_profile(profile)
    except ProfileRefused as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    try:
        if command == "read":
            return run_read_wiring(wiring)
        return run_decide_wiring(wiring)
    except DatabricksBindingError as exc:
        print(
            f"error: profile {profile!r} read refused ({type(exc).__name__}): {exc}",
            file=sys.stderr,
        )
        return 1
    finally:
        wiring.close()


def _run_propose_profile(profile: str) -> int:
    """Refuse explained proposals on a named lab profile; never fall back.

    The lab profiles carry no reserved-stock source, so there is no
    derived available stock to decide from: the selection itself refuses
    before any binding is attempted, and no reservation is synthesized
    and no other backend is tried.
    """
    print(
        f"error: profile {profile!r} carries no reserved-stock source for "
        "explained proposals; no proposal was computed and no fallback "
        "backend is tried",
        file=sys.stderr,
    )
    print(
        "hint: use --db with a reserved fixture database "
        "(python -m examples.replenishment.reserved_fixture --db <path>) "
        "for propose; read/decide remain available on this profile",
        file=sys.stderr,
    )
    return 1


def _run_order_profile(profile: str, request_key: str) -> int:
    """Publish one order over a named profile; never fall back to another backend.

    ``postgres-lab`` binds the guarded-create selection or refuses at bind
    before any handler runs. ``databricks-lab`` goes through the same
    bind-first selection: ``bind_databricks_lab_order`` proves the read
    binding, derives the guarded-create prerequisites from that proof
    and refuses at bind while any is unproven, with the same
    no-fallback guarantee. Engine outcomes are reported as classified;
    replay is reported only when the engine returned the stored result.
    """
    if not request_key.strip():
        print("error: request key is empty at the order step", file=sys.stderr)
        print("hint: pass a non-empty --request-key", file=sys.stderr)
        return 2
    if profile == DATABRICKS_LAB_PROFILE:
        try:
            wiring = bind_databricks_lab_order()
        except ProfileRefused as exc:
            print(f"error: {exc}", file=sys.stderr)
            print(
                "hint: read/decide remain available on this profile; use --db for the "
                "SQLite order path or --profile postgres-lab where its binding is "
                "eligible; no fallback backend is tried",
                file=sys.stderr,
            )
            return 1
        # A proven binding publishes nothing by itself: this adapter has
        # no governed publish path, so refuse closed rather than report
        # an order that was never attempted.
        wiring.close()
        print(
            f"error: profile {profile!r} binding refused for order: the binding "
            "selected guarded create but this profile publishes no order path; "
            "no order was attempted and no fallback backend is tried",
            file=sys.stderr,
        )
        return 1
    try:
        outcome = place_postgres_order(request_key)
    except ProfileRefused as exc:
        print(f"error: {exc}", file=sys.stderr)
        print(
            "hint: no order was attempted; read/decide on this profile remain "
            "available where they bind; no fallback backend is tried",
            file=sys.stderr,
        )
        return 1
    except OrderReadbackError as exc:
        print(
            f"error: order {exc.order_id} was committed but could not be read "
            f"back from profile {profile!r}: {exc}",
            file=sys.stderr,
        )
        print(
            "hint: the order is committed; do not place a new order for a "
            "readback failure — reconcile the committed order and ledger on "
            "the lab schema first",
            file=sys.stderr,
        )
        return 1
    except OrderRefused as exc:
        if exc.code == "UNKNOWN":
            print(f"error: order outcome UNKNOWN for profile {profile!r}: {exc}", file=sys.stderr)
            if exc.reason == "NOT_COMMITTED":
                print(
                    "hint: the provider confirmed no commit was attempted, so nothing "
                    "was committed by this attempt; retry explicitly with the same "
                    "key and intent — never mint a new key to retry",
                    file=sys.stderr,
                )
            else:
                print(
                    "hint: UNKNOWN means neither confirmed committed nor confirmed refused; "
                    "do not retry with a new key — reconcile the original key, intent and "
                    "scope against the stored ledger and purchase orders first, and only "
                    "then retry with that same key and intent",
                    file=sys.stderr,
                )
            return 1
        print(f"error: order write refused for profile {profile!r}: {exc}", file=sys.stderr)
        if exc.code == "DENIED" and KEY_MISUSE_DETAIL in str(exc):
            print(
                "hint: this request key is already stored with a different intent; "
                "reuse the original intent with this key, or use a new key only "
                "for a genuinely new order",
                file=sys.stderr,
            )
        else:
            print(
                "hint: no order was reported as placed by this attempt; "
                "inspect the stored ledger for this request key before retrying",
                file=sys.stderr,
            )
        return 1
    except LookupError as exc:
        print(
            f"error: order could not be placed for profile {profile!r}: {exc}",
            file=sys.stderr,
        )
        print(
            "hint: run decide --profile postgres-lab first; ordering needs a readable "
            "product with a positive shortage quantity",
            file=sys.stderr,
        )
        return 1
    except ValueError as exc:
        print(
            f"error: order could not be placed for profile {profile!r} at the "
            f"read/validation step before writing: {exc}",
            file=sys.stderr,
        )
        return 1
    if outcome.deduplicated:
        print(
            f"replay: stored result returned for request key {request_key!r} "
            f"(order {outcome.order_id})"
        )
    print(render_purchase_order(outcome.order))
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
        required=False,
        help="path of the existing replenishment database file to read",
    )
    read_parser.add_argument(
        "--profile",
        choices=[POSTGRES_LAB_PROFILE, DATABRICKS_LAB_PROFILE],
        help="named read profile to bind instead of a database file",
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
        required=False,
        help="path of the existing replenishment database file to read",
    )
    decide_parser.add_argument(
        "--profile",
        choices=[POSTGRES_LAB_PROFILE, DATABRICKS_LAB_PROFILE],
        help="named read profile to bind instead of a database file",
    )
    propose_parser = subparsers.add_parser(
        "propose",
        help=(
            "explain replenishment proposals from derived available stock "
            "for a chosen product set (read-only)"
        ),
    )
    propose_parser.add_argument(
        "--db",
        type=Path,
        required=False,
        help="path of the existing reserved-fixture database file to read",
    )
    propose_parser.add_argument(
        "--profile",
        choices=[POSTGRES_LAB_PROFILE, DATABRICKS_LAB_PROFILE],
        help="named read profile (refused: lab profiles carry no reserved-stock source)",
    )
    propose_parser.add_argument(
        "--product",
        action="append",
        default=[],
        metavar="KEY",
        help="choose one product key (repeatable); default is every readable product",
    )
    propose_parser.add_argument(
        "--limit",
        type=int,
        default=20,
        help="products fetched per page while verifying the selection (default 20)",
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
        required=False,
        help="path of the existing replenishment database file to order against",
    )
    order_parser.add_argument(
        "--profile",
        choices=[POSTGRES_LAB_PROFILE, DATABRICKS_LAB_PROFILE],
        help="named profile to publish the order on instead of a database file",
    )
    order_parser.add_argument(
        "--request-key",
        required=True,
        help="scoped request key identifying this order attempt",
    )
    preview_parser = subparsers.add_parser(
        "preview",
        help=(
            "preview the purchase order the first shortage proposal would "
            "create (read-only; nothing is committed — invoke separately "
            "with order)"
        ),
    )
    preview_parser.add_argument(
        "--db",
        type=Path,
        required=False,
        help="path of the existing replenishment database file to preview against",
    )
    preview_parser.add_argument(
        "--profile",
        choices=[POSTGRES_LAB_PROFILE, DATABRICKS_LAB_PROFILE],
        help="named profile (refused: lab profiles carry no preview path)",
    )
    preview_parser.add_argument(
        "--request-key",
        required=True,
        help="request key the separate order invoke will use; preview does not consume it",
    )
    args = parser.parse_args(argv)
    if args.command in {"read", "decide", "order", "propose", "preview"} and bool(args.db) == bool(
        args.profile
    ):
        parser.error(f"{args.command} needs exactly one of --db or --profile")
    if args.command == "propose" and args.limit < 1:
        parser.error("propose needs a positive --limit")
    if args.command == "propose" and getattr(args, "profile", None):
        return _run_propose_profile(args.profile)
    if args.command in {"read", "decide"} and getattr(args, "profile", None):
        return _run_read_profile(args.command, args.profile)
    if args.command == "order" and getattr(args, "profile", None):
        return _run_order_profile(args.profile, args.request_key)
    if args.command == "preview" and getattr(args, "profile", None):
        return _run_preview_profile(args.profile)
    target = Path(args.db)
    file_error = _check_database_file(target)
    if file_error is not None:
        return file_error
    step = "readback" if args.command == "read-order" else str(args.command)
    try:
        if args.command == "read":
            binding_error = _check_binding(target, "read", check_binding)
            if binding_error is not None:
                return binding_error
            return run_read(args.db)
        if args.command == "read-order":
            binding_error = _check_binding(target, "read-order", check_purchase_order_binding)
            if binding_error is not None:
                return binding_error
            return run_read_order(args.db, args.order_id)
        if args.command == "decide":
            binding_error = _check_binding(target, "decide", check_binding)
            if binding_error is not None:
                return binding_error
            return run_decide(args.db)
        if args.command == "propose":
            binding_error = _check_binding(
                target, "propose", check_reserved_binding, hint=_RESERVED_FIXTURE_HINT
            )
            if binding_error is not None:
                return binding_error
            return run_propose(
                args.db,
                predicate=product_selection(args.product),
                limit=args.limit,
            )
        if args.command == "order":
            return _run_order_with_readback(args.db, args.request_key)
        if args.command == "preview":
            return _run_preview(args.db, args.request_key)
    except BindingRefused as exc:
        print(
            f"error: binding refused for {args.db} at the {step} step: {exc}",
            file=sys.stderr,
        )
        print(_FIXTURE_HINT, file=sys.stderr)
        return 1
    except ValueError as exc:
        print(
            f"error: {args.command} failed for {args.db} at the {step} step: {exc}",
            file=sys.stderr,
        )
        print(_FIXTURE_HINT, file=sys.stderr)
        return 1
    except sqlite3.Error as exc:
        print(
            f"error: {args.command} failed for {args.db} at the {step} step: {exc}",
            file=sys.stderr,
        )
        print(_DATABASE_HINT, file=sys.stderr)
        return 1
    parser.error(f"unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
