"""The replenishment CLI read-profile selector fails closed.

Selecting the lab PostgreSQL profile is host configuration, not a silent
fallback: an unknown profile, a missing or conflicting selector, a write
command given a profile, or a profile whose connection environment is
absent must refuse before any backend answers — and never fall back to
the SQLite file path.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def _run_cli(*arguments: str) -> subprocess.CompletedProcess[str]:
    env = {key: value for key, value in os.environ.items() if key != "REPL_LAB_PG_URL"}
    return subprocess.run(
        [sys.executable, "-m", "examples.replenishment", *arguments],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_unknown_profile_is_refused_at_the_cli() -> None:
    completed = _run_cli("read", "--profile", "no-such-profile")
    assert completed.returncode == 2
    assert "invalid choice" in completed.stderr
    assert completed.stdout == ""


def test_db_and_profile_together_are_refused() -> None:
    completed = _run_cli("decide", "--db", "some-file.sqlite", "--profile", "postgres-lab")
    assert completed.returncode == 2
    assert "exactly one of --db or --profile" in completed.stderr
    assert completed.stdout == ""


def test_missing_selector_is_refused() -> None:
    completed = _run_cli("read")
    assert completed.returncode == 2
    assert "exactly one of --db or --profile" in completed.stderr
    assert completed.stdout == ""


def test_profile_without_lab_connection_env_is_refused_without_fallback() -> None:
    completed = _run_cli("read", "--profile", "postgres-lab")
    assert completed.returncode == 1
    assert "REPL_LAB_PG_URL" in completed.stderr
    assert completed.stdout == ""


def test_order_command_rejects_the_read_profile() -> None:
    completed = _run_cli(
        "order",
        "--db",
        "some-file.sqlite",
        "--request-key",
        "profile-must-not-write",
        "--profile",
        "postgres-lab",
    )
    assert completed.returncode == 2
    assert "unrecognized arguments" in completed.stderr
    assert completed.stdout == ""
