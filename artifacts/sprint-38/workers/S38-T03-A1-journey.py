"""Positive E2E journey over the admitted candidate (S38-T03).

One non-interactive invocation, inheriting the S38-T02 runner entry
contract (credential gate, admission pins, provision/admit/install of
the pinned candidate, declassified report, exit 0 PASS / 1 FAIL /
2 BLOCKED, verified teardown):

* the pinned candidate is built offline, admitted and installed
  non-editable; a clean child probes origin, inventory, runtime and
  graph pins, and the three staged consumer builds are digest-checked
  against the admission manifest;
* three real consumers then run the pinned positive journey on fresh
  fixtures under the ``m4-consumer/1.0.0`` contract (see
  ``host_journey_support``): inbox app, automation job and a live AI
  turn (real pinned ``omp/19.4.11`` child, no mock) -- discover ->
  governed read/resolve -> Function -> validate -> durable invoke
  stops pending -> separate approver decides -> resume under the
  original requester -> COMMITTED, with replay checks while pending
  and after commit, and an independent observer confirming the same
  Action semantics for all three.

The same-SID direct-file-access vector stays NOT_CHECKED under the
OD-M4-03 carve-out. The credential arrives only through
``CODOLOGY_T03_RUNNER_CREDENTIAL``; the live AI turn also requires
``CODOLOGY_T03_LIVE_MODEL_OK=1`` plus a present model key (presence
only). Example::

    CODOLOGY_T03_RUNNER_CREDENTIAL=<from-secret-store> \
    CODOLOGY_T03_LIVE_MODEL_OK=1 \
    uv run --offline --no-sync python \
        artifacts/sprint-38/workers/S38-T03-A1-journey.py \
        --report artifacts/sprint-38/workers/S38-T03-A1-journey.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import uuid
from pathlib import Path
from typing import cast

REPO = Path(__file__).resolve().parents[3]
TESTS = REPO / "tests"
S37_WORKERS = REPO / "artifacts" / "sprint-37" / "workers"
HERE = Path(__file__).resolve().parent
for _entry in (str(REPO), str(TESTS), str(S37_WORKERS), str(HERE)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from consumer_candidate_inputs import (  # noqa: E402
    EXPECTED_DEFINITIONS,
    EXPECTED_PACKAGE_INVENTORY,
    EXPECTED_REVISION,
    EXPECTED_ROOT_DIGEST,
    ConsumerCandidateInputError,
    admit,
    load,
    probe_omp_version,
    provision,
    verify_runtime_pins,
)
from host_journey_support import Reporter, fingerprint, rec, run_journeys  # noqa: E402
from host_surface_evidence_support import SUBJECTS  # noqa: E402

from codology.artifacts.candidate_install import install_candidate  # noqa: E402

CREDENTIAL_ENV = "CODOLOGY_T03_RUNNER_CREDENTIAL"
MANIFEST_PATH = Path(__file__).with_name("S38-T01-A1-admission-manifest.json")
DEFAULT_WHEELHOUSE = REPO / ".tmp" / "dependency-wheelhouse"
REPORT_SCHEMA = "codology.e2e-journey-report/1"
CONSUMER_FILES = ("inbox_app.py", "automation_job.py", "ai_consumer.py")

_PROBE = r"""
import importlib.metadata
import json
import pathlib
import sys
staged_app = pathlib.Path(__EXPECTED_APP__).resolve()
sys.path.insert(0, str(staged_app))
import codology
from codology.host.launcher import PINNED_VERSION
from examples.conditional_approval import declarations
from examples.conditional_approval.host_acceptance_support import FUNCTION_KEY
observed = sorted(
    (d.metadata["Name"].lower().replace("_", "-"), d.version)
    for d in importlib.metadata.distributions()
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
}, sort_keys=True))
"""


def _digest(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _load_manifest(path: Path) -> dict[str, object] | None:
    try:
        if not path.is_file():
            return None
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return cast(dict[str, object], loaded) if isinstance(loaded, dict) else None


def _manifest_pin_check(manifest: dict[str, object]) -> tuple[bool, str]:
    profile = manifest.get("profile")
    profile = cast(dict[str, object], profile) if isinstance(profile, dict) else {}
    checks = {
        "manifest_verdict": manifest.get("verdict") == "PASS",
        "revision": manifest.get("revision") == EXPECTED_REVISION,
        "root_wheel_digest": manifest.get("root_wheel_digest") == EXPECTED_ROOT_DIGEST,
        "definitions_pin": profile.get("definitions") == EXPECTED_DEFINITIONS,
    }
    failed = sorted(name for name, ok in checks.items() if not ok)
    if failed:
        return False, "mismatch=" + ",".join(failed)
    return True, f"revision={EXPECTED_REVISION} checks={len(checks)}"


def _expected_definitions() -> dict[str, object]:
    return {**EXPECTED_DEFINITIONS, "paired_child": "1.1.0", "paired_root": "2.1.0"}


def _run_candidate_vectors(
    reporter: Reporter,
    *,
    run_root: Path,
    wheelhouse: Path,
    manifest_path: Path,
    expect_omp: str | None,
    report: dict[str, object],
) -> bool:
    """Provision/admit/install the pinned candidate and probe the child."""
    provisioned = run_root / "inputs"
    installed_root = run_root / "installed"
    environment_dir = installed_root / "environment"
    try:
        provision(provisioned, REPO, wheelhouse)
        loaded = load(provisioned)
    except ConsumerCandidateInputError as exc:
        rec(reporter, "candidate-provision", False, f"reason={exc.reason}")
        return False
    except FileNotFoundError as exc:
        reporter.record(
            "candidate-provision", "BLOCKED", f"missing_resource error={type(exc).__name__}"
        )
        return False
    except Exception as exc:
        rec(reporter, "candidate-provision", False, f"error={type(exc).__name__}")
        return False
    rec(reporter, "candidate-provision", True, f"revision={EXPECTED_REVISION}")

    try:
        shutil.copytree(provisioned, installed_root)
        admission = admit(installed_root, installed_root / "admitted")
        installed = install_candidate(
            admission, environment=environment_dir, working_directory=loaded.inputs.app
        )
    except ConsumerCandidateInputError as exc:
        rec(reporter, "candidate-admit-install", False, f"reason={exc.reason}")
        return False
    except FileNotFoundError as exc:
        reporter.record(
            "candidate-admit-install", "BLOCKED", f"missing_resource error={type(exc).__name__}"
        )
        return False
    except Exception as exc:
        rec(reporter, "candidate-admit-install", False, f"error={type(exc).__name__}")
        return False
    rec(
        reporter,
        "candidate-admit-install",
        True,
        installed.python.relative_to(environment_dir).as_posix(),
    )

    manifest = _load_manifest(manifest_path)
    manifest_files = manifest.get("app_files") if manifest is not None else None
    manifest_files = (
        cast(dict[str, object], manifest_files) if isinstance(manifest_files, dict) else {}
    )
    staged_ok = True
    staged_detail: dict[str, object] = {}
    for name in CONSUMER_FILES:
        staged = loaded.inputs.app / "artifacts" / "sprint-37" / "workers" / name
        checkout = S37_WORKERS / name
        rel = f"artifacts/sprint-37/workers/{name}"
        ok = (
            staged.is_file()
            and checkout.is_file()
            and _digest(staged) == _digest(checkout)
            and manifest_files.get(rel) == _digest(checkout)
        )
        staged_ok = staged_ok and ok
        staged_detail[name] = _digest(checkout)[:19] if checkout.is_file() else "missing"
    rec(
        reporter,
        "staged-consumer-digests",
        staged_ok,
        f"consumers={len(CONSUMER_FILES)} digests={json.dumps(staged_detail, sort_keys=True)}",
    )

    script = _PROBE.replace("__EXPECTED_APP__", repr(str(loaded.inputs.app)))
    clean_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    clean_env.pop(CREDENTIAL_ENV, None)
    try:
        completed = subprocess.run(
            [str(installed.python), "-I", "-c", script],
            capture_output=True,
            text=True,
            check=False,
            cwd=loaded.inputs.app,
            env=clean_env,
            stdin=subprocess.DEVNULL,
        )
    except OSError as exc:
        reporter.record(
            "child-probe", "BLOCKED", f"missing_child_runtime error={type(exc).__name__}"
        )
        return False
    if completed.returncode != 0:
        rec(reporter, "child-probe", False, f"child_exit={completed.returncode}")
        return False
    try:
        probe = cast(dict[str, object], json.loads(completed.stdout))
        origin = Path(str(probe["origin"]))
        inventory = tuple(tuple(i) for i in cast(list[object], probe["inventory"]))
        launcher_pin = str(probe["launcher_pin"])
    except Exception as exc:
        rec(reporter, "child-probe", False, f"unparsable error={type(exc).__name__}")
        return False
    site_packages = environment_dir / "Lib" / "site-packages"
    origin_ok = origin.is_relative_to(site_packages) or origin.is_relative_to(
        environment_dir / "lib"
    )
    origin_rel = (
        origin.relative_to(environment_dir).as_posix()
        if origin.is_relative_to(environment_dir)
        else "outside-environment"
    )
    rec(reporter, "child-origin", origin_ok, origin_rel)
    inventory_ok = inventory == EXPECTED_PACKAGE_INVENTORY
    rec(reporter, "child-inventory", inventory_ok, f"distributions={len(inventory)}")
    report["candidate"] = {
        "inventory": [list(i) for i in inventory],
        "origin_relative": origin_rel,
        "staged_consumers": staged_detail,
    }

    manifest_omp = None
    if manifest is not None and isinstance(manifest.get("profile"), dict):
        raw = cast(dict[str, object], manifest["profile"]).get("omp_pin")
        manifest_omp = raw if isinstance(raw, str) else None
    expected_omp = expect_omp or manifest_omp
    try:
        observed_omp = probe_omp_version()
    except Exception as exc:
        reporter.record(
            "runtime-pins", "BLOCKED", f"missing_omp_runtime error={type(exc).__name__}"
        )
        return False
    pins_ok = expected_omp is not None and observed_omp == expected_omp == launcher_pin
    try:
        verify_runtime_pins(observed_omp, launcher_pin)
    except Exception:
        pins_ok = False
    rec(
        reporter,
        "runtime-pins",
        pins_ok,
        f"expected={expected_omp} observed={observed_omp} launcher={launcher_pin}",
    )

    definitions_ok = (
        probe["definitions"] == _expected_definitions() and probe["threshold"] == 100_000
    )
    rec(
        reporter,
        "child-graph-pins",
        definitions_ok,
        json.dumps(probe["definitions"], sort_keys=True),
    )
    return bool(staged_ok and origin_ok and inventory_ok and pins_ok and definitions_ok)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Positive E2E journey over the admitted candidate (S38-T03)"
    )
    parser.add_argument(
        "--report", type=Path, default=Path(__file__).with_name("S38-T03-A1-journey.json")
    )
    parser.add_argument("--manifest", type=Path, default=MANIFEST_PATH)
    parser.add_argument("--wheelhouse", type=Path, default=DEFAULT_WHEELHOUSE)
    parser.add_argument(
        "--expect-omp", default=None, help="Override the expected omp runtime pin (assertion input)"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    credential = os.environ.get(CREDENTIAL_ENV, "")
    stamp = uuid.uuid4().hex[:10]
    run_root = REPO / ".tmp" / f"s38-t03-journey-{stamp}"
    reporter = Reporter([credential], [run_root])
    report: dict[str, object] = {
        "schema": REPORT_SCHEMA,
        "run_id": stamp,
        "credential_env": CREDENTIAL_ENV,
        "contract": "m4-consumer/1.0.0",
        "vectors": reporter.vectors,
    }
    blocked = False
    try:
        if not credential:
            reporter.record("credential-gate", "BLOCKED", "missing_credential_env")
            blocked = True
        else:
            rec(reporter, "credential-gate", True, f"present fingerprint={fingerprint(credential)}")
            report["credential_fingerprint"] = fingerprint(credential)

        if not blocked:
            manifest = _load_manifest(args.manifest)
            if manifest is None:
                reporter.record("admission-manifest", "BLOCKED", "missing_admission_manifest")
                blocked = True
            else:
                pin_ok, pin_detail = _manifest_pin_check(manifest)
                rec(reporter, "admission-manifest", pin_ok, pin_detail)
                report["manifest"] = {
                    "revision": manifest.get("revision"),
                    "root_wheel_digest": manifest.get("root_wheel_digest"),
                    "manifest_verdict": manifest.get("verdict"),
                }

        if not blocked and not args.wheelhouse.is_dir():
            reporter.record("approved-resources", "BLOCKED", "missing_dependency_wheelhouse")
            blocked = True

        if not blocked:
            rec(reporter, "approved-resources", True, "wheelhouse_present")
            candidate_ok = _run_candidate_vectors(
                reporter,
                run_root=run_root,
                wheelhouse=args.wheelhouse,
                manifest_path=args.manifest,
                expect_omp=args.expect_omp,
                report=report,
            )
            if candidate_ok:
                passwords: dict[str, str] = {}
                for key in SUBJECTS:
                    passwords[key] = secrets.token_urlsafe(32)
                    reporter.add_secret(passwords[key])
                run_journeys(reporter, run_root=run_root, passwords=passwords, report=report)
            else:
                for vector in (
                    "app-journey",
                    "job-journey",
                    "ai-journey",
                    "observer-same-action-semantics",
                ):
                    reporter.record(vector, "BLOCKED", "not_attempted_candidate_not_passed")
        else:
            for vector in (
                "candidate-provision",
                "candidate-admit-install",
                "app-journey",
                "job-journey",
                "ai-journey",
                "observer-same-action-semantics",
            ):
                reporter.record(vector, "BLOCKED", "not_attempted_missing_prerequisite")
    except FileNotFoundError as exc:
        reporter.record(
            "runner-execution", "BLOCKED", f"missing_resource error={type(exc).__name__}"
        )
    except Exception as exc:  # never crash without a report; type only, no paths
        rec(reporter, "runner-execution", False, f"error={type(exc).__name__}")
    finally:
        teardown_error: str | None = None
        try:
            shutil.rmtree(run_root, ignore_errors=False)
        except FileNotFoundError:
            pass
        except Exception as exc:
            teardown_error = type(exc).__name__
        removed = not run_root.exists()
        rec(
            reporter,
            "teardown",
            removed and teardown_error is None,
            f"run_root_removed={removed}" + (f" error={teardown_error}" if teardown_error else ""),
        )
        report["teardown"] = {"run_root_removed": removed}

    reporter.record(
        "ko-acl-direct-file-access",
        "NOT_CHECKED",
        "carve-out accepted residual risk; not claimed by this runner",
    )
    any_fail = (
        any(
            entry["status"] == "FAIL" for entry in reporter.vectors if entry["vector"] != "teardown"
        )
        or reporter.status_of("teardown") == "FAIL"
    )
    any_blocked = any(entry["status"] == "BLOCKED" for entry in reporter.vectors)
    if any_fail:
        verdict, exit_code = "FAIL", 1
    elif any_blocked:
        verdict, exit_code = "BLOCKED", 2
    else:
        verdict, exit_code = "PASS", 0
    report.update(
        {
            "verdict": verdict,
            "exit_code": exit_code,
            "verdict_scope": "journey_vectors_only_excluding_not_checked_ko_acl",
            "ko_acl": {"status": "NOT_CHECKED", "basis": "OD-M4-03 carve-out"},
        }
    )
    report_path = args.report
    if not report_path.is_absolute():
        report_path = REPO / report_path
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"verdict={verdict} exit_code={exit_code} report={report_path.name}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
