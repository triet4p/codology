"""Admission evidence for the integrated consumer candidate.

Provisions one offline candidate from the reviewed revision, recomputes
every staged digest independently of the candidate config, admits and
installs it non-editable outside the checkout import path, probes the
installed child for origin/inventory/runtime/graph pins, then proves the
fail-closed gate on damaged copies. Writes the admission manifest beside
this script. Exit 0 only when every case passes.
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
import uuid
from pathlib import Path
from typing import cast

REPO = Path(__file__).resolve().parents[3]
TESTS = REPO / "tests"
sys.path.insert(0, str(TESTS))

from consumer_candidate_inputs import (  # noqa: E402
    CONFIG_NAME,
    EXPECTED_DEFINITIONS,
    EXPECTED_OMP_PIN,
    EXPECTED_PACKAGE_INVENTORY,
    EXPECTED_PAIRED,
    EXPECTED_REVISION,
    EXPECTED_ROOT_DIGEST,
    ConsumerCandidateInputError,
    admit,
    load,
    probe_omp_version,
    provision,
    verify_runtime_pins,
)

from codology.artifacts.candidate_install import install_candidate  # noqa: E402

DEPENDENCY_WHEELHOUSE = REPO / ".tmp" / "dependency-wheelhouse"
SNAPSHOT = TESTS / "installed_consumer_app_snapshot.json"
MANIFEST_PATH = Path(__file__).with_name("S38-T01-A1-admission-manifest.json")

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


app = load_module("staged_inbox_app", "artifacts/sprint-37/workers/inbox_app.py")
job = load_module("staged_automation_job", "artifacts/sprint-37/workers/automation_job.py")
ai = load_module("staged_ai_consumer", "artifacts/sprint-37/workers/ai_consumer.py")
observed = sorted(
    (distribution.metadata["Name"].lower().replace("_", "-"), distribution.version)
    for distribution in importlib.metadata.distributions()
)
print(json.dumps({
    "origin": str(pathlib.Path(codology.__file__).resolve()),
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
    "ai_tools": list(ai.BOUND_TOOLS),
}, sort_keys=True))
"""


