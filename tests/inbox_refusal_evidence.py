"""Parent orchestration and redacted report for installed inbox refusals.

The child owns no expected result. This module freezes expectations from the
independent oracle before any child runs, brackets each refused call with two
read-only observer snapshots, and records only coarse, redacted observations.
"""

from __future__ import annotations

import hashlib
import json
import platform
import queue
import shutil
import sqlite3
import subprocess
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

from inbox_candidate_inputs import InboxCandidateInputs
from inbox_read_closure_inputs import PATH as CLOSURE_PATH

from codology.artifacts.candidate_install import InstalledCandidate
from conformance.queue_read_evidence import (
    StateSnapshot,
    oracle_page,
    oracle_seed,
    oracle_spec,
    snapshot_state,
)
from examples.domain_read.request import PENDING

VECTORS: tuple[str, ...] = (
    "revoked_continuation",
    "function_invoke_denied",
    "mapping_drift",
    "ref_wrong_type",
    "ref_wrong_tenant",
)
_EXPECTED_ERRORS: Mapping[str, tuple[str, str | None, str | None]] = {
    "revoked_continuation": ("CodologyError", "DENIED", "preflight"),
    "function_invoke_denied": ("FunctionCallDenied", None, None),
    "mapping_drift": ("CodologyError", "UNSUPPORTED", "preflight"),
    "ref_wrong_type": ("CodologyError", "DENIED", "preflight"),
    "ref_wrong_tenant": ("CodologyError", "DENIED", "read"),
}
_CHILD = """\
import sys
from pathlib import Path

here = Path(__file__).resolve().parent
app = Path(sys.argv[1])
sys.path.insert(0, str(here))
sys.path.insert(0, str(app))
from inbox_refusal_inputs import main

raise SystemExit(main(sys.argv[2:]))
"""
_TIMEOUT = 120


@dataclass(slots=True)
class RefusalReport:
    """Per-vector observations whose verdict never promotes a subset to a full PASS."""

    run_id: str
    context: dict[str, object]
    document: Mapping[str, object]
    results: list[dict[str, object]] = field(default_factory=list[dict[str, object]])
    combos: set[str] = field(default_factory=set[str])

    def add(
        self,
        domain: str,
        layout: str,
        vector: str,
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
                "vector": vector,
                "status": status,
                "expected": expected,
                "observed": observed,
                "detail": detail,
            }
        )

    def to_dict(self) -> dict[str, object]:
        all_combos = {
            f"{domain}/{layout}"
            for domain in ("procurement_finance", "library")
            for layout in ("standard", "field_remap")
        }
        failures = [item for item in self.results if item["status"] == "FAIL"]
        if failures:
            verdict = "FAIL — an executed refusal did not meet its oracle"
        elif not self.results:
            verdict = "BLOCKED — no refusal was evaluated; no substitute ran"
        elif all_combos <= self.combos:
            verdict = "PASS — all four domain/layout combinations evaluated"
        else:
            verdict = (
                f"PASS (subset) — {len(self.combos)} of {len(all_combos)} combinations "
                "evaluated; not a full-matrix PASS"
            )
        return {
            "run_id": self.run_id,
            "group": "matrix_refusal",
            "criterion": "A4 / S22-T04",
            "verdict": verdict,
            "matrix_complete": all_combos <= self.combos and not failures and bool(self.results),
            "combos_evaluated": sorted(self.combos),
            "combos_not_evaluated": sorted(all_combos - self.combos),
            "context": self.context,
            "cases": self.results,
        }


def _next_line(lines: queue.Queue[str | None], process: subprocess.Popen[str], label: str) -> str:
    try:
        line = lines.get(timeout=_TIMEOUT)
    except queue.Empty as exc:
        raise AssertionError(f"timed out waiting for {label}") from exc
    if line is None:
        stderr = process.stderr.read() if process.stderr is not None else ""
        raise AssertionError(f"child ended before {label}: {stderr[-2000:]}")
    return line


