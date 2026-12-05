"""The durable process runner proves restart and host transition through public APIs."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import cast


def test_process_runner_resolves_exact_locator_after_issuer_exit() -> None:
    runner = Path(__file__).with_name("run_durable_process.py")
    result = subprocess.run(
        [sys.executable, str(runner)],
        cwd=Path(__file__).resolve().parents[1],
        text=True,
        capture_output=True,
        check=False,
        timeout=300,
    )

    assert result.returncode == 0
    report = cast(dict[str, object], json.loads(result.stdout))
    assert report["status"] == "passed"
    assert isinstance(report["run_id"], str) and report["run_id"]
    source = cast(dict[str, str], report["source"])
    assert source["runner_digest"].startswith("sha256:")
    assert source["function_artifact_digest"].startswith("sha256:")
    assert report["issuer_process_exited_before_resolve"] is True
    assert report["resolver_host_distinct"] is True
    assert report["issuer_restarted_before_host_b_resolve"] is True
    observed = cast(dict[str, object], report["observed"])
    assert observed["issuer_restart"] == {"count": 2, "keys": ["C-2", "C-1"]}
    resolved = cast(dict[str, object], observed["resolved"])
    assert resolved == {
        "definition": "conformance.route_target",
        "key": "C-2",
        "revision": 1,
        "projection": {"label": "second-target", "rank": 1},
        "fresh_ref": True,
        "missing_exact_pin_refused": True,
    }
    routes = cast(dict[str, object], observed["routes"])
    assert routes["explicit"] == {
        "keys": ["C-2"],
        "next_keys": ["C-1"],
        "count": 2,
        "next_count": 2,
        "has_cursor": True,
    }
    assert routes["discovered"] == {"keys": ["C-2"], "count": 2}
    observer = cast(dict[str, object], observed["observer"])
    assert observer == {
        "target_present": True,
        "target_revision": 1,
        "target_projection": {"label": "second-target", "rank": 1},
        "locator_record_present": True,
        "locator_status": "active",
    }
    assert observed["observer_unchanged"] is True
    domain_transfers = cast(list[dict[str, object]], report["domain_transfers"])
    assert {transfer["domain"] for transfer in domain_transfers} == {
        "library",
        "clinic",
        "procurement-finance",
    }
    assert all(transfer["status"] == "passed" for transfer in domain_transfers)
    by_domain = {
        cast(str, transfer["domain"]): transfer for transfer in domain_transfers
    }
    assert by_domain["library"]["resolver_layout"] == "remapped"
    assert by_domain["library"]["operation_pin_status"] == "verified"
    finance = cast(dict[str, object], by_domain["procurement-finance"])
    assert finance["operation_pin_status"] == "verified"
    assert finance["expected"] == {
        "keys": ["POOL-1"],
        "target_key": "POOL-1",
        "projection": {"label": "central-fund", "capacity": 1200},
    }
    finance_observed = cast(dict[str, object], finance["observed"])
    assert finance_observed["observer_unchanged"] is True
    matrix = cast(list[dict[str, object]], report["refusal_matrix"])
    assert [cast(str, vector["id"]) for vector in matrix] == [
        "wrong-tenant-canary",
        "wrong-scope-canary",
        "revoked-resolver-enrollment",
        "stale-exact-revision",
        "missing-exact-pin-valid-default",
        "prior-session-handle",
        "retired-target",
        "purged-target",
    ]
    assert all(vector["status"] == "passed" for vector in matrix)
    by_vector = {cast(str, vector["id"]): vector for vector in matrix}
    expected_codes = {
        "wrong-tenant-canary": "DENIED",
        "wrong-scope-canary": "DENIED",
        "revoked-resolver-enrollment": "DENIED",
        "stale-exact-revision": "CONFLICT",
        "missing-exact-pin-valid-default": "DENIED",
        "prior-session-handle": "DENIED",
        "retired-target": "DENIED",
        "purged-target": "DENIED",
    }
    assert {
        name: cast(dict[str, object], by_vector[name]["expected"])["public_code"]
        for name in expected_codes
    } == expected_codes
    observed_vectors = {
        name: cast(dict[str, object], by_vector[name]["observed"])
        for name in expected_codes
    }
    assert observed_vectors["stale-exact-revision"]["provider_reads"] == 1
    assert all(
        observed_vectors[name]["provider_reads"] == 0
        for name in expected_codes
        if name != "stale-exact-revision" and name != "prior-session-handle"
    )
    assert (
        observed_vectors["prior-session-handle"]["handle_refused_in_fresh_process"] is True
    )
    assert observed_vectors["missing-exact-pin-valid-default"]["default_pin_valid"] is True
    assert all(
        observed_vectors[name]["key_active_after_reopen"] is False
        for name in ("retired-target", "purged-target")
    )
    assert all(
        cast(dict[str, object], vector["observed"])["observer_unchanged"] is True
        and cast(dict[str, object], vector["observed"])["business_state_unchanged"] is True
        for vector in matrix
    )
    suites = cast(dict[str, dict[str, object]], report["vector_suites"])
    assert set(suites) == {
        "typed-read-and-identity",
        "governed-link-traversal",
        "durable-trust-and-pin-refusal",
    }
    assert all(suite["status"] == "passed" for suite in suites.values())
    assert "transfer_key" not in result.stdout
    assert "resolver_credential" not in result.stdout
