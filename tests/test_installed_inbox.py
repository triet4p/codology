"""Host-catalog read-closure evidence for the installed governed inbox lane.

Every case runs in a child of one non-editable candidate environment and uses
the byte-pinned staged application. The host catalog holds manifests from an
independently locked record; no expected pin is computed from the graph being
checked. Positive cases resolve both exact roots and read one real page;
damage cases must refuse before the provider fetch or the Function handler.
"""

from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import uuid
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest
from inbox_candidate_inputs import InboxCandidateInputs
from inbox_candidate_inputs import load as load_inputs
from inbox_read_closure_inputs import (
    DOMAINS,
    SCENARIOS,
    ReadClosureInputError,
)
from inbox_read_closure_inputs import (
    PATH as CLOSURE_PATH,
)
from inbox_read_closure_inputs import (
    load as load_pins,
)

from codology.artifacts.candidate import admit_candidate
from codology.artifacts.candidate_install import InstalledCandidate, install_candidate
from examples.domain_read.manifest import load_manifest

_REPO = Path(__file__).resolve().parents[1]
_SUPPORT = Path(__file__).with_name("inbox_read_closure_inputs.py")
_INPUT_ENV = "CODOLOGY_INBOX_INPUTS"
_REPORT_ENV = "CODOLOGY_READ_CLOSURE_REPORT"
_LAYOUTS: tuple[str, ...] = ("standard", "field_remap")
_DAMAGES: Mapping[str, tuple[str, str, str | None, str | None]] = {
    "missing_composition": ("direct_error", "CodologyError", "UNAVAILABLE", "preflight"),
    "missing_function": ("function_error", "FunctionCallDenied", None, None),
    "wrong_root_composition": ("direct_error", "CodologyError", "UNAVAILABLE", "preflight"),
    "wrong_root_function": ("function_error", "FunctionCallDenied", None, None),
    "wrong_digest_composition": ("direct_error", "CodologyError", "UNAVAILABLE", "preflight"),
    "wrong_digest_function": ("function_error", "FunctionCallDenied", None, None),
}

# The child imports the staged application before the copied support module,
# and never puts the checkout on its import path.
_CHILD = """\
import sys
from pathlib import Path

here = Path(__file__).resolve().parent
app = Path(sys.argv[1])
sys.path.insert(0, str(here))
sys.path.insert(0, str(app))
from inbox_read_closure_inputs import main

raise SystemExit(main(sys.argv[2:]))
"""


@dataclass(frozen=True, slots=True)
class Lane:
    installed: InstalledCandidate
    app: Path
    scratch: Path


def _inputs_root() -> Path:
    value = os.environ.get(_INPUT_ENV)
    if not value:
        raise AssertionError(f"{_INPUT_ENV} must name the trusted candidate input root")
    return Path(value)


def _clean_environment() -> dict[str, str]:
    environment = os.environ.copy()
    for key in ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "VIRTUAL_ENV"):
        environment.pop(key, None)
    environment["PYTHONNOUSERSITE"] = "1"
    return environment


@pytest.fixture(scope="module")
def lane() -> Iterator[Lane]:
    inputs: InboxCandidateInputs = load_inputs(_inputs_root())
    scratch = _REPO / ".tmp" / f"inbox-read-closure-{uuid.uuid4().hex}"
    scratch.mkdir(parents=True)
    try:
        admitted = admit_candidate(
            inputs.candidate,
            wheelhouse=inputs.wheelhouse,
            destination=scratch / "admitted",
            lock_path=inputs.root / "uv.lock",
            roots=list(inputs.roots),
            extras=list(inputs.extras),
        )
        installed = install_candidate(
            admitted,
            environment=scratch / "environment",
            working_directory=inputs.app,
        )
        yield Lane(installed=installed, app=inputs.app, scratch=scratch)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _run_case(lane: Lane, domain: str, layout: str, scenario: str) -> dict[str, object]:
    runner = lane.scratch / f"runner-{domain}-{layout}-{scenario}"
    runner.mkdir(parents=True)
    shutil.copy2(CLOSURE_PATH, runner / CLOSURE_PATH.name)
    shutil.copy2(_SUPPORT, runner / _SUPPORT.name)
    script = runner / "run.py"
    script.write_text(_CHILD, encoding="utf-8")
    workspace = runner / "workspace"
    workspace.mkdir()
    completed = subprocess.run(
        [
            str(lane.installed.python),
            "-I",
            str(script),
            str(lane.app),
            str(runner / CLOSURE_PATH.name),
            str(workspace),
            domain,
            layout,
            scenario,
        ],
        capture_output=True,
        text=True,
        check=False,
        cwd=runner,
        env=_clean_environment(),
    )
    assert completed.returncode == 0, completed.stderr
    result = cast(dict[str, object], json.loads(completed.stdout))
    return result


