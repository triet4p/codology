"""Independent oracle, observer and lab identities for governed queue reads.

The oracle parses the checked-in fixture data directly; it never asks the
consumer, the host wiring or the fixture builder what the answer should be.
State snapshots use fresh read-only SQLite connections owned by the runner.
Lab roles are short-lived accounts in the fixture's real host authority store.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import cast

from codology.errors import CodologyError, ErrorCode, ErrorPhase
from codology.host.authority.login import HostLogin, ThrottleProfile, hash_credential
from codology.host.authority.store import AuthorityStore
from codology.host.read.function_call import FunctionCallDenied

DOMAINS: tuple[str, ...] = ("procurement_finance", "library")
LAYOUTS: tuple[str, ...] = ("standard", "field_remap")
MANIFEST_PATH = Path("examples/domain_read/manifest.json")
SCRATCH_ROOT = Path(".tmp/queue-read-matrix")
REPORT_ROOT = Path("artifacts/queue-read-matrix")
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_COARSE_CODES = frozenset(item.value for item in ErrorCode)
_COARSE_PHASES = frozenset(item.value for item in ErrorPhase)


class CaseStatus(StrEnum):
    """A case is either evaluated or explicitly not evaluated."""

    PASS = "PASS"
    FAIL = "FAIL"
    BLOCKED = "BLOCKED"


@dataclass(frozen=True, slots=True)
class CaseResult:
    """One evaluated or blocked observation."""

    domain: str
    layout: str
    case: str
    status: CaseStatus
    expected: object
    observed: object
    detail: str

    def to_dict(self) -> dict[str, object]:
        return {
            "domain": self.domain,
            "layout": self.layout,
            "case": self.case,
            "status": self.status.value,
            "expected": self.expected,
            "observed": self.observed,
            "detail": self.detail,
        }


@dataclass(slots=True)
class RunReport:
    """Every named case, its context and explicit teardown outcome."""

    run_id: str
    context: dict[str, object]
    results: list[CaseResult] = field(default_factory=list[CaseResult])
    teardown: dict[str, object] = field(default_factory=dict[str, object])

    @property
    def failed(self) -> tuple[CaseResult, ...]:
        return tuple(item for item in self.results if item.status is CaseStatus.FAIL)

    @property
    def blocked(self) -> tuple[CaseResult, ...]:
        return tuple(item for item in self.results if item.status is CaseStatus.BLOCKED)

    @property
    def passed(self) -> tuple[CaseResult, ...]:
        return tuple(item for item in self.results if item.status is CaseStatus.PASS)

    @property
    def exit_code(self) -> int:
        """Zero only when every named case was executed and passed."""
        if self.failed:
            return 1
        if self.blocked:
            return 2
        return 0

    @property
    def verdict(self) -> str:
        if self.failed:
            return "FAIL — at least one executed case did not meet its expected outcome."
        if self.blocked:
            return "BLOCKED — cases marked blocked were not evaluated; no substitute ran."
        return "PASS — every named case was evaluated and met its expected outcome."

    def add(
        self,
        domain: str,
        layout: str,
        case: str,
        status: CaseStatus,
        expected: object,
        observed: object,
        detail: str,
    ) -> None:
        self.results.append(CaseResult(domain, layout, case, status, expected, observed, detail))

    def summary(self) -> str:
        lines = [
            f"{item.domain}/{item.layout}/{item.case}: {item.status.value} — {item.detail}"
            for item in self.results
        ]
        lines.append(f"Outcome: {self.verdict}")
        lines.append(f"Report: {self.context.get('report_path', 'not written')}")
        return "\n".join(lines)

    def to_dict(self) -> dict[str, object]:
        return {
            "run_id": self.run_id,
            "verdict": self.verdict,
            "exit_code": self.exit_code,
            "context": self.context,
            "cases": [item.to_dict() for item in self.results],
            "teardown": self.teardown,
        }


def load_oracle() -> Mapping[str, object]:
    """Read the fixture data without using the fixture's typed parser."""
    raw: object = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("the fixture manifest must be a JSON object.")
    document = cast(dict[str, object], raw)
    if document.get("schema") != "domain-read-fixture/1":
        raise ValueError("the fixture manifest has an unknown schema.")
    domains = document.get("domains")
    layouts = document.get("layouts")
    if not isinstance(domains, dict) or layouts != list(LAYOUTS):
        raise ValueError("the fixture manifest does not declare both target layouts.")
    for domain in DOMAINS:
        if domain not in domains:
            raise ValueError(f"the fixture manifest is missing {domain}.")
    return document


