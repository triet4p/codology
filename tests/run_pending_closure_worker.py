"""Run one pending-closure case inside an installed candidate environment."""

from __future__ import annotations

import json
import sqlite3
import sys
from collections.abc import Callable, Mapping
from contextlib import closing
from pathlib import Path
from typing import cast

from codology import OrderBy, ReadGrant, query
from codology import __file__ as codology_file
from codology.actions.results import reconcile
from codology.actions.waiting import AwaitingExecution, decode_awaiting
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.sqlite.resume import ResumeSQLiteProvider, ResumeSQLiteUnit
from codology.artifacts.build import ArtifactProvenance, verify_artifact
from codology.artifacts.candidate import AdmittedWheel, CandidateAdmission
from codology.artifacts.candidate_install import InstalledCandidate
from codology.artifacts.channel import ArtifactRef, PulledArtifact
from codology.artifacts.revision_resolution import (
    ResolutionPolicy,
    ResolutionRefusal,
    RevisionCatalog,
    resolve,
)
from codology.host.approval import (
    DECIDE_TOOL_NAME,
    PENDING_TOOL_NAME,
    ApprovalContract,
    HostApprovalToolset,
)
from codology.host.authority.login import LoginIdentity
from codology.host.authority.policy import HostPolicyAuthority, PermissionClaim
from codology.host.authority.session import HostSession, SessionGrantSet, SessionRegistry
from codology.host.authority.store import AuthorityStore
from codology.host.business import QUERY_TOOL_NAME, HostReadToolset, ReadResource
from codology.host.exact_binding import (
    ExecutionBindingRefused,
    ExecutionBindingTrust,
    PinAuthority,
    select_pin,
    verify_execution_binding,
)
from codology.host.invoke import HostBusinessToolset, HostInvokeToolset, InvokeContract
from codology.host.pending_closure import (
    PendingClosureError,
    PendingClosureGate,
    PendingClosureStore,
)
from codology.host.rpc import HostToolCall, ToolReply
from codology.host.workflow import (
    RESUME_TOOL_NAME,
    HostActionWorkflowToolset,
    HostResumeToolset,
    ResumeContract,
)
from codology.model.snapshot import DefinitionKey
from codology.read.mapping import ResourceBinding
from codology.read.query import Principal
from examples.atomic_approval import consumer, wiring
from examples.evolution_binding import lab as evolution_lab
from examples.evolution_pending import lab
from examples.procurement_finance import runtime

SUBJECT = "procurement-requester"
APPROVER = "finance-approver"
CHILD = "procurement-child"
CHANNEL = "procurement-channel"
APPROVER_CHILD = "finance-approver-child"
APPROVER_CHANNEL = "finance-approver-channel"
REQUEST_KEY = "pending-closure-lab"
SCOPE = wiring.SCOPE
TENANT = wiring.TENANT_A
AMOUNT = 40_000

_APPROVAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS approval_decisions (
    callback_key TEXT PRIMARY KEY,
    execution_id TEXT NOT NULL,
    approval_id TEXT NOT NULL,
    decision TEXT NOT NULL,
    intent_fingerprint TEXT NOT NULL,
    reason TEXT NOT NULL,
    principal TEXT NOT NULL,
    approval TEXT NOT NULL,
    authority_revision TEXT,
    recorded_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS approval_audit (
    attempt_id TEXT PRIMARY KEY,
    callback_key TEXT NOT NULL,
    execution_id TEXT NOT NULL,
    principal TEXT NOT NULL,
    code TEXT NOT NULL,
    detail TEXT,
    decision TEXT,
    intent_fingerprint TEXT,
    recorded_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS approval_resume_outcomes (
    callback_key TEXT PRIMARY KEY,
    execution_id TEXT NOT NULL,
    outcome TEXT NOT NULL,
    detail TEXT,
    recorded_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS approval_outbox (
    id TEXT PRIMARY KEY, dedup_id TEXT NOT NULL,
    payload TEXT NOT NULL, status TEXT NOT NULL
);
 """


class _LocalSource:
    def __init__(self, root: Path, document: dict[str, object], record: dict[str, object]) -> None:
        self._root = root
        self._document = document
        self._record = record

    def pull(self, ref: ArtifactRef) -> PulledArtifact:
        root_record = cast(dict[str, object], self._document["root"])
        if ref.kind == "wheel":
            path = self._root / "wheelhouse" / str(root_record["filename"])
            provenance = ArtifactProvenance.from_dict(root_record["provenance"])
        else:
            path = self._root / str(self._record["domain_filename"])
            provenance = ArtifactProvenance.from_dict(self._record["domain_provenance"])
        verify_artifact(path, provenance, trusted_digest=provenance.digest)
        return PulledArtifact(
            ref,
            provenance.revision,
            path,
            provenance,
            provenance.digest,
            tuple(provenance.closure),
        )


def _record_ref(provenance: ArtifactProvenance) -> ArtifactRef:
    return ArtifactRef(provenance.kind, provenance.name, provenance.version)


def _admission(document: dict[str, object], admitted: Path) -> CandidateAdmission:
    root_record = cast(dict[str, object], document["root"])
    provenance = ArtifactProvenance.from_dict(root_record["provenance"])
    wheels: list[AdmittedWheel] = []
    for item in cast(list[dict[str, object]], root_record["wheels"]):
        filename = str(item["filename"])
        wheels.append(
            AdmittedWheel(
                str(item["name"]),
                str(item["version"]),
                str(item["kind"]),
                filename,
                str(item["digest"]),
                admitted / "wheels" / filename,
            )
        )
    return CandidateAdmission(
        ref=_record_ref(provenance),
        revision=str(root_record["revision"]),
        provenance=provenance,
        inventory=tuple(wheels),
        directory=admitted,
        requirements_path=admitted / "requirements.txt",
    )


def _order_key(provider: object) -> DefinitionKey:
    binding_provider = cast(SQLiteProvider, getattr(provider, "binding_provider", provider))
    resources = cast(Mapping[str, ResourceBinding], binding_provider.resources)
    binding = resources[wiring.ORDER_KEY.identity]
    return DefinitionKey(wiring.ORDER_KEY.identity, binding.version)


def _order_type(provider: object) -> type[runtime.PurchaseOrder]:
    return (
        runtime.PurchaseOrder
        if _order_key(provider).version == wiring.ORDER_KEY.version
        else lab.order_type()
    )


def _row_revisions(provider: object) -> tuple[tuple[DefinitionKey, str, int], ...]:
    binding_provider = getattr(provider, "binding_provider", provider)
    principal = wiring.alice()
    order_key = _order_key(binding_provider)
    order_page = query(
        provider=binding_provider,  # type: ignore[arg-type]
        principal=principal,
        grant=ReadGrant(
            principal.identity, order_key, principal.tenant, (SCOPE,), wiring.READ_ORDER
        ),
        from_=order_key,
        target=_order_type(binding_provider),
        order=OrderBy("id"),
        limit=10,
    )
    budget_page = query(
        provider=binding_provider,  # type: ignore[arg-type]
        principal=principal,
        grant=ReadGrant(
            principal.identity,
            wiring.BUDGET_KEY,
            principal.tenant,
            (SCOPE,),
            wiring.READ_BUDGET,
        ),
        from_=wiring.BUDGET_KEY,
        target=runtime.Budget,
        order=OrderBy("id"),
        limit=10,
    )
    return tuple(
        (row.definition, row.key, row.instance_version)
        for row in (*order_page.rows, *budget_page.rows)
    )


def _ensure_authority(database: Path) -> AuthorityStore:
    authority = AuthorityStore(database)
    if database.is_file():
        return authority
    authority.initialize()
    authority.create_tenant(TENANT, "Tenant A", actor="operator")
    for subject in (SUBJECT, APPROVER):
        authority.create_account(
            subject, subject + "@example.test", actor="operator", credential_hash="hash"
        )
        authority.add_membership(subject, TENANT, actor="operator")
    authority.grant_permission(
        APPROVER,
        TENANT,
        "approval",
        wiring.APPROVE_KEY.identity,
        "approve",
        SCOPE,
        actor="operator",
    )
    authority.grant_role(APPROVER, TENANT, "finance_director", SCOPE, actor="operator")
    for operation, definition, action in (
        ("query", wiring.ORDER_KEY.identity, "read"),
        ("query", wiring.BUDGET_KEY.identity, "read"),
        ("invoke", wiring.APPROVE_KEY.identity, "approve"),
        ("invoke", wiring.RESERVE_KEY.identity, "reserve"),
        ("write", wiring.ORDER_KEY.identity, "status"),
        ("write", wiring.ORDER_KEY.identity, "approved_amount"),
        ("write", wiring.BUDGET_KEY.identity, "reserved"),
        ("record", wiring.APPROVE_KEY.identity, "approve"),
    ):
        authority.grant_permission(
            SUBJECT, TENANT, operation, definition, action, SCOPE, actor="operator"
        )
    return authority


def _read_resources(provider: SQLiteProvider) -> tuple[ReadResource, ...]:
    order_key = _order_key(provider)
    return (
        ReadResource(
            order_key,
            _order_type(provider),
            (PermissionClaim(order_key.identity, "read", wiring.READ_ORDER),),
            (SCOPE,),
            ("status", "approved_amount"),
            OrderBy("id"),
        ),
        ReadResource(
            wiring.BUDGET_KEY,
            runtime.Budget,
            (PermissionClaim(wiring.BUDGET_KEY.identity, "read", wiring.READ_BUDGET),),
            (SCOPE,),
            ("ceiling", "reserved"),
            OrderBy("id"),
        ),
    )


def _invoke_contract(
    provider: SQLiteProvider,
    seal: Callable[[AwaitingExecution], str] | None = None,
) -> InvokeContract:
    order_key = _order_key(provider)
    return InvokeContract(
        action=wiring.APPROVE_KEY,
        order=order_key,
        budget=wiring.BUDGET_KEY,
        linked=lab.linked(),
        bound=lab.bound(),
        provider=provider,
        claims=(
            PermissionClaim(wiring.APPROVE_KEY.identity, "approve", wiring.APPROVE_PERMISSION),
            PermissionClaim(wiring.RESERVE_KEY.identity, "reserve", wiring.RESERVE_PERMISSION),
        ),
        read_claims={
            order_key: PermissionClaim(order_key.identity, "read", wiring.READ_ORDER),
            wiring.BUDGET_KEY: PermissionClaim(
                wiring.BUDGET_KEY.identity, "read", wiring.READ_BUDGET
            ),
        },
        write_claims={
            order_key: (
                PermissionClaim(order_key.identity, "status", "field.write"),
                PermissionClaim(order_key.identity, "approved_amount", "field.write"),
            ),
            wiring.BUDGET_KEY: (
                PermissionClaim(wiring.BUDGET_KEY.identity, "reserved", "field.write"),
            ),
        },
        record_claim=PermissionClaim(
            wiring.APPROVE_KEY.identity, "approve", wiring.EXECUTION_READ_PERMISSION
        ),
        scopes=(SCOPE,),
        currency="USD",
        seal_pending=seal,
    )


def _body(reply: ToolReply) -> dict[str, object]:
    if reply.is_error:
        raise AssertionError(f"host tool refused: {reply.texts}")
    parsed = json.loads(reply.texts[0])
    if not isinstance(parsed, dict):
        raise AssertionError("host tool returned a non-document reply")
    return cast(dict[str, object], parsed)


def _dispatch(
    toolset: HostActionWorkflowToolset,
    grants: SessionGrantSet,
    name: str,
    arguments: dict[str, object],
) -> ToolReply:
    return toolset.dispatch(HostToolCall("call-" + name, "toolu-" + name, name, arguments), grants)


def _handles(
    toolset: HostActionWorkflowToolset,
    grants: SessionGrantSet,
    order_id: str,
    budget_id: str,
) -> tuple[str, str]:
    def rows(identity: str) -> list[object]:
        reply = _dispatch(
            toolset,
            grants,
            QUERY_TOOL_NAME,
            {"definition": identity, "limit": 10, "count": True},
        )
        return cast(list[object], _body(reply)["rows"])

    order_row = next(
        cast(dict[str, object], row)
        for row in rows(wiring.ORDER_KEY.identity)
        if cast(dict[str, object], row).get("key") == order_id
    )
    budget_row = next(
        cast(dict[str, object], row)
        for row in rows(wiring.BUDGET_KEY.identity)
        if cast(dict[str, object], row).get("key") == budget_id
    )
    order = order_row["handle"]
    budget = budget_row["handle"]
    if not isinstance(order, str) or not isinstance(budget, str):
        raise AssertionError("host did not issue both read handles")
    return order, budget


def _approval_schema(database: Path) -> None:
    with sqlite3.connect(database) as connection:
        connection.executescript(_APPROVAL_SCHEMA)


def _open_requester(
    database: Path,
    *,
    seal: Callable[[AwaitingExecution], str] | None = None,
    closure_gate: PendingClosureGate | None = None,
    resume_provider_override: ResumeSQLiteProvider | None = None,
) -> tuple[
    HostActionWorkflowToolset,
    HostResumeToolset,
    SessionGrantSet,
    SQLiteProvider,
    AuthorityStore,
    SessionRegistry,
    HostSession,
]:
    authority = _ensure_authority(database.parent / "authority.sqlite3")
    registry = SessionRegistry(authority)
    ticket = registry.open(LoginIdentity(SUBJECT, 1), tenant=TENANT, child=CHILD, channel=CHANNEL)
    provider = lab.provider(database)
    read = HostReadToolset(provider, _read_resources(provider))
    invoke = HostInvokeToolset(read, _invoke_contract(provider, seal))
    business = HostBusinessToolset(read, invoke)
    resume_provider = resume_provider_override or ResumeSQLiteProvider(provider)
    resume = HostResumeToolset(
        ResumeContract(
            invoke,
            resume_provider,
            authority,
            approval_action="approve",
            revisions=(lab.linked(),),
            bindings={wiring.APPROVE_KEY: lab.bound()},
            closure_gate=closure_gate,
        )
    )
    toolset = HostActionWorkflowToolset(business, resume)
    toolset.bind(ticket, child=CHILD, channel=CHANNEL, policy=HostPolicyAuthority(registry))
    grants = registry.authorize(ticket, child=CHILD, channel=CHANNEL)
    return toolset, resume, grants, provider, authority, registry, ticket


class _ResumeSQLiteProviderHook(ResumeSQLiteProvider):
    def __init__(self, provider: SQLiteProvider, before_resume_unit: Callable[[], None]) -> None:
        super().__init__(provider)
        self._before_resume_unit = before_resume_unit

    def _new_unit(self, connection: sqlite3.Connection) -> ResumeSQLiteUnit:
        unit = super()._new_unit(connection)
        self._before_resume_unit()
        return unit


class _InterruptedStore(PendingClosureStore):
    def __init__(self, root: Path, after: int) -> None:
        super().__init__(root)
        self._after = after
        self._calls = 0

    def _retain(self, source: Path, digest: str) -> None:
        self._calls += 1
        if self._calls > self._after:
            raise PendingClosureError("simulated interruption while retaining closure bytes")
        super()._retain(source, digest)


def _wait(
    payload: dict[str, object],
    *,
    seal: bool,
    interrupted_after: int | None = None,
) -> dict[str, object]:
    version = str(payload["version"])
    database = Path(str(payload["database"])).resolve()
    inputs = Path(str(payload["inputs"])).resolve()
    admitted = Path(str(payload["admitted"])).resolve()
    trust_path = Path(str(payload["trust"])).resolve()
    store_root = Path(str(payload["store"])).resolve()
    document = cast(dict[str, object], json.loads(trust_path.read_text(encoding="utf-8")))
    records_by_version = {
        str(item["candidate_version"]): item
        for item in cast(list[dict[str, object]], document["records"])
    }
    record = records_by_version[version]
    trust_by_version = {
        candidate_version: ExecutionBindingTrust.from_document(item["trust"])
        for candidate_version, item in records_by_version.items()
    }
    trust = trust_by_version[version]
    default_version = str(payload.get("default_version", version))
    default_trust = trust_by_version[default_version]
    catalog = RevisionCatalog(
        tuple(candidate_trust.record for candidate_trust in trust_by_version.values()),
        default_trust.revision,
    )
    case = str(payload.get("case", "wait"))
    request_key = str(payload.get("request_key", REQUEST_KEY))
    if case == "replay":
        from examples.evolution_pending.replay_pin import read_committed_pin

        stored = read_committed_pin(
            database, TENANT, SUBJECT, wiring.APPROVE_KEY.identity, request_key
        )
        if stored is None or stored[0] != "COMMITTED":
            return {"status": "refused", "reason": "replay has no committed ledger row"}
        if stored[1] is None:
            return {"status": "refused", "reason": "committed ledger row has no stored exact pin"}
        try:
            pin = select_pin(catalog, PinAuthority.REPLAY, stored=stored[1])
        except ExecutionBindingRefused as error:
            return {"status": "refused", "reason": f"stored replay pin:{error.reason}"}
    else:
        pin = select_pin(catalog, PinAuthority.NEW_REQUEST)
    if pin.revision != trust.revision:
        return {"status": "refused", "reason": "stored pin does not match installed process"}
    try:
        resolved = resolve(
            ResolutionPolicy(
                catalog,
                lab.compatibility(version),
                _LocalSource(inputs, document, record),
            ),
            pin,
        )
    except ResolutionRefusal as error:
        return {"status": "refused", "reason": f"resolution:{error.code}"}
    if bool(payload.get("create_database", True)):
        lab.build_database(database)
    _approval_schema(database)
    provider = lab.provider(database)
    installed = InstalledCandidate(
        admission=_admission(document, admitted),
        environment=Path(sys.prefix).resolve(),
        python=Path(sys.executable).resolve(),
        module_origin=Path(codology_file).resolve(),
        inventory=tuple((str(name), str(value)) for name, value in trust.runtime.inventory),
    )
    try:
        verify_execution_binding(
            trust,
            pin=pin,
            resolved=resolved,
            installed=installed,
            linked=lab.linked(),
            bound=lab.bound(),
            validation=lab.validation(),
            host=lab.host(database),
            active=lab.compatibility(version),
            provider=provider,
            row_revisions=_row_revisions(provider),
        )
    except Exception as error:
        return {"status": "refused", "reason": f"binding:{type(error).__name__}:{error}"}
    if case == "replay":
        result = reconcile(
            provider=ResumeSQLiteProvider(provider),
            principal=Principal(SUBJECT, TENANT, wiring.alice().permissions),
            action=lab.APPROVE_KEY,
            request_key=request_key,
        )
        execution = result.execution
        if result.attempt.code != "COMMITTED" or execution is None:
            return {"status": "refused", "reason": "committed ledger result is unavailable"}
        return {
            "status": "replay",
            "pin_revision": pin.revision,
            "reply": {
                "status": "COMMITTED",
                "execution_id": execution.execution_id,
                "request_key": request_key,
                "deduplicated": execution.deduplicated,
                "committed": [
                    {"resource": item.resource, "key": item.key, "version": item.version}
                    for item in execution.committed
                ],
                "children": [item.identity for item in execution.children],
            },
        }
    store = (
        _InterruptedStore(store_root, interrupted_after)
        if interrupted_after is not None
        else PendingClosureStore(store_root)
    )
    binder = store.bind(trust=trust, resolved=resolved, installed=installed) if seal else None
    toolset, _resume, grants, _provider, authority, _registry, _ticket = _open_requester(
        database, seal=binder.seal if binder is not None else None
    )
    order_id = str(payload.get("order_id", "PO-1"))
    budget_id = str(payload.get("budget_id", "B-1"))
    order_handle, budget_handle = _handles(toolset, grants, order_id, budget_id)
    request_key = str(payload.get("request_key", REQUEST_KEY))
    reply = _dispatch(
        toolset,
        grants,
        "host_business_invoke",
        {
            "order_handle": order_handle,
            "budget_handle": budget_handle,
            "reason": "finance review required",
            "amount_minor": AMOUNT,
            "request_key": request_key,
        },
    )
    if reply.is_error:
        toolset.close()
        return {"status": "refused", "reason": "invoke refused"}
    invoked = _body(reply)
    if invoked["status"] != "AWAITING_APPROVAL":
        toolset.close()
        return {"status": "unexpected", "reply": invoked}
    execution_id = invoked["execution_id"]
    registry = SessionRegistry(authority)
    approver_ticket = registry.open(
        LoginIdentity(APPROVER, 1), tenant=TENANT, child=APPROVER_CHILD, channel=APPROVER_CHANNEL
    )
    approver_grants = registry.authorize(
        approver_ticket, child=APPROVER_CHILD, channel=APPROVER_CHANNEL
    )
    approver_toolset = HostApprovalToolset(
        ApprovalContract(
            action=wiring.APPROVE_KEY,
            action_name="approve",
            provider=ResumeSQLiteProvider(provider),
            scopes=(SCOPE,),
        )
    )
    approver_toolset.bind(
        approver_ticket,
        child=APPROVER_CHILD,
        channel=APPROVER_CHANNEL,
        policy=HostPolicyAuthority(registry),
    )
    pending = _body(
        approver_toolset.dispatch(
            HostToolCall(
                "call-pending", "toolu-pending", PENDING_TOOL_NAME, {"execution_id": execution_id}
            ),
            approver_grants,
        )
    )
    fingerprint = pending["intent_fingerprint"]
    if not isinstance(fingerprint, str):
        raise AssertionError("approval preview returned no intent fingerprint")
    decision = _body(
        approver_toolset.dispatch(
            HostToolCall(
                "call-decision",
                "toolu-decision",
                DECIDE_TOOL_NAME,
                {
                    "execution_id": execution_id,
                    "intent_fingerprint": fingerprint,
                    "decision": "approve",
                    "reason": "budget confirmed",
                },
            ),
            approver_grants,
        )
    )
    approver_toolset.close()
    toolset.close()
    return {
        "status": "waiting",
        "execution_id": execution_id,
        "decision": decision.get("decision"),
        "pin_revision": pin.revision,
        "order_id": order_id,
        "budget_id": budget_id,
        "request_key": request_key,
    }


def _resume(
    payload: dict[str, object],
    *,
    revoke_before_commit: bool = False,
    closure: bool = True,
) -> dict[str, object]:
    version = str(payload["version"])
    database = Path(str(payload["database"])).resolve()
    execution_id = str(payload["execution_id"])
    store_root = Path(str(payload["store"])).resolve()
    candidate_pin: str | None = None
    if payload.get("persist_replay_pin"):
        with closing(
            sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
        ) as connection:
            pending = connection.execute(
                "SELECT payload FROM request_ledger WHERE execution_id = ? "
                "AND status = 'AWAITING_APPROVAL'",
                (execution_id,),
            ).fetchone()
        if pending is None:
            return {"status": "refused"}
        waiting = decode_awaiting(cast(str, pending[0]))
        if waiting is None or waiting.closure is None:
            return {"status": "refused"}
        candidate_pin = PendingClosureStore(store_root).load(waiting.closure).pin
    gate = (
        PendingClosureGate(
            PendingClosureStore(store_root),
            validation=lab.validation(),
            host=lab.host(database),
            active=lab.compatibility(version),
            row_revisions=_row_revisions,
        )
        if closure
        else None
    )

    def before_resume_unit() -> None:
        if revoke_before_commit:
            authority = AuthorityStore(database.parent / "authority.sqlite3")
            authority.revoke_permission(
                SUBJECT,
                TENANT,
                "write",
                wiring.ORDER_KEY.identity,
                "status",
                SCOPE,
                actor="operator",
            )

    if payload.get("persist_replay_pin"):
        from examples.evolution_pending.replay_pin import PinnedResumeSQLiteProvider

        if candidate_pin is None:
            return {"status": "refused"}
        resume_provider = PinnedResumeSQLiteProvider(
            lab.provider(database), candidate_pin, before_resume_unit
        )
    elif revoke_before_commit:
        resume_provider = _ResumeSQLiteProviderHook(lab.provider(database), before_resume_unit)
    else:
        resume_provider = ResumeSQLiteProvider(lab.provider(database))
    toolset, _resume, grants, _provider, _authority, _registry, _ticket = _open_requester(
        database, closure_gate=gate, resume_provider_override=resume_provider
    )
    reply = _dispatch(toolset, grants, RESUME_TOOL_NAME, {"execution_id": execution_id})
    toolset.close()
    if reply.is_error:
        return {"status": "refused"}
    return _body(reply)


def _canary(database: Path) -> str | None:
    provider = lab.provider(database)
    principal = wiring.alice()
    order_key = _order_key(provider)
    page = query(
        provider=provider,
        principal=principal,
        grant=ReadGrant(
            principal.identity, order_key, principal.tenant, (SCOPE,), wiring.READ_ORDER
        ),
        from_=order_key,
        target=_order_type(provider),
        order=OrderBy("id"),
        limit=10,
    )
    order = next(row for row in page.rows if row.key == "PO-2")
    return cast(str | None, order.values["source_reference"])


def _compatibility_projection(database: Path) -> dict[str, object]:
    provider = SQLiteProvider(database, wiring.SESSION, evolution_lab.resources())
    principal = wiring.alice()
    page = consumer.find_orders(provider, principal, wiring.grants_for(principal))
    return {
        "keys": sorted(row.key for row in page.rows),
        "statuses": sorted(str(row.values["status"]) for row in page.rows),
    }


def _run(payload: dict[str, object]) -> dict[str, object]:
    case = str(payload["case"])
    if case == "canary":
        return {"status": "ok", "canary": _canary(Path(str(payload["database"])))}
    if case == "compatibility":
        return {
            "status": "ok",
            **_compatibility_projection(Path(str(payload["database"]))),
        }
    if case in {"wait", "replay"}:
        return _wait(payload, seal=case == "wait")
    if case == "wait_unsealed":
        return _wait(payload, seal=False)
    if case == "wait_interrupted":
        return _wait(
            payload, seal=True, interrupted_after=int(cast(int, payload["interrupt_after"]))
        )
    if case == "resume":
        return _resume(payload)
    if case == "resume_revoked":
        return _resume(payload, revoke_before_commit=True)
    if case == "resume_without_gate":
        return _resume(payload, closure=False)
    raise AssertionError(f"unknown pending closure case {case!r}")


def main() -> None:
    payload = cast(dict[str, object], json.load(sys.stdin))
    try:
        result = _run(payload)
        if payload.get("record_runtime"):
            result["python_prefix"] = str(Path(sys.prefix).resolve())
            result["codology_origin"] = str(Path(codology_file).resolve())
        print(json.dumps(result, sort_keys=True))
    except BaseException as error:
        print(json.dumps({"status": "error", "error": f"{type(error).__name__}: {error}"}))
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()
