"""Governed read and creation lanes on the installed candidate.

The parent builds one non-editable candidate environment through the shared
pair fixture, stages byte-pinned copies of the example applications beside
the child script, and runs every gated operation inside that installed
interpreter. Expected values come from hand-written physical maps and seed
contracts in this file; the parent then re-reads each database through a
fresh read-only connection and judges rows, registry states and foreign keys
itself. No expected value is taken from the APIs under test.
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
from pending_restart_support import PINNED_REVISION, CandidatePair, Provisioned, pair_facts

_REPO = Path(__file__).resolve().parents[1]
_CHILD = Path(__file__).with_name("governed_installed_child.py")
_REPORT_ENV = "CODOLOGY_GOVERNED_INSTALLED_REPORT"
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


def _run_child(pair: CandidatePair, stage: Path, root: Path, *args: str) -> dict[str, object]:
    root.mkdir(parents=True, exist_ok=True)
    mode, extras = args[0], args[1:]
    completed = subprocess.run(
        [str(pair.python), "-I", str(stage / _CHILD.name), mode, str(root), *extras],
        cwd=str(stage),
        env=_clean_environment(),
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    if completed.returncode != 0:
        raise AssertionError(
            f"installed child failed rc={completed.returncode}: "
            f"{completed.stdout[-2000:]} {completed.stderr[-2000:]}"
        )
    lines = [line for line in completed.stdout.splitlines() if line.startswith("RESULT=")]
    assert lines, completed.stdout[-2000:]
    payload = json.loads(lines[-1][len("RESULT=") :])
    origin = cast(dict[str, object], payload["origin"])
    assert origin["origin_in_site_packages"] is True, origin
    assert origin["inventory"] == EXPECTED_INVENTORY, origin
    return cast(dict[str, object], payload)


def _ro(database: Path) -> sqlite3.Connection:
    uri = f"{database.resolve().as_uri()}?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    connection.execute("PRAGMA query_only = ON")
    return connection


def _rows(database: Path, query: str) -> list[tuple[object, ...]]:
    with closing(_ro(database)) as connection:
        return [tuple(row) for row in connection.execute(query).fetchall()]


def _app_digests(stage: Path) -> dict[str, str]:
    digests: dict[str, str] = {}
    for rel in (
        "examples/governed_read/wiring.py",
        "examples/governed_read/consumer.py",
        "examples/governed_read/mapping.py",
        "examples/governed_read/member_creation.py",
        "examples/governed_read/reservation_link_mapping.py",
        "examples/library_queue_traversal/wiring.py",
        "examples/library_queue_traversal/mapping.py",
        "examples/library_queue_traversal/declarations.py",
    ):
        digests[rel] = _sha256(stage / rel)
        assert digests[rel] == _sha256(_REPO / rel), rel
    return digests


@pytest.fixture(scope="module", autouse=True)
def _clear_cases() -> Iterator[None]:
    CASES.clear()
    yield
    report_path = os.environ.get(_REPORT_ENV)
    if report_path:
        path = Path(report_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"cases": CASES}, indent=1, sort_keys=True) + "\n", encoding="utf-8"
        )


_LIBRARY_TABLES = {
    "primary": {"member": "lib_members", "loan": "lib_loans", "book": "lib_books"},
    "remapped": {"member": "member_record_v2", "loan": "loan_record_v2", "book": "book_record_v2"},
}
_PF_TABLES = {
    "primary": {
        "order": "procurement_orders",
        "budget": "finance_budgets",
        "pool": "finance_budget_pools",
    },
    "remapped": {
        "order": "purchase_order_record_v2",
        "budget": "budget_record_v2",
        "pool": "budget_pool_record_v2",
    },
}
_QUEUE_PHYSICAL = {
    "primary": {
        "member": "queue_members",
        "br": "queue_book_reservations",
        "ill": "queue_interlibrary_loans",
        "key": "id",
        "tenant": "tenant",
        "scope": "scope",
        "status": "status",
        "submitted": "submitted_at",
        "carrier": "member_id",
    },
    "remapped": {
        "member": "queue_member_record_v2",
        "br": "queue_reservation_entry_v2",
        "ill": "queue_loan_entry_v2",
        "key": "record_no",
        "tenant": "tenant_id",
        "scope": "scope_id",
        "status": "status",
        "submitted": "submitted_at",
        "carrier": "member_ref",
    },
}
_MEMBER_PHYSICAL = {
    "primary": "lib_members",
    "remapped": "member_record_v2",
}
_RESERVATION_PHYSICAL = {
    "primary": {
        "member": "lib_members",
        "book": "lib_books",
        "reservation": "lib_reservations",
        "owner": "member_id",
        "title": "book_id",
        "status": "status",
    },
    "remapped": {
        "member": "member_record_v2",
        "book": "book_record_v2",
        "reservation": "reservation_record_v2",
        "owner": "owner_ref",
        "title": "title_ref",
        "status": "status_value",
    },
}


def test_governed_read_installed(provisioned_pair: Provisioned, tmp_path: Path) -> None:
    pair = provisioned_pair.pairs["baseline"]
    stage = tmp_path / "stage"
    shutil.copytree(_REPO / "examples", stage / "examples")
    shutil.copytree(_REPO / "conformance", stage / "conformance")
    shutil.copy2(_CHILD, stage / _CHILD.name)
    app_digests = _app_digests(stage)
    facts = pair_facts(pair)
    facts["child_digest"] = _sha256(_CHILD)
    facts["app_digests"] = app_digests

    for domain in ("library", "procurement"):
        for layout in ("primary", "remapped"):
            root = tmp_path / f"governed-{domain}-{layout}"
            payload = _run_child(pair, stage, root, "governed", domain, layout)
            result = cast(dict[str, object], payload["result"])
            database = root / cast(str, result["database_name"])
            assert _rows(database, "PRAGMA foreign_key_check") == []
            if domain == "library":
                tables = _LIBRARY_TABLES[layout]
                books = _rows(
                    database,
                    f'SELECT id, label, rank FROM "{tables["book"]}" '
                    "WHERE tenant = 'tenant-guide' ORDER BY id",
                )
                book_labels = (
                    [("B-1", "atlas", 2), ("B-2", "manual", 1), ("B-3", "unused", 3)]
                    if layout == "primary"
                    else [("B-1", "atlas-v2", 5), ("B-2", "manual-v2", 4), ("B-3", "unused-v2", 6)]
                )
                assert books == book_labels, books
                owner_col = "member_id" if layout == "primary" else "owner_ref"
                title_col = "book_id" if layout == "primary" else "title_ref"
                loans = _rows(
                    database,
                    f'SELECT id, "{owner_col}", "{title_col}" FROM "{tables["loan"]}" '
                    "WHERE tenant = 'tenant-guide' ORDER BY id",
                )
                assert loans == [
                    ("L-1", "M-1", "B-1"),
                    ("L-2", "M-1", "B-1"),
                    ("L-3", "M-1", "B-2"),
                    ("L-4", "M-1", None),
                ], loans
                assert result["explicit_keys"] == ["B-2", "B-1"]
                assert result["discovered_keys"] == ["B-2", "B-1"]
                assert result["explicit_count"] == result["discovered_count"] == 2
                assert result["function"] == {
                    "function": "guide.library_summary",
                    "result": 9 if layout == "primary" else 21,
                }
                assert result["pages"] == [
                    {"keys": ["B-2"], "count": 2, "has_cursor": True},
                    {"keys": ["B-1"], "count": 2, "has_cursor": False},
                ]
                assert cast(dict[str, object], result["ambiguity"]) == {
                    "declared": True,
                    "discovery": "refused",
                    "retry": ["B-3"],
                }
            else:
                tables = _PF_TABLES[layout]
                pools = _rows(
                    database,
                    f'SELECT id, tenant, capacity FROM "{tables["pool"]}" ORDER BY tenant, id',
                )
                assert pools == [
                    ("POOL-1", "tenant-canary", 9999),
                    ("POOL-1", "tenant-guide", 1200),
                ], pools
                assert result["explicit_keys"] == ["POOL-1"]
                assert result["explicit_first_fields"] == {
                    "label": "central-fund",
                    "capacity": 1200,
                }
                assert result["function"] == {
                    "function": "finance.budget_capacity_summary",
                    "result": 1200,
                }
                pages = cast(list[dict[str, object]], result["pages"])
                assert pages[0] == {"keys": ["POOL-1"], "count": 1, "has_cursor": False}
            assert cast(dict[str, object], result["no_path"])["result"] == "refused"
            assert result["cross_layout_error"] is not None
            assert result["binds_own"] is True and result["binds_copy"] is False
            assert result["database_unchanged_by_proof_refusals"] is True
            _record(
                f"governed_{domain}_{layout}_installed",
                candidate=facts,
                pinned_revision=PINNED_REVISION,
                wheel_digest=provisioned_pair.wheel_digest,
                build_digests=list(provisioned_pair.build_digests),
                result=result,
            )


def test_queue_traversal_installed(provisioned_pair: Provisioned, tmp_path: Path) -> None:
    pair = provisioned_pair.pairs["baseline"]
    stage = tmp_path / "stage"
    shutil.copytree(_REPO / "examples", stage / "examples")
    shutil.copytree(_REPO / "conformance", stage / "conformance")
    shutil.copy2(_CHILD, stage / _CHILD.name)
    facts = pair_facts(pair)
    facts["child_digest"] = _sha256(_CHILD)
    for layout in ("primary", "remapped"):
        root = tmp_path / f"queue-{layout}"
        payload = _run_child(pair, stage, root, "queue", layout)
        result = cast(dict[str, object], payload["result"])
        database = root / "main" / cast(str, result["database_name"])
        assert _rows(database, "PRAGMA foreign_key_check") == []
        phys = _QUEUE_PHYSICAL[layout]
        raw_br = _rows(
            database,
            f'SELECT "{phys["key"]}", "{phys["tenant"]}", "{phys["scope"]}", '
            f'"{phys["status"]}", "{phys["carrier"]}" FROM "{phys["br"]}" '
            f'ORDER BY "{phys["tenant"]}", "{phys["scope"]}", "{phys["key"]}"',
        )
        assert [
            row[0] for row in raw_br if row[1] == "tenant-guide" and row[2] == "scope-guide"
        ] == ["BR-1", "BR-2", "BR-3", "BR-4"]
        carriers = (
            _rows(
                database,
                f'SELECT "{phys["key"]}", "{phys["carrier"]}" FROM "{phys["br"]}" '
                "WHERE tenant = 'tenant-guide' AND scope = 'scope-guide' ORDER BY \""
                + phys["key"]
                + '"',
            )
            if layout == "primary"
            else _rows(
                database,
                f'SELECT "{phys["key"]}", "{phys["carrier"]}" FROM "{phys["br"]}" '
                "WHERE tenant_id = 'tenant-guide' AND scope_id = 'scope-guide' ORDER BY \""
                + phys["key"]
                + '"',
            )
        )
        assert carriers == [
            ("BR-1", "M-1"),
            ("BR-2", "M-1"),
            ("BR-3", "M-2"),
            ("BR-4", "M-1"),
        ], carriers
        assert result["traversal_book"] == {"keys": ["BR-4", "BR-2", "BR-3", "BR-1"], "count": 4}
        assert result["traversal_loan"] == {"keys": ["ILL-3", "ILL-1", "ILL-2"], "count": 3}
        queue = cast(dict[str, object], result["queue"])
        assert queue["keys"] == [
            ["library_fixture.book_reservation", "BR-2"],
            ["library_fixture.interlibrary_loan", "ILL-1"],
            ["library_fixture.book_reservation", "BR-3"],
            ["library_fixture.book_reservation", "BR-1"],
            ["library_fixture.interlibrary_loan", "ILL-2"],
        ], queue
        assert queue["counts"] == [5, 5, 5]
        after = cast(dict[str, object], result["after_retire"])
        assert after["traversal_book_keys"] == ["BR-4", "BR-3", "BR-1"]
        assert after["traversal_book_count"] == 3
        assert cast(dict[str, object], after["queue"])["counts"] == [4, 4]
        if layout == "primary":
            assert result["continuation_first"] == {
                "keys": [
                    ["library_fixture.book_reservation", "BR-2"],
                    ["library_fixture.interlibrary_loan", "ILL-1"],
                ],
                "count": 5,
            }
            assert result["continuation_second"] == {
                "keys": [
                    ["library_fixture.book_reservation", "BR-3"],
                    ["library_fixture.book_reservation", "BR-1"],
                ],
                "count": 4,
                "has_cursor": False,
            }
            revoke_member = cast(dict[str, object], result["revoke_member"])
            assert revoke_member["invoke_error"] == "FunctionCallDenied"
            assert revoke_member["provider_delta"] == 0
            assert revoke_member["database_unchanged"] is True
            assert revoke_member["traversal_error"] is not None
            revoke_edge = cast(dict[str, object], result["revoke_edge"])
            assert revoke_edge["traversal_error"] is not None
            assert cast(dict[str, object], revoke_edge["queue"])["counts"] == [5, 5, 5]
        _record(
            f"queue_traversal_{layout}_installed",
            candidate=facts,
            pinned_revision=PINNED_REVISION,
            wheel_digest=provisioned_pair.wheel_digest,
            build_digests=list(provisioned_pair.build_digests),
            result=result,
        )


def test_member_creation_installed(provisioned_pair: Provisioned, tmp_path: Path) -> None:
    pair = provisioned_pair.pairs["baseline"]
    stage = tmp_path / "stage"
    shutil.copytree(_REPO / "examples", stage / "examples")
    shutil.copytree(_REPO / "conformance", stage / "conformance")
    shutil.copy2(_CHILD, stage / _CHILD.name)
    facts = pair_facts(pair)
    facts["child_digest"] = _sha256(_CHILD)
    for layout in ("primary", "remapped"):
        root = tmp_path / f"member-{layout}"
        payload = _run_child(pair, stage, root, "member", layout)
        result = cast(dict[str, object], payload["result"])
        outcomes = cast(dict[str, object], result["outcomes"])
        assert cast(dict[str, object], outcomes["default"])["ok"] is True
        assert cast(dict[str, object], outcomes["explicit"])["ok"] is True
        assert cast(dict[str, object], outcomes["null_label"])["ok"] is False
        assert cast(dict[str, object], outcomes["duplicate"])["error"] == "MemberCreationRefused"
        assert outcomes["duplicate_unchanged"] is True
        assert cast(dict[str, object], outcomes["denied"])["error"] == (
            "MemberCreationAdmissionRefused"
        )
        assert cast(dict[str, object], outcomes["forged"])["error"] == "MemberCreationRefused"
        assert outcomes["retire_unchanged"] is True and outcomes["purge_unchanged"] is True
        assert cast(dict[str, object], outcomes["rollback"])["error"] == "MemberCreationRefused"
        database = root / cast(str, result["database_name"])
        table = _MEMBER_PHYSICAL[layout]
        rows = _rows(
            database,
            f'SELECT tenant, id, scope, label, version FROM "{table}" ORDER BY tenant, id',
        )
        assert ("tenant-guide", "M-9", "scope-guide", "unnamed", 2) in rows, rows
        assert ("tenant-guide", "M-10", "scope-guide", "member-ten", 1) in rows
        assert ("tenant-other", "M-canary", "scope-guide", "canary", 1) in rows
        assert ("tenant-guide", "M-outside", "scope-other", "outside", 5) in rows
        assert all(
            row[1] not in ("M-11", "M-12", "M-13") for row in rows if row[0] == "tenant-guide"
        )
        registry = _rows(
            database,
            "SELECT definition_identity, tenant, canonical_key, state "
            "FROM codology_host_key_registry "
            "WHERE tenant = 'tenant-guide' ORDER BY definition_identity, canonical_key",
        )
        assert ("guide.library_member", "tenant-guide", "M-9", "retired") in registry
        assert ("guide.library_member", "tenant-guide", "M-10", "active") in registry
        assert ("guide.library_member", "tenant-guide", "M-12", "purged") in registry
        assert ("guide.library_book", "tenant-guide", "M-9", "active") in registry
        _record(
            f"member_create_default_{layout}_installed",
            candidate=facts,
            pinned_revision=PINNED_REVISION,
            wheel_digest=provisioned_pair.wheel_digest,
            build_digests=list(provisioned_pair.build_digests),
            result=result,
            rows=[list(row) for row in rows],
            registry=[list(row) for row in registry],
        )


def test_reservation_book_installed(provisioned_pair: Provisioned, tmp_path: Path) -> None:
    pair = provisioned_pair.pairs["baseline"]
    stage = tmp_path / "stage"
    shutil.copytree(_REPO / "examples", stage / "examples")
    shutil.copytree(_REPO / "conformance", stage / "conformance")
    shutil.copy2(_CHILD, stage / _CHILD.name)
    facts = pair_facts(pair)
    facts["child_digest"] = _sha256(_CHILD)
    for layout in ("primary", "remapped"):
        root = tmp_path / f"reservation-{layout}"
        payload = _run_child(pair, stage, root, "reservation", layout)
        result = cast(dict[str, object], payload["result"])
        outcomes = cast(dict[str, object], result["outcomes"])
        for ok_key in ("null_book", "explicit_none", "valid_book", "share_book"):
            assert cast(dict[str, object], outcomes[ok_key])["ok"] is True, (layout, ok_key)
        for bad_key in (
            "dangling_book",
            "dangling_member",
            "wrong_scope_book",
            "wrong_tenant_book",
            "duplicate",
            "retired_book",
            "rollback",
            "cross_layout_write",
            "forged_admission",
        ):
            assert cast(dict[str, object], outcomes[bad_key])["ok"] is False, (layout, bad_key)
        assert cast(dict[str, object], outcomes["denied"])["error"] == (
            "ReservationCreationAdmissionRefused"
        )
        assert outcomes["negatives_unchanged"] is True
        assert outcomes["final_row_count"] == 6
        database = root / cast(str, result["database_name"])
        assert _rows(database, "PRAGMA foreign_key_check") == []
        phys = _RESERVATION_PHYSICAL[layout]
        rows = _rows(
            database,
            f'SELECT tenant, id, scope, label, version, "{phys["owner"]}", "{phys["title"]}" '
            f"FROM \"{phys['reservation']}\" WHERE tenant = 'tenant-guide' ORDER BY id",
        )
        assert rows == [
            (
                "tenant-guide",
                "R-1",
                "scope-guide",
                "reservation-one" + ("-v2" if layout == "remapped" else ""),
                1,
                "M-1",
                "B-3",
            ),
            ("tenant-guide", "R-10", "scope-guide", "ten", 1, "M-2", "B-1"),
            ("tenant-guide", "R-11", "scope-guide", "eleven", 1, "M-1", "B-1"),
            ("tenant-guide", "R-12", "scope-guide", "twelve", 1, "M-1", None),
            (
                "tenant-guide",
                "R-2",
                "scope-guide",
                "reservation-open" + ("-v2" if layout == "remapped" else ""),
                1,
                "M-2",
                None,
            ),
            ("tenant-guide", "R-9", "scope-guide", "nine", 1, "M-1", None),
        ], rows
        registry = _rows(
            database,
            "SELECT definition_identity, tenant, canonical_key, state "
            "FROM codology_host_key_registry "
            "WHERE definition_identity = 'guide.library_reservation' "
            "AND tenant = 'tenant-guide' ORDER BY canonical_key",
        )
        assert registry == [
            ("guide.library_reservation", "tenant-guide", "R-1", "active"),
            ("guide.library_reservation", "tenant-guide", "R-10", "active"),
            ("guide.library_reservation", "tenant-guide", "R-11", "active"),
            ("guide.library_reservation", "tenant-guide", "R-12", "active"),
            ("guide.library_reservation", "tenant-guide", "R-2", "active"),
            ("guide.library_reservation", "tenant-guide", "R-9", "active"),
        ], registry
        book_states = _rows(
            database,
            "SELECT canonical_key, state FROM codology_host_key_registry "
            "WHERE definition_identity = 'guide.library_book' AND tenant = 'tenant-guide' "
            "AND canonical_key IN ('B-2', 'B-9') ORDER BY canonical_key",
        )
        assert book_states == [("B-2", "retired"), ("B-9", "active")]
        _record(
            f"reservation_book_{layout}_installed",
            candidate=facts,
            pinned_revision=PINNED_REVISION,
            wheel_digest=provisioned_pair.wheel_digest,
            build_digests=list(provisioned_pair.build_digests),
            result=result,
            rows=[list(row) for row in rows],
        )