def oracle_spec(document: Mapping[str, object], domain: str) -> Mapping[str, object]:
    domains = cast(Mapping[str, object], document["domains"])
    spec = domains[domain]
    if not isinstance(spec, dict):
        raise ValueError(f"the fixture domain {domain} is not an object.")
    return cast(Mapping[str, object], spec)


def oracle_page(spec: Mapping[str, object], status: str, limit: int) -> dict[str, object]:
    """Compute one global page and filtered count from the raw seed rows."""
    members = cast(list[Mapping[str, object]], spec["members"])
    by_member = {item["identity"]: item for item in members}
    tenant = spec["tenant"]
    scope = spec["scope"]
    ordered: list[tuple[str, str, str, str]] = []
    for row in cast(list[Mapping[str, object]], spec["rows"]):
        row_tenant = row.get("tenant") or tenant
        row_scope = row.get("scope") or scope
        if row_tenant != tenant or row_scope != scope or row["status"] != status:
            continue
        member = by_member[row["member"]]
        ordered.append(
            (
                cast(str, row["submitted_at"]),
                cast(str, member["identity"]),
                cast(str, member["version"]),
                cast(str, row["key"]),
            )
        )
    ordered.sort()
    keys = tuple(item[3] for item in ordered)
    definitions = tuple((item[1], item[2]) for item in ordered)
    return {
        "keys": keys[:limit],
        "all_keys": keys,
        "definitions": definitions[:limit],
        "all_definitions": definitions,
        "count": len(keys),
        "instants": tuple(item[0] for item in ordered),
    }


def oracle_seed(spec: Mapping[str, object]) -> dict[str, object]:
    """Describe the fixture's named positive and canary vectors from raw data."""
    pending = oracle_page(spec, "PENDING_REVIEW", 20)
    approved = oracle_page(spec, "APPROVED", 20)
    return {
        "pending_keys": pending["all_keys"],
        "pending_count": pending["count"],
        "approved_keys": approved["all_keys"],
        "cross_type_canaries": tuple(
            (row["key"], row["member"])
            for row in cast(list[Mapping[str, object]], spec["rows"])
            if row["status"] == "CROSS_TYPE_CANARY"
        ),
        "shape_rows": tuple(
            row["key"] for row in cast(list[Mapping[str, object]], spec["shape_rows"])
        ),
    }


@dataclass(frozen=True, slots=True)
class StateSnapshot:
    """Committed durable state read through a connection the engine never sees."""

    tables: Mapping[str, tuple[Mapping[str, object], ...]]
    ledger: tuple[Mapping[str, object], ...]
    outbox: tuple[Mapping[str, object], ...]

    @property
    def signature(self) -> str:
        payload = {
            "tables": {name: list(rows) for name, rows in sorted(self.tables.items())},
            "ledger": list(self.ledger),
            "outbox": list(self.outbox),
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _checked_name(value: object) -> str:
    name = cast(str, value)
    if not _IDENTIFIER.fullmatch(name):
        raise ValueError(f"a fixture identifier is unsafe: {name!r}")
    return name


def snapshot_state(
    database: Path, document: Mapping[str, object], domain: str, layout: str
) -> StateSnapshot:
    """Open a private read-only connection and capture every durable table."""
    spec = oracle_spec(document, domain)
    layout_spec = cast(Mapping[str, object], cast(Mapping[str, object], spec["layouts"])[layout])
    tables = cast(Mapping[str, object], layout_spec["tables"])
    names = [cast(Mapping[str, object], item)["table"] for item in tables.values()]
    names.append(layout_spec["shape_twin"])
    captured: dict[str, tuple[Mapping[str, object], ...]] = {}
    uri = database.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=5)) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only = ON")
        for raw in names:
            name = _checked_name(raw)
            rows = connection.execute(f"SELECT * FROM {name} ORDER BY 1, 2").fetchall()
            captured[name] = tuple(dict(zip(row.keys(), row, strict=True)) for row in rows)
        ledger = tuple(
            dict(zip(row.keys(), row, strict=True))
            for row in connection.execute("SELECT * FROM ledger ORDER BY id").fetchall()
        )
        outbox = tuple(
            dict(zip(row.keys(), row, strict=True))
            for row in connection.execute("SELECT * FROM outbox ORDER BY id").fetchall()
        )
    return StateSnapshot(captured, ledger, outbox)


