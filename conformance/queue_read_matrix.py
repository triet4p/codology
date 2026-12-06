"""Run the governed queue-read matrix on real SQLite files, without prompting.

Run from the repository root with ``uv run python -m conformance.queue_read_matrix``.
Every case is executed, or explicitly reported as blocked; no backend, provider
or passive oracle replaces a missing precondition. Exit 0 means every named
case ran and passed, 1 means an executed case failed, and 2 means at least one
case was not evaluated.
"""

from __future__ import annotations

import json
import platform
import shutil
import sqlite3
import sys
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

from codology.model.read_manifest import pin_read_manifest, read_manifest_digest
from conformance.queue_read_evidence import (
    DOMAINS,
    LAYOUTS,
    MANIFEST_PATH,
    REPORT_ROOT,
    SCRATCH_ROOT,
    CaseStatus,
    RunReport,
    load_oracle,
    oracle_seed,
    oracle_spec,
    provision_lab_roles,
    revoke_lab_roles,
    snapshot_state,
    source_digests,
)
from conformance.queue_read_routes import run_case
from conformance.queue_read_support import CASES, Entry
from examples.domain_read import declarations
from examples.domain_read.fixture import build

_SOURCES = (
    Path(__file__),
    Path(__file__).with_name("queue_read_evidence.py"),
    Path(__file__).with_name("queue_read_support.py"),
    Path(__file__).with_name("queue_read_cases.py"),
    Path(__file__).with_name("queue_read_routes.py"),
    Path("examples/domain_read/fixture.py"),
    Path("examples/domain_read/declarations.py"),
    Path("examples/domain_read/consumer.py"),
    Path("examples/domain_read/request.py"),
    MANIFEST_PATH,
)


def _parse_args(argv: Sequence[str]) -> tuple[Path, Path | None]:
    """Resolve only run-local, repository-relative scratch and report paths."""
    scratch = SCRATCH_ROOT
    report: Path | None = None
    index = 0
    while index < len(argv):
        flag, value = argv[index], argv[index + 1] if index + 1 < len(argv) else ""
        if flag == "--scratch":
            candidate = Path(value)
            if candidate.is_absolute() or SCRATCH_ROOT not in candidate.parents:
                raise ValueError("--scratch must be relative and inside the scratch root")
            scratch = candidate
        elif flag == "--report":
            candidate = Path(value)
            if candidate.is_absolute():
                raise ValueError("--report must be relative to the repository root")
            report = candidate
        else:
            raise ValueError(f"unknown argument {flag!r}")
        index += 2
    return scratch, report


def _blocked_pair(report: RunReport, domain: str, layout: str, reason: str) -> None:
    """Record unexecuted cases without treating them as green."""
    for case in CASES:
        report.add(
            domain, layout, case, CaseStatus.BLOCKED, "fixture provisioned", "not evaluated", reason
        )


def main(argv: Sequence[str] | None = None) -> int:
    """Build every fixture, execute every case, report only what actually ran."""
    run_id = uuid.uuid4().hex[:12]
    scratch, requested_report = _parse_args(sys.argv[1:] if argv is None else argv)
    scratch = scratch / run_id
    report_path = requested_report or REPORT_ROOT / f"{run_id}.json"
    report = RunReport(run_id, {"report_path": report_path.as_posix()})
    entries: dict[tuple[str, str], Entry] = {}
    try:
        scratch.mkdir(parents=True, exist_ok=False)
        document: Mapping[str, object] = load_oracle()
        report.context.update(
            {
                "manifest_digest": source_digests((MANIFEST_PATH,))[MANIFEST_PATH.as_posix()],
                "source_digests": source_digests(_SOURCES),
                "environment": {
                    "python": platform.python_version(),
                    "sqlite": sqlite3.sqlite_version,
                },
                "fixture_schema": document["schema"],
                "limits": (
                    "Synthetic lab roles and disposable SQLite files only; no production, "
                    "PostgreSQL, external credential or release claim."
                ),
            }
        )
        oracle: dict[str, object] = {}
        report.context["oracle"] = oracle
        for domain in DOMAINS:
            spec = oracle_spec(document, domain)
            oracle[domain] = oracle_seed(spec)
        closures: dict[str, object] = {}
        problems: dict[str, object] = {}
        report.context["closures"] = closures
        report.context["setup_problems"] = problems
        for domain in DOMAINS:
            for layout in LAYOUTS:
                pair = (domain, layout)
                root = scratch / domain / layout
                try:
                    fixture = build(domain, layout, root)
                    spec = oracle_spec(document, domain)
                    roles = provision_lab_roles(fixture.authority, spec, root, run_id)
                    state = snapshot_state(fixture.database, document, domain, layout)
                    entries[pair] = Entry(fixture, spec, state, roles, root, document)
                except Exception as exc:
                    problems["/".join(pair)] = f"{type(exc).__name__}: {exc}"
        for domain in DOMAINS:
            for layout in LAYOUTS:
                pair = (domain, layout)
                entry = entries.get(pair)
                if entry is None:
                    _blocked_pair(
                        report, domain, layout, "setup did not complete; no substitute ran"
                    )
                    continue
                closures["/".join(pair)] = {
                    "composition_pin": cast(str, entry.spec["composition_pin"]),
                    "function_pin": cast(str, entry.spec["function_pin"]),
                    "composition_digest": read_manifest_digest(
                        pin_read_manifest(entry.fixture.linked, declarations.COMPOSITIONS[domain])
                    ),
                    "function_digest": read_manifest_digest(
                        pin_read_manifest(entry.fixture.linked, declarations.FUNCTIONS[domain])
                    ),
                    "database": entry.fixture.database.name,
                    "state_signature": entry.state.signature,
                }
                for case in CASES:
                    try:
                        expected, observed, detail = run_case(case, entry, entries)
                    except Exception as exc:
                        report.add(
                            domain,
                            layout,
                            case,
                            CaseStatus.FAIL,
                            "oracle matched",
                            f"{type(exc).__name__}: {exc}",
                            "executed case did not meet its oracle",
                        )
                    else:
                        report.add(
                            domain, layout, case, CaseStatus.PASS, expected, observed, detail
                        )
    except Exception as exc:
        report.context["run_error"] = f"{type(exc).__name__}: {exc}"
        seen = {(item.domain, item.layout) for item in report.results}
        for domain in DOMAINS:
            for layout in LAYOUTS:
                if (domain, layout) not in seen:
                    _blocked_pair(
                        report, domain, layout, "run setup did not complete; no substitute ran"
                    )
    finally:
        teardown: dict[str, object] = {}
        for (domain, layout), entry in entries.items():
            role_problems = revoke_lab_roles(entry.fixture.authority, entry.roles, entry.spec)
            entry.fixture.close()
            teardown[f"{domain}/{layout}"] = {
                "credentials_retired": not role_problems,
                "problems": role_problems,
            }
        shutil.rmtree(scratch, ignore_errors=True)
        teardown["scratch_removed"] = not scratch.exists()
        report.teardown = teardown
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            json.dumps(report.to_dict(), indent=2, sort_keys=True, default=str) + "\n",
            encoding="utf-8",
        )
    print(report.summary())
    return report.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
