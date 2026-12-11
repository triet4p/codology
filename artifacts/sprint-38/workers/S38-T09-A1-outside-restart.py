"""Outside-checkout two-process restart evidence (S38-T09).

One non-interactive invocation, inheriting the T02-T05 runner entry
contract (credential gate, admission pins, declassified report, exit
0 PASS / 1 FAIL / 2 BLOCKED, verified teardown), but closing the two
bounded gaps the deep review left open for the admitted candidate:

* the pinned candidate wheel (digest rehashed here) is provisioned,
  admitted and installed non-editable into a real directory under the
  system temp area, outside this checkout — never under the checkout's
  ``.tmp`` scratch tree;
* the trusted host then runs from that installed copy in two separate
  interpreter processes launched with the installed environment's
  Python in isolated mode (``-I``) from a working directory outside
  the checkout. Process A creates the fixture, issues a durable
  Budget locator and invokes it to a pending execution, then exits.
  The parent independently observes the pending ledger row on the
  persisted SQLite through its own read-only connection. Process B
  (a new PID) reopens the same fixture files, opens a fresh session,
  re-resolves the locator under reauthorization, replays to the same
  execution with the observer unchanged, approves and resumes to
  exactly one committed ledger row, and replays the record lookup
  with no second commit. The parent observes the final state through
  its own independent read-only connection before teardown removes
  the whole outside directory.

The same-SID direct-file-access vector stays NOT_CHECKED under the
OD-M4-03 carve-out. The credential arrives only through
``CODOLOGY_T09_RUNNER_CREDENTIAL``. Example::

    CODOLOGY_T09_RUNNER_CREDENTIAL=<lab-value> uv run --offline --no-sync \
        python artifacts/sprint-38/workers/S38-T09-A1-outside-restart.py \
        --report artifacts/sprint-38/workers/S38-T09-A1-outside.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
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
from host_journey_support import Reporter, fingerprint, rec  # noqa: E402
from host_outside_support import child_env, child_error, independent_observer, run_child  # noqa: E402
from host_surface_evidence_support import SUBJECTS  # noqa: E402

from codology.artifacts.candidate_install import install_candidate  # noqa: E402

CREDENTIAL_ENV = "CODOLOGY_T09_RUNNER_CREDENTIAL"
PASSWORDS_ENV = "CODOLOGY_T09_PASSWORDS_JSON"
MANIFEST_PATH = Path(__file__).with_name("S38-T01-A1-admission-manifest.json")
DEFAULT_WHEELHOUSE = REPO / ".tmp" / "dependency-wheelhouse"
REPORT_SCHEMA = "codology.e2e-outside-restart-report/1"
CHILD_NAME = "host_outside_restart_child.py"
HARNESS_FILES = (
    "host_outside_restart_child.py",
    "host_surface_evidence_support.py",
    "host_surface_scenarios_main.py",
)
FIXTURE_NAME = "outside-restart"

VECTORS = (
    "candidate-provision",
    "candidate-admit-install",
    "wheel-pin",
    "child-probe-origin",
    "child-inventory",
    "runtime-pins",
    "child-graph-pins",
    "process-a-pending",
    "process-a-exited",
    "independent-observer-after-a",
    "process-b-resolve",
    "process-b-replay",
    "process-b-resume",
    "process-b-record",
    "independent-observer-after-b",
)

_PROBE = r"""
import importlib.metadata
import json
import os
import pathlib
import sys
initial_sys_path = list(sys.path)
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
    "pid": os.getpid(),
    "origin": str(pathlib.Path(codology.__file__).resolve()),
    "prefix": str(pathlib.Path(sys.prefix).resolve()),
    "initial_sys_path": initial_sys_path,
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


def _symbolic(path: Path, temp_root: Path) -> str:
    resolved = path.resolve()
    if resolved.is_relative_to(temp_root):
        return "%TEMP%/" + resolved.relative_to(temp_root).as_posix()
    if resolved.is_relative_to(REPO):
        return "<checkout>/" + resolved.relative_to(REPO).as_posix()
    return "<elsewhere>/" + resolved.name


def _symbolic_or_none(value: object, temp_root: Path) -> str | None:
    if not value:
        return None
    return _symbolic(Path(str(value)), temp_root)


