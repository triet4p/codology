"""Installed reference tool consumer drives the real host flow from outside.

The consumer distribution is built as its own wheel, installed
non-editable into a fresh environment outside this checkout together with
a built core wheel, and exercised by a host runner that owns the session,
the grants and the catalog. The consumer receives only the catalog
publication and a dispatcher; business outcomes are then compared against
the runner's report and an independent sqlite observer in this process.
A malformed input must be refused twice over: at the client/schema layer
without any dispatch, and again by the host when sent straight to the
catalog dispatcher bypassing the client.
"""

from __future__ import annotations

import ast
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import zipfile
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest

_REPO = Path(__file__).resolve().parents[1]
_PACKAGE = _REPO / "consumer_packages" / "host_tool_consumer"
_RUNNER = Path(__file__).with_name("external_tool_consumer_runner.py")
_TENANT = "tenant-a"
_SUBJECT = "consumer-requester"


@dataclass(frozen=True, slots=True)
class _Installed:
    root: Path
    venv: Path
    python: Path
    wheels: tuple[Path, ...]
    base: Mapping[str, object]
    pydantic_report: Mapping[str, object]


def _run(
    command: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str] | None = None,
) -> None:
    result = subprocess.run(
        list(command),
        cwd=cwd,
        env=dict(env) if env is not None else None,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise AssertionError(
            f"command failed: {command}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )


def _probe_python(installed_root: Path, python: Path, code: str) -> dict[str, object]:
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME")}
    result = subprocess.run(
        [str(python), "-c", code],
        cwd=installed_root / "app",
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    assert isinstance(payload, dict)
    return cast(dict[str, object], payload)


def _counts(database: Path) -> tuple[object, ...]:
    with sqlite3.connect(database) as connection:
        order = connection.execute(
            "SELECT status, approved_amount, version FROM purchase_orders "
            "WHERE tenant = ? AND id = 'PO-1'",
            (_TENANT,),
        ).fetchone()
        budget = connection.execute(
            "SELECT reserved, version FROM budgets WHERE tenant = ? AND id = 'B-1'",
            (_TENANT,),
        ).fetchone()
        ledger = connection.execute(
            "SELECT tenant, principal, action, request_key, status FROM request_ledger"
        ).fetchall()
    return (order, budget, ledger)


@pytest.fixture(scope="session")
def installed(tmp_path_factory: pytest.TempPathFactory) -> Iterator[_Installed]:
    uv = shutil.which("uv")
    assert uv is not None, "uv is required to build and install the wheels"
    root = tmp_path_factory.mktemp("external-consumer")
    source = root / "source" / "host_tool_consumer"
    shutil.copytree(
        _PACKAGE, source, ignore=shutil.ignore_patterns("__pycache__", "dist", "*.egg-info")
    )
    dist = root / "dist"
    dist.mkdir()
    for package_dir in (_REPO, source):
        _run([uv, "build", "--wheel", "--out-dir", str(dist), str(package_dir)], cwd=root)
    wheels = tuple(sorted(dist.glob("*.whl")))
    assert len(wheels) == 2, wheels
    venv = root / "venv"
    _run([uv, "venv", "--python", sys.executable, str(venv)], cwd=root)
    python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    _run(
        [uv, "pip", "install", "--python", str(python), "--no-deps", *[str(w) for w in wheels]],
        cwd=root,
    )
    (root / "app").mkdir()

    # The base install must not carry the integration dependency: check the
    # interpreter before the extra is installed into the same environment.
    probe = _probe_python(
        root,
        python,
        "import importlib.util, json\n"
        "print(json.dumps({'pydantic': importlib.util.find_spec('pydantic') is not None}))\n",
    )
    assert probe["pydantic"] is False

    # The host side of the runner uses the host authority stack, whose
    # password hashing is the core wheel's ``host`` extra. That is host
    # wiring, installed explicitly here; the consumer legs above needed
    # neither it nor pydantic.
    _run([uv, "pip", "install", "--python", str(python), "argon2-cffi==25.1.0"], cwd=root)

    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME")}
    # The host runner gets the checkout only for its own declarations;
    # codology and the consumer resolve from the installed wheels, and
    # the working directory stays outside the checkout.
    env["PYTHONPATH"] = str(_REPO)
    base_report_path = root / "base-report.json"
    _run(
        [
            str(python),
            str(_RUNNER),
            "--mode",
            "base",
            "--root",
            str(root / "base"),
            "--out",
            str(base_report_path),
        ],
        cwd=root / "app",
        env=env,
    )
    base = cast(dict[str, object], json.loads(base_report_path.read_text(encoding="utf-8")))

    _run(
        [uv, "pip", "install", "--python", str(python), "pydantic>=2,<3"],
        cwd=root,
    )
    pydantic_report_path = root / "pydantic-report.json"
    _run(
        [
            str(python),
            str(_RUNNER),
            "--mode",
            "pydantic",
            "--root",
            str(root / "pydantic"),
            "--out",
            str(pydantic_report_path),
        ],
        cwd=root / "app",
        env=env,
    )
    pydantic_report = cast(
        dict[str, object], json.loads(pydantic_report_path.read_text(encoding="utf-8"))
    )
    yield _Installed(
        root=root,
        venv=venv,
        python=python,
        wheels=wheels,
        base=base,
        pydantic_report=pydantic_report,
    )


def _wheel_metadata(wheel: Path) -> str:
    with zipfile.ZipFile(wheel) as archive:
        names = [name for name in archive.namelist() if name.endswith(".dist-info/METADATA")]
        assert len(names) == 1, archive.namelist()
        return archive.read(names[0]).decode("utf-8")


def _probes(report: Mapping[str, object]) -> Mapping[str, Mapping[str, object]]:
    return cast(Mapping[str, Mapping[str, object]], report["probes"])


def test_installed_client_drives_query_preview_invoke_and_replay(
    installed: _Installed,
) -> None:
    report = installed.base
    assert report["publication_names"] == [
        "host_read_query",
        "host_read_resolve",
        "host_business_invoke",
        "host_business_preview",
    ]
    assert report["resolved_status"] == "PENDING_APPROVAL"
    assert report["preview_status"] == "planned"
    assert report["preview_would_create"] is False
    assert report["counts_after_preview"] == report["counts_before"]
    assert report["observed_after_preview"] == 0
    assert report["invoke_status"] == "COMMITTED"
    assert report["invoke_request_key"] == "req-consumer-1"
    assert report["invoke_deduplicated"] is False
    assert report["replay_deduplicated"] is True
    final = cast(Mapping[str, object], report["counts_final"])
    assert final["order"] == ["APPROVED", 40_000, 2]
    assert final["budget"] == [40_000, 2]
    assert final["ledger"] == 1
    assert report["observed_final"] == 2
    assert _counts(installed.root / "base" / "business.sqlite3") == (
        ("APPROVED", 40_000, 2),
        (40_000, 2),
        [(_TENANT, _SUBJECT, "procurement.approve_purchase_order", "req-consumer-1", "COMMITTED")],
    )


def test_bad_input_is_refused_at_client_schema_layer_without_dispatch(
    installed: _Installed,
) -> None:
    probes = _probes(installed.base)
    for label in (
        "typed_amount",
        "typed_limit_bool",
        "schema_extra_tenant",
        "schema_missing_key",
        "schema_bad_enum",
        "schema_unknown_tool",
    ):
        probe = probes[label]
        assert probe["dispatched_delta"] == 0, label
        message = str(probe["message"])
        assert message != "NOT REFUSED", label
        for secret in (_TENANT, _SUBJECT, "PO-1", "B-1"):
            assert secret not in message, label
    assert "amount_minor" in str(probes["typed_amount"]["message"])
    assert "tenant" not in str(probes["schema_extra_tenant"]["message"])
    forged = probes["client_forged_handle"]
    assert forged["message"] == "invoke refused"
    assert forged["dispatched_delta"] == 1
    assert cast(Mapping[str, object], installed.base["counts_final"])["ledger"] == 1


def test_bad_input_sent_straight_to_host_is_refused_by_host_gates(
    installed: _Installed,
) -> None:
    probes = _probes(installed.base)
    assert probes["direct_amount_string"]["texts"] == ["invoke refused"]
    assert probes["direct_amount_string"]["is_error"] is True
    assert probes["direct_extra_tenant"]["texts"] == ["invoke refused"]
    assert probes["direct_preview_extra"]["texts"] == ["preview refused"]
    assert probes["direct_query_bad_definition"]["texts"] == ["read refused"]
    for label in (
        "direct_amount_string",
        "direct_extra_tenant",
        "direct_preview_extra",
        "direct_query_bad_definition",
    ):
        dumped = json.dumps(probes[label])
        assert _TENANT not in dumped or label == "direct_extra_tenant"
    # The direct probes ran after the commit; none of them wrote anything.
    assert cast(Mapping[str, object], installed.base["counts_final"])["ledger"] == 1
    assert installed.base["observed_final"] == 2


def test_base_install_pulls_no_integration_dependency(installed: _Installed) -> None:
    consumer_wheel = next(w for w in installed.wheels if "host_tool_consumer" in w.name)
    core_wheel = next(w for w in installed.wheels if w.name.startswith("codology-"))
    consumer_meta = _wheel_metadata(consumer_wheel)
    core_meta = _wheel_metadata(core_wheel)
    # Base consumer wheel: no runtime requirements at all. The only
    # Requires-Dist line names pydantic behind the integration extra.
    requires = [line for line in consumer_meta.splitlines() if line.startswith("Requires-Dist:")]
    assert len(requires) == 1
    assert "pydantic" in requires[0]
    assert "extra ==" in requires[0] and "integration" in requires[0]
    assert "Provides-Extra: integration" in consumer_meta
    # The core wheel's own optional extras stay behind their markers too:
    # no unconditional Requires-Dist line pulls anything into a base install.
    for line in core_meta.splitlines():
        if line.startswith("Requires-Dist:"):
            assert "extra ==" in line, line


def test_pydantic_models_drive_same_flow_when_extra_installed(installed: _Installed) -> None:
    report = installed.pydantic_report
    assert isinstance(report["pydantic_version"], str) and report["pydantic_version"]
    assert report["preview_status"] == "planned"
    assert report["counts_after_preview"] == report["counts_before"]
    assert report["invoke_status"] == "COMMITTED"
    assert report["invoke_request_key"] == "req-consumer-1"
    probes = _probes(report)
    for label in ("pydantic_amount", "pydantic_extra"):
        assert int(cast(int, probes[label]["error_count"])) >= 1, label
        assert probes[label]["dispatched_delta"] == 0, label
    assert _counts(installed.root / "pydantic" / "business.sqlite3") == (
        ("APPROVED", 40_000, 2),
        (40_000, 2),
        [(_TENANT, _SUBJECT, "procurement.approve_purchase_order", "req-consumer-1", "COMMITTED")],
    )


def test_installed_modules_live_outside_the_checkout(installed: _Installed) -> None:
    for key in ("consumer_file", "codology_file"):
        location = Path(str(installed.base[key]))
        assert location.is_relative_to(installed.venv)
        assert not location.is_relative_to(_REPO)


def test_consumer_imports_cleanly_without_the_checkout_on_path(installed: _Installed) -> None:
    code = (
        "import json, sys\n"
        "import host_tool_consumer\n"
        "bad = sorted(m for m in sys.modules if m == 'codology' or m.startswith('codology.') "
        "or m == 'examples' or m.startswith('examples.') or m.startswith('conformance'))\n"
        "print(json.dumps({'consumer': host_tool_consumer.__file__, 'bad': bad}))\n"
    )
    payload = _probe_python(installed.root, installed.python, code)
    assert payload["bad"] == []
    assert Path(str(payload["consumer"])).is_relative_to(installed.venv)


def test_consumer_sources_import_only_the_published_surface() -> None:
    allowed_roots = {
        "__future__",
        "collections.abc",
        "dataclasses",
        "json",
        "typing",
        "host_tool_consumer",
        "pydantic",
    }
    for source in sorted((_PACKAGE / "src" / "host_tool_consumer").glob("*.py")):
        tree = ast.parse(source.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                imported = [node.module or ""]
            else:
                continue
            for target in imported:
                allowed = target in allowed_roots or target.startswith("host_tool_consumer.")
                assert allowed, f"{source.name} imports {target}"
