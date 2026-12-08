"""Host-catalog read-closure evidence for the installed governed inbox lane.

Every case runs in a child of one non-editable candidate environment and uses
the byte-pinned staged application. The host catalog holds manifests from an
independently locked record; no expected pin is computed from the graph being
checked. Positive cases resolve both exact roots and read one real page;
damage cases must refuse before the provider fetch or the Function handler.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import platform
import shutil
import sqlite3
import subprocess
import uuid
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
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
from inbox_refusal_evidence import RefusalReport, build_context, run_and_check

from codology.artifacts.candidate import admit_candidate
from codology.artifacts.candidate_install import InstalledCandidate, install_candidate
from conformance.queue_read_evidence import (
    StateSnapshot,
    load_oracle,
    oracle_from_state,
    oracle_page,
    oracle_seed,
    oracle_spec,
    snapshot_state,
)
from examples.domain_read.manifest import load_manifest
from examples.domain_read.request import PENDING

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
_MATRIX_REPORT_ENV = "CODOLOGY_INBOX_MATRIX_REPORT"
_MATRIX_REPORT_DEFAULT = Path("artifacts/sprint-22/workers/S22-T03-A1-matrix-positive.json")
_MATRIX_SUPPORT = Path(__file__).with_name("inbox_matrix_inputs.py")
_REFUSAL_REPORT_ENV = "CODOLOGY_INBOX_REFUSAL_REPORT"
_REFUSAL_REPORT_DEFAULT = Path("artifacts/sprint-22/workers/S22-T04-A1-refusal.json")
_MATRIX_CHILD = """\
import sys
from pathlib import Path

here = Path(__file__).resolve().parent
app = Path(sys.argv[1])
sys.path.insert(0, str(here))
sys.path.insert(0, str(app))
from inbox_matrix_inputs import main

