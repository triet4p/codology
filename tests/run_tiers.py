"""Run one versioned test tier from ``tests/test_tiers.json``.

The JSON file is the single source for tier selection: pytest lanes name
their selectors and the exact collected count expected per test class, so
losing (or silently adding) a vector fails the lane instead of reading
green. A required pytest lane also fails on any skip: a skipped or empty
lane is never a pass. Proof lanes are opt-in command/pytest entries that
run only when named explicitly; ``default`` is the CI composite of the
fast, scoped, import-boundary and conformance-subset lanes.

Exit codes: ``0`` pass; ``1`` lane failure (test failure/error, empty
lane, skip in a required lane, or count mismatch); ``2`` config or usage
error. Command (proof script) lanes pass through the child exit code,
whose ``2`` keeps the script's own BLOCKED meaning.

Examples (non-interactive):
    uv run python tests/run_tiers.py --lane fast
    uv run python tests/run_tiers.py --lane default
    uv run python tests/run_tiers.py --check
    uv run python tests/run_tiers.py --lane proof-queue-read-matrix
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

_REPO = Path(__file__).resolve().parent.parent
_DEFAULT_CONFIG = _REPO / "tests" / "test_tiers.json"
_SCHEMA = "codology.test-tiers/v1"
_COLLECTED_RE = re.compile(r"(\d+) tests? collected")


@dataclass(frozen=True)
class PytestLane:
    selectors: tuple[str, ...]
    expected: int
    by_class: tuple[tuple[str, int], ...]


@dataclass(frozen=True)
class CommandLane:
    argv: tuple[str, ...]


@dataclass(frozen=True)
class CompositeLane:
    includes: tuple[str, ...]


Lane = PytestLane | CommandLane | CompositeLane


class TierConfigError(Exception):
    """Raised when the tier config cannot be read or is structurally invalid."""


def _as_object(value: Any) -> dict[str, Any] | None:
    # Config is untrusted JSON; callers validate every field before use.
    if isinstance(value, dict):
        return cast("dict[str, Any]", value)
    return None


def _as_count(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 1:
        return value
    return None


def _as_str_list(value: Any) -> tuple[str, ...] | None:
    if not isinstance(value, list):
        return None
    items: list[Any] = cast("list[Any]", value)
    if not items or not all(isinstance(item, str) and item for item in items):
        return None
    return tuple(cast("list[str]", items))


def _selector_file(selector: str) -> Path:
    return _REPO / selector.split("::", 1)[0]


def _parse_lane(name: str, raw: Any, errors: list[str]) -> Lane | None:
    lane = _as_object(raw)
    if lane is None:
        errors.append(f"lane {name!r} must be an object")
        return None
    kind = lane.get("kind")
    if kind == "pytest":
        selectors = _as_str_list(lane.get("selectors"))
        if selectors is None:
            errors.append(f"lane {name!r} selectors must be a non-empty list of strings")
            return None
        for selector in selectors:
            if not _selector_file(selector).is_file():
                errors.append(f"lane {name!r} selector file missing: {selector!r}")
        expected = _as_count(lane.get("expected_collected"))
        by_class_raw = _as_object(lane.get("expected_by_class"))
        by_class: tuple[tuple[str, int], ...] = ()
        if by_class_raw is not None and expected is not None:
            parsed: list[tuple[str, int]] = []
            valid = True
            for classname, count_raw in sorted(by_class_raw.items()):
                count = _as_count(count_raw)
                if count is None:
                    valid = False
                    break
                parsed.append((classname, count))
            if valid and sum(count for _, count in parsed) == expected:
                by_class = tuple(parsed)
                parsed.sort()
        if expected is None or not by_class:
            errors.append(f"lane {name!r} expected_by_class counts must sum to expected_collected")
            return None
        return PytestLane(selectors=selectors, expected=expected, by_class=by_class)
    if kind == "command":
        argv = _as_str_list(lane.get("argv"))
        if argv is None:
            errors.append(f"lane {name!r} argv must be a non-empty list of strings")
            return None
        return CommandLane(argv=argv)
    if kind == "composite":
        includes = _as_str_list(lane.get("includes"))
        if includes is None:
            errors.append(f"lane {name!r} includes must be a non-empty list of strings")
            return None
        return CompositeLane(includes=includes)
    errors.append(f"lane {name!r} kind must be pytest, command or composite")
    return None


def _load_lanes(path: Path) -> dict[str, Lane]:
    try:
        raw: Any = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise TierConfigError(f"cannot read tier config {path}: {exc}") from exc
    root = _as_object(raw)
    if root is None:
        raise TierConfigError("tier config root must be a JSON object")
    if root.get("schema") != _SCHEMA:
        raise TierConfigError(f"tier config schema must be {_SCHEMA!r}")
    if _as_count(root.get("version")) is None:
        raise TierConfigError("tier config version must be a positive integer")
    lanes_raw = _as_object(root.get("lanes"))
    if not lanes_raw:
        raise TierConfigError("tier config lanes must be a non-empty object")
    errors: list[str] = []
    lanes: dict[str, Lane] = {}
    for name, lane_raw in sorted(lanes_raw.items()):
        parsed = _parse_lane(name, lane_raw, errors)
        if parsed is not None:
            lanes[name] = parsed
    for name, lane in lanes.items():
        if isinstance(lane, CompositeLane):
            for included in lane.includes:
                if not isinstance(lanes.get(included), PytestLane):
                    errors.append(
                        f"lane {name!r} includes only existing pytest lanes; bad entry {included!r}"
                    )
    if errors:
        raise TierConfigError("\n".join(errors))
    return lanes


def _collect_count(selectors: tuple[str, ...]) -> tuple[int | None, str]:
    cmd = [sys.executable, "-m", "pytest", "--collect-only", "-q", *selectors]
    done = subprocess.run(cmd, cwd=_REPO, capture_output=True, text=True, check=False)
    match = _COLLECTED_RE.search(done.stdout)
    if done.returncode != 0 or match is None:
        tail = "\n".join((done.stdout + done.stderr).splitlines()[-5:])
        return None, tail
    return int(match.group(1)), ""


def _check_lanes(lanes: dict[str, Lane]) -> int:
    failures = 0
    for name, lane in sorted(lanes.items()):
        if not isinstance(lane, PytestLane):
            continue
        collected, tail = _collect_count(lane.selectors)
        if collected is None:
            failures += 1
            print(f"TIER FAIL lane={name} collect failed:\n{tail}", file=sys.stderr)
        elif collected != lane.expected:
            failures += 1
            print(
                f"TIER FAIL lane={name} collected={collected} expected={lane.expected} "
                "(vector added or lost; update tests/test_tiers.json in the same change)",
                file=sys.stderr,
            )
        else:
            print(
                f"tier check lane={name} collected={collected} expected={lane.expected} status=pass"
            )
    return 1 if failures else 0


def _run_pytest_lane(name: str, lane: PytestLane) -> int:
    run_dir = _REPO / ".tmp" / "tier-runs"
    run_dir.mkdir(parents=True, exist_ok=True)
    junit = run_dir / f"{name}-{os.getpid()}.xml"
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "-p",
        "no:cacheprovider",
        f"--junitxml={junit}",
        *lane.selectors,
    ]
    print(f"+ {' '.join(cmd)}", flush=True)
    completed = subprocess.run(cmd, cwd=_REPO, check=False)
    reasons: list[str] = []
    tests = failures = errors = skipped = 0
    classes: Counter[str] = Counter()
    try:
        root = ET.parse(junit).getroot()
        for suite in root.iter("testsuite"):
            tests += int(suite.get("tests", "0"))
            failures += int(suite.get("failures", "0"))
            errors += int(suite.get("errors", "0"))
            skipped += int(suite.get("skipped", "0"))
        for case in root.iter("testcase"):
            classes[case.get("classname", "")] += 1
    except (OSError, ET.ParseError) as exc:
        reasons.append(f"junit report unreadable: {exc}")
    finally:
        junit.unlink(missing_ok=True)
    if completed.returncode != 0:
        reasons.append(f"pytest exit {completed.returncode}")
    if tests == 0:
        reasons.append("lane collected 0 tests (empty lane is not a pass)")
    if skipped:
        reasons.append(f"{skipped} skipped in a required lane (skip/BLOCKED is not a pass)")
    if failures:
        reasons.append(f"{failures} failures")
    if errors:
        reasons.append(f"{errors} errors")
    if tests != lane.expected:
        reasons.append(f"collected {tests} != expected {lane.expected} (vector lost or added)")
    for classname, want in lane.by_class:
        got = classes.get(classname, 0)
        if got != want:
            reasons.append(f"class {classname} collected {got} != expected {want}")
    expected_classes = {classname for classname, _ in lane.by_class}
    for classname in sorted(classes):
        if classname not in expected_classes:
            reasons.append(f"unregistered class {classname} collected {classes[classname]}")
    passed = tests - failures - errors - skipped
    status = "fail" if reasons else "pass"
    print(
        f"tier lane={name} collected={tests} passed={passed} failures={failures} "
        f"errors={errors} skipped={skipped} status={status}"
    )
    for reason in reasons:
        print(f"TIER FAIL lane={name}: {reason}", file=sys.stderr)
    return 1 if reasons else 0


def _run_command_lane(name: str, lane: CommandLane) -> int:
    cmd = [sys.executable if token == "python" else token for token in lane.argv]
    print(f"+ {' '.join(cmd)}", flush=True)
    completed = subprocess.run(cmd, cwd=_REPO, check=False)
    outcome = "pass" if completed.returncode == 0 else "fail"
    print(f"tier lane={name} command exit={completed.returncode} status={outcome}")
    return completed.returncode


def _run_lane(name: str, lanes: dict[str, Lane]) -> int:
    lane = lanes[name]
    if isinstance(lane, PytestLane):
        return _run_pytest_lane(name, lane)
    if isinstance(lane, CommandLane):
        return _run_command_lane(name, lane)
    status = 0
    for included in lane.includes:
        if _run_lane(included, lanes) != 0:
            status = 1
    print(f"tier lane={name} composite status={'pass' if status == 0 else 'fail'}")
    return status


def _list_lanes(lanes: dict[str, Lane]) -> None:
    for name, lane in sorted(lanes.items()):
        if isinstance(lane, PytestLane):
            detail = f"expected={lane.expected} selectors={len(lane.selectors)}"
            print(f"{name} (pytest): {detail}")
        elif isinstance(lane, CompositeLane):
            print(f"{name} (composite): includes={','.join(lane.includes)}")
        else:
            print(f"{name} (command opt-in): argv={' '.join(lane.argv)}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run one versioned test tier.")
    parser.add_argument("--lane", default="default", help="tier lane name (default: default)")
    parser.add_argument("--config", default=str(_DEFAULT_CONFIG), help="tier config JSON path")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--check", action="store_true", help="validate config and collect counts")
    action.add_argument("--list", action="store_true", help="list lanes without running")
    args = parser.parse_args(argv)

    config_path = Path(args.config)
    if not config_path.is_absolute() and not config_path.exists():
        config_path = _REPO / config_path
    try:
        lanes = _load_lanes(config_path)
    except TierConfigError as exc:
        for line in str(exc).splitlines():
            print(f"TIER CONFIG FAIL: {line}", file=sys.stderr)
        return 2
    if args.list:
        _list_lanes(lanes)
        return 0
    if args.check:
        return _check_lanes(lanes)
    if args.lane not in lanes:
        known = ", ".join(sorted(lanes))
        print(f"TIER FAIL lane={args.lane!r} unknown; known: {known}", file=sys.stderr)
        return 2
    return _run_lane(args.lane, lanes)


if __name__ == "__main__":
    raise SystemExit(main())
