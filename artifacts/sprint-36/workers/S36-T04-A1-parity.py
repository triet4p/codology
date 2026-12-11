#!/usr/bin/env python
"""Rerunnable before/after parity harness for ``SQLiteProvider.fetch`` (S36-T04).

The harness materializes the baseline provider from one git revision, imports it
next to the working-tree candidate, wraps ``sqlite3.connect`` with a recorder and
runs the same requests over identical database files. For every request it
compares executed SQL text, bind parameters, page rows/count/cursor and exception
class/message.

Usage (from the repository root):

    uv run python artifacts/sprint-36/workers/S36-T04-A1-parity.py

Exit code 0 means every comparison was identical. The machine-readable result is
written next to this script as ``S36-T04-A1-parity.json`` unless ``--output`` is
passed.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from codology.read.query import QueryRequest

WORKERS = Path(__file__).resolve().parent
ROOT = WORKERS.parents[2]
TARGET = Path("src/codology/adapters/sqlite/provider.py")
DEFAULT_BASE_REV = "9265066389e3ef4217aeb3b502f798e28e2722b8"
DEFAULT_OUTPUT = WORKERS / "S36-T04-A1-parity.json"

ORDER = "procurement.purchase_order"
DEFINITION = "1.0.0"
BUDGET = "finance.budget"
SESSION = "sqlite:main"
CURRENCY = "VND"

SCHEMA = """
CREATE TABLE purchase_orders (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    status TEXT NOT NULL,
    approved_amount INTEGER,
    created_at INTEGER NOT NULL,
    version INTEGER NOT NULL
);
CREATE TABLE codology_host_key_registry (
    definition_identity TEXT NOT NULL,
    tenant TEXT NOT NULL,
    canonical_key TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('active', 'retired', 'purged')),
    PRIMARY KEY (definition_identity, tenant, canonical_key)
) WITHOUT ROWID;
"""

ROWS = (
    ("PO-1", "A", "team1", "PENDING_APPROVAL", None, 2, 1),
    ("PO-2", "A", "team2", "PENDING_APPROVAL", None, 2, 1),
    ("PO-3", "B", "team1", "PENDING_APPROVAL", None, 2, 1),
    ("PO-4", "A", "team1", "APPROVED", 40_000, 1, 3),
    ("PO-5", "A", "team1", "PENDING_APPROVAL", None, 2, 2),
    ("PO-6", "A", "team1", "PENDING_APPROVAL", None, 3, 1),
)
DUPLICATE_ROW = ("PO-1", "A", "team1", "PENDING_APPROVAL", None, 2, 1)
LIFECYCLE = (
    (ORDER, "A", "PO-1", "active"),
    (ORDER, "A", "PO-5", "active"),
    (ORDER, "A", "PO-6", "active"),
    (ORDER, "A", "PO-4", "active"),
    (ORDER, "A", "PO-2", "active"),
    (ORDER, "A", "PO-3", "retired"),
)
FIXTURES = ("clean", "duplicate_key", "missing_state")


class Recorder:
    """Record every statement a provider executes while delegating unchanged."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection
        self.calls: list[tuple[str, tuple[object, ...]]] = []

    def execute(self, sql: str, parameters: object = ()) -> sqlite3.Cursor:
        call = (sql, tuple(parameters))  # type: ignore[arg-type]
        self.calls.append(call)
        return self._connection.execute(sql, parameters)  # type: ignore[arg-type]

    def close(self) -> None:
        self._connection.close()


class Tracing:
    """Patch ``sqlite3.connect`` for one fetch and expose the latest recorder."""

    def __init__(self) -> None:
        self.recorder: Recorder | None = None
        self._connect = sqlite3.connect

    def connect(self, *args: object, **kwargs: object) -> sqlite3.Connection:
        self.recorder = Recorder(self._connect(*args, **kwargs))  # type: ignore[arg-type]
        return self.recorder  # type: ignore[return-value]

    def __enter__(self) -> Tracing:
        sqlite3.connect = self.connect  # type: ignore[assignment]
        return self

    def __exit__(self, *_: object) -> None:
        sqlite3.connect = self._connect  # type: ignore[assignment]


