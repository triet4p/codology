"""Maintained evolution lane registry: integrity, A anchors and exit semantics."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

import pytest

from conformance.evolution.lane import EXIT_MATCH, EXIT_NOT_EVALUATED, run_lane

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / "conformance" / "evolution" / "registry.json"
EARLY_MANIFEST = ROOT / "conformance" / "evolution" / "manifest.json"
PINNED_MANIFEST = ROOT / "conformance" / "evolution" / "fixtures" / "pinned" / "manifest.json"

type _Object = dict[str, Any]


def _read(path: Path) -> _Object:
    return cast(_Object, json.loads(path.read_text(encoding="utf-8")))


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def lane_report() -> tuple[int, _Object]:
    return run_lane(REGISTRY)


def test_registry_binds_every_non_a_baseline_to_its_exact_a_anchor() -> None:
    registry = _read(REGISTRY)
    baselines = cast(_Object, registry["baselines"])
    a_historical = cast(_Object, baselines["A-historical"])
    a_diff = cast(_Object, baselines["A-diff-pin"])
    a_wire = cast(_Object, baselines["A-wire-pin"])
    assert a_historical["role"] == "historical_slice"
    assert a_diff["role"] == "derived_diff_anchor"
    assert a_diff["anchor"] == "A-historical"
    assert a_wire["anchor"] == "A-historical"
    for label in ("ir", "payload"):
        assert _sha256(ROOT / str(a_historical[label])) == _sha256(ROOT / str(a_wire[label]))
    for baseline_id, raw in baselines.items():
        record = cast(_Object, raw)
        if baseline_id.startswith("policy-counterexample-"):
            assert record["role"].startswith("fail_closed_counterexample") or (
                "negative_" in str(record["role"])
            )
            continue
        if baseline_id.startswith("A-"):
            continue
        anchor_id = str(record["pairAnchor"])
        anchor = cast(_Object, baselines[anchor_id])
        assert anchor_id == "A-diff-pin"
        if "beforeRevision" in record:
            assert str(record["beforeRevision"]) == "1.0.0"
        assert anchor["irFormat"] == record["irFormat"] == "codology.ir.minimal/2"
        baseline_sha = cast(_Object, record["sha256"])
        assert _sha256(ROOT / str(record["ir"])) == baseline_sha["ir"]


def test_lane_gate_passes_integrity_and_distinct_exit_semantics(
    lane_report: tuple[int, _Object],
) -> None:
    exit_code, report = lane_report
    assert exit_code == EXIT_MATCH
    assert report["status"] == "pass"
    assert report["integrity"]["status"] == "pass"
    assert cast(int, report["integrity"]["pinsChecked"]) >= 60
    cases = cast(list[_Object], report["cases"])
    by_id = {str(case["id"]): case for case in cases}
    assert len(cases) == 14
    assert by_id["diff-a-to-a"]["observedExit"] == 0
    assert by_id["diff-a-to-b"]["observedExit"] == 1
    assert by_id["policy-a-to-a"]["observedExit"] == 0
    assert by_id["policy-a-to-a"]["verdicts"] == {"wire": "pass", "source": "pass"}
    assert by_id["policy-a-to-b-report"]["observedExit"] == 1
    assert by_id["policy-a-to-b-report"]["verdicts"] == {"wire": "pass", "source": "violation"}
    assert by_id["policy-a-to-b-block"]["observedExit"] == 3
    assert by_id["policy-c-same-major"]["observedExit"] == 3
    assert by_id["policy-c-same-major"]["verdicts"] == {"wire": "violation", "source": "pass"}
    assert by_id["policy-missing-baseline"]["observedExit"] == 2
    assert report["summary"]["exitCodesObserved"] == [0, 1, 2, 3]


def test_b_to_c_policy_cases_are_anchored_and_cite_both_field_removals(
    lane_report: tuple[int, _Object],
) -> None:
    registry = _read(REGISTRY)
    cases = {str(case["id"]): cast(_Object, case) for case in cast(list[Any], registry["cases"])}
    expected_cases: dict[str, tuple[str, str, int, str, str]] = {
        "policy-b-to-c-same-major": (
            "C-same-major-variant",
            "1.0.0",
            3,
            "violation",
            "violation",
        ),
        "policy-b-to-c-cross-major-report": (
            "C-breaking",
            "2.0.0",
            1,
            "no_violation",
            "violation",
        ),
        "policy-b-to-c-cross-major-block": (
            "C-breaking",
            "2.0.0",
            3,
            "violation",
            "violation",
        ),
    }
    for case_id, (after, after_revision, exit_code, status, source) in expected_cases.items():
        case = cases[case_id]
        assert case["tool"] == "policy"
        assert case["beforeBaseline"] == "B-additive"
        assert case["pairAnchor"] == "B-additive"
        assert case["afterBaseline"] == after
        assert case["before"] == "conformance/evolution/fixtures/pinned/b/ir.json"
        assert case["beforeRevision"] == "1.0.0"
        assert case["afterRevision"] == after_revision
        expected = cast(_Object, case["expected"])
        assert expected["exit"] == exit_code
        assert expected["status"] == status
        assert expected["wire"] == "violation"
        assert expected["source"] == source
        diagnostics = " ".join(str(item) for item in cast(list[Any], expected["diagnostics"]))
        assert "fields/target_stock" in diagnostics
        assert "fields/safety_stock" in diagnostics

    exit_code, report = lane_report
    assert exit_code == EXIT_MATCH
    assert report["failures"] == []
    by_id = {str(case["id"]): case for case in cast(list[_Object], report["cases"])}
    assert by_id["policy-b-to-c-same-major"]["verdicts"] == {
        "wire": "violation",
        "source": "violation",
    }
    assert by_id["policy-b-to-c-cross-major-report"]["verdicts"] == {
        "wire": "violation",
        "source": "violation",
    }
    assert by_id["policy-b-to-c-cross-major-block"]["verdicts"] == {
        "wire": "violation",
        "source": "violation",
    }


def test_cross_version_and_cross_representation_pairings_are_refused() -> None:
    registry = _read(REGISTRY)
    cases = {str(case["id"]): cast(_Object, case) for case in cast(list[Any], registry["cases"])}
    for case_id, diagnostic in (
        ("policy-wrong-a-revision", "downgrade"),
        ("policy-cross-representation", "behavior_extension_missing"),
    ):
        case = cases[case_id]
        assert case["negativePairing"] is True
        assert case["expected"]["status"] == "not_evaluated"
        assert case["expected"]["exit"] == EXIT_NOT_EVALUATED
        assert diagnostic in str(case["expected"]["diagnostic"])

    # Independently exercise the CLI on the wrong-A-revision pairing: B at A=2.0.0
    # is a downgrade, never a green pass for the additive variant.
    case = cases["policy-wrong-a-revision"]
    policy_path = ROOT / ".tmp" / "evolution-lane-policy-probe.json"
    policy_path.parent.mkdir(exist_ok=True)
    policy_path.write_text(
        json.dumps(cast(_Object, registry["policyDocuments"])[str(case["policyRef"])]),
        encoding="utf-8",
    )
    command = [
        sys.executable,
        "-m",
        "codology.evolution.cli",
        "policy",
        "--before-ir",
        str(ROOT / str(case["before"])),
        "--after-ir",
        str(ROOT / str(case["after"])),
        "--before-revision",
        str(case["beforeRevision"]),
        "--after-revision",
        str(case["afterRevision"]),
        "--policy",
        str(policy_path),
        "--json",
    ]
    completed = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)
    policy_path.unlink(missing_ok=True)
    payload = cast(_Object, json.loads(completed.stdout))
    assert completed.returncode == EXIT_NOT_EVALUATED
    assert payload["status"] == "not_evaluated"
    assert any("downgrade" in str(item) for item in cast(list[Any], payload["diagnostics"]))


def test_lane_fails_closed_when_an_original_digest_changes(tmp_path: Path) -> None:
    registry = _read(REGISTRY)
    modified = dict(registry)
    modified["integrity"] = {
        "manifests": [
            dict(cast(_Object, entry))
            for entry in cast(list[Any], cast(_Object, registry["integrity"])["manifests"])
        ]
    }
    cast(list[Any], cast(_Object, modified["integrity"])["manifests"])[0]["sha256"] = "0" * 64
    config = tmp_path / "tampered.registry.json"
    config.write_text(json.dumps(modified), encoding="utf-8")
    exit_code, report = run_lane(config)
    assert exit_code == EXIT_NOT_EVALUATED
    assert report["status"] == "not_evaluated"
    assert any("manifest digest changed" in item for item in cast(list[Any], report["failures"]))


def test_early_try_harness_is_retained_without_verdict_authority() -> None:
    registry = _read(REGISTRY)
    authority = cast(_Object, registry["authority"])
    early = cast(_Object, authority["earlyTryHarness"])
    assert early["verdictAuthority"] is False
    assert early["retained"] is True
    assert "evolution" in cast(list[Any], authority["maintainedLanes"])
    assert "evolution-policy" in cast(list[Any], authority["maintainedLanes"])
    integrity = cast(_Object, registry["integrity"])
    manifests = cast(list[Any], integrity["manifests"])
    exclusions = cast(list[Any], integrity["excludedHistoricalPins"])
    assert _sha256(EARLY_MANIFEST) == cast(_Object, manifests[1])["sha256"]
    assert _sha256(PINNED_MANIFEST) == cast(_Object, manifests[2])["sha256"]
    early_manifest = _read(EARLY_MANIFEST)
    generators = cast(list[Any], cast(_Object, early_manifest["tooling"])["consumerBundles"])
    ts_bundle = next(item for item in generators if cast(_Object, item)["language"] == "typescript")
    excluded = cast(_Object, exclusions[0])
    assert cast(_Object, ts_bundle)["generatorSourceSha256"] == excluded["observedSha256"]
    assert (
        _sha256(ROOT / "src" / "codology" / "author" / "ts_domain_gen.py")
        == (excluded["authoritativeSha256"])
    )
