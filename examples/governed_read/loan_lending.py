"""Host-owned ``LendBook`` invoke gate for the exact Library ``Loan``.

This module is the trusted host side of the concrete ``LendBook`` Action: it
never builds a mutation plan of its own. Every lending goes through the
engine invoke gate on the scoped unit of work, so the guarded business
write, the checked revision bump and the scoped request-ledger entry commit
together or not at all. The host contributes only what the engine cannot
decide alone:

- live authority, rechecked through the principal boundary before invoke,
  at mutation registration, and again on the exact guarded plan immediately
  before physical commit — the invoke permission, one read grant per
  declared dependency, and one field/link write claim per actual field
  (``status`` for the state field, ``book`` for the link edge);
- the sealed write-binding proof for both ``Loan`` links, rechecked against
  the live provider at call time and again before commit, so schema or
  mapping drift after issuance refuses instead of writing through a stale
  binding;
- the exact active lifecycle of both rows in the host key registry,
  rechecked at the same phases, so a retired or unknown ``Loan`` or ``Book``
  never lends; and
- the logical-to-physical field codecs derived from the proven layout, so
  the handler speaks logical ``status``/``book`` fields while the guarded
  statement lands on the proven physical columns of either layout.

Engine outcomes are returned as the engine's own ``ActionResult``; a refusal
raised before the engine runs (authority, proof, lifecycle, malformed refs)
is one uniform :class:`LoanLendRefused` that discloses nothing. A refusal at
any phase leaves business rows, the request ledger and the outbox unchanged.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import NoReturn, cast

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
from examples.governed_read.loan_link_mapping import (
    LoanLinkBindingRefused,
    LoanLinkLayout,
    LoanLinkWriteProof,
)
from examples.governed_read.model import BOOK, LEND, LEND_PERMISSION, LOAN, MEMBER

#: The host operation the invoke claim is decided under.
LEND_OPERATION = "invoke"
#: The grant action naming the lend capability on the Action definition.
LEND_ACTION = "lend"
#: The logical ``Loan`` field the state transition writes.
LEND_STATUS_FIELD = "status"
#: The logical ``Loan`` link edge the transition writes.
LEND_BOOK_FIELD = "book"
#: The write-operation field claims the guarded plan must carry, per field.
LEND_WRITE_FIELDS = (LEND_STATUS_FIELD, LEND_BOOK_FIELD)

_PROVIDER_NAME = "guide-library-db"
_REFUSAL = "loan lending was refused."


class LoanLendRefused(Exception):
    """A uniform, value-free refusal raised before the engine runs."""

    def __init__(self) -> None:
        super().__init__(_REFUSAL)


def _refuse() -> NoReturn:
    raise LoanLendRefused()


def _text_field(name: str, *, required: bool, nullable: bool) -> FieldCodec:
    return FieldCodec(
        name,
        LogicalType.TEXT,
        lambda value: type(value) is str,
        required,
        nullable,
    )


def _loan_codecs(layout: LoanLinkLayout) -> tuple[ValueCodec, ...]:
    """Logical codecs for ``Loan``/``Book`` derived from the proven layout.

    Every physical spelling comes from the layout record the write proof
    sealed; nothing is inferred from a logical name, so the same handler
    runs on the standard and the remapped layout unchanged.
    """
    loan_layout = layout.loan
    loan = ValueCodec(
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
    book = ValueCodec(
        BOOK,
        CODEC_REVISION,
        StorageProfile.SQLITE,
        layout.book_table,
        {
            "label": _text_field("label", required=True, nullable=False),
            "rank": FieldCodec(
                "rank",
                LogicalType.INTEGER,
                lambda value: type(value) is int,
                True,
                False,
            ),
        },
        {
            "label": layout.book_label_column,
            "rank": layout.book_rank_column,
        },
    )
    return (loan, book)


def ensure_lend_tables(
    database: Path,
    *,
    ledger_table: str = "request_ledger",
    outbox_table: str = "outbox",
) -> None:
    """Create the host ledger/outbox tables the scoped UoW commits beside.

    Host-owned DDL only, idempotent, with the exact columns the SQLite
    provider's ledger and outbox statements name. Creating the tables
    writes no business row, ledger entry or outbox intent.
    """
    with closing(sqlite3.connect(database)) as connection:
        connection.execute(
            f'CREATE TABLE IF NOT EXISTS "{ledger_table}" ('
            "tenant TEXT NOT NULL, principal TEXT NOT NULL, action TEXT NOT NULL, "
            "request_key TEXT NOT NULL, intent_fingerprint TEXT NOT NULL, "
            "execution_id TEXT NOT NULL, action_version TEXT NOT NULL, "
            "status TEXT NOT NULL, payload TEXT NOT NULL, "
            "PRIMARY KEY (tenant, principal, action, request_key))"
        )
        connection.execute(
            f'CREATE TABLE IF NOT EXISTS "{outbox_table}" ('
            "id TEXT PRIMARY KEY, dedup_id TEXT NOT NULL, "
            "payload TEXT NOT NULL, status TEXT NOT NULL)"
        )
        connection.commit()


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
) -> tuple[Principal, ReadGrant]:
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
    return authority.principal, authority.read_grant


def lend_loan_book(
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
    book_ref: object,
    request_key: object,
    scopes: tuple[str, ...],
) -> ActionResult:
    """Lend one exact active ``Book`` on one exact draft ``Loan``.

    The refs must be issued refs of the exact ``Loan``/``Book`` definitions
    (freshness is the engine's checked-revision gate, not this function's);
    tenant and scopes come from live boundary decisions for the invoke,
    every declared read and — at registration and again before commit —
    each actual field write. The sealed link proof and both rows' active
    registry records are rechecked at those same phases. Any host-gate
    refusal raises :class:`LoanLendRefused` before the engine runs; engine
    outcomes (committed, business-rejected, stale, denied) are returned
    unchanged, and every refusal leaves business state, ledger and outbox
    untouched.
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
    book = _checked_ref(book_ref, BOOK)
    try:
        proof.require_permits(provider)
    except LoanLinkBindingRefused:
        _refuse()
    try:
        ensure_lend_tables(
            provider.database,
            ledger_table=provider.ledger_table,
            outbox_table=provider.outbox_table,
        )
        typed = TypedProvider(provider, _loan_codecs(proof.layout), database=provider.database)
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
            LEND,
        )
    except LoanLendRefused:
        raise
    except Exception:
        _refuse()

    invoke_target = OperationTarget(
        operation=LEND_OPERATION,
        definition=LEND,
        claims=(PermissionClaim(LEND.identity, LEND_ACTION, LEND_PERMISSION),),
        scopes=checked_scopes,
    )
    read_targets = {
        MEMBER: OperationTarget(
            operation="query",
            definition=MEMBER,
            claims=(PermissionClaim(MEMBER.identity, "read", f"{MEMBER.identity}.read"),),
            scopes=checked_scopes,
        ),
        LOAN: OperationTarget(
            operation="query",
            definition=LOAN,
            claims=(PermissionClaim(LOAN.identity, "read", f"{LOAN.identity}.read"),),
            scopes=checked_scopes,
        ),
        BOOK: OperationTarget(
            operation="query",
            definition=BOOK,
            claims=(PermissionClaim(BOOK.identity, "read", f"{BOOK.identity}.read"),),
            scopes=checked_scopes,
        ),
    }
    write_claims = {
        field: PermissionClaim(
            LOAN.identity,
            field,
            f"{LOAN.identity}.write_{field}",
        )
        for field in LEND_WRITE_FIELDS
    }

    def decide_fresh(target: OperationTarget) -> tuple[Principal, ReadGrant]:
        return _decide(
            boundary,
            ticket,
            child=child,
            channel=channel,
            grants=grants,
            target=target,
        )

    def authorize_fields(fields: frozenset[str]) -> None:
        if not fields or not fields <= set(LEND_WRITE_FIELDS):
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

    invoke_principal, _ = decide_fresh(invoke_target)
    tenant = invoke_principal.tenant
    permissions = set(invoke_principal.permissions)
    read_grants: dict[DefinitionKey, ReadGrant] = {}
    for definition, target in read_targets.items():
        principal, grant = decide_fresh(target)
        permissions.update(principal.permissions)
        if (
            grant.definition != definition
            or grant.tenant != tenant
            or set(grant.scopes) != set(checked_scopes)
        ):
            _refuse()
        read_grants[definition] = grant
    if not registry.permits(LOAN, tenant, loan.key) or not registry.permits(BOOK, tenant, book.key):
        _refuse()
    principal = Principal(invoke_principal.identity, tenant, frozenset(permissions))

    def write_authorizer(definition: DefinitionKey, fields: frozenset[str]) -> None:
        if definition != LOAN:
            raise PermissionError("field write denied.")
        try:
            authorize_fields(fields)
        except LoanLendRefused:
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
                or not fields <= set(LEND_WRITE_FIELDS)
            ):
                raise PermissionError("field write denied.")
            refreshed, _ = decide_fresh(invoke_target)
            if refreshed.identity != principal.identity or refreshed.tenant != tenant:
                raise PermissionError("field write denied.")
            for target in read_targets.values():
                decide_fresh(target)
            authorize_fields(frozenset(fields))
            proof.require_permits(provider)
            if not registry.permits(LOAN, tenant, loan.key) or not registry.permits(
                BOOK, tenant, book.key
            ):
                raise PermissionError("field write denied.")
        except LoanLinkBindingRefused:
            raise PermissionError("field write denied.") from None
        except LoanLendRefused:
            raise PermissionError("field write denied.") from None

    return invoke(
        linked=linked,
        action=LEND,
        bound=bound,
        provider=cast(ScopedEngineProvider, typed),
        principal=principal,
        grants=read_grants,
        parameters={"loan": loan_ref, "book": book_ref},
        request_key=request_key,
        write_authorizer=write_authorizer,
        authorize_plan=authorize_plan,
    )


__all__ = [
    "LEND_ACTION",
    "LEND_BOOK_FIELD",
    "LEND_OPERATION",
    "LEND_STATUS_FIELD",
    "LEND_WRITE_FIELDS",
    "LoanLendRefused",
    "ensure_lend_tables",
    "lend_loan_book",
]
