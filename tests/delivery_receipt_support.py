"""Parent helpers for the installed-candidate delivery receipt lane.

The parent is the lab operator and the independent observer: it stages the
conditional-approval application byte-pinned beside the installed candidate,
launches commit and relay phases in fresh child processes, takes consistent
backups through the SQLite backup API, and judges every outcome from
read-only literals in the business database and the receiver database on its
own file. Nothing here runs inside a child.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path
from typing import cast

from pending_restart_support import EXPECTED_INVENTORY, CandidatePair

_REPO = Path(__file__).resolve().parents[1]
_RUNNER = Path(__file__).with_name("delivery_receipt_runner.py")

APP_FILES: tuple[str, ...] = (
    "examples/__init__.py",
    "examples/conditional_approval/__init__.py",
    "examples/conditional_approval/consumer.py",
    "examples/conditional_approval/database.py",
    "examples/conditional_approval/declarations.py",
    "examples/conditional_approval/wiring.py",
)

CASES: list[dict[str, object]] = []

TENANT = "tenant-a"
ORDER_ONE_AMOUNT = 99_999
ORDER_TWO_AMOUNT = 50_000
BUDGET_CEILING = 1_000_000
ACTION_IDENTITY = "procurement.approve_purchase_order"
ACTION_VERSION = "2.0.0"
EFFECT_IDENTITY = "procurement.warehouse_order_approved"
EFFECT_VERSION = "1.0.0"


def record_case(claim_id: str, verdict: str = "PASS", **extra: object) -> None:
    CASES.append({"claim_id": claim_id, "verdict": verdict, **extra})


def sha256_file(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def stage_delivery_app(destination: Path) -> dict[str, str]:
    """Stage the conditional-approval app and runner; digests must match the repo."""
    digests: dict[str, str] = {}
    for name in APP_FILES:
        source = _REPO.joinpath(*name.split("/"))
        target = destination.joinpath(*name.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        digests[name] = sha256_file(source)
        assert sha256_file(target) == digests[name], name
    runner_target = destination / "delivery_receipt_runner.py"
    shutil.copy2(_RUNNER, runner_target)
    digests["delivery_receipt_runner.py"] = sha256_file(_RUNNER)
    assert sha256_file(runner_target) == digests["delivery_receipt_runner.py"]
    return digests


def _clean_environment() -> dict[str, str]:
    environment = os.environ.copy()
    for key in ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "VIRTUAL_ENV"):
        environment.pop(key, None)
    environment["PYTHONNOUSERSITE"] = "1"
    return environment


def run_delivery_child_pid(
    pair: CandidatePair,
    app: Path,
    phase: str,
    **kwargs: object,
) -> tuple[int, dict[str, object]]:
    """Run one phase via Popen so the parent can record a real child PID."""
    business = Path(str(kwargs.pop("business")))
    receiver = Path(str(kwargs.pop("receiver")))
    order = str(kwargs.pop("order", "PO-1"))
    fault = str(kwargs.pop("fault", "none"))
    execution_id = str(kwargs.pop("execution_id", ""))
    principal_choice = str(kwargs.pop("principal_choice", "reader"))
    quarantine_dedup = str(kwargs.pop("quarantine_dedup", ""))
    seed_second = bool(kwargs.pop("seed_second", False))
    assert not kwargs, kwargs
    command = [
        str(pair.python),
        "-I",
        str(app / "delivery_receipt_runner.py"),
        phase,
        "--business",
        str(business),
        "--receiver",
        str(receiver),
        "--order",
        order,
        "--fault",
        fault,
        "--execution-id",
        execution_id,
        "--principal-choice",
        principal_choice,
    ]
    if quarantine_dedup:
        command += ["--quarantine-dedup", quarantine_dedup]
    if seed_second:
        command.append("--seed-second")
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=app,
        env=_clean_environment(),
    )
    pid = process.pid
    stdout, stderr = process.communicate()
    assert process.returncode == 0, stderr[-3000:]
    report = cast(dict[str, object], json.loads(stdout.strip().splitlines()[-1]))
    assert report["phase"] == phase, report
    assert report["origin_in_site_packages"] is True, report
    inventory = tuple(
        tuple(str(part) for part in cast(list[object], item))
        for item in cast(list[object], report["inventory"])
    )
    assert inventory == tuple(sorted(EXPECTED_INVENTORY)), (inventory, EXPECTED_INVENTORY)
    return pid, report


def ro_connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    connection.execute("PRAGMA query_only = ON")
    return connection


def backup_db(source: Path, destination: Path) -> None:
    """Consistent backup through the SQLite backup API (never a file copy)."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        destination.unlink()
    with (
        closing(sqlite3.connect(f"file:{source}?mode=ro", uri=True)) as src,
        closing(sqlite3.connect(destination)) as dst,
    ):
        src.backup(dst)


