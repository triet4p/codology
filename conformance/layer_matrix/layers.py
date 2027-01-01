"""Layer probes: each surface executes independently and reports honest outcomes."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, cast

import jsonschema

from codology import check_portable_payload, generate_package
from codology.money import MinorMoney
from conformance.fixtures import EXPECTED, build_database
from conformance.layer_matrix.model import (
    DEFAULT_BINARY,
    CellStatus,
    HostCase,
    Layer,
    MatrixConfig,
    Vector,
)
from conformance.topology import target_topologies
from examples.atomic_approval import consumer as approval_consumer
from examples.atomic_approval.wiring import (
    alice,
    bob,
    bound_approval,
    grants_for,
    linked_graph,
)


@dataclass(frozen=True, slots=True)
class Observation:
    """One vector's observed outcome on one validation layer."""

    status: CellStatus
    result: str
    detail: str
    verdict: Literal["pass", "fail"] | None = None
    payload_digest: str | None = None
    payload_identity: str | None = None


@dataclass(frozen=True, slots=True)
class ExpectedCheck:
    """Comparison of an observed layer result with the contract expectation."""

    ok: bool
    detail: str


def _missing_input(vector: Vector, config: MatrixConfig, *keys: str) -> str | None:
    for key in keys:
        if not vector.path(config.root, key).is_file():
            return f"missing {key}"
    return None


def _not_evaluated(reason: str) -> Observation:
    return Observation(CellStatus.NOT_EVALUATED, "not_evaluated", reason, None)


def _check_expected(expected: str | dict[str, Any], observed: dict[str, Any]) -> ExpectedCheck:
    if isinstance(expected, str):
        ok = observed.get("status") == expected or observed.get("decision") == expected
        return ExpectedCheck(ok, f"expected {expected}, observed {observed.get('status')}")
    mismatches: list[str] = []
    for key in ("status", "decision", "exit_class", "code", "path"):
        if key in expected and observed.get(key) != expected[key]:
            mismatches.append(f"{key} {observed.get(key)!r} != {expected[key]!r}")
    if "expected" in expected:
        actual = str(observed.get("expected") or "")
        if str(expected["expected"]) not in actual:
            mismatches.append("expected domain differs")
    if mismatches:
        return ExpectedCheck(False, "; ".join(mismatches))
    return ExpectedCheck(True, "matched contract expectation")


def _schema_validator(
    config: MatrixConfig, vector: Vector, cache: dict[tuple[str, str], Any]
) -> Any | None:
    key = (vector.ir, vector.definition)
    if key in cache:
        return cache[key]
    ir_bytes = vector.path(config.root, "ir").read_bytes()
    try:
        package = generate_package(
            ir_bytes, target="json-schema", options={"definition": vector.definition}
        )
    except Exception:
        return None
    schema = cast(dict[str, Any], json.loads(package.files["schema.json"]))
    validator = jsonschema.Draft202012Validator(schema)
    cache[key] = validator
    return validator


