"""One integrated cutover rehearsal: baseline to extended and back by default only.

A single timeline drives both queue domains on the field-remapped layout
(the layout the pending lane selected) plus the installed candidate pair
for durable approval work. An independent read-only observer snapshots each
queue file before cutover and after the default returns to baseline; the
protected facts are the canonical rows and the ledger/audit/outbox adjunct
rows, which must be identical at both ends. The only permitted differences
are the expanded schema, the breaking member's physical rows, the additive
canary value, and the retired breaking key's tombstone in the read lane.
No database restore and no down-migration take part in the rollback.

Scope note: the cross-host approval case on the field layout, PostgreSQL,
zero-downtime operation and disaster restore are outside this profile and
are recorded as blocked or not evaluated, never as PASS.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest
from durable_workflows_observers import proc_observe
from pending_restart_support import (
    CandidatePair,
    Provisioned,
    pair_facts,
    run_child,
    sealed_revision,
)

from codology.errors import CodologyError
from codology.host.read.set_read_query import SetReadPage
from examples.domain_read.consumer import QueueConsumer
from examples.domain_read.fixture import QueueFixture
from examples.domain_read.manifest import load_manifest
from examples.domain_read.request import queue_request
from examples.inbox_contract import contract as descriptor
from examples.inbox_contract import extended
from examples.inbox_contract.breaking_member import (
    BREAKING_SEED,
    CANARY_NOTE,
    provision_breaking_member,
    seed_additive_canary,
)
from examples.inbox_contract.migration import (
    TO_VERSION,
    assess,
    build_baseline_database,
    stage_copy,
)
from examples.inbox_contract.observer import Observation, observe
from examples.inbox_contract.read_fixture import ContractFixture, build_read_fixture

LAYOUT = "field_remap"
DOMAINS = ("procurement_finance", "library")

EXPECTED_BASELINE: dict[str, tuple[tuple[str, str, str], ...]] = {
    "procurement_finance": (
        ("PO-1", "procurement_fixture.purchase_order", "1.0.0"),
        ("EX-1", "finance_fixture.expense_request", "1.0.0"),
        ("PO-2", "procurement_fixture.purchase_order", "1.0.0"),
    ),
    "library": (
        ("BR-1", "library_fixture.book_reservation", "1.0.0"),
        ("BR-2", "library_fixture.book_reservation", "1.0.0"),
        ("ILL-1", "library_fixture.interlibrary_loan", "1.0.0"),
    ),
}
EXPECTED_BREAKING: dict[str, tuple[tuple[str, str, str], ...]] = {
    "procurement_finance": (
        ("PO-1", "procurement_fixture.purchase_order", "1.1.0"),
        ("SI-1", "finance_fixture.supplier_invoice", "1.0.0"),
        ("EX-1", "finance_fixture.expense_request", "1.0.0"),
        ("PO-2", "procurement_fixture.purchase_order", "1.1.0"),
        ("SI-2", "finance_fixture.supplier_invoice", "1.0.0"),
    ),
    "library": (
        ("BR-1", "library_fixture.book_reservation", "1.1.0"),
        ("BA-1", "library_fixture.book_acquisition_request", "1.0.0"),
        ("BR-2", "library_fixture.book_reservation", "1.1.0"),
        ("ILL-1", "library_fixture.interlibrary_loan", "1.0.0"),
        ("BA-2", "library_fixture.book_acquisition_request", "1.0.0"),
    ),
}
PENDING_ORDER = ("PENDING_APPROVAL", None, 120_000, 1)
COMMITTED_ORDER = ("APPROVED", 120_000, 120_000, 2)
COMMITTED_BUDGET = (100_000, 120_000, 80_000, "BL-1", 2, 200_000, 120_000, 2)

_Cases: list[dict[str, object]] = []
_Timeline: list[dict[str, object]] = []


@pytest.fixture(autouse=True, scope="session")
def _write_report() -> Iterator[None]:
    yield
    report_path = os.environ.get("CODOLOGY_CUTOVER_REHEARSAL_REPORT")
    if report_path:
        payload = {
            "mapping_revision": TO_VERSION,
            "timeline": _Timeline,
            "cases": _Cases,
            "blocked_or_not_evaluated": [
                {"case": "approval_cross_host_field", "verdict": "blocked"},
                {"case": "postgresql", "verdict": "not_evaluated"},
                {"case": "zero_downtime", "verdict": "not_evaluated"},
                {"case": "disaster_restore", "verdict": "not_evaluated"},
            ],
        }
        Path(report_path).write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )


@pytest.fixture
def tmp_path(request: pytest.FixtureRequest) -> Iterator[Path]:
    root = Path(".tmp") / "cutover-rehearsal" / f"{request.node.name}-{uuid4().hex[:8]}"
    root.mkdir(parents=True, exist_ok=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _phase(name: str, default: str, **extra: object) -> None:
    _Timeline.append({"phase": name, "default": default, **extra})


def _hash(payload: object) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _manifest(observation: Observation) -> dict[str, object]:
    """Report-safe digest view of one independent observer snapshot."""
    canonical = {key: list(value) for key, value in sorted(observation.canonical.items())}
    adjunct = {
        table: [list(row) for row in observation.adjunct_rows[table]]
        for table in sorted(observation.adjunct_rows)
    }
    return {
        "digest": observation.digest,
        "canonical": canonical,
        "canonical_hash": _hash(canonical),
        "adjunct": adjunct,
        "adjunct_hash": _hash(adjunct),
        "tables": list(observation.tables),
        "marker": list(observation.marker) if observation.marker else None,
        "ddl_digest": observation.ddl_digest,
        "foreign_key_check": [list(row) for row in observation.foreign_key_check],
        "integrity_check": observation.integrity_check,
    }


def _consumer(fixture: ContractFixture) -> QueueConsumer:
    return QueueConsumer(cast(QueueFixture, cast(object, fixture)))


def _keys(page: SetReadPage) -> list[str]:
    return [row.key for row in page.rows]


def _body(event: object) -> dict[str, object]:
    mapping = cast(dict[str, object], event)
    return cast(dict[str, object], mapping.get("body") or {})


def _ledger_payload_hash(work: Path) -> str:
    database = work / "business.sqlite3"
    with closing(sqlite3.connect(f"file:{database}?mode=ro", uri=True)) as connection:
        rows = connection.execute(
            "SELECT request_key, payload FROM ledger_entry ORDER BY request_key"
        ).fetchall()
    return _hash([(str(key), str(payload)) for key, payload in rows])


def _pending_direction(
    provisioned: Provisioned,
    work: Path,
    create_name: str,
    resume_name: str,
    request_key: str,
) -> dict[str, object]:
    """Create waiting work under one installed candidate and settle it under the other.

    The caller flips the rehearsal default between creation and resume;
    the sealed revision must stay the creating candidate's throughout.
    """
    create_pair: CandidatePair = provisioned.pairs[create_name]
    resume_pair: CandidatePair = provisioned.pairs[resume_name]
    # Children run with their own candidate directory as cwd, so the work
    # path handed to them (and used by the parent observer) must be absolute.
    work = work.resolve()
    work.mkdir(parents=True)
    parent_pid = os.getpid()
    pids: dict[str, int] = {}

    seed_pid, seed = run_child(
        create_pair,
        "seed_issue",
        work,
        {"settlement": 120_000, "ceiling": 200_000, "operation_ref": f"op-{request_key}"},
    )
    pids["seed_issue"] = seed_pid
    locator = str(seed["locator"])

    invoke_pid, invoked = run_child(
        create_pair,
        "invoke",
        work,
        {"request_key": request_key, "reason": "budget confirmed"},
        locator=locator,
    )
    pids["invoke"] = invoke_pid
    invoke_body = _body(invoked)
    assert invoke_body["status"] == "AWAITING_APPROVAL", invoked
    execution_id = str(invoke_body["execution_id"])
    assert execution_id

    pending = proc_observe(work, "field")
    assert pending["order"] == PENDING_ORDER
    assert pending["outbox_tables"] == []
    ledger = cast(list[tuple[object, ...]], pending["ledger"])
    assert len(ledger) == 1 and ledger[0][4] == "AWAITING_APPROVAL"
    sealed = sealed_revision(work)
    assert sealed == create_pair.revision
    closure_roots = cast(dict[str, str], pending["closure_roots"])
    assert request_key in closure_roots
    pending_snapshot = {
        "order": pending["order"],
        "budget": pending["budget"],
        "limit": pending["limit"],
        "ledger": [list(row) for row in ledger],
        "other_tenant": pending["other_tenant"],
        "closure_root_digest": closure_roots[request_key],
        "sealed_revision": sealed,
    }
    return {
        "work": work,
        "pids": pids,
        "parent_pid": parent_pid,
        "create_pair": create_pair,
        "resume_pair": resume_pair,
        "request_key": request_key,
        "execution_id": execution_id,
        "pending_snapshot": pending_snapshot,
    }


def _settle_pending(state: dict[str, object]) -> dict[str, object]:
    """Resume one waiting execution under the opposite default and replay it."""
    work = cast(Path, state["work"])
    resume_pair = cast(CandidatePair, state["resume_pair"])
    create_pair = cast(CandidatePair, state["create_pair"])
    execution_id = str(state["execution_id"])
    request_key = str(state["request_key"])
    pids = cast(dict[str, int], state["pids"])

    resume_pid, resumed = run_child(
        resume_pair, "decide_resume", work, {}, execution_id=execution_id
    )
    pids["decide_resume"] = resume_pid
    events = cast(list[dict[str, object]], resumed.get("events") or [])
    resume_event = next(e for e in events if "resume" in e)
    assert _body(resume_event["resume"]) == {
        "execution_id": execution_id,
        "status": "COMMITTED",
    }, resumed

    committed = proc_observe(work, "field")
    assert committed["order"] == COMMITTED_ORDER
    assert committed["budget"] == COMMITTED_BUDGET
    ledger = cast(list[tuple[object, ...]], committed["ledger"])
    assert len(ledger) == 1 and ledger[0][3] == request_key and ledger[0][4] == "COMMITTED"
    committed_closure_roots = cast(dict[str, str], committed["closure_roots"])
    committed_snapshot = {
        "order": committed["order"],
        "budget": committed["budget"],
        "limit": committed["limit"],
        "ledger": [list(row) for row in ledger],
        "other_tenant": committed["other_tenant"],
        "closure_root_digest_at_pending": cast(dict[str, object], state["pending_snapshot"])[
            "closure_root_digest"
        ],
        "closure_root_digest_after_commit": committed_closure_roots.get(request_key),
        "payload_hash": _ledger_payload_hash(work),
    }
    # The sealed revision and closure root are pinned in the pending
    # snapshot taken before the flip; the settled payload no longer carries
    # the closure document, so exactness after commit is judged by the
    # single COMMITTED ledger row, the unchanged other-tenant row and the
    # inert replay below.
    assert (
        committed_snapshot["other_tenant"]
        == cast(dict[str, object], state["pending_snapshot"])["other_tenant"]
    )

    replay_pid, replayed = run_child(
        create_pair,
        "decide_resume",
        work,
        {"decision": "none"},
        execution_id=execution_id,
    )
    pids["resume_replay"] = replay_pid
    replay_events = cast(list[dict[str, object]], replayed.get("events") or [])
    replay_event = next(e for e in replay_events if "resume" in e)
    assert _body(replay_event["resume"]) == {
        "execution_id": execution_id,
        "status": "COMMITTED",
    }, replayed
    assert proc_observe(work, "field") == committed
    assert _ledger_payload_hash(work) == committed_snapshot["payload_hash"]

    all_pids = [cast(int, state["parent_pid"]), *pids.values()]
    assert len(set(all_pids)) == len(all_pids), pids
    return {
        "parent_pid": state["parent_pid"],
        "child_pids": dict(pids),
        "execution_id": execution_id,
        "pending_snapshot": state["pending_snapshot"],
        "committed_snapshot": committed_snapshot,
        "replay_observed_unchanged": True,
    }


def test_cutover_rehearsal_b1_b2_b1_without_rewind(
    provisioned_pair: Provisioned, tmp_path: Path
) -> None:
    """Default flips baseline to extended and back; history never rewinds."""
    default = "baseline"
    _phase("admission_installed_pair", default, verdict="PASS")
    assert provisioned_pair.build_digests[0] == provisioned_pair.build_digests[1]
    _Cases.append(
        {
            "case": "admission.installed_pair",
            "domain": "procurement_finance",
            "layout": "field",
            "verdict": "PASS",
            "wheel_digest": provisioned_pair.wheel_digest,
            "build_digests": list(provisioned_pair.build_digests),
            "candidates": {name: pair_facts(pair) for name, pair in provisioned_pair.pairs.items()},
            "semantic_pins": {
                "baseline_composition": "finance_fixture.review_queue@1.0.0",
                "additive_composition": "finance_fixture.review_queue@1.1.0",
                "breaking_composition": "finance_fixture.review_queue@2.0.0",
                "extension_member": "finance_fixture.supplier_invoice@1.0.0",
            },
        }
    )

    # Queue domains: baseline file, staged forward migration, expansion.
    lanes: dict[str, dict[str, object]] = {}
    for domain in DOMAINS:
        cell = tmp_path / domain
        source = build_baseline_database(cell / "source.sqlite3", domain, LAYOUT)
        staged = stage_copy(source, cell / "staged.sqlite3")
        before = observe(staged, domain, LAYOUT)
        source_before = observe(source, domain, LAYOUT)
        assert source_before.digest == before.digest
        report = assess(
            domain,
            LAYOUT,
            source=source,
            staged=staged,
            rollback_point=cell / "rollback.sqlite3",
            scratch_root=cell / "scratch",
        )
        assert report["ready"] is True, report
        assert report["default_after"] == "baseline"
        migrated = observe(staged, domain, LAYOUT)
        assert migrated.canonical == before.canonical
        assert migrated.adjunct_rows == before.adjunct_rows
        assert migrated.marker is not None and migrated.marker[0] == TO_VERSION
        assert observe(source, domain, LAYOUT).digest == source_before.digest

        provision_breaking_member(staged, domain, LAYOUT)
        seed_additive_canary(staged, domain, LAYOUT)
        expanded = observe(staged, domain, LAYOUT)
        assert expanded.canonical == before.canonical
        assert expanded.adjunct_rows == before.adjunct_rows

        lanes[domain] = {
            "database": staged,
            "source": source,
            "manifest_before": _manifest(before),
            "manifest_migrated_digest": migrated.digest,
            "manifest_expanded": _manifest(expanded),
            "expanded_rows": {
                table: [list(row) for row in rows] for table, rows in expanded.rows.items()
            },
        }
        _phase(
            "migration_and_expansion_ready",
            default,
            domain=domain,
            layout=LAYOUT,
            assess_ready=True,
            default_after="baseline",
        )
        _Cases.append(
            {
                "case": "migration.forward_readiness",
                "domain": domain,
                "layout": LAYOUT,
                "verdict": "PASS",
                "manifest_before": lanes[domain]["manifest_before"],
                "manifest_after_migration_digest": migrated.digest,
                "manifest_expanded": lanes[domain]["manifest_expanded"],
                "source_untouched": True,
            }
        )

    # Pending B1 is created before cutover, under the baseline default.
    pending_b1 = _pending_direction(
        provisioned_pair,
        tmp_path / "pending-b1" / "work",
        "baseline",
        "extended",
        "rehearsal-b1-pending-1",
    )
    _phase(
        "pending_b1_created",
        default,
        sealed_revision=cast(dict[str, object], pending_b1["pending_snapshot"])["sealed_revision"],
    )

    # Cutover: only the default moves.
    default = "extended"
    _phase("cutover_default_to_extended", default)

    for domain in DOMAINS:
        lane = lanes[domain]
        database = cast(Path, lane["database"])
        root = tmp_path / domain
        baseline_fixture = build_read_fixture(
            domain, LAYOUT, "baseline", root / "fx-baseline", database
        )
        breaking_fixture = build_read_fixture(
            domain, LAYOUT, "breaking", root / "fx-breaking", database
        )
        additive_fixture = build_read_fixture(
            domain, LAYOUT, "additive", root / "fx-additive", database
        )
        lane["baseline_fixture"] = baseline_fixture
        lane["breaking_fixture"] = breaking_fixture
        lane["additive_fixture"] = additive_fixture
        try:
            expected_base = EXPECTED_BASELINE[domain]
            expected_breaking = EXPECTED_BREAKING[domain]

            # Unmodified baseline consumer journey on its exact pin while
            # the deployment default is already extended.
            consumer_report = _consumer(baseline_fixture).run(queue_request())
            assert consumer_report.direct.keys == tuple(key for key, _i, _v in expected_base[:2])
            assert consumer_report.direct.count == len(expected_base)
            assert consumer_report.function.keys == consumer_report.direct.keys
            full_base = baseline_fixture.read(queue_request(limit=10))
            assert [(row.key, row.definition.identity) for row in full_base.rows] == [
                (key, identity) for key, identity, _v in expected_base
            ]
            assert full_base.count == len(expected_base)
            assert all(set(row.values) == {"status", "submitted_at"} for row in full_base.rows)

            # Additive canary is visible only on the explicit additive pin.
            anchor = extended.PO if domain == "procurement_finance" else extended.BR
            canary_key, canary_note = CANARY_NOTE[domain]
            binding = descriptor.BINDINGS["extended"][domain][LAYOUT][anchor.identity]
            extra = cast(dict[str, str], binding["extra"])
            note_column = next(iter(extra.values()))
            fields = (
                cast(str, binding["status"]),
                cast(str, binding["submitted_at"]),
                note_column,
            )
            spec = load_manifest().domain(domain)
            canary_row = additive_fixture.read_exact(
                anchor, canary_key, tenant=spec.tenant, scope=spec.scope, fields=fields
            )
            assert canary_row is not None
            assert canary_row.values[note_column] == canary_note

            # Breaking visibility: the new member appears only on its pin.
            breaking_page = breaking_fixture.read(queue_request(limit=10))
            assert [(row.key, row.definition.identity) for row in breaking_page.rows] == [
                (key, identity) for key, identity, _v in expected_breaking
            ]
            assert breaking_page.count == len(expected_breaking)

            # Baseline cursor presented to the breaking contract is refused
            # before any provider work.
            first_page = baseline_fixture.read(queue_request())
            held_cursor = first_page.next_cursor
            assert held_cursor is not None
            provider_before = breaking_fixture.provider_calls
            with pytest.raises(CodologyError):
                breaking_fixture.read(queue_request(held_cursor))
            assert breaking_fixture.provider_calls == provider_before

            # Retire the first breaking row: its tombstone must survive the
            # rollback below while the physical row stays in the table.
            retired_key, _at = BREAKING_SEED[domain][0]
            new_member = breaking_fixture.member_keys[-1]
            breaking_fixture.retire_member(new_member, retired_key, spec.tenant)
            after_retire = breaking_fixture.read(queue_request(limit=10))
            expected_after_retire = [t for t in expected_breaking if t[0] != retired_key]
            assert [(row.key, row.definition.identity) for row in after_retire.rows] == [
                (key, identity) for key, identity, _v in expected_after_retire
            ]
            assert after_retire.count == len(expected_after_retire)

            lane["retired_breaking_key"] = retired_key
            lane["expected_after_retire"] = [list(t) for t in expected_after_retire]
            _phase("b2_default_reads", default, domain=domain, retired=retired_key)
            _Cases.append(
                {
                    "case": "reads.under_extended_default",
                    "domain": domain,
                    "layout": LAYOUT,
                    "verdict": "PASS",
                    "baseline_keys": [key for key, _i, _v in expected_base],
                    "breaking_keys_before_retire": [key for key, _i, _v in expected_breaking],
                    "canary_key": canary_key,
                    "canary_note": canary_note,
                    "cursor_refused_provider_delta": 0,
                    "retired_breaking_key": retired_key,
                    "breaking_keys_after_retire": [key for key, _i, _v in expected_after_retire],
                }
            )
        except BaseException:
            for fixture in (baseline_fixture, breaking_fixture, additive_fixture):
                fixture.close()
            raise

    # Pending B1 resumes exactly under the extended default; replay is inert.
    settled_b1 = _settle_pending(pending_b1)
    _phase("pending_b1_settled_under_extended", default, verdict="PASS")
    _Cases.append(
        {
            "case": "pending.baseline_under_extended_default",
            "domain": "procurement_finance",
            "layout": "field",
            "verdict": "PASS",
            **settled_b1,
        }
    )

    # Pending B2 is created under the extended default, before rollback.
    pending_b2 = _pending_direction(
        provisioned_pair,
        tmp_path / "pending-b2" / "work",
        "extended",
        "baseline",
        "rehearsal-b2-pending-1",
    )
    _phase(
        "pending_b2_created",
        default,
        sealed_revision=cast(dict[str, object], pending_b2["pending_snapshot"])["sealed_revision"],
    )

    # Rollback: move only the default back. No restore, no down-migration.
    default = "baseline"
    _phase("rollback_default_to_baseline", default, mode="default_only")

    try:
        for domain in DOMAINS:
            lane = lanes[domain]
            database = cast(Path, lane["database"])
            baseline_fixture = cast(ContractFixture, lane["baseline_fixture"])
            breaking_fixture = cast(ContractFixture, lane["breaking_fixture"])
            additive_fixture = cast(ContractFixture, lane["additive_fixture"])

            # New work selects baseline again: the unmodified consumer sees
            # exactly its original set on the still-expanded schema.
            fresh = baseline_fixture.read(queue_request(limit=10))
            assert [(row.key, row.definition.identity) for row in fresh.rows] == [
                (key, identity) for key, identity, _v in EXPECTED_BASELINE[domain]
            ]
            assert fresh.count == len(EXPECTED_BASELINE[domain])

            # The breaking tombstone persists after rollback.
            still = breaking_fixture.read(queue_request(limit=10))
            assert [(row.key, row.definition.identity) for row in still.rows] == [
                (key, identity)
                for key, identity, _v in cast(
                    list[tuple[str, str, str]], lane["expected_after_retire"]
                )
            ]
            assert still.count == len(cast(list[object], lane["expected_after_retire"]))

            # Before/after oracle: protected facts are byte-identical.
            after = observe(database, domain, LAYOUT)
            manifest_after = _manifest(after)
            before_manifest = cast(dict[str, object], lane["manifest_before"])
            assert manifest_after["canonical"] == before_manifest["canonical"]
            assert manifest_after["canonical_hash"] == before_manifest["canonical_hash"]
            assert manifest_after["adjunct"] == before_manifest["adjunct"]
            assert manifest_after["adjunct_hash"] == before_manifest["adjunct_hash"]
            assert manifest_after["foreign_key_check"] == []
            assert manifest_after["integrity_check"] == "ok"
            marker = cast(list[object], manifest_after["marker"])
            assert marker[0] == TO_VERSION
            # Physical rows never move, except the retired breaking row:
            # its tombstone is the registry retire write, observed as the
            # row's physical revision advancing 1 -> 2 while the row itself
            # stays in the expanded table.
            breaking_identity = (
                descriptor.SI_ID if domain == "procurement_finance" else descriptor.BAR_ID
            )
            breaking_binding = descriptor.BINDINGS["extended"][domain][LAYOUT][breaking_identity]
            breaking_table = str(breaking_binding["table"])
            column_names = [name for name, _type, _notnull in after.columns[breaking_table]]
            key_index = column_names.index(str(breaking_binding["key"]))
            revision_index = column_names.index(str(breaking_binding["revision"]))
            expanded_rows = cast(dict[str, object], lane["expanded_rows"])
            for table, rows in expanded_rows.items():
                if table not in after.rows:
                    continue
                expected_rows = [list(cast(list[object], row)) for row in cast(list[object], rows)]
                if table == breaking_table:
                    for row in expected_rows:
                        if row[key_index] == lane["retired_breaking_key"]:
                            assert row[revision_index] == 1
                            row[revision_index] = 2
                assert [list(row) for row in after.rows[table]] == expected_rows, table
            retired_rows = [
                row
                for row in after.rows[breaking_table]
                if row[key_index] == lane["retired_breaking_key"]
            ]
            assert len(retired_rows) == 1
            tombstone_revision = retired_rows[0][revision_index]
            assert tombstone_revision == 2
            assert (
                observe(cast(Path, lane["source"]), domain, LAYOUT).digest
                == (before_manifest["digest"])
            )

            _phase("after_rollback_reads", default, domain=domain)
            _Cases.append(
                {
                    "case": "after_rollback.no_rewind",
                    "domain": domain,
                    "layout": LAYOUT,
                    "verdict": "PASS",
                    "fresh_baseline_keys": _keys(fresh),
                    "breaking_keys_after_rollback": _keys(still),
                    "retired_breaking_key": lane["retired_breaking_key"],
                    "retired_row_physical_revision_after_rollback": tombstone_revision,
                    "manifest_before_digest": before_manifest["digest"],
                    "manifest_after": manifest_after,
                    "source_digest_unchanged": True,
                }
            )
    finally:
        for domain in DOMAINS:
            lane = lanes[domain]
            for name in ("baseline_fixture", "breaking_fixture", "additive_fixture"):
                fixture = lane.get(name)
                if isinstance(fixture, ContractFixture):
                    fixture.close()

    # The B2 pending execution settles exactly under the restored baseline
    # default, and its committed replay changes nothing. The B1 pending
    # committed earlier is still in its own ledger, untouched by rollback.
    settled_b2 = _settle_pending(pending_b2)
    _phase("pending_b2_settled_under_baseline", default, verdict="PASS")
    _Cases.append(
        {
            "case": "pending.extended_after_rollback",
            "domain": "procurement_finance",
            "layout": "field",
            "verdict": "PASS",
            **settled_b2,
        }
    )

    _phase("rehearsal_complete", default, verdict="PASS")
    _Cases.append(
        {
            "case": "rehearsal.b1_b2_b1",
            "domain": "procurement_finance",
            "layout": LAYOUT,
            "verdict": "PASS",
            "rollback_mode": "default_only",
            "database_restored": False,
            "down_migration": False,
        }
    )


__all__: list[str] = []
