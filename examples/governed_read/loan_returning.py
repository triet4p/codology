"""Host-owned ``ReturnLoan`` invoke gate for the exact Library ``Loan``.

This module is the trusted host side of the concrete ``ReturnLoan`` Action:
it never builds a mutation plan of its own. Every return goes through the
engine invoke gate on the scoped unit of work, so the guarded business
write, the checked revision bump and the scoped request-ledger entry commit
together or not at all. The host contributes only what the engine cannot
decide alone:

- live authority, rechecked through the principal boundary before invoke,
  at mutation registration, and again on the exact guarded plan immediately
  before physical commit — the invoke permission, the single declared read
  grant on ``Loan``, and the one field-write claim of the actual write
  (``status``);
- the sealed write-binding proof for the ``Loan`` links, rechecked against
  the live provider at call time and again before commit, so schema or
  mapping drift after issuance refuses instead of writing through a stale
  binding;
- the exact active lifecycle of the ``Loan`` row in the host key registry,
  rechecked at the same phases, so a retired or unknown ``Loan`` never
  returns; and
- the logical-to-physical field codec derived from the proven layout, so
  the handler speaks logical ``status`` while the guarded statement lands on
  the proven physical column of either layout.

Only ``Loan`` is read or written. The referenced ``Book`` and ``Member`` are
history: their rows, lifecycle records and foreign keys are never read,
required active, or touched, so a retired ``Book`` does not block a return
and the returned loan stays an active part of the typed set.

Engine outcomes are returned as the engine's own ``ActionResult``; a refusal
raised before the engine runs (authority, proof, lifecycle, malformed refs)
is one uniform :class:`LoanReturnRefused` that discloses nothing. A refusal
at any phase leaves business rows, the request ledger and the outbox
unchanged. A denied invoke or read registration decision additionally records
one best-effort ``DENIED`` audit attempt (fresh system correlation); the audit
table is not a business row and never turns a refusal into a write.
"""

import uuid
from typing import NoReturn, cast

from codology.actions.audit import (
    AuditSinkUnavailable,
    new_audit_fact,
    record_attempt_fact,
    record_denied_attempt,
)
from codology.actions.binding import (
    Capability,
    Deployment,
    Enlistment,
    Provider,
    bind_action,
)
from codology.actions.engine import ScopedEngineProvider, invoke
from codology.actions.ports import GuardedCreate, GuardedWrite
from codology.actions.results import ActionResult
from codology.adapters.sqlite.audit import SqliteAuditRecorder
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.sqlite.typed_provider import TypedProvider
from codology.adapters.value_codec import (
    CODEC_REVISION,
    FieldCodec,
    LogicalType,
    StorageProfile,
    ValueCodec,
)
from codology.host.authority.keys import HostKeyRegistry
from codology.host.authority.policy import (
    OperationTarget,
    PermissionClaim,
    PolicyRefused,
)
from codology.host.authority.principal import BoundaryRefused, PrincipalBoundary
from codology.host.authority.session import HostSession, SessionGrantSet, SessionRefused
from codology.model.linking import LinkedDeclarations
from codology.model.snapshot import DefinitionKey, snapshot
from codology.read.query import Principal, ReadGrant, VersionedRef, is_issued_ref
from examples.governed_read.loan_lending import ensure_lend_tables
from examples.governed_read.loan_link_mapping import (
    LoanLinkBindingRefused,
    LoanLinkLayout,
    LoanLinkWriteProof,
)
from examples.governed_read.model import LOAN, RETURN, RETURN_PERMISSION

#: The host operation the invoke claim is decided under.
RETURN_OPERATION = "invoke"
#: The grant action naming the return capability on the Action definition.
RETURN_ACTION = "return"
#: The logical ``Loan`` field the state transition writes.
RETURN_STATUS_FIELD = "status"
#: The write-operation field claims the guarded plan must carry, per field.
RETURN_WRITE_FIELDS = (RETURN_STATUS_FIELD,)

_PROVIDER_NAME = "guide-library-db"
_REFUSAL = "loan return was refused."


class LoanReturnRefused(Exception):
    """A uniform, value-free refusal raised before the engine runs."""

    def __init__(self) -> None:
        super().__init__(_REFUSAL)


def _refuse() -> NoReturn:
    raise LoanReturnRefused()


def _text_field(name: str, *, required: bool, nullable: bool) -> FieldCodec:
    return FieldCodec(
        name,
        LogicalType.TEXT,
        lambda value: type(value) is str,
        required,
        nullable,
    )


