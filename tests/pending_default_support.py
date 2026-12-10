"""Two retained candidates and a mutable default for pending-execution checks.

The host seals new waiting work against the candidate the current default
names, while the pending-closure store selects the installed candidate by
the revision retained in the ledger payload. Flipping the default therefore
changes only what new work seals against; a waiting execution keeps the
revision, wheel and ontology digests it was sealed with. The observer below
reads the business file through its own read-only connection and never
derives expectations from the modules under test.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from durable_budget_approval_support import (
    APPROVE_KEY,
    RESOLVER_HOST,
    SUBJECT,
    TENANT,
    Host,
    World,
    ledger_row,
    observe,
    open_host,
    set_limit_ceiling,
    set_settlement,
)
from durable_budget_closure_support import _closure_material, _ClosureMaterial

from codology.host.read.operation_pin import TrustedOperationPin
from codology.host.rpc import ToolReply

BASELINE = "baseline"
EXTENDED = "extended"
CANDIDATES = (BASELINE, EXTENDED)
REVISIONS = {
    BASELINE: "queue-candidate-baseline",
    EXTENDED: "queue-candidate-extended",
}
LABELS = {
    BASELINE: "Baseline candidate root package.",
    EXTENDED: "Extended candidate root package.",
}
REASON = "budget confirmed"


@dataclass
class CandidateDefault:
    """The candidate new work seals against; flipping it touches nothing stored."""

    current: str = BASELINE

    def flip_to(self, name: str) -> None:
        if name not in CANDIDATES:
            raise ValueError(f"unknown candidate {name!r}")
        self.current = name

    def material(self, candidates: dict[str, _ClosureMaterial]) -> _ClosureMaterial:
        return candidates[self.current]


def build_candidates(world: World) -> dict[str, _ClosureMaterial]:
    """Fabricate one retained candidate per bundle beside the world's files.

    Both candidates carry the same linked graph and bound action — the
    retained approval definitions do not change between bundles — while the
    revision, wheel bytes and ontology bytes differ per candidate, exactly
    as two separately installed bundles differ.
    """
    return {
        name: _closure_material(
            world.root / f"candidate-{name}",
            world.linked,
            world.bound,
            revision=REVISIONS[name],
            candidate_label=LABELS[name],
        )
        for name in CANDIDATES
    }


def candidate_facts(material: _ClosureMaterial) -> dict[str, object]:
    """The exact retained bytes of one candidate, for the evidence report."""
    record = material.trust.record
    return {
        "revision": material.trust.revision,
        "wheel_digest": record.wheel_digest,
        "ontology_digest": record.ontology_digest,
        "logic": [
            {
                "name": item.name,
                "version": item.version,
                "role": item.role,
                "digest": item.digest,
            }
            for item in record.logic
        ],
    }


def open_candidate_host(
    world: World,
    candidates: dict[str, _ClosureMaterial],
    default: CandidateDefault,
    *,
    resolver_host: str = RESOLVER_HOST,
    resume_hook: Callable[[], None] | None = None,
    pin_override: TrustedOperationPin | None = None,
    closure_materials: dict[str, _ClosureMaterial] | None = None,
) -> Host:
    """Open a fresh host sealing new work against the current default.

    Resume selection always comes from the retained record: unless a case
    deliberately narrows the catalog, the closure store holds both
    candidates keyed by revision.
    """
    by_revision = {REVISIONS[name]: material for name, material in candidates.items()}
    return open_host(
        world,
        resolver_host=resolver_host,
        resume_hook=resume_hook,
        pin_override=pin_override,
        seal_material=default.material(candidates),
        closure_materials=by_revision if closure_materials is None else closure_materials,
    )


def invoke_host(host: Host, locator: str, *, request_key: str, reason: str = REASON) -> ToolReply:
    """Invoke the approval action from a durable Budget locator."""
    return host.approver.invoke(
        locator, "PO-1", reason=reason, request_key=request_key, grants=host.grants
    )


def reply_body(reply: ToolReply) -> dict[str, object]:
    assert reply.is_error is False, reply.texts
    parsed = json.loads(reply.texts[0])
    assert isinstance(parsed, dict)
    return cast(dict[str, object], parsed)


def start_pending(
    world: World,
    candidates: dict[str, _ClosureMaterial],
    default: CandidateDefault,
    *,
    request_key: str,
    operation_ref: str,
) -> tuple[str, dict[str, object]]:
    """Seed the approval scenario, invoke once and return the waiting execution.

    The host is closed before returning: what survives is only the ledger
    row with its sealed closure and the unchanged business rows.
    """
    set_settlement(world, 120_000)
    set_limit_ceiling(world, 200_000)
    host = open_candidate_host(world, candidates, default)
    try:
        locator = host.locator_issuer.issue(operation_ref)
        body = reply_body(invoke_host(host, locator, request_key=request_key))
        assert body["status"] == "AWAITING_APPROVAL", body
        execution_id = body["execution_id"]
        assert isinstance(execution_id, str) and execution_id
        row = ledger_row(world, request_key)
        assert row is not None
        payload = json.loads(str(row[7]))
        closure_document = cast(dict[str, object], json.loads(str(payload["closure"])))
        return execution_id, closure_document
    finally:
        host.close()


def retained_root_digest(closure_document: dict[str, object]) -> str:
    """The root wheel digest named by one sealed closure document."""
    root: object = closure_document["root"]
    if isinstance(root, str):
        root = json.loads(root)
    return str(cast(dict[str, object], root)["digest"])


def observe_state(world: World) -> dict[str, object]:
    """Snapshot business rows, ledger, decisions and outbox through raw reads."""
    seen = observe(world)
    ledger_rows = cast(list[tuple[object, ...]], seen["ledger"])
    ledger = [
        [str(value) for value in row[:7]]
        + [hashlib.sha256(str(row[7]).encode("utf-8")).hexdigest()]
        for row in ledger_rows
    ]
    with closing(sqlite3.connect(f"file:{world.database}?mode=ro", uri=True)) as connection:
        connection.execute("PRAGMA query_only = ON")
        decisions = connection.execute(
            "SELECT execution_id, decision, principal FROM approval_decisions "
            "ORDER BY execution_id, decision"
        ).fetchall()
        audit = connection.execute(
            "SELECT code, COUNT(*) FROM approval_audit GROUP BY code ORDER BY code"
        ).fetchall()
        tables = [
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
            ).fetchall()
        ]
        outbox: dict[str, int] = {}
        for table in tables:
            if "outbox" in table.lower():
                outbox[table] = int(
                    connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
                )
    state: dict[str, object] = {
        "order": [str(value) for value in cast(tuple[object, ...], seen["order"])],
        "budget": [str(value) for value in cast(tuple[object, ...], seen["budget"])],
        "limit": [str(value) for value in cast(tuple[object, ...], seen["limit"])],
        "other_tenant": [str(value) for value in cast(tuple[object, ...], seen["other_tenant"])],
        "ledger": ledger,
        "decisions": [[str(value) for value in row] for row in decisions],
        "audit_by_code": [[str(row[0]), int(row[1])] for row in audit],
        "outbox_tables": outbox,
    }
    canonical = json.dumps(state, sort_keys=True, separators=(",", ":"))
    state["digest"] = "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return state


def ledger_statuses(state: dict[str, object]) -> dict[str, str]:
    """Map request keys to ledger statuses in one observed snapshot."""
    rows = cast(list[list[str]], state["ledger"])
    return {row[3]: row[4] for row in rows}


def blob_facts(world: World, closure_document: dict[str, object]) -> dict[str, object]:
    """Existence and content digest of the retained root wheel blob."""
    root_digest = retained_root_digest(closure_document)
    path = world.closure_root / "blobs" / root_digest.removeprefix("sha256:")
    if not path.is_file():
        return {"root_digest": root_digest, "exists": False, "bytes": 0}
    data = path.read_bytes()
    return {
        "root_digest": root_digest,
        "exists": True,
        "bytes": len(data),
        "sha256": "sha256:" + hashlib.sha256(data).hexdigest(),
    }


Cases: list[dict[str, object]] = []


def record_case(case: str, domain: str, layout: str, **extra: object) -> None:
    """Append one judged case to the shared evidence report."""
    Cases.append({"case": case, "domain": domain, "layout": layout, **extra})


def write_report(report_path: str) -> None:
    """Write the shared case report with the pinned bundle digests."""
    snapshot = json.loads(
        (Path(__file__).parent / "inbox_contract_app_snapshot.json").read_text(encoding="utf-8")
    )
    bundles = cast(dict[str, dict[str, object]], snapshot["bundles"])
    payload = {
        "bundles": {name: bundles[name]["files"] for name in ("baseline", "extended")},
        "root_wheel_digest": cast(dict[str, object], snapshot["root_wheel"])["digest"],
        "cases": Cases,
        "blocked": [
            {
                "case": "approval_cross_host.field_remap",
                "domain": "procurement_finance",
                "layout": "field_remap",
                "verdict": "blocked",
                "reason": "approval cross-host on the field remap is outside the "
                "bounded claim; only fast cross-host is exercised there",
            }
        ],
    }
    Path(report_path).write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


__all__ = [
    "APPROVE_KEY",
    "BASELINE",
    "CANDIDATES",
    "EXTENDED",
    "CandidateDefault",
    "Host",
    "REASON",
    "REVISIONS",
    "SUBJECT",
    "TENANT",
    "World",
    "blob_facts",
    "build_candidates",
    "candidate_facts",
    "invoke_host",
    "ledger_statuses",
    "observe_state",
    "open_candidate_host",
    "reply_body",
    "retained_root_digest",
    "Cases",
    "record_case",
    "write_report",
    "start_pending",
]