def sha256_file(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def record(cases: list[dict[str, object]], name: str, passed: bool, detail: object) -> None:
    cases.append({"case": name, "status": "PASS" if passed else "FAIL", "detail": detail})
    print(f"{'PASS' if passed else 'FAIL'} {name}: {detail}")


def edit_config(root: Path, edit: object) -> None:
    path = root / CONFIG_NAME
    document = cast(dict[str, object], json.loads(path.read_text(encoding="utf-8")))
    cast(object, edit)(document)
    path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def profile_of(document: dict[str, object]) -> dict[str, object]:
    return cast(dict[str, object], document["m4_profile"])


def main() -> int:
    cases: list[dict[str, object]] = []
    if not DEPENDENCY_WHEELHOUSE.is_dir():
        record(cases, "provision", False, f"missing wheelhouse {DEPENDENCY_WHEELHOUSE}")
        return 2
    stamp = uuid.uuid4().hex[:10]
    provisioned = REPO / ".tmp" / f"s38-t01-admission-inputs-{stamp}"
    installed_root = REPO / ".tmp" / f"s38-t01-admission-installed-{stamp}"
    environment_dir = installed_root / "environment"
    manifest: dict[str, object] = {"cases": cases}
    try:
        provision(provisioned, REPO, DEPENDENCY_WHEELHOUSE)
        loaded = load(provisioned)
        record(cases, "provision-offline", True, f"revision={EXPECTED_REVISION}")

        snapshot = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
        independent_app: dict[str, str] = {}
        app_ok = True
        for item in snapshot["files"]:
            staged = loaded.inputs.app.joinpath(*Path(item["path"]).parts)
            digest = sha256_file(staged)
            independent_app[item["path"]] = digest
            app_ok = app_ok and digest == item["digest"]
        record(
            cases, "independent-app-digests-vs-snapshot", app_ok, f"{len(independent_app)} files"
        )

        wheel_records: list[dict[str, object]] = []
        wheels_ok = True
        for wheel in loaded.inputs.candidate.wheels:
            path = loaded.inputs.wheelhouse / wheel.filename
            observed = sha256_file(path)
            wheels_ok = wheels_ok and observed == wheel.digest
            wheel_records.append(
                {
                    "name": wheel.name,
                    "version": wheel.version,
                    "kind": wheel.kind,
                    "filename": wheel.filename,
                    "digest": wheel.digest,
                    "observed_digest": observed,
                }
            )
        record(
            cases, "independent-wheel-digests-vs-pins", wheels_ok, f"{len(wheel_records)} wheels"
        )

        shutil.copytree(provisioned, installed_root)
        admission = admit(installed_root, installed_root / "admitted")
        installed = install_candidate(
            admission,
            environment=environment_dir,
            working_directory=loaded.inputs.app,
        )
        record(
            cases,
            "admit-and-install-non-editable",
            True,
            installed.python.relative_to(environment_dir).as_posix(),
        )

        script = _PROBE.replace("__EXPECTED_APP__", repr(str(loaded.inputs.app)))
        clean_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        completed = subprocess.run(
            [str(installed.python), "-I", "-c", script],
            capture_output=True,
            text=True,
            check=False,
            cwd=loaded.inputs.app,
            env=clean_env,
        )
        if completed.returncode != 0:
            record(cases, "child-probe", False, completed.stderr.strip()[-500:])
            return 1
        probe = json.loads(completed.stdout)
        origin = Path(probe["origin"])
        site_packages = environment_dir / "Lib" / "site-packages"
        origin_ok = origin.is_relative_to(site_packages) or origin.is_relative_to(
            environment_dir / "lib"
        )
        origin_relative = origin.relative_to(environment_dir).as_posix()
        record(cases, "child-origin-in-environment", origin_ok, origin_relative)
        inventory = tuple(tuple(item) for item in probe["inventory"])
        record(
            cases,
            "child-inventory-matches-admission",
            inventory == EXPECTED_PACKAGE_INVENTORY,
            f"{len(inventory)} distributions",
        )
        observed_omp = probe_omp_version()
        verify_runtime_pins(observed_omp, probe["launcher_pin"])
        record(
            cases,
            "runtime-pins",
            observed_omp == EXPECTED_OMP_PIN == probe["launcher_pin"],
            f"omp={observed_omp} launcher={probe['launcher_pin']}",
        )
        expected_definitions = {
            **EXPECTED_DEFINITIONS,
            "paired_child": EXPECTED_PAIRED["paired_child_version"],
            "paired_root": EXPECTED_PAIRED["paired_version"],
        }
        record(
            cases,
            "child-graph-schema-consumer-pins",
            probe["definitions"] == expected_definitions and probe["threshold"] == 100_000,
            json.dumps(probe["definitions"], sort_keys=True),
        )

        def damage(name: str, mutate: object, reason: str) -> None:
            copied = REPO / ".tmp" / f"s38-t01-damage-{stamp}-{name}"
            shutil.copytree(provisioned, copied)
            destination = copied / "admitted-refused"
            try:
                cast(object, mutate)(copied)
                try:
                    admit(copied, destination)
                except ConsumerCandidateInputError as exc:
                    ok = exc.reason == reason and not destination.exists()
                    record(cases, f"fail-closed-{name}", ok, f"reason={exc.reason}")
                else:
                    record(cases, f"fail-closed-{name}", False, "admission unexpectedly succeeded")
            finally:
                shutil.rmtree(copied, ignore_errors=True)

        def wrong_omp(root: Path) -> None:
            edit_config(root, lambda d: profile_of(d).__setitem__("omp_pin", "omp/19.2.1"))

        def wrong_definition(root: Path) -> None:
            def edit(document: dict[str, object]) -> None:
                definitions = cast(dict[str, object], profile_of(document)["definitions"])
                definitions["procurement.approve_purchase_order"] = "2.1.0"

            edit_config(root, edit)

        def drift_app(root: Path) -> None:
            staged = root / "app" / "artifacts/sprint-37/workers/inbox_app.py"
            staged.write_bytes(staged.read_bytes() + b"\n")

        def drift_wheel(root: Path) -> None:
            wheels = sorted((root / "wheelhouse").glob("codology-*.whl"))
            wheels[0].write_bytes(wheels[0].read_bytes() + b"drift")

        damage("wrong-omp-pin", wrong_omp, "wrong_omp_pin")
        damage("wrong-definition-pin", wrong_definition, "wrong_definition_pin")
        damage("changed-app-file", drift_app, "app_digest_mismatch")
        damage("changed-wheel-bytes", drift_wheel, "candidate_wheel_digest_mismatch")

        role_digests = dict(loaded.inputs.role_digests)
        uv_completed = subprocess.run(
            ["uv", "--version"], capture_output=True, text=True, check=False
        )
        manifest.update(
            {
                "revision": EXPECTED_REVISION,
                "root_wheel_digest": EXPECTED_ROOT_DIGEST,
                "extras": list(loaded.inputs.extras),
                "roots": list(loaded.inputs.roots),
                "wheels": wheel_records,
                "app_files": independent_app,
                "roles": role_digests,
                "fixture_digest": loaded.inputs.fixture_digest,
                "schema_digest": role_digests.get("schema"),
                "profile": loaded.profile,
                "runtime": {
                    "python": platform.python_version(),
                    "sqlite": sqlite3.sqlite_version,
                    "platform": platform.platform(),
                    "uv": uv_completed.stdout.strip(),
                    "omp_observed": observed_omp,
                    "omp_launcher_pin": probe["launcher_pin"],
                },
                "child": {
                    "origin": origin_relative,
                    "inventory": probe["inventory"],
                    "definitions": probe["definitions"],
                    "schema_tables": probe["schema_tables"],
                    "app_tools": probe["app_tools"],
                    "job_tools": probe["job_tools"],
                    "ai_tools": probe["ai_tools"],
                },
                "teardown": "pending",
            }
        )
        overall = all(case["status"] == "PASS" for case in cases)
        manifest["verdict"] = "PASS" if overall else "FAIL"
        return 0 if overall else 1
    finally:
        shutil.rmtree(installed_root, ignore_errors=True)
        shutil.rmtree(provisioned, ignore_errors=True)
        manifest["teardown"] = "removed"
        MANIFEST_PATH.write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        verdict = manifest.get("verdict", "FAIL")
        print(f"verdict={verdict} manifest={MANIFEST_PATH} teardown={manifest['teardown']}")


if __name__ == "__main__":
    raise SystemExit(main())
