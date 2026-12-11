"""Exercise durable Action behavior from a locally installed candidate wheel."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import uuid
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import cast

import pytest
import test_host_durable_action_process as s18

from codology.artifacts.build import ArtifactFile, ArtifactProvenance, PinnedComponent
from codology.artifacts.candidate import (
    CandidatePins,
    WheelPin,
    admit_candidate,
)
from codology.artifacts.candidate_install import install_candidate
from codology.artifacts.channel import ArtifactRef
from examples.conditional_approval.host_acceptance_support import ObservedState

_REPO = Path(__file__).resolve().parents[1]
_RUNNER = _REPO / "tests" / "run_durable_action_process.py"
_WORKER = _REPO / "tests" / "run_installed_durable_action_worker.py"
_APP = _REPO / "examples" / "conditional_approval"


@pytest.fixture(scope="module")
def installed_lab() -> Iterator[tuple[Path, Path]]:
    wheelhouse_text = os.environ.get("CODOLOGY_CANDIDATE_WHEELHOUSE")
    candidate_text = os.environ.get("CODOLOGY_CANDIDATE_WHEEL")
    trust_text = os.environ.get("CODOLOGY_CANDIDATE_TRUST_INPUT")
    if not wheelhouse_text or not candidate_text or not trust_text:
        pytest.fail(
            "candidate wheelhouse, candidate wheel, and independent trust input "
            "must be provided explicitly"
        )
    wheelhouse = Path(wheelhouse_text).resolve()
    candidate = Path(candidate_text).resolve()
    trust_path = Path(trust_text).resolve()
    if candidate.parent != wheelhouse:
        pytest.fail("candidate wheel must be a direct member of the explicit wheelhouse")
    record = json.loads(trust_path.read_text(encoding="utf-8"))
    root_pin = next(item for item in record["wheels"] if item["kind"] == "package")
    if candidate.name != root_pin["filename"]:
        pytest.fail("explicit candidate wheel disagrees with the separately trusted root pin")
    provenance_data = record["provenance"]
    provenance = ArtifactProvenance(
        format=provenance_data["format"],
        kind=provenance_data["kind"],
        name=provenance_data["name"],
        version=provenance_data["version"],
        digest=provenance_data["digest"],
        revision=provenance_data["revision"],
        files=tuple(ArtifactFile(**item) for item in provenance_data["files"]),
        closure=tuple(PinnedComponent(**item) for item in provenance_data["closure"]),
    )
    pins = CandidatePins(
        ref=ArtifactRef(**record["ref"]),
        revision=record["revision"],
        provenance=provenance,
        wheels=tuple(WheelPin(**item) for item in record["wheels"]),
    )
    root = _REPO / ".tmp" / f"installed-durable-action-{uuid.uuid4().hex}"
    root.mkdir(parents=True)
    try:
        admitted = admit_candidate(
            pins,
            wheelhouse=wheelhouse,
            destination=root / "admitted",
            lock_path=_REPO / "uv.lock",
            roots=["argon2-cffi"],
            extras=["host"],
        )
        app = root / "app"
        app.mkdir()
        shutil.copy2(_RUNNER, app / "run_durable_action_process.py")
        shutil.copy2(_WORKER, app / "run_installed_durable_action_worker.py")
        shutil.copytree(_APP, app / "examples" / "conditional_approval")
        installed = install_candidate(
            admitted,
            environment=root / "environment",
            working_directory=app,
        )
        yield installed.python, app
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _candidate_child(
    installed_lab: tuple[Path, Path], mode: str, payload: dict[str, object]
) -> dict[str, object]:
    python, app = installed_lab
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "VIRTUAL_ENV")
    }
    environment["PYTHONNOUSERSITE"] = "1"
    result = subprocess.run(
        [str(python), str(app / "run_installed_durable_action_worker.py"), mode],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        cwd=app,
        env=environment,
        check=False,
        timeout=180,
    )
    if result.returncode != 0:
        raise s18.WorkerBlocked(
            f"candidate {mode} worker failed: {(result.stderr or result.stdout)[-1500:]}"
        )
    raw_decoded: object = json.loads(result.stdout)
    if not isinstance(raw_decoded, dict):
        raise s18.WorkerBlocked(f"candidate {mode} worker returned invalid output")
    decoded = cast(dict[str, object], raw_decoded)
    if decoded.get("status") != "ok":
        raise s18.WorkerBlocked(f"candidate {mode} worker returned invalid output")
    origin = Path(str(decoded.get("codology_origin"))).resolve()
    site_packages = python.parents[1] / "Lib" / "site-packages"
    if not origin.is_relative_to(site_packages.resolve()):
        raise s18.WorkerBlocked(
            "candidate worker imported codology outside its installed environment"
        )
    return decoded


def _bind_candidate_child(
    monkeypatch: pytest.MonkeyPatch,
    installed_lab: tuple[Path, Path],
) -> None:
    def child(mode: str, payload: dict[str, object]) -> dict[str, object]:
        return _candidate_child(installed_lab, mode, payload)

    monkeypatch.setattr(s18, "_child", child)


def _readonly_record(path: Path, locator: str) -> dict[str, object]:
    uri = path.resolve().as_uri() + "?mode=ro"
    import sqlite3

    with sqlite3.connect(uri, uri=True) as connection:
        connection.execute("PRAGMA query_only = ON")
        row = connection.execute(
            "SELECT payload FROM durable_locator_record WHERE record_id = ?", (locator,)
        ).fetchone()
    assert row is not None
    return json.loads(str(row[0]))


def _observe_readonly(path: Path, layout: str) -> ObservedState:
    uri = path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        connection.execute("PRAGMA query_only = ON")
        assert connection.execute("PRAGMA query_only").fetchone() == (1,)
        if layout == "standard":
            orders = connection.execute(
                "SELECT id, tenant, scope, status, amount, version FROM purchase_orders ORDER BY id"
            ).fetchall()
            budgets = connection.execute(
                "SELECT id, tenant, scope, ceiling, reserved, version FROM budgets ORDER BY id"
            ).fetchall()
        else:
            orders = connection.execute(
                "SELECT order_key, tenant_code, scope_code, state, face_value, revision_no "
                "FROM procurement_orders ORDER BY order_key"
            ).fetchall()
            budgets = connection.execute(
                "SELECT budget_key, tenant_code, scope_code, cap_value, "
                "reserved_value, revision_no "
                "FROM finance_budgets ORDER BY budget_key"
            ).fetchall()
        ledger = connection.execute(
            "SELECT tenant, principal, action, request_key, execution_id, action_version, status "
            "FROM request_ledger ORDER BY request_key"
        ).fetchall()
        decisions = connection.execute(
            "SELECT callback_key, execution_id, decision, intent_fingerprint, principal "
            "FROM approval_decisions ORDER BY callback_key"
        ).fetchall()
        audit = connection.execute(
            "SELECT callback_key, execution_id, principal, code, decision "
            "FROM approval_audit ORDER BY attempt_id"
        ).fetchall()
        outcomes = connection.execute(
            "SELECT callback_key, execution_id, outcome FROM approval_resume_outcomes "
            "ORDER BY callback_key"
        ).fetchall()
        outbox = connection.execute(
            "SELECT dedup_id, payload, status FROM outbox ORDER BY dedup_id"
        ).fetchall()
    return ObservedState(
        tuple(tuple(row) for row in orders),
        tuple(tuple(row) for row in budgets),
        tuple(tuple(row) for row in ledger),
        tuple(tuple(row) for row in decisions),
        tuple(tuple(row) for row in audit),
        tuple(tuple(row) for row in outcomes),
        tuple(tuple(row) for row in outbox),
    )


def test_installed_candidate_commits_exact_action_after_restart(
    installed_lab: tuple[Path, Path], lane: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind_candidate_child(monkeypatch, installed_lab)
    case = s18.prepare_case(lane / "positive")
    manifest = s18.manifest_for(case)
    initial = _observe_readonly(case.fixture.business, case.fixture.layout)
    issued = s18.issue_locator(case, "workflow-budget-process")
    after_issue = _observe_readonly(case.fixture.business, case.fixture.layout)
    assert after_issue == initial
    record = _readonly_record(case.store_path, issued.locator)
    assert record["pin_reference"] == manifest["pin_reference"]
    assert record["target"] == manifest["target"]

    invoked = s18.invoke_worker(
        case,
        locator=issued.locator,
        old_locator=None,
        old_order_handle=None,
        probe=True,
    )
    assert issued.pid != invoked["pid"]
    assert issued.locator not in json.dumps(invoked)
    reply = cast(dict[str, object], invoked["reply"])
    assert reply["outcome"] == "committed"
    body = cast(dict[str, object], reply["body"])
    assert body["status"] == "COMMITTED"
    assert body["request_key"] == s18.wiring.REQUEST_KEY
    probe = cast(dict[str, object], invoked["probe"])
    assert probe["outcome"] == "resolved"
    assert probe["revision"] == 1

    observed = _observe_readonly(case.fixture.business, case.fixture.layout)
    s18.assert_positive_observation(s18.state_rows(observed), manifest)
    assert s18.canary_orders(s18.state_rows(observed)) == list(s18.EXPECTED_ORDERS[2])
    assert _readonly_record(case.store_path, issued.locator) == record


def test_installed_candidate_refuses_after_live_authority_revocation(
    installed_lab: tuple[Path, Path], lane: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind_candidate_child(monkeypatch, installed_lab)
    case = s18.prepare_case(lane / "revoked")
    issued = s18.issue_locator(case, "workflow-revoked-candidate")
    before = _observe_readonly(case.fixture.business, case.fixture.layout)
    record_before = _readonly_record(case.store_path, issued.locator)
    from codology.host.authority.resolver_trust import ResolverTrustStore

    ResolverTrustStore(case.trust_path).revoke(case.resolver_id)
    after_revoke = _observe_readonly(case.fixture.business, case.fixture.layout)
    record_after_revoke = _readonly_record(case.store_path, issued.locator)
    assert after_revoke == before
    assert record_after_revoke == record_before
    refused = s18.invoke_worker(
        case,
        locator=issued.locator,
        old_locator=None,
        old_order_handle=None,
        probe=False,
    )
    after = _observe_readonly(case.fixture.business, case.fixture.layout)
    record_after = _readonly_record(case.store_path, issued.locator)
    assert after == after_revoke
    assert record_after == record_before
    assert cast(dict[str, object], refused["reply"])["outcome"] == "refused"
    assert issued.pid != refused["pid"]
    refused_text = json.dumps(refused)
    for protected in (
        issued.locator,
        s18.PIN_REFERENCE,
        "B-1",
        "PO-1",
        "99_999",
        "CANARY_SCOPE_SENTINEL",
    ):
        assert protected not in refused_text


@pytest.fixture()
def lane() -> Iterator[Path]:
    root = _REPO / ".tmp" / f"installed-durable-action-cases-{uuid.uuid4().hex}"
    root.mkdir(parents=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)