def _section(observation: Mapping[str, object], key: str) -> Mapping[str, object]:
    value = observation[key]
    if not isinstance(value, dict):
        raise AssertionError(f"expected a section for {key}")
    return cast(Mapping[str, object], value)


def _record(observation: Mapping[str, object]) -> None:
    report = os.environ.get(_REPORT_ENV)
    if not report:
        return
    path = Path(report)
    path.parent.mkdir(parents=True, exist_ok=True)
    records: list[object] = []
    if path.is_file():
        records = cast(list[object], json.loads(path.read_text(encoding="utf-8")))
    records.append(observation)
    path.write_text(json.dumps(records, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def test_trusted_closure_record_rehashes_and_refuses_damage(tmp_path: Path) -> None:
    pins = load_pins()
    assert tuple(sorted(pins.entries)) == tuple(sorted(DOMAINS))
    digests = {
        (domain, role): pin.manifest_digest
        for domain in DOMAINS
        for role, pin in pins.entries[domain].items()
    }
    assert len(set(digests.values())) == 4
    original = json.loads(CLOSURE_PATH.read_text(encoding="utf-8"))

    missing = copy.deepcopy(original)
    cast_domains = missing["domains"]
    del cast_domains["library"]
    path = tmp_path / "missing.json"
    path.write_text(json.dumps(missing, sort_keys=True), encoding="utf-8")
    with pytest.raises(ReadClosureInputError) as caught:
        load_pins(path)
    assert caught.value.reason == "incomplete_read_closure_record"

    changed = copy.deepcopy(original)
    changed["domains"]["library"]["function"]["payload_digest"] = "sha256:" + "0" * 64
    path = tmp_path / "payload.json"
    path.write_text(json.dumps(changed, sort_keys=True), encoding="utf-8")
    with pytest.raises(ReadClosureInputError) as caught:
        load_pins(path)
    assert caught.value.reason == "closure_payload_digest_mismatch"

    changed = copy.deepcopy(original)
    changed["domains"]["library"]["composition"]["manifest_digest"] = "sha256:" + "0" * 64
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(changed, sort_keys=True), encoding="utf-8")
    with pytest.raises(ReadClosureInputError) as caught:
        load_pins(path)
    assert caught.value.reason == "closure_manifest_digest_mismatch"


@pytest.mark.parametrize("domain", DOMAINS)
@pytest.mark.parametrize("layout", _LAYOUTS)
@pytest.mark.parametrize("scenario", SCENARIOS)
def test_read_closure_is_bound_before_fetch_and_handler(
    lane: Lane, domain: str, layout: str, scenario: str
) -> None:
    observation = _run_case(lane, domain, layout, scenario)
    _record(observation)
    trusted = load_pins().entries[domain]
    expected_digests = {role: pin.manifest_digest for role, pin in trusted.items()}
    expected_by_reference = {pin.reference: pin.manifest_digest for pin in trusted.values()}
    assert observation["trusted_digests"] == expected_digests
    assert Path(str(observation["package_origin"])).is_relative_to(lane.installed.environment)
    assert "site-packages" in str(observation["package_origin"])
    assert Path(str(observation["app_origin"])).is_relative_to(lane.app)
    assert not any(
        Path(str(observation["app_origin"])).is_relative_to(_REPO / name)
        for name in ("src", "examples", "tests", "conformance")
    )

    if scenario in ("positive", "positive_with_alternate"):
        assert observation["selected_pins"] == expected_by_reference
        closure = _section(observation, "closure")
        assert closure["root"] == str(trusted["composition"].manifest.root.key)
        assert closure["manifest_digest"] == expected_digests["composition"]
        expected = load_manifest().domain(domain).expected
        direct = _section(observation, "direct")
        function = _section(observation, "function")
        assert direct["keys"] == list(expected.first_page)
        assert function["keys"] == list(expected.first_page)
        assert direct["count"] == expected.count
        assert function["count"] == expected.count
        assert observation["provider_calls"] == 2
        assert observation["handler_sessions"] == 1
        assert observation["session_outcomes"] == ["completed"]
    else:
        field, error_type, code, phase = _DAMAGES[scenario]
        refusal = _section(observation, field)
        assert refusal["type"] == error_type
        if code is not None:
            assert refusal["code"] == code
        if phase is not None:
            assert refusal["phase"] == phase
        direct_key = "direct" if field == "direct_error" else "function"
        assert observation["selected_pins"] != expected_by_reference
        assert direct_key not in observation
        assert observation["provider_calls"] == 0
        assert observation["handler_sessions"] == 0
        assert observation["session_outcomes"] == []
