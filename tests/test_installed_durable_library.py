"""Installed-candidate Library durable-return matrix (see support)."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import shutil
import sqlite3
from contextlib import closing
from typing import cast

import pytest
from durable_workflows_candidate_support import (
    _LIB_PHYSICAL,
    _LIB_RUNNER,
    _PORTS,
    _PROC_HOST,
    _PROC_RUNNER,
    APP_FILES,
    CREATED_BOOK,
    CREATED_LOAN,
    CREATED_MEMBER,
    EXPECTED_CLOSURE,
    EXPECTED_INVENTORY,
    EXPECTED_REVISION,
    EXPECTED_ROOT_DIGEST,
    LAYOUTS,
    LIB_PIN_REFERENCE,
    LIB_RESOLVER_B_HOST,
    LIB_RESOLVER_HOST,
    LIB_SCOPE,
    LIB_TENANT,
    LIBRARIAN,
    LOAN_IDENTITY,
    PACKAGE,
    _case_root,
    _child,
    _Installed,
    _Provisioned,
    _sha256,
    _snapshot,
    proc_seed,
    record_case,
)
from durable_workflows_observers import (
    lib_database,
    lib_observe,
    lib_record,
    lib_row,
    proc_observe,
    tamper_locator_record,
)

from examples.governed_read import model as library_model

# --- provisioning ------------------------------------------------------------


def test_provisioned_root_builds_are_independent_and_identical(provisioned: _Provisioned) -> None:
    assert provisioned.build_digests[0] == provisioned.build_digests[1] == EXPECTED_ROOT_DIGEST
    assert provisioned.pins.revision == EXPECTED_REVISION
    assert [w.name for w in provisioned.pins.wheels if w.kind == PACKAGE] == ["codology"]
    closure = tuple((i.name, i.version, i.kind) for i in provisioned.pins.provenance.closure)
    assert closure == EXPECTED_CLOSURE
    # Staged app bytes equal the independently pinned snapshot and are the
    # same files every layout case will run against.
    assert provisioned.app_digests == _snapshot()


def test_installed_candidate_is_one_admission_one_install(
    installed: _Installed, provisioned: _Provisioned
) -> None:
    candidate = installed.candidate
    assert tuple(sorted(candidate.inventory)) == tuple(sorted(EXPECTED_INVENTORY))
    assert "site-packages" in candidate.module_origin.parts
    assert candidate.python.is_file()
    assert _sha256(installed.app / "library_workflow_candidate_runner.py") == _sha256(_LIB_RUNNER)
    assert _sha256(installed.app / "procurement_workflow_candidate_runner.py") == _sha256(
        _PROC_RUNNER
    )
    assert _sha256(installed.app / "durable_workflow_procurement_host.py") == _sha256(_PROC_HOST)
    assert _sha256(installed.app / "durable_workflow_field_ports.py") == _sha256(_PORTS)
    # No checkout test-fixture helper and no fabricated-closure helper is
    # imported by any runtime consumer module in the staged application.
    banned = (
        "durable_budget_approval_support",
        "durable_budget_closure_support",
        "loan_durable_return_support",
        "from tests",
        "import tests",
    )
    for name in APP_FILES:
        if not name.startswith("examples/"):
            continue
        text = (installed.app / name).read_text(encoding="utf-8")
        for token in banned:
            assert token not in text, (name, token)
    runner_text = (
        _LIB_RUNNER.read_text(encoding="utf-8")
        + _PROC_RUNNER.read_text(encoding="utf-8")
        + _PROC_HOST.read_text(encoding="utf-8")
    )
    for token in (
        "durable_budget_approval_support",
        "durable_budget_closure_support",
        "loan_durable_return_support",
    ):
        assert token not in runner_text
    record_case(
        "candidate",
        "all",
        "one_wheel_one_install",
        EXPECTED_ROOT_DIGEST,
        provisioned.build_digests[0],
    )


# --- Library -----------------------------------------------------------------


@pytest.mark.parametrize("layout", LAYOUTS)
def test_library_restart_happy(installed: _Installed, layout: str) -> None:
    with _case_root("lib-restart") as work:
        seed = _child(
            installed,
            "library",
            "seed_issue",
            layout,
            work,
            {"operation_ref": f"issue-restart-{layout}"},
        )
        locator = str(seed["locator"])
        assert CREATED_LOAN not in locator and LIB_PIN_REFERENCE not in locator
        before = lib_observe(work, layout)
        assert lib_row(before)[4:6] == ("LENT", 2)
        record = lib_record(work, locator, LIB_RESOLVER_HOST)
        assert (
            record["tenant"] == LIB_TENANT
            and record["key"] == CREATED_LOAN
            and record["observed_revision"] == 2
            and record["pin_reference"] == LIB_PIN_REFERENCE
        )
        result = _child(
            installed,
            "library",
            "invoke",
            layout,
            work,
            {"request_key": f"return-restart-{layout}"},
            locator=locator,
        )
        assert result["status"] == "COMMITTED" and result["pid"] != seed["pid"]
        after = lib_observe(work, layout)
        expected_row = (
            LIB_TENANT,
            CREATED_LOAN,
            LIB_SCOPE,
            "loan-new",
            "RETURNED",
            3,
            CREATED_MEMBER,
            CREATED_BOOK,
        )
        assert lib_row(after) == expected_row
        assert [r for r in cast(list[tuple[object, ...]], after["books"])] == [
            r for r in cast(list[tuple[object, ...]], before["books"])
        ]
        assert (LOAN_IDENTITY, LIB_TENANT, CREATED_LOAN, "active") in cast(
            list[tuple[object, ...]], after["registry"]
        )
        assert [
            r
            for r in cast(list[tuple[object, ...]], after["ledger"])
            if r[2] == library_model.RETURN.identity
        ] == [
            (
                LIB_TENANT,
                LIBRARIAN,
                library_model.RETURN.identity,
                f"return-restart-{layout}",
                "1.0.0",
                "COMMITTED",
            )
        ]
        assert after["outbox"] == 0
        # Replay through the same locator: exact revision now stale, refused without rerun.
        replay = _child(
            installed,
            "library",
            "invoke",
            layout,
            work,
            {"request_key": f"return-restart-{layout}"},
            locator=locator,
        )
        assert replay["status"] == "REFUSED"
        assert lib_observe(work, layout) == after
        record_case(
            "library",
            layout,
            "happy_restart",
            {"row": expected_row, "reader_calls_invoke": 1},
            {
                "row": lib_row(after),
                "record": record,
                "replay_status": replay["status"],
                "seed_pid": seed["pid"],
                "invoke_pid": result["pid"],
            },
        )


@pytest.mark.parametrize("layout", LAYOUTS)
def test_library_cross_host_happy(installed: _Installed, layout: str) -> None:
    with _case_root("lib-cross") as work:
        seed = _child(
            installed,
            "library",
            "seed_issue",
            layout,
            work,
            {"audience": "b", "operation_ref": f"issue-cross-{layout}"},
        )
        locator = str(seed["locator"])
        before = lib_observe(work, layout)
        record = lib_record(work, locator, LIB_RESOLVER_B_HOST)
        assert record["audience"] == LIB_RESOLVER_B_HOST
        wrong_audience = _child(
            installed,
            "library",
            "invoke",
            layout,
            work,
            {"resolver": "a", "request_key": f"return-cross-a-{layout}"},
            locator=locator,
        )
        assert wrong_audience["status"] == "REFUSED" and wrong_audience["reader_calls"] == 0
        assert lib_observe(work, layout) == before
        result = _child(
            installed,
            "library",
            "invoke",
            layout,
            work,
            {"resolver": "b", "request_key": f"return-cross-{layout}"},
            locator=locator,
        )
        assert result["status"] == "COMMITTED"
        after = lib_observe(work, layout)
        assert lib_row(after)[4:6] == ("RETURNED", 3)
        record_case(
            "library",
            layout,
            "happy_cross_host",
            {"row_status": "RETURNED", "revision": 3, "audience": LIB_RESOLVER_B_HOST},
            {"row": lib_row(after), "record": record, "wrong_audience": wrong_audience["status"]},
        )


def test_library_issuance_refuses_draft(installed: _Installed) -> None:
    with _case_root("lib-draft") as work:
        seed = _child(
            installed,
            "library",
            "seed_issue",
            "standard",
            work,
            {"draft_only": True, "operation_ref": "issue-draft-1"},
        )
        assert seed["status"] == "REFUSED"
        observed = lib_observe(work, "standard")
        assert lib_row(observed)[4:6] == ("DRAFT", 1)
        with closing(sqlite3.connect(work / "loan-locators.sqlite3")) as c:
            assert c.execute("SELECT COUNT(*) FROM durable_locator_record").fetchone() == (0,)
        record_case(
            "library",
            "standard",
            "issuance_draft_refused",
            {"status": "REFUSED", "records": 0},
            {"status": seed["status"], "row": lib_row(observed)},
        )


def test_library_refusals_at_their_seams(installed: _Installed) -> None:
    vectors: list[tuple[str, dict[str, object]]] = [
        ("pin_wrong", {"pin": "wrong"}),
        ("pin_missing", {"pin": "missing"}),
        ("pin_wrong_reference", {"pin": "wrong_reference"}),
        ("unenrolled_resolver", {"resolver": "unenrolled"}),
        ("wrong_audience_resolver_b", {"resolver": "b"}),
        ("wrong_tenant", {"tenant": "tenant-other"}),
        ("wrong_scope", {"subject": "guide-scoped"}),
        ("wrong_type_book_resolver", {"wrong_type_book": True}),
        ("garbage_locator", {"garbage": True}),
    ]
    with _case_root("lib-refuse") as work:
        seed = _child(
            installed,
            "library",
            "seed_issue",
            "standard",
            work,
            {"operation_ref": "issue-refuse-1"},
        )
        locator = str(seed["locator"])
        before = lib_observe(work, "standard")
        for vector, extra in vectors:
            use_locator = "not-a-locator" if extra.pop("garbage", False) else locator
            options: dict[str, object] = {**extra, "request_key": f"refuse-{vector}"}
            result = _child(
                installed, "library", "invoke", "standard", work, options, locator=use_locator
            )
            assert result["status"] == "REFUSED", (vector, result)
            if vector != "wrong_scope":
                assert result["reader_calls"] == 0, (vector, result)
            assert lib_observe(work, "standard") == before, vector
            record_case(
                "library",
                "standard",
                vector,
                {"status": "REFUSED", "unchanged": True},
                {"status": result["status"], "reader_calls": result.get("reader_calls")},
            )
        # Revoked status field-write at the gate.
        revoked = _child(
            installed,
            "library",
            "invoke",
            "standard",
            work,
            {"revoke_write": True, "request_key": "refuse-revoke"},
            locator=locator,
        )
        # Commit-phase authority recheck (not a pre-dispatch refusal): the
        # guarded write is staged, then the lost claim denies the commit.
        assert revoked["status"] == "DENIED"
        assert lib_observe(work, "standard") == before
        record_case(
            "library",
            "standard",
            "revoked_write_status",
            {"status": "DENIED", "unchanged": True},
            {"status": revoked["status"]},
        )
        # Stale: the loan advances past the pinned revision after issuance.
        p = _LIB_PHYSICAL["standard"]
        with closing(sqlite3.connect(lib_database(work, "standard"))) as c:
            c.execute(
                f'UPDATE "{p["loan_table"]}" SET "{p["revision"]}" = '
                f'"{p["revision"]}" + 1 WHERE "{p["tenant"]}" = ? '
                f'AND "{p["key"]}" = ?',
                (LIB_TENANT, CREATED_LOAN),
            )
            c.commit()
        stale = _child(
            installed,
            "library",
            "invoke",
            "standard",
            work,
            {"request_key": "refuse-stale"},
            locator=locator,
        )
        assert stale["status"] == "REFUSED"
        stale_row = lib_row(lib_observe(work, "standard"))
        assert stale_row[4:6] == ("LENT", 3)
        record_case(
            "library",
            "standard",
            "stale_revision",
            {"status": "REFUSED", "row": ("LENT", 3)},
            {"status": stale["status"], "row": stale_row},
        )
    # Tampered record integrity, on both layouts (fresh worlds).
    for layout in LAYOUTS:
        with _case_root("lib-tamper") as work:
            seed = _child(
                installed,
                "library",
                "seed_issue",
                layout,
                work,
                {"operation_ref": f"issue-tamper-{layout}"},
            )
            locator = str(seed["locator"])
            before = lib_observe(work, layout)
            tamper_locator_record(work / "loan-locators.sqlite3", locator)
            result = _child(
                installed,
                "library",
                "invoke",
                layout,
                work,
                {"request_key": f"refuse-tamper-{layout}"},
                locator=locator,
            )
            assert result["status"] == "REFUSED" and result["reader_calls"] == 0
            assert lib_observe(work, layout) == before
            record_case(
                "library",
                layout,
                "tampered_record",
                {"status": "REFUSED", "reader_calls": 0, "unchanged": True},
                {"status": result["status"], "reader_calls": result.get("reader_calls")},
            )


def test_cross_domain_locators_refused(installed: _Installed) -> None:
    with _case_root("xdomain-lib") as lib_work:
        lib_seed = _child(
            installed,
            "library",
            "seed_issue",
            "standard",
            lib_work,
            {"operation_ref": "issue-xdom-lib"},
        )
        lib_locator = str(lib_seed["locator"])
        lib_before = lib_observe(lib_work, "standard")
        work, proc_locator, _s = proc_seed(
            installed, "standard", "xdom-proc", {"operation_ref": "op-xdom-proc"}
        )
        try:
            proc_before = proc_observe(work, "standard")
            lib_attempt = _child(
                installed,
                "library",
                "invoke",
                "standard",
                lib_work,
                {"request_key": "xdom-lib"},
                locator=proc_locator,
            )
            assert lib_attempt["status"] == "REFUSED" and lib_attempt["reader_calls"] == 0
            assert lib_observe(lib_work, "standard") == lib_before
            proc_attempt = _child(
                installed,
                "procurement",
                "invoke",
                "standard",
                work,
                {"request_key": "xdom-proc"},
                locator=lib_locator,
            )
            assert proc_attempt["is_error"] is True
            assert proc_observe(work, "standard") == proc_before
            record_case(
                "library",
                "standard",
                "cross_domain_locator_refused",
                {"status": "REFUSED", "reader_calls": 0},
                {"status": lib_attempt["status"], "reader_calls": lib_attempt.get("reader_calls")},
            )
            record_case(
                "procurement",
                "standard",
                "cross_domain_locator_refused",
                {"is_error": True},
                {"is_error": proc_attempt["is_error"]},
            )
        finally:
            shutil.rmtree(work, ignore_errors=True)
