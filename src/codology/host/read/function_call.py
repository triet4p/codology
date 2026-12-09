"""Typed Function call gate: snapshot-pinned, permission-checked and read-only.

A consumer calls one exported Function at one exact published version. The
gate checks the published dependency closure and the declared invoke
permission before any handler runs, validates every argument and the returned
value with the host's pinned value contract, and exposes no write, Action,
approval, effect, ledger or provider port. A ref argument is accepted only when
it is an issued ref of the exact declared type and tenant. Errors and
provenance are static: they carry no values, keys, tenants or handler detail.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from types import MappingProxyType
from typing import cast

from codology.actions.audit import (
    AuditRecorder,
    AuditSinkUnavailable,
    new_audit_fact,
    record_attempt_fact,
)
from codology.actions.gate_support import ref_target
from codology.actions.ports import TransactionUnavailable
from codology.adapters.value_codec import FieldCodec, StorageProfile
from codology.declarations import Function, ObjectRef, ObjectType, Value
from codology.host.read.function_set_read import (
    FunctionPageContract,
    FunctionSetPage,
    FunctionSetReads,
    FunctionSetReadSession,
)
from codology.model.linking import LinkedDeclarations
from codology.model.snapshot import (
    DefinitionKey,
    Dependency,
    Snapshot,
    UnknownDefinition,
    definition_kind,
)
from codology.model.value_types import LogicalType
from codology.money import MinorMoney
from codology.read.function_read import (
    FunctionReadRejected,
    FunctionReads,
    FunctionReadSession,
)
from codology.read.link_traversal import LinkTraversalResult
from codology.read.query import (
    OrderBy,
    Principal,
    QueryPage,
    QueryPredicate,
    QueryRow,
    VersionedRef,
    is_issued_ref,
    issued_provenance,
)
from codology.read.schema import FieldValueRejected

FUNCTION_CALL_REVISION = 1

_DENIED = "the function call was refused by the read gate."
_NOT_FUNCTION = "the published definition is not an exported Function."
_UNAVAILABLE = "the function's published contract is not available."
_UNSUPPORTED = "the function declares a contract this call gate cannot honor."
_INPUT = "a function input does not match its declared typed contract."
_OUTPUT = "a function result does not match its declared typed contract."
_REF = "a function ref argument is not an issued ref of the declared type."
_HANDLER = "the function handler failed; no result was produced."
_CONTRACT = "the function value contract does not match the pinned definition."

_TYPE_TO_LOGICAL: Mapping[type[object], LogicalType] = {
    str: LogicalType.TEXT,
    int: LogicalType.INTEGER,
    bool: LogicalType.BOOLEAN,
    Decimal: LogicalType.DECIMAL,
    MinorMoney: LogicalType.MONEY,
    date: LogicalType.DATE,
    datetime: LogicalType.INSTANT,
    timedelta: LogicalType.DURATION,
}
_DEPENDENCY_KINDS: Mapping[str, frozenset[str]] = {
    "reads": frozenset({"ObjectType"}),
    "dependency": frozenset({"Composition"}),
    "result": frozenset({"ObjectType", "Value"}),
    "params.": frozenset({"ObjectType", "Value"}),
}


class FunctionCallDenied(PermissionError):
    """A call failed a closed gate; the message never discloses why."""


class FunctionUnavailable(ValueError):
    """The published revision cannot be called; no handler was attempted."""


class NotAFunction(FunctionUnavailable):
    """The exact published definition is not an exported Function."""


class FunctionContractError(ValueError):
    """The host's value contract does not fit the pinned Function revision."""


@dataclass(frozen=True, slots=True)
class BoundFunction:
    """One published, version-pinned Function and its checked dependency set."""

    function: DefinitionKey
    permission: str
    dependencies: tuple[DefinitionKey, ...]

    def __post_init__(self) -> None:
        if type(self.function) is not DefinitionKey:
            raise TypeError("a bound function needs a version-explicit DefinitionKey.")
        if not isinstance(cast(object, self.permission), str) or not self.permission:
            raise FunctionUnavailable(_UNAVAILABLE)
        object.__setattr__(self, "dependencies", tuple(self.dependencies))


@dataclass(frozen=True, slots=True)
class FunctionRefSpec:
    """The exact published ObjectType an issued ref argument must name."""

    target: DefinitionKey

    def __post_init__(self) -> None:
        if type(self.target) is not DefinitionKey:
            raise TypeError("a function ref contract needs a version-explicit target.")


FunctionValue = FieldCodec | FunctionRefSpec | FunctionPageContract