def probe_schema(
    config: MatrixConfig,
    vector: Vector,
    cache: dict[tuple[str, str], Any],
) -> Observation:
    """Judge the payload with an independent Draft 2020-12 processor."""
    missing = _missing_input(vector, config, "ir", "payload")
    if missing is not None:
        return _not_evaluated(missing)
    validator = _schema_validator(config, vector, cache)
    if validator is None:
        return _not_evaluated("schema not generated for this IR/definition")
    try:
        instance = json.loads(vector.path(config.root, "payload").read_text("utf8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        observed = {"status": "fail"}
    else:
        is_valid = cast(Callable[[object], bool], getattr(validator, "is_valid"))(instance)  # noqa: B009
        observed = {"status": "pass" if is_valid else "fail"}
    expected = vector.expect[Layer.SCHEMA]
    check = _check_expected(expected, observed)
    status = CellStatus.PASS if check.ok else CellStatus.FAIL
    return Observation(status, observed["status"], check.detail, "pass" if check.ok else "fail")


def _run_json_subprocess(
    command: list[str], root: Path, *, timeout: int = 120
) -> dict[str, Any] | None:
    try:
        completed = subprocess.run(
            command,
            cwd=root,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    try:
        return cast(dict[str, Any], json.loads(completed.stdout))
    except json.JSONDecodeError:
        return None


def _probe_checker_surface(
    config: MatrixConfig, vector: Vector, layer: Layer, command: list[str]
) -> Observation:
    missing = _missing_input(vector, config, "ir", "payload")
    if missing is not None:
        return _not_evaluated(missing)
    if layer is Layer.BINARY and not config.binary_available:
        return _not_evaluated(f"binary absent ({config.binary_env} or {DEFAULT_BINARY})")
    result = _run_json_subprocess(command, config.root)
    if result is None:
        return _not_evaluated("checker could not produce a machine-readable result")
    diagnostic = cast(dict[str, Any], result.get("diagnostic") or {})
    observed = {
        "status": result.get("status"),
        "exit_class": result.get("exit_code"),
        "code": diagnostic.get("code"),
        "path": diagnostic.get("path"),
        "expected": diagnostic.get("expected"),
    }
    expected = vector.expect[layer]
    check = _check_expected(expected, observed)
    status = CellStatus.PASS if check.ok else CellStatus.FAIL
    detail = check.detail
    if observed["code"] is not None:
        detail = f"{observed['code']}@{observed['path'] or ''} — {detail}"
    return Observation(
        status,
        cast(str, observed["status"]),
        detail,
        "pass" if check.ok else "fail",
    )


def probe_cli(config: MatrixConfig, vector: Vector) -> Observation:
    """Run the author CLI payload checker over the shared vector."""
    command = [
        sys.executable,
        "-m",
        "codology.author.cli",
        "check-payload",
        "--ir",
        str(vector.path(config.root, "ir")),
        "--payload",
        str(vector.path(config.root, "payload")),
        "--definition",
        vector.definition,
        "--json",
    ]
    return _probe_checker_surface(config, vector, Layer.CLI, command)


def probe_binary(config: MatrixConfig, vector: Vector) -> Observation:
    """Run the standalone native checker binary when it is available."""
    command = [
        str(config.binary),
        "--ir",
        str(vector.path(config.root, "ir")),
        "--definition",
        vector.definition,
        "--payload",
        str(vector.path(config.root, "payload")),
    ]
    return _probe_checker_surface(config, vector, Layer.BINARY, command)


def probe_sdk(config: MatrixConfig, vector: Vector) -> Observation:
    """Run the independent TypeScript SDK codec probe over the shared vector."""
    missing = _missing_input(vector, config, "ir", "payload")
    if missing is not None:
        return _not_evaluated(missing)
    if not config.sdk_available:
        return _not_evaluated("SDK dist or node runtime absent")
    command = [
        "node",
        str(config.sdk_probe),
        "--ir",
        str(vector.path(config.root, "ir")),
        "--definition",
        vector.definition,
        "--payload",
        str(vector.path(config.root, "payload")),
        "--module",
        str(config.sdk_module),
    ]
    result = _run_json_subprocess(command, config.root, timeout=60)
    if result is None:
        return _not_evaluated("SDK probe could not produce a machine-readable result")
    observed = {
        "status": result.get("status"),
        "decision": result.get("status"),
        "code": result.get("code"),
        "path": result.get("path"),
    }
    expected = vector.expect[Layer.SDK]
    check = _check_expected(expected, observed)
    status = CellStatus.PASS if check.ok else CellStatus.FAIL
    detail = check.detail
    if observed["code"] is not None:
        detail = f"{observed['code']}@{observed['path'] or ''} — {detail}"
    return Observation(
        status,
        cast(str, observed["status"]),
        detail,
        "pass" if check.ok else "fail",
    )


def probe_host(
    config: MatrixConfig,
    host_case: HostCase,
    workspace: Path,
    wire_vector: Vector,
) -> Observation:
    """Validate the shared wire payload, derive host inputs from it, then deny authority.

    The host case consumes the exact raw bytes of its associated wire vector,
    decodes them through the portable checker, and builds the grantless host
    action from decoded fields. A wire-invalid payload stops here as
    ``not_evaluated`` and never claims a host denial on valid wire.
    """
    missing = _missing_input(wire_vector, config, "ir", "payload")
    if missing is not None:
        return _not_evaluated(missing)
    raw = wire_vector.path(config.root, "payload").read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    checked = check_portable_payload(
        wire_vector.path(config.root, "ir").read_bytes(),
        raw,
        definition=wire_vector.definition,
    )
    if not checked.ok or checked.diagnostic is not None:
        diagnostic = checked.diagnostic
        reason = (
            f"{diagnostic.code}@{diagnostic.path or ''}"
            if diagnostic is not None
            else "portable rejection"
        )
        return Observation(
            CellStatus.NOT_EVALUATED,
            "not_evaluated",
            f"host wire input rejected at portable stage: {reason} "
            f"payload_sha256={digest} identity={wire_vector.definition}",
            None,
            digest,
            wire_vector.definition,
        )
    canonical = cast(dict[str, Any], json.loads(cast(str, checked.canonical)))
    fields = cast(dict[str, Any], canonical["fields"])
    identity = f"{canonical['identity']}@{canonical['version']}"
    order_key = str(fields["order-id"])
    budget_key = str(cast(dict[str, Any], fields["warehouse"])["key"])
    price = cast(dict[str, Any], fields["unit_price"])
    amount = MinorMoney(currency=str(price["currency"]), minor=int(price["minor_units"]))

    database = build_database(workspace / "host-authority.sqlite3")
    expected_main = EXPECTED.main
    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE purchase_orders SET id = ? WHERE tenant = ? AND id = ?",
            (order_key, "tenant-a", expected_main.pending_keys[0]),
        )
        connection.execute(
            "UPDATE budgets SET id = ? WHERE tenant = ? AND id = ?",
            (budget_key, "tenant-a", expected_main.budget_key),
        )
        connection.execute(
            "UPDATE budget_limits SET budget_key = ? WHERE budget_key = ?",
            (budget_key, expected_main.budget_key),
        )
    sqlite, _ = target_topologies()
    host_provider = sqlite.new_provider(database)
    principal = alice()
    grants = grants_for(principal)
    pending = approval_consumer.find_orders(host_provider, principal, grants)
    order_row = next((row for row in pending.rows if row.key == order_key), None)
    if order_row is None:
        return Observation(
            CellStatus.NOT_EVALUATED,
            "not_evaluated",
            f"host fixture has no derived order payload_sha256={digest} identity={identity}",
            None,
            digest,
            identity,
        )
    budget_row = approval_consumer.find_budget(host_provider, principal, grants, budget_key)
    limit_ref = approval_consumer.find_budget_limit(
        host_provider, principal, grants, budget_key
    ).as_ref()
    denied = approval_consumer.approve(
        provider=host_provider,
        linked=linked_graph(),
        bound=bound_approval(),
        principal=bob(),
        grants=grants_for(bob()),
        order=order_row.as_ref(),
        budget=budget_row.as_ref(),
        limit=limit_ref,
        reason=f"approved after budget check for {identity}",
        amount=amount,
        request_key=f"tenant-a:bob:approve:{order_key}:001",
    )
    observed = {
        "layer": Layer.HOST.value,
        "code": denied.attempt.code,
        "execution": denied.execution is not None,
        "wire_error": False,
        "payload_sha256": digest,
        "identity": identity,
    }
    mismatches = [
        f"{key} {observed.get(key)!r} != {value!r}"
        for key, value in host_case.expect.items()
        if key != "layer" and observed.get(key) != value
    ]
    detail = (
        f"code={observed['code']} layer=host wire_error=false "
        f"payload_sha256={digest} identity={identity}"
    )
    if mismatches:
        return Observation(
            CellStatus.FAIL,
            "denied" if observed["code"] == "DENIED" else str(observed["code"]),
            f"{'; '.join(mismatches)} — {detail}",
            "fail",
            digest,
            identity,
        )
    return Observation(CellStatus.PASS, "denied", detail, "pass", digest, identity)


__all__ = [
    "ExpectedCheck",
    "Observation",
    "probe_binary",
    "probe_cli",
    "probe_host",
    "probe_schema",
    "probe_sdk",
]
