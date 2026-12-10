"""Operator backup/restore/anchor helpers for restore-open lanes.

Parent-side only: consistent backups through the SQLite backup API,
restore into a fresh scratch root, live authority/trust attachment,
and read-only anchor comparison. Nothing here runs in a child.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import cast

from durable_workflows_observers import proc_observe, proc_record
from pending_restart_support import (
    CandidatePair,
    run_child,
)

from examples.procurement_finance import approval_runtime

RESOLVER_B_HOST = "budget-resolver-b"
ISSUER_B_HOST = "budget-issuer-b"
NAMESPACE = "durable-budget-namespace"
APPROVER = "finance-approver"
PROC_TENANT = "tenant-a"
PROC_SCOPE = "team-1"
APPROVE_IDENTITY = approval_runtime.APPROVE_KEY.identity

APPROVAL_PENDING_ORDER = ("PENDING_APPROVAL", None, 120_000, 1)
APPROVAL_PENDING_BUDGET = (100_000, 0, None, None, None, None, None, 1)
APPROVAL_LIMIT = ("B-1", 200_000, 2)
APPROVAL_ORDER = ("APPROVED", 120_000, 120_000, 2)
APPROVAL_BUDGET = (100_000, 120_000, 80_000, "BL-1", 2, 200_000, 120_000, 2)
FAST_ORDER = ("APPROVED", 40_000, 40_000, 2)
FAST_BUDGET = (100_000, 40_000, 60_000, "BL-1", 1, 100_000, 40_000, 2)
FAST_LIMIT = ("B-1", 100_000, 1)

CASES: list[dict[str, object]] = []


def record_case(claim_id: str, **extra: object) -> None:
    CASES.append({"claim_id": claim_id, "verdict": "PASS", **extra})


def ro_connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    connection.execute("PRAGMA query_only = ON")
    return connection


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def jsonable(value: object) -> object:
    if isinstance(value, tuple):
        items = cast(tuple[object, ...], value)
        return [jsonable(item) for item in items]
    if isinstance(value, list):
        entries = cast(list[object], value)
        return [jsonable(item) for item in entries]
    if isinstance(value, dict):
        mapping = cast(dict[str, object], value)
        return {str(k): jsonable(v) for k, v in mapping.items()}
    return value


def backup_db(source: Path, destination: Path) -> None:
    """Consistent backup through the SQLite backup API (never a file copy)."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        destination.unlink()
    with (
        closing(sqlite3.connect(f"file:{source}?mode=ro", uri=True)) as src,
        closing(sqlite3.connect(destination)) as dst,
    ):
        src.backup(dst)


def table_hashes(path: Path) -> dict[str, str]:
    with closing(ro_connect(path)) as connection:
        tables = [
            str(r[0])
            for r in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
            ).fetchall()
        ]
        hashes: dict[str, str] = {}
        for table in tables:
            columns = [
                str(r[1]) for r in connection.execute(f'PRAGMA table_info("{table}")').fetchall()
            ]
            order_by = ", ".join(f'"{column}"' for column in columns)
            digest = hashlib.sha256()
            digest.update(table.encode())
            query = f'SELECT * FROM "{table}" ORDER BY {order_by}'
            for row in connection.execute(query).fetchall():
                digest.update(repr(tuple(row)).encode())
            hashes[table] = digest.hexdigest()
    return hashes


def db_integrity(path: Path) -> tuple[str, list[tuple[object, ...]]]:
    with closing(ro_connect(path)) as connection:
        check = [str(r[0]) for r in connection.execute("PRAGMA integrity_check").fetchall()]
        fk = [tuple(r) for r in connection.execute("PRAGMA foreign_key_check").fetchall()]
    return (",".join(check), fk)


def closure_files(root: Path) -> dict[str, str]:
    closure = root / "closure"
    if not closure.is_dir():
        return {}
    return {
        path.relative_to(closure).as_posix(): sha256_file(path)
        for path in sorted(closure.rglob("*"))
        if path.is_file()
    }


def live_file_hashes(root: Path) -> dict[str, object]:
    hashes: dict[str, object] = {}
    for name in (
        "business.sqlite3",
        "durable-locators.sqlite3",
        "authority.sqlite3",
        "resolver-trust.sqlite3",
    ):
        path = root / name
        hashes[name] = sha256_file(path) if path.is_file() else None
    hashes["closure"] = closure_files(root)
    return hashes


