"""S40-T04 prep-only local evidence (NO remote CI run).

Pins the exact candidate revision, rebuilds + admits + clean-installs the
``[host]`` wheel from a ``git archive`` of that revision, runs the S36
regression checks (Ruff/Pyright scoped + tier selector + four lanes) and
S38 spot-checks (candidate admission engine tests, installed-consumer
admission lane, runner exit contract 0/1/2) on this Windows/Python 3.13
host, and records the lanes with no local evidence as BLOCKED instead of
inferring a verdict. Writes ``S40-T04-A1-local-runs.json`` beside this
script. Exit 0 only when every runnable case passes and every missing
lane reports BLOCKED as expected. Nothing is pushed, published, or run
on a remote runner; no secret is printed (the exit-contract credential
is generated in-process and passed through the environment only).
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import platform
import secrets
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
REVISION = "3cd21424292fda381928a4e29ff60929e25ff5a1"
EXPECTED_VERSION = "0.1.0"
EXTRAS = ("host",)
ROOTS = ("argon2-cffi",)
SHARED_WHEELHOUSE = REPO / ".tmp" / "dependency-wheelhouse"
SCRATCH = REPO / ".tmp" / "s40-t04-ci"
MANIFEST_PATH = Path(__file__).with_name("S40-T04-A1-local-runs.json")
RUNNER = REPO / "artifacts" / "sprint-38" / "workers" / "S38-T02-A1-runner.py"
T03_WHEEL_DIGEST = "sha256:7abd4b882378b2deba097b295e8122708a23b108d69fee91fe14497e57c07517"

_CHILD_SMOKE = r"""
import importlib.metadata
import json
import pathlib

import codology
import codology.declarations as declarations