def _canaries(
    document: Mapping[str, object], domain: str, layout: str, first_key: str, before: StateSnapshot
) -> bool:
    spec = oracle_spec(document, domain)
    layouts = cast(Mapping[str, object], spec["layouts"])
    tables = cast(Mapping[str, object], cast(Mapping[str, object], layouts[layout])["tables"])
    snapshot = before
    same_tenant = False
    for member in cast(list[Mapping[str, object]], spec["members"]):
        identity = cast(str, member["identity"])
        mapped = cast(Mapping[str, object], tables[identity])
        for row in snapshot.tables[cast(str, mapped["table"])]:
            if (
                row[cast(str, mapped["key"])] == first_key
                and row[cast(str, mapped["tenant"])] == spec["other_tenant"]
            ):
                same_tenant = True
    cross_type = any(
        item[0] == first_key
        for item in cast(Sequence[Sequence[str]], oracle_seed(spec)["cross_type_canaries"])
    )
    return same_tenant and cross_type


def _verify(
    report: RefusalReport,
    document: Mapping[str, object],
    domain: str,
    layout: str,
    vector: str,
    observation: Mapping[str, object],
    before: StateSnapshot,
    after: StateSnapshot,
) -> None:
    expected_page = oracle_page(oracle_spec(document, domain), PENDING, 20)
    first_keys = list(cast(tuple[str, ...], expected_page["keys"])[:2])
    count = cast(int, expected_page["count"])
    error_type, code, phase = _EXPECTED_ERRORS[vector]
    precondition = cast(Mapping[str, object], observation["precondition"])
    origins = cast(Mapping[str, object], observation["origins"])
    expected: dict[str, object] = {
        "error": {"type": error_type, "code": code, "phase": phase},
        "no_page": True,
        "provider_delta": 0,
        "handler_delta": 0,
        "state_unchanged": True,
        "redacted": True,
        "precondition": {"first_keys": first_keys, "count": count, "token_issued": True},
        "origins": {"package_from_site_packages": True, "app_from_stage": True},
    }
    observed: dict[str, object] = {
        "error": {
            "type": observation.get("type"),
            "code": observation.get("code"),
            "phase": observation.get("phase"),
        },
        "no_page": observation.get("no_page"),
        "provider_delta": observation.get("provider_delta"),
        "handler_delta": observation.get("handler_delta"),
        "state_unchanged": before.signature == after.signature,
        "redacted": observation.get("redacted"),
        "precondition": {
            "first_keys": cast(Mapping[str, object], precondition["first"])["keys"],
            "count": cast(Mapping[str, object], precondition["first"])["count"],
            "token_issued": precondition.get(
                "continuation_issued", precondition.get("source_key_issued")
            ),
        },
        "origins": {
            "package_from_site_packages": origins.get("package_from_site_packages"),
            "app_from_stage": origins.get("app_from_stage"),
        },
    }
    if vector == "function_invoke_denied":
        direct = cast(Mapping[str, object], observation["direct_allowed"])
        expected["direct_allowed"] = {"keys": first_keys, "count": count}
        expected["direct_provider_delta"] = 1
        observed["direct_allowed"] = {"keys": direct["keys"], "count": direct["count"]}
        observed["direct_provider_delta"] = observation.get("direct_provider_delta")
        expected_pre = cast(dict[str, object], expected["precondition"])
        expected_pre["function_first"] = first_keys
        observed_pre = cast(dict[str, object], observed["precondition"])
        observed_pre["function_first"] = cast(Mapping[str, object], precondition["function_first"])[
            "keys"
        ]
    if vector.startswith("ref_"):
        expected["canary_present"] = True
        observed["canary_present"] = _canaries(document, domain, layout, first_keys[0], before)
    ok = expected == observed
    report.add(
        domain,
        layout,
        vector,
        "PASS" if ok else "FAIL",
        expected,
        observed,
        "coarse refusal, zero fetch/handler, no page and unchanged ro state",
    )


