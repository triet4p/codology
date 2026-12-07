"""Focused acceptance for one unchanged consumer across declared version combinations.

Every case runs the fixed consumer in ``consumer_b1`` over a real file-backed
SQLite fixture: the baseline mapping and a physically remapped copy produced by
the versioned migration. The consumer code and its pinned contract do not
change between combinations; only the host mapping, the data schema and the
served definition revision do.
"""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4
from typing import cast

import pytest

import codology
from codology import Capability, Provider
from codology.adapters.sqlite.schema_migration import (
    AddColumn,
    MigrationHost,
    SchemaMigration,
    apply_migration,
    preflight_migration,
    require_binding_version,
)
from tests import consumer_b1 as consumer
from tests import consumer_contract as domain


@pytest.fixture
def workspace_root(request: pytest.FixtureRequest) -> Iterator[Path]:
    """Keep every real migration and database copy inside the workspace."""
    root = Path(".tmp") / "consumer-compat-tests" / f"{request.node.name}-{uuid4().hex[:8]}"
    root.mkdir(parents=True, exist_ok=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _migrate(root: Path, before: Path) -> tuple[Path, Path]:
    """Copy the baseline, run the versioned remap and return both paths."""
    after = root / "remapped.sqlite3"
    shutil.copyfile(before, after)
    plan = SchemaMigration(
        "compat.remap",
        "data-v1",
        "data-v2",
        domain.bindings("v1"),
        domain.bindings("v2"),
        (AddColumn(domain.OWNER.identity, "memo", "TEXT", None),),
    )
    host = MigrationHost(
        database=after,
        rollback_point=root / "rollback.sqlite3",
        scratch_root=root / "scratch",
        validation=domain.validation(),
        provider=Provider("compat-db", "sqlite", frozenset({Capability.ATOMIC_TRANSACTION})),
        adopt_unmarked_source=True,
        expected_counts={
            domain.RECORD.identity: 4,
            domain.OWNER.identity: 4,
            domain.TAG.identity: 2,
        },
    )
    checked = preflight_migration(plan, host)
    assert checked.ok, [item.code for item in checked.diagnostics]
    apply_migration(plan, host, checked)
    gate = require_binding_version(host, domain.bindings("v2"), "data-v2")
    assert gate.ok, [item.code for item in gate.diagnostics]
    return after, root / "rollback.sqlite3"


def _profile(
    root: Path,
    *,
    database: Path,
    mapping: str,
    revision: str,
    served: str = domain.RECORD.version,
    pre: Path | None = None,
) -> dict[str, object]:
    rate = root / f"c08-rate-{mapping}-{revision}.sqlite3"
    ceiling = root / f"c08-ceiling-{mapping}-{revision}.sqlite3"
    if not rate.exists():
        domain.build_database(rate, corrupt="rate")
        domain.build_database(ceiling, corrupt="ceiling")
    profile: dict[str, object] = {
        "revision": revision,
        "expected_version": codology.__version__,
        "database": str(database.resolve()),
        "mapping": mapping,
        "served_definition": served,
        "mode": "full",
        "c08_rate": str(rate.resolve()),
        "c08_ceiling": str(ceiling.resolve()),
    }
    if pre is not None:
        profile["pre_remap"] = {"database": str(pre.resolve()), "mapping": "v1"}
    return profile


def _copy(root: Path, source: Path, name: str) -> Path:
    target = root / name
    shutil.copyfile(source, target)
    return target


def _same(*values: object) -> None:
    first = values[0]
    for other in values[1:]:
        assert other == first, (other, first)




def test_unchanged_consumer_matches_across_baseline_and_remapped_combinations(
    workspace_root: Path,
) -> None:
    baseline = domain.build_database(workspace_root / "baseline.sqlite3")
    remapped, _ = _migrate(workspace_root, baseline)

    before = consumer.run(
        _profile(
            workspace_root,
            database=_copy(workspace_root, baseline, "run-baseline.sqlite3"),
            mapping="v1",
            revision="baseline",
        )
    )
    after = consumer.run(
        _profile(
            workspace_root,
            database=_copy(workspace_root, remapped, "run-remapped.sqlite3"),
            mapping="v2",
            revision="remapped",
            pre=_copy(workspace_root, baseline, "pre-remap.sqlite3"),
        )
    )

    baseline_query = dict(cast(dict[str, object], before["query"]))
    remapped_query = dict(cast(dict[str, object], after["query"]))
    # Cursors are opaque and bound to the exact mapping; their continuation
    # behaviour is compared, never their bytes.
    assert baseline_query.pop("cursor") != remapped_query.pop("cursor")
    for key in ("query", "explicit", "discovered", "function", "resolve", "requery"):
        _same(
            baseline_query if key == "query" else before[key],
            remapped_query if key == "query" else after[key],
        )
    assert cast(dict[str, object], before["query"])["typed"] == [
        {
            "key": "R-1",
            "revision": 1,
            "label": "alpha",
            "rate": "12.50",
            "ceiling": "100.00",
            "note": "first",
            "total": 1,
        },
        {
            "key": "R-2",
            "revision": 1,
            "label": "beta",
            "rate": "0.00",
            "ceiling": "0.00",
            "note": None,
            "total": 2,
        },
    ]
    assert cast(dict[str, object], before["query"])["next_keys"] == ["R-3"]
    assert cast(dict[str, object], before["query"])["count"] == 3
    assert cast(dict[str, object], before["explicit"])["keys"] == ["T-2", "T-1"]
    assert cast(dict[str, object], before["explicit"])["count"] == 2
    assert cast(dict[str, object], before["function"]) == {"value": 11_259}
    assert before["version_ok"] is True and after["version_ok"] is True


def test_old_ref_survives_remap_while_old_cursor_is_refused(workspace_root: Path) -> None:
    baseline = domain.build_database(workspace_root / "baseline.sqlite3")
    remapped, _ = _migrate(workspace_root, baseline)
    report = consumer.run(
        _profile(
            workspace_root,
            database=_copy(workspace_root, remapped, "run-remapped.sqlite3"),
            mapping="v2",
            revision="remapped",
            pre=_copy(workspace_root, baseline, "pre-remap.sqlite3"),
        )
    )
    remap = cast(dict[str, object], report["remap"])
    assert remap["available"] is True
    assert remap["old_keys"] == ["R-1", "R-2"]
    assert remap["old_typed"] == remap["resolved"]
    assert remap["live_ref_unchanged"] is True
    cursor = cast(dict[str, object], remap["cursor"])
    assert cursor["refused"] is True
    assert cursor["type"] == "InvalidCursor"


def test_same_key_other_tenant_or_type_and_revoked_authority_refuse(
    workspace_root: Path,
) -> None:
    baseline = domain.build_database(workspace_root / "baseline.sqlite3")
    report = consumer.run(
        _profile(
            workspace_root,
            database=_copy(workspace_root, baseline, "run.sqlite3"),
            mapping="v1",
            revision="baseline",
        )
    )
    same_key = cast(dict[str, object], report["same_key_other_tenant"])
    assert same_key["other_keys"] == ["R-1"]
    assert same_key["other_label"] == domain.CANARY
    assert same_key["local_label"] == "alpha"
    assert same_key["canary_in_local_read"] is False
    assert same_key["foreign_ref_resolved"] is False
    assert same_key["wrong_type_resolved"] is False

    denied = cast(dict[str, object], report["denied"])
    assert cast(dict[str, object], denied["query"])["refused"] is True
    assert cast(dict[str, object], denied["function"])["refused"] is True
    action = cast(dict[str, object], denied["action"])
    assert action["code"] == "DENIED"
    assert action["execution"] is False
    assert "canary" not in str(denied)
    assert "R-1" not in str(denied)


def test_live_revoke_refuses_then_regrant_requeries(workspace_root: Path) -> None:
    baseline = domain.build_database(workspace_root / "baseline.sqlite3")
    report = consumer.run(
        _profile(
            workspace_root,
            database=_copy(workspace_root, baseline, "run.sqlite3"),
            mapping="v1",
            revision="revoked",
        )
    )
    revoked = cast(dict[str, object], report["revoked"])
    for name in ("query", "function", "route", "cursor"):
        assert cast(dict[str, object], revoked[name])["refused"] is True
        assert "R-1" not in str(revoked[name])
    resolve = cast(dict[str, object], revoked["resolve"])
    assert resolve["code"] == "DENIED" and resolve["execution"] is False
    action = cast(dict[str, object], revoked["action"])
    assert action["code"] == "DENIED" and action["execution"] is False
    assert revoked["state_unchanged"] is True
    requery = cast(dict[str, object], revoked["requery"])
    assert requery == {"key": "R-1", "resolved": True, "count": 3}

    # The denied transition wrote nothing; the later authorized Action is the
    # only local change observed by the same raw read-only observer.
    observed = domain.raw_rows(workspace_root / "run.sqlite3")
    local = [row for row in observed["compat_records"] if row[1] == domain.TENANT]
    assert [row[7] for row in local] == [11, 2, 3]


def test_action_result_stale_ref_and_single_guarded_commit(workspace_root: Path) -> None:
    baseline = domain.build_database(workspace_root / "baseline.sqlite3")
    run_db = _copy(workspace_root, baseline, "run.sqlite3")
    before = domain.raw_rows(run_db)
    report = consumer.run(
        _profile(workspace_root, database=run_db, mapping="v1", revision="baseline")
    )
    action = cast(dict[str, object], report["action"])
    committed = cast(dict[str, object], action["committed"])
    assert committed["code"] == "COMMITTED"
    assert committed["execution"] is True
    assert committed["committed"] == [
        {"resource": domain.RECORD.identity, "key": "R-1", "version": 1}
    ]
    stale = cast(dict[str, object], action["stale"])
    assert stale["code"] == "StalePlan"
    assert stale["execution"] is False
    assert action["after_revision"] == 2
    assert action["after_total"] == 11

    observed = domain.raw_rows(run_db)
    assert len(observed["compat_records"]) == len(before["compat_records"]) == 4
    assert observed["compat_owners"] == before["compat_owners"]
    assert observed["compat_tags"] == before["compat_tags"]
    changed = [
        row
        for row, original in zip(observed["compat_records"], before["compat_records"], strict=True)
        if row != original
    ]
    assert len(changed) == 1
    assert changed[0][:4] == ("R-1", domain.TENANT, domain.SCOPE, "alpha")
    assert changed[0][4] == 1_250
    assert changed[0][5] == 10_000
    assert changed[0][7] == 11
    assert changed[0][8] == 2
    canary_before = next(row for row in before["compat_records"] if row[1] == domain.OTHER_TENANT)
    canary_after = next(row for row in observed["compat_records"] if row[1] == domain.OTHER_TENANT)
    assert canary_after == canary_before


def test_breaking_definition_revision_is_refused_without_adaptation(
    workspace_root: Path,
) -> None:
    baseline = domain.build_database(workspace_root / "baseline.sqlite3")
    remapped, _ = _migrate(workspace_root, baseline)
    database = _copy(workspace_root, remapped, "run-major.sqlite3")
    before = domain.raw_rows(database, mapping="v2")
    report = consumer.run(
        _profile(
            workspace_root,
            database=database,
            mapping="v2",
            revision="major",
            served="2.0.0",
        )
    )
    after = domain.raw_rows(database, mapping="v2")

    assert report["served"] == "2.0.0"
    assert report["contract"] == f"{domain.RECORD.identity}@{domain.RECORD.version}"
    binding = cast(dict[str, object], report["host_binding"])
    assert binding["refused"] is True
    raw = cast(dict[str, object], report["raw_query"])
    assert raw["refused"] is True
    assert "query" not in report
    assert "action" not in report
    assert after == before


def test_shared_non_money_validator_redacts_stored_and_input_violations(
    workspace_root: Path,
) -> None:
    baseline = domain.build_database(workspace_root / "baseline.sqlite3")
    report = consumer.run(
        _profile(
            workspace_root,
            database=_copy(workspace_root, baseline, "run.sqlite3"),
            mapping="v1",
            revision="baseline",
        )
    )
    c08 = cast(dict[str, object], report["c08"])
    for name in ("rate", "ceiling"):
        block = cast(dict[str, object], c08[name])
        assert block["shared_validator"] is True
        query_refusal = cast(dict[str, object], block["query"])
        assert query_refusal["refused"] is True
        assert query_refusal["type"] == "FieldValueRejected"
        assert "stored value violates" in str(query_refusal["message"])
        function_refusal = cast(dict[str, object], block["function"])
        assert function_refusal["refused"] is True
        assert function_refusal["type"] == "FunctionCallDenied"
        assert "refused by the read gate" in str(function_refusal["message"])
        assert "0.07" not in str(block) and "0.01" not in str(block)
    invalid = cast(dict[str, object], c08["input"])
    assert invalid["refused"] is True
    assert invalid["canary_in_message"] is False
    assert "1.234" not in str(invalid["message"])