def business_observe(path: Path) -> dict[str, object]:
    """Independent read-only literals from the business database."""
    with closing(ro_connect(path)) as connection:
        ledger = [
            tuple(row)
            for row in connection.execute(
                "SELECT tenant, principal, action, request_key, execution_id, status "
                "FROM request_ledger ORDER BY request_key"
            ).fetchall()
        ]
        outbox = [
            tuple(row)
            for row in connection.execute(
                "SELECT id, dedup_id, status FROM outbox ORDER BY id"
            ).fetchall()
        ]
        effect_delivery = [
            tuple(row)
            for row in connection.execute(
                "SELECT id, dedup_id, status, attempts, detail "
                "FROM effect_delivery ORDER BY dedup_id"
            ).fetchall()
        ]
        orders = [
            tuple(row)
            for row in connection.execute(
                "SELECT id, status, amount, version FROM purchase_orders "
                "WHERE tenant = ? ORDER BY id",
                (TENANT,),
            ).fetchall()
        ]
        budgets = [
            tuple(row)
            for row in connection.execute(
                "SELECT id, ceiling, reserved, version FROM budgets WHERE id = 'B-1'"
            ).fetchall()
        ]
        integrity = str(connection.execute("PRAGMA integrity_check").fetchone()[0])
    return {
        "ledger": ledger,
        "outbox": outbox,
        "effect_delivery": effect_delivery,
        "orders": orders,
        "budgets": budgets,
        "integrity": integrity,
    }


def receiver_observe(path: Path) -> dict[str, object]:
    """Independent read-only literals from the receiver's own database file."""
    if not path.is_file():
        return {"exists": False, "notifications": [], "inbox": []}
    with closing(ro_connect(path)) as connection:
        notifications: list[dict[str, object]] = []
        for row_id, dedup_id, document in connection.execute(
            "SELECT id, dedup_id, document FROM local_notifications ORDER BY id"
        ).fetchall():
            parsed = cast(dict[str, object], json.loads(str(document)))
            payload = cast(dict[str, object], parsed.get("payload") or {})
            order_ref = cast(dict[str, object], payload.get("order") or {})
            ref_values = cast(list[object], order_ref.get("__ref__") or [])
            notifications.append(
                {
                    "id": str(row_id),
                    "dedup_id": str(dedup_id),
                    "action_identity": cast(dict[str, object], parsed.get("action") or {}).get(
                        "identity"
                    ),
                    "action_version": cast(dict[str, object], parsed.get("action") or {}).get(
                        "version"
                    ),
                    "effect_identity": cast(dict[str, object], parsed.get("effect") or {}).get(
                        "identity"
                    ),
                    "effect_version": cast(dict[str, object], parsed.get("effect") or {}).get(
                        "version"
                    ),
                    "execution_id": parsed.get("execution_id"),
                    "approved_amount": payload.get("approved_amount"),
                    "order_key": ref_values[1] if len(ref_values) > 1 else None,
                }
            )
        inbox = [
            tuple(row)
            for row in connection.execute(
                "SELECT dedup_id, id FROM notification_inbox ORDER BY dedup_id"
            ).fetchall()
        ]
        integrity = str(connection.execute("PRAGMA integrity_check").fetchone()[0])
    return {
        "exists": True,
        "notifications": notifications,
        "inbox": inbox,
        "integrity": integrity,
    }


def single_outbox_row(observed: dict[str, object]) -> tuple[object, ...]:
    rows = cast(list[tuple[object, ...]], observed["outbox"])
    assert len(rows) == 1, rows
    return rows[0]


def deliveries_of(report: dict[str, object]) -> list[dict[str, object]]:
    return cast(list[dict[str, object]], report.get("deliveries") or [])


def commit_of(report: dict[str, object]) -> dict[str, object]:
    return cast(dict[str, object], report["commit"])
