"""Installed-candidate evidence for the exact-Loan journey slice.

One non-editable ``[host]`` candidate is provisioned offline from the reviewed
revision, admitted and installed once, then driven by a staged runner in fresh
child processes on both SQLite layouts (standard and FIELD-remapped). The
child creates one real draft ``Loan`` and lends it through ``LendBook``; the
parent freezes an independent manifest (loan FKs, rows, revisions, registry,
read set, typed set, Function value, ledger) from its own literal physical
maps and cross-checks every phase through fresh read-only connections.
Rollback (second-write constraint, field-write revoked at commit) and drift
(schema drift after proof, deleted registry record) vectors must leave the
observed business state unchanged. No checkout is on a child's import path,
and no child output is trusted as its own oracle.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import sqlite3
import subprocess
import uuid
from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import cast

import pytest
from loan_candidate_inputs import (
    APP_FILES,
    CONFIG_NAME,
    EXPECTED_REVISION,
    EXPECTED_ROOT_DIGEST,
    EXTRAS,
    ROLE_FILES,
    ROOTS,
    LoanCandidateInputError,
    load,
    provision,
)
from loan_candidate_observer import (
    BOOK_IDENTITY,
    CANARY_TENANT,
    CREATED_BOOK,
    CREATED_LOAN,
    DRAFT_ROW,
    LENT_ROW,
    LOAN_IDENTITY,
    MEMBER_IDENTITY,
    RETIRE_LOAN_ROW,
    SCOPE,
    TENANT,
    assert_loan_graph,
    book_row,
    database_path,
    function_expected,
    ledger_row,
    loan_manifest,
    loan_row,
    observe,
    registry_state,
    route_targets,
    typed_loans,
)

from codology.artifacts.candidate import PACKAGE, admit_candidate
from codology.artifacts.candidate_install import CandidateInstallError, install_candidate

_REPO = Path(__file__).resolve().parents[1]
_RUNNER = Path(__file__).with_name("loan_candidate_runner.py")
_DEPENDENCY_WHEELHOUSE = Path(
    os.environ.get(
        "CODOLOGY_LOAN_DEPENDENCY_WHEELHOUSE",
        str(_REPO / ".tmp" / "sprint-20-t01-inputs" / "wheelhouse"),
    )
)
_REPORT_ENV = "CODOLOGY_LOAN_REPORT"
_CLEAN_ENV_KEYS = ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "VIRTUAL_ENV")
_EXPECTED_INVENTORY = (
    ("argon2-cffi", "25.1.0"),
    ("argon2-cffi-bindings", "26.2.0"),
    ("cffi", "2.1.1"),
    ("codology", "0.1.0"),
    ("pycparser", "3.12"),
)
_LAYOUTS = ("standard", "field-remapped")
_VECTORS = ("journey", "denial", "rollback", "drift")

_REPORT: dict[str, object] = {"context": {}, "cases": [], "damages": []}


@pytest.fixture(scope="session")
def provisioned() -> Iterator[Path]:
    if not _DEPENDENCY_WHEELHOUSE.is_dir():
        pytest.skip(f"local dependency wheelhouse not provisioned: {_DEPENDENCY_WHEELHOUSE}")
    root = _REPO / ".tmp" / f"loan-candidate-inputs-{uuid.uuid4().hex[:10]}"
    try:
        provision(root, _REPO, _DEPENDENCY_WHEELHOUSE)
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture(scope="session")
def installed(provisioned: Path) -> Iterator[tuple[Path, Path]]:
    """Admit and install the one candidate in a copy; keep provisioned pristine."""
    root = _REPO / ".tmp" / f"loan-candidate-installed-{uuid.uuid4().hex[:10]}"
    shutil.copytree(provisioned, root)
    try:
        inputs = load(root)
        admitted = admit_candidate(
            inputs.candidate,
            wheelhouse=inputs.wheelhouse,
            destination=root / "admitted",
            lock_path=root / "uv.lock",
            roots=list(inputs.roots),
            extras=list(inputs.extras),
        )
        environment = install_candidate(
            admitted,
            environment=root / "environment",
            working_directory=inputs.app,
        )
        shutil.copy2(_RUNNER, inputs.app / "loan_runner.py")
        shutil.copy2(
            Path(__file__).with_name("key_lifecycle_support.py"),
            inputs.app / "key_lifecycle_support.py",
        )
        yield inputs.app, environment.python
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture(scope="session")
def report() -> Iterator[dict[str, object]]:
    yield _REPORT
    destination = os.environ.get(_REPORT_ENV)
    if destination:
        path = Path(destination)
        path.parent.mkdir(parents=True, exist_ok=True)
        cases = cast(list[dict[str, object]], _REPORT["cases"])
        evaluated = {(str(c["vector"]), str(c["layout"])) for c in cases}
        complete = {(v, layout) for v in _VECTORS for layout in _LAYOUTS}
        verdict = "PASS" if evaluated == complete else "PARTIAL"
        document = {**_REPORT, "verdict": verdict, "missing": sorted(complete - evaluated)}
        path.write_text(
            json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )


@pytest.fixture()
def inputs_root(provisioned: Path) -> Iterator[Path]:
    root = _REPO / ".tmp" / f"loan-candidate-case-{uuid.uuid4().hex[:10]}"
    shutil.copytree(provisioned, root)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


@contextmanager
def _vector_root(vector: str, layout: str) -> Generator[Path]:
    root = _REPO / ".tmp" / f"loan-{vector}-{layout}-{uuid.uuid4().hex[:10]}"
    root.mkdir(parents=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _clean_environment() -> dict[str, str]:
    environment = os.environ.copy()
    for key in _CLEAN_ENV_KEYS:
        environment.pop(key, None)
    environment["PYTHONNOUSERSITE"] = "1"
    return environment


def _child(
    installed: tuple[Path, Path], layout: str, vector: str, phase: str, root: Path
) -> dict[str, object]:
    app, python = installed
    completed = subprocess.run(
        [
            str(python),
            "-I",
            str(app / "loan_runner.py"),
            "--layout",
            layout,
            "--vector",
            vector,
            "--phase",
            phase,
            "--root",
            str(root),
        ],
        capture_output=True,
        text=True,
        check=False,
        cwd=app,
        env=_clean_environment(),
    )
    if completed.returncode != 0:
        raise AssertionError(
            f"installed child failed ({completed.returncode}): {completed.stderr.strip()[-2000:]}"
        )
    return cast(dict[str, object], json.loads(completed.stdout.strip().splitlines()[-1]))


def _record(vector: str, layout: str, expected: object, observed: object) -> None:
    cast(list[dict[str, object]], _REPORT["cases"]).append(
        {"vector": vector, "layout": layout, "expected": expected, "observed": observed}
    )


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


def test_trusted_inputs_pin_loan_app_and_candidate(
    inputs_root: Path, report: dict[str, object]
) -> None:
    inputs = load(inputs_root)
    assert inputs.revision == EXPECTED_REVISION
    assert inputs.extras == EXTRAS
    assert inputs.roots == ROOTS
    assert tuple(path for path, _ in inputs.app_files) == APP_FILES
    assert dict(inputs.role_digests) == {
        role: next(digest for path, digest in inputs.app_files if path == source)
        for role, source in ROLE_FILES.items()
    }
    assert inputs.fixture_digest == dict(inputs.role_digests)["fixture"]
    assert inputs.wheelhouse.is_relative_to(inputs_root)
    assert inputs.app.is_relative_to(inputs_root)
    package = [wheel for wheel in inputs.candidate.wheels if wheel.kind == PACKAGE]
    assert len(package) == 1 and package[0].digest == EXPECTED_ROOT_DIGEST
    snapshot = json.loads(
        (_REPO / "tests" / "installed_loan_app_snapshot.json").read_text(encoding="utf-8")
    )
    pinned = {item["path"]: item["digest"] for item in snapshot["files"]}
    assert dict(inputs.app_files) == pinned
    report["context"] = {
        "revision": EXPECTED_REVISION,
        "root_wheel_digest": EXPECTED_ROOT_DIGEST,
        "extras": list(EXTRAS),
        "inventory": [
            {"kind": w.kind, "name": w.name, "version": w.version, "digest": w.digest}
            for w in inputs.candidate.wheels
        ],
        "app_role_pins": dict(inputs.role_digests),
        "runner_sha256": "sha256:" + hashlib.sha256(_RUNNER.read_bytes()).hexdigest(),
        "vectors": list(_VECTORS),
        "layouts": list(_LAYOUTS),
        "environment": {"python": platform.python_version(), "sqlite": sqlite3.sqlite_version},
        "limits": (
            "One pinned non-editable [host] candidate, byte-pinned staged application and "
            "synthetic lab SQLite files only; one install reused for both layouts; no index, "
            "ambient service or credential."
        ),
    }


def test_installed_child_origin_and_inventory(
    installed: tuple[Path, Path], provisioned: Path
) -> None:
    inputs = load(provisioned)
    observation = _child(installed, "standard", "probe", "setup", provisioned / "probe-root")
    assert observation["installed_from_site_packages"] is True
    assert [tuple(item) for item in cast(list[list[str]], observation["inventory"])] == list(
        _EXPECTED_INVENTORY
    )
    assert observation["app_modules_from_stage"] is True
    assert observation["loan_write_sha256"] == dict(inputs.role_digests)["loan_write"]
    assert observation["checkout_leaks"] == []


def _edit_config(root: Path, change: Callable[[dict[str, object]], None]) -> None:
    path = root / CONFIG_NAME
    document = cast(dict[str, object], json.loads(path.read_text(encoding="utf-8")))
    change(document)
    path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _wheels(document: dict[str, object]) -> list[dict[str, object]]:
    return cast(list[dict[str, object]], cast(dict[str, object], document["candidate"])["wheels"])


def _tamper_wheel(root: Path, predicate: Callable[[dict[str, object]], bool]) -> None:
    document = cast(dict[str, object], json.loads((root / CONFIG_NAME).read_text(encoding="utf-8")))
    pin = next(item for item in _wheels(document) if predicate(item))
    path = root / "wheelhouse" / str(pin["filename"])
    path.write_bytes(path.read_bytes() + b"tamper")


def _drift_app_file(root: Path, role: str) -> None:
    path = root / "app" / Path(*ROLE_FILES[role].split("/"))
    path.write_bytes(path.read_bytes() + b"# drift\n")


def _drift_lock(root: Path) -> None:
    (root / "uv.lock").write_bytes((root / "uv.lock").read_bytes() + b"# drift\n")


def _set_role(document: dict[str, object], role: str) -> None:
    cast(dict[str, str], cast(dict[str, object], document["app"])["roles"])[role] = (
        "sha256:" + "0" * 64
    )


def _wrong_provenance(document: dict[str, object]) -> None:
    candidate = cast(dict[str, object], document["candidate"])
    cast(dict[str, object], candidate["provenance"])["digest"] = "sha256:" + "0" * 64


_DAMAGE_CASES: tuple[tuple[str, str, str, str], ...] = (
    ("changed_loan_write", "app", "loan_write", "app_digest_mismatch"),
    ("changed_consumer", "app", "consumer", "app_digest_mismatch"),
    ("wrong_loan_write_pin", "role", "loan_write", "role_digest_mismatch"),
    ("changed_root_wheel", "wheel", "PACKAGE", "candidate_wheel_digest_mismatch"),
    ("changed_dependency", "wheel", "cffi", "candidate_wheel_digest_mismatch"),
    ("wrong_wheel_hash", "wheel_hash", "", "candidate_wheel_digest_mismatch"),
    ("wrong_revision", "revision", "", "wrong_revision"),
    ("wrong_extras", "extras", "", "wrong_extras"),
    ("wrong_lock_digest", "lock", "", "lock_digest_mismatch"),
    ("wrong_provenance", "provenance", "", "candidate_provenance_mismatch"),
)


def _break_input(root: Path, kind: str, argument: str) -> None:
    zero = "sha256:" + "0" * 64
    if kind == "app":
        _drift_app_file(root, argument)
    elif kind == "role":
        _edit_config(root, lambda d: _set_role(d, argument))
    elif kind == "wheel":
        _tamper_wheel(
            root,
            lambda i: i["kind"] == PACKAGE if argument == "PACKAGE" else i["name"] == argument,
        )
    elif kind == "wheel_hash":
        _edit_config(root, lambda d: _wheels(d)[-1].__setitem__("digest", zero))
    elif kind == "revision":
        _edit_config(root, lambda d: d.__setitem__("revision", "not-the-reviewed-revision"))
    elif kind == "extras":
        _edit_config(root, lambda d: d.__setitem__("extras", ["host", "postgres"]))
    elif kind == "lock":
        _drift_lock(root)
    else:
        _edit_config(root, _wrong_provenance)


@pytest.mark.parametrize("damage", [case[0] for case in _DAMAGE_CASES])
def test_bad_input_is_refused_before_lane_opens(
    inputs_root: Path, damage: str, report: dict[str, object]
) -> None:
    _name, kind, argument, reason = next(c for c in _DAMAGE_CASES if c[0] == damage)
    _break_input(inputs_root, kind, argument)
    with pytest.raises(LoanCandidateInputError) as caught:
        load(inputs_root)
    assert caught.value.reason == reason
    assert not (inputs_root / "admitted").exists()
    assert not (inputs_root / "environment").exists()
    cast(list[dict[str, object]], report["damages"]).append({"case": damage, "reason": reason})


def test_wheel_changed_after_admission_is_refused_at_install(inputs_root: Path) -> None:
    inputs = load(inputs_root)
    admitted = admit_candidate(
        inputs.candidate,
        wheelhouse=inputs.wheelhouse,
        destination=inputs_root / "admitted",
        lock_path=inputs_root / "uv.lock",
        roots=list(inputs.roots),
        extras=list(inputs.extras),
    )
    package = next(item for item in admitted.inventory if item.name == "codology")
    package.path.write_bytes(package.path.read_bytes() + b"tamper")
    with pytest.raises(CandidateInstallError):
        install_candidate(
            admitted,
            environment=inputs_root / "environment",
            working_directory=inputs.app,
        )
    assert not (inputs_root / "environment").exists()


@pytest.mark.parametrize("layout", _LAYOUTS)
def test_create_lend_typed_traverse_function_and_retire(
    installed: tuple[Path, Path], layout: str
) -> None:
    with _vector_root("journey", layout) as root:
        setup = _child(installed, layout, "journey", "setup", root)
        assert setup == {"created": True, "lent_code": "COMMITTED"}
        database = database_path(root, layout)
        before = observe(database, layout)
        assert_loan_graph(before, layout)
        assert loan_row(before, CREATED_LOAN) == LENT_ROW
        assert registry_state(before, LOAN_IDENTITY, TENANT, CREATED_LOAN) == "active"
        assert registry_state(before, BOOK_IDENTITY, CANARY_TENANT, CREATED_BOOK) == "active"
        assert before.ledger == (ledger_row("journey-lend-1"),)
        assert before.outbox == ()
        assert loan_row(before, "L-4") == (
            TENANT,
            "L-4",
            SCOPE,
            "loan-open" if layout == "standard" else "loan-open-v2",
            "DRAFT",
            1,
            "M-1",
            None,
        )
        manifest = loan_manifest(before, layout, "journey-lend-1")
        assert manifest["read_set"] == ["B-2", "B-1", "B-3"]

        readback = _child(installed, layout, "journey", "readback", root)
        assert readback["walk_keys"] == manifest["read_set"]
        assert readback["walk_counts"] == [3, 3, 3]
        assert readback["discovery_keys"] == manifest["read_set"]
        assert readback["loan_source_keys"] == manifest["read_set"]
        assert readback["typed_loan_keys"] == manifest["typed_loans"]
        assert readback["typed_count"] == len(cast(list[object], manifest["typed_loans"]))
        assert readback["function"] == manifest["function"]
        canary_row = book_row(before, CREATED_BOOK)
        assert canary_row is not None
        b3_row = book_row(before, CREATED_BOOK, TENANT)
        assert b3_row is not None
        assert readback["resolved"] == {
            "key": CREATED_BOOK,
            "fields": {"label": b3_row[3], "rank": b3_row[4]},
        }
        assert observe(database, layout).digest == before.digest

        retired_loan = frozenset({(LOAN_IDENTITY, CREATED_LOAN)})
        retired_final = frozenset(
            {
                (LOAN_IDENTITY, CREATED_LOAN),
                (LOAN_IDENTITY, "L-1"),
                (BOOK_IDENTITY, "B-1"),
            }
        )
        expected_after_loan = {
            "keys": route_targets(before, retired_loan),
            "typed": typed_loans(before, retired_loan),
            "function": function_expected(before, retired_loan),
        }
        expected_final = {
            "keys": route_targets(before, retired_final),
            "typed": typed_loans(before, retired_final),
            "function": function_expected(before, retired_final),
        }
        assert expected_after_loan["keys"] == ["B-2", "B-1"]
        assert expected_final["keys"] == ["B-2"]

        retired = _child(installed, layout, "journey", "retire", root)
        assert retired["continuation_keys"] == ["B-1"]
        assert retired["continuation_count"] == 2
        assert retired["continuation_has_cursor"] is False
        assert retired["after_loan_keys"] == expected_after_loan["keys"]
        assert retired["after_loan_counts"] == [2, 2]
        assert retired["loan_source_after_keys"] == expected_after_loan["keys"]
        assert retired["typed_after_keys"] == expected_after_loan["typed"]
        assert retired["function_after_loan"] == expected_after_loan["function"]
        assert retired["b3_handle_refused"] is True
        assert retired["continued_keys"] == ["B-1"]
        assert retired["continued_count"] == 2
        assert retired["alternate_keys"] == ["B-2", "B-1"]
        assert retired["final_keys"] == expected_final["keys"]
        assert retired["final_counts"] == [1]
        assert retired["function_final"] == expected_final["function"]
        assert retired["b1_handle_refused"] is True

        after_retire = observe(database, layout)
        assert_loan_graph(after_retire, layout)
        assert loan_row(after_retire, CREATED_LOAN) == RETIRE_LOAN_ROW
        assert registry_state(after_retire, LOAN_IDENTITY, TENANT, CREATED_LOAN) == "retired"
        assert registry_state(after_retire, LOAN_IDENTITY, TENANT, "L-1") == "retired"
        assert registry_state(after_retire, BOOK_IDENTITY, TENANT, "B-1") == "retired"
        b1_row = book_row(after_retire, "B-1")
        assert b1_row is not None and b1_row[5] == 2
        l2_row = loan_row(after_retire, "L-2")
        assert l2_row is not None and l2_row[7] == "B-1"
        assert after_retire.ledger == (ledger_row("journey-lend-1"),)
        assert after_retire.outbox == ()

        fresh = _child(installed, layout, "journey", "fresh", root)
        assert fresh["walk_keys"] == expected_final["keys"]
        assert fresh["walk_counts"] == [1]
        assert fresh["typed_loan_keys"] == expected_final["typed"]
        assert fresh["function"] == expected_final["function"]
        assert observe(database, layout).digest == after_retire.digest
        _record(
            "journey",
            layout,
            manifest,
            {
                "readback": readback,
                "retire": retired,
                "fresh": fresh,
                "oracle_digest_after_retire": after_retire.digest,
            },
        )


@pytest.mark.parametrize("layout", _LAYOUTS)
def test_denial_vectors_write_nothing_but_the_named_retire(
    installed: tuple[Path, Path], layout: str
) -> None:
    with _vector_root("denial", layout) as root:
        _child(installed, layout, "denial", "setup", root)
        database = database_path(root, layout)
        baseline = observe(database, layout)
        assert_loan_graph(baseline, layout)
        assert baseline.ledger == ()
        assert baseline.outbox == ()

        attempt = _child(installed, layout, "denial", "attempt", root)
        assert attempt == {
            "reader_refused": True,
            "wrong_scope_refused": True,
            "wrong_tenant_refused": True,
            "missing_member_refused": True,
            "inactive_member_refused": True,
        }
        after = observe(database, layout)
        assert_loan_graph(after, layout)
        assert after.loans == baseline.loans
        assert after.books == baseline.books
        assert after.ledger == baseline.ledger == ()
        assert after.outbox == baseline.outbox == ()
        assert loan_row(after, CREATED_LOAN) is None
        assert registry_state(after, LOAN_IDENTITY, TENANT, CREATED_LOAN) is None
        assert registry_state(after, MEMBER_IDENTITY, TENANT, "M-2") == "retired"
        member_row = next(row for row in after.members if row[1] == "M-2")
        assert member_row[4] == 2
        _record(
            "denial",
            layout,
            {"baseline_digest": baseline.digest, "attempt": attempt},
            {"oracle_digest": after.digest, "loans_unchanged": after.loans == baseline.loans},
        )


@pytest.mark.parametrize("layout", _LAYOUTS)
def test_rollback_vectors_leave_baseline_bytes_unchanged(
    installed: tuple[Path, Path], layout: str
) -> None:
    with _vector_root("rollback", layout) as root:
        setup = _child(installed, layout, "rollback", "setup", root)
        assert setup == {"created": True, "trigger_installed": True}
        database = database_path(root, layout)
        baseline = observe(database, layout)
        assert_loan_graph(baseline, layout)
        assert "loan_create_sabotage" in baseline.triggers
        assert loan_row(baseline, CREATED_LOAN) == DRAFT_ROW
        assert baseline.ledger == ()
        assert baseline.outbox == ()

        attempt = _child(installed, layout, "rollback", "attempt", root)
        assert attempt == {"create_refused": True, "lend_code": "DENIED"}
        after = observe(database, layout)
        assert after.digest == baseline.digest
        assert loan_row(after, "L-10") is None
        assert registry_state(after, LOAN_IDENTITY, TENANT, "L-10") is None
        assert loan_row(after, CREATED_LOAN) == DRAFT_ROW
        assert_loan_graph(after, layout)
        _record(
            "rollback",
            layout,
            {"baseline_digest": baseline.digest, "trigger": "loan_create_sabotage"},
            {"attempt": attempt, "oracle_digest": after.digest},
        )


@pytest.mark.parametrize("layout", _LAYOUTS)
def test_drift_vectors_refuse_wholesale_and_keep_rows(
    installed: tuple[Path, Path], layout: str
) -> None:
    with _vector_root("drift", layout) as root:
        setup = _child(installed, layout, "drift", "setup", root)
        assert setup == {"created": True, "lent_code": "COMMITTED"}
        database = database_path(root, layout)
        baseline = observe(database, layout)
        assert_loan_graph(baseline, layout)
        assert loan_row(baseline, CREATED_LOAN) == LENT_ROW
        assert baseline.ledger == (ledger_row("drift-lend-1"),)

        attempt = _child(installed, layout, "drift", "attempt", root)
        assert attempt == {
            "read_refused": True,
            "function_refused": True,
            "typed_refused": True,
            "lend_code": "REFUSED",
        }
        after = observe(database, layout)
        assert_loan_graph(after, layout)
        assert after.loans == baseline.loans
        assert after.books == baseline.books
        assert after.members == baseline.members
        assert after.ledger == baseline.ledger
        assert after.outbox == baseline.outbox
        assert set(after.registry) == set(baseline.registry) - {
            row
            for row in baseline.registry
            if row[0] == LOAN_IDENTITY and row[1] == TENANT and row[2] == "L-2"
        }
        assert loan_row(after, "L-4") is not None
        l4_row = loan_row(after, "L-4")
        assert l4_row is not None and l4_row[4] == "DRAFT" and l4_row[7] is None
        _record(
            "drift",
            layout,
            {"baseline_digest": baseline.digest, "attempt": attempt},
            {"oracle_digest": after.digest, "loans_unchanged": after.loans == baseline.loans},
        )
