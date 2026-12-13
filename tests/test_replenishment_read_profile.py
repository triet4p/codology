"""The replenishment CLI read-profile selector fails closed.

Selecting the lab PostgreSQL profile is host configuration, not a silent
fallback: an unknown profile, a missing or conflicting selector, a write
command given both selectors, the read-only Databricks profile for
``order``, or a profile whose connection environment is absent must
refuse before any backend answers — and never fall back to the SQLite
file path.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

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


def test_db_and_databricks_profile_together_are_refused() -> None:
    completed = _run_cli("read", "--db", "some-file.sqlite", "--profile", "databricks-lab")
    assert completed.returncode == 2
    assert "exactly one of --db or --profile" in completed.stderr
    assert completed.stdout == ""


def test_order_db_and_databricks_profile_together_are_refused() -> None:
    completed = _run_cli(
        "order",
        "--db",
        "some-file.sqlite",
        "--request-key",
        "profile-must-not-write",
        "--profile",
        "databricks-lab",
    )
    assert completed.returncode == 2
    assert "exactly one of --db or --profile" in completed.stderr
    assert completed.stdout == ""


def test_order_on_databricks_profile_is_refused_at_bind_without_fallback() -> None:
    completed = _run_cli(
        "order",
        "--profile",
        "databricks-lab",
        "--request-key",
        "profile-must-not-write",
    )
    assert completed.returncode == 1
    assert "binding refused for order" in completed.stderr
    # The order bind proves the read binding first: on a lab host the
    # refusal names the missing write capability from the proof, while
    # a host without the lab transport refuses the unprovable binding.
    # Either way the refusal is at bind, before any order path runs.
    assert "no write capability" in completed.stderr or "could not be proven" in completed.stderr
    assert "no fallback backend is tried" in completed.stderr
    assert completed.stdout == ""


def test_order_without_db_or_profile_is_refused() -> None:
    completed = _run_cli("order", "--request-key", "profile-must-not-write")
    assert completed.returncode == 2
    assert "exactly one of --db or --profile" in completed.stderr
    assert completed.stdout == ""


def test_order_postgres_profile_without_lab_connection_env_is_refused_without_fallback() -> None:
    completed = _run_cli(
        "order",
        "--profile",
        "postgres-lab",
        "--request-key",
        "profile-must-not-write",
    )
    assert completed.returncode == 1
    assert "REPL_LAB_PG_URL" in completed.stderr
    assert completed.stdout == ""


def test_databricks_cli_transport_classifies_permission_and_warehouse_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json as json_module
    from subprocess import CompletedProcess

    import examples.replenishment.databricks_profile as databricks_profile
    from codology.adapters.databricks.declaration import (
        PermissionRefused,
        WarehouseUnavailable,
    )

    def denied(command: list[str], **kwargs: object) -> CompletedProcess[str]:
        return CompletedProcess(
            args=command,
            returncode=1,
            stdout=json_module.dumps(
                {
                    "status": {
                        "state": "FAILED",
                        "error": {"message": "ACCESS_DENIED: not permitted"},
                    }
                }
            ),
            stderr="",
        )

    monkeypatch.setattr(databricks_profile.subprocess, "run", denied)
    executor = databricks_profile.DatabricksCliExecutor("warehouse-1", cli_profile="lab")
    with pytest.raises(PermissionRefused):
        executor.execute("SELECT 1", ())

    def unreachable(command: list[str], **kwargs: object) -> CompletedProcess[str]:
        return CompletedProcess(args=command, returncode=1, stdout="", stderr="no route")

    monkeypatch.setattr(databricks_profile.subprocess, "run", unreachable)
    with pytest.raises(WarehouseUnavailable):
        executor.execute("SELECT 1", ())


def test_databricks_cli_transport_refuses_multi_chunk_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json as json_module
    from subprocess import CompletedProcess

    import examples.replenishment.databricks_profile as databricks_profile
    from codology.adapters.databricks.declaration import WarehouseUnavailable

    def succeeded(manifest: dict[str, object], result: dict[str, object]) -> object:
        def run(command: list[str], **kwargs: object) -> CompletedProcess[str]:
            return CompletedProcess(
                args=command,
                returncode=0,
                stdout=json_module.dumps(
                    {
                        "status": {"state": "SUCCEEDED"},
                        "manifest": {
                            "schema": {"columns": [{"type_name": "LONG"}]},
                            **manifest,
                        },
                        "result": {"data_array": [["1"]], **result},
                    }
                ),
                stderr="",
            )

        return run

    executor = databricks_profile.DatabricksCliExecutor("warehouse-1", cli_profile="lab")
    multi_chunk_cases: list[tuple[dict[str, object], dict[str, object]]] = [
        ({"truncated": True, "total_row_count": 1}, {"next_chunk_index": None}),
        ({"truncated": False, "total_row_count": 1}, {"next_chunk_index": 1}),
        ({"truncated": False, "total_row_count": 1}, {"next_chunk_internal_link": "chunk-2"}),
        ({"truncated": False, "total_row_count": 3}, {"next_chunk_index": None}),
    ]
    for manifest, result in multi_chunk_cases:
        monkeypatch.setattr(databricks_profile.subprocess, "run", succeeded(manifest, result))
        with pytest.raises(WarehouseUnavailable):
            executor.execute("SELECT 1", ())

    monkeypatch.setattr(
        databricks_profile.subprocess,
        "run",
        succeeded({"truncated": False, "total_row_count": 1}, {"next_chunk_index": None}),
    )
    assert executor.execute("SELECT 1", ()) == [(1,)]


def test_databricks_profile_without_cli_transport_is_refused_without_fallback() -> None:
    from examples.replenishment.binding import ProfileRefused
    from examples.replenishment.databricks_profile import bind_databricks_lab_read

    with pytest.raises(ProfileRefused, match="WarehouseUnavailable"):
        bind_databricks_lab_read(cli_path="codology-no-such-cli-binary")


def test_order_db_and_postgres_profile_together_are_refused() -> None:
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
    assert "exactly one of --db or --profile" in completed.stderr
    assert completed.stdout == ""