def bind_function(published: Snapshot, function: DefinitionKey) -> BoundFunction:
    """Check one exact Function revision and its dependencies in a snapshot.

    Nothing is inferred from an identity alone and no older or newer version
    is used as a fallback. A private definition, a missing dependency revision
    or a dependency this read-only gate cannot honor refuses the whole call.
    """
    if not isinstance(cast(object, published), Snapshot):
        raise TypeError("bind_function() expects the Snapshot produced by snapshot().")
    if type(function) is not DefinitionKey:
        raise TypeError("bind_function() expects a version-explicit DefinitionKey.")
    entry = published.lookup(function.identity, function.version)
    if entry.kind != "Function" or not entry.exported:
        raise NotAFunction(_NOT_FUNCTION)
    permission = entry.permission
    if not isinstance(permission, str) or not permission:
        raise FunctionUnavailable(_UNAVAILABLE)

    dependencies: set[DefinitionKey] = set()
    for dependency in entry.dependencies:
        dependencies.add(_published_dependency(published, dependency))
    return BoundFunction(function, permission, tuple(sorted(dependencies)))


def _published_dependency(published: Snapshot, dependency: Dependency) -> DefinitionKey:
    if not isinstance(cast(object, dependency), Dependency):
        raise FunctionUnavailable(_UNAVAILABLE)
    field = dependency.field
    if field.startswith("params."):
        allowed = _DEPENDENCY_KINDS["params."]
    else:
        allowed = _DEPENDENCY_KINDS.get(field)
    if allowed is None:
        raise FunctionUnavailable(_UNSUPPORTED)
    identity, version = dependency.target_identity, dependency.target_version
    if not isinstance(identity, str) or not identity or not isinstance(version, str) or not version:
        raise FunctionUnavailable(_UNAVAILABLE)
    try:
        target = published.lookup(identity, version)
    except UnknownDefinition:
        raise FunctionUnavailable(_UNAVAILABLE) from None
    if not target.exported or target.kind not in allowed:
        raise FunctionUnavailable(_UNSUPPORTED)
    return DefinitionKey(identity, version)


@dataclass(frozen=True, slots=True)
class FunctionContract:
    """Host-pinned logical value contracts for one exact Function revision."""

    definition: DefinitionKey
    revision: int
    storage: StorageProfile
    parameters: Mapping[str, FunctionValue]
    result: FunctionValue

    def __post_init__(self) -> None:
        if type(self.definition) is not DefinitionKey:
            raise TypeError("a function contract needs a version-explicit definition.")
        if type(self.revision) is not int or self.revision != FUNCTION_CALL_REVISION:
            raise FunctionContractError(_CONTRACT)
        if type(self.storage) is not StorageProfile:
            raise FunctionContractError(_CONTRACT)
        parameters = dict(self.parameters)
        for name, spec in parameters.items():
            if (
                not isinstance(cast(object, name), str)
                or not name
                or not isinstance(cast(object, spec), FunctionValue)
            ):
                raise FunctionContractError(_CONTRACT)
        if not isinstance(cast(object, self.result), FunctionValue):
            raise FunctionContractError(_CONTRACT)
        object.__setattr__(self, "parameters", MappingProxyType(parameters))


def bind_function_contract(
    linked: LinkedDeclarations,
    bound: BoundFunction,
    parameters: Mapping[str, FunctionValue],
    result: FunctionValue,
    *,
    storage: StorageProfile = StorageProfile.SQLITE,
) -> FunctionContract:
    """Bind D1 value codecs and ref specs to the pinned Function's own types."""
    if not isinstance(cast(object, linked), LinkedDeclarations):
        raise TypeError("bind_function_contract() expects the result of link().")
    if not isinstance(cast(object, bound), BoundFunction):
        raise TypeError("bind_function_contract() expects a BoundFunction.")
    if not isinstance(cast(object, parameters), Mapping):
        raise TypeError("function parameter contracts must be a mapping.")
    linked_entry = linked.definitions.get(bound.function.identity)
    if (
        linked_entry is None
        or linked_entry.definition.version != bound.function.version
        or definition_kind(linked_entry.definition.declaration) != "Function"
    ):
        raise FunctionContractError(_CONTRACT)
    declaration = cast(type[Function], linked_entry.definition.declaration)
    declared = tuple(declaration.properties)
    if tuple(parameters) != declared:
        raise FunctionContractError(_CONTRACT)

    checked: dict[str, FunctionValue] = {}
    for name in declared:
        checked[name] = _match_value(parameters[name], linked_entry.hints[name], bound.dependencies)
    result_hint = declaration.result
    if not isinstance(result_hint, type):
        raise FunctionContractError(_CONTRACT)
    checked_result = _match_value(
        result, cast(object, result_hint), bound.dependencies, is_result=True
    )
    return FunctionContract(
        bound.function, FUNCTION_CALL_REVISION, storage, checked, checked_result
    )