origin = pathlib.Path(codology.__file__).resolve()
observed = sorted(
    (d.metadata["Name"].lower().replace("_", "-"), d.version)
    for d in importlib.metadata.distributions()
)
print(json.dumps({
    "origin": str(origin),
    "version": codology.__version__,
    "declarations": hasattr(declarations, "__all__"),
    "inventory": observed,
}, sort_keys=True))
"""


def sha256_file(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def record(
    cases: list[dict[str, object]],
    name: str,
    status: str,
    expected: str,
    detail: object,
) -> None:
    cases.append({"case": name, "status": status, "expected": expected, "detail": detail})
    print(f"{status} {name}: {detail}", flush=True)


def tail(text: str, lines: int = 6) -> str:
    kept = [line for line in text.strip().splitlines() if line.strip()]
    return " | ".join(kept[-lines:])[:600]


def run_cmd(
    argv: list[str],
    cwd: Path,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def extract_exact_source(destination: Path) -> Path:
    completed = subprocess.run(
        ["git", "archive", REVISION],
        cwd=REPO,
        capture_output=True,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError("git archive failed: " + completed.stderr.decode("utf-8", "replace"))
    destination.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(completed.stdout), mode="r:") as archive:
        archive.extractall(destination, filter="data")
    return destination


def check_command(
    cases: list[dict[str, object]],
    name: str,
    argv: list[str],
    cwd: Path,
    expect_exit: int = 0,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    done = run_cmd(argv, cwd, env=env)
    ok = done.returncode == expect_exit
    record(
        cases,
        name,
        "PASS" if ok else "FAIL",
        f"exit {expect_exit}",
        {
            "exit": done.returncode,
            "tail": tail(done.stdout + "\n" + done.stderr),
        },
    )
    return done


def main() -> int:
    sys.path.insert(0, str(REPO / "tests"))
    from candidate_provision_support import build_root_wheel  # noqa: E402

    from codology.artifacts.build import digest_path  # noqa: E402
    from codology.artifacts.candidate import (  # noqa: E402
        CandidateAdmissionError,
        CandidatePins,
        WheelPin,
        admit_candidate,
    )
    from codology.artifacts.candidate_install import install_candidate  # noqa: E402
    from codology.artifacts.channel import ArtifactRef  # noqa: E402
    from codology.artifacts.wheels import parse_wheel_filename  # noqa: E402

    cases: list[dict[str, object]] = []
    manifest: dict[str, object] = {
        "task": "S40-T04",
        "attempt": "S40-T04-A1",
        "mode": "prep-only local runs; no remote CI executed",
        "revision": REVISION,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "remote_run": False,
    }
    if SCRATCH.exists():
        shutil.rmtree(SCRATCH)
    SCRATCH.mkdir(parents=True)
    try:
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=REPO,
            capture_output=True,
            text=True,
            check=False,
        )
        identity_ok = (
            head.stdout.strip() == REVISION
            and sys.version_info[:2] == (3, 13)
            and platform.system() == "Windows"
        )
        record(
            cases,
            "exact-candidate-identity",
            "PASS" if identity_ok else "FAIL",
            f"HEAD={REVISION} on Windows/Python 3.13",
            {
                "head": head.stdout.strip(),
                "python": platform.python_version(),
                "platform": platform.platform(),
            },
        )

        # --- exact-candidate install lane ([host], S38-T01 machinery) ---
        source = extract_exact_source(SCRATCH / "source")
        build_inputs = {
            "pyproject.toml": sha256_file(source / "pyproject.toml"),
            "uv.lock": sha256_file(source / "uv.lock"),
            "src/codology/__init__.py": sha256_file(source / "src/codology/__init__.py"),
        }
        (source / "src" / "codology" / "__init__.py").read_text(encoding="utf-8")
        wheel_a_path, wheel_a = build_root_wheel(
            source,
            SCRATCH / "build-a",
            revision=REVISION,
            roots=list(ROOTS),
            extras=list(EXTRAS),
            repo_root=REPO,
        )
        _wheel_b_path, wheel_b = build_root_wheel(
            source,
            SCRATCH / "build-b",
            revision=REVISION,
            roots=list(ROOTS),
            extras=list(EXTRAS),
            repo_root=REPO,
        )
        identical = wheel_a.digest == wheel_b.digest
        record(
            cases,
            "install-exact-build-twice",
            "PASS" if identical else "FAIL",
            "two offline builds of the exact revision agree",
            {
                "build_inputs": build_inputs,
                "wheel": wheel_a.digest,
                "wheel_files": len(wheel_a.files),
                "matches_t03_recorded_digest": wheel_a.digest == T03_WHEEL_DIGEST,
            },
        )
        manifest["wheel"] = {
            "filename": wheel_a_path.name,
            "digest": wheel_a.digest,
            "files": len(wheel_a.files),
        }
        manifest["closure"] = [
            {"name": i.name, "version": i.version, "kind": i.kind, "digest": i.digest}
            for i in wheel_a.closure
        ]

        wheelhouse = SCRATCH / "wheelhouse"
        wheelhouse.mkdir()
        shutil.copy2(wheel_a_path, wheelhouse / wheel_a_path.name)
        pins: list[WheelPin] = [
            WheelPin("codology", EXPECTED_VERSION, "package", wheel_a_path.name, wheel_a.digest)
        ]
        for component in wheel_a.closure:
            match: Path | None = None
            for candidate in sorted(SHARED_WHEELHOUSE.glob("*.whl")):
                parsed = parse_wheel_filename(candidate.name)
                if (
                    parsed.name == component.name
                    and parsed.version == component.version
                    and digest_path(candidate) == component.digest
                ):
                    match = candidate
                    break
            if match is None:
                raise RuntimeError(f"no lock-matching wheelhouse wheel for {component.name}")
            shutil.copy2(match, wheelhouse / match.name)
            pins.append(
                WheelPin(
                    component.name,
                    component.version,
                    component.kind,
                    match.name,
                    component.digest,
                )
            )
        candidate_pins = CandidatePins(
            ref=ArtifactRef("wheel", "codology", EXPECTED_VERSION),
            revision=REVISION,
            provenance=wheel_a,
            wheels=tuple(pins),
        )
        admission = admit_candidate(
            candidate_pins,
            wheelhouse=wheelhouse,
            destination=SCRATCH / "admission",
            lock_path=source / "uv.lock",
            roots=list(ROOTS),
            extras=list(EXTRAS),
        )
        consumer = SCRATCH / "consumer"
        consumer.mkdir()
        installed = install_candidate(
            admission,
            environment=SCRATCH / "env",
            working_directory=consumer,
        )
        expected_inventory = sorted(
            [(i.name.lower().replace("_", "-"), i.version) for i in admission.inventory]
        )
        env = dict(os.environ)
        for key in ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "VIRTUAL_ENV"):
            env.pop(key, None)
        env["PYTHONNOUSERSITE"] = "1"
        smoke = run_cmd([str(installed.python), "-I", "-c", _CHILD_SMOKE], consumer, env=env)
        smoke_ok = False
        smoke_detail: object = tail(smoke.stderr)
        if smoke.returncode == 0:
            observed = json.loads(smoke.stdout)
            origin = Path(observed["origin"]).resolve()
            site_ok = "site-packages" in origin.parts and origin.is_relative_to(
                (SCRATCH / "env").resolve()
            )
            smoke_ok = bool(
                site_ok
                and observed["version"] == EXPECTED_VERSION
                and observed["declarations"]
                and [tuple(i) for i in observed["inventory"]] == expected_inventory
            )
            smoke_detail = {
                "origin_in_env_site_packages": site_ok,
                "version": observed["version"],
                "inventory": observed["inventory"],
            }
        record(
            cases,
            "install-exact-admit-clean-host",
            "PASS" if smoke_ok else "FAIL",
            "admit [host] 5 wheels, clean-install, child -I origin in env",
            smoke_detail,
        )

        bad_house = SCRATCH / "wheelhouse-bad"
        bad_house.mkdir()
        for path in wheelhouse.iterdir():
            shutil.copy2(path, bad_house / path.name)
        bad_root = bad_house / wheel_a_path.name
        raw = bytearray(bad_root.read_bytes())
        raw[len(raw) // 2] ^= 0xFF
        bad_root.write_bytes(bytes(raw))
        bad_destination = SCRATCH / "admission-bad"
        admit_refused = False
        try:
            admit_candidate(
                candidate_pins,
                wheelhouse=bad_house,
                destination=bad_destination,
                lock_path=source / "uv.lock",
                roots=list(ROOTS),
                extras=list(EXTRAS),
            )
        except CandidateAdmissionError:
            admit_refused = True
        record(
            cases,
            "install-exact-tamper-refused",
            "PASS" if admit_refused and not bad_destination.exists() else "FAIL",
            "tampered wheel refused before destination created",
            {"destination_created": bad_destination.exists()},
        )

        # --- S36 regression checks (regression.yml steps, local Windows) ---
        check_command(
            cases,
            "s36-ruff-check-scoped",
            [
                "uv",
                "run",
                "--locked",
                "ruff",
                "check",
                "src/codology/adapters/sqlite",
                "src/codology/actions",
                "tests/test_query.py",
                "tests/test_transaction.py",
            ],
            REPO,
        )
        check_command(
            cases,
            "s36-ruff-format-scoped",
            [
                "uv",
                "run",
                "--locked",
                "ruff",
                "format",
                "--check",
                "src/codology/adapters/sqlite",
                "src/codology/actions",
                "tests/test_query.py",
                "tests/test_transaction.py",
            ],
            REPO,
        )
        check_command(
            cases,
            "s36-pyright-scoped",
            [
                "uv",
                "run",
                "--locked",
                "pyright",
                "src/codology/adapters/sqlite/migration_plan.py",
                "src/codology/adapters/sqlite/link_routes.py",
                "src/codology/adapters/sqlite/provider.py",
                "src/codology/actions/engine.py",
                "tests/test_query.py",
                "tests/test_transaction.py",
            ],
            REPO,
        )
        check_command(
            cases,
            "s36-tier-selector-check",
            [sys.executable, "tests/run_tiers.py", "--check"],
            REPO,
        )
        for lane in ("fast", "scoped", "import-boundary", "conformance-subset"):
            check_command(
                cases,
                f"s36-lane-{lane}",
                [sys.executable, "tests/run_tiers.py", "--lane", lane],
                REPO,
            )

        # --- S38 spot-checks -------------------------------------------------
        check_command(
            cases,
            "s38-admission-engine-spotcheck",
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                "tests/test_candidate_install.py",
                "tests/test_candidate_admission.py",
            ],
            REPO,
        )
        check_command(
            cases,
            "s38-admission-consumer-spotcheck",
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                "tests/test_installed_consumer_candidate.py",
            ],
            REPO,
        )

        exit_dir = SCRATCH / "exit-contract"
        exit_dir.mkdir()
        base_env = dict(os.environ)
        base_env.pop("CODOLOGY_T02_RUNNER_CREDENTIAL", None)
        blocked_report = exit_dir / "blocked.json"
        blocked_run = check_command(
            cases,
            "s38-exit-blocked-missing-credential",
            [sys.executable, str(RUNNER), "--report", str(blocked_report)],
            REPO,
            expect_exit=2,
            env=base_env,
        )
        lab_env = dict(base_env)
        lab_env["CODOLOGY_T02_RUNNER_CREDENTIAL"] = secrets.token_urlsafe(24)
        pass_report = exit_dir / "pass.json"
        check_command(
            cases,
            "s38-exit-pass",
            [sys.executable, str(RUNNER), "--report", str(pass_report)],
            REPO,
            expect_exit=0,
            env=lab_env,
        )
        fail_report = exit_dir / "fail.json"
        check_command(
            cases,
            "s38-exit-fail-wrong-omp-pin",
            [
                sys.executable,
                str(RUNNER),
                "--report",
                str(fail_report),
                "--expect-omp",
                "omp/0.0.0-wrong",
            ],
            REPO,
            expect_exit=1,
            env=lab_env,
        )
        del blocked_run
        manifest["exit_contract_reports"] = {
            name: {
                "verdict": json.loads(path.read_text(encoding="utf-8")).get("verdict")
                if path.exists()
                else None,
                "teardown": json.loads(path.read_text(encoding="utf-8")).get("teardown")
                if path.exists()
                else None,
            }
            for name, path in (
                ("blocked", blocked_report),
                ("pass", pass_report),
                ("fail", fail_report),
            )
        }

        # --- lanes with no local evidence: BLOCKED, never inferred --------
        postgres_binaries = {name: shutil.which(name) for name in ("psql", "postgres", "pg_ctl")}
        psycopg_wheels = sorted(
            p.name for p in SHARED_WHEELHOUSE.glob("*.whl") if "psycopg" in p.name.lower()
        )
        tiers = json.loads((REPO / "tests" / "test_tiers.json").read_text(encoding="utf-8"))
        tier_lanes = sorted(tiers["lanes"])
        record(
            cases,
            "lane-ubuntu-remote-reg",
            "BLOCKED",
            "BLOCKED (no remote run in this attempt)",
            "regression.yml/proof.yml target ubuntu-latest but were never run "
            "remotely in S36 evidence and this prep attempt must not run remote "
            "CI (OD-M6-01 unapproved); the local Windows lane above does not "
            "substitute for the ubuntu-remote lane",
        )
        record(
            cases,
            "lane-postgres-backend",
            "BLOCKED",
            "BLOCKED (no exact-candidate postgres lane)",
            {
                "postgres_binaries_on_path": postgres_binaries,
                "tier_lanes": tier_lanes,
                "note": "no versioned tier lane or workflow job runs PostgreSQL "
                "on the exact candidate; T01 matrix G3 keeps PostgreSQL "
                "NOT EVALUATED; historical sprint-11 lab is not inherited",
            },
        )
        record(
            cases,
            "lane-postgres-extra-install",
            "BLOCKED",
            "BLOCKED (no [postgres] closure evidence)",
            {
                "psycopg_wheels_in_shared_wheelhouse": psycopg_wheels,
                "shared_wheelhouse": sorted(p.name for p in SHARED_WHEELHOUSE.glob("*.whl")),
                "note": "only the [host] closure wheels are present locally; "
                "no exact-candidate [postgres] admission/install lane was run",
            },
        )
        record(
            cases,
            "lane-other-platforms",
            "BLOCKED",
            "BLOCKED (not evaluated)",
            "macOS any-Python, Python 3.12 (below declared >=3.13 floor), "
            "Python 3.14+, and non-SQLite/PostgreSQL backends have no lane in "
            "the T01 matrix beyond NOT EVALUATED rows; nothing is inferred "
            "from the Windows/Python 3.13 lanes",
        )
    except Exception as exc:  # noqa: BLE001 - evidence script records verbatim
        record(cases, "fatal", "FAIL", "no fatal error", f"{type(exc).__name__}: {exc}")
    finally:
        shutil.rmtree(SCRATCH, ignore_errors=True)
        manifest["teardown"] = "removed"
        manifest["cases"] = cases
        MANIFEST_PATH.write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    runnable = [c for c in cases if c["status"] in ("PASS", "FAIL")]
    blocked = [c for c in cases if c["status"] == "BLOCKED"]
    passed = all(c["status"] == "PASS" for c in runnable) and len(blocked) == 4
    print(
        f"{'PASS' if passed else 'FAIL'} overall: "
        f"{sum(c['status'] == 'PASS' for c in cases)}/{len(cases)} PASS, "
        f"{len(blocked)} BLOCKED (expected), "
        f"{sum(c['status'] == 'FAIL' for c in cases)} FAIL"
    )
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