def approver_grant_present(authority_path: Path) -> bool:
    with closing(ro_connect(authority_path)) as connection:
        row = connection.execute(
            "SELECT COUNT(*) FROM permission_grant g "
            "JOIN membership m ON m.membership_id = g.membership_id "
            "WHERE m.account_id = ? AND m.tenant_id = ? AND m.status = 'active' "
            "AND g.operation = 'approval' AND g.definition = ? "
            "AND g.action = 'approve' AND g.scope = ?",
            (APPROVER, PROC_TENANT, APPROVE_IDENTITY, PROC_SCOPE),
        ).fetchone()
    return bool(row and int(row[0]) > 0)


def enrollment_rows(root: Path) -> list[tuple[object, ...]]:
    with closing(ro_connect(root / "resolver-trust.sqlite3")) as connection:
        return [
            tuple(r)
            for r in connection.execute(
                "SELECT host_id, role, namespace, audience FROM host_enrollment "
                "ORDER BY host_id, role"
            ).fetchall()
        ]


def registry_rows(root: Path) -> list[tuple[object, ...]]:
    with closing(ro_connect(root / "business.sqlite3")) as connection:
        return [
            tuple(r)
            for r in connection.execute(
                "SELECT definition_identity, tenant, canonical_key, state "
                "FROM codology_host_key_registry "
                "ORDER BY definition_identity, tenant, canonical_key"
            ).fetchall()
        ]


def pending_rows(root: Path) -> list[dict[str, object]]:
    with closing(ro_connect(root / "business.sqlite3")) as connection:
        rows = connection.execute(
            "SELECT request_key, execution_id, status, payload FROM ledger_entry "
            "ORDER BY request_key"
        ).fetchall()
    pending: list[dict[str, object]] = []
    for request_key, execution_id, status, payload in rows:
        document = cast(dict[str, object], json.loads(str(payload or "{}")))
        closure = cast(dict[str, object], json.loads(str(document.get("closure") or "{}")))
        root_doc = cast(dict[str, object], json.loads(str(closure.get("root") or "{}")))
        pending.append(
            {
                "request_key": str(request_key),
                "execution_id": str(execution_id),
                "status": str(status),
                "sealed_revision": str(closure.get("revision") or ""),
                "closure_root_digest": str(root_doc.get("digest") or ""),
            }
        )
    return pending


def anchor_observe(root: Path, locator: str, audience: str = RESOLVER_B_HOST) -> dict[str, object]:
    """Stop-point anchor over one world root, judged read-only."""
    business = root / "business.sqlite3"
    locators = root / "durable-locators.sqlite3"
    business_integrity, business_fk = db_integrity(business)
    locators_integrity, locators_fk = db_integrity(locators)
    record = proc_record(root, locator, audience)
    return {
        "closure_files": closure_files(root),
        "tables_business": table_hashes(business),
        "tables_locators": table_hashes(locators),
        "integrity": {
            "business.sqlite3": business_integrity,
            "durable-locators.sqlite3": locators_integrity,
        },
        "foreign_key_check": {
            "business.sqlite3": business_fk,
            "durable-locators.sqlite3": locators_fk,
        },
        "snapshot": jsonable(proc_observe(root, "field")),
        "registry": jsonable(registry_rows(root)),
        "pending": pending_rows(root),
        "locator_record": jsonable(record),
        "enrollment": jsonable(enrollment_rows(root)),
        "approver_grant_present": approver_grant_present(root / "authority.sqlite3"),
        "tables_authority": table_hashes(root / "authority.sqlite3"),
        "tables_trust": table_hashes(root / "resolver-trust.sqlite3"),
    }