def _match_value(
    spec: FunctionValue,
    hint: object,
    dependencies: tuple[DefinitionKey, ...],
    *,
    is_result: bool = False,
) -> FunctionValue:
    if hint is FunctionSetPage:
        if not is_result or not isinstance(spec, FunctionPageContract):
            raise FunctionContractError(_CONTRACT)
        if spec.definition not in dependencies or not spec.members:
            raise FunctionContractError(_CONTRACT)
        return spec
    if isinstance(hint, type) and issubclass(hint, ObjectRef):
        if not isinstance(spec, FunctionRefSpec):
            raise FunctionContractError(_CONTRACT)
        try:
            target = ref_target(hint)
        except ValueError:
            raise FunctionContractError(_CONTRACT) from None
        if target != spec.target or target not in dependencies:
            raise FunctionContractError(_CONTRACT)
        return spec
    if isinstance(hint, type) and issubclass(hint, ObjectType):
        identity, version = getattr(hint, "identity", None), getattr(hint, "version", None)
        if (
            not isinstance(spec, FunctionRefSpec)
            or not isinstance(identity, str)
            or not identity
            or not isinstance(version, str)
            or not version
            or spec.target != DefinitionKey(identity, version)
            or spec.target not in dependencies
        ):
            raise FunctionContractError(_CONTRACT)
        return spec
    if not isinstance(spec, FieldCodec):
        raise FunctionContractError(_CONTRACT)
    expected = _TYPE_TO_LOGICAL.get(cast(type[object], hint)) if isinstance(hint, type) else None
    if is_result and isinstance(hint, type) and issubclass(hint, Value):
        expected = None  # the host binds a Value subclass to an explicit codec
    if expected is not None and spec.logical_type is not expected:
        raise FunctionContractError(_CONTRACT)
    return spec


@dataclass(frozen=True, slots=True)
class FunctionContext:
    """The only surface a Function handler sees; it exposes no write port.

    Query, issued-ref and Link-route reads run through the same governed gates
    as an ordinary consumer. Each target must be one of the Function's declared
    dependencies, and current field/edge authority is asked per operation. The
    session is host-supplied and never exposes its provider or connection.
    """

    principal: Principal
    dependencies: tuple[DefinitionKey, ...]
    _session: FunctionReadSession | None = field(default=None, repr=False, compare=False)
    _set_session: FunctionSetReadSession | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not isinstance(cast(object, self.principal), Principal):
            raise TypeError("a function context needs a Principal.")
        object.__setattr__(self, "dependencies", tuple(self.dependencies))

    def _reads(self) -> FunctionReadSession:
        if self._session is None:
            raise FunctionReadRejected()
        return self._session

    def query[T](
        self,
        target: type[T],
        *,
        order: OrderBy,
        predicate: QueryPredicate | None = None,
        cursor: str | None = None,
        limit: int = 20,
        count_requested: bool = False,
    ) -> QueryPage[T]:
        """Read one declared dependency through the public typed query gate."""
        return self._reads().query(
            target,
            order=order,
            predicate=predicate,
            cursor=cursor,
            limit=limit,
            count_requested=count_requested,
        )

    def resolve(self, ref: object) -> QueryRow[object] | None:
        """Resolve an issued ref of a declared dependency under live authority."""
        return self._reads().resolve(ref)

    def traverse[T](
        self,
        *,
        source: DefinitionKey,
        links: Sequence[str],
        target_type: type[T],
    ) -> LinkTraversalResult[T]:
        """Plan and execute a selected Link route over declared dependencies."""
        return self._reads().traverse(source=source, links=links, target_type=target_type)

    def read_set(self, request: object) -> FunctionSetPage:
        """Read one whole-set page through the pinned dependency gate."""
        session = self._set_session
        if session is None:
            raise FunctionReadRejected()
        return session.read_set(request)


@dataclass(frozen=True, slots=True)
class FunctionProvenance:
    """Public, value-free provenance for one Function result."""

    definition: DefinitionKey
    dependencies: tuple[DefinitionKey, ...]
    revision: int
    call_id: str


