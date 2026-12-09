"""Independent parent-side observers for the durable-workflows matrix.

Every expectation is read through fresh read-only connections over the
business files and the locator stores, using literal physical maps written
here — never through the module under test.
"""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import cast

from durable_workflows_candidate_support import (
    _LIB_PHYSICAL,
    CREATED_LOAN,
    LIB_NAMESPACE,
    LIB_TRUST_ROOT,
    LOAN_IDENTITY,
    PROC_NAMESPACE,
    PROC_TENANT,
    PROC_TRUST_ROOT,
)

from codology.adapters.sqlite.durable_store import SQLiteDurableLocatorStore

# --- independent observers (parent-side, raw connections only) --------------


def lib_database(work: Path, layout: str) -> Path:
    return work / (
        "library-primary.sqlite3" if layout == "standard" else "library-remapped.sqlite3"
    )


def lib_observe(work: Path, layout: str) -> dict[str, object]:
    p = _LIB_PHYSICAL[layout]
    database = lib_database(work, layout)
    with closing(sqlite3.connect(f"file:{database}?mode=ro", uri=True)) as c:
        loans = c.execute(
            f'SELECT "{p["tenant"]}", "{p["key"]}", "{p["scope"]}", '
            f'"{p["label"]}", "{p["status"]}", "{p["revision"]}", '
            f'"{p["owner"]}", "{p["title"]}" FROM "{p["loan_table"]}" '
            f'ORDER BY "{p["key"]}"'
        ).fetchall()
        books = c.execute(
            f'SELECT "{p["tenant"]}", "{p["key"]}", "{p["scope"]}", '
            f'"{p["revision"]}" FROM "{p["book_table"]}" ORDER BY "{p["key"]}"'
        ).fetchall()
        registry = c.execute(
            "SELECT definition_identity, tenant, canonical_key, state "
            "FROM codology_host_key_registry WHERE definition_identity = ? "
            "ORDER BY canonical_key",
            (LOAN_IDENTITY,),
        ).fetchall()
        ledger = c.execute(
            "SELECT tenant, principal, action, request_key, action_version, status "
            "FROM request_ledger ORDER BY request_key"
        ).fetchall()
        outbox = c.execute("SELECT COUNT(*) FROM outbox").fetchone()
    return {
        "loans": [tuple(r) for r in loans],
        "books": [tuple(r) for r in books],
        "registry": [tuple(r) for r in registry],
        "ledger": [tuple(r) for r in ledger],
        "outbox": int(outbox[0]) if outbox else None,
    }


def lib_record(work: Path, locator: str, audience: str) -> dict[str, object]:
    store = SQLiteDurableLocatorStore(
        work / "loan-locators.sqlite3", namespace_id=LIB_NAMESPACE, trust_root=LIB_TRUST_ROOT
    )
    record = store.get(locator, namespace_id=LIB_NAMESPACE, audience=audience)
    t = record.target
    return {
        "namespace": record.namespace_id,
        "issuer": record.issuer_id,
        "audience": record.audience,
        "pin_reference": record.pin_reference,
        "definition": (t.definition_identity, t.definition_version),
        "host_namespace": t.host_namespace,
        "tenant": t.tenant,
        "scope": t.scope,
        "key": t.canonical_key,
        "observed_revision": t.observed_revision,
        "kind": t.kind,
    }


def lib_row(observed: dict[str, object], key: str = CREATED_LOAN) -> tuple[object, ...]:
    return next(r for r in cast(list[tuple[object, ...]], observed["loans"]) if r[1] == key)