def oracle_from_state(
    state: StateSnapshot,
    document: Mapping[str, object],
    domain: str,
    layout: str,
    status: str,
    limit: int,
    after: tuple[str, str, str, str] | None = None,
) -> dict[str, object]:
    """Recompute a page and filtered count from the observer's DB snapshot."""
    spec = oracle_spec(document, domain)
    layout_spec = cast(Mapping[str, object], cast(Mapping[str, object], spec["layouts"])[layout])
    tables = cast(Mapping[str, object], layout_spec["tables"])
    ordered: list[tuple[str, str, str, str]] = []
    for member in cast(list[Mapping[str, object]], spec["members"]):
        identity = cast(str, member["identity"])
        version = cast(str, member["version"])
        table = cast(Mapping[str, object], tables[identity])
        table_name = cast(str, table["table"])
        tenant_column = cast(str, table["tenant"])
        scope_column = cast(str, table["scope"])
        status_column = cast(str, table["status"])
        instant_column = cast(str, table["submitted_at"])
        key_column = cast(str, table["key"])
        for row in state.tables[table_name]:
            if row[tenant_column] != spec["tenant"] or row[scope_column] != spec["scope"]:
                continue
            if row[status_column] != status:
                continue
            ordered.append(
                (
                    cast(str, row[instant_column]),
                    identity,
                    version,
                    cast(str, row[key_column]),
                )
            )
    ordered.sort()
    page = [item for item in ordered if after is None or item > after]
    return {
        "keys": tuple(item[3] for item in page)[:limit],
        "count": len(ordered),
        "definitions": tuple((item[1], item[2]) for item in page)[:limit],
    }


@dataclass(frozen=True, slots=True)
class LabRoles:
    """Generated, run-owned identities in the live authority store."""

    app: str
    provisioner: str
    observer: str
    app_login: str
    logins: Mapping[str, str]

    def retire_order(self) -> tuple[str, ...]:
        return (self.observer, self.app, self.provisioner)


def provision_lab_roles(
    authority: AuthorityStore,
    spec: Mapping[str, object],
    root: Path,
    run_id: str,
) -> LabRoles:
    """Create and verify distinct short-lived app, provisioner and observer roles."""
    tenant = cast(str, spec["tenant"])
    scope = cast(str, spec["scope"])
    app = cast(str, spec["subject"])
    provisioner = f"lab-provisioner-{run_id}"
    observer = f"lab-observer-{run_id}"
    passwords = {
        "provisioner": secrets.token_urlsafe(32),
        "observer": secrets.token_urlsafe(32),
        "app": secrets.token_urlsafe(32),
    }
    logins = {
        "provisioner": f"{provisioner}@example.test",
        "observer": f"{observer}@example.test",
        "app": f"{app}@example.test",
    }
    authority.create_account(
        provisioner,
        logins["provisioner"],
        actor="lab-bootstrap",
        credential_hash=hash_credential(passwords["provisioner"]),
    )
    authority.create_account(
        observer,
        logins["observer"],
        actor=provisioner,
        credential_hash=hash_credential(passwords["observer"]),
    )
    authority.add_membership(provisioner, tenant, actor=provisioner)
    authority.add_membership(observer, tenant, actor=provisioner)
    authority.grant_role(provisioner, tenant, "lab-provisioner", scope, actor=provisioner)
    authority.grant_role(observer, tenant, "lab-observer", scope, actor=provisioner)
    authority.grant_role(app, tenant, "lab-app", scope, actor=provisioner)
    authority.rehash_credential(
        app, hash_credential(passwords["app"]), expected_epoch=1, actor=provisioner
    )
    login = HostLogin(authority, root / "login-guard.sqlite3", throttle=ThrottleProfile())
    verified: dict[str, str] = {}
    for role in ("provisioner", "observer", "app"):
        identity = login.login(logins[role], passwords[role])
        verified[role] = identity.account_id
    expected = {"provisioner": provisioner, "observer": observer, "app": app}
    if verified != expected:
        raise AssertionError("a generated lab credential did not map to its own role")
    return LabRoles(app, provisioner, observer, logins["app"], logins)


