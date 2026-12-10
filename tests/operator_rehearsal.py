"""Non-interactive clean-install operator rehearsal entry point.

One invocation admits and installs the locked candidate pair once (through
the session-scoped provisioning fixture shared by the lane tests), reruns
only the focused recovery vectors named below in fresh child processes of
the installed environments, and writes one machine-readable report. The
parent process is the lab host-operator: it orchestrates lanes and records
stop reasons, while open/quarantine decisions stay inside the lanes, where
the parent judges only through independent read-only observers and the
receiver's own database. Skipped vectors are recorded with a reason and
never receive a PASS from this rehearsal.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import cast

REPO_ROOT = Path(__file__).resolve().parents[1]
REPORT_SCHEMA = "operator-rehearsal-report/v1"
# Domain case of the delivery lane that is a blocked split subclaim of the
# last delivery claim in the frozen manifest order, not a separate claim.
BLOCKED_SPLIT_CASE = "relay_redrive_principal_grant"
_ABSOLUTE = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\|/)")


@dataclass(frozen=True)
class SelectedCase:
    case_id: str
    node_name: str


@dataclass(frozen=True)
class LaneSpec:
    name: str
    acceptance: str
    test_file: str
    report_env: str
    report_filename: str
    selected: tuple[SelectedCase, ...]
    all_cases: tuple[str, ...]


LANES: tuple[LaneSpec, ...] = (
    LaneSpec(
        name="commit-outcome",
        acceptance="A1",
        test_file="tests/test_commit_outcome_recovery.py",
        report_env="CODOLOGY_COMMIT_OUTCOME_REPORT",
        report_filename="commit-outcome-report.json",
        selected=(
            SelectedCase(
                "crash_before_commit",
                "test_crash_before_commit_leaves_no_partial_state",
            ),
            SelectedCase(
                "lost_ack_after_commit",
                "test_lost_ack_after_commit_reconciles_to_stored_committed",
            ),
        ),
        all_cases=(
            "cross_host_approval_field",
            "crash_before_commit",
            "lost_ack_after_commit",
            "restart_replay",
            "wrong_pin_scope_unknown",
            "parallel_same_key",
        ),
    ),
    LaneSpec(
        name="restore-open",
        acceptance="A2",
        test_file="tests/test_restore_open_gate.py",
        report_env="CODOLOGY_RESTORE_OPEN_REPORT",
        report_filename="restore-open-report.json",
        selected=(
            SelectedCase(
                "restore_reopens_exact_pending",
                "test_restore_reopens_pending_exactly",
            ),
            SelectedCase(
                "corrupt_backup_and_closure_quarantine",
                "test_corrupt_backup_and_closure_quarantine",
            ),
        ),
        all_cases=(
            "restore_reopens_exact_pending",
            "corrupt_backup_and_closure_quarantine",
            "revoke_after_anchor_refuses_then_regrant_commits",
            "retired_and_purged_keys_not_reissued",
            "pre_cutover_backup_not_rollback",
            "library_witness_restored_return",
        ),
    ),
    LaneSpec(
        name="delivery-receipt",
        acceptance="A3",
        test_file="tests/test_delivery_receipts.py",
        report_env="CODOLOGY_DELIVERY_RECEIPT_REPORT",
        report_filename="delivery-receipt-report.json",
        selected=(
            SelectedCase(
                "happy_delivery_one_notification_one_receipt",
                "test_happy_delivery_writes_one_notification_and_one_receipt",
            ),
            SelectedCase(
                "restore_before_send_dedups_by_receipt",
                "test_restore_before_send_dedups_by_existing_receipt",
            ),
            SelectedCase(
                "missing_receipt_quarantines_intent_other_delivers",
                "test_missing_receipt_quarantines_intent_other_intent_delivers",
            ),
        ),
        all_cases=(
            "happy_delivery_one_notification_one_receipt",
            "transient_before_write_redrive_after_restart",
            "lost_ack_redelivery_returns_duplicate_receipt",
            "restore_before_send_dedups_by_receipt",
            "missing_receipt_quarantines_intent_other_delivers",
            "effect_read_gate_authorized_reads_only",
            BLOCKED_SPLIT_CASE,
        ),
    ),
)

EXPECTED_CLAIMS_PER_ACCEPTANCE = {"A1": 6, "A2": 6, "A3": 6}
SKIPPED_REASON_OVERRIDES = {
    "library_witness_restored_return": (
        "Library witness is a lab-host lane, not an installed-candidate "
        "restore proof; not rerun by the clean-install rehearsal."
    ),
    BLOCKED_SPLIT_CASE: (
        "Stronger relay-principal grant subclaim stays blocked: the locked "
        "relay entry has no principal gate, so redrive authority is the lab "
        "operator role by procedure. Not rerun; no PASS claimed."
    ),
}
DEFAULT_SKIPPED_REASON = (
    "Focused rehearsal reruns only the vectors named for this lane; this "
    "vector's prior lane evidence stands separately and this report claims "
    "no PASS for it."
)


def _sanitize(value: object) -> object:
    """Drop absolute filesystem paths from observer output before saving."""
    if isinstance(value, str):
        cleaned = value.replace(str(REPO_ROOT), "<repo>").replace(
            str(REPO_ROOT).replace("\\", "/"), "<repo>"
        )
        if _ABSOLUTE.match(cleaned):
            return Path(cleaned.replace("\\", "/")).name
        return cleaned
    if isinstance(value, list):
        items = cast(list[object], value)
        return [_sanitize(item) for item in items]
    if isinstance(value, dict):
        mapping = cast(dict[object, object], value)
        return {str(key): _sanitize(item) for key, item in mapping.items()}
    return value


def _load_json(path: Path) -> dict[str, object] | None:
    if not path.is_file():
        return None
    loaded = json.loads(path.read_text(encoding="utf-8"))
    return cast(dict[str, object], loaded)


def _manifest_claims_by_acceptance(path: Path | None) -> dict[str, list[str]]:
    """Map acceptance groups to frozen claim ids, in manifest order."""
    if path is None:
        return {}
    payload = _load_json(path)
    if payload is None:
        return {}
    raw_claims = payload.get("claims")
    if not isinstance(raw_claims, list):
        return {}
    grouped: dict[str, list[str]] = {}
    entries = cast(list[object], raw_claims)
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        claim = cast(dict[str, object], entry)
        acceptance = claim.get("acceptance")
        claim_id = claim.get("claim_id")
        if isinstance(acceptance, str) and isinstance(claim_id, str):
            grouped.setdefault(acceptance, []).append(claim_id)
    return grouped


def _manifest_claim_id(
    lane: LaneSpec, case_id: str, grouped: dict[str, list[str]]
) -> tuple[str | None, str]:
    group = grouped.get(lane.acceptance, [])
    if len(group) != EXPECTED_CLAIMS_PER_ACCEPTANCE[lane.acceptance]:
        return None, "manifest_not_supplied_or_shape_mismatch"
    index = lane.all_cases.index(case_id)
    if index < len(group):
        return group[index], "lane_case_order"
    if case_id == BLOCKED_SPLIT_CASE:
        return group[-1], "blocked_split_subclaim_of_last_claim"
    return None, "no_manifest_position"


def _skipped_entry(
    lane: LaneSpec, case_id: str, grouped: dict[str, list[str]], reason: str | None = None
) -> dict[str, object]:
    claim_id, relation = _manifest_claim_id(lane, case_id, grouped)
    return {
        "case_id": case_id,
        "manifest_claim_id": claim_id,
        "manifest_relation": relation,
        "verdict": "not_rerun",
        "reason": reason or SKIPPED_REASON_OVERRIDES.get(case_id, DEFAULT_SKIPPED_REASON),
    }


def _junit_statuses(path: Path) -> dict[str, tuple[str, str]]:
    """Node name -> (status, message) from the pytest junit report."""
    statuses: dict[str, tuple[str, str]] = {}
    if not path.is_file():
        return statuses
    tree = ET.parse(path)
    for testcase in tree.getroot().iter("testcase"):
        name = testcase.get("name", "")
        status, message = "passed", ""
        for child in testcase:
            if child.tag == "skipped":
                status, message = "skipped", child.get("message", "")
            elif child.tag in {"failure", "error"}:
                status, message = child.tag, child.get("message", "")
        statuses[name] = (status, message)
    return statuses


def _checkout_revision() -> str | None:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    revision = result.stdout.strip()
    return revision or None


def _lane_claims(report: dict[str, object] | None) -> dict[str, dict[str, object]]:
    if report is None:
        return {}
    raw = report.get("claims")
    claims: dict[str, dict[str, object]] = {}
    if isinstance(raw, list):
        entries = cast(list[object], raw)
        for entry in entries:
            if isinstance(entry, dict):
                claim = cast(dict[str, object], entry)
                claim_id = claim.get("claim_id")
                if isinstance(claim_id, str):
                    claims[claim_id] = claim
    return claims


def _run_lane_group(
    lanes: tuple[LaneSpec, ...], output_dir: Path, lab_root: Path
) -> tuple[int, dict[str, tuple[str, str]]]:
    nodes: list[str] = []
    for lane in lanes:
        for selected in lane.selected:
            nodes.append(f"{lane.test_file}::{selected.node_name}")
    junit_path = output_dir / "pytest-junit.xml"
    env = os.environ.copy()
    for lane in LANES:
        env.pop(lane.report_env, None)
    for lane in lanes:
        env[lane.report_env] = str(output_dir / lane.report_filename)
    env["UV_NO_INDEX"] = "1"
    command = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "-p",
        "no:cacheprovider",
        f"--basetemp={lab_root}",
        f"--junitxml={junit_path}",
        *nodes,
    ]
    result = subprocess.run(
        command, cwd=REPO_ROOT, env=env, capture_output=True, text=True, check=False
    )
    sys.stdout.write(result.stdout)
    if result.stderr:
        sys.stderr.write(result.stderr)
    return result.returncode, _junit_statuses(junit_path)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        default=".tmp/operator-rehearsal",
        help="Report directory; the lab scratch subdir inside it is removed after the run.",
    )
    parser.add_argument(
        "--manifest",
        default=None,
        help="Frozen claim manifest JSON used only to trace lane cases to claim ids.",
    )
    parser.add_argument(
        "--lanes",
        default=",".join(lane.name for lane in LANES),
        help="Comma-separated lane subset of: " + ", ".join(lane.name for lane in LANES),
    )
    parser.add_argument("--seed", default="clean-install-rehearsal-v1")
    parser.add_argument(
        "--expected-pinned-revision",
        default=None,
        help="If given, the run fails unless every lane report pins this revision.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    requested = [name.strip() for name in args.lanes.split(",") if name.strip()]
    known = {lane.name for lane in LANES}
    unknown = [name for name in requested if name not in known]
    if unknown or not requested:
        print(f"unknown or empty --lanes: {args.lanes}", file=sys.stderr)
        return 2
    selected_lanes = tuple(lane for lane in LANES if lane.name in requested)

    output_dir = Path(args.output_dir)
    if not output_dir.is_absolute():
        output_dir = REPO_ROOT / output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    lab_root = output_dir / "lab"
    shutil.rmtree(lab_root, ignore_errors=True)

    grouped = _manifest_claims_by_acceptance(Path(args.manifest) if args.manifest else None)

    pytest_exit = 0
    junit: dict[str, tuple[str, str]] = {}
    try:
        pytest_exit, junit = _run_lane_group(selected_lanes, output_dir, lab_root)
    finally:
        # One-shot lab resources: teardown on success and failure alike.
        # Lane reports already captured the observer/receiver literals.
        shutil.rmtree(lab_root, ignore_errors=True)
    lab_removed = not lab_root.exists()

    lane_entries: list[dict[str, object]] = []
    skipped_vectors: list[dict[str, object]] = []
    pinned_revisions: set[str] = set()
    wheel_digests: set[str] = set()
    build_digests: set[str] = set()
    any_failed = False
    any_blocked = False

    for lane in LANES:
        if lane.name not in requested:
            skipped = [
                _skipped_entry(
                    lane,
                    case_id,
                    grouped,
                    "lane_not_selected_by_operator_input; not rerun in this rehearsal.",
                )
                for case_id in lane.all_cases
            ]
            skipped_vectors.extend({"lane": lane.name, **entry} for entry in skipped)
            lane_entries.append(
                {
                    "lane": lane.name,
                    "acceptance": lane.acceptance,
                    "test_file": lane.test_file,
                    "verdict": "not_selected",
                    "stop_reason": "lane_not_selected_by_operator_input",
                    "selected_cases": [],
                    "skipped_cases": skipped,
                }
            )
            continue

        report = _load_json(output_dir / lane.report_filename)
        claims = _lane_claims(report)
        if report is not None and isinstance(report.get("pinned_revision"), str):
            pinned_revisions.add(cast(str, report["pinned_revision"]))

        selected_entries: list[dict[str, object]] = []
        skip_messages: list[str] = []
        lane_failed = False
        for selected in lane.selected:
            claim = claims.get(selected.case_id)
            status, message = junit.get(selected.node_name, ("missing", ""))
            if status == "skipped":
                skip_messages.append(message)
            claim_id, relation = _manifest_claim_id(lane, selected.case_id, grouped)
            if claim is None:
                verdict = "skipped" if status == "skipped" else "missing"
                lane_failed = lane_failed or verdict == "missing"
                observed: dict[str, object] = {"junit_status": status, "junit_message": message}
            else:
                verdict = str(claim.get("verdict", "missing"))
                if verdict != "PASS":
                    lane_failed = True
                if isinstance(claim.get("wheel_digest"), str):
                    wheel_digests.add(cast(str, claim["wheel_digest"]))
                raw_builds = claim.get("build_digests")
                if isinstance(raw_builds, list):
                    build_items = cast(list[object], raw_builds)
                    build_digests.update(str(item) for item in build_items)
                observed = cast(
                    dict[str, object],
                    _sanitize({k: v for k, v in claim.items() if k not in {"claim_id", "verdict"}}),
                )
            selected_entries.append(
                {
                    "case_id": selected.case_id,
                    "manifest_claim_id": claim_id,
                    "manifest_relation": relation,
                    "verdict": verdict,
                    "observed": observed,
                }
            )

        selected_ids = {selected.case_id for selected in lane.selected}
        skipped = [
            _skipped_entry(lane, case_id, grouped)
            for case_id in lane.all_cases
            if case_id not in selected_ids
        ]
        skipped_vectors.extend({"lane": lane.name, **entry} for entry in skipped)

        if report is None:
            verdict_lane, stop_reason = "FAIL", "lane_report_missing_after_pytest"
            lane_failed = True
        elif skip_messages and all(entry["verdict"] == "skipped" for entry in selected_entries):
            verdict_lane = "BLOCKED"
            stop_reason = "fixture_skipped: " + "; ".join(sorted(set(skip_messages)))
        elif lane_failed or pytest_exit != 0:
            verdict_lane, stop_reason = "FAIL", f"focused_vector_failed_pytest_exit_{pytest_exit}"
        else:
            verdict_lane, stop_reason = "PASS", "focused_vectors_passed"
        any_failed = any_failed or verdict_lane == "FAIL"
        any_blocked = any_blocked or verdict_lane == "BLOCKED"
        lane_entries.append(
            {
                "lane": lane.name,
                "acceptance": lane.acceptance,
                "test_file": lane.test_file,
                "report_file": lane.report_filename,
                "verdict": verdict_lane,
                "stop_reason": stop_reason,
                "selected_cases": selected_entries,
                "skipped_cases": skipped,
            }
        )

    pinned_mismatch = bool(
        args.expected_pinned_revision and pinned_revisions != {args.expected_pinned_revision}
    )
    if any_failed or pinned_mismatch:
        overall, exit_code = "FAIL", 1
    elif any_blocked:
        overall, exit_code = "BLOCKED", 2
    else:
        overall, exit_code = "PASS", 0
    selected_pass = sum(
        1
        for lane in lane_entries
        for case in cast(list[dict[str, object]], lane["selected_cases"])
        if case["verdict"] == "PASS"
    )
    selected_total = sum(len(cast(list[object], lane["selected_cases"])) for lane in lane_entries)

    payload: dict[str, object] = {
        "schema": REPORT_SCHEMA,
        "checkout_revision": _checkout_revision(),
        "candidate": {
            "pinned_revisions": sorted(pinned_revisions),
            "expected_pinned_revision": args.expected_pinned_revision,
            "pinned_mismatch": pinned_mismatch,
            "wheel_digests": sorted(wheel_digests),
            "build_digests": sorted(build_digests),
        },
        "seed": args.seed,
        "config": {
            "lanes_selected": [lane.name for lane in selected_lanes],
            "offline": True,
            "credentials": "none issued by this runner; lane children strip ambient env",
            "roles": [
                "lab host-operator (this parent: orchestration and stop reasons)",
                "lane children (business work on the installed candidate)",
                "independent read-only observers and receiver database (verdicts)",
            ],
            "python": sys.version.split()[0],
        },
        "pytest_exit_code": pytest_exit,
        "teardown": {
            "lab_root_removed": lab_removed,
            "method": "pytest basetemp under the output lab dir removed in finally",
        },
        "lanes": lane_entries,
        "skipped_vectors": skipped_vectors,
        "summary": {
            "overall_verdict": overall,
            "verdict_scope": "selected_lanes_focused_vectors_only",
            "selected_pass": selected_pass,
            "selected_total": selected_total,
            "not_rerun_count": len(skipped_vectors),
        },
    }
    report_path = output_dir / "rehearsal-report.json"
    report_path.write_text(json.dumps(payload, sort_keys=True, indent=1) + "\n", encoding="utf-8")
    print(f"rehearsal overall={overall} selected_pass={selected_pass}")
    print(f"report={report_path.name} teardown_lab_removed={lab_removed}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
