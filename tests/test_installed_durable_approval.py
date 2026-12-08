"""Process and host evidence for the installed Budget-to-approval lifecycle."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from approval_candidate_inputs import CONFIG_NAME, ApprovalCandidateInputError, load
from host_durable_approval_support import (
    AMOUNT,
    REQUEST_KEY,
    waiting_record,
)
from installed_durable_approval_inputs import (
    EXPECTED_ROOT_WHEEL_DIGEST,
    EXPECTED_SOURCE_REVISION,
    EXTRAS,
    ROOT,
    ROOTS,
    CandidateInput,
    Case,
    InputProvisionError,
    load_trust,
    stage_case,
    stage_inputs,
    verify_graph_snapshot,
)
from installed_durable_approval_support import (
    HOST_B,
    HOST_B_CREDENTIAL,
    LoadedCase,
    load_case,
    observe,
    readonly_rows,
    row,
)

from codology.artifacts.build import digest_path, load_lock_closure
from codology.artifacts.candidate_install import InstalledCandidate

_RUNNER = "run_installed_durable_approval_worker.py"
_PIN_REFERENCE = "approval-action-pin"
_PROTECTED = ("B-1", "PO-1", "99_999", "CANARY_SCOPE_SENTINEL")


def _scratch(prefix: str) -> Path:
    return ROOT / ".tmp" / f"{prefix}-{uuid.uuid4().hex}"


@pytest.fixture(scope="module")
def candidate_input() -> Iterator[CandidateInput]:
    house = os.environ.get("CODOLOGY_CANDIDATE_WHEELHOUSE")
    wheel = os.environ.get("CODOLOGY_CANDIDATE_WHEEL")
    trust = os.environ.get("CODOLOGY_CANDIDATE_TRUST_INPUT")
    if not all((house, wheel, trust)):
        pytest.fail(
            "explicit candidate wheelhouse, wheel and independent trust inputs are required"
        )
    trust_path = Path(cast(str, trust)).resolve()
    wheelhouse = Path(cast(str, house)).resolve()
    loaded = load_trust(trust_path, wheelhouse=wheelhouse)
    if loaded.wheel != Path(cast(str, wheel)).resolve():
        pytest.fail("the explicit wheel disagrees with the independent trust record")
    if (
        loaded.revision != EXPECTED_SOURCE_REVISION
        or loaded.root_digest != EXPECTED_ROOT_WHEEL_DIGEST
    ):
        pytest.fail("the candidate does not match the reviewed checkpoint")
    yield loaded


@pytest.fixture()
def case(candidate_input: CandidateInput, request: pytest.FixtureRequest) -> Iterator[Case]:
    label = request.node.name.split("[", 1)[0]
    root = _scratch(f"installed-approval-{label}")
    try:
        yield stage_case(root, candidate_input, label=label)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _child(
    case_or_root: Case | Path,
    mode: str,
    payload: dict[str, Any],
    *,
    python: Path | None = None,
    app: Path | None = None,
) -> dict[str, Any]:
    root = case_or_root if isinstance(case_or_root, Path) else case_or_root.root
    config = json.loads((root / "case.json").read_text(encoding="utf-8"))
    child_python = python or Path(str(config["python"]))
    working = app or Path(str(config["app"]))
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "VIRTUAL_ENV")
    }
    environment["PYTHONNOUSERSITE"] = "1"
    message = {"mode": mode, "case": str(root), **payload}
    completed = subprocess.run(
        [str(child_python), "-I", str(working / _RUNNER)],
        check=False,
        input=json.dumps(message),
        text=True,
        capture_output=True,
        cwd=working,
        env=environment,
        timeout=240,
    )
    if completed.returncode != 0:
        raise AssertionError(
            f"{mode} child failed: {(completed.stderr or completed.stdout)[-1600:]}"
        )
    result = cast(dict[str, Any], json.loads(completed.stdout))
    if result.get("status") == "worker_error":
        raise AssertionError(f"{mode} child refused its setup: {result['error']}")
    if result.get("origin") is not None:
        site_packages = (child_python.parents[1] / "Lib" / "site-packages").resolve()
        origin = Path(str(result["origin"])).resolve()
        assert origin.is_relative_to(site_packages), result
    return result


def _loaded(case: Case) -> LoadedCase:
    return load_case(case.root)


def _issue(case: Case, label: str, flags: dict[str, Any] | None = None) -> dict[str, Any]:
    selected = dict(flags or {})
    return _child(case, "issue", {"label": label, "flags": selected})


def _pending(
    case: Case,
    locator: str,
    *,
    flags: dict[str, Any] | None = None,
    amount: object = AMOUNT,
    request_key: str = REQUEST_KEY,
) -> dict[str, Any]:
    selected = dict(flags or {})
    return _child(
        case,
        "dispatch",
        {"locator": locator, "amount": amount, "request_key": request_key, "flags": selected},
    )


def _approve(
    case: Case,
    execution_id: str,
    *,
    flags: dict[str, Any] | None = None,
    fingerprint: object | None = None,
) -> dict[str, Any]:
    selected = dict(flags or {})
    payload: dict[str, Any] = {"execution_id": execution_id, "flags": selected}
    if fingerprint is not None:
        payload["fingerprint"] = fingerprint
    return _child(case, "approve", payload)


def _resume(
    case: Case,
    execution_id: str,
    *,
    flags: dict[str, Any] | None = None,
    python: Path | None = None,
) -> dict[str, Any]:
    selected = dict(flags or {})
    return _child(
        case,
        "resume",
        {"execution_id": execution_id, "flags": selected},
        python=python,
    )


def _damage(case: Case, kind: str, execution_id: str) -> dict[str, Any]:
    return _child(case, "damage", {"kind": kind, "execution_id": execution_id})


def _assert_refusal(result: dict[str, Any], locator: str | None = None) -> None:
    assert result["status"] == "refused"
    text = " ".join(cast(list[str], result["texts"]))
    if locator is not None:
        assert locator not in text
    for protected in _PROTECTED:
        assert protected not in text


def _assert_unchanged(case: Case, before: dict[str, Any]) -> None:
    assert observe(_loaded(case)) == before


def _assert_issue_only(case: Case, before: dict[str, Any], locator: str) -> dict[str, Any]:
    """Issuing a locator may add its durable record and nothing else."""
    after = observe(_loaded(case))
    for table in (
        "orders",
        "budgets",
        "ledger",
        "decisions",
        "audit",
        "outbox",
        "outcomes",
        "receipts",
        "blobs",
    ):
        assert after[table] == before[table]
    assert after["locators"] == (*before["locators"], (locator,))
    return after


def _assert_pending(case: Case, execution_id: str, before: dict[str, Any]) -> None:
    loaded = _loaded(case)
    after = observe(loaded)
    for table in ("orders", "budgets", "decisions", "audit", "outbox", "outcomes"):
        assert after[table] == before[table]
    receipts = cast(tuple[tuple[object, ...], ...], after["receipts"])
    assert len(receipts) == 1 and receipts[0][0] == execution_id
    assert receipts[0][1] == "AWAITING_APPROVAL"
    ledger = cast(tuple[tuple[object, ...], ...], after["ledger"])
    assert len(ledger) == 1
    assert ledger[0][:2] == ("tenant-a", "procurement-requester")
    assert ledger[0][3] == REQUEST_KEY and ledger[0][4] == "AWAITING_APPROVAL"
    assert after["blobs"]
    pending = waiting_record(loaded.lab.database, execution_id)
    assert pending.execution_id == execution_id
    receipt = loaded.closure.load(pending.closure)
    assert receipt.execution_id == execution_id
    pin = json.loads(receipt.pin)
    assert pin["revision"] == loaded.lab.trust.revision
    assert pin == loaded.lab.resolved.pin.document()
    expected_objects = {
        (
            "finance.budget",
            "B-1",
            cast(int, row(before, "budgets", "B-1")[5]),
        ),
        (
            "procurement.purchase_order",
            "PO-1",
            cast(int, row(before, "orders", "PO-1")[5]),
        ),
    }
    observed_objects = {
        (item.identity, item.key, item.version) for item in pending.material_intent.object_versions
    }
    assert observed_objects == expected_objects


def _prepared_pending(case: Case, *, request_key: str = REQUEST_KEY) -> tuple[str, dict[str, Any]]:
    issued = _issue(case, f"issue-{request_key}")
    pending = _pending(
        case,
        str(issued["locator"]),
        request_key=request_key,
    )
    assert pending["status"] == "pending", pending.get("texts")
    execution_id = str(pending["execution_id"])
    return execution_id, observe(_loaded(case))


def test_candidate_pins_and_inventory_match_independent_build(
    candidate_input: CandidateInput, case: Case
) -> None:
    assert candidate_input.revision == EXPECTED_SOURCE_REVISION
    assert candidate_input.root_digest == EXPECTED_ROOT_WHEEL_DIGEST
    assert candidate_input.wheel.is_relative_to(candidate_input.root)
    assert digest_path(candidate_input.wheel) == candidate_input.root_digest
    closure = load_lock_closure(ROOT / "uv.lock", list(ROOTS), list(EXTRAS))
    assert tuple((item.name, item.version, item.digest) for item in closure) == tuple(
        (item.name, item.version, item.digest) for item in candidate_input.pins.provenance.closure
    )
    for pin in candidate_input.pins.wheels:
        assert digest_path(candidate_input.wheelhouse / pin.filename) == pin.digest
    boot = _child(case, "boot", {})
    assert boot["status"] == "booted"
    installed: InstalledCandidate = case.installed
    assert tuple(sorted(installed.inventory)) == tuple(
        sorted(
            (pin.name.lower().replace("_", "-"), pin.version) for pin in candidate_input.pins.wheels
        )
    )
    site_packages = (case.installed.python.parents[1] / "Lib" / "site-packages").resolve()
    assert Path(str(boot["origin"])).is_relative_to(site_packages)


@pytest.mark.parametrize("damage", ("trust_digest", "app_bytes", "manifest_bytes", "missing_wheel"))
def test_changed_candidate_inputs_refuse_before_any_host_or_install(
    candidate_input: CandidateInput, damage: str
) -> None:
    root = _scratch(f"installed-input-refusal-{damage}")
    try:
        stage_inputs(root, candidate_input, child_files=False)
        inputs_root = root / "inputs"
        config_path = inputs_root / CONFIG_NAME
        config = cast(dict[str, Any], json.loads(config_path.read_text(encoding="utf-8")))
        if damage == "trust_digest":
            cast(list[dict[str, str]], config["candidate"]["wheels"])[0]["digest"] = (
                "sha256:" + "0" * 64
            )
            config_path.write_text(json.dumps(config, sort_keys=True), encoding="utf-8")
        elif damage == "app_bytes":
            (inputs_root / "graph" / "approve.py").write_bytes(b"changed\n")
        elif damage == "manifest_bytes":
            (inputs_root / "operation-manifest.json").write_bytes(b"changed\n")
        else:
            (inputs_root / "wheelhouse" / candidate_input.wheel.name).unlink()
        with pytest.raises(ApprovalCandidateInputError):
            load(inputs_root)
        assert not (root / "admitted").exists()
        assert not (root / "environment").exists()
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_mutated_staged_graph_fails_reviewed_snapshot(candidate_input: CandidateInput) -> None:
    """The fixed expected pins reject an unreviewed staged graph mutation."""
    root = _scratch("installed-graph-mutation")
    try:
        module, inputs, trusted_pin, app = stage_inputs(root, candidate_input, child_files=False)
        verify_graph_snapshot(inputs, trusted_pin, module, module.bound())
        lab_path = app / "examples" / "evolution_pending" / "lab.py"
        lab_path.write_bytes(lab_path.read_bytes() + b"\n# unreviewed mutation\n")
        spec = importlib.util.spec_from_file_location("mutated_approval_graph", lab_path)
        assert spec is not None and spec.loader is not None
        mutated = importlib.util.module_from_spec(spec)
        sys.path.insert(0, str(app))
        sys.modules[str(spec.name)] = mutated
        try:
            spec.loader.exec_module(mutated)
            mutated_bound = mutated.bound()
        finally:
            sys.path.remove(str(app))
        with pytest.raises(InputProvisionError, match="differs from review"):
            verify_graph_snapshot(inputs, trusted_pin, mutated, mutated_bound)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_issuer_exit_then_restarted_host_seals_exact_pending(case: Case) -> None:
    loaded = _loaded(case)
    before = observe(loaded)
    issued = _issue(case, "issue-restart")
    locator = str(issued["locator"])
    after_issue = _assert_issue_only(case, before, locator)
    assert _child(case, "probe", {"flags": {}})["status"] == "probed"
    _assert_unchanged(case, after_issue)
    rows = readonly_rows(
        loaded.lab.store_path,
        "SELECT payload, namespace_id FROM durable_locator_record WHERE record_id = ?",
        (locator,),
    )
    assert len(rows) == 1
    record = cast(dict[str, Any], json.loads(str(rows[0][0])))
    assert record["pin_reference"] == _PIN_REFERENCE
    assert rows[0][1] == "approval-dispatch-namespace"
    target = cast(dict[str, Any], record["target"])
    assert target["definition_identity"] == "finance.budget"
    assert target["definition_version"] == "1.0.0"
    assert target["canonical_key"] == "B-1"
    assert target["tenant"] == "tenant-a"
    assert target["scope"] == "team-1"
    assert target["observed_revision"] == row(before, "budgets", "B-1")[5]
    pending = _pending(case, locator)
    assert issued["pid"] != pending["pid"]
    assert pending["status"] == "pending"
    _assert_pending(case, str(pending["execution_id"]), after_issue)


def test_resolver_host_b_with_own_credential_seals_exact_pending(case: Case) -> None:
    before = observe(_loaded(case))
    issued = _issue(case, "issue-host-b", flags={"issuer_audience": HOST_B})
    after_issue = _assert_issue_only(case, before, str(issued["locator"]))
    flags = {"host_b": True, "audience": HOST_B}
    pending = _pending(case, str(issued["locator"]), flags=flags)
    assert pending["status"] == "pending", pending.get("texts")
    assert issued["pid"] != pending["pid"]
    assert HOST_B_CREDENTIAL not in json.dumps(pending)
    _assert_pending(case, str(pending["execution_id"]), after_issue)


@pytest.mark.parametrize(
    ("name", "flags", "fault"),
    (
        ("unenrolled", {"unenrolled": True}, None),
        (
            "wrong_audience",
            {"wrong_audience": True, "trust_suffix": "audience"},
            None,
        ),
        (
            "wrong_namespace",
            {
                "namespace": "other-namespace",
                "trust_suffix": "namespace",
            },
            None,
        ),
        (
            "wrong_tenant",
            {
                "tenant": "tenant-b",
                "subject": "tenant-b-requester",
                "skip_order_handle": True,
            },
            None,
        ),
        ("missing_pin", {"omit_pin": True}, None),
        ("tampered_pin", {"tampered_pin": True}, None),
        ("swapped_pin", {"swapped_pin": True}, None),
        ("revoked_read", {"revoke_read": True}, None),
        ("revoked_invoke", {"revoke_invoke": True}, None),
        ("invalid_amount", {}, "amount"),
        ("stale_budget", {}, "stale_budget"),
    ),
)
def test_dispatch_refusals_leave_no_record_or_canary_leak(
    case: Case, name: str, flags: dict[str, Any], fault: str | None
) -> None:
    before = observe(_loaded(case))
    issued = _issue(case, f"issue-{name}")
    locator = str(issued["locator"])
    after_issue = _assert_issue_only(case, before, locator)
    if fault == "stale_budget":
        _damage(case, "stale_budget", "unused")
        after_damage = observe(_loaded(case))
    else:
        after_damage = after_issue
    refused = _pending(
        case,
        locator,
        flags=flags,
        amount=True if fault == "amount" else AMOUNT,
    )
    _assert_refusal(refused, locator)
    _assert_unchanged(case, after_damage)
    assert (
        readonly_rows(
            _loaded(case).lab.database,
            "SELECT execution_id FROM request_ledger",
        )
        == ()
    )


def test_approver_preview_and_decision_are_independent(case: Case) -> None:
    execution_id, before = _prepared_pending(case)
    approver = _approve(
        case,
        execution_id,
        flags={"subject": "finance-approver"},
    )
    assert approver["decision"] == "APPROVE", approver
    loaded = _loaded(case)
    after = observe(loaded)
    pending = waiting_record(loaded.lab.database, execution_id)
    for table in ("orders", "budgets", "ledger", "outbox", "outcomes"):
        assert after[table] == before[table]
    decisions = cast(tuple[tuple[object, ...], ...], after["decisions"])
    assert len(decisions) == 1
    assert decisions[0][1] == execution_id and decisions[0][2] == "APPROVE"
    assert decisions[0][3] == pending.material_intent.fingerprint
    principal = json.loads(str(decisions[0][4]))
    assert principal["identity"] == "finance-approver"
    assert principal["tenant"] == "tenant-a"


@pytest.mark.parametrize("fault", ("revoke_before_persist", "interrupted_sealer"))
def test_pending_faults_leave_no_serviceable_record(case: Case, fault: str) -> None:
    before = observe(_loaded(case))
    locator = str(_issue(case, f"issue-{fault}")["locator"])
    after_issue = _assert_issue_only(case, before, locator)
    flags = {
        "revoke_before_persist": fault == "revoke_before_persist",
        "interrupted_sealer": fault == "interrupted_sealer",
    }
    refused = _pending(case, locator, flags=flags)
    _assert_refusal(refused, locator)
    if fault == "interrupted_sealer":
        after = observe(_loaded(case))
        assert {key: value for key, value in after.items() if key != "blobs"} == {
            key: value for key, value in after_issue.items() if key != "blobs"
        }
        assert set(after["blobs"]) > set(after_issue["blobs"])
    else:
        _assert_unchanged(case, after_issue)
    assert (
        readonly_rows(_loaded(case).lab.database, "SELECT execution_id FROM request_ledger") == ()
    )


@pytest.mark.parametrize(
    ("name", "flags", "fingerprint"),
    (
        (
            "foreign_approver",
            {"tenant": "tenant-b", "subject": "tenant-b-requester"},
            None,
        ),
        ("self_approval", {}, None),
        ("wrong_fingerprint", {"subject": "finance-approver"}, "0" * 64),
    ),
)
def test_approver_refusals_write_no_decision(
    case: Case, name: str, flags: dict[str, Any], fingerprint: str | None
) -> None:
    execution_id, before = _prepared_pending(case)
    refused = _approve(case, execution_id, flags=flags, fingerprint=fingerprint)
    _assert_refusal(refused)
    after = observe(_loaded(case))
    assert after["decisions"] == before["decisions"] == ()
    assert after["outbox"] == before["outbox"] == ()
    assert after["ledger"] == before["ledger"]


def test_restored_environment_commits_once_and_replays(case: Case) -> None:
    execution_id, before = _prepared_pending(case)
    approved = _approve(case, execution_id, flags={"subject": "finance-approver"})
    assert approved.get("decision") == "APPROVE", approved
    decision_state = observe(_loaded(case))
    assert decision_state["orders"] == before["orders"]
    assert decision_state["budgets"] == before["budgets"]
    assert decision_state["outbox"] == ()
    restored = _child(
        case,
        "restore",
        {"execution_id": execution_id, "environment": str(case.root / "restored-environment")},
    )
    assert restored["status"] == "restored"
    original = case.installed
    shutil.rmtree(original.environment, ignore_errors=True)
    shutil.rmtree(case.root / "admitted", ignore_errors=True)
    shutil.rmtree(case.inputs.root / "wheelhouse", ignore_errors=True)
    assert not original.environment.exists()
    assert not (case.inputs.root / "wheelhouse").exists()
    restored_config = json.loads((case.root / "restored.json").read_text(encoding="utf-8"))
    restored_python = Path(str(restored_config["python"]))
    boot = _child(case, "boot", {}, python=restored_python)
    assert boot["status"] == "booted"
    assert boot["origin"] == restored_config["module_origin"]
    resumed = _resume(case, execution_id, python=restored_python)
    assert boot["pid"] != resumed["pid"]
    assert resumed.get("decision") == "COMMITTED", resumed.get("detail") or resumed.get("texts")
    after = observe(_loaded(case))
    order = row(after, "orders", "PO-1")
    budget = row(after, "budgets", "B-1")
    assert order[3:6] == ("APPROVED", AMOUNT, 2)
    assert budget[4:6] == (AMOUNT, 2)
    assert budget[3] == row(before, "budgets", "B-1")[3]
    ledger = cast(tuple[tuple[object, ...], ...], after["ledger"])
    assert len(ledger) == 1
    assert ledger[0][3:] == (REQUEST_KEY, "COMMITTED")
    assert after["decisions"] == decision_state["decisions"]
    assert [item[2] for item in after["outcomes"]] == ["COMMITTED"]
    outbox = cast(tuple[tuple[object, ...], ...], after["outbox"])
    assert len(outbox) == 1
    assert outbox[0][0] == f"{execution_id}:procurement.purchase_order_approved"
    assert outbox[0][3] == "PENDING"
    document = cast(dict[str, Any], json.loads(str(outbox[0][2])))
    assert document["effect"] == {
        "identity": "procurement.purchase_order_approved",
        "version": "1.0.0",
    }
    assert document["execution_id"] == execution_id
    assert document["action"] == {
        "identity": "procurement.approve_purchase_order",
        "version": "1.1.0",
    }
    assert document["approver"] == "finance-approver"
    assert document["payload"]["approved_amount"] == AMOUNT
    assert "PO-1" in json.dumps(document["payload"]["order"])
    replay = _resume(case, execution_id, python=restored_python)
    assert replay["decision"] == "COMMITTED"
    assert observe(_loaded(case)) == after


@pytest.mark.parametrize(
    "fault",
    (
        "pin_missing",
        "receipt_missing",
        "receipt_digest",
        "receipt_foreign",
        "blob_missing",
        "blob_tampered",
    ),
)
def test_resume_refuses_broken_pin_or_retained_bytes(case: Case, fault: str) -> None:
    execution_id, _ = _prepared_pending(case)
    _approve(case, execution_id, flags={"subject": "finance-approver"})
    if fault == "receipt_foreign":
        foreign_execution_id, _ = _prepared_pending(case, request_key=f"{REQUEST_KEY}-foreign")
        assert foreign_execution_id != execution_id
    _damage(case, fault, execution_id)
    before = observe(_loaded(case))
    refused = _resume(case, execution_id)
    _assert_refusal(refused)
    _assert_unchanged(case, before)


@pytest.mark.parametrize("fault", ("wrong_graph", "wrong_provider", "omit_closure_gate"))
def test_resume_refuses_wrong_environment_binding(case: Case, fault: str) -> None:
    execution_id, _ = _prepared_pending(case)
    _approve(case, execution_id, flags={"subject": "finance-approver"})
    before = observe(_loaded(case))
    flags = {fault: True}
    refused = _resume(case, execution_id, flags=flags)
    _assert_refusal(refused)
    _assert_unchanged(case, before)


@pytest.mark.parametrize("fault", ("revoke_requester", "revoke_approver", "last_gate_revocation"))
def test_resume_revocations_rollback_or_deny(case: Case, fault: str) -> None:
    execution_id, _ = _prepared_pending(case)
    _approve(case, execution_id, flags={"subject": "finance-approver"})
    if fault in ("revoke_requester", "revoke_approver"):
        _damage(case, fault, execution_id)
    before = observe(_loaded(case))
    result = _resume(
        case,
        execution_id,
        flags={"last_gate_revocation": fault == "last_gate_revocation"},
    )
    assert result["status"] in ("refused", "resumed")
    if result["status"] == "resumed":
        assert result["decision"] == "DENIED"
    assert observe(_loaded(case)) == before
    assert before["outcomes"] == ()


def test_changed_material_intent_requires_reapproval(case: Case) -> None:
    execution_id, _ = _prepared_pending(case)
    _approve(case, execution_id, flags={"subject": "finance-approver"})
    _damage(case, "material_drift", execution_id)
    before = observe(_loaded(case))
    result = _resume(case, execution_id)
    assert result["status"] == "resumed" and result["decision"] == "AWAITING_APPROVAL"
    after = observe(_loaded(case))
    for table in ("orders", "budgets", "decisions", "outbox"):
        assert after[table] == before[table]
    assert [item[2] for item in after["outcomes"]] == ["REAPPROVAL"]
