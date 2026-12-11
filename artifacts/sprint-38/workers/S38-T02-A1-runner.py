"""Non-interactive E2E runner entry point for the admitted integrated candidate.

One invocation provisions everything it needs from approved local inputs
alone -- no prompt, no typed secret, no hand operation:

* credential gate: the operator credential must arrive through the
  ``CODOLOGY_T02_RUNNER_CREDENTIAL`` environment variable (workload
  identity / secret store channel). Missing or empty means BLOCKED;
  the value is never printed, logged or stored, only a short digest
  fingerprint is reported.
* admission manifest: pins (revision, root wheel digest, contract,
  runtime and definition pins) are read from the reviewed admission
  manifest beside this script and cross-checked against the separate
  trust records of the candidate lane. A missing manifest or
  dependency wheelhouse is BLOCKED; a pin mismatch is FAIL.
* candidate: the pinned candidate is built offline, admitted and
  installed non-editable outside the checkout import path, then probed
  in an isolated child for origin, inventory, runtime and graph pins.
* identity/tenant/fixture: per-run random lab credentials are
  generated in memory, hashed into a fresh fixture authority, and read
  back through the authority store (account, membership, grant counts,
  approver role). Plaintext credentials never leave this process.
* teardown: the whole scratch run root (provisioned inputs, installed
  environment, fixture) is removed after every verdict and the removal
  is verified before the report is written.

Exit contract: 0 = PASS (every runner vector passed), 1 = FAIL (an
assertion failed), 2 = BLOCKED (a required approved resource or the
credential is missing). The same-SID direct-file-access vector is
recorded as NOT_CHECKED under the accepted carve-out and is never
claimed by this runner.

The JSON report carries only declassified per-vector literals: status,
reason codes, public pin digests and grant counts. No secret, key,
credential or absolute filesystem path is written to it.

Example (values are illustrative; supply the credential through the
environment of the calling process, never on the command line):

    CODOLOGY_T02_RUNNER_CREDENTIAL=<from-secret-store> \
    uv run --offline --no-sync python \
        artifacts/sprint-38/workers/S38-T02-A1-runner.py \
        --report .tmp/s38-t02-pass.json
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
for _entry in (str(REPO), str(TESTS), str(S37_WORKERS)):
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
from host_surface_evidence_support import FOREIGN, SUBJECTS, TENANT, provision_subjects  # noqa: E402

from codology.artifacts.candidate_install import install_candidate  # noqa: E402
from codology.host.authority.login import DEFAULT_PASSWORD_PROFILE  # noqa: E402
from codology.host.authority.store import AuthorityStore  # noqa: E402
from examples.conditional_approval.declarations import APPROVAL_ROLE  # noqa: E402
from examples.conditional_approval.host_acceptance_support import make_fixture  # noqa: E402

CREDENTIAL_ENV = "CODOLOGY_T02_RUNNER_CREDENTIAL"
MANIFEST_PATH = Path(__file__).with_name("S38-T01-A1-admission-manifest.json")
DEFAULT_WHEELHOUSE = REPO / ".tmp" / "dependency-wheelhouse"
REPORT_SCHEMA = "codology.e2e-runner-report/1"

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
}, sort_keys=True))
"""


def _fingerprint(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]


class Reporter:
    """Collect declassified per-vector results and render safe detail text."""

    def __init__(self, secret_values: list[str], scrub_roots: list[Path]) -> None:
        self.vectors: list[dict[str, object]] = []
        self._secrets = [value for value in secret_values if value]
        self._scrub_roots = [str(root) for root in scrub_roots]

    def clean(self, text: object) -> str:
        cleaned = str(text)
        for secret in self._secrets:
            cleaned = cleaned.replace(secret, "<redacted>")
        for root in self._scrub_roots:
            cleaned = cleaned.replace(root, "<scratch>")
        cleaned = cleaned.replace(str(REPO), "<repo>")
        return cleaned

    def record(self, vector: str, status: str, detail: object) -> None:
        cleaned_detail = self.clean(detail)
        self.vectors.append({"vector": vector, "status": status, "detail": cleaned_detail})
        print(f"{status} {vector}: {cleaned_detail}")

    def status_of(self, vector: str) -> str | None:
        for entry in self.vectors:
            if entry["vector"] == vector:
                return str(entry["status"])
        return None

    def add_secret(self, value: str) -> None:
        if value and value not in self._secrets:
            self._secrets.append(value)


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
    return {
        **EXPECTED_DEFINITIONS,
        "paired_child": "1.1.0",
        "paired_root": "2.1.0",
    }


