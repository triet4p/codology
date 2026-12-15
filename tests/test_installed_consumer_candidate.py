"""Installed-candidate evidence for the integrated consumer profile.

One non-editable ``[host]`` candidate is provisioned offline from the reviewed
revision, admitted and installed once outside the checkout's import path.
The installed child then reports its own origin, distribution inventory,
launcher runtime pin and the staged graph, schema and consumer tool pins, so
the parent judges a clean environment rather than trusting the checkout.
Before any admission exists, damaged trust records (wrong runtime pin, wrong
contract or definition pin, changed consumer bytes, changed wheel bytes) are
refused by the loader and leave no admission destination behind. No journey
runs here: dispatch belongs to later lanes.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import cast

import pytest
from consumer_candidate_inputs import (
    APP_FILES,
    CONFIG_NAME,
    EXPECTED_CONTRACT,
    EXPECTED_DEFINITIONS,
    EXPECTED_OMP_PIN,
    EXPECTED_PACKAGE_INVENTORY,
    EXPECTED_PAIRED,
    EXPECTED_REVISION,
    EXPECTED_ROOT_DIGEST,
    EXTRAS,
    ROLE_FILES,
    ROOTS,
    ConsumerCandidateInputError,
    admit,
    consumer_profile,
    load,
    probe_omp_version,
    provision,
    verify_runtime_pins,
)

from codology.artifacts.candidate_install import install_candidate

_REPO = Path(__file__).resolve().parents[1]
_DEPENDENCY_WHEELHOUSE = Path(
    os.environ.get(
        "CODOLOGY_CONSUMER_DEPENDENCY_WHEELHOUSE",
        str(_REPO / ".tmp" / "dependency-wheelhouse"),
    )
)
_SNAPSHOT = Path(__file__).with_name("installed_consumer_app_snapshot.json")

_PROBE = r"""
import importlib.metadata
import importlib.util
import json
import pathlib
import sys

staged_app = pathlib.Path(__EXPECTED_APP__).resolve()
sys.path.insert(0, str(staged_app))

import codology
from codology.host.launcher import PINNED_VERSION
from examples.conditional_approval import database, declarations
from examples.conditional_approval.host_acceptance_support import FUNCTION_KEY


def load_module(name, relative):
    path = staged_app.joinpath(*pathlib.PurePosixPath(relative).parts)
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