@dataclass(frozen=True, slots=True)
class FunctionResult[T]:
    """A validated Function value and its redacted provenance."""

    value: T
    provenance: FunctionProvenance


def _call_function_core(
    *,
    published: Snapshot,
    bound: BoundFunction,
    linked: LinkedDeclarations,
    principal: Principal,
    contract: FunctionContract,
    parameters: Mapping[str, object],
    reads: FunctionReads | None = None,
    set_reads: FunctionSetReads | None = None,
) -> FunctionResult[object]:
    """Run one pure Function under live invoke authority and typed contracts.

    ``reads`` binds the host's read-only authority for the declared dependency
    set. The session is opened just before the handler and closed on success,
    handler error and cancellation. Without ``reads`` the context offers no
    read operation; a handler that asks for one is refused.
    """
    if not isinstance(cast(object, published), Snapshot):
        raise TypeError("call_function() expects a Snapshot.")
    if not isinstance(cast(object, bound), BoundFunction):
        raise TypeError("call_function() expects a BoundFunction.")
    if not isinstance(cast(object, linked), LinkedDeclarations):
        raise TypeError("call_function() expects a LinkedDeclarations.")
    if not isinstance(cast(object, principal), Principal):
        raise TypeError("call_function() expects a Principal.")
    if not isinstance(cast(object, contract), FunctionContract):
        raise TypeError("call_function() expects a FunctionContract.")
    if not isinstance(cast(object, parameters), Mapping):
        raise TypeError("function arguments must be a mapping.")
    if reads is not None and not isinstance(cast(object, reads), FunctionReads):
        raise TypeError("call_function() reads must be FunctionReads or None.")
    if set_reads is not None and not isinstance(cast(object, set_reads), FunctionSetReads):
        raise TypeError("call_function() set_reads must be FunctionSetReads or None.")
    if contract.definition != bound.function:
        raise FunctionContractError(_CONTRACT)

    entry = published.lookup(bound.function.identity, bound.function.version)
    if (
        entry.kind != "Function"
        or not entry.exported
        or entry.permission != bound.permission
        or _published_dependency_keys(published, entry) != bound.dependencies
    ):
        raise FunctionUnavailable(_UNAVAILABLE)

    if bound.permission not in principal.permissions:
        raise FunctionCallDenied(_DENIED)

    linked_entry = linked.definitions.get(bound.function.identity)
    if (
        linked_entry is None
        or linked_entry.definition.version != bound.function.version
        or linked_entry.definition.owner != entry.owner
        or definition_kind(linked_entry.definition.declaration) != "Function"
    ):
        raise FunctionUnavailable(_UNAVAILABLE)
    declaration = cast(type[Function], linked_entry.definition.declaration)
    if declaration.permission != bound.permission:
        raise FunctionUnavailable(_UNAVAILABLE)
    handler = vars(declaration).get("handler")
    if not callable(handler):
        raise FunctionUnavailable(_UNAVAILABLE)

    arguments = _validate_arguments(contract, parameters, principal)
    set_session: FunctionSetReadSession | None = None
    set_admissions: frozenset[str] = frozenset()
    if set_reads is not None:
        if len(bound.dependencies) != 1 or set_reads.dependency not in bound.dependencies:
            raise FunctionCallDenied(_DENIED)
        try:
            entitlement = set_reads.prepare(bound.function, bound.permission)
            if principal != entitlement.principal:
                raise FunctionCallDenied(_DENIED)
            set_session = FunctionSetReadSession(
                set_reads,
                principal,
                entitlement,
                function=bound.function,
                dependency=set_reads.dependency,
            )
        except FunctionCallDenied:
            raise
        except Exception:
            raise FunctionCallDenied(_DENIED) from None
    session: FunctionReadSession | None = None
    if reads is not None:
        try:
            session = FunctionReadSession(
                reads, principal, bound.dependencies, function=bound.function
            )
        except Exception:
            raise FunctionCallDenied(_DENIED) from None
    completed = False
    cancelled = False
    try:
        ctx = FunctionContext(principal, bound.dependencies, session, set_session)
        try:
            value = handler(declaration(), ctx, **arguments)
            completed = True
            if set_session is not None:
                set_admissions = set_session.issued
        except FunctionReadRejected:
            raise FunctionCallDenied(_DENIED) from None
        except Exception:
            raise FunctionCallDenied(_HANDLER) from None
        except BaseException:
            cancelled = True
            raise
    finally:
        if session is not None:
            session.close("completed" if completed else ("cancelled" if cancelled else "error"))
        if set_session is not None:
            set_session.close("completed" if completed else ("cancelled" if cancelled else "error"))
    result = _validate_value(
        contract.result, value, contract.storage, principal, _OUTPUT, issued=set_admissions
    )
    provenance = FunctionProvenance(
        bound.function,
        bound.dependencies,
        contract.revision,
        uuid.uuid4().hex,
    )
    return FunctionResult(result, provenance)


