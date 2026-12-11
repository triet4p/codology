"""Parent-side helpers for the outside-checkout two-process restart lane.

The independent observer reads the persisted fixture SQLite through the
parent runner's own read-only connection, never through a provider the
host child used. The child launcher runs the copied child script with
the installed candidate interpreter in isolated mode, a scrubbed
environment and the lab passwords handed over only through an
environment variable; it parses the single ``RESULT`` JSON line the
child prints and never forwards raw child output into the report.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path
from typing import cast


def independent_observer(business_path: Path) -> dict[str, object]:
    """Read the persisted fixture through the parent's own connection."""
    with closing(sqlite3.connect(f"file:{business_path.as_posix()}?mode=ro", uri=True)) as conn:
        conn.execute("PRAGMA query_only = ON")
        ledger = conn.execute(
            "SELECT action, execution_id, action_version, status FROM request_ledger "
            "ORDER BY request_key"
        ).fetchall()
        order = conn.execute(
            "SELECT status, amount, version FROM purchase_orders ORDER BY id"
        ).fetchone()
        budget = conn.execute("SELECT reserved, version FROM budgets ORDER BY id").fetchone()
        decisions = conn.execute("SELECT COUNT(*) FROM approval_decisions").fetchone()
        outbox = conn.execute("SELECT COUNT(*) FROM outbox").fetchone()
    return {
        "ledger_rows": len(ledger),
        "ledger_action": ledger[0][0] if ledger else None,
        "execution_id": ledger[0][1] if ledger else None,
        "ledger_pin": ledger[0][2] if ledger else None,
        "ledger_status": ledger[0][3] if ledger else None,
        "po_status": order[0] if order else None,
        "po_amount": order[1] if order else None,
        "po_version": order[2] if order else None,
        "budget_reserved": budget[0] if budget else None,
        "budget_version": budget[1] if budget else None,
        "decisions": decisions[0] if decisions else None,
        "outbox_rows": outbox[0] if outbox else None,
    }


def child_env(
    passwords: dict[str, str], *, credential_env: str, passwords_env: str
) -> dict[str, str]:
    """Return a scrubbed environment for an installed-interpreter child."""
    env = dict(os.environ)
    for key in ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "VIRTUAL_ENV", credential_env):
        env.pop(key, None)
    env["PYTHONNOUSERSITE"] = "1"
    env["UV_NO_INDEX"] = "1"
    env[passwords_env] = json.dumps(passwords, sort_keys=True)
    return env


def run_child(
    python: Path,
    mode: str,
    *,
    child_path: Path,
    run_root: Path,
    staged_app: Path,
    checkout_root: Path,
    work_dir: Path,
    passwords: dict[str, str],
    credential_env: str,
    passwords_env: str,
) -> tuple[subprocess.CompletedProcess[str], dict[str, object] | None]:
    """Run one child mode to exit and parse its RESULT line, if any."""
    completed = subprocess.run(
        [
            str(python),
            "-I",
            str(child_path),
            "--mode",
            mode,
            "--run-root",
            str(run_root),
            "--staged-app",
            str(staged_app),
            "--checkout-root",
            str(checkout_root),
        ],
        capture_output=True,
        text=True,
        check=False,
        cwd=work_dir,
        env=child_env(passwords, credential_env=credential_env, passwords_env=passwords_env),
        stdin=subprocess.DEVNULL,
        timeout=600,
    )
    result: dict[str, object] | None = None
    for line in completed.stdout.splitlines():
        if line.startswith("RESULT "):
            try:
                parsed = json.loads(line[len("RESULT ") :])
            except ValueError:
                parsed = None
            if isinstance(parsed, dict):
                result = cast(dict[str, object], parsed)
    return completed, result


def child_error(completed: subprocess.CompletedProcess[str]) -> str:
    """Return the last non-empty child stderr line for a FAIL detail."""
    lines = [line for line in completed.stderr.splitlines() if line.strip()]
    return lines[-1] if lines else "no_stderr"
