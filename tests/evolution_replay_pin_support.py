from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

from examples.evolution_pending import replay_pin


def stage_replay_pin_module(app: Path, repository: Path, worker: Path) -> None:
    destination = app / "examples" / "evolution_pending" / "replay_pin.py"
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(repository / "examples" / "evolution_pending" / "replay_pin.py", destination)
    shutil.copy2(worker, app / worker.name)


def migrate_replay_pin(database: Path, run_root: Path) -> dict[str, object]:
    backup = run_root / "replay-pin-migration-backup.sqlite3"
    replay_pin.migrate(database, backup)
    with closing(sqlite3.connect(database)) as connection:
        column = next(
            row
            for row in connection.execute("PRAGMA table_info(request_ledger)")
            if row[1] == "candidate_pin"
        )
        pending_pin = connection.execute(
            "SELECT candidate_pin FROM request_ledger WHERE status = 'AWAITING_APPROVAL'"
        ).fetchone()
    assert column[3] == 0
    assert pending_pin == (None,)
    return {
        "replay_pin_backup_matches_pre_migration": backup.is_file(),
        "replay_pin_version": replay_pin.MIGRATION_VERSION,
    }


def replay_candidate(
    run_phase: Callable[..., dict[str, object]], candidate: object, name: str
) -> dict[str, object]:
    return run_phase(
        name,
        candidate,
        case="replay",
        default_version="2.0.0",
        order_id="PO-1",
        request_key="evolution-b1-pending",
    )


def verify_replay_pin_refusals(
    database: Path,
    run_phase: Callable[..., dict[str, object]],
    candidate: object,
    handler_calls: Callable[[str], int],
) -> None:
    with closing(sqlite3.connect(database)) as connection:
        exact_b1_pin = connection.execute(
            "SELECT candidate_pin FROM request_ledger "
            "WHERE tenant = ? AND principal = ? AND action = ? AND request_key = ?",
            (
                "tenant-a",
                "procurement-requester",
                "procurement.approve_purchase_order",
                "evolution-b1-pending",
            ),
        ).fetchone()[0]
        exact_b2_pin = connection.execute(
            "SELECT candidate_pin FROM request_ledger "
            "WHERE tenant = ? AND principal = ? AND action = ? AND request_key = ?",
            (
                "tenant-a",
                "procurement-requester",
                "procurement.approve_purchase_order",
                "evolution-b2-pending",
            ),
        ).fetchone()[0]
    assert isinstance(exact_b1_pin, str) and isinstance(exact_b2_pin, str)
    try:
        for label, stored_pin in (("missing", None), ("wrong candidate", exact_b2_pin)):
            with closing(sqlite3.connect(database)) as connection:
                connection.execute(
                    "UPDATE request_ledger SET candidate_pin = ? WHERE tenant = ? "
                    "AND principal = ? AND action = ? AND request_key = ?",
                    (
                        stored_pin,
                        "tenant-a",
                        "procurement-requester",
                        "procurement.approve_purchase_order",
                        "evolution-b1-pending",
                    ),
                )
                connection.commit()
            phase = f"replay refuses {label} exact pin"
            assert replay_candidate(run_phase, candidate, phase)["status"] == "refused"
            assert handler_calls(phase) == 0
    finally:
        with closing(sqlite3.connect(database)) as connection:
            connection.execute(
                "UPDATE request_ledger SET candidate_pin = ? WHERE tenant = ? "
                "AND principal = ? AND action = ? AND request_key = ?",
                (
                    exact_b1_pin,
                    "tenant-a",
                    "procurement-requester",
                    "procurement.approve_purchase_order",
                    "evolution-b1-pending",
                ),
            )
            connection.commit()
