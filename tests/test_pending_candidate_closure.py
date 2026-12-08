"""Pending execution retains its exact closure and resumes in a rebuilt lab.

The lab seeds two independent candidate versions from separately recorded
artifacts.  One pending execution is created in an installed candidate, its
environment and admitted input are removed, and a fresh environment is rebuilt
only from the retained closure bytes before a separate process resumes it.
Every negative case is read back through an independent ``mode=ro`` SQLite
connection.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import sqlite3
import subprocess
import sys
from collections.abc import Iterator, Mapping
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest

from codology.actions.waiting import decode_awaiting
from codology.artifacts.build import ArtifactProvenance
from codology.artifacts.candidate import (
    CandidatePins,
    WheelPin,
    admit_candidate,
)
from codology.artifacts.candidate_install import InstalledCandidate, install_candidate
from codology.artifacts.channel import ArtifactRef
from codology.host.exact_binding import ExecutionBindingTrust
from codology.host.pending_closure import PendingClosureStore

_REPO = Path(__file__).resolve().parents[1]
_WORKER = Path(__file__).with_name("run_pending_closure_worker.py")
_VERSION = "1.0.0"
_REQUEST_KEY = "pending-closure-lab"
_AMOUNT = 40_000


@dataclass(frozen=True, slots=True)
class _Lab:
    version: str
    installed: InstalledCandidate
    app: Path
    admitted: Path
    inputs: Path
    admitted_document: dict[str, object]
    trust: ExecutionBindingTrust


def _scratch_root() -> Path:
    scratch_text = os.environ.get("CODOLOGY_EVOLUTION_SCRATCH")
    if not scratch_text:
        pytest.fail("authorized outside-checkout scratch root must be explicit")
    scratch_root = Path(scratch_text).resolve()
    if scratch_root.is_relative_to(_REPO):
        pytest.fail("candidate scratch root must be outside the checkout")
    scratch_root.mkdir(parents=True, exist_ok=True)
    return scratch_root


def _inputs() -> tuple[Path, dict[str, object]]:
    inputs_text = os.environ.get("CODOLOGY_PENDING_CLOSURE_INPUTS")
    trust_text = os.environ.get("CODOLOGY_PENDING_CLOSURE_TRUST")
    digest_text = os.environ.get("CODOLOGY_PENDING_CLOSURE_TRUST_SHA256")
    if not inputs_text or not trust_text or not digest_text:
        pytest.fail("pending-closure inputs, trust manifest and recorded digest must be explicit")
    root = Path(inputs_text).resolve()
    trust_path = Path(trust_text).resolve()
    try:
        trust_path.relative_to(root)
    except ValueError:
        pytest.fail("the trust manifest must be a member of the explicit input root")
    actual = "sha256:" + hashlib.sha256(trust_path.read_bytes()).hexdigest()
    if actual != digest_text:
        pytest.fail("the separately recorded pending-closure trust digest does not match")
    document = cast(dict[str, object], json.loads(trust_path.read_text(encoding="utf-8")))
    profile = cast(dict[str, str], document["profile"])
    actual_platform = (
        "win_amd64"
        if platform.system() == "Windows" and platform.machine().lower() in ("amd64", "x86_64")
        else f"{platform.system().lower()}_{platform.machine().lower()}"
    )
    uv_version = subprocess.run(
        ["uv", "--version"], capture_output=True, text=True, check=True
    ).stdout.split()[1]
    if (
        profile["python"] != platform.python_version()
        or profile["platform"] != actual_platform
        or profile["uv"] != uv_version
    ):
        pytest.fail("the lab toolchain differs from the separately provisioned profile")
    return root, document


def _pins(root_record: Mapping[str, object]) -> CandidatePins:
    return CandidatePins(
        ref=ArtifactRef(**cast(dict[str, str], root_record["ref"])),
        revision=str(root_record["revision"]),
        provenance=ArtifactProvenance.from_dict(cast(dict[str, object], root_record["provenance"])),
        wheels=tuple(
            WheelPin(**cast(dict[str, str], item))
            for item in cast(list[object], root_record["wheels"])
        ),
    )


def _extract_domain(archive: Path, destination: Path) -> None:
    import tarfile
    from pathlib import PurePosixPath

    with tarfile.open(archive, "r:gz") as bundle:
        for member in bundle.getmembers():
            relative = PurePosixPath(member.name)
            if relative.is_absolute() or ".." in relative.parts:
                raise AssertionError("domain artifact contains an unsafe path")
            target = destination.joinpath(*relative.parts)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            if not member.isfile():
                continue
            source = bundle.extractfile(member)
            if source is None:
                raise AssertionError("domain artifact member cannot be read")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source.read())


@pytest.fixture(scope="module")
def closure_lab() -> Iterator[_Lab]:
    inputs, document = _inputs()
    scratch = _scratch_root() / f"pending-closure-{uuid4().hex}"
    root_record = cast(dict[str, object], document["root"])
    records = {
        str(item["candidate_version"]): item
        for item in cast(list[dict[str, object]], document["records"])
    }
    record = records[_VERSION]
    workspace = scratch / _VERSION
    app = workspace / "app"
    app.mkdir(parents=True)
    _extract_domain(inputs / str(record["domain_filename"]), app / "examples")
    shutil.copy2(_WORKER, app / _WORKER.name)
    try:
        admitted = admit_candidate(
            _pins(root_record),
            wheelhouse=inputs / "wheelhouse",
            destination=workspace / "admitted",
            lock_path=_REPO / "uv.lock",
            roots=["argon2-cffi"],
            extras=["host"],
        )
        with pytest.MonkeyPatch.context() as monkeypatch:
            monkeypatch.setenv("UV_PYTHON", sys.executable)
            installed = install_candidate(
                admitted,
                environment=workspace / "environment",
                working_directory=app,
            )
        trust = ExecutionBindingTrust.from_document(record["trust"])
        yield _Lab(
            _VERSION,
            installed,
            app,
            admitted.directory,
            inputs,
            document,
            trust,
        )
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _environment() -> dict[str, str]:
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "VIRTUAL_ENV")
    }
    environment["PYTHONNOUSERSITE"] = "1"
    environment["UV_NO_INDEX"] = "1"
    return environment


def _run(
    lab: _Lab,
    case: str,
    *,
    database: Path,
    store: Path,
    execution_id: str | None = None,
    interrupt_after: int | None = None,
    python: Path | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "version": lab.version,
        "case": case,
        "database": str(database),
        "store": str(store),
        "inputs": str(lab.inputs),
        "admitted": str(lab.admitted),
        "trust": str(lab.inputs / "pending-closure-inputs.json"),
    }
    if execution_id is not None:
        payload["execution_id"] = execution_id
    if interrupt_after is not None:
        payload["interrupt_after"] = interrupt_after
    completed = subprocess.run(
        [str(python or lab.installed.python), str(lab.app / _WORKER.name)],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        cwd=lab.app,
        env=_environment(),
        check=False,
        timeout=180,
    )
    if completed.returncode != 0:
        raise AssertionError(
            f"pending-closure worker failed: {(completed.stderr or completed.stdout)[-2000:]}"
        )
    return cast(dict[str, object], json.loads(completed.stdout))


def _observe(database: Path) -> dict[str, object]:
    uri = database.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        connection.execute("PRAGMA query_only = ON")
        assert connection.execute("PRAGMA query_only").fetchone() == (1,)
        order = connection.execute(
            "SELECT status, approved_amount, version FROM purchase_orders "
            "WHERE tenant = 'tenant-a' AND id = 'PO-1'"
        ).fetchone()
        budget = connection.execute(
            "SELECT reserved, version FROM budgets WHERE tenant = 'tenant-a' AND id = 'B-1'"
        ).fetchone()
        ledger = connection.execute(
            "SELECT tenant, principal, action, request_key, execution_id, "
            "action_version, status, payload FROM request_ledger ORDER BY request_key"
        ).fetchall()
        decisions = connection.execute(
            "SELECT decision, intent_fingerprint, execution_id FROM approval_decisions"
        ).fetchall()
        names = {
            cast(str, row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        audit = (
            connection.execute(
                "SELECT attempt_id, execution_id, code, decision FROM approval_audit "
                "ORDER BY attempt_id"
            ).fetchall()
            if "approval_audit" in names
            else []
        )
        resume_outcomes = (
            connection.execute(
                "SELECT execution_id, outcome FROM approval_resume_outcomes ORDER BY execution_id"
            ).fetchall()
            if "approval_resume_outcomes" in names
            else []
        )
        outbox = (
            connection.execute(
                "SELECT id, dedup_id, payload, status FROM approval_outbox ORDER BY id"
            ).fetchall()
            if "approval_outbox" in names
            else []
        )
    return {
        "order": tuple(order) if order is not None else None,
        "budget": tuple(budget) if budget is not None else None,
        "ledger": tuple(tuple(row) for row in ledger),
        "decisions": tuple(tuple(row) for row in decisions),
        "audit": tuple(tuple(row) for row in audit),
        "resume_outcomes": tuple(tuple(row) for row in resume_outcomes),
        "outbox": tuple(tuple(row) for row in outbox),
    }


def _waiting_closure(observed: Mapping[str, object]) -> tuple[str, str]:
    ledger = cast(tuple[tuple[object, ...], ...], observed["ledger"])
    assert len(ledger) == 1
    row = ledger[0]
    assert row[0] == "tenant-a"
    assert row[3] == _REQUEST_KEY
    assert row[6] == "AWAITING_APPROVAL"
    execution_id = cast(str, row[4])
    waiting = decode_awaiting(cast(str, row[7]))
    assert waiting is not None and waiting.execution_id == execution_id
    closure = waiting.closure
    assert closure is not None
    return execution_id, closure


def _assert_stable(observed: Mapping[str, object], before: Mapping[str, object]) -> None:
    for key in ("order", "budget", "ledger", "decisions", "outbox"):
        assert observed[key] == before[key]


def _assert_refused_without_effects(
    observed: Mapping[str, object], before: Mapping[str, object], execution_id: str
) -> None:
    _assert_stable(observed, before)
    assert observed["outbox"] == ()
    _assert_approval_recorded(observed, execution_id)


def _assert_approval_recorded(observed: Mapping[str, object], execution_id: str) -> None:
    decisions = cast(tuple[tuple[object, ...], ...], observed["decisions"])
    assert len(decisions) == 1
    assert decisions[0][0] == "APPROVE"
    assert decisions[0][2] == execution_id
    audit = cast(tuple[tuple[object, ...], ...], observed["audit"])
    assert audit
    assert all(row[1] == execution_id for row in audit)


def _assert_waiting(observed: Mapping[str, object]) -> None:
    assert observed["order"] == ("PENDING_APPROVAL", None, 1)
    assert observed["budget"] == (0, 1)
    ledger = cast(tuple[tuple[object, ...], ...], observed["ledger"])
    assert ledger[0][6] == "AWAITING_APPROVAL"
    assert observed["outbox"] == ()
    _assert_approval_recorded(observed, cast(str, ledger[0][4]))


def _assert_committed(observed: Mapping[str, object]) -> None:
    assert observed["order"] == ("APPROVED", _AMOUNT, 2)
    assert observed["budget"] == (_AMOUNT, 2)
    ledger = cast(tuple[tuple[object, ...], ...], observed["ledger"])
    assert len(ledger) == 1
    assert ledger[0][0] == "tenant-a"
    assert ledger[0][1] == "procurement-requester"
    assert ledger[0][3] == _REQUEST_KEY
    assert ledger[0][6] == "COMMITTED"
    execution_id = cast(str, ledger[0][4])
    outbox = cast(tuple[tuple[object, ...], ...], observed["outbox"])
    assert len(outbox) == 1
    assert outbox[0][0] == f"{execution_id}:procurement.purchase_order_approved"
    assert outbox[0][3] == "PENDING"
    document = cast(dict[str, object], json.loads(str(outbox[0][2])))
    assert document["effect"] == {
        "identity": "procurement.purchase_order_approved",
        "version": "1.0.0",
    }
    assert document["execution_id"] == execution_id
    assert document["action"] == {
        "identity": "procurement.approve_purchase_order",
        "version": "1.1.0",
    }
    assert document["approver"] == "finance-approver"
    payload = cast(dict[str, object], document["payload"])
    assert payload["approved_amount"] == _AMOUNT
    assert "PO-1" in json.dumps(payload["order"])
    _assert_approval_recorded(observed, execution_id)


def _prepare(
    lab: _Lab, root: Path, *, unsealed: bool = False, interrupted_after: int | None = None
) -> tuple[Path, Path, dict[str, object]]:
    database = root / "business.sqlite3"
    store = root / "closure-store"
    result = _run(
        lab,
        "wait_unsealed" if unsealed else "wait_interrupted" if interrupted_after else "wait",
        database=database,
        store=store,
        interrupt_after=interrupted_after,
    )
    return database, store, result


def test_pending_invoke_exposes_a_complete_retained_closure(closure_lab: _Lab) -> None:
    root = _scratch_root() / f"pending-closure-case-{uuid4().hex}"
    try:
        database, store_root, result = _prepare(closure_lab, root)
        assert result["status"] == "waiting", result
        observed = _observe(database)
        _assert_waiting(observed)
        execution_id, closure = _waiting_closure(observed)
        assert result["execution_id"] == execution_id
        record = PendingClosureStore(store_root).load(closure)
        assert record.execution_id == execution_id
        assert record.revision == closure_lab.trust.revision
        runtime = cast(dict[str, object], record.trust_document()["runtime"])
        assert runtime["root_wheel_digest"] == closure_lab.trust.runtime.root_wheel_digest
        assert record.source_manifest_document() == closure_lab.trust.graph.to_document()
        root_name = closure_lab.trust.record.wheel.name.lower().replace("_", "-")
        expected_dependencies = {
            name.lower().replace("_", "-")
            for name, _ in closure_lab.trust.runtime.inventory
            if name.lower().replace("_", "-") != root_name
        }
        assert {item.name.lower().replace("_", "-") for item in record.wheels} == (
            expected_dependencies
        )
        for item in record.wheels:
            blob = PendingClosureStore(store_root).blob_path(item.digest)
            assert blob.is_file()
            assert "sha256:" + hashlib.sha256(blob.read_bytes()).hexdigest() == item.digest
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_resume_reverifies_closure_and_binding_before_commit(closure_lab: _Lab) -> None:
    root = _scratch_root() / f"pending-closure-case-{uuid4().hex}"
    try:
        database, store_root, _result = _prepare(closure_lab, root)
        execution_id, _ = _waiting_closure(_observe(database))
        resumed = _run(
            closure_lab,
            "resume",
            database=database,
            store=store_root,
            execution_id=execution_id,
        )
        assert resumed["status"] == "COMMITTED"
        _assert_committed(_observe(database))
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_interrupted_persist_leaves_no_serviceable_pending(closure_lab: _Lab) -> None:
    root = _scratch_root() / f"pending-closure-case-{uuid4().hex}"
    try:
        database, _, result = _prepare(closure_lab, root, interrupted_after=1)
        assert result["status"] == "refused"
        observed = _observe(database)
        assert observed["order"] == ("PENDING_APPROVAL", None, 1)
        assert observed["budget"] == (0, 1)
        assert observed["ledger"] == ()
        assert observed["decisions"] == ()
        assert observed["audit"] == ()
        assert observed["outbox"] == ()
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_missing_retained_dependency_refuses_before_handlers(closure_lab: _Lab) -> None:
    root = _scratch_root() / f"pending-closure-case-{uuid4().hex}"
    try:
        database, store_root, _ = _prepare(closure_lab, root)
        execution_id, closure = _waiting_closure(_observe(database))
        record = PendingClosureStore(store_root).load(closure)
        store = PendingClosureStore(store_root)
        store.blob_path(record.wheels[0].digest).unlink()
        before = _observe(database)
        refused = _run(
            closure_lab,
            "resume",
            database=database,
            store=store_root,
            execution_id=execution_id,
        )
        assert refused["status"] == "refused"
        _assert_refused_without_effects(_observe(database), before, execution_id)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_tampered_retained_dependency_refuses_before_handlers(closure_lab: _Lab) -> None:
    root = _scratch_root() / f"pending-closure-case-{uuid4().hex}"
    try:
        database, store_root, _ = _prepare(closure_lab, root)
        execution_id, closure = _waiting_closure(_observe(database))
        record = PendingClosureStore(store_root).load(closure)
        store = PendingClosureStore(store_root)
        blob = store.blob_path(record.wheels[0].digest)
        blob.write_bytes(b"tampered dependency bytes")
        before = _observe(database)
        refused = _run(
            closure_lab,
            "resume",
            database=database,
            store=store_root,
            execution_id=execution_id,
        )
        assert refused["status"] == "refused"
        _assert_refused_without_effects(_observe(database), before, execution_id)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_tampered_closure_receipt_refuses_before_handlers(closure_lab: _Lab) -> None:
    root = _scratch_root() / f"pending-closure-case-{uuid4().hex}"
    try:
        database, store_root, _ = _prepare(closure_lab, root)
        execution_id, _ = _waiting_closure(_observe(database))
        with sqlite3.connect(database) as connection:
            payload = cast(
                str,
                connection.execute(
                    "SELECT payload FROM request_ledger WHERE request_key = ?",
                    (_REQUEST_KEY,),
                ).fetchone()[0],
            )
            document = cast(dict[str, object], json.loads(payload))
            document["record_digest"] = "sha256:" + "0" * 64
            connection.execute(
                "UPDATE request_ledger SET payload = ? WHERE request_key = ?",
                (json.dumps(document, sort_keys=True), _REQUEST_KEY),
            )
            connection.commit()
        before = _observe(database)
        refused = _run(
            closure_lab,
            "resume",
            database=database,
            store=store_root,
            execution_id=execution_id,
        )
        assert refused["status"] == "refused"
        _assert_refused_without_effects(_observe(database), before, execution_id)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_unsealed_pending_refuses_resume(closure_lab: _Lab) -> None:
    root = _scratch_root() / f"pending-closure-case-{uuid4().hex}"
    try:
        database, store_root, result = _prepare(closure_lab, root, unsealed=True)
        assert result["status"] == "waiting"
        observed = _observe(database)
        _assert_waiting(observed)
        ledger = cast(tuple[tuple[object, ...], ...], observed["ledger"])
        waiting = decode_awaiting(cast(str, ledger[0][7]))
        assert waiting is not None and waiting.closure is None
        execution_id = cast(str, result["execution_id"])
        refused = _run(
            closure_lab,
            "resume",
            database=database,
            store=store_root,
            execution_id=execution_id,
        )
        assert refused["status"] == "refused"
        _assert_refused_without_effects(_observe(database), observed, execution_id)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_revocation_before_commit_rolls_back_even_with_valid_closure(
    closure_lab: _Lab,
) -> None:
    root = _scratch_root() / f"pending-closure-case-{uuid4().hex}"
    try:
        database, store_root, _ = _prepare(closure_lab, root)
        execution_id, _ = _waiting_closure(_observe(database))
        before = _observe(database)
        result = _run(
            closure_lab,
            "resume_revoked",
            database=database,
            store=store_root,
            execution_id=execution_id,
        )
        assert result["status"] == "DENIED"
        _assert_refused_without_effects(_observe(database), before, execution_id)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_restart_rebuilds_environment_from_retained_bytes_and_resumes(
    closure_lab: _Lab,
) -> None:
    root = _scratch_root() / f"pending-closure-case-{uuid4().hex}"
    try:
        database, store_root, result = _prepare(closure_lab, root)
        assert result["status"] == "waiting", result
        observed = _observe(database)
        _assert_waiting(observed)
        execution_id, closure = _waiting_closure(observed)
        store = PendingClosureStore(store_root)
        record = store.load(closure)
        shutil.rmtree(closure_lab.installed.environment)
        shutil.rmtree(closure_lab.admitted)
        with pytest.MonkeyPatch.context() as monkeypatch:
            monkeypatch.setenv("UV_PYTHON", sys.executable)
            restored = store.restore(
                record,
                environment=closure_lab.app.parent / "restored-environment",
                working_directory=closure_lab.app,
            )
        resumed = _run(
            closure_lab,
            "resume",
            database=database,
            store=store_root,
            execution_id=execution_id,
            python=restored.python,
        )
        assert resumed["status"] == "COMMITTED"
        _assert_committed(_observe(database))
    finally:
        shutil.rmtree(root, ignore_errors=True)