def _loan_codec(layout: LoanLinkLayout) -> ValueCodec:
    """The logical ``Loan`` codec derived from the proven layout.

    Every physical spelling comes from the layout record the write proof
    sealed; nothing is inferred from a logical name, so the same handler
    runs on the standard and the remapped layout unchanged. No codec is
    built for ``Book`` or ``Member``: the action neither reads nor writes
    them, and their references stay in the row as stored history.
    """
    loan_layout = layout.loan
    return ValueCodec(
        LOAN,
        CODEC_REVISION,
        StorageProfile.SQLITE,
        loan_layout.table,
        {
            "label": _text_field("label", required=True, nullable=False),
            "status": _text_field("status", required=True, nullable=False),
            "book": _text_field("book", required=False, nullable=True),
            "member": _text_field("member", required=True, nullable=False),
        },
        {
            "label": loan_layout.label_column,
            "status": loan_layout.status_column,
            "book": loan_layout.title_column,
            "member": loan_layout.owner_column,
        },
    )


def _checked_ref(value: object, definition: DefinitionKey) -> VersionedRef[object]:
    if not is_issued_ref(value):
        _refuse()
    ref = cast(VersionedRef[object], value)
    if ref.definition != definition:
        _refuse()
    return ref


def _decide(
    boundary: PrincipalBoundary,
    ticket: HostSession,
    *,
    child: str,
    channel: str,
    grants: SessionGrantSet,
    target: OperationTarget,
) -> tuple[Principal, ReadGrant, str]:
    try:
        decision = boundary.decide(
            ticket,
            child=child,
            channel=channel,
            target=target,
            declared={},
            grants=grants,
        )
    except (BoundaryRefused, PolicyRefused, SessionRefused, TypeError, ValueError):
        _refuse()
    authority = decision.authority
    if authority.principal.tenant != decision.tenant or set(authority.scopes) != set(target.scopes):
        _refuse()
    return authority.principal, authority.read_grant, authority.revision