def _run_candidate_vectors(
    reporter: Reporter,
    *,
    run_root: Path,
    wheelhouse: Path,
    manifest_path: Path,
    expect_omp: str | None,
    report: dict[str, object],
) -> bool:
    """Provision/admit/install the pinned candidate and probe the child.

    Returns True when provisioning may continue to identity vectors.
    """
    provisioned = run_root / "inputs"
    installed_root = run_root / "installed"
    environment_dir = installed_root / "environment"
    try:
        provision(provisioned, REPO, wheelhouse)
        loaded = load(provisioned)
    except ConsumerCandidateInputError as exc:
        reporter.record("candidate-provision", "FAIL", f"reason={exc.reason}")
        return False
    except FileNotFoundError as exc:  # missing approved resource/runtime
        reporter.record(
            "candidate-provision", "BLOCKED", f"missing_resource error={type(exc).__name__}"
        )
        return False
    except Exception as exc:  # report the type only; messages may carry paths
        reporter.record("candidate-provision", "FAIL", f"error={type(exc).__name__}")
        return False
    reporter.record("candidate-provision", "PASS", f"revision={EXPECTED_REVISION}")

    try:
        shutil.copytree(provisioned, installed_root)
        admission = admit(installed_root, installed_root / "admitted")
        installed = install_candidate(
            admission,
            environment=environment_dir,
            working_directory=loaded.inputs.app,
        )
    except ConsumerCandidateInputError as exc:
        reporter.record("candidate-admit-install", "FAIL", f"reason={exc.reason}")
        return False
    except FileNotFoundError as exc:
        reporter.record(
            "candidate-admit-install", "BLOCKED", f"missing_resource error={type(exc).__name__}"
        )
        return False
    except Exception as exc:
        reporter.record("candidate-admit-install", "FAIL", f"error={type(exc).__name__}")
        return False
    reporter.record(
        "candidate-admit-install",
        "PASS",
        installed.python.relative_to(environment_dir).as_posix(),
    )

    script = _PROBE.replace("__EXPECTED_APP__", repr(str(loaded.inputs.app)))
    clean_env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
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
        reporter.record("child-probe", "FAIL", f"child_exit={completed.returncode}")
        return False
    try:
        probe = cast(dict[str, object], json.loads(completed.stdout))
        origin_value = str(probe["origin"])
        inventory_raw = cast(list[object], probe["inventory"])
        launcher_raw = probe["launcher_pin"]
    except Exception as exc:
        reporter.record(
            "child-probe", "FAIL", f"unparsable_child_output error={type(exc).__name__}"
        )
        return False
    origin = Path(origin_value)
    site_packages = environment_dir / "Lib" / "site-packages"
    origin_ok = origin.is_relative_to(site_packages) or origin.is_relative_to(
        environment_dir / "lib"
    )
    reporter.record(
        "child-origin",
        "PASS" if origin_ok else "FAIL",
        origin.relative_to(environment_dir).as_posix()
        if origin.is_relative_to(environment_dir)
        else "outside-environment",
    )
    inventory = tuple(tuple(item) for item in inventory_raw)
    inventory_ok = inventory == EXPECTED_PACKAGE_INVENTORY
    reporter.record(
        "child-inventory",
        "PASS" if inventory_ok else "FAIL",
        f"distributions={len(inventory)}",
    )
    report["candidate"] = {
        "inventory": [list(item) for item in inventory],
        "origin_relative": (
            origin.relative_to(environment_dir).as_posix()
            if origin.is_relative_to(environment_dir)
            else "outside-environment"
        ),
    }

    manifest_omp = None
    manifest = _load_manifest(manifest_path)
    if manifest is not None and isinstance(manifest.get("profile"), dict):
        profile = cast(dict[str, object], manifest["profile"])
        raw_pin = profile.get("omp_pin")
        manifest_omp = raw_pin if isinstance(raw_pin, str) else None
    expected_omp = expect_omp or manifest_omp
    launcher_pin = str(launcher_raw)
    try:
        observed_omp = probe_omp_version()
    except Exception as exc:  # missing runtime is BLOCKED, never a crash
        reporter.record(
            "runtime-pins",
            "BLOCKED",
            f"missing_omp_runtime error={type(exc).__name__}",
        )
    else:
        pins_ok = expected_omp is not None and observed_omp == expected_omp == launcher_pin
        try:
            verify_runtime_pins(observed_omp, launcher_pin)
        except Exception:
            pins_ok = False
        reporter.record(
            "runtime-pins",
            "PASS" if pins_ok else "FAIL",
            f"expected={expected_omp} observed={observed_omp} launcher={launcher_pin}",
        )

    definitions_ok = (
        probe["definitions"] == _expected_definitions() and probe["threshold"] == 100_000
    )
    reporter.record(
        "child-graph-pins",
        "PASS" if definitions_ok else "FAIL",
        json.dumps(probe["definitions"], sort_keys=True),
    )
    return True


