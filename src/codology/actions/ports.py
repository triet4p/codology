"""Core-owned ports for physical transactions and guarded writes."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol, cast

from codology.actions.binding import SessionPlan

if TYPE_CHECKING:
    from codology.actions.ledger import LedgerEntry, RequestScope
    from codology.read.query import QueryRow, ReadGrant, VersionedRef

SetOp = Literal["set", "add"]
CompareOp = Literal["==", "!=", ">", ">=", "<", "<="]

_COMPARE_OPS = frozenset({"==", "!=", ">", ">=", "<", "<="})
_SET_OPS = frozenset({"set", "add"})


def _require_text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string.")
    return value


@dataclass(frozen=True, slots=True)
class Assignment:
    """One column change: ``set`` to a value or ``add`` a signed delta."""

    column: str
    op: SetOp
    value: object

    def __post_init__(self) -> None:
        _require_text(self.column, "Assignment.column")
        if self.op not in _SET_OPS:
            raise ValueError(f"unsupported assignment operator {self.op!r}.")


@dataclass(frozen=True, slots=True)
class Condition:
    """One predicate checked atomically with the write it guards."""

    column: str
    op: CompareOp
    value: object

    def __post_init__(self) -> None:
        _require_text(self.column, "Condition.column")
        if self.op not in _COMPARE_OPS:
            raise ValueError(f"unsupported comparison operator {self.op!r}.")


@dataclass(frozen=True, slots=True)
class GuardedWrite:
    """One conditional mutation: apply it entirely or change nothing.

    ``tenant`` and ``scopes`` are the authorized scope carried by the read that
    issued the row. They belong to the ``UPDATE`` predicate beside the key,
    expected revision and business guards, so a caller cannot reach another
    tenant's or scope's row by relying on a filtered read alone. A write without
    them is refused by the adapter, never applied unscoped.
    """

    resource: str
    key: str
    expected_version: int
    changes: tuple[Assignment, ...]
    conditions: tuple[Condition, ...] = ()
    tenant: str | None = None
    scopes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _require_text(self.resource, "GuardedWrite.resource")
        _require_text(self.key, "GuardedWrite.key")
        expected_version = cast(object, self.expected_version)
        if isinstance(expected_version, bool) or not isinstance(expected_version, int):
            raise TypeError("GuardedWrite.expected_version must be an integer.")
        if self.expected_version < 0:
            raise ValueError("GuardedWrite.expected_version cannot be negative.")
        changes = tuple(self.changes)
        if not changes:
            raise ValueError("a guarded write needs at least one assignment.")
        tenant = self.tenant
        if tenant is not None:
            _require_text(tenant, "GuardedWrite.tenant")
        scopes = tuple(self.scopes)
        for scope in scopes:
            _require_text(scope, "GuardedWrite.scopes entry")
        if (tenant is None) != (not scopes):
            raise ValueError("a guarded write needs the authorized tenant and its scopes together.")
        object.__setattr__(self, "changes", changes)
        object.__setattr__(self, "conditions", tuple(self.conditions))
        object.__setattr__(self, "scopes", scopes)


@dataclass(frozen=True, slots=True)
class GuardedCreate:
    """One conditional creation: insert the whole row or change nothing.

    A create has no prior row to condition on, so its guard is the row's
    absence itself: the provider inserts at version 1 under the authorized
    ``tenant`` and ``scopes`` beside the key, and a row already holding that
    key, or any database constraint rejection, refuses the write. ``values``
    are complete ``set`` assignments for the new row; ``scopes[0]`` names the
    scope of the inserted row. Without tenant and scopes together a create
    is refused by the adapter, never applied unscoped.
    """

    resource: str
    key: str
    values: tuple[Assignment, ...]
    tenant: str | None = None
    scopes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _require_text(self.resource, "GuardedCreate.resource")
        _require_text(self.key, "GuardedCreate.key")
        values = tuple(self.values)
        if not values:
            raise ValueError("a guarded create needs at least one value assignment.")
        seen: set[str] = set()
        for assignment in values:
            if assignment.op != "set":
                raise ValueError("a guarded create accepts only 'set' assignments.")
            if assignment.column in seen:
                raise ValueError(f"column {assignment.column!r} is assigned twice.")
            seen.add(assignment.column)
        tenant = self.tenant
        if tenant is not None:
            _require_text(tenant, "GuardedCreate.tenant")
        scopes = tuple(self.scopes)
        for scope in scopes:
            _require_text(scope, "GuardedCreate.scopes entry")
        if (tenant is None) != (not scopes):
            raise ValueError(
                "a guarded create needs the authorized tenant and its scopes together."
            )
        object.__setattr__(self, "values", values)
        object.__setattr__(self, "scopes", scopes)


@dataclass(frozen=True, slots=True)
class FreshnessGuard:
    """One read dependency rechecked inside the committing transaction.

    The guard names the exact row a handler decision depended on: its key,
    the revision observed at resolution, the authorized tenant and scopes,
    and the mapped values carrying the decision. A unit that cannot prove
    the row still matches refuses the whole commit; nothing is applied
    beside a stale decision.
    """

    resource: str
    key: str
    expected_version: int
    conditions: tuple[Condition, ...] = ()
    tenant: str | None = None
    scopes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _require_text(self.resource, "FreshnessGuard.resource")
        _require_text(self.key, "FreshnessGuard.key")
        expected_version = cast(object, self.expected_version)
        if isinstance(expected_version, bool) or not isinstance(expected_version, int):
            raise TypeError("FreshnessGuard.expected_version must be an integer.")
        if self.expected_version < 0:
            raise ValueError("FreshnessGuard.expected_version cannot be negative.")
        tenant = self.tenant
        if tenant is not None:
            _require_text(tenant, "FreshnessGuard.tenant")
        scopes = tuple(self.scopes)
        for scope in scopes:
            _require_text(scope, "FreshnessGuard.scopes entry")
        if (tenant is None) != (not scopes):
            raise ValueError(
                "a freshness guard needs the authorized tenant and its scopes together."
            )
        object.__setattr__(self, "conditions", tuple(self.conditions))
        object.__setattr__(self, "scopes", scopes)


@dataclass(frozen=True, slots=True)
class ApplyResult:
    """Observable outcome of one accepted write inside a transaction."""

    resource: str
    key: str
    rowcount: int
    transaction: str


class StalePlan(Exception):
    """A guarded write matched no row, so no value was overwritten."""

    def __init__(
        self,
        resource: str,
        key: str,
        expected_version: int,
        rowcount: int,
        transaction: str,
    ) -> None:
        super().__init__(
            f"stale plan: guarded write to {resource!r} key {key!r} at version "
            f"{expected_version} matched {rowcount} row(s) in transaction {transaction}; "
            "re-read and recompute."
        )
        self.resource = resource
        self.key = key
        self.expected_version = expected_version
        self.rowcount = rowcount
        self.transaction = transaction


class TransactionUnavailable(Exception):
    """The bound transaction could not be opened or used before a commit attempt.

    Raised when the physical session is missing, locked by another writer, or
    otherwise unable to take the work. No commit was attempted, so nothing can
    have become durable through this unit.
    """


class CommitOutcomeUnknown(Exception):
    """A commit was attempted but did not report a definite outcome.

    The writes may or may not be durable. A caller must reconcile instead of
    assuming a rollback or retrying blindly.
    """


class SessionMismatch(TransactionUnavailable):
    """A bound plan names a physical session the provider did not open."""


class UnitOfWork(Protocol):
    """One open transaction, owned by the engine until it commits or rolls back."""

    @property
    def transaction(self) -> str:
        """Opaque identity of the physical transaction."""
        ...

    def apply(self, write: GuardedWrite) -> ApplyResult:
        """Apply one guarded write on this transaction's session."""
        ...

    def commit(self) -> None:
        """Make every applied write durable in one commit."""
        ...

    def rollback(self) -> None:
        """Discard every applied write."""
        ...

    def close(self) -> None:
        """Release the session; never writes after this."""
        ...