raise SystemExit(main(sys.argv[2:]))
"""


@dataclass(frozen=True, slots=True)
class Lane:
    installed: InstalledCandidate
    app: Path
    scratch: Path


@dataclass(slots=True)
class MatrixReport:
    """Per-vector observations whose verdict never promotes a subset to a full PASS."""

    run_id: str
    context: dict[str, object]
    document: Mapping[str, object]
    expected: Mapping[str, object]
    results: list[dict[str, object]] = field(default_factory=list[dict[str, object]])
    combos: set[str] = field(default_factory=set[str])

    def add(
        self,
        domain: str,
        layout: str,
        case: str,
        status: str,
        expected: object,
        observed: object,
        detail: str,
    ) -> None:
        self.combos.add(f"{domain}/{layout}")
        self.results.append(
            {
                "domain": domain,
                "layout": layout,
                "case": case,
                "status": status,
                "expected": expected,
                "observed": observed,
                "detail": detail,
            }
        )

    def to_dict(self) -> dict[str, object]:
        all_combos = {f"{domain}/{layout}" for domain in DOMAINS for layout in _LAYOUTS}
        complete = all_combos <= self.combos
        failures = [item for item in self.results if item["status"] == "FAIL"]
        if failures:
            verdict = "FAIL — an executed case did not meet its oracle"
        elif not self.results:
            verdict = "BLOCKED — no case was evaluated; no substitute ran"
        elif complete:
            verdict = "PASS — all four domain/layout combinations evaluated"
        else:
            verdict = (
                f"PASS (subset) — {len(self.combos)} of {len(all_combos)} combinations "
                "evaluated; not a full-matrix PASS"
            )
        return {
            "run_id": self.run_id,
            "group": "matrix_positive",
            "criterion": "A3 / S22-T03",
            "verdict": verdict,
            "matrix_complete": complete and not failures and bool(self.results),
            "combos_evaluated": sorted(self.combos),
            "combos_not_evaluated": sorted(all_combos - self.combos),
            "context": self.context,
            "cases": self.results,
        }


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


def _digest(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _keys(value: object) -> tuple[str, ...]:
    return tuple(cast(str, item) for item in cast(Sequence[object], value))


def _definitions(value: object) -> tuple[tuple[str, str], ...]:
    return tuple(
        (cast(str, item[0]), cast(str, item[1])) for item in cast(Sequence[Sequence[object]], value)
    )


def _values(value: object) -> tuple[Mapping[str, object], ...]:
    return tuple(cast(Mapping[str, object], item) for item in cast(Sequence[object], value))


def _run_matrix_case(lane: Lane, domain: str, layout: str) -> tuple[dict[str, object], Path]:
    runner = lane.scratch / f"matrix-{domain}-{layout}"
    runner.mkdir(parents=True)
    shutil.copy2(CLOSURE_PATH, runner / CLOSURE_PATH.name)
    shutil.copy2(_SUPPORT, runner / _SUPPORT.name)
    shutil.copy2(_MATRIX_SUPPORT, runner / _MATRIX_SUPPORT.name)
    script = runner / "run.py"
    script.write_text(_MATRIX_CHILD, encoding="utf-8")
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
        ],
        capture_output=True,
        text=True,
        check=False,
        cwd=runner,
        env=_clean_environment(),
    )
    assert completed.returncode == 0, completed.stderr
    return cast(dict[str, object], json.loads(completed.stdout)), workspace


def _layout_tables(
    document: Mapping[str, object], domain: str, layout: str
) -> Mapping[str, object]:
    spec = oracle_spec(document, domain)
    layouts = cast(Mapping[str, object], spec["layouts"])
    return cast(Mapping[str, object], cast(Mapping[str, object], layouts[layout])["tables"])


def _state_rows(
    state: StateSnapshot,
    document: Mapping[str, object],
    domain: str,
    layout: str,
    status: str,
) -> dict[str, dict[str, object]]:
    """Project the observer's physical rows with the oracle's own column map."""
    spec = oracle_spec(document, domain)
    tables = _layout_tables(document, domain, layout)
    rows: dict[str, dict[str, object]] = {}
    for member in cast(list[Mapping[str, object]], spec["members"]):
        identity = cast(str, member["identity"])
        mapped = cast(Mapping[str, object], tables[identity])
        for row in state.tables[cast(str, mapped["table"])]:
            if row[cast(str, mapped["tenant"])] != spec["tenant"]:
                continue
            if row[cast(str, mapped["scope"])] != spec["scope"]:
                continue
            if row[cast(str, mapped["status"])] != status:
                continue
            key = cast(str, row[cast(str, mapped["key"])])
            rows[key] = {
                "definition": [identity, cast(str, member["version"])],
                "key": key,
                "revision": row[cast(str, mapped["revision"])],
                "status": cast(str, row[cast(str, mapped["status"])]),
                "submitted_at": cast(str, row[cast(str, mapped["submitted_at"])]),
            }
    return rows


def _state_canaries(
    state: StateSnapshot, document: Mapping[str, object], domain: str, layout: str
) -> dict[str, object]:
    """Read the physical canary rows the seed declares, through the oracle map."""
    spec = oracle_spec(document, domain)
    tables = _layout_tables(document, domain, layout)
    cross: list[list[str]] = []
    for member in cast(list[Mapping[str, object]], spec["members"]):
        identity = cast(str, member["identity"])
        mapped = cast(Mapping[str, object], tables[identity])
        for row in state.tables[cast(str, mapped["table"])]:
            if row[cast(str, mapped["status"])] == "CROSS_TYPE_CANARY":
                cross.append([cast(str, row[cast(str, mapped["key"])]), identity])
    spec_layouts = cast(Mapping[str, object], spec["layouts"])
    shape_table = cast(str, cast(Mapping[str, object], spec_layouts[layout])["shape_twin"])
    shape = tuple(str(next(iter(row.values()))) for row in state.tables[shape_table])
    return {"cross_type": sorted(cross), "shape": sorted(shape)}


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


@pytest.fixture(scope="module")
def matrix_report(lane: Lane) -> Iterator[MatrixReport]:
    """Freeze the oracle and candidate provenance before any child runs."""
    inputs = load_inputs(_inputs_root())
    trusted = load_pins()
    document = load_oracle()
    expected: dict[str, object] = {}
    for domain in DOMAINS:
        spec = oracle_spec(document, domain)
        expected[domain] = {
            "seed": oracle_seed(spec),
            "first": oracle_page(spec, PENDING, 2),
            "all": oracle_page(spec, PENDING, 20),
            "tie": oracle_page(spec, "APPROVED", 20),
        }
    report_path = Path(os.environ.get(_MATRIX_REPORT_ENV, _MATRIX_REPORT_DEFAULT))
    report = MatrixReport(
        run_id=uuid.uuid4().hex[:12],
        document=document,
        expected=expected,
        context={
            "report_path": report_path.as_posix(),
            "candidate": {
                "revision": inputs.revision,
                "root_wheel_digest": inputs.candidate.provenance.digest,
                "extras": list(inputs.extras),
                "fixture_manifest_digest": inputs.fixture_manifest_digest,
                "source_manifest_digest": _digest(_REPO / "examples/domain_read/manifest.json"),
                "staged_manifest_digest": _digest(lane.app / "examples/domain_read/manifest.json"),
                "closure_record_digest": _digest(CLOSURE_PATH),
                "closure_digests": {
                    domain: {role: pin.manifest_digest for role, pin in pins.items()}
                    for domain, pins in trusted.entries.items()
                },
            },
            "oracle": expected,
            "environment": {
                "python": platform.python_version(),
                "sqlite": sqlite3.sqlite_version,
            },
            "limits": (
                "One pinned non-editable candidate, byte-pinned staged application and "
                "synthetic lab SQLite files only; no ambient service, index or credential."
            ),
        },
    )
    yield report
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(report.to_dict(), indent=2, sort_keys=True, default=str) + "\n",
        encoding="utf-8",
    )


@pytest.mark.parametrize("domain", DOMAINS)
@pytest.mark.parametrize("layout", _LAYOUTS)
def test_matrix_positive(lane: Lane, matrix_report: MatrixReport, domain: str, layout: str) -> None:
    """Compare one installed child with the pre-pinned oracle and a ro observer."""
    expected = cast(Mapping[str, object], matrix_report.expected[domain])
    seed = cast(Mapping[str, object], expected["seed"])
    first = cast(Mapping[str, object], expected["first"])
    whole = cast(Mapping[str, object], expected["all"])
    tied = cast(Mapping[str, object], expected["tie"])
    first_keys = _keys(first["keys"])
    first_defs = _definitions(first["definitions"])
    first_count = cast(int, first["count"])
    whole_keys = _keys(whole["all_keys"])
    whole_defs = _definitions(whole["all_definitions"])
    whole_count = cast(int, whole["count"])
    tie_keys = _keys(tied["keys"])
    tie_defs = _definitions(tied["definitions"])
    tie_count = cast(int, tied["count"])
    try:
        observation, workspace = _run_matrix_case(lane, domain, layout)
    except Exception as exc:
        matrix_report.add(
            domain,
            layout,
            "child_execution",
            "FAIL",
            "one pinned child observation",
            f"{type(exc).__name__}: {exc}",
            "no substitute result was accepted",
        )
        raise

    database = workspace / f"{domain}-{layout}" / f"{domain}-{layout}.sqlite3"
    state = snapshot_state(database, matrix_report.document, domain, layout)
    from_state = oracle_from_state(state, matrix_report.document, domain, layout, PENDING, 20)
    tie_state = oracle_from_state(state, matrix_report.document, domain, layout, "APPROVED", 20)
    pending_rows = _state_rows(state, matrix_report.document, domain, layout, PENDING)
    failures: list[str] = []

    def record(case: str, ok: bool, exp: object, obs: object, detail: str) -> None:
        matrix_report.add(domain, layout, case, "PASS" if ok else "FAIL", exp, obs, detail)
        if not ok:
            failures.append(f"{domain}/{layout}/{case}: {detail}")

    def section(key: str) -> Mapping[str, object]:
        return _section(observation, key)

    origins = section("origins")
    environment = section("environment")
    trusted = cast(
        Mapping[str, str],
        cast(
            Mapping[str, object],
            cast(Mapping[str, object], matrix_report.context["candidate"])["closure_digests"],
        )[domain],
    )
    closure = section("closure")
    record(
        "installed_origin",
        origins.get("package_from_site_packages") is True
        and origins.get("app_from_stage") is True
        and bool(environment.get("python"))
        and bool(environment.get("sqlite")),
        {"package_from_site_packages": True, "app_from_stage": True},
        origins,
        "the staged consumer ran inside the installed non-editable environment",
    )
    record(
        "pinned_closure",
        closure.get("composition_digest") == trusted["composition"]
        and closure.get("function_digest") == trusted["function"]
        and section("trusted_digests") == trusted,
        trusted,
        {"selected": section("trusted_digests"), "observed": closure},
        "both exact roots came from the independently pinned T02 catalog",
    )

    cross_expected: list[list[str]] = [
        [cast(str, item[0]), cast(str, item[1])]
        for item in cast(Sequence[Sequence[object]], seed["cross_type_canaries"])
    ]
    shape_expected: list[str] = [
        cast(str, item) for item in cast(Sequence[object], seed["shape_rows"])
    ]
    expected_state: dict[str, object] = {
        "first": list(first_keys),
        "all": list(whole_keys),
        "count": whole_count,
        "tie": list(tie_keys),
        "canaries": {"cross_type": sorted(cross_expected), "shape": sorted(shape_expected)},
    }
    observer_state: dict[str, object] = {
        "first": list(_keys(from_state["keys"])[:2]),
        "all": list(_keys(from_state["keys"])),
        "count": from_state["count"],
        "tie": list(_keys(tie_state["keys"])),
        "canaries": _state_canaries(state, matrix_report.document, domain, layout),
    }
    record(
        "observer_agreement",
        observer_state == expected_state,
        expected_state,
        observer_state,
        "the ro/query_only observer and the pre-pinned seed agree on rows and canaries",
    )

    sequence = cast(Mapping[str, object], observation["direct_sequence"])
    pages = cast(Sequence[Mapping[str, object]], sequence["pages"])
    page_keys = [_keys(page["keys"]) for page in pages]
    page_counts = [cast(int, page["count"]) for page in pages]
    observed_keys = tuple(key for item in page_keys for key in item)
    first_direct = section("first_direct")
    record(
        "page_count",
        bool(page_keys)
        and page_keys[0] == first_keys
        and first_direct.get("count") == first_count
        and all(item == whole_count for item in page_counts)
        and observed_keys == whole_keys
        and _definitions(first_direct["definitions"]) == first_defs,
        {"first_page": list(first_keys), "count": whole_count, "all_keys": list(whole_keys)},
        {
            "first_page": list(page_keys[0]) if page_keys else [],
            "count": first_direct.get("count"),
            "all_keys": list(observed_keys),
            "definitions": first_direct["definitions"],
        },
        "global order and the full authorized count precede each logical page",
    )

    continuation_direct = section("continuation_direct")
    continuation_function = section("continuation_function")
    direct_second = _keys(continuation_direct.get("keys", ()))
    function_second = _keys(continuation_function.get("keys", ()))
    record(
        "continuation_end",
        len(page_keys) >= 2
        and page_keys[1] == whole_keys[2:4]
        and direct_second == whole_keys[2:4]
        and direct_second == function_second
        and _values(continuation_direct.get("values", ()))
        == _values(continuation_function.get("values", ()))
        and sequence.get("end_reached") is True
        and pages[-1]["has_cursor"] is False
        and len(pages) <= 20,
        {"second_page": list(whole_keys[2:4]), "end_of_set": True},
        {
            "direct_second": list(direct_second),
            "function_second": list(function_second),
            "pages": len(pages),
            "end_reached": sequence.get("end_reached"),
        },
        "each route used its own token and the direct route reached the end of the set",
    )

    function_sequence = cast(Mapping[str, object], observation["function_sequence"])
    function_pages = cast(Sequence[Mapping[str, object]], function_sequence["pages"])
    function_keys = [_keys(page["keys"]) for page in function_pages]
    function_counts = [cast(int, page["count"]) for page in function_pages]
    outcomes = cast(Sequence[object], observation["session_outcomes"])
    record(
        "function_parity",
        function_keys == page_keys
        and function_counts == page_counts
        and section("first_function") == first_direct
        and observation["distinct_tokens"] is True
        and len(outcomes) > 0
        and all(item == "completed" for item in outcomes),
        {"pages": [list(item) for item in page_keys], "distinct_tokens": True},
        {
            "pages": [list(item) for item in function_keys],
            "first_function": section("first_function"),
            "distinct_tokens": observation["distinct_tokens"],
            "session_outcomes": list(outcomes),
        },
        "Function and direct query returned the same logical pages with distinct tokens",
    )

    tie = section("tie")
    tie_values = _values(tie["values"])
    record(
        "tie_order",
        _keys(tie["keys"]) == tie_keys
        and _definitions(tie["definitions"]) == tie_defs
        and all(item["status"] == "APPROVED" for item in tie_values)
        and tie.get("count") == tie_count,
        {"keys": list(tie_keys), "count": tie_count},
        {
            "keys": _keys(tie["keys"]),
            "definitions": tie["definitions"],
            "count": tie.get("count"),
        },
        "same-instant ties used exact identity, version and key order",
    )

    authorized_pairs: set[tuple[str, tuple[str, str]]] = set()
    for keys, definitions in ((whole_keys, whole_defs), (tie_keys, tie_defs)):
        authorized_pairs.update(zip(keys, definitions, strict=True))
    visible_pairs: set[tuple[str, tuple[str, str]]] = set()
    for view in (first_direct, continuation_direct, tie):
        visible_pairs.update(
            zip(_keys(view["keys"]), _definitions(view["definitions"]), strict=True)
        )
    cross_canaries: set[tuple[str, str]] = {(item[0], item[1]) for item in cross_expected}
    shape_keys: set[str] = set(shape_expected)
    visible_values = [
        item
        for view in (first_direct, continuation_direct, tie)
        for item in _values(view["values"])
    ]
    record(
        "canary_exclusion",
        visible_pairs <= authorized_pairs
        and not visible_pairs & cross_canaries
        and not set(observed_keys) & shape_keys
        and all(item["status"] != "CROSS_TYPE_CANARY" for item in visible_values),
        {"authorized_pairs": sorted(authorized_pairs), "canaries": sorted(cross_canaries)},
        {"visible_pairs": sorted(visible_pairs)},
        "same-key canaries of another type or tenant stayed out of the set",
    )

    refs = cast(Sequence[Mapping[str, object]], observation["refs"])
    expected_refs: list[dict[str, object]] = [
        {
            "definition": pending_rows[key]["definition"],
            "key": key,
            "revision": pending_rows[key]["revision"],
            "status": pending_rows[key]["status"],
            "submitted_at": pending_rows[key]["submitted_at"],
        }
        for key in first_keys
    ]
    record(
        "ref_handoff",
        list(refs) == expected_refs and len(refs) == len(first_keys),
        expected_refs,
        list(refs),
        "every issued ref resolved to its exact concrete type, key and revision",
    )

    assert not failures, "; ".join(failures)


@pytest.fixture(scope="module")
def refusal_report(lane: Lane) -> Iterator[RefusalReport]:
    """Freeze the oracle and candidate provenance before any refusal child runs."""
    path = Path(os.environ.get(_REFUSAL_REPORT_ENV, _REFUSAL_REPORT_DEFAULT))
    context = build_context(load_inputs(_inputs_root()), lane.app, _REPO)
    context["report_path"] = path.as_posix()
    report = RefusalReport(run_id=uuid.uuid4().hex[:12], document=load_oracle(), context=context)
    yield report
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(report.to_dict(), indent=2, sort_keys=True, default=str) + "\n",
        encoding="utf-8",
    )


@pytest.mark.parametrize("domain", DOMAINS)
@pytest.mark.parametrize("layout", _LAYOUTS)
def test_matrix_refusal(
    lane: Lane, refusal_report: RefusalReport, domain: str, layout: str
) -> None:
    """Replay five redacted refusal vectors against the pre-frozen oracle."""
    run_and_check(
        lane.installed,
        lane.app,
        lane.scratch,
        _clean_environment(),
        refusal_report,
        domain,
        layout,
    )
