"""Active typed count/page/cursor over Procurement FIELD after restore.

The parent acts as lab host-operator exactly as in the restore-open lane:
writer children exit, spare budget rows are seeded and retired/purged
through the real host key registry on the live database, a consistent
backup is taken through the SQLite backup API, and the backup is restored
into a fresh scratch root with the live authority/trust stores attached.

Only then does an installed candidate child open the restored copy — with
the public typed read gate for ``finance.budget`` — and walk its pages.
The expected set is computed independently on separate read-only
connections from the raw ``budget_doc`` rows plus the committed registry
states (backup file, restored scratch and live stop point are compared
before any child read). Fault variants run on their own scratch copies:
a raw reinsertion of the purged key must stay excluded by its tombstone,
and a registry row deleted behind the host's back must refuse the typed
read outright instead of returning a partial set.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import cast

import pytest
from pending_restart_support import (
    PINNED_REVISION,
    CandidatePair,
    Provisioned,
    pair_facts,
)
from restore_open_support import (
    PROC_SCOPE,
    PROC_TENANT,
    anchor_diff,
    anchor_observe,
    attach_live_inputs,
    backup_db,
    live_file_hashes,
    registry_rows,
    restore_backup,
    ro_connect,
    seed_locator,
    take_backup,
)

from codology.adapters.sqlite.storage import StorageBoundProvider
from codology.host.authority.keys import HostKeyRegistry
from codology.read.typed_object import KeyEntry
from conformance.field_fixture import field_provider
from examples.atomic_approval.wiring import BUDGET_KEY, ORDER_KEY

_CHILD = Path(__file__).with_name("restore_typed_read_child.py")
TENANT_B = "tenant-b"
EXPECTED_INVENTORY = [
    ["argon2-cffi", "25.1.0"],
    ["argon2-cffi-bindings", "26.2.0"],
    ["cffi", "2.1.1"],
    ["codology", "0.1.0"],
    ["pycparser", "3.12"],
]

CASES: list[dict[str, object]] = []


def _record(claim_id: str, **extra: object) -> None:
    CASES.append({"claim_id": claim_id, "verdict": "PASS", **extra})


def _clean_environment() -> dict[str, str]:
    environment = os.environ.copy()
    for key in ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "VIRTUAL_ENV"):
        environment.pop(key, None)
    environment["PYTHONNOUSERSITE"] = "1"
    environment["UV_NO_INDEX"] = "1"
    return environment


def _sha256(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _typed_child(
    pair: CandidatePair, root: Path, tenant: str, *, limit: int = 2
) -> tuple[int, dict[str, object]]:
    """Stage the typed-read child into the candidate app and run it once."""
    shutil.copy2(_CHILD, pair.app / _CHILD.name)
    process = subprocess.Popen(
        [
            str(pair.python),
            "-I",
            str(pair.app / _CHILD.name),
            "--root",
            str(root),
            "--tenant",
            tenant,
            "--limit",
            str(limit),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=pair.app,
        env=_clean_environment(),
    )
    pid = process.pid
    stdout, stderr = process.communicate()
    assert process.returncode == 0, stderr[-3000:]
    report = cast(dict[str, object], json.loads(stdout.strip().splitlines()[-1]))
    assert report["origin_in_site_packages"] is True, report
    assert report["inventory"] == EXPECTED_INVENTORY, report
    assert report["layout"] == "field" and report["phase"] == "typed_read", report
    assert report["tenant"] == tenant, report
    return pid, report


def _oracle(database: Path, tenant: str) -> dict[str, object]:
    """Expected active set from raw rows + registry states, read-only."""
    with closing(ro_connect(database)) as connection:
        rows = [
            (str(key), int(ceiling), int(rev))
            for key, ceiling, rev in connection.execute(
                "SELECT budget_key, ceiling_minor, rev FROM budget_doc "
                "WHERE tenant_id = ? AND scope_id = ? ORDER BY ceiling_minor, budget_key",
                (tenant, PROC_SCOPE),
            ).fetchall()
        ]
        states = {
            (str(definition), str(row_tenant), str(key)): str(state)
            for definition, row_tenant, key, state in connection.execute(
                "SELECT definition_identity, tenant, canonical_key, state "
                "FROM codology_host_key_registry"
            ).fetchall()
        }
    active = [
        (key, ceiling, rev)
        for key, ceiling, rev in rows
        if states.get((BUDGET_KEY.identity, tenant, key)) == "active"
    ]
    pages = [active[index : index + 2] for index in range(0, len(active), 2)] or [[]]
    return {
        "rows": [list(row) for row in rows],
        "states": {
            f"{definition}|{row_tenant}|{key}": state
            for (definition, row_tenant, key), state in sorted(states.items())
            if definition == BUDGET_KEY.identity and row_tenant == tenant
        },
        "active_keys": [key for key, _, _ in active],
        "active_revisions": [rev for _, _, rev in active],
        "active_ceilings": [ceiling for _, ceiling, _ in active],
        "count": len(active),
        "pages": [[key for key, _, _ in page] for page in pages],
    }


def _pages_view(pages: object) -> list[dict[str, object]]:
    return cast(list[dict[str, object]], pages)


@pytest.fixture(autouse=True, scope="session")
def _write_typed_report() -> Iterator[None]:
    yield
    report_path = os.environ.get("CODOLOGY_RESTORE_TYPED_READ_REPORT")
    if report_path:
        payload = {
            "pinned_revision": PINNED_REVISION,
            "domain": "procurement_finance",
            "layout": "field",
            "definition": BUDGET_KEY.identity,
            "claims": CASES,
        }
        Path(report_path).write_text(
            json.dumps(payload, sort_keys=True, indent=1) + "\n", encoding="utf-8"
        )


@pytest.fixture
def work_root(tmp_path: Path) -> Iterator[Path]:
    root = tmp_path / "restore-typed-read"
    root.mkdir(parents=True, exist_ok=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_active_typed_read_survives_restore(provisioned_pair: Provisioned, work_root: Path) -> None:
    baseline = provisioned_pair.pairs["baseline"]
    live = work_root / "typed-live"
    live.mkdir(parents=True)
    seed_pid, locator = seed_locator(
        baseline, live, {"settlement": 40_000, "operation_ref": "op-restore-typed"}
    )

    # Parent-side operator seeding before the stop point, as in the
    # restore-open lane: active neighbors around the seeded B-1, one
    # retained retired row (B-2), one purged row (B-3, deleted by purge
    # with only its registry tombstone remaining), same-key canaries for
    # tenant-b, and a same-key order canary under a different definition.
    database = live / "business.sqlite3"
    spares_a = (("B-0", 10_000), ("B-2", 50_000), ("B-3", 75_000), ("B-4", 200_000))
    canaries_b = (("B-2", 30_000), ("B-3", 50_000))
    with closing(sqlite3.connect(database)) as connection:
        for key, ceiling in (*spares_a, *canaries_b):
            tenant = PROC_TENANT if (key, ceiling) in spares_a else TENANT_B
            connection.execute(
                "INSERT INTO budget_doc (budget_key, tenant_id, scope_id, ceiling_minor, "
                "reserved_minor, rev) VALUES (?, ?, ?, ?, 0, 1)",
                (key, tenant, PROC_SCOPE, ceiling),
            )
        connection.execute(
            "INSERT INTO po_doc (po_key, tenant_id, scope_id, po_status, approved_amt, "
            "po_settlement_minor, created_epoch, rev) "
            "VALUES ('B-2', ?, ?, 'PENDING_APPROVAL', NULL, 0, 9, 1)",
            (PROC_TENANT, PROC_SCOPE),
        )
        connection.commit()
    registry = HostKeyRegistry(
        cast(StorageBoundProvider, field_provider(database)), (BUDGET_KEY, ORDER_KEY)
    )
    registry.issue(KeyEntry(BUDGET_KEY, PROC_TENANT, "B-1"))
    registry.issue(KeyEntry(BUDGET_KEY, TENANT_B, "B-9"))
    for key, _ in spares_a:
        registry.issue(KeyEntry(BUDGET_KEY, PROC_TENANT, key))
    for key, _ in canaries_b:
        registry.issue(KeyEntry(BUDGET_KEY, TENANT_B, key))
    registry.issue(KeyEntry(ORDER_KEY, PROC_TENANT, "B-2"))
    registry.retire(KeyEntry(BUDGET_KEY, PROC_TENANT, "B-2"), expected_revision=1)
    registry.retire(KeyEntry(BUDGET_KEY, PROC_TENANT, "B-3"), expected_revision=1)
    registry.purge(KeyEntry(BUDGET_KEY, PROC_TENANT, "B-3"))

    expected_registry = [
        (BUDGET_KEY.identity, PROC_TENANT, "B-0", "active"),
        (BUDGET_KEY.identity, PROC_TENANT, "B-1", "active"),
        (BUDGET_KEY.identity, PROC_TENANT, "B-2", "retired"),
        (BUDGET_KEY.identity, PROC_TENANT, "B-3", "purged"),
        (BUDGET_KEY.identity, PROC_TENANT, "B-4", "active"),
        (BUDGET_KEY.identity, TENANT_B, "B-2", "active"),
        (BUDGET_KEY.identity, TENANT_B, "B-3", "active"),
        (BUDGET_KEY.identity, TENANT_B, "B-9", "active"),
        (ORDER_KEY.identity, PROC_TENANT, "B-2", "active"),
    ]
    expected_registry.sort()
    assert sorted(tuple(row) for row in registry_rows(live)) == expected_registry

    oracle_live_a = _oracle(database, PROC_TENANT)
    oracle_live_b = _oracle(database, TENANT_B)
    assert oracle_live_a["active_keys"] == ["B-0", "B-1", "B-4"], oracle_live_a
    assert oracle_live_a["count"] == 3, oracle_live_a
    assert oracle_live_b["active_keys"] == ["B-2", "B-3", "B-9"], oracle_live_b
    assert oracle_live_b["count"] == 3, oracle_live_b

    anchor_live = anchor_observe(live, locator, audience="budget-resolver")
    live_hashes_at_stop = live_file_hashes(live)
    backup_dir = work_root / "typed-backup"
    take_backup(live, backup_dir)
    scratch = work_root / "typed-scratch"
    restore_backup(backup_dir, scratch)
    attach_live_inputs(live, scratch)
    anchor_restored = anchor_observe(scratch, locator, audience="budget-resolver")
    assert anchor_diff(anchor_live, anchor_restored) == [], anchor_diff(
        anchor_live, anchor_restored
    )

    oracle_backup_a = _oracle(backup_dir / "business.sqlite3", PROC_TENANT)
    oracle_scratch_a = _oracle(scratch / "business.sqlite3", PROC_TENANT)
    oracle_scratch_b = _oracle(scratch / "business.sqlite3", TENANT_B)
    assert oracle_backup_a == oracle_live_a == oracle_scratch_a
    assert oracle_scratch_b == oracle_live_b
    with closing(ro_connect(scratch / "business.sqlite3")) as connection:
        order_canary = connection.execute(
            "SELECT po_key, tenant_id, scope_id FROM po_doc WHERE po_key = 'B-2'"
        ).fetchall()
    assert [tuple(row) for row in order_canary] == [("B-2", PROC_TENANT, PROC_SCOPE)]

    _record(
        "typed_read_anchor_matches_backup_oracle",
        stop_barrier="writers_stopped_before_backup",
        fault_barrier="retire_purge_before_stop_on_live_registry",
        backup_method="sqlite_backup_api",
        seed_pid=seed_pid,
        anchor_diff_fields=[],
        registry_rows=[list(row) for row in expected_registry],
        oracle_tenant_a=oracle_scratch_a,
        oracle_tenant_b=oracle_scratch_b,
        order_canary_present=True,
        candidate=pair_facts(baseline),
        wheel_digest=provisioned_pair.wheel_digest,
        build_digests=list(provisioned_pair.build_digests),
        child_digest=_sha256(_CHILD),
    )

    # Public typed read on the restored copy, inside the installed child.
    pid_a, read_a = _typed_child(baseline, scratch, PROC_TENANT)
    assert read_a["refused"] is False, read_a
    assert read_a["keys"] == oracle_scratch_a["active_keys"], read_a
    assert read_a["counts"] == [3, 3], read_a
    pages_a = _pages_view(read_a["pages"])
    assert [page["keys"] for page in pages_a] == oracle_scratch_a["pages"], pages_a
    assert pages_a[0]["has_cursor"] is True and pages_a[1]["has_cursor"] is False, pages_a
    flat_revisions = [rev for page in pages_a for rev in cast(list[object], page["revisions"])]
    flat_ceilings = [value for page in pages_a for value in cast(list[object], page["ceilings"])]
    assert flat_revisions == oracle_scratch_a["active_revisions"], pages_a
    assert flat_ceilings == oracle_scratch_a["active_ceilings"], pages_a

    _record(
        "active_typed_walk_after_restore",
        tenant=PROC_TENANT,
        child_pid=pid_a,
        pages=pages_a,
        keys=read_a["keys"],
        counts=read_a["counts"],
        candidate=pair_facts(baseline),
        wheel_digest=provisioned_pair.wheel_digest,
    )

    # Same canonical keys under tenant-b stay active there: exclusion is
    # exact (definition, tenant, key), never key-only.
    pid_b, read_b = _typed_child(baseline, scratch, TENANT_B)
    assert read_b["refused"] is False, read_b
    assert read_b["keys"] == oracle_scratch_b["active_keys"], read_b
    assert read_b["counts"] == [3, 3], read_b
    pages_b = _pages_view(read_b["pages"])
    assert [page["keys"] for page in pages_b] == oracle_scratch_b["pages"], pages_b

    _record(
        "same_key_other_tenant_canary_isolated",
        tenant=TENANT_B,
        child_pid=pid_b,
        pages=pages_b,
        keys=read_b["keys"],
        counts=read_b["counts"],
        candidate=pair_facts(baseline),
        wheel_digest=provisioned_pair.wheel_digest,
    )

    # Fault variant 1: a raw row reinserted under the purged key on a
    # scratch copy. The durable tombstone must keep it out of the typed
    # set (known state, so no refusal) — absence alone proves nothing.
    rogue = work_root / "typed-rogue"
    rogue.mkdir(parents=True)
    backup_db(scratch / "business.sqlite3", rogue / "business.sqlite3")
    with closing(sqlite3.connect(rogue / "business.sqlite3")) as connection:
        connection.execute(
            "INSERT INTO budget_doc (budget_key, tenant_id, scope_id, ceiling_minor, "
            "reserved_minor, rev) VALUES ('B-3', ?, ?, 75000, 0, 1)",
            (PROC_TENANT, PROC_SCOPE),
        )
        connection.commit()
    oracle_rogue = _oracle(rogue / "business.sqlite3", PROC_TENANT)
    rogue_rows = cast(list[list[object]], oracle_rogue["rows"])
    rogue_states = cast(dict[str, object], oracle_rogue["states"])
    assert ["B-3", 75_000, 1] in rogue_rows, oracle_rogue
    assert rogue_states[f"{BUDGET_KEY.identity}|{PROC_TENANT}|B-3"] == "purged"
    assert oracle_rogue["active_keys"] == oracle_scratch_a["active_keys"], oracle_rogue
    pid_rogue, read_rogue = _typed_child(baseline, rogue, PROC_TENANT)
    assert read_rogue["refused"] is False, read_rogue
    assert read_rogue["keys"] == oracle_scratch_a["active_keys"], read_rogue
    assert read_rogue["counts"] == [3, 3], read_rogue

    _record(
        "purged_tombstone_excludes_reinserted_row",
        tenant=PROC_TENANT,
        child_pid=pid_rogue,
        rogue_rows=oracle_rogue["rows"],
        keys=read_rogue["keys"],
        counts=read_rogue["counts"],
        candidate=pair_facts(baseline),
        wheel_digest=provisioned_pair.wheel_digest,
    )

    # Fault variant 2: registry proof deleted for an active row. The
    # typed read must refuse the whole request, never serve the rest.
    corrupt = work_root / "typed-corrupt"
    corrupt.mkdir(parents=True)
    backup_db(scratch / "business.sqlite3", corrupt / "business.sqlite3")
    with closing(sqlite3.connect(corrupt / "business.sqlite3")) as connection:
        deleted = connection.execute(
            "DELETE FROM codology_host_key_registry WHERE definition_identity = ? "
            "AND tenant = ? AND canonical_key = 'B-4'",
            (BUDGET_KEY.identity, PROC_TENANT),
        )
        assert deleted.rowcount == 1
        connection.commit()
    oracle_corrupt = _oracle(corrupt / "business.sqlite3", PROC_TENANT)
    corrupt_rows = cast(list[list[object]], oracle_corrupt["rows"])
    corrupt_states = cast(dict[str, object], oracle_corrupt["states"])
    assert ["B-4", 200_000, 1] in corrupt_rows, oracle_corrupt
    assert f"{BUDGET_KEY.identity}|{PROC_TENANT}|B-4" not in corrupt_states
    pid_corrupt, read_corrupt = _typed_child(baseline, corrupt, PROC_TENANT)
    assert read_corrupt["refused"] is True, read_corrupt
    assert read_corrupt["pages"] == [] and read_corrupt["keys"] == [], read_corrupt

    _record(
        "corrupt_registry_refuses_typed_read",
        tenant=PROC_TENANT,
        child_pid=pid_corrupt,
        error=read_corrupt["error"],
        candidate=pair_facts(baseline),
        wheel_digest=provisioned_pair.wheel_digest,
    )

    assert live_file_hashes(live) == live_hashes_at_stop