class GuardCheckingUnitOfWork(Protocol):
    """A unit that can recheck freshness guards on its own transaction.

    Adapters implementing this port prove, on the connection that will
    commit, that each guarded row still matches the key, revision, tenant,
    scopes and values the handler decision observed. A unit without this
    port cannot enlist a guard in its transaction: any commit carrying
    guards through it refuses outright, because a freshness claim made
    outside the committing transaction is never proof.
    """

    def check_guard(self, guard: FreshnessGuard) -> None:
        """Raise `StalePlan` when the guarded row no longer matches."""
        ...


class CreatingUnitOfWork(Protocol):
    """A unit that can insert one guarded new row on its own transaction.

    Adapters implementing this port insert the row at its initial revision
    under the create's authorized tenant and scope, on the same connection
    that will commit the ledger entry beside it. A unit without this port
    cannot enlist a create in its transaction: any commit carrying creates
    through it refuses outright and rolls back, because a row written
    outside the committing transaction is never part of the guarded commit.
    """

    def create(self, create: GuardedCreate) -> ApplyResult:
        """Insert one new row; raise when its key or a constraint refuses it."""
        ...


class TransactionProvider(Protocol):
    """Opens the enlisted physical transaction named by a bound session plan."""

    def begin(self, plan: SessionPlan) -> UnitOfWork:
        """Open one transaction on the plan's session."""
        ...


class ResourceSpec(Protocol):
    """The mapped columns an engine needs to check a registration."""

    @property
    def columns(self) -> tuple[str, ...]: ...


class ReadEngineProvider(Protocol):
    """Read-port resolution only: the surface planning a preview may use.

    A preview receives exactly this port — mapped resources and scoped
    resolution — so it structurally cannot open a writer transaction, claim
    a ledger key, or reach a transport adapter. The full engine provider
    below satisfies it by structure.
    """

    @property
    def resources(self) -> Mapping[str, ResourceSpec]: ...

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None: ...


class ScopedEngineProvider(ReadEngineProvider, Protocol):
    """Read-port resolution plus the bound transaction port, owned by an adapter."""

    def begin(self, plan: SessionPlan) -> UnitOfWork: ...

    def lookup(self, scope: RequestScope, request_key: str) -> LedgerEntry | None: ...