def revoke_lab_roles(
    authority: AuthorityStore, roles: LabRoles, spec: Mapping[str, object]
) -> list[str]:
    """Retire this run's credentials; return teardown problems without hiding them."""
    problems: list[str] = []
    tenant = cast(str, spec["tenant"])
    scope = cast(str, spec["scope"])
    role_codes = {"app": "lab-app", "observer": "lab-observer", "provisioner": "lab-provisioner"}
    for name, account in (
        ("observer", roles.observer),
        ("app", roles.app),
        ("provisioner", roles.provisioner),
    ):
        try:
            authority.revoke_role(account, tenant, role_codes[name], scope, actor=roles.provisioner)
        except Exception as exc:
            problems.append(f"{name} role: {type(exc).__name__}")
    for account in roles.retire_order():
        try:
            authority.retire_credential(account, actor=roles.provisioner, reason="scratch-teardown")
        except Exception as exc:
            problems.append(f"{account} credential: {type(exc).__name__}")
    return problems


@dataclass(frozen=True, slots=True)
class Refusal:
    """The coarse public presentation of one refused call."""

    kind: str
    code: str
    phase: str
    presentation: str

    def to_dict(self) -> dict[str, str]:
        return {
            "kind": self.kind,
            "code": self.code,
            "phase": self.phase,
            "presentation": self.presentation,
        }


def capture_refusal(call: Callable[[], object], forbidden: Sequence[str] = ()) -> Refusal:
    """Require a refusal and check that it discloses no protected token."""
    try:
        call()
    except AssertionError:
        raise
    except CodologyError as exc:
        refusal = Refusal("CodologyError", exc.code.value, exc.phase.value, str(exc))
    except FunctionCallDenied as exc:
        refusal = Refusal("FunctionCallDenied", "-", "-", str(exc))
    except Exception as exc:
        refusal = Refusal(type(exc).__name__, "-", "-", "refused")
    else:
        raise AssertionError("the call was expected to refuse")
    if refusal.code != "-" and refusal.code not in _COARSE_CODES:
        raise AssertionError("a refusal exposed a non-coarse code")
    if refusal.phase != "-" and refusal.phase not in _COARSE_PHASES:
        raise AssertionError("a refusal exposed a non-coarse phase")
    for token in forbidden:
        if token and token in refusal.presentation:
            raise AssertionError("a refusal disclosed a protected token")
    return refusal


def source_digests(paths: Sequence[Path]) -> dict[str, str]:
    """Identify the exact source and fixture bytes used in this run."""
    return {
        path.as_posix(): "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest() for path in paths
    }


__all__ = [
    "CaseResult",
    "CaseStatus",
    "DOMAINS",
    "LAYOUTS",
    "LabRoles",
    "MANIFEST_PATH",
    "REPORT_ROOT",
    "Refusal",
    "SCRATCH_ROOT",
    "RunReport",
    "StateSnapshot",
    "capture_refusal",
    "load_oracle",
    "oracle_from_state",
    "oracle_page",
    "oracle_seed",
    "oracle_spec",
    "provision_lab_roles",
    "revoke_lab_roles",
    "snapshot_state",
    "source_digests",
]
