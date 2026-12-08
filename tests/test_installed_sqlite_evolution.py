"""Run the installed B1/B2 SQLite lifecycle on one forward-migrated lineage.

Inputs come from explicit ``CODOLOGY_EVOLUTION_*`` variables; the runner writes
only its bounded JSON report to ``CODOLOGY_EVOLUTION_REPORT``.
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
import tarfile
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import cast
from uuid import uuid4

import pytest

import test_additive_sqlite_migration as migration
import evolution_replay_pin_support as replay_pin_support
from codology.artifacts.build import ArtifactProvenance, verify_artifact
from codology.artifacts.candidate import CandidatePins, WheelPin, admit_candidate
from codology.artifacts.candidate_install import InstalledCandidate, install_candidate
from codology.artifacts.channel import ArtifactRef
from codology.host.pending_closure import PendingClosureStore

_REPO = Path(__file__).resolve().parents[1]
_WORKER = Path(__file__).with_name("run_pending_closure_worker.py")
_PROVISIONER = Path(__file__).with_name("provision_pending_closure_inputs.py")
_VERSIONS = {"1.0.0": "B1", "2.0.0": "B2"}
_CANARY = "supplier-note-canary"


@dataclass(frozen=True, slots=True)
class _Candidate:
    version: str
    root: Path
    app: Path
    admitted: Path
    installed: InstalledCandidate
    record: dict[str, object]


def _scratch_root() -> Path:
    value = os.environ.get("CODOLOGY_EVOLUTION_SCRATCH")
    if not value:
        pytest.fail("an explicit authorized outside-checkout scratch root is required")
    root = Path(value).resolve()
    if root.is_relative_to(_REPO):
        pytest.fail("candidate scratch root must be outside the checkout")
    root.mkdir(parents=True, exist_ok=True)
    return root


def _t01_inputs() -> Path:
    inputs_text = os.environ.get("CODOLOGY_EVOLUTION_INPUTS")
    trust_text = os.environ.get("CODOLOGY_EVOLUTION_TRUST")
    expected_digest = os.environ.get("CODOLOGY_EVOLUTION_TRUST_SHA256")
    if not inputs_text or not trust_text or not expected_digest:
        pytest.fail("T01 candidate inputs, trust manifest and recorded digest must be explicit")
    inputs = Path(inputs_text).resolve()
    trust_path = Path(trust_text).resolve()
    try:
        trust_path.relative_to(inputs)
    except ValueError:
        pytest.fail("the candidate trust manifest must be inside the explicit input root")
    if trust_path.is_relative_to(inputs / "wheelhouse"):
        pytest.fail("the candidate trust manifest must be outside the wheelhouse")
    actual_digest = "sha256:" + hashlib.sha256(trust_path.read_bytes()).hexdigest()
    if actual_digest != expected_digest:
        pytest.fail("the separately recorded candidate-trust digest does not match")
    return inputs


def _scratch_run(root: Path) -> Path:
    run_root = root / f"sqlite-evolution-{uuid4().hex}"
    run_root.mkdir()
    return run_root


def _pins(record: Mapping[str, object]) -> CandidatePins:
    return CandidatePins(
        ref=ArtifactRef(**cast(dict[str, str], record["ref"])),
        revision=str(record["revision"]),
        provenance=ArtifactProvenance.from_dict(cast(dict[str, object], record["provenance"])),
        wheels=tuple(
            WheelPin(**cast(dict[str, str], item)) for item in cast(list[object], record["wheels"])
        ),
    )


def _extract_domain(archive: Path, destination: Path, record: Mapping[str, object]) -> None:
    provenance = ArtifactProvenance.from_dict(cast(dict[str, object], record["domain_provenance"]))
    verify_artifact(archive, provenance, trusted_digest=str(record["domain_digest"]))
    with tarfile.open(archive, "r:gz") as bundle:
        for member in bundle.getmembers():
            relative = PurePosixPath(member.name)
            if relative.is_absolute() or ".." in relative.parts:
                raise AssertionError("verified candidate contains an unsafe path")
            target = destination.joinpath(*relative.parts)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            if not member.isfile():
                raise AssertionError("candidate artifact contains a non-file member")
            target.parent.mkdir(parents=True, exist_ok=True)
            source = bundle.extractfile(member)
            assert source is not None
            target.write_bytes(source.read())


def _install_pair(
    run_root: Path,
    t01_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Path, dict[str, object], dict[str, _Candidate]]:
    inputs = run_root / "verified-candidate-inputs"
    command = [
        sys.executable,
        str(_PROVISIONER),
        "--source",
        str(_REPO),
        "--inputs",
        str(t01_root),
        "--output",
        str(inputs),
    ]
    provisioned = subprocess.run(
        command,
        capture_output=True,
        text=True,
        cwd=_REPO,
        env=os.environ.copy(),
        check=False,
        timeout=300,
    )
    if provisioned.returncode != 0:
        raise AssertionError("candidate trust provisioning failed: " + provisioned.stderr.strip())
    trust_path = inputs / "pending-closure-inputs.json"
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
        raise AssertionError(
            "candidate profile differs from the independently provisioned toolchain"
        )
    sidecar_digest = (
        (inputs / "pending-closure-inputs.sha256").read_text(encoding="utf-8").split()[0]
    )
    actual_digest = "sha256:" + hashlib.sha256(trust_path.read_bytes()).hexdigest()
    if sidecar_digest != actual_digest:
        raise AssertionError("candidate-pair trust sidecar does not match its manifest")

    root_record = cast(dict[str, object], document["root"])
    root_pins = _pins(root_record)
    records = {
        str(item["candidate_version"]): cast(dict[str, object], item)
        for item in cast(list[dict[str, object]], document["records"])
    }
    consumer_digest = str(document["consumer_sha256"])
    candidates: dict[str, _Candidate] = {}
    for version in ("1.0.0", "2.0.0"):
        record = records[version]
        candidate_root = run_root / version
        app = candidate_root / "app"
        app.mkdir(parents=True)
        _extract_domain(inputs / str(record["domain_filename"]), app / "examples", record)
        consumer_path = app / "examples" / "atomic_approval" / "consumer.py"
        if hashlib.sha256(consumer_path.read_bytes()).hexdigest() != consumer_digest:
            raise AssertionError("installed bundle changed the fixed B1 consumer bytes")
        replay_pin_support.stage_replay_pin_module(app, _REPO, _WORKER)
        admitted = admit_candidate(
            root_pins,
            wheelhouse=inputs / "wheelhouse",
            destination=candidate_root / "admitted",
            lock_path=_REPO / "uv.lock",
            roots=["argon2-cffi"],
            extras=["host"],
        )
        with monkeypatch.context() as candidate_patch:
            candidate_patch.setenv("UV_PYTHON", sys.executable)
            installed = install_candidate(
                admitted,
                environment=candidate_root / "environment",
                working_directory=app,
            )
        if not installed.python.is_relative_to(installed.environment):
            raise AssertionError("candidate Python does not belong to its dedicated environment")
        if not installed.module_origin.is_relative_to(installed.environment):
            raise AssertionError("installed Codology origin is outside its environment")
        if not app.is_relative_to(run_root) or app.is_relative_to(_REPO):
            raise AssertionError("candidate application was not staged outside the checkout")
        candidates[version] = _Candidate(
            version,
            candidate_root,
            app,
            admitted.directory,
            installed,
            record,
        )
    document["trust_manifest_sha256"] = actual_digest
    return inputs, document, candidates


def _process_environment() -> dict[str, str]:
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "VIRTUAL_ENV")
    }
    environment["PYTHONNOUSERSITE"] = "1"
    environment["UV_NO_INDEX"] = "1"
    return environment


def _run_process(
    candidate: _Candidate,
    *,
    case: str,
    database: Path,
    store: Path,
    inputs: Path,
    trust: Path,
    handler_trace: Path,
    default_version: str,
    order_id: str = "PO-1",
    budget_id: str = "B-1",
    request_key: str = "evolution-request-1",
    create_database: bool = False,
    execution_id: str | None = None,
) -> tuple[dict[str, object], dict[str, object]]:
    payload: dict[str, object] = {
        "version": candidate.version,
        "case": case,
        "database": str(database),
        "store": str(store),
        "inputs": str(inputs),
        "admitted": str(candidate.admitted),
        "trust": str(trust),
        "handler_trace": str(handler_trace),
        "record_runtime": True,
        "default_version": default_version,
        "order_id": order_id,
        "budget_id": budget_id,
        "request_key": request_key,
        "create_database": create_database,
        "persist_replay_pin": True,
    }
    if execution_id is not None:
        payload["execution_id"] = execution_id
    process_environment = _process_environment()
    process_environment["CODOLOGY_EVOLUTION_HANDLER_TRACE"] = str(handler_trace)
    process = subprocess.Popen(
        [str(candidate.installed.python), str(candidate.app / _WORKER.name)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=candidate.app,
        env=process_environment,
    )
    try:
        stdout, stderr = process.communicate(json.dumps(payload), timeout=180)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        raise
    if process.poll() is None:
        raise AssertionError("candidate process remained alive after its phase")
    handler_calls = (
        handler_trace.read_text(encoding="utf-8").splitlines() if handler_trace.exists() else []
    )
    process_state = {
        "pid": process.pid,
        "returncode": process.returncode,
        "handler_calls": len(handler_calls),
        "candidate_version": candidate.version,
        "default_version": default_version,
    }
    if process.returncode != 0:
        raise AssertionError(f"candidate process failed: {(stderr or stdout)[-3000:]}")
    try:
        result = cast(dict[str, object], json.loads(stdout))
    except json.JSONDecodeError as error:
        raise AssertionError(f"candidate process returned no JSON: {stdout[-2000:]}") from error
    if result.get("status") == "error":
        raise AssertionError(f"candidate worker failed: {result}")
    if result.get("python_prefix") != str(candidate.installed.environment):
        raise AssertionError("candidate process is not running in the verified environment")
    codology_origin = Path(str(result.get("codology_origin", ""))).resolve()
    if not codology_origin.is_relative_to(candidate.installed.environment):
        raise AssertionError(
            "candidate process imported Codology outside its installed environment"
        )
    return result, process_state


def _observe(database: Path) -> dict[str, object]:
    uri = database.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        connection.execute("PRAGMA query_only = ON")
        assert connection.execute("PRAGMA query_only").fetchone() == (1,)
        tables = {
            str(row[0])
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(purchase_orders)")}
        source = "source_reference" if "source_reference" in columns else "NULL"
        orders = connection.execute(
            f"SELECT id, tenant, status, approved_amount, version, {source} "
            "FROM purchase_orders ORDER BY id"
        ).fetchall()
        budgets = connection.execute(
            "SELECT id, tenant, ceiling, reserved, version FROM budgets ORDER BY id"
        ).fetchall()
        ledger = connection.execute(
            "SELECT tenant, principal, action, request_key, execution_id, action_version, status, payload "
            "FROM request_ledger ORDER BY request_key"
        ).fetchall()
        marker = (
            connection.execute(
                "SELECT name, schema_version, ddl_digest FROM codology_schema_version ORDER BY name"
            ).fetchall()
            if "codology_schema_version" in tables
            else []
        )
        snapshots: dict[str, object] = {
            "schema": connection.execute(
                "SELECT type, name, tbl_name, sql FROM sqlite_master "
                "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
            ).fetchall(),
            "schema_marker": marker,
            "orders": orders,
            "budgets": budgets,
            "ledger": ledger,
            "foreign_keys": connection.execute("PRAGMA foreign_key_check").fetchall(),
        }
        for table in (
            "approval_decisions",
            "approval_audit",
            "approval_resume_outcomes",
            "audit_log",
            "outbox",
            "approval_outbox",
        ):
            snapshots[table] = (
                connection.execute(f'SELECT * FROM "{table}" ORDER BY 1').fetchall()
                if table in tables
                else []
            )
        return snapshots


def _pending_row(snapshot: Mapping[str, object], request_key: str) -> tuple[object, ...]:
    ledger = cast(list[tuple[object, ...]], snapshot["ledger"])
    row = next(row for row in ledger if row[3] == request_key)
    assert row[6] == "AWAITING_APPROVAL"
    return row


def _assert_outbox_intent(
    before: Mapping[str, object],
    after: Mapping[str, object],
    execution_id: str,
    order_id: str,
) -> None:
    """One resume commit writes exactly one typed approval intent; replay adds none."""
    before_rows = cast(list[tuple[object, ...]], before["approval_outbox"])
    after_rows = cast(list[tuple[object, ...]], after["approval_outbox"])
    assert len(after_rows) == len(before_rows) + 1
    row = next(item for item in after_rows if str(item[0]).startswith(execution_id + ":"))
    assert row[0] == f"{execution_id}:procurement.purchase_order_approved"
    assert row[3] == "PENDING"
    document = cast(dict[str, object], json.loads(str(row[2])))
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
    assert payload["approved_amount"] == 40_000
    assert order_id in json.dumps(payload["order"])


def _ledger_status(snapshot: Mapping[str, object], request_key: str) -> str:
    ledger = cast(list[tuple[object, ...]], snapshot["ledger"])
    return str(next(row for row in ledger if row[3] == request_key)[6])


def _order_state(snapshot: Mapping[str, object], order_id: str) -> tuple[object, ...]:
    orders = cast(list[tuple[object, ...]], snapshot["orders"])
    return next(row for row in orders if row[0] == order_id)


def _closure_evidence(
    snapshot: Mapping[str, object], store: Path, request_key: str
) -> dict[str, object]:
    row = _pending_row(snapshot, request_key)
    from codology.actions.waiting import decode_awaiting

    waiting = decode_awaiting(cast(str, row[7]))
    assert waiting is not None and waiting.closure is not None
    record = PendingClosureStore(store).load(waiting.closure)
    return {
        "request_key": request_key,
        "execution_id": record.execution_id,
        "revision": record.revision,
        "pin": record.pin_document(),
        "root_digest": record.root_document()["digest"],
        "ontology_digest": record.ontology_document()["digest"],
        "wheel_inventory": [item.document() for item in record.wheels],
        "wheel_digests": [item.digest for item in record.wheels],
        "source_manifest_digest": "sha256:"
        + hashlib.sha256(record.source_manifest.encode()).hexdigest(),
    }


def _set_canary(database: Path) -> None:
    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE purchase_orders SET source_reference = ? WHERE tenant = 'tenant-a' AND id = 'PO-2'",
            (_CANARY,),
        )


def _add_second_budget(database: Path) -> None:
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO budgets (id, tenant, scope, ceiling, reserved, version) "
            "SELECT 'B-2', tenant, scope, ceiling, reserved, version "
            "FROM budgets WHERE tenant = 'tenant-a' AND id = 'B-1'"
        )


def _add_third_order(database: Path) -> None:
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO purchase_orders "
            "(id, tenant, scope, status, approved_amount, created_at, version, source_reference) "
            "SELECT 'PO-3', tenant, scope, status, approved_amount, created_at, version, NULL "
            "FROM purchase_orders WHERE tenant = 'tenant-a' AND id = 'PO-2'"
        )


def _migrate(database: Path, run_root: Path) -> dict[str, object]:
    original_cwd = Path.cwd()
    os.chdir(run_root)
    try:
        plan = migration._plan()
        host = migration._host(run_root, database)
        before = _observe(database)
        ready = migration.preflight_migration(plan, host)
        assert ready.ok, ready.diagnostics
        report = migration.apply_migration(plan, host, ready)
        assert report.rollback_point.is_file()
        assert _observe(report.rollback_point) == before
        pin_migration = replay_pin_support.migrate_replay_pin(database, run_root)
        b1_ready = migration.require_binding_version(host, migration._before(), plan.to_version)
        b2_host = replace(host, validation=migration._b2_validation())
        b2_ready = migration.require_binding_version(
            b2_host, migration._b2_bindings(), plan.to_version
        )
        assert b1_ready.ok, b1_ready.diagnostics
        assert b2_ready.ok, b2_ready.diagnostics
        after = _observe(database)
        assert after["foreign_keys"] == []
        assert len(cast(list[object], after["schema_marker"])) == 1
        for key in (
            "orders",
            "budgets",
            "ledger",
            "approval_decisions",
            "approval_audit",
            "approval_resume_outcomes",
            "audit_log",
            "outbox",
            "approval_outbox",
        ):
            assert after[key] == before[key]
        with closing(
            sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
        ) as connection:
            connection.execute("PRAGMA query_only = ON")
            field = next(
                row
                for row in connection.execute("PRAGMA table_info(purchase_orders)")
                if row[1] == "source_reference"
            )
            assert field[3] == 0
        return {
            "from_version": report.from_version,
            "to_version": report.to_version,
            "backup_matches_pre_migration": True,
            **pin_migration,
            "b1_binding_ready": b1_ready.ok,
            "b2_binding_ready": b2_ready.ok,
            "before": before,
            "after": after,
        }
    finally:
        os.chdir(original_cwd)


def _copy_refusal_case(
    source_root: Path,
    database: Path,
    store: Path,
) -> tuple[Path, Path]:
    refusal_root = source_root / "refusal-copy"
    refusal_root.mkdir()
    refusal_database = refusal_root / "business.sqlite3"
    shutil.copy2(database, refusal_database)
    authority = database.parent / "authority.sqlite3"
    if authority.is_file():
        shutil.copy2(authority, refusal_root / authority.name)
    refusal_store = refusal_root / "closure-store"
    shutil.copytree(store, refusal_store)
    return refusal_database, refusal_store


def _write_report(path: Path, report: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def test_installed_sqlite_evolution_runs_pinned_lifecycle_and_isolated_refusal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    report_text = os.environ.get("CODOLOGY_EVOLUTION_REPORT")
    if not report_text:
        pytest.fail("an explicit machine-readable report path is required")
    report_path = Path(report_text).resolve()
    report_root = (_REPO / "artifacts").resolve()
    if not report_path.is_relative_to(report_root):
        pytest.fail("the machine-readable report must be under the assigned worker artifacts root")
    scratch = _scratch_root()
    run_root = _scratch_run(scratch)
    report: dict[str, object] = {
        "format": "codology.installed-sqlite-evolution/1",
        "claim_scope": [
            "offline lab provenance and installed inventory for one B1/B2 candidate pair",
            "candidate-specific approval bindings, retained pending closures and exact resumes",
            "one forward additive SQLite migration on one business lineage",
            "new-request default selection and committed request replay",
        ],
        "excluded_claims": [
            "production registry, signature or IAM",
            "reverse migration, database restore or disaster recovery",
            "SQLite FIELD remap or PostgreSQL",
            "M2/M3 completion, support, pilot or release",
        ],
        "phases": [],
    }
    try:
        t01_root = _t01_inputs()
        inputs, trust, candidates = _install_pair(run_root, t01_root, monkeypatch)
        trust_path = inputs / "pending-closure-inputs.json"
        store = run_root / "retained-closures"
        database = run_root / "business.sqlite3"
        report["toolchain"] = trust["profile"]
        report["candidate_pair"] = {
            version: {
                "label": _VERSIONS[version],
                "domain_digest": item.record["domain_digest"],
                "trusted_revision": item.record["trust"]["revision"],
                "compatibility": item.record["trust"]["record"]["compatibility"],
                "operation": item.record["trust"]["operation"],
                "graph": item.record["trust"]["graph"],
                "binding": item.record["trust"]["binding"],
                "provider": item.record["trust"]["provider"],
                "root_wheel_digest": trust["root"]["provenance"]["digest"],
                "inventory": [list(part) for part in item.installed.inventory],
                "python_prefix": str(item.installed.environment),
                "consumer_sha256": trust["consumer_sha256"],
                "module_origin": str(item.installed.module_origin),
                "process_cwd": str(item.app),
            }
            for version, item in candidates.items()
        }

        def run_phase(name: str, candidate: _Candidate, **payload: object) -> dict[str, object]:
            trace = run_root / "handler-traces" / f"phase-{len(report['phases'])}.log"
            default_version = str(payload.pop("default_version"))
            result, process = _run_process(
                candidate,
                case=str(payload.pop("case")),
                database=Path(str(payload.pop("database", database))),
                store=Path(str(payload.pop("store", store))),
                inputs=inputs,
                trust=trust_path,
                handler_trace=trace,
                default_version=default_version,
                order_id=str(payload.pop("order_id", "PO-1")),
                budget_id=str(payload.pop("budget_id", "B-1")),
                request_key=str(payload.pop("request_key", "evolution-request-1")),
                create_database=bool(payload.pop("create_database", False)),
                execution_id=(
                    str(payload.pop("execution_id")) if payload.get("execution_id") else None
                ),
            )
            if payload:
                raise AssertionError(f"unused worker phase inputs: {sorted(payload)}")
            phase = {"name": name, "result": result, "process": process}
            cast(list[object], report["phases"]).append(phase)
            assert process["returncode"] == 0
            return result

        def handler_calls(phase_name: str) -> int:
            phase = next(
                cast(dict[str, object], item)
                for item in cast(list[object], report["phases"])
                if isinstance(item, dict) and item.get("name") == phase_name
            )
            return int(cast(dict[str, object], phase["process"])["handler_calls"])

        b1 = candidates["1.0.0"]
        b2_candidate = candidates["2.0.0"]
        first = run_phase(
            "new B1 request waits",
            b1,
            case="wait",
            default_version="1.0.0",
            order_id="PO-1",
            request_key="evolution-b1-pending",
            create_database=True,
        )
        assert first["status"] == "waiting"
        assert first["pin_revision"] == b1.record["trust"]["revision"]
        assert handler_calls("new B1 request waits") == 1
        b1_execution = str(first["execution_id"])
        migration._add_audit_outbox(database)
        snapshot_wait_b1 = _observe(database)
        cast(list[object], report["phases"]).append(
            {"name": "snapshot after B1 pending", "observed": snapshot_wait_b1}
        )
        b1_closure = _closure_evidence(snapshot_wait_b1, store, "evolution-b1-pending")
        assert b1_closure["revision"] == b1.record["trust"]["revision"]
        report["closures"] = {"B1": b1_closure}

        migration_result = _migrate(database, run_root)
        cast(list[object], report["phases"]).append(
            {"name": "forward migration and independent backup", "result": migration_result}
        )
        _set_canary(database)
        _add_second_budget(database)
        canary = run_phase(
            "B2 candidate reads migrated nullable field",
            b2_candidate,
            case="canary",
            default_version="2.0.0",
        )
        assert canary["status"] == "ok"
        assert canary["canary"] == _CANARY
        compatibility = run_phase(
            "fixed B1 consumer through B2 compatibility binding",
            b2_candidate,
            case="compatibility",
            default_version="2.0.0",
        )
        assert compatibility["keys"] == ["PO-1", "PO-2"]
        assert compatibility["statuses"] == ["PENDING_APPROVAL"] * 2
        cast(list[object], report["phases"]).append(
            {
                "name": "B2 canary and fixed B1 consumer snapshots",
                "observed": _observe(database),
                "canary": canary,
                "compatibility": compatibility,
            }
        )

        refusal_database, refusal_store = _copy_refusal_case(run_root, database, store)
        refusal_before = _observe(refusal_database)
        primary_before_refusal = _observe(database)
        refusal = run_phase(
            "B1 pending refused by B2-only binding on copy",
            b2_candidate,
            case="resume",
            default_version="2.0.0",
            database=refusal_database,
            store=refusal_store,
            execution_id=b1_execution,
        )
        refusal_after = _observe(refusal_database)
        primary_after_refusal = _observe(database)
        assert refusal["status"] == "refused"
        assert refusal_after == refusal_before
        assert primary_after_refusal == primary_before_refusal
        assert handler_calls("B1 pending refused by B2-only binding on copy") == 0
        cast(list[object], report["phases"]).append(
            {
                "name": "isolated refusal snapshot",
                "copy_before": refusal_before,
                "copy_after": refusal_after,
                "primary_before": primary_before_refusal,
                "primary_after": primary_after_refusal,
            }
        )

        before_b2_request = _observe(database)
        second = run_phase(
            "new B2 request waits after default change",
            b2_candidate,
            case="wait",
            default_version="2.0.0",
            order_id="PO-2",
            budget_id="B-2",
            request_key="evolution-b2-pending",
        )
        assert second["status"] == "waiting"
        assert second["pin_revision"] == b2_candidate.record["trust"]["revision"]
        assert handler_calls("new B2 request waits after default change") == 1
        b2_execution = str(second["execution_id"])
        snapshot_wait_b2 = _observe(database)
        cast(list[object], report["phases"]).append(
            {
                "name": "snapshot after B2 pending",
                "before": before_b2_request,
                "observed": snapshot_wait_b2,
            }
        )
        b2_closure = _closure_evidence(snapshot_wait_b2, store, "evolution-b2-pending")
        assert b2_closure["revision"] == b2_candidate.record["trust"]["revision"]
        cast(dict[str, object], report["closures"])["B2"] = b2_closure
        assert _pending_row(snapshot_wait_b2, "evolution-b1-pending") == _pending_row(
            snapshot_wait_b1, "evolution-b1-pending"
        )

        resumed_b1 = run_phase(
            "exact B1 resumes while B2 is default",
            b1,
            case="resume",
            default_version="2.0.0",
            execution_id=b1_execution,
        )
        assert resumed_b1["status"] == "COMMITTED"
        assert handler_calls("exact B1 resumes while B2 is default") == 1
        snapshot_resume_b1 = _observe(database)
        assert _order_state(snapshot_resume_b1, "PO-1")[2:5] == ("APPROVED", 40_000, 2)
        assert _order_state(snapshot_resume_b1, "PO-2")[2:5] == (
            "PENDING_APPROVAL",
            None,
            1,
        )
        budget_b1 = next(
            row
            for row in cast(list[tuple[object, ...]], snapshot_resume_b1["budgets"])
            if row[0] == "B-1"
        )
        assert tuple(budget_b1[3:]) == (40_000, 2)
        budget_b2 = next(
            row
            for row in cast(list[tuple[object, ...]], snapshot_resume_b1["budgets"])
            if row[0] == "B-2"
        )
        assert tuple(budget_b2[3:]) == (0, 1)
        assert _ledger_status(snapshot_resume_b1, "evolution-b1-pending") == "COMMITTED"
        assert _ledger_status(snapshot_resume_b1, "evolution-b2-pending") == "AWAITING_APPROVAL"
        assert snapshot_resume_b1["audit_log"] == snapshot_wait_b2["audit_log"]
        _assert_outbox_intent(snapshot_wait_b1, snapshot_resume_b1, b1_execution, "PO-1")
        cast(list[object], report["phases"]).append(
            {"name": "snapshot after exact B1 resume", "observed": snapshot_resume_b1}
        )

        _add_third_order(database)
        before_new_b1 = _observe(database)
        new_b1 = run_phase(
            "new B1 request after default returns",
            b1,
            case="wait",
            default_version="1.0.0",
            order_id="PO-3",
            request_key="evolution-b1-new-default",
        )
        assert new_b1["status"] == "waiting"
        assert new_b1["pin_revision"] == b1.record["trust"]["revision"]
        assert handler_calls("new B1 request after default returns") == 1
        snapshot_new_b1 = _observe(database)
        assert snapshot_new_b1["orders"] == before_new_b1["orders"]
        assert snapshot_new_b1["budgets"] == before_new_b1["budgets"]
        assert _ledger_status(snapshot_new_b1, "evolution-b1-new-default") == "AWAITING_APPROVAL"
        assert _ledger_status(snapshot_new_b1, "evolution-b2-pending") == "AWAITING_APPROVAL"
        new_b1_closure = _closure_evidence(snapshot_new_b1, store, "evolution-b1-new-default")
        assert new_b1_closure["revision"] == b1.record["trust"]["revision"]
        cast(list[object], report["phases"]).append(
            {
                "name": "snapshot after new B1 default request",
                "before": before_new_b1,
                "observed": snapshot_new_b1,
            }
        )

        resumed_b2 = run_phase(
            "exact B2 resumes while B1 is default",
            b2_candidate,
            case="resume",
            default_version="1.0.0",
            execution_id=b2_execution,
        )
        assert resumed_b2["status"] == "COMMITTED"
        assert handler_calls("exact B2 resumes while B1 is default") == 1
        snapshot_resume_b2 = _observe(database)
        assert _order_state(snapshot_resume_b2, "PO-2")[2:5] == ("APPROVED", 40_000, 2)
        assert _order_state(snapshot_resume_b2, "PO-1")[2:5] == ("APPROVED", 40_000, 2)
        budget_b1 = next(
            row
            for row in cast(list[tuple[object, ...]], snapshot_resume_b2["budgets"])
            if row[0] == "B-1"
        )
        budget_b2 = next(
            row
            for row in cast(list[tuple[object, ...]], snapshot_resume_b2["budgets"])
            if row[0] == "B-2"
        )
        assert tuple(budget_b1[3:]) == (40_000, 2)
        assert tuple(budget_b2[3:]) == (40_000, 2)
        assert _ledger_status(snapshot_resume_b2, "evolution-b1-pending") == "COMMITTED"
        assert _ledger_status(snapshot_resume_b2, "evolution-b2-pending") == "COMMITTED"
        assert _ledger_status(snapshot_resume_b2, "evolution-b1-new-default") == "AWAITING_APPROVAL"
        assert snapshot_resume_b2["audit_log"] == snapshot_wait_b2["audit_log"]
        _assert_outbox_intent(snapshot_new_b1, snapshot_resume_b2, b2_execution, "PO-2")
        before_replay = _observe(database)
        replay_pin_support.verify_replay_pin_refusals(database, run_phase, b1, handler_calls)
        replay = replay_pin_support.replay_candidate(
            run_phase, b1, "committed B1 request replay after default change"
        )
        after_replay = _observe(database)
        assert replay["status"] == "replay"
        assert after_replay == before_replay
        assert handler_calls("committed B1 request replay after default change") == 0
        cast(list[object], report["phases"]).append(
            {
                "name": "committed replay preserves independent snapshot",
                "before": before_replay,
                "after": after_replay,
            }
        )
        report["final_snapshot"] = after_replay
        report["lifecycle"] = {
            "b1_pending_execution": b1_execution,
            "b2_pending_execution": b2_execution,
            "b1_new_request_execution": new_b1["execution_id"],
            "b1_resume": resumed_b1,
            "b2_resume": resumed_b2,
            "replay": replay,
            "main_lineage_migrated_forward_only": True,
            "refusal_isolated_on_copy": True,
        }
        _write_report(report_path, report)
    except BaseException as error:
        report["failure"] = f"{type(error).__name__}: {error}"
        _write_report(report_path, report)
        raise
    finally:
        shutil.rmtree(run_root, ignore_errors=True)
