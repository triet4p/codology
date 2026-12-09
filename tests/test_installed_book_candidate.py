"""Installed-candidate evidence for the exact-Book creation slice.

One non-editable ``[host]`` candidate is provisioned offline from the reviewed
revision, admitted and installed once, then driven by a staged runner in fresh
child processes on both SQLite layouts. Before any child runs the parent
freezes its expectations; afterwards it observes each database through a fresh
read-only connection with its own literal physical maps. Bad wheel, lock, app
or pin inputs are refused by the loader (or the installer) before any consumer
exists. No checkout, conformance tree or ambient dependency is on a child's
import path, and no child output is trusted as its own oracle.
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
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest
from book_candidate_inputs import (
    APP_FILES,
    CONFIG_NAME,
    EXPECTED_REVISION,
    EXPECTED_ROOT_DIGEST,
    EXTRAS,
    ROLE_FILES,
    ROOTS,
    BookCandidateInputError,
    load,
    provision,
)

from codology.artifacts.candidate import PACKAGE, admit_candidate
from codology.artifacts.candidate_install import CandidateInstallError, install_candidate

_REPO = Path(__file__).resolve().parents[1]
_RUNNER = Path(__file__).with_name("book_candidate_runner.py")
_DEPENDENCY_WHEELHOUSE = Path(
    os.environ.get(
        "CODOLOGY_BOOK_DEPENDENCY_WHEELHOUSE",
        str(_REPO / ".tmp" / "sprint-20-t01-inputs" / "wheelhouse"),
    )
)
_REPORT_ENV = "CODOLOGY_BOOK_REPORT"
_CLEAN_ENV_KEYS = ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "VIRTUAL_ENV")
_EXPECTED_INVENTORY = (
    ("argon2-cffi", "25.1.0"),
    ("argon2-cffi-bindings", "26.2.0"),
    ("cffi", "2.1.1"),
    ("codology", "0.1.0"),
    ("pycparser", "3.12"),
)
_LAYOUTS = ("standard", "field-remapped")
_VECTORS = ("default", "override", "denial", "rollback", "lifecycle")
_TENANT = "tenant-guide"
_SCOPE = "scope-guide"
_BOOK_IDENTITY = "guide.library_book"
_CREATED_ROW = (_TENANT, "B-9", _SCOPE, "manual", 0, 1)
_OVERRIDE_ROW = (_TENANT, "B-OVR", _SCOPE, "explicit", 7, 1)
_CANARY_ROWS = (
    (_TENANT, "B-outside", "scope-other", "outside", 3, 5),
    ("tenant-other", "B-other-tenant", _SCOPE, "canary", 9, 1),
)
_FULL_PAGE = {
    "keys": ["B-1", "B-9", "B-3"],
    "revisions": [1, 1, 1],
    "values": [
        {"label": "a-neighbor", "rank": 5},
        {"label": "manual", "rank": 0},
        {"label": "z-neighbor", "rank": 6},
    ],
    "count": 3,
    "has_cursor": False,
}
_NEIGHBOR_PAGE = {
    "keys": ["B-1", "B-3"],
    "revisions": [1, 1],
    "values": [
        {"label": "a-neighbor", "rank": 5},
        {"label": "z-neighbor", "rank": 6},
    ],
    "count": 2,
    "has_cursor": False,
}

# Physical maps written for this observer; never imported from the fixture
# layout records the staged writer consumes.
_PHYSICAL: dict[str, dict[str, str]] = {
    "standard": {
        "table": "library_books",
        "key": "id",
        "tenant": "tenant",
        "scope": "scope",
        "label": "label",
        "rank": "rank",
        "revision": "version",
    },
    "field-remapped": {
        "table": "library_book_record_v2",
        "key": "book_key",
        "tenant": "tenant_ref",
        "scope": "scope_ref",
        "label": "label",
        "rank": "rank_value",
        "revision": "revision_no",
    },
}

_REPORT: dict[str, object] = {"context": {}, "cases": [], "damages": []}


@dataclass(frozen=True, slots=True)
class _Observed:
    """Committed business rows and registry states from one ro observation."""

    rows: tuple[tuple[object, ...], ...]
    states: tuple[tuple[object, ...], ...]
    triggers: tuple[str, ...]
    digest: str


def _observe(database: Path, layout: str) -> _Observed:
    """Committed business rows and registry states via a fresh ro connection."""
    physical = _PHYSICAL[layout]
    uri = f"{database.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        connection.execute("PRAGMA query_only = ON")
        rows = tuple(
            tuple(row)
            for row in connection.execute(
                f'SELECT "{physical["tenant"]}", "{physical["key"]}", "{physical["scope"]}", '
                f'"{physical["label"]}", "{physical["rank"]}", "{physical["revision"]}" '
                f'FROM "{physical["table"]}" ORDER BY "{physical["tenant"]}", "{physical["key"]}"'
            ).fetchall()
        )
        states = tuple(
            tuple(row)
            for row in connection.execute(
                "SELECT definition_identity, tenant, canonical_key, state "
                "FROM codology_host_key_registry "
                "ORDER BY definition_identity, tenant, canonical_key"
            ).fetchall()
        )
        triggers = tuple(
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'trigger' ORDER BY name"
            ).fetchall()
        )
    digest = hashlib.sha256(json.dumps([rows, states], separators=(",", ":")).encode()).hexdigest()
    return _Observed(rows=rows, states=states, triggers=triggers, digest=digest)


def _state(observed: _Observed, key: str) -> str | None:
    for identity, _tenant, canonical, state in observed.states:
        if canonical == key and identity == _BOOK_IDENTITY:
            return str(state)
    return None


@pytest.fixture(scope="session")
def provisioned() -> Iterator[Path]:
    if not _DEPENDENCY_WHEELHOUSE.is_dir():
        pytest.skip(f"local dependency wheelhouse not provisioned: {_DEPENDENCY_WHEELHOUSE}")
    root = _REPO / ".tmp" / f"book-candidate-inputs-{uuid.uuid4().hex[:10]}"
    try:
        provision(root, _REPO, _DEPENDENCY_WHEELHOUSE)
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture(scope="session")
def installed(provisioned: Path) -> Iterator[tuple[Path, Path]]:
    """Admit and install the one candidate in a copy; keep provisioned pristine.

    Damage cases copy the provisioned root, so admission and installation
    outputs must never land in it.
    """
    root = _REPO / ".tmp" / f"book-candidate-installed-{uuid.uuid4().hex[:10]}"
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
        shutil.copy2(_RUNNER, inputs.app / "book_runner.py")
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
    root = _REPO / ".tmp" / f"book-candidate-case-{uuid.uuid4().hex[:10]}"
    shutil.copytree(provisioned, root)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


@contextmanager
def _vector_root(vector: str, layout: str) -> Generator[Path]:
    root = _REPO / ".tmp" / f"book-{vector}-{layout}-{uuid.uuid4().hex[:10]}"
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
            str(app / "book_runner.py"),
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


def test_trusted_inputs_pin_book_app_and_candidate(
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
        (_REPO / "tests" / "installed_book_app_snapshot.json").read_text(encoding="utf-8")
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
    assert observation["book_write_sha256"] == dict(inputs.role_digests)["book_write"]
    assert observation["checkout_leaks"] == []


def _edit_config(root: Path, change: Callable[[dict[str, object]], None]) -> None:
    path = root / CONFIG_NAME
    document = cast(dict[str, object], json.loads(path.read_text(encoding="utf-8")))
    change(document)
    path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _wheels(document: dict[str, object]) -> list[dict[str, object]]:
    candidate = cast(dict[str, object], document["candidate"])
    return cast(list[dict[str, object]], candidate["wheels"])


def _wheel_pins(root: Path) -> list[dict[str, object]]:
    document = cast(dict[str, object], json.loads((root / CONFIG_NAME).read_text(encoding="utf-8")))
    return _wheels(document)


def _app_file(root: Path, name: str) -> Path:
    return root / "app" / Path(*name.split("/"))


def _tamper_wheel(root: Path, predicate: Callable[[dict[str, object]], bool]) -> None:
    pin = next(item for item in _wheel_pins(root) if predicate(item))
    path = root / "wheelhouse" / str(pin["filename"])
    path.write_bytes(path.read_bytes() + b"tamper")


def _drift_app_file(root: Path, role: str) -> None:
    path = _app_file(root, ROLE_FILES[role])
    path.write_bytes(path.read_bytes() + b"# drift\n")


def _drift_lock(root: Path) -> None:
    path = root / "uv.lock"
    path.write_bytes(path.read_bytes() + b"# drift\n")


_DAMAGES: dict[str, tuple[Callable[[Path], None], str]] = {
    "changed_book_write": (
        lambda root: _drift_app_file(root, "book_write"),
        "app_digest_mismatch",
    ),
    "changed_consumer": (
        lambda root: _drift_app_file(root, "consumer"),
        "app_digest_mismatch",
    ),
    "wrong_book_write_pin": (
        lambda root: _edit_config(root, lambda document: _set_role(document, "book_write")),
        "role_digest_mismatch",
    ),
    "changed_root_wheel": (
        lambda root: _tamper_wheel(root, lambda item: item["kind"] == PACKAGE),
        "candidate_wheel_digest_mismatch",
    ),
    "changed_dependency": (
        lambda root: _tamper_wheel(root, lambda item: item["name"] == "cffi"),
        "candidate_wheel_digest_mismatch",
    ),
    "wrong_wheel_hash": (
        lambda root: _edit_config(
            root, lambda document: _wheels(document)[-1].__setitem__("digest", "sha256:" + "0" * 64)
        ),
        "candidate_wheel_digest_mismatch",
    ),
    "wrong_revision": (
        lambda root: _edit_config(
            root, lambda document: document.__setitem__("revision", "not-the-reviewed-revision")
        ),
        "wrong_revision",
    ),
    "wrong_extras": (
        lambda root: _edit_config(
            root, lambda document: document.__setitem__("extras", ["host", "postgres"])
        ),
        "wrong_extras",
    ),
    "wrong_lock_digest": (
        lambda root: _drift_lock(root),
        "lock_digest_mismatch",
    ),
    "wrong_provenance_digest": (
        lambda root: _edit_config(root, _wrong_provenance),
        "candidate_provenance_mismatch",
    ),
}


def _set_role(document: dict[str, object], role: str) -> None:
    roles = cast(dict[str, str], cast(dict[str, object], document["app"])["roles"])
    roles[role] = "sha256:" + "0" * 64


def _wrong_provenance(document: dict[str, object]) -> None:
    candidate = cast(dict[str, object], document["candidate"])
    provenance = cast(dict[str, object], candidate["provenance"])
    provenance["digest"] = "sha256:" + "0" * 64


@pytest.mark.parametrize("damage", sorted(_DAMAGES))
def test_bad_input_is_refused_before_lane_opens(
    inputs_root: Path, damage: str, report: dict[str, object]
) -> None:
    break_input, reason = _DAMAGES[damage]
    break_input(inputs_root)
    with pytest.raises(BookCandidateInputError) as caught:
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
def test_default_create_read_back_in_fresh_process(
    installed: tuple[Path, Path], layout: str
) -> None:
    with _vector_root("default", layout) as root:
        setup = _child(installed, layout, "default", "setup", root)
        assert setup["created_key"] == "B-9"
        before = _observe(root / "books.sqlite3", layout)
        assert _CREATED_ROW in before.rows
        assert _state(before, "B-9") == "active"
        for canary in _CANARY_ROWS:
            assert canary in before.rows

        readback = _child(installed, layout, "default", "readback", root)
        assert readback["fresh_session"] is True
        assert readback["page"] == _FULL_PAGE
        assert readback["created_permits"] is True
        after = _observe(root / "books.sqlite3", layout)
        assert after.digest == before.digest
        _record(
            "default",
            layout,
            {"created_row": list(_CREATED_ROW), "page": _FULL_PAGE},
            {"readback_page": readback["page"], "oracle_digest": after.digest},
        )


@pytest.mark.parametrize("layout", _LAYOUTS)
def test_explicit_override_create_read_back_in_fresh_process(
    installed: tuple[Path, Path], layout: str
) -> None:
    with _vector_root("override", layout) as root:
        setup = _child(installed, layout, "override", "setup", root)
        assert setup["created_key"] == "B-OVR"
        before = _observe(root / "books.sqlite3", layout)
        assert _OVERRIDE_ROW in before.rows
        assert _state(before, "B-OVR") == "active"

        readback = _child(installed, layout, "override", "readback", root)
        expected_page = {
            "keys": ["B-OVR"],
            "revisions": [1],
            "values": [{"label": "explicit", "rank": 7}],
            "count": 1,
            "has_cursor": False,
        }
        assert readback["page"] == expected_page
        assert readback["override_permits"] is True
        after = _observe(root / "books.sqlite3", layout)
        assert after.digest == before.digest
        _record(
            "override",
            layout,
            {"created_row": list(_OVERRIDE_ROW), "page": expected_page},
            {"readback_page": readback["page"], "oracle_digest": after.digest},
        )


@pytest.mark.parametrize("layout", _LAYOUTS)
def test_create_denied_at_authority_gate_without_writes(
    installed: tuple[Path, Path], layout: str
) -> None:
    with _vector_root("denial", layout) as root:
        _child(installed, layout, "denial", "setup", root)
        baseline = _observe(root / "books.sqlite3", layout)
        attempt = _child(installed, layout, "denial", "attempt", root)
        assert attempt == {
            "reader_refused": True,
            "wrong_scope_refused": True,
            "wrong_tenant_refused": True,
        }
        after = _observe(root / "books.sqlite3", layout)
        assert after.digest == baseline.digest
        assert _state(after, "B-9") is None
        assert all(row[1] != "B-9" for row in after.rows if row[0] == _TENANT)
        _record(
            "denial",
            layout,
            {"baseline_digest": baseline.digest},
            {"attempt": attempt, "oracle_digest": after.digest},
        )


@pytest.mark.parametrize("layout", _LAYOUTS)
def test_second_write_constraint_rolls_back_first_write(
    installed: tuple[Path, Path], layout: str
) -> None:
    with _vector_root("rollback", layout) as root:
        _child(installed, layout, "rollback", "setup", root)
        baseline = _observe(root / "books.sqlite3", layout)
        assert "book_create_sabotage" in baseline.triggers
        attempt = _child(installed, layout, "rollback", "attempt", root)
        assert attempt == {"admitted": True, "refused": True, "uniform": True}
        after = _observe(root / "books.sqlite3", layout)
        assert after.digest == baseline.digest
        assert _state(after, "B-9") is None
        assert all(row[1] != "B-9" for row in after.rows if row[0] == _TENANT)
        _record(
            "rollback",
            layout,
            {"baseline_digest": baseline.digest, "trigger": "book_create_sabotage"},
            {"attempt": attempt, "oracle_digest": after.digest},
        )


@pytest.mark.parametrize("layout", _LAYOUTS)
def test_create_read_retire_continue_and_fresh_process(
    installed: tuple[Path, Path], layout: str
) -> None:
    with _vector_root("lifecycle", layout) as root:
        setup = _child(installed, layout, "lifecycle", "setup", root)
        assert setup["created_key"] == "B-9"
        created = _observe(root / "books.sqlite3", layout)
        assert _CREATED_ROW in created.rows
        assert _state(created, "B-9") == "active"

        retired = _child(installed, layout, "lifecycle", "retire", root)
        assert retired["fresh_session"] is True
        assert retired["full_page"] == _FULL_PAGE
        assert retired["first_page"] == {
            "keys": ["B-1"],
            "revisions": [1],
            "values": [{"label": "a-neighbor", "rank": 5}],
            "count": 3,
            "has_cursor": True,
        }
        assert retired["restricted_refused"] is True
        assert retired["stale_retire_refused"] is True
        assert retired["still_permits_after_stale"] is True
        assert retired["continuation_page"] == {
            "keys": ["B-3"],
            "revisions": [1],
            "values": [{"label": "z-neighbor", "rank": 6}],
            "count": 2,
            "has_cursor": False,
        }
        assert retired["fresh_page"] == _NEIGHBOR_PAGE
        assert retired["retired_resolve"] == {"resolved": False, "reason": "lifecycle_refused"}
        assert retired["neighbor_resolves"] == [
            {
                "resolved": True,
                "key": "B-1",
                "revision": 1,
                "values": {"label": "a-neighbor", "rank": 5},
            },
            {
                "resolved": True,
                "key": "B-3",
                "revision": 1,
                "values": {"label": "z-neighbor", "rank": 6},
            },
        ]
        after_retire = _observe(root / "books.sqlite3", layout)
        assert (_TENANT, "B-9", _SCOPE, "manual", 0, 2) in after_retire.rows
        assert _state(after_retire, "B-9") == "retired"
        for canary in _CANARY_ROWS:
            assert canary in after_retire.rows

        fresh = _child(installed, layout, "lifecycle", "fresh", root)
        assert fresh["fresh_session"] is True
        assert fresh["page"] == _NEIGHBOR_PAGE
        after_fresh = _observe(root / "books.sqlite3", layout)
        assert after_fresh.digest == after_retire.digest
        _record(
            "lifecycle",
            layout,
            {
                "created_row": list(_CREATED_ROW),
                "retired_row": [_TENANT, "B-9", _SCOPE, "manual", 0, 2],
                "neighbor_page": _NEIGHBOR_PAGE,
            },
            {
                "retire_page": retired["fresh_page"],
                "continuation_page": retired["continuation_page"],
                "fresh_process_page": fresh["page"],
                "oracle_digest": after_fresh.digest,
            },
        )