def _run_identity_vectors(reporter: Reporter, *, run_root: Path, report: dict[str, object]) -> None:
    fixture_root = run_root / "fixture"
    try:
        fixture = make_fixture(fixture_root, "case", amount=120_000, layout="standard")
        passwords: dict[str, str] = {}
        for key in SUBJECTS:
            passwords[key] = secrets.token_urlsafe(32)
            reporter.add_secret(passwords[key])
        provision_subjects(fixture, passwords)
    except FileNotFoundError as exc:
        reporter.record(
            "identity-fixture-provision", "BLOCKED", f"missing_resource error={type(exc).__name__}"
        )
        return
    except Exception as exc:
        reporter.record("identity-fixture-provision", "FAIL", f"error={type(exc).__name__}")
        return
    reporter.record(
        "identity-fixture-provision", "PASS", f"fixture_layout=standard subjects={len(SUBJECTS)}"
    )

    expected_roles = {"approver": 1, "self": 1}
    subjects_report: dict[str, object] = {}
    identity_ok = True
    membership_all_active = True
    roles_ok = True
    try:
        store = AuthorityStore(fixture.authority_path)
        for key, (subject, tenant) in SUBJECTS.items():
            authority = store.authority_for(subject, tenant)
            if authority is None:
                identity_ok = False
                membership_all_active = False
                roles_ok = False
                subjects_report[key] = {"present": False}
                continue
            credential_ok = DEFAULT_PASSWORD_PROFILE.verify_password(
                authority.account.credential_hash, passwords[key]
            )
            approver_role = any(role.role_code == APPROVAL_ROLE for role in authority.roles)
            membership_active = authority.membership.status == "active"
            roles_count = len(authority.roles)
            subject_roles_ok = roles_count == expected_roles.get(key, 0)
            subjects_report[key] = {
                "present": True,
                "tenant": tenant,
                "membership_active": membership_active,
                "credential_verifies": credential_ok,
                "permissions_count": len(authority.permissions),
                "roles_count": roles_count,
                "approver_role_present": approver_role,
            }
            identity_ok = identity_ok and credential_ok and len(authority.permissions) >= 1
            membership_all_active = membership_all_active and membership_active
            roles_ok = roles_ok and subject_roles_ok
    except FileNotFoundError as exc:
        reporter.record(
            "identity-tenant-readback", "BLOCKED", f"missing_resource error={type(exc).__name__}"
        )
        report["identity"] = {
            "subjects": subjects_report,
            "tenant": TENANT,
            "foreign_tenant": FOREIGN,
        }
        return
    except Exception as exc:
        reporter.record("identity-tenant-readback", "FAIL", f"error={type(exc).__name__}")
        report["identity"] = {
            "subjects": subjects_report,
            "tenant": TENANT,
            "foreign_tenant": FOREIGN,
        }
        return
    approver = subjects_report.get("approver")
    approver_role_ok = isinstance(approver, dict) and approver.get("approver_role_present") is True
    foreign = subjects_report.get("foreign")
    foreign_tenant_ok = isinstance(foreign, dict) and foreign.get("tenant") == FOREIGN
    readback_ok = (
        identity_ok
        and approver_role_ok
        and foreign_tenant_ok
        and membership_all_active
        and roles_ok
    )
    reporter.record(
        "identity-tenant-readback",
        "PASS" if readback_ok else "FAIL",
        f"subjects={len(subjects_report)} approver_role={approver_role_ok} "
        f"foreign_tenant={foreign_tenant_ok} membership_active_all={membership_all_active} "
        f"roles_ok={roles_ok}",
    )
    report["identity"] = {"subjects": subjects_report, "tenant": TENANT, "foreign_tenant": FOREIGN}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Non-interactive E2E runner for the admitted candidate"
    )
    parser.add_argument(
        "--report", type=Path, default=Path(__file__).with_name("S38-T02-A1-runner-report.json")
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
    run_root = REPO / ".tmp" / f"s38-t02-runner-{stamp}"
    reporter = Reporter([credential], [run_root])
    report: dict[str, object] = {
        "schema": REPORT_SCHEMA,
        "run_id": stamp,
        "credential_env": CREDENTIAL_ENV,
        "vectors": reporter.vectors,
    }
    blocked = False
    try:
        if not credential:
            reporter.record("credential-gate", "BLOCKED", "missing_credential_env")
            blocked = True
        else:
            reporter.record(
                "credential-gate", "PASS", f"present fingerprint={_fingerprint(credential)}"
            )
            report["credential_fingerprint"] = _fingerprint(credential)

        if not blocked:
            manifest = _load_manifest(args.manifest)
            if manifest is None:
                reporter.record("admission-manifest", "BLOCKED", "missing_admission_manifest")
                blocked = True
            else:
                pin_ok, pin_detail = _manifest_pin_check(manifest)
                reporter.record("admission-manifest", "PASS" if pin_ok else "FAIL", pin_detail)
                report["manifest"] = {
                    "revision": manifest.get("revision"),
                    "root_wheel_digest": manifest.get("root_wheel_digest"),
                    "manifest_verdict": manifest.get("verdict"),
                }

        if not blocked and not args.wheelhouse.is_dir():
            reporter.record("approved-resources", "BLOCKED", "missing_dependency_wheelhouse")
            blocked = True

        if not blocked:
            reporter.record("approved-resources", "PASS", "wheelhouse_present")
            _run_candidate_vectors(
                reporter,
                run_root=run_root,
                wheelhouse=args.wheelhouse,
                manifest_path=args.manifest,
                expect_omp=args.expect_omp,
                report=report,
            )
            # Identity provisioning always runs when the credential gate and
            # approved resources are present, so a candidate-pin FAIL still
            # carries full provisioning evidence for this run.
            _run_identity_vectors(reporter, run_root=run_root, report=report)
        else:
            for vector in (
                "candidate-provision",
                "candidate-admit-install",
                "identity-fixture-provision",
            ):
                reporter.record(vector, "BLOCKED", "not_attempted_missing_prerequisite")
    except (
        FileNotFoundError
    ) as exc:  # missing approved resource/runtime: BLOCKED, report still written
        reporter.record(
            "runner-execution", "BLOCKED", f"missing_resource error={type(exc).__name__}"
        )
    except Exception as exc:  # never crash without a report; type only, no paths
        reporter.record("runner-execution", "FAIL", f"error={type(exc).__name__}")
    finally:
        teardown_error: str | None = None
        try:
            shutil.rmtree(run_root, ignore_errors=False)
        except FileNotFoundError:
            pass
        except Exception as exc:
            teardown_error = type(exc).__name__
        removed = not run_root.exists()
        reporter.record(
            "teardown",
            "PASS" if removed and teardown_error is None else "FAIL",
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
            "verdict_scope": "runner_vectors_only_excluding_not_checked_ko_acl",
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