def call_function(
    *,
    published: Snapshot,
    bound: BoundFunction,
    linked: LinkedDeclarations,
    principal: Principal,
    contract: FunctionContract,
    parameters: Mapping[str, object],
    reads: FunctionReads | None = None,
    set_reads: FunctionSetReads | None = None,
    audit: AuditRecorder | None = None,
    audit_scope: Sequence[str] = (),
) -> FunctionResult[object]:
    """Run one Function, recording its decision fact at this trusted gate.

    A refused call records one best-effort denied attempt fact and then
    raises the gate's original uniform refusal. A completed call records
    its ``COMPLETED`` fact before the value is released; when a recorder
    is wired and the sink cannot accept that fact, the call is refused
    instead of disclosing an unaudited value.
    """
    try:
        result = _call_function_core(
            published=published,
            bound=bound,
            linked=linked,
            principal=principal,
            contract=contract,
            parameters=parameters,
            reads=reads,
            set_reads=set_reads,
        )
    except (FunctionCallDenied, FunctionUnavailable, FunctionContractError) as exc:
        if (
            audit is not None
            and isinstance(cast(object, bound), BoundFunction)
            and isinstance(cast(object, principal), Principal)
        ):
            record_attempt_fact(
                audit,
                new_audit_fact(
                    actor_ref=principal.identity,
                    tenant_id=principal.tenant,
                    scopes=audit_scope,
                    operation_kind="function_call",
                    definition=bound.function,
                    decision_class="UNAVAILABLE"
                    if isinstance(exc, FunctionUnavailable)
                    else "DENIED",
                    outcome_class="DENIED",
                    correlation_id=uuid.uuid4().hex,
                ),
            )
        raise
    if audit is not None:
        try:
            audit.record_attempt(
                new_audit_fact(
                    actor_ref=principal.identity,
                    tenant_id=principal.tenant,
                    scopes=audit_scope,
                    operation_kind="function_call",
                    definition=bound.function,
                    decision_class="ALLOW",
                    outcome_class="COMPLETED",
                    correlation_id=result.provenance.call_id,
                )
            )
        except (AuditSinkUnavailable, TransactionUnavailable):
            raise FunctionCallDenied(_DENIED) from None
    return result


def _published_dependency_keys(published: Snapshot, entry: object) -> tuple[DefinitionKey, ...]:
    dependencies = getattr(entry, "dependencies", ())
    return tuple(sorted({_published_dependency(published, item) for item in dependencies}))


def _validate_arguments(
    contract: FunctionContract, parameters: Mapping[str, object], principal: Principal
) -> dict[str, object]:
    if tuple(parameters) != tuple(contract.parameters):
        raise FieldValueRejected(_INPUT)
    return {
        name: _validate_value(spec, parameters[name], contract.storage, principal, _INPUT)
        for name, spec in contract.parameters.items()
    }


def _validate_value(
    spec: FunctionValue,
    value: object,
    storage: StorageProfile,
    principal: Principal,
    message: str,
    issued: frozenset[str] = frozenset(),
) -> object:
    if isinstance(spec, FunctionPageContract):
        return spec.validate(value, principal, issued, message)
    if isinstance(spec, FunctionRefSpec):
        if not is_issued_ref(value):
            raise FieldValueRejected(_REF)
        ref = cast(VersionedRef[object], value)
        seal = issued_provenance(ref)
        if (
            ref.definition != spec.target
            or seal is None
            or seal.tenant != principal.tenant
            or not seal.scopes
        ):
            raise FieldValueRejected(_REF)
        return ref
    try:
        physical = spec.encode(value, storage)
        return spec.decode(physical, storage)
    except Exception:
        raise FieldValueRejected(message) from None


__all__ = [
    "FUNCTION_CALL_REVISION",
    "BoundFunction",
    "FunctionCallDenied",
    "FunctionContract",
    "FunctionContractError",
    "FunctionContext",
    "FunctionProvenance",
    "FunctionRefSpec",
    "FunctionResult",
    "FunctionUnavailable",
    "NotAFunction",
    "bind_function",
    "bind_function_contract",
    "call_function",
]