app = load_module("staged_inbox_app", "examples/conditional_approval/inbox_app.py")
job = load_module("staged_automation_job", "examples/conditional_approval/automation_job.py")
ai = load_module("staged_ai_consumer", "examples/conditional_approval/ai_consumer.py")
observed = sorted(
    (distribution.metadata["Name"].lower().replace("_", "-"), distribution.version)
    for distribution in importlib.metadata.distributions()
)
print(json.dumps({
    "origin": str(pathlib.Path(codology.__file__).resolve()),
    "environment": str(pathlib.Path(sys.prefix).resolve()),
    "inventory": observed,
    "launcher_pin": PINNED_VERSION,
    "definitions": {
        "procurement.purchase_order": declarations.PurchaseOrder.version,
        "finance.budget": declarations.Budget.version,
        "procurement.approve_purchase_order": declarations.ApprovePurchaseOrder.version,
        "finance.reserve_budget": declarations.ReserveBudget.version,
        "procurement.finance_projection": FUNCTION_KEY.version,
        "paired_root": declarations.ApprovePurchaseOrderLater.version,
        "paired_child": declarations.ReserveBudgetLater.version,
    },
    "threshold": declarations.APPROVAL_THRESHOLD,
    "schema_tables": [
        line.split()[2]
        for line in database.SCHEMA.splitlines()
        if line.startswith("CREATE TABLE")
    ],
    "app_tools": [app.QUERY_TOOL, app.RESOLVE_TOOL, app.RESUME_TOOL, app.RECORD_TOOL],
    "job_tools": [job.QUERY_TOOL, job.RESOLVE_TOOL, job.RESUME_TOOL, job.RECORD_TOOL],
    "job_terminal": sorted(job.TERMINAL_STATUSES),
    "ai_tools": list(ai.BOUND_TOOLS),
    "order_definition": app.ORDER_DEFINITION,
}, sort_keys=True))
"""


def _digest(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture(scope="session")
def provisioned() -> Iterator[Path]:
    if not _DEPENDENCY_WHEELHOUSE.is_dir():
        pytest.skip(f"local dependency wheelhouse not provisioned: {_DEPENDENCY_WHEELHOUSE}")
    root = _REPO / ".tmp" / f"consumer-candidate-inputs-{uuid.uuid4().hex[:10]}"
    try:
        provision(root, _REPO, _DEPENDENCY_WHEELHOUSE)
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture(scope="session")
def installed(provisioned: Path) -> Iterator[tuple[Path, Path, Path]]:
    """Admit and install the one candidate in a copy; keep provisioned pristine."""
    root = _REPO / ".tmp" / f"consumer-candidate-installed-{uuid.uuid4().hex[:10]}"
    shutil.copytree(provisioned, root)
    try:
        loaded = load(root)
        admission = admit(root, root / "admitted")
        environment = install_candidate(
            admission,
            environment=root / "environment",
            working_directory=loaded.inputs.app,
        )
        yield loaded.inputs.app, environment.python, environment.environment
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _copy(root: Path) -> Path:
    copied = root.parent / f"{root.name}-copy-{uuid.uuid4().hex[:8]}"
    shutil.copytree(root, copied)
    return copied


def _edit_config(root: Path, edit: Callable[[dict[str, object]], None]) -> None:
    path = root / CONFIG_NAME
    document = cast(dict[str, object], json.loads(path.read_text(encoding="utf-8")))
    edit(document)
    path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _profile(document: dict[str, object]) -> dict[str, object]:
    return cast(dict[str, object], document["m4_profile"])


def test_provisioned_root_builds_are_independent_and_identical(provisioned: Path) -> None:
    observation = json.loads((provisioned / "build-observation.json").read_text(encoding="utf-8"))
    assert observation["baseline_revision"] == EXPECTED_REVISION
    digests = [item["digest"] for item in observation["root_builds"]]
    assert len(digests) == 2 and digests[0] == digests[1]
    assert digests[0] == EXPECTED_ROOT_DIGEST
    assert [item["name"] for item in observation["dependency_pins"]] == [
        "argon2-cffi",
        "argon2-cffi-bindings",
        "cffi",
        "pycparser",
    ]


def test_trusted_inputs_pin_consumer_app_candidate_and_profile(provisioned: Path) -> None:
    loaded = load(provisioned)
    assert loaded.inputs.revision == EXPECTED_REVISION
    assert loaded.inputs.extras == EXTRAS == ("host",)
    assert loaded.inputs.roots == ROOTS == ("argon2-cffi",)
    assert loaded.profile == consumer_profile()
    assert loaded.profile["contract"] == EXPECTED_CONTRACT
    assert loaded.profile["omp_pin"] == EXPECTED_OMP_PIN
    assert loaded.profile["definitions"] == EXPECTED_DEFINITIONS
    assert loaded.profile["paired"] == EXPECTED_PAIRED
    snapshot = json.loads(_SNAPSHOT.read_text(encoding="utf-8"))
    snapshot_files = {item["path"]: item["digest"] for item in snapshot["files"]}
    assert snapshot["revision"] == EXPECTED_REVISION
    assert tuple(sorted(snapshot_files)) == APP_FILES
    assert dict(loaded.inputs.app_files) == snapshot_files
    for relative, digest in snapshot_files.items():
        staged = loaded.inputs.app.joinpath(*Path(relative).parts)
        assert _digest(staged) == digest
    role_sources = dict(ROLE_FILES)
    for role, digest in loaded.inputs.role_digests:
        assert digest == snapshot_files[role_sources[role]]


def test_installed_candidate_origin_inventory_graph_and_runtime(
    installed: tuple[Path, Path, Path],
) -> None:
    app, python, environment = installed
    script = _PROBE.replace("__EXPECTED_APP__", repr(str(app)))
    completed = subprocess.run(
        [str(python), "-I", "-c", script],
        capture_output=True,
        text=True,
        check=False,
        cwd=app,
        env={key: value for key, value in os.environ.items() if key != "PYTHONPATH"},
    )
    assert completed.returncode == 0, completed.stderr
    observed = json.loads(completed.stdout)
    origin = Path(observed["origin"])
    assert origin.is_relative_to(environment / "Lib" / "site-packages") or origin.is_relative_to(
        environment / "lib"
    )
    assert tuple(tuple(item) for item in observed["inventory"]) == EXPECTED_PACKAGE_INVENTORY
    assert observed["launcher_pin"] == EXPECTED_OMP_PIN
    verify_runtime_pins(probe_omp_version(), observed["launcher_pin"])
    assert observed["definitions"] == {
        **EXPECTED_DEFINITIONS,
        "paired_child": EXPECTED_PAIRED["paired_child_version"],
        "paired_root": EXPECTED_PAIRED["paired_version"],
    }
    assert observed["threshold"] == 100_000
    assert observed["schema_tables"] == [
        "purchase_orders",
        "budgets",
        "request_ledger",
        "outbox",
        "approval_decisions",
        "approval_audit",
        "approval_resume_outcomes",
    ]
    requester_tools = [
        "host_read_query",
        "host_read_resolve",
        "host_business_resume",
        "host_business_record",
    ]
    assert observed["app_tools"] == requester_tools
    assert observed["job_tools"] == requester_tools
    assert observed["job_terminal"] == ["COMMITTED", "FAILED", "REJECTED"]
    assert observed["ai_tools"] == [
        "host_read_query",
        "host_read_resolve",
        "host_business_invoke",
        "host_function_call",
        "host_business_record",
    ]
    assert observed["order_definition"] == "procurement.purchase_order"
    assert not any("approval" in tool for tool in observed["ai_tools"])


_DAMAGES: dict[str, tuple[Callable[[Path], None], str]] = {
    "wrong_omp_pin": (
        lambda root: _edit_config(
            root, lambda document: _profile(document).__setitem__("omp_pin", "omp/19.2.1")
        ),
        "wrong_omp_pin",
    ),
    "wrong_contract_pin": (
        lambda root: _edit_config(
            root,
            lambda document: _profile(document).__setitem__("contract", "m4-consumer/2.0.0"),
        ),
        "wrong_contract_pin",
    ),
    "wrong_definition_pin": (
        lambda root: _edit_config(root, _set_definition),
        "wrong_definition_pin",
    ),
    "wrong_paired_pin": (
        lambda root: _edit_config(root, _set_paired),
        "wrong_paired_pin",
    ),
    "changed_app_file": (
        lambda root: _drift_app_file(root),
        "app_digest_mismatch",
    ),
    "changed_wheel_bytes": (
        lambda root: _tamper_root_wheel(root),
        "candidate_wheel_digest_mismatch",
    ),
}


def _set_definition(document: dict[str, object]) -> None:
    definitions = cast(dict[str, object], _profile(document)["definitions"])
    definitions["procurement.approve_purchase_order"] = "2.1.0"


def _set_paired(document: dict[str, object]) -> None:
    paired = cast(dict[str, object], _profile(document)["paired"])
    paired["paired_version"] = "9.9.9"


def _tamper_root_wheel(root: Path) -> None:
    wheels = sorted((root / "wheelhouse").glob("codology-*.whl"))
    assert len(wheels) == 1
    wheels[0].write_bytes(wheels[0].read_bytes() + b"drift")


def _drift_app_file(root: Path) -> None:
    staged = root / "app" / "examples/conditional_approval/inbox_app.py"
    staged.write_bytes(staged.read_bytes() + b"\n")


@pytest.mark.parametrize("damage", sorted(_DAMAGES))
def test_wrong_pin_refused_before_admission(provisioned: Path, damage: str) -> None:
    copied = _copy(provisioned)
    destination = copied / "admitted-refused"
    try:
        _DAMAGES[damage][0](copied)
        with pytest.raises(ConsumerCandidateInputError) as caught:
            admit(copied, destination)
        assert caught.value.reason == _DAMAGES[damage][1]
        assert not destination.exists()
    finally:
        shutil.rmtree(copied, ignore_errors=True)


def test_wrong_runtime_or_launcher_pin_refused() -> None:
    with pytest.raises(ConsumerCandidateInputError) as runtime:
        verify_runtime_pins("omp/19.2.1", EXPECTED_OMP_PIN)
    assert runtime.value.reason == "wrong_omp_runtime"
    with pytest.raises(ConsumerCandidateInputError) as launcher:
        verify_runtime_pins(EXPECTED_OMP_PIN, "omp/19.2.1")
    assert launcher.value.reason == "wrong_launcher_pin"
    verify_runtime_pins(EXPECTED_OMP_PIN, EXPECTED_OMP_PIN)
