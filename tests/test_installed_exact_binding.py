"""Verify the pre-dispatch exact binding gate in two installed candidates."""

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

from codology.artifacts.build import ArtifactProvenance
from codology.artifacts.candidate import CandidatePins, WheelPin, admit_candidate
from codology.artifacts.candidate_install import InstalledCandidate, install_candidate
from codology.artifacts.channel import ArtifactRef
from codology.artifacts.revision_resolution import (
    MovingVersion,
    RevisionCatalog,
    encode_pin,
)
from codology.host.exact_binding import (
    ExecutionBindingRefused,
    ExecutionBindingTrust,
    PinAuthority,
    select_pin,
)
from examples.evolution_binding import lab as repo_lab

_REPO = Path(__file__).resolve().parents[1]
_WORKER = _REPO / "tests" / "run_installed_exact_binding_worker.py"


@dataclass(frozen=True, slots=True)
class _Lab:
    version: str
    installed: InstalledCandidate
    app: Path
    trust_path: Path
    admitted: Path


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
    inputs_text = os.environ.get("CODOLOGY_EXACT_BINDING_INPUTS")
    trust_text = os.environ.get("CODOLOGY_EXACT_BINDING_TRUST")
    digest_text = os.environ.get("CODOLOGY_EXACT_BINDING_TRUST_SHA256")
    if not inputs_text or not trust_text or not digest_text:
        pytest.fail("exact-binding inputs, trust manifest and its recorded digest must be explicit")
    root = Path(inputs_text).resolve()
    trust_path = Path(trust_text).resolve()
    try:
        trust_path.relative_to(root)
    except ValueError:
        pytest.fail("the trust manifest must be a member of the explicit input root")
    actual = "sha256:" + hashlib.sha256(trust_path.read_bytes()).hexdigest()
    if actual != digest_text:
        pytest.fail("the separately recorded execution trust digest does not match")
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
                raise AssertionError("domain artifact contains a non-file member")
            target.parent.mkdir(parents=True, exist_ok=True)
            source = bundle.extractfile(member)
            if source is None:
                raise AssertionError("domain artifact member cannot be read")
            target.write_bytes(source.read())


@pytest.fixture(scope="module")
def binding_labs() -> Iterator[dict[str, _Lab]]:
    inputs, document = _inputs()
    scratch = _scratch_root() / f"exact-binding-{uuid4().hex}"
    root_record = cast(dict[str, object], document["root"])
    records = cast(list[dict[str, object]], document["records"])
    sources = {
        str(item["candidate_version"]): item
        for item in cast(list[dict[str, object]], document["sources"])
    }
    labs: dict[str, _Lab] = {}
    try:
        for record in records:
            version = str(record["candidate_version"])
            workspace = scratch / version
            app = workspace / "app"
            app.mkdir(parents=True)
            _extract_domain(inputs / str(record["domain_filename"]), app / "examples")
            shutil.copy2(_WORKER, app / _WORKER.name)
            lab_module = app / "examples" / "evolution_binding" / "lab.py"
            expected_lab = str(sources[version]["lab_module_sha256"])
            actual_lab = "sha256:" + hashlib.sha256(lab_module.read_bytes()).hexdigest()
            if actual_lab != expected_lab:
                raise AssertionError("staged lab module differs from its trusted digest")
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
            labs[version] = _Lab(
                version,
                installed,
                app,
                inputs / "execution-trust.json",
                admitted.directory,
            )
        yield labs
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
    python: Path | None = None,
    app: Path | None = None,
    inputs: Path | None = None,
    database: Path | None = None,
    payload_version: str | None = None,
) -> tuple[dict[str, object], Path]:
    inputs_root = inputs or _inputs()[0]
    target_app = app or lab.app
    target_db = database or lab.app / "laboratory.sqlite3"
    payload = {
        "version": payload_version or lab.version,
        "case": case,
        "database": str(target_db),
        "inputs": str(inputs_root),
        "admitted": str(lab.admitted),
        "trust": str(lab.trust_path),
    }
    completed = subprocess.run(
        [str(python or lab.installed.python), str(target_app / _WORKER.name)],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        cwd=target_app,
        env=_environment(),
        check=False,
        timeout=120,
    )
    if completed.returncode != 0:
        raise AssertionError(
            f"binding worker failed: {(completed.stderr or completed.stdout)[-2000:]}"
        )
    return cast(dict[str, object], json.loads(completed.stdout)), target_db