def return_loan(
    *,
    boundary: PrincipalBoundary,
    ticket: HostSession,
    child: str,
    channel: str,
    grants: SessionGrantSet,
    linked: LinkedDeclarations,
    provider: SQLiteProvider,
    registry: HostKeyRegistry,
    proof: LoanLinkWriteProof,
    loan_ref: object,
    request_key: object,
    scopes: tuple[str, ...],
) -> ActionResult:
    """Return one exact active lent ``Loan``, keeping its history.

    The ref must be an issued ref of the exact ``Loan`` definition
    (freshness is the engine's checked-revision gate, not this function's);
    tenant and scopes come from live boundary decisions for the invoke, the
    single declared ``Loan`` read and — at registration and again before
    commit — the actual field write. The sealed link proof and the loan
    row's active registry record are rechecked at those same phases. No
    ``Book`` or ``Member`` authority, lifecycle record or row is consulted.
    Any host-gate refusal raises :class:`LoanReturnRefused` before the
    engine runs; engine outcomes (committed, business-rejected, stale,
    denied) are returned unchanged, and every refusal leaves business
    state, ledger and outbox untouched.
    """
    if not isinstance(cast(object, boundary), PrincipalBoundary):
        _refuse()
    if not isinstance(cast(object, grants), SessionGrantSet):
        _refuse()
    if type(provider) is not SQLiteProvider or type(registry) is not HostKeyRegistry:
        _refuse()
    if type(proof) is not LoanLinkWriteProof or not isinstance(
        cast(object, linked), LinkedDeclarations
    ):
        _refuse()
    if (
        type(request_key) is not str
        or not request_key
        or len(request_key) > 128
        or request_key != request_key.strip()
    ):
        _refuse()
    checked_scopes = tuple(scopes)
    if (
        not checked_scopes
        or len(set(checked_scopes)) != len(checked_scopes)
        or any(
            type(scope) is not str or not scope or scope != scope.strip()
            for scope in checked_scopes
        )
    ):
        _refuse()
    loan = _checked_ref(loan_ref, LOAN)
    try:
        proof.require_permits(provider)
    except LoanLinkBindingRefused:
        _refuse()
    try:
        audit_recorder = SqliteAuditRecorder(
            provider.database, provider.business_audit_table, provider.timeout
        )
    except AuditSinkUnavailable:
        _refuse()
    try:
        ensure_lend_tables(
            provider.database,
            ledger_table=provider.ledger_table,
            outbox_table=provider.outbox_table,
        )
        typed = TypedProvider(provider, (_loan_codec(proof.layout),), database=provider.database)
        bound = bind_action(
            snapshot(linked),
            Deployment(
                providers=(
                    Provider(
                        _PROVIDER_NAME,
                        "sqlite",
                        frozenset({Capability.ATOMIC_TRANSACTION}),
                    ),
                ),
                enlistments=(Enlistment(LOAN.identity, _PROVIDER_NAME, provider.session),),
            ),
            RETURN,
        )
    except LoanReturnRefused:
        raise
    except Exception:
        _refuse()

    invoke_target = OperationTarget(
        operation=RETURN_OPERATION,
        definition=RETURN,
        claims=(PermissionClaim(RETURN.identity, RETURN_ACTION, RETURN_PERMISSION),),
        scopes=checked_scopes,
    )
    read_target = OperationTarget(
        operation="query",
        definition=LOAN,
        claims=(PermissionClaim(LOAN.identity, "read", f"{LOAN.identity}.read"),),
        scopes=checked_scopes,
    )
    write_claims = {
        field: PermissionClaim(
            LOAN.identity,
            field,
            f"{LOAN.identity}.write_{field}",
        )
        for field in RETURN_WRITE_FIELDS
    }

    def decide_fresh(target: OperationTarget) -> tuple[Principal, ReadGrant, str]:
        return _decide(
            boundary,
            ticket,
            child=child,
            channel=channel,
            grants=grants,
            target=target,
        )

    def authorize_fields(fields: frozenset[str]) -> None:
        if not fields or not fields <= set(RETURN_WRITE_FIELDS):
            raise PermissionError("field write denied.")
        for field in sorted(fields):
            decide_fresh(
                OperationTarget(
                    operation="write",
                    definition=LOAN,
                    claims=(write_claims[field],),
                    scopes=checked_scopes,
                )
            )

    def _decide_registration(
        target: OperationTarget, *, actor_ref: str, tenant_id: str, policy_revision: str
    ) -> tuple[Principal, ReadGrant, str]:
        try:
            return decide_fresh(target)
        except LoanReturnRefused:
            record_denied_attempt(
                audit_recorder,
                actor_ref=actor_ref,
                tenant_id=tenant_id,
                scopes=checked_scopes,
                operation_kind="action_invoke",
                definition=RETURN,
                policy_revision=policy_revision,
            )
            raise

    invoke_principal, _, invoke_revision = _decide_registration(
        invoke_target, actor_ref=grants.subject, tenant_id=grants.tenant, policy_revision=""
    )
    tenant = invoke_principal.tenant
    permissions = set(invoke_principal.permissions)
    principal, grant, _ = _decide_registration(
        read_target,
        actor_ref=invoke_principal.identity,
        tenant_id=tenant,
        policy_revision=invoke_revision,
    )
    permissions.update(principal.permissions)
    if (
        grant.definition != LOAN
        or grant.tenant != tenant
        or set(grant.scopes) != set(checked_scopes)
    ):
        _refuse()
    read_grant = grant
    if not registry.permits(LOAN, tenant, loan.key):
        record_attempt_fact(
            audit_recorder,
            new_audit_fact(
                actor_ref=invoke_principal.identity,
                tenant_id=tenant,
                scopes=checked_scopes,
                operation_kind="action_invoke",
                definition=RETURN,
                decision_class="DENIED",
                outcome_class="DENIED",
                correlation_id=uuid.uuid4().hex,
                policy_revision=invoke_revision,
            ),
        )
        _refuse()
    principal = Principal(invoke_principal.identity, tenant, frozenset(permissions))

    def write_authorizer(definition: DefinitionKey, fields: frozenset[str]) -> None:
        if definition != LOAN:
            raise PermissionError("field write denied.")
        try:
            authorize_fields(fields)
        except LoanReturnRefused:
            raise PermissionError("field write denied.") from None

    def authorize_plan(
        writes: tuple[GuardedWrite, ...], creates: tuple[GuardedCreate, ...]
    ) -> None:
        try:
            if creates or len(writes) != 1:
                raise PermissionError("field write denied.")
            write = writes[0]
            fields = {assignment.column for assignment in write.changes}
            if (
                write.resource != LOAN.identity
                or write.key != loan.key
                or write.expected_version != loan.instance_version
                or write.tenant != tenant
                or set(write.scopes) != set(checked_scopes)
                or not fields
                or not fields <= set(RETURN_WRITE_FIELDS)
            ):
                raise PermissionError("field write denied.")
            refreshed, _, _ = decide_fresh(invoke_target)
            if refreshed.identity != principal.identity or refreshed.tenant != tenant:
                raise PermissionError("field write denied.")
            decide_fresh(read_target)
            authorize_fields(frozenset(fields))
            proof.require_permits(provider)
            if not registry.permits(LOAN, tenant, loan.key):
                raise PermissionError("field write denied.")
        except LoanLinkBindingRefused:
            raise PermissionError("field write denied.") from None
        except LoanReturnRefused:
            raise PermissionError("field write denied.") from None

    return invoke(
        linked=linked,
        action=RETURN,
        bound=bound,
        provider=cast(ScopedEngineProvider, typed),
        principal=principal,
        grants={LOAN: read_grant},
        parameters={"loan": loan_ref},
        request_key=request_key,
        write_authorizer=write_authorizer,
        authorize_plan=authorize_plan,
        audit=audit_recorder,
        policy_revision=invoke_revision,
    )


__all__ = [
    "RETURN_ACTION",
    "RETURN_OPERATION",
    "RETURN_STATUS_FIELD",
    "RETURN_WRITE_FIELDS",
    "LoanReturnRefused",
    "return_loan",
]