def _desymbolize(text: str, outside_root: Path, temp_root: Path) -> str:
    cleaned = text.replace(str(outside_root), _symbolic(outside_root, temp_root))
    cleaned = cleaned.replace(str(temp_root), "%TEMP%")
    cleaned = cleaned.replace(str(REPO), "<checkout>")
    return cleaned[-300:]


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


def _fill_missing(reporter: Reporter, names: tuple[str, ...], reason: str) -> None:
    for name in names:
        if reporter.status_of(name) is None:
            reporter.record(name, "BLOCKED", reason)


def _run_outside_vectors(
    reporter: Reporter,
    *,
    outside_root: Path,
    temp_root: Path,
    wheelhouse: Path,
    manifest_path: Path,
    expect_omp: str | None,
    report: dict[str, object],
) -> bool:
    """Provision/install outside the checkout, then run processes A and B."""
    provisioned = outside_root / "inputs"
    installed_root = outside_root / "installed"
    environment_dir = outside_root / "environment"
    run_root = outside_root / "run"
    work_dir = outside_root / "work"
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

    root_wheels = [
        wheel
        for wheel in loaded.inputs.candidate.wheels
        if wheel.name == "codology" and wheel.kind == "package"
    ]
    wheel_path = loaded.inputs.wheelhouse / root_wheels[0].filename if root_wheels else Path()
    wheel_digest = (
        "sha256:" + hashlib.sha256(wheel_path.read_bytes()).hexdigest()
        if wheel_path.is_file()
        else None
    )
    wheel_ok = (
        len(root_wheels) == 1
        and root_wheels[0].digest == EXPECTED_ROOT_DIGEST
        and wheel_digest == EXPECTED_ROOT_DIGEST
    )
    rec(
        reporter,
        "wheel-pin",
        wheel_ok,
        f"filename={root_wheels[0].filename if root_wheels else None} "
        f"digest_match={wheel_digest == EXPECTED_ROOT_DIGEST}",
    )
    if not wheel_ok:
        return False

    # The install working directory is outside the checkout, so uv cannot
    # discover the repository Python pin there; the locked wheelhouse is
    # built for that interpreter, so pin it explicitly for the install.
    previous_uv_python = os.environ.get("UV_PYTHON")
    os.environ["UV_PYTHON"] = str(Path(sys.executable).resolve())
    try:
        shutil.copytree(provisioned, installed_root)
        admission = admit(installed_root, installed_root / "admitted")
        work_dir.mkdir(parents=True, exist_ok=True)
        installed = install_candidate(
            admission, environment=environment_dir, working_directory=work_dir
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
    finally:
        if previous_uv_python is None:
            os.environ.pop("UV_PYTHON", None)
        else:
            os.environ["UV_PYTHON"] = previous_uv_python

    harness_dir = outside_root / "harness"
    harness_dir.mkdir(parents=True, exist_ok=True)
    for name in HARNESS_FILES:
        source = HERE / name if name == CHILD_NAME else S37_WORKERS / name
        shutil.copy2(source, harness_dir / name)
    rec(
        reporter,
        "candidate-admit-install",
        True,
        f"environment={_symbolic(environment_dir, temp_root)} harness_files={len(HARNESS_FILES)} "
        f"uv_python={sys.version_info.major}.{sys.version_info.minor}",
    )

    script = _PROBE.replace("__EXPECTED_APP__", repr(str(loaded.inputs.app)))
    clean_env = child_env({}, credential_env=CREDENTIAL_ENV, passwords_env=PASSWORDS_ENV)
    try:
        completed = subprocess.run(
            [str(installed.python), "-I", "-c", script],
            capture_output=True,
            text=True,
            check=False,
            cwd=work_dir,
            env=clean_env,
            stdin=subprocess.DEVNULL,
            timeout=120,
        )
    except OSError as exc:
        reporter.record(
            "child-probe-origin", "BLOCKED", f"missing_child_runtime {type(exc).__name__}"
        )
        return False
    if completed.returncode != 0:
        rec(reporter, "child-probe-origin", False, f"child_exit={completed.returncode}")
        return False
    try:
        probe = cast(dict[str, object], json.loads(completed.stdout))
        origin = Path(str(probe["origin"]))
        inventory = tuple(tuple(i) for i in cast(list[object], probe["inventory"]))
        launcher_pin = str(probe["launcher_pin"])
        probe_sys_path = [str(p) for p in cast(list[object], probe["initial_sys_path"])]
    except Exception as exc:
        rec(reporter, "child-probe-origin", False, f"unparsable error={type(exc).__name__}")
        return False
    site_packages = origin.parent.parent
    checkout_in_sys_path = any(
        Path(entry).resolve().is_relative_to(REPO) for entry in probe_sys_path if entry
    )
    origin_ok = (
        origin.is_relative_to(environment_dir)
        and site_packages.name == "site-packages"
        and not origin.is_relative_to(REPO)
        and not checkout_in_sys_path
    )
    origin_symbolic = _symbolic(origin, temp_root)
    rec(
        reporter,
        "child-probe-origin",
        origin_ok,
        f"origin={origin_symbolic} probe_pid={probe.get('pid')} "
        f"parent_pid={os.getpid()} checkout_in_syspath={checkout_in_sys_path}",
    )
    inventory_ok = inventory == EXPECTED_PACKAGE_INVENTORY
    rec(reporter, "child-inventory", inventory_ok, f"distributions={len(inventory)}")
    report["outside"] = {
        "root_symbolic": _symbolic(outside_root, temp_root),
        "inside_checkout": outside_root.resolve().is_relative_to(REPO),
        "root_wheel_filename": root_wheels[0].filename,
        "root_wheel_digest": EXPECTED_ROOT_DIGEST,
        "environment_symbolic": _symbolic(environment_dir, temp_root),
        "site_packages_symbolic": _symbolic(site_packages, temp_root),
        "origin_symbolic": origin_symbolic,
        "probe_pid": probe.get("pid"),
        "probe_exit": completed.returncode,
        "sys_path_symbolic": [
            _symbolic(Path(entry), temp_root) if entry else "" for entry in probe_sys_path
        ],
        "checkout_in_initial_sys_path": checkout_in_sys_path,
        "inventory": [list(i) for i in inventory],
    }
    if not (origin_ok and inventory_ok):
        return False

    manifest = _load_manifest(manifest_path)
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
    rec(reporter, "child-graph-pins", definitions_ok, "definitions=7 threshold=100000")
    if not (pins_ok and definitions_ok):
        return False

    # provision_subjects derives one fixed lab credential per subject and
    # writes it back into the caller's dict; across two processes the
    # parent-held dict is never mutated by process A, so both processes
    # must be handed those same derived values (as prior lanes effectively
    # used through the shared dict).
    passwords: dict[str, str] = {}
    for key in SUBJECTS:
        passwords[key] = f"t03-{key}-runtime-secret-value"
        reporter.add_secret(passwords[key])
    run_root.mkdir(parents=True, exist_ok=True)
    child_path = harness_dir / CHILD_NAME

    def run_mode(mode: str) -> tuple[subprocess.CompletedProcess[str], dict[str, object] | None]:
        return run_child(
            installed.python,
            mode,
            child_path=child_path,
            run_root=run_root,
            staged_app=loaded.inputs.app,
            checkout_root=REPO,
            work_dir=work_dir,
            passwords=passwords,
            credential_env=CREDENTIAL_ENV,
            passwords_env=PASSWORDS_ENV,
        )

    completed_a, result_a = run_mode("A")
    if result_a is None:
        detail = (
            f"exit={completed_a.returncode} "
            f"error={_desymbolize(child_error(completed_a), outside_root, temp_root)}"
        )
        rec(reporter, "process-a-pending", False, detail)
        rec(
            reporter,
            "process-a-exited",
            False,
            f"exit={completed_a.returncode} no_result_pid",
        )
        return False
    execution_a = str(result_a.get("execution_id") or "")
    pending_observer = cast(dict[str, object], result_a.get("observer") or {})
    rec(
        reporter,
        "process-a-pending",
        bool(result_a.get("ok")) and completed_a.returncode == 0,
        f"pid={result_a.get('pid')} status={result_a.get('status')} "
        f"execution_present={bool(execution_a)} "
        f"pin={pending_observer.get('ledger_pin')} "
        f"ledger_rows={pending_observer.get('ledger_rows')}",
    )
    rec(
        reporter,
        "process-a-exited",
        completed_a.returncode == 0 and result_a.get("pid") not in (None, os.getpid()),
        f"pid={result_a.get('pid')} parent_pid={os.getpid()} "
        f"exit={completed_a.returncode} reaped_by_parent=True",
    )
    if not (result_a.get("ok") and completed_a.returncode == 0):
        return False

    business_path = run_root / "fixtures" / FIXTURE_NAME / "business.sqlite3"
    try:
        after_a = independent_observer(business_path)
    except Exception as exc:
        rec(reporter, "independent-observer-after-a", False, f"error={type(exc).__name__}")
        return False
    rec(
        reporter,
        "independent-observer-after-a",
        after_a["ledger_rows"] == 1
        and after_a["ledger_status"] == "AWAITING_APPROVAL"
        and after_a["ledger_pin"] == "2.0.0"
        and after_a["execution_id"] == execution_a,
        f"ledger_rows={after_a['ledger_rows']} status={after_a['ledger_status']} "
        f"pin={after_a['ledger_pin']} same_execution={after_a['execution_id'] == execution_a}",
    )
    if not (
        after_a["ledger_rows"] == 1
        and after_a["ledger_status"] == "AWAITING_APPROVAL"
        and after_a["execution_id"] == execution_a
    ):
        return False

    completed_b, result_b = run_mode("B")
    if result_b is None:
        detail = (
            f"exit={completed_b.returncode} "
            f"error={_desymbolize(child_error(completed_b), outside_root, temp_root)}"
        )
        for vector in (
            "process-b-resolve",
            "process-b-replay",
            "process-b-resume",
            "process-b-record",
        ):
            rec(reporter, vector, False, detail)
        return False
    resolved = cast(dict[str, object], result_b.get("resolved") or {})
    rec(
        reporter,
        "process-b-resolve",
        resolved.get("key") == "B-1" and resolved.get("revision") == 1,
        f"pid={result_b.get('pid')} key={resolved.get('key')} "
        f"revision={resolved.get('revision')} "
        f"values={resolved.get('values')} "
        f"reauthorized=fresh_session_snapshot distinct_pid="
        f"{result_b.get('pid') not in (None, os.getpid(), result_a.get('pid'))}",
    )
    rec(
        reporter,
        "process-b-replay",
        result_b.get("replay_status") == "AWAITING_APPROVAL"
        and bool(result_b.get("replay_same_execution"))
        and bool(result_b.get("replay_observer_equal")),
        f"status={result_b.get('replay_status')} "
        f"same_execution={result_b.get('replay_same_execution')} "
        f"observer_equal={result_b.get('replay_observer_equal')}",
    )
    rec(
        reporter,
        "process-b-resume",
        result_b.get("resume_status") == "COMMITTED" and bool(result_b.get("committed_ok")),
        f"status={result_b.get('resume_status')} committed_ok={result_b.get('committed_ok')} "
        f"decided_ok={result_b.get('decided_ok')}",
    )
    rec(
        reporter,
        "process-b-record",
        result_b.get("record_status") == "COMMITTED"
        and bool(result_b.get("record_same_execution"))
        and result_b.get("record_replayed") is True
        and bool(result_b.get("record_observer_equal")),
        f"status={result_b.get('record_status')} "
        f"same_execution={result_b.get('record_same_execution')} "
        f"replayed={result_b.get('record_replayed')} "
        f"observer_equal={result_b.get('record_observer_equal')}",
    )
    if not (result_b.get("ok") and completed_b.returncode == 0):
        _fill_missing(reporter, ("independent-observer-after-b",), "not_attempted_process_b_failed")
        return False

    after_b = independent_observer(business_path)
    rec(
        reporter,
        "independent-observer-after-b",
        after_b["ledger_rows"] == 1
        and after_b["ledger_status"] == "COMMITTED"
        and after_b["ledger_pin"] == "2.0.0"
        and after_b["execution_id"] == execution_a
        and after_b["decisions"] == 1,
        f"ledger_rows={after_b['ledger_rows']} status={after_b['ledger_status']} "
        f"pin={after_b['ledger_pin']} same_execution={after_b['execution_id'] == execution_a} "
        f"decisions={after_b['decisions']} outbox_rows={after_b['outbox_rows']}",
    )
    report["processes"] = {
        "parent_pid": os.getpid(),
        "a": {
            "pid": result_a.get("pid"),
            "exit": completed_a.returncode,
            "status": result_a.get("status"),
            "execution_id": execution_a,
            "locator_fingerprint": result_a.get("locator_fingerprint"),
            "request_key": result_a.get("request_key"),
            "origin_symbolic": _symbolic_or_none(result_a.get("origin"), temp_root),
            "examples_origin_symbolic": _symbolic_or_none(
                result_a.get("examples_origin"), temp_root
            ),
            "checkout_in_initial_sys_path": result_a.get("checkout_in_initial_sys_path"),
        },
        "b": {
            "pid": result_b.get("pid"),
            "exit": completed_b.returncode,
            "execution_id": result_b.get("execution_id"),
            "resolved": resolved,
            "replay_status": result_b.get("replay_status"),
            "resume_status": result_b.get("resume_status"),
            "record_status": result_b.get("record_status"),
            "origin_symbolic": _symbolic_or_none(result_b.get("origin"), temp_root),
            "examples_origin_symbolic": _symbolic_or_none(
                result_b.get("examples_origin"), temp_root
            ),
            "checkout_in_initial_sys_path": result_b.get("checkout_in_initial_sys_path"),
        },
    }
    report["independent_observer"] = {"after_a": after_a, "after_b": after_b}
    return bool(
        reporter.status_of("independent-observer-after-b") == "PASS"
        and result_b.get("pid") not in (None, os.getpid(), result_a.get("pid"))
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Outside-checkout two-process restart vectors (S38-T09)"
    )
    parser.add_argument(
        "--report", type=Path, default=Path(__file__).with_name("S38-T09-A1-outside.json")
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
    temp_root = Path(tempfile.gettempdir()).resolve()
    outside_root = temp_root / f"s38-outside-{stamp}"
    reporter = Reporter([credential], [str(outside_root)])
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
            location_ok = (
                outside_root.is_relative_to(temp_root)
                and not outside_root.is_relative_to(REPO)
                and not outside_root.exists()
            )
            rec(
                reporter,
                "outside-root-location",
                location_ok,
                f"root={_symbolic(outside_root, temp_root)} "
                f"under_temp={outside_root.is_relative_to(temp_root)} "
                f"inside_checkout={outside_root.is_relative_to(REPO)}",
            )
            if location_ok:
                ok = _run_outside_vectors(
                    reporter,
                    outside_root=outside_root,
                    temp_root=temp_root,
                    wheelhouse=args.wheelhouse,
                    manifest_path=args.manifest,
                    expect_omp=args.expect_omp,
                    report=report,
                )
                if not ok:
                    _fill_missing(reporter, VECTORS, "not_attempted_prior_failure")
            else:
                for vector in VECTORS:
                    reporter.record(vector, "BLOCKED", "not_attempted_outside_root_invalid")
        else:
            reporter.record(
                "outside-root-location", "BLOCKED", "not_attempted_missing_prerequisite"
            )
            _fill_missing(reporter, VECTORS, "not_attempted_missing_prerequisite")
    except FileNotFoundError as exc:
        reporter.record(
            "runner-execution", "BLOCKED", f"missing_resource error={type(exc).__name__}"
        )
        _fill_missing(reporter, VECTORS, "not_attempted_runner_blocked")
    except Exception as exc:  # never crash without a report; type only, no paths
        rec(reporter, "runner-execution", False, f"error={type(exc).__name__}")
        _fill_missing(reporter, VECTORS, "not_attempted_runner_failed")
    finally:
        teardown_error: str | None = None
        try:
            shutil.rmtree(outside_root, ignore_errors=False)
        except FileNotFoundError:
            pass
        except Exception as exc:
            teardown_error = type(exc).__name__
        removed = not outside_root.exists()
        rec(
            reporter,
            "teardown",
            removed and teardown_error is None,
            f"outside_root_removed={removed}"
            + (f" error={teardown_error}" if teardown_error else ""),
        )
        report["teardown"] = {"outside_root_removed": removed}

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
            "verdict_scope": "outside_two_process_restart_only_excluding_not_checked_ko_acl",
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