def _observe(database: Path) -> tuple[tuple[tuple[object, ...], ...], ...]:
    uri = database.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        connection.execute("PRAGMA query_only = ON")
        assert connection.execute("PRAGMA query_only").fetchone() == (1,)
        orders = connection.execute(
            "SELECT id, tenant, status, approved_amount, version FROM purchase_orders ORDER BY id"
        ).fetchall()
        budgets = connection.execute(
            "SELECT id, tenant, ceiling, reserved, version FROM budgets ORDER BY id"
        ).fetchall()
        limits = connection.execute(
            "SELECT id, tenant, budget_key, ceiling, version FROM budget_limits ORDER BY tenant, id"
        ).fetchall()
        ledger = connection.execute(
            "SELECT tenant, principal, action, request_key, execution_id, action_version, status "
            "FROM request_ledger ORDER BY request_key"
        ).fetchall()
    return (
        tuple(tuple(row) for row in orders),
        tuple(tuple(row) for row in budgets),
        tuple(tuple(row) for row in ledger),
        tuple(tuple(row) for row in limits),
    )


def _seed(database: Path) -> None:
    lab_dir = database.parent
    lab_dir.mkdir(parents=True, exist_ok=True)
    repo_lab.build_database(database)


def test_exact_pin_dispatches_once_and_records_separate_axes(
    binding_labs: dict[str, _Lab],
) -> None:
    for version, lab in binding_labs.items():
        _seed(lab.app / "laboratory.sqlite3")
        before = _observe(lab.app / "laboratory.sqlite3")
        result, database = _run(lab, "exact")
        assert result["status"] == "ok", json.dumps(result)
        assert result["boundaries"] == 1
        assert result["attempt"] == "COMMITTED"
        receipt = cast(dict[str, object], result["receipt"])
        assert receipt["revision"] == f"evolution-binding-{version}"
        assert receipt["logical_operation"] == {
            "identity": "procurement.approve_purchase_order",
            "version": "1.1.0",
        }
        artifact = cast(dict[str, object], receipt["artifact"])
        assert artifact["wheel_digest"] != artifact["ontology_digest"]
        assert cast(list[object], artifact["closure"])
        binding = cast(dict[str, object], receipt["binding"])
        assert binding["action"] == receipt["logical_operation"]
        assert binding["provider"] == "approval-db"
        assert binding["session"] == "sqlite:approval"
        assert binding["mapping"] == "sqlite/procurement-finance"
        assert binding["schema"] == f"schema/procurement-finance/{version}"
        assert binding["codec"] == "codec/minor-money-percent"
        assert cast(str, binding["database_identity"]).startswith("sha256:")
        rows = cast(list[list[object]], receipt["row_revisions"])
        assert {(row[0], row[1]) for row in rows} == {
            ("procurement.purchase_order", "1.0.0"),
            ("finance.budget", "1.0.0"),
            ("finance.budget_limit", "1.0.0"),
        }
        after = _observe(database)
        assert after[2] and len(after[2]) == 1
        assert after[0] != before[0]
        assert after[1] != before[1]
        assert after[3] == before[3]
        assert ("BL-1", "tenant-a", "B-1", 100_000, 1) in after[3]


def test_refuses_swapped_installed_runtime_although_database_is_readable(
    binding_labs: dict[str, _Lab],
) -> None:
    lab = binding_labs["1.0.0"]
    tampered = lab.installed.environment.parent / "environment-runtime-tampered"
    shutil.copytree(lab.installed.environment, tampered)
    site = tampered / "Lib" / "site-packages"
    extra = site / "unlisted_dependency-1.0.0.dist-info"
    extra.mkdir()
    (extra / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: unlisted-dependency\nVersion: 1.0.0\n",
        encoding="utf-8",
    )
    database = lab.app / "runtime-tampered.sqlite3"
    _seed(database)
    before = _observe(database)
    result, observed = _run(
        lab,
        "runtime",
        python=tampered / "Scripts" / "python.exe",
        database=database,
    )
    assert result["status"] == "refused"
    assert result["reason"] == "runtime"
    assert result["boundaries"] == 0
    assert _observe(observed) == before