def _load_baseline(rev: str, scratch: Path) -> ModuleType:
    source = subprocess.run(
        ["git", "-C", str(ROOT), "show", f"{rev}:{TARGET.as_posix()}"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    path = scratch / "provider_baseline.py"
    path.write_text(source, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("s36_t04_provider_baseline", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("could not load the baseline provider module")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _load_candidate() -> type:
    sys.path.insert(0, str(ROOT / "src"))
    from codology.adapters.sqlite.provider import SQLiteProvider

    return SQLiteProvider


def _make_database(scratch: Path, fixture: str) -> Path:
    path = scratch / f"{fixture}.sqlite3"
    connection = sqlite3.connect(path)
    try:
        connection.executescript(SCHEMA)
        rows = list(ROWS) + ([DUPLICATE_ROW] if fixture == "duplicate_key" else [])
        connection.executemany(
            "INSERT INTO purchase_orders "
            "(id, tenant, scope, status, approved_amount, created_at, version) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        lifecycle = [
            row for row in LIFECYCLE if not (fixture == "missing_state" and row[2] == "PO-5")
        ]
        connection.executemany(
            "INSERT INTO codology_host_key_registry "
            "(definition_identity, tenant, canonical_key, state) VALUES (?, ?, ?, ?)",
            lifecycle,
        )
        connection.commit()
    finally:
        connection.close()
    return path


def build_cases() -> dict[str, Any]:
    """One request set per fixture; the caller fills in the active claim."""
    from codology import DefinitionKey
    from codology.money import MinorMoney
    from codology.read.mapping import ResourceBinding
    from codology.read.query import (
        AllOf,
        Comparison,
        CursorPosition,
        LinkBinding,
        OrderBy,
        QueryRequest,
        ReadGrant,
    )

    binding = ResourceBinding(
        ORDER,
        DEFINITION,
        "purchase_orders",
        ("status", "approved_amount"),
        currency=CURRENCY,
        tenant_column="tenant",
        scope_column="scope",
        links=(
            LinkBinding("budget", BUDGET, "internal", "budget_id"),
            LinkBinding("budget_view", BUDGET, "navigable", "budget_id"),
        ),
    )
    definition = DefinitionKey(ORDER, DEFINITION)
    pending = Comparison("status", "==", "PENDING_APPROVAL")
    unsupported = Comparison("status", "==", "P%")
    object.__setattr__(unsupported, "op", "like")
    money = AllOf(
        (
            Comparison("status", "==", "APPROVED"),
            Comparison(
                "approved_amount",
                "==",
                MinorMoney.from_decimal(Decimal("40000"), CURRENCY),
            ),
        )
    )

    def grant(scopes: tuple[str, ...] = ("team1",)) -> ReadGrant:
        return ReadGrant("alice", definition, "A", scopes, "purchase_order.read")

    def request(**kwargs: Any) -> QueryRequest:
        base = dict(
            definition=definition,
            grant=grant(),
            predicate=None,
            order=OrderBy("created_at"),
            after=None,
            limit=10,
            count_requested=False,
            traverse=None,
            cursor_scope="scope-a",
        )
        base.update(kwargs)
        return QueryRequest(**base)

    return {
        "binding": binding,
        "request": request,
        "grant": grant,
        "pending": pending,
        "cases": {
            "plain": request(),
            "plain_count": request(count_requested=True),
            "pending_page": request(predicate=pending, limit=1, count_requested=True),
            "pending_page2": request(
                predicate=pending,
                limit=1,
                count_requested=True,
                after=CursorPosition(2, "PO-1"),
            ),
            "desc_after": request(
                predicate=pending,
                order=OrderBy("created_at", "desc"),
                limit=1,
                count_requested=True,
                after=CursorPosition(3, "PO-6"),
            ),
            "null_order_after": request(
                order=OrderBy("approved_amount"),
                limit=2,
                after=CursorPosition(None, "PO-1"),
            ),
            "null_order_plain": request(order=OrderBy("approved_amount"), limit=2),
            "money": request(predicate=money, limit=5, count_requested=True),
            "unsupported_op": request(predicate=unsupported),
            "unreadable_field": request(predicate=Comparison("secret", "==", "x")),
            "bad_predicate_type": request(predicate=object()),
            "traverse_internal": request(traverse="budget"),
            "traverse_navigable": request(traverse="budget_view"),
            "traverse_unmapped": request(traverse="missing"),
            "scope_denied": request(grant=grant(("team9",)), count_requested=True),
            "no_count": request(predicate=pending, limit=2),
        },
    }


def build_active_cases(path: Path, cases: dict[str, Any]) -> dict[str, QueryRequest]:
    from codology.adapters.sqlite.storage import StorageIdentity
    from codology.read.query import (
        ACTIVE_SET_DEFINITION_COLUMN,
        ACTIVE_SET_KEY_COLUMN,
        ACTIVE_SET_KNOWN_STATES,
        ACTIVE_SET_STATE_COLUMN,
        ACTIVE_SET_TABLE,
        ACTIVE_SET_TENANT_COLUMN,
        ActiveSetFilter,
        CursorPosition,
    )

    def claim(known_states: tuple[str, ...]) -> ActiveSetFilter:
        return ActiveSetFilter(
            definition_identity=ORDER,
            state_table=ACTIVE_SET_TABLE,
            definition_column=ACTIVE_SET_DEFINITION_COLUMN,
            tenant_column=ACTIVE_SET_TENANT_COLUMN,
            key_column=ACTIVE_SET_KEY_COLUMN,
            state_column=ACTIVE_SET_STATE_COLUMN,
            active_state="active",
            known_states=known_states,
            storage=StorageIdentity.of(path),
        )

    request = cases["request"]
    active = claim(ACTIVE_SET_KNOWN_STATES)
    return {
        "active_page": request(active=active, limit=2, count_requested=True),
        "active_cursor": request(
            active=active,
            limit=2,
            count_requested=True,
            after=CursorPosition(2, "PO-1"),
        ),
        "active_bad_claim": request(active=claim(("active",))),
    }


def _make_provider(path: Path, provider: type, binding: Any) -> Any:
    return provider(path, SESSION, (binding,))


def _describe(outcome: tuple[Any, ...]) -> str:
    if outcome[0] == "raise":
        return f"raise:{outcome[1]}"
    rows, count, cursor = outcome[1], outcome[2], outcome[3]
    return f"page:rows={len(rows)},count={count},cursor={'none' if cursor is None else 'set'}"


def _run(provider: type, path: Path, binding: Any, request: QueryRequest) -> tuple[Any, ...]:
    instance = _make_provider(path, provider, binding)
    tracing = Tracing()
    with tracing:
        try:
            page = instance.fetch(request)
            outcome: tuple[Any, ...] = (
                "ok",
                tuple((row.key, row.instance_version, dict(row.values)) for row in page.rows),
                page.count,
                page.next_cursor,
            )
        except Exception as exc:  # noqa: BLE001 - parity compares refusals too
            outcome = ("raise", type(exc).__name__, str(exc))
    calls = tuple(tracing.recorder.calls) if tracing.recorder is not None else ()
    return outcome, calls


def run_parity(base_rev: str) -> dict[str, Any]:
    sys.path.insert(0, str(ROOT / "src"))
    scratch = Path(tempfile.mkdtemp(prefix="s36-t04-parity-", dir=ROOT / ".tmp"))
    baseline = _load_baseline(base_rev, scratch)
    candidate = _load_candidate()
    cases = build_cases()
    comparisons: list[dict[str, Any]] = []
    mismatches: list[dict[str, Any]] = []

    for fixture in FIXTURES:
        path = _make_database(scratch, fixture)
        requests = dict(cases["cases"])
        requests.update(build_active_cases(path, cases))
        for scenario, request in requests.items():
            before = _run(baseline.SQLiteProvider, path, cases["binding"], request)
            after = _run(candidate, path, cases["binding"], request)
            identical = before == after
            record = {
                "fixture": fixture,
                "scenario": scenario,
                "status": "identical" if identical else "mismatch",
                "outcome": _describe(after[0]),
                "statement_count": len(after[1]),
            }
            comparisons.append(record)
            if not identical:
                mismatches.append(
                    {
                        **record,
                        "before": repr(before),
                        "after": repr(after),
                    }
                )

    provider_source = (ROOT / TARGET).read_bytes()
    shutil.rmtree(scratch, ignore_errors=True)
    reference = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "--short=7", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    return {
        "task": "S36-T04",
        "attempt": "S36-T04-A1",
        "harness": "artifacts/sprint-36/workers/S36-T04-A1-parity.py",
        "base_rev": base_rev,
        "head_rev": reference,
        "candidate_sha256": hashlib.sha256(provider_source).hexdigest(),
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "fixtures": list(FIXTURES),
        "scenario_count": len(cases["cases"]) + 3,
        "comparison_count": len(comparisons),
        "identical": len(comparisons) - len(mismatches),
        "mismatches": len(mismatches),
        "result": "PASS" if not mismatches else "FAIL",
        "comparisons": comparisons,
        "mismatch_details": mismatches,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-rev", default=DEFAULT_BASE_REV)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    arguments = parser.parse_args()
    (ROOT / ".tmp").mkdir(exist_ok=True)
    result = run_parity(arguments.base_rev)
    arguments.output.write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(
        f"{result['result']}: {result['identical']}/{result['comparison_count']} "
        f"identical; wrote {arguments.output}"
    )
    return 0 if result["result"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
