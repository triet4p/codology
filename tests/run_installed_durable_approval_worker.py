"""Noninteractive child for one step of an installed approval case."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any, cast

sys.path.insert(0, str(Path(__file__).resolve().parent))

from host_durable_approval_support import (  # noqa: E402
    AMOUNT,
    REQUEST_KEY,
    approval_call,
    body,
    decide,
    invoke_dispatch,
    issue_locator,
    order_handle,
    resume,
    waiting_record,
)
from installed_durable_approval_support import (  # noqa: E402
    CaseObservationError,
    load_case,
    open_configured,
    revoke,
    verify_installed,
)

from codology.host.approval import PENDING_TOOL_NAME  # noqa: E402


def _damage(payload: dict[str, Any], case: Any) -> dict[str, Any]:
    kind = str(payload["kind"])
    execution_id = str(payload["execution_id"])
    database = case.lab.database
    if kind in ("receipt_missing", "receipt_digest", "receipt_foreign", "pin_missing"):
        with sqlite3.connect(database) as connection:
            row = connection.execute(
                "SELECT payload FROM request_ledger WHERE execution_id = ?", (execution_id,)
            ).fetchone()
            if row is None:
                raise CaseObservationError("no ledger row carries the execution")
            document = json.loads(str(row[0]))
            if kind == "receipt_missing":
                document.pop("closure", None)
            elif kind == "receipt_foreign":
                other = connection.execute(
                    "SELECT payload FROM request_ledger WHERE execution_id != ? LIMIT 1",
                    (execution_id,),
                ).fetchone()
                if other is None:
                    raise CaseObservationError("no foreign closure is staged")
                document["closure"] = json.loads(str(other[0]))["closure"]
            else:
                receipt = json.loads(str(document["closure"]))
                if kind == "receipt_digest":
                    receipt["record_digest"] = "sha256:" + "0" * 64
                else:
                    receipt.pop("pin", None)
                document["closure"] = json.dumps(receipt, sort_keys=True, separators=(",", ":"))
            connection.execute(
                "UPDATE request_ledger SET payload = ? WHERE execution_id = ?",
                (json.dumps(document, sort_keys=True, separators=(",", ":")), execution_id),
            )
            connection.commit()
    elif kind in ("blob_missing", "blob_tampered"):
        waiting = waiting_record(database, execution_id)
        if waiting.closure is None:
            raise CaseObservationError("the pending execution has no closure")
        record = case.closure.load(waiting.closure)
        blob = case.closure.blob_path(str(record.root_document()["digest"]))
        if kind == "blob_missing":
            blob.unlink()
        else:
            blob.write_bytes(b"retained bytes changed")
    elif kind in ("stale_budget", "material_drift"):
        with sqlite3.connect(database) as connection:
            if kind == "material_drift":
                connection.execute(
                    "UPDATE budgets SET reserved = reserved + 1, version = version + 1 "
                    "WHERE tenant = 'tenant-a' AND id = 'B-1'"
                )
            else:
                connection.execute(
                    "UPDATE budgets SET version = version + 1 "
                    "WHERE tenant = 'tenant-a' AND id = 'B-1'"
                )
            connection.commit()
    elif kind in ("revoke_requester", "revoke_approver", "revoke_field", "revoke_read"):
        if kind == "revoke_requester":
            revoke(
                case,
                "procurement-requester",
                "invoke",
                "procurement.approve_purchase_order",
                "approve",
            )
        elif kind == "revoke_approver":
            revoke(
                case,
                "finance-approver",
                "approval",
                "procurement.approve_purchase_order",
                "approve",
            )
        elif kind == "revoke_read":
            revoke(case, "procurement-requester", "query", "finance.budget", "read")
        else:
            revoke(case, "procurement-requester", "write", "procurement.purchase_order", "status")
    else:
        raise CaseObservationError("unknown fault injection")
    return {"status": "damaged", "kind": kind}


def _restore(payload: dict[str, Any], case: Any) -> dict[str, Any]:
    execution_id = str(payload["execution_id"])
    waiting = waiting_record(case.lab.database, execution_id)
    record = case.closure.load(waiting.closure)
    target = Path(str(payload["environment"]))
    restored = case.closure.restore(record, environment=target, working_directory=case.app)
    admission = restored.admission
    override = {
        "environment": str(restored.environment),
        "python": str(restored.python),
        "module_origin": str(restored.module_origin),
        "inventory": [list(item) for item in restored.inventory],
        "admission": {
            "ref": {
                "kind": admission.ref.kind,
                "name": admission.ref.name,
                "version": admission.ref.version,
            },
            "revision": admission.revision,
            "provenance": admission.provenance.to_dict(),
            "directory": str(admission.directory),
            "requirements": str(admission.requirements_path),
            "wheels": [
                {
                    "name": item.name,
                    "version": item.version,
                    "kind": item.kind,
                    "filename": item.filename,
                    "digest": item.digest,
                    "path": str(item.path),
                }
                for item in admission.inventory
            ],
        },
    }
    (case.root / "restored.json").write_text(
        json.dumps(override, sort_keys=True, indent=2) + "\n", encoding="utf-8"
    )
    return {"status": "restored", "environment": str(restored.environment)}


def main() -> int:
    payload = json.loads(sys.stdin.read())
    mode = str(payload["mode"])
    case = load_case(Path(str(payload["case"])))
    flags = cast(dict[str, Any], payload.get("flags", {}))
    result: dict[str, Any] = {"mode": mode}
    host: Any = None
    try:
        if mode == "boot":
            result.update(status="booted", origin=verify_installed(case.installed))
        elif mode == "issue":
            host = open_configured(case, flags)
            result.update(status="issued", locator=issue_locator(host, str(payload["label"])))
        elif mode == "probe":
            host = open_configured(case, flags)
            order_handle(host)
            result["status"] = "probed"
        elif mode == "dispatch":
            host = open_configured(case, flags)
            if flags.get("revoke_read"):
                revoke(case, "procurement-requester", "query", "finance.budget", "read")
            if flags.get("revoke_invoke"):
                revoke(
                    case,
                    "procurement-requester",
                    "invoke",
                    "procurement.approve_purchase_order",
                    "approve",
                )
            locator = str(payload["locator"])
            handle = "unauthorized-read" if flags.get("skip_order_handle") else order_handle(host)
            reply = invoke_dispatch(
                host,
                locator,
                handle,
                amount=payload.get("amount", AMOUNT),
                request_key=str(payload.get("request_key", REQUEST_KEY)),
            )
            text = " ".join(reply.texts)
            if locator in text:
                raise CaseObservationError("a refusal revealed the locator")
            if reply.is_error:
                result.update(status="refused", texts=list(reply.texts))
            else:
                result.update(status="pending", execution_id=str(body(reply)["execution_id"]))
        elif mode == "approve":
            host = open_configured(case, flags)
            execution_id = str(payload["execution_id"])
            preview_reply = approval_call(host, PENDING_TOOL_NAME, {"execution_id": execution_id})
            if preview_reply.is_error:
                reply = decide(host, execution_id, payload.get("fingerprint", "0" * 64))
                if reply.is_error:
                    result.update(status="refused", texts=list(preview_reply.texts))
                else:
                    result.update(status="decided", decision=str(body(reply)["decision"]))
            else:
                preview = body(preview_reply)
                fingerprint = payload.get("fingerprint", preview["intent_fingerprint"])
                reply = decide(host, execution_id, fingerprint)
                if reply.is_error:
                    result.update(status="refused", texts=list(reply.texts))
                else:
                    result.update(status="decided", decision=str(body(reply)["decision"]))
        elif mode == "resume":
            host = open_configured(case, flags)
            execution_id = str(payload["execution_id"])
            reply = resume(host, execution_id)
            if reply.is_error:
                result.update(status="refused", texts=list(reply.texts))
            else:
                result.update(status="resumed", decision=str(body(reply)["status"]))
        elif mode == "damage":
            result.update(_damage(payload, case))
        elif mode == "restore":
            result.update(_restore(payload, case))
        else:
            raise CaseObservationError("unknown worker mode")
        if host is not None:
            result["origin"] = verify_installed(case.installed)
    except Exception as exc:  # surfaced as a blocked worker, never a silent fallback.
        print(json.dumps({"status": "worker_error", "error": f"{type(exc).__name__}: {exc}"}))
        return 2
    finally:
        if host is not None:
            host.workflow.close()
    result["pid"] = os.getpid()
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