def run_cell(
    installed: InstalledCandidate,
    app: Path,
    scratch: Path,
    env: Mapping[str, str],
    report: RefusalReport,
    domain: str,
    layout: str,
) -> None:
    """Run one cell's five isolated vectors with an explicit parent gate."""
    runner = scratch / f"refusal-{domain}-{layout}"
    runner.mkdir(parents=True)
    shutil.copy2(CLOSURE_PATH, runner / CLOSURE_PATH.name)
    for name in ("inbox_read_closure_inputs.py", "inbox_refusal_inputs.py"):
        shutil.copy2(Path(__file__).with_name(name), runner / name)
    script = runner / "run.py"
    script.write_text(_CHILD, encoding="utf-8")
    workspace = runner / "workspace"
    workspace.mkdir()
    process = subprocess.Popen(
        [
            str(installed.python),
            "-I",
            str(script),
            str(app),
            str(runner / CLOSURE_PATH.name),
            str(workspace),
            domain,
            layout,
        ],
        stdout=subprocess.PIPE,
        stdin=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=runner,
        env=dict(env),
        bufsize=1,
    )
    lines: queue.Queue[str | None] = queue.Queue()

    def read_stdout() -> None:
        if process.stdout is not None:
            for line in process.stdout:
                lines.put(line.rstrip("\n"))
        lines.put(None)

    reader = threading.Thread(target=read_stdout, daemon=True)
    reader.start()
    try:
        for vector in VECTORS:
            label = f"{domain}/{layout}/{vector}"
            marker = json.loads(_next_line(lines, process, f"{label} marker"))
            if marker.get("marker") is not True or marker.get("vector") != vector:
                raise AssertionError(f"unexpected refusal gate marker for {label}")
            database = workspace / vector / f"{domain}-{layout}.sqlite3"
            before = snapshot_state(database, report.document, domain, layout)
            assert process.stdin is not None
            process.stdin.write("go\n")
            process.stdin.flush()
            observation = json.loads(_next_line(lines, process, f"{label} observation"))
            if observation.get("vector") != vector:
                raise AssertionError(f"unexpected refusal observation for {label}")
            after = snapshot_state(database, report.document, domain, layout)
            _verify(report, report.document, domain, layout, vector, observation, before, after)
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=_TIMEOUT)
        if process.stdin is not None:
            process.stdin.close()
        reader.join(timeout=5)


def build_context(inputs: InboxCandidateInputs, app: Path, repo: Path) -> dict[str, object]:
    """Freeze candidate and fixture provenance into the redacted report context."""

    def digest(path: Path) -> str:
        return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()

    return {
        "report_path": "",
        "candidate": {
            "revision": inputs.revision,
            "root_wheel_digest": inputs.candidate.provenance.digest,
            "extras": list(inputs.extras),
            "fixture_manifest_digest": inputs.fixture_manifest_digest,
            "source_manifest_digest": digest(repo / "examples/domain_read/manifest.json"),
            "staged_manifest_digest": digest(app / "examples/domain_read/manifest.json"),
            "closure_record_digest": digest(CLOSURE_PATH),
        },
        "environment": {"python": platform.python_version(), "sqlite": sqlite3.sqlite_version},
        "limits": (
            "One pinned non-editable candidate, one byte-pinned staged application and "
            "synthetic lab SQLite files only; no ambient service, index or credential."
        ),
    }


def run_and_check(
    installed: InstalledCandidate,
    app: Path,
    scratch: Path,
    env: Mapping[str, str],
    report: RefusalReport,
    domain: str,
    layout: str,
) -> None:
    """Run one cell, recording an execution failure rather than a substitute PASS."""
    try:
        run_cell(installed, app, scratch, env, report, domain, layout)
    except Exception as exc:
        report.add(
            domain,
            layout,
            "child_execution",
            "FAIL",
            "one pinned child observation per vector",
            f"{type(exc).__name__}: {exc}",
            "no substitute result was accepted",
        )
        raise
    failures = [
        cast(str, item["detail"])
        for item in report.results
        if item["domain"] == domain and item["layout"] == layout and item["status"] == "FAIL"
    ]
    if failures:
        raise AssertionError("; ".join(failures))