def anchor_diff(left: object, right: object, prefix: str = "") -> list[str]:
    if isinstance(left, dict) and isinstance(right, dict):
        left_map = cast(dict[str, object], left)
        right_map = cast(dict[str, object], right)
        paths: list[str] = []
        for key in sorted(set(left_map) | set(right_map)):
            path = f"{prefix}.{key}" if prefix else str(key)
            if key not in left_map or key not in right_map:
                paths.append(path)
            else:
                paths.extend(anchor_diff(left_map[key], right_map[key], path))
        return paths
    if isinstance(left, list) and isinstance(right, list):
        left_list = cast(list[object], left)
        right_list = cast(list[object], right)
        if len(left_list) != len(right_list):
            return [prefix]
        paths = []
        for index, (a, b) in enumerate(zip(left_list, right_list, strict=True)):
            paths.extend(anchor_diff(a, b, f"{prefix}[{index}]"))
        return paths
    return [] if left == right else [prefix]


def take_backup(work: Path, backup_dir: Path) -> None:
    """Stop-point backup: backup API for DBs, per-file digests for closure."""
    backup_dir.mkdir(parents=True)
    backup_db(work / "business.sqlite3", backup_dir / "business.sqlite3")
    backup_db(work / "durable-locators.sqlite3", backup_dir / "durable-locators.sqlite3")
    if (work / "closure").is_dir():
        shutil.copytree(work / "closure", backup_dir / "closure")


def backup_file_hashes(backup_dir: Path) -> dict[str, object]:
    return {
        "business.sqlite3": sha256_file(backup_dir / "business.sqlite3"),
        "durable-locators.sqlite3": sha256_file(backup_dir / "durable-locators.sqlite3"),
        "closure": closure_files(backup_dir),
    }


def restore_backup(backup_dir: Path, scratch: Path) -> None:
    """Install backup artifacts into a root that did not exist before."""
    assert not scratch.exists(), scratch
    scratch.mkdir(parents=True)
    shutil.copy2(backup_dir / "business.sqlite3", scratch / "business.sqlite3")
    shutil.copy2(backup_dir / "durable-locators.sqlite3", scratch / "durable-locators.sqlite3")
    if (backup_dir / "closure").is_dir():
        shutil.copytree(backup_dir / "closure", scratch / "closure")


def attach_live_inputs(live: Path, scratch: Path) -> None:
    """Attach the current live authority/trust stores (never the snapshot)."""
    for name in ("authority.sqlite3", "resolver-trust.sqlite3"):
        backup_db(live / name, scratch / name)


def seed_locator(pair: CandidatePair, work: Path, options: dict[str, object]) -> tuple[int, str]:
    pid, seeded = run_child(pair, "seed_issue", work, options)
    assert seeded["status"] == "ISSUED", seeded
    return pid, str(seeded["locator"])


def pending_world(
    pair: CandidatePair,
    work: Path,
    *,
    operation_ref: str,
    request_key: str,
) -> tuple[dict[str, int], str, str, str]:
    pids: dict[str, int] = {}
    pids["seed_issue"], locator = seed_locator(
        pair,
        work,
        {
            "settlement": 120_000,
            "ceiling": 200_000,
            "operation_ref": operation_ref,
            "resolver": "b",
        },
    )
    pids["invoke"], invoked = run_child(
        pair,
        "invoke",
        work,
        {"resolver": "b", "request_key": request_key, "reason": "budget confirmed"},
        locator=locator,
    )
    assert invoked["status"] == "AWAITING_APPROVAL", invoked
    return pids, locator, str(invoked["execution_id"]), request_key


def resume_body(event: object) -> dict[str, object]:
    mapping = cast(dict[str, object], event)
    return cast(dict[str, object], mapping.get("body") or {})


def resume_reply(report: dict[str, object]) -> dict[str, object]:
    events = cast(list[dict[str, object]], report.get("events") or [])
    return next(e for e in events if "resume" in e)


def reply_events(report: dict[str, object]) -> list[dict[str, object]]:
    return cast(list[dict[str, object]], report.get("events") or [])


def decide_resume_child(
    pair: CandidatePair, work: Path, execution_id: str, options: dict[str, object]
) -> tuple[int, dict[str, object]]:
    return run_child(
        pair, "decide_resume", work, {"resolver": "b", **options}, execution_id=execution_id
    )


def assert_pending_snapshot(root: Path) -> dict[str, object]:
    snapshot = proc_observe(root, "field")
    assert snapshot["order"] == APPROVAL_PENDING_ORDER, snapshot
    assert snapshot["budget"] == APPROVAL_PENDING_BUDGET, snapshot
    assert snapshot["limit"] == APPROVAL_LIMIT, snapshot
    return snapshot