def test_refuses_tampered_root_package_although_database_is_readable(
    binding_labs: dict[str, _Lab],
) -> None:
    lab = binding_labs["1.0.0"]
    tampered = lab.installed.environment.parent / "environment-root-tampered"
    shutil.copytree(lab.installed.environment, tampered)
    origin = tampered / "Lib" / "site-packages" / "codology" / "__init__.py"
    origin.write_bytes(origin.read_bytes() + b"\n# tampered\n")
    database = lab.app / "root-tampered.sqlite3"
    _seed(database)
    before = _observe(database)
    result, observed = _run(
        lab,
        "root_bytes",
        python=tampered / "Scripts" / "python.exe",
        database=database,
    )
    assert result["status"] == "refused"
    assert result["reason"] == "runtime"
    assert result["boundaries"] == 0
    assert _observe(observed) == before


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("operation", "operation"),
        ("binding", "binding"),
        ("provider", "database"),
        ("compatibility", "compatibility"),
        ("capability", "provider"),
        ("pin_drift", "pin_drift"),
        ("pin_missing", "authority"),
        ("codec", "compatibility"),
        ("schema_axis", "compatibility"),
        ("session", "provider"),
        ("role", "revision"),
        ("artifact", "runtime"),
        ("map_mutation", "mapping"),
    ],
)
def test_refuses_swapped_or_missing_execution_axis_before_dispatch(
    binding_labs: dict[str, _Lab], case: str, reason: str
) -> None:
    lab = binding_labs["1.0.0"]
    database = lab.app / f"{case}.sqlite3"
    _seed(database)
    before = _observe(database)
    result, observed = _run(lab, case, database=database)
    assert result["status"] == "refused", result
    assert result["reason"] == reason
    assert result["boundaries"] == 0
    assert _observe(observed) == before


def test_refuses_schema_drift_before_dispatch(
    binding_labs: dict[str, _Lab],
) -> None:
    lab = binding_labs["1.0.0"]
    database = lab.app / "schema-drift.sqlite3"
    _seed(database)
    before = _observe(database)
    result, observed = _run(lab, "preflight", database=database)
    assert result["status"] == "refused"
    assert result["reason"] == "preflight"
    assert result["boundaries"] == 0
    assert _observe(observed) == before


def test_refuses_source_drift_before_dispatch(
    binding_labs: dict[str, _Lab],
) -> None:
    lab = binding_labs["1.0.0"]
    drifted = lab.app.parent / "app-source-drift"
    shutil.copytree(lab.app, drifted)
    runtime = drifted / "examples" / "procurement_finance" / "runtime.py"
    runtime.write_bytes(runtime.read_bytes() + b"\n# untrusted drift\n")
    database = lab.app / "source-drift.sqlite3"
    _seed(database)
    before = _observe(database)
    result, observed = _run(lab, "graph", app=drifted, database=database)
    assert result["status"] == "refused"
    assert result["reason"] == "graph"
    assert result["boundaries"] == 0
    assert _observe(observed) == before


def test_pin_authority_never_falls_back_to_default() -> None:
    _, document = _inputs()
    records = {
        str(item["candidate_version"]): item
        for item in cast(list[dict[str, object]], document["records"])
    }
    trust_b1 = ExecutionBindingTrust.from_document(records["1.0.0"]["trust"])
    trust_b2 = ExecutionBindingTrust.from_document(records["2.0.0"]["trust"])
    catalog = RevisionCatalog((trust_b1.record, trust_b2.record), trust_b2.revision)
    assert select_pin(catalog, PinAuthority.NEW_REQUEST).revision == trust_b2.revision
    assert (
        select_pin(catalog, PinAuthority.EXPLICIT, revision=trust_b1.revision).revision
        == trust_b1.revision
    )
    stored = encode_pin(catalog.pin_for(trust_b1.revision))
    assert select_pin(catalog, PinAuthority.PENDING, stored=stored).revision == trust_b1.revision
    assert select_pin(catalog, PinAuthority.REPLAY, stored=stored).revision == trust_b1.revision
    with pytest.raises(ExecutionBindingRefused, match="authority"):
        select_pin(catalog, PinAuthority.EXPLICIT)
    with pytest.raises(ExecutionBindingRefused, match="authority"):
        select_pin(catalog, PinAuthority.PENDING)
    with pytest.raises(MovingVersion):
        catalog.pin_for("latest")
    assert catalog.default_revision == "evolution-binding-2.0.0"