def proc_observe(work: Path, layout: str) -> dict[str, object]:
    database = work / "business.sqlite3"
    with closing(sqlite3.connect(f"file:{database}?mode=ro", uri=True)) as c:
        if layout == "standard":
            order = c.execute(
                "SELECT status, approved_amount, settlement_amount, version "
                "FROM purchase_orders WHERE tenant = ? AND id = 'PO-1'",
                (PROC_TENANT,),
            ).fetchone()
            budget = c.execute(
                "SELECT ceiling, reserved, available_after_reservation, "
                "available_source_key, available_source_revision, "
                "available_source_ceiling_minor, available_reserved_after_minor, version "
                "FROM budgets WHERE tenant = ? AND id = 'B-1'",
                (PROC_TENANT,),
            ).fetchone()
            limit = c.execute(
                "SELECT budget_key, ceiling, version FROM budget_limits "
                "WHERE tenant = ? AND id = 'BL-1'",
                (PROC_TENANT,),
            ).fetchone()
            ledger = c.execute(
                "SELECT tenant, principal, action, request_key, status, action_version "
                "FROM request_ledger ORDER BY request_key"
            ).fetchall()
            payloads = c.execute(
                "SELECT request_key, payload FROM request_ledger ORDER BY request_key"
            ).fetchall()
            other = c.execute(
                "SELECT status, version FROM purchase_orders "
                "WHERE tenant = 'tenant-b' AND id = 'PO-1'"
            ).fetchone()
        else:
            order = c.execute(
                "SELECT po_status, approved_amt, po_settlement_minor, rev "
                "FROM po_doc WHERE tenant_id = ? AND po_key = 'PO-1'",
                (PROC_TENANT,),
            ).fetchone()
            budget = c.execute(
                "SELECT ceiling_minor, reserved_minor, avail_after_minor, "
                "avail_src_key, avail_src_rev, avail_ceiling_minor, "
                "avail_reserved_minor, rev "
                "FROM budget_doc WHERE tenant_id = ? AND budget_key = 'B-1'",
                (PROC_TENANT,),
            ).fetchone()
            limit = c.execute(
                "SELECT budget_ref, ceiling_minor, rev FROM limit_doc "
                "WHERE tenant_id = ? AND limit_row_key = 'BL-1'",
                (PROC_TENANT,),
            ).fetchone()
            ledger = c.execute(
                "SELECT tenant, principal, action, request_key, status, action_version "
                "FROM ledger_entry ORDER BY request_key"
            ).fetchall()
            payloads = c.execute(
                "SELECT request_key, payload FROM ledger_entry ORDER BY request_key"
            ).fetchall()
            other = c.execute(
                "SELECT po_status, rev FROM po_doc WHERE tenant_id = 'tenant-b' AND po_key = 'PO-1'"
            ).fetchone()
        tables = [
            str(r[0])
            for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        ]
    closure_roots: dict[str, str] = {}
    for request_key, payload in payloads:
        try:
            doc = cast(dict[str, object], json.loads(str(payload) or "{}"))
            closure_value = doc.get("closure")
            closure = (
                cast(dict[str, object], json.loads(str(closure_value))) if closure_value else {}
            )
            root_value = closure.get("root")
            root = cast(dict[str, object], json.loads(str(root_value))) if root_value else {}
            if root.get("digest"):
                closure_roots[str(request_key)] = str(root["digest"])
        except Exception:
            pass
    return {
        "order": tuple(order) if order else None,
        "budget": tuple(budget) if budget else None,
        "limit": tuple(limit) if limit else None,
        "ledger": [tuple(r) for r in ledger],
        "other_tenant": tuple(other) if other else None,
        "outbox_tables": [t for t in tables if "outbox" in t],
        "closure_roots": closure_roots,
    }


def proc_record(work: Path, locator: str, audience: str) -> dict[str, object]:
    store = SQLiteDurableLocatorStore(
        work / "durable-locators.sqlite3", namespace_id=PROC_NAMESPACE, trust_root=PROC_TRUST_ROOT
    )
    record = store.get(locator, namespace_id=PROC_NAMESPACE, audience=audience)
    t = record.target
    return {
        "namespace": record.namespace_id,
        "issuer": record.issuer_id,
        "audience": record.audience,
        "pin_reference": record.pin_reference,
        "definition": (t.definition_identity, t.definition_version),
        "tenant": t.tenant,
        "scope": t.scope,
        "key": t.canonical_key,
        "observed_revision": t.observed_revision,
    }


def proc_parent_set_ceiling(work: Path, layout: str, ceiling: int) -> None:
    with closing(sqlite3.connect(work / "business.sqlite3")) as c:
        if layout == "standard":
            c.execute(
                "UPDATE budget_limits SET ceiling = ?, version = version + 1 "
                "WHERE tenant = ? AND id = 'BL-1'",
                (ceiling, PROC_TENANT),
            )
        else:
            c.execute(
                "UPDATE limit_doc SET ceiling_minor = ?, rev = rev + 1 "
                "WHERE tenant_id = ? AND limit_row_key = 'BL-1'",
                (ceiling, PROC_TENANT),
            )
        c.commit()


def tamper_locator_record(store_path: Path, locator: str) -> None:
    with closing(sqlite3.connect(store_path)) as c:
        c.execute(
            "UPDATE durable_locator_record SET integrity = ? WHERE record_id = ?",
            (b"0" * 32, locator),
        )
        c.commit()
