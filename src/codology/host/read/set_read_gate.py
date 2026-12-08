"""Admission gate for one whole-set read over an exact Composition.

The gate takes an already-resolved read closure and one current host read
decision. It reads a single live authority snapshot, derives one read grant and
query policy per exact concrete member, and checks every member, contract field
and requested operation together with each member's mapping, order comparator,
page bound and provider capability. Any missing, revoked, expired, malformed or
unavailable authority, any denied field or operation, and any missing or
drifted binding refuses the whole request before a provider is called; no
caller-supplied grant, permissive field-only fallback or row-level provider
decision is accepted.

Public refusals expose only the coarse ``code`` and ``phase`` fields. A hidden
member, a missing binding and an absent member therefore do not disclose a
member name, count, field, value or provider detail.
"""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha256
from json import dumps
from typing import cast

from codology.declarations.primitives import FieldSpec, Interface, ObjectType
from codology.errors import CodologyError, ErrorCode, ErrorPhase
from codology.host.authority.keys import HostKeyRegistry, HostKeyRegistryError
from codology.host.authority.policy import HostPolicyAuthority, PolicyRefused
from codology.host.authority.principal import BoundaryRefused, PrincipalBoundary
from codology.host.authority.session import HostSession
from codology.host.read.authority import HostReadAuthority, HostReadSnapshot
from codology.model.linking import LinkedDeclarations, LinkedDefinition
from codology.model.manifest import ManifestError
from codology.model.read_manifest import (
    ReadClosureCatalog,
    ResolvedReadClosure,
    read_manifest_digest,
    resolve_read_closure,
)
from codology.model.snapshot import DefinitionKey, definition_kind
from codology.read.query import (
    ActiveSetFilter,
    AllOf,
    Comparison,
    QueryPage,
    QueryPredicate,
    ReadDenied,
    _canonical_predicate,
    authorize_read,
)
from codology.read.query_policy import authorize_query_policy, predicate_field_names
from codology.read.set_read_contract import (
    AdmittedMember,
    AdmittedSetRead,
    SetComparator,
    SetMemberBinding,
    SetReadCapability,
    SetReadDeployment,
    SetReadProvider,
    SetReadRequest,
    member_binding_digest,
)

_MAX_DECLARED_KEYS = 64


def _denied() -> CodologyError:
    return CodologyError(ErrorCode.DENIED, ErrorPhase.PREFLIGHT)


def _unsupported() -> CodologyError:
    return CodologyError(ErrorCode.UNSUPPORTED, ErrorPhase.PREFLIGHT)


def _invalid() -> CodologyError:
    return CodologyError(ErrorCode.INVALID_INPUT, ErrorPhase.PREFLIGHT)


def _unavailable() -> CodologyError:
    return CodologyError(ErrorCode.UNAVAILABLE, ErrorPhase.PREFLIGHT)


@dataclass(frozen=True, slots=True)
class SetReadHost:
    """Trusted host wiring used to obtain one live authority snapshot."""

    authority: HostReadAuthority
    policy: HostPolicyAuthority
    ticket: HostSession
    child: object
    channel: object
    boundary: PrincipalBoundary
    keys: HostKeyRegistry | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.child, str) or not self.child:
            raise TypeError("child must be a non-empty binding name.")
        if not isinstance(self.channel, str) or not self.channel:
            raise TypeError("channel must be a non-empty binding name.")
        if self.keys is not None and type(self.keys) is not HostKeyRegistry:
            raise TypeError("keys must be a host key registry or None.")

    @classmethod
    def bind(
        cls,
        authority: HostReadAuthority,
        policy: HostPolicyAuthority,
        ticket: HostSession,
        *,
        child: object,
        channel: object,
        keys: HostKeyRegistry | None = None,
    ) -> SetReadHost:
        """Bind one exact host read configuration to one live session."""
        return cls(authority, policy, ticket, child, channel, PrincipalBoundary(policy), keys)

    def active_set(self, definition: DefinitionKey) -> ActiveSetFilter:
        """Claim this host's lifecycle evidence for one exact member."""
        if self.keys is None:
            raise HostKeyRegistryError("the host has no lifecycle registry.")
        try:
            claim = self.keys.active_set(definition)
        except Exception:
            raise HostKeyRegistryError("the host lifecycle claim is unavailable.") from None
        if type(claim) is not ActiveSetFilter:
            raise HostKeyRegistryError("the host lifecycle claim is invalid.")
        return claim

    def snapshot(self, declared: Mapping[str, object]) -> HostReadSnapshot:
        """Read the current live decision; nothing is cached between calls."""
        return self.authority.snapshot(
            self.policy,
            self.ticket,
            child=self.child,
            channel=self.channel,
            declared=declared,
            boundary=self.boundary,
        )


@dataclass(frozen=True, slots=True)
class _ClosureFacts:
    contract: DefinitionKey
    specs: Mapping[str, FieldSpec]
    members: tuple[DefinitionKey, ...]


def _key_order(key: DefinitionKey) -> tuple[str, str]:
    return (key.identity, key.version)


def _edge_key(reference: object) -> DefinitionKey:
    target = getattr(reference, "target", None)
    identity = getattr(target, "identity", None)
    version = getattr(target, "version", None)
    if not isinstance(identity, str) or not isinstance(version, str):
        raise _unsupported()
    return DefinitionKey(identity, version)


def _implements(declaration: type[object], contract: DefinitionKey) -> bool:
    for entry in getattr(declaration, "implements", ()):
        if isinstance(entry, str):
            identity, separator, version = entry.partition("@")
            if separator and identity == contract.identity and version == contract.version:
                return True
            continue
        if (
            getattr(entry, "identity", None) == contract.identity
            and getattr(entry, "version", None) == contract.version
        ):
            return True
    return False


def _member_conforms(
    member: LinkedDefinition, contract: DefinitionKey, specs: Mapping[str, FieldSpec]
) -> bool:
    declaration = member.definition.declaration
    if definition_kind(declaration) != ObjectType.__name__:
        return False
    if not _implements(declaration, contract):
        return False
    declared = cast(object, getattr(declaration, "fieldSpecs", None))
    if not isinstance(declared, Mapping):
        return False
    fields = cast(Mapping[object, object], declared)
    return all(fields.get(name) == spec for name, spec in specs.items())


def _closure_facts(closure: ResolvedReadClosure) -> _ClosureFacts:
    manifest = closure.manifest
    if manifest.root.kind != "Composition":
        raise _unsupported()
    root = closure.root
    if definition_kind(root.definition.declaration) != "Composition":
        raise _unsupported()
    contract_edges = tuple(ref for ref in root.references if ref.field == "contract")
    if len(contract_edges) != 1:
        raise _unsupported()
    contract = _edge_key(contract_edges[0])
    if contract != manifest.contract:
        raise _unsupported()

    interface = closure.interface
    declaration = interface.definition.declaration
    if definition_kind(declaration) != Interface.__name__ or not issubclass(declaration, Interface):
        raise _unsupported()
    raw_specs = cast(object, getattr(declaration, "fieldSpecs", None))
    if not isinstance(raw_specs, Mapping):
        raise _unsupported()
    specs: dict[str, FieldSpec] = {}
    for raw_name, raw_spec in cast(Mapping[object, object], raw_specs).items():
        if not isinstance(raw_name, str) or type(raw_spec) is not FieldSpec:
            raise _unsupported()
        specs[raw_name] = raw_spec
    if not specs:
        raise _unsupported()

    member_edges = tuple(ref for ref in root.references if ref.field == "member")
    if not member_edges:
        raise _unsupported()
    members = tuple(sorted((_edge_key(ref) for ref in member_edges), key=_key_order))
    if len(set(members)) != len(members):
        raise _unsupported()
    for key in members:
        if not _member_conforms(closure.lookup(key), contract, specs):
            raise _unsupported()
    return _ClosureFacts(contract, specs, members)


def _declared_map(declared: object) -> Mapping[str, object]:
    if declared is None:
        return {}
    if not isinstance(declared, Mapping):
        raise _invalid()
    raw = cast(Mapping[object, object], declared)
    if len(raw) > _MAX_DECLARED_KEYS:
        raise _invalid()
    checked: dict[str, object] = {}
    for key, value in raw.items():
        if not isinstance(key, str):
            raise _invalid()
        checked[key] = value
    return checked


def _live_snapshot(host: SetReadHost, declared: Mapping[str, object]) -> HostReadSnapshot:
    try:
        return host.snapshot(declared)
    except (PolicyRefused, BoundaryRefused, TypeError, ValueError):
        raise _denied() from None
    except Exception:
        raise _denied() from None


def _request_authority(
    request: SetReadRequest,
) -> tuple[tuple[str, ...], Mapping[str, tuple[str, ...]]]:
    operations = ["projection", "order"]
    fields: dict[str, tuple[str, ...]] = {
        "projection": request.projection,
        "order": (request.order.field,),
    }
    if request.predicate is not None:
        operations.append("predicate")
        try:
            fields["predicate"] = predicate_field_names(request.predicate)
        except PermissionError:
            raise _invalid() from None
    if request.count_requested:
        operations.append("count")
    if request.cursor is not None:
        operations.append("cursor")
    return tuple(operations), fields


def _required_capabilities(request: SetReadRequest) -> frozenset[SetReadCapability]:
    capabilities = {
        SetReadCapability.PROJECTION,
        SetReadCapability.ORDER,
        SetReadCapability.READ_VIEW,
    }
    if request.predicate is not None:
        capabilities.add(SetReadCapability.PREDICATE)
    if request.count_requested:
        capabilities.add(SetReadCapability.COUNT)
    if request.cursor is not None:
        capabilities.add(SetReadCapability.CURSOR)
    return frozenset(capabilities)


def _comparisons(predicate: QueryPredicate) -> tuple[Comparison, ...]:
    if type(predicate) is Comparison:
        return (predicate,)
    if type(predicate) is AllOf:
        found: list[Comparison] = []
        for part in predicate.parts:
            found.extend(_comparisons(part))
        return tuple(found)
    raise _invalid()


def _operand_matches(spec: FieldSpec, operation: str, value: object) -> bool:
    if value is None:
        return spec.nullable and operation in ("==", "!=")
    if type(value) is not spec.logical_type:
        return False
    if spec.logical_type is bool:
        return operation in ("==", "!=")
    return True


def _validate_request_fields(request: SetReadRequest, specs: Mapping[str, FieldSpec]) -> None:
    for name in request.projection:
        if name not in specs:
            raise _unsupported()
    order_spec = specs.get(request.order.field)
    if order_spec is None or not order_spec.required or order_spec.nullable:
        raise _unsupported()
    if request.predicate is None:
        return
    for comparison in _comparisons(request.predicate):
        spec = specs.get(comparison.field)
        if spec is None:
            raise _unsupported()
        if not _operand_matches(spec, comparison.op, comparison.value):
            raise _invalid()


def _comparator(field: object, spec: FieldSpec) -> SetComparator:
    comparator = getattr(field, "comparator", None)
    if comparator is None:
        raise _unsupported()
    logical_type = getattr(comparator, "logical_type", None)
    revision = getattr(comparator, "revision", None)
    compare = getattr(comparator, "compare", None)
    if logical_type is not spec.logical_type or not isinstance(revision, str) or not revision:
        raise _unsupported()
    if not callable(compare):
        raise _unsupported()
    return cast(SetComparator, comparator)


def _check_member(
    *,
    snapshot: HostReadSnapshot,
    contract: DefinitionKey,
    member: DefinitionKey,
    binding: SetMemberBinding,
    active_set: ActiveSetFilter | None,
    request: SetReadRequest,
    specs: Mapping[str, FieldSpec],
    operations: Sequence[str],
    fields: Mapping[str, tuple[str, ...]],
) -> AdmittedMember:
    granted = snapshot.read_grant(member)
    policy = snapshot.query_policy(member)
    if granted is None or policy is None:
        raise _denied()
    principal = snapshot.principal((member,))
    if principal is None:
        raise _denied()
    try:
        authorize_read(principal, granted, member)
        authorize_query_policy(
            policy,
            principal=principal,
            grant=granted,
            definition=member,
            operations=operations,
            fields=fields,
        )
    except (PermissionError, ReadDenied, TypeError, ValueError):
        raise _denied() from None

    if binding.contract != contract:
        raise _unsupported()
    if binding.revision != member_binding_digest(binding):
        raise _unsupported()
    bounds = binding.bounds
    if bounds is None or request.limit > bounds.max_limit:
        raise _unsupported()
    if not _required_capabilities(request) <= binding.capabilities:
        raise _unsupported()

    bound_fields: dict[str, object] = {}
    for name, spec in specs.items():
        field = binding.fields.get(name)
        if field is None:
            raise _unsupported()
        if field.logical_type is not spec.logical_type or field.unit != spec.unit:
            raise _unsupported()
        bound_fields[name] = field

    order_comparator = _comparator(bound_fields[request.order.field], specs[request.order.field])
    if request.predicate is not None:
        for comparison in _comparisons(request.predicate):
            _comparator(bound_fields[comparison.field], specs[comparison.field])

    return AdmittedMember(
        member,
        granted.tenant,
        granted.scopes,
        policy.revision,
        binding.revision,
        order_comparator,
        bounds,
        binding.capabilities,
        active_set,
    )


def _scope_digest(
    *,
    closure: ResolvedReadClosure,
    closure_digest: str,
    facts: _ClosureFacts,
    members: tuple[AdmittedMember, ...],
    request: SetReadRequest,
    principal: str,
    tenant: str,
    authority_revision: str,
) -> str:
    payload = dumps(
        [
            [facts.contract.identity, facts.contract.version],
            [closure.manifest.root.identity, closure.manifest.root.version],
            closure_digest,
            [member.document() for member in members],
            principal,
            tenant,
            _canonical_predicate(request.predicate),
            [request.order.field, request.order.direction],
            list(request.projection),
            request.limit,
            request.count_requested,
            authority_revision,
        ],
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return sha256(payload).hexdigest()


def admit_set_read(
    *,
    host: SetReadHost,
    closure: ResolvedReadClosure,
    deployment: SetReadDeployment,
    request: SetReadRequest,
    declared: Mapping[str, object] | None = None,
) -> AdmittedSetRead:
    """Preflight one whole-set read and return its typed authorized request."""
    if not isinstance(cast(object, host), SetReadHost):
        raise TypeError("host must be a SetReadHost.")
    if not isinstance(cast(object, closure), ResolvedReadClosure):
        raise TypeError("closure must be the ResolvedReadClosure produced by resolution.")
    if not isinstance(cast(object, deployment), SetReadDeployment):
        raise TypeError("deployment must be a SetReadDeployment.")
    if type(request) is not SetReadRequest:
        raise TypeError("request must be a SetReadRequest.")

    declared_map = _declared_map(declared)
    try:
        facts = _closure_facts(closure)
    except ManifestError:
        raise _unsupported() from None
    _validate_request_fields(request, facts.specs)
    operations, fields = _request_authority(request)
    snapshot = _live_snapshot(host, declared_map)

    if deployment.contract != facts.contract:
        raise _unsupported()
    members: list[AdmittedMember] = []
    for member in facts.members:
        binding = deployment.member(member)
        if binding is None:
            raise _unsupported()
        try:
            claim = host.active_set(member) if host.keys is not None else None
        except Exception:
            raise _unavailable() from None
        members.append(
            _check_member(
                snapshot=snapshot,
                contract=facts.contract,
                member=member,
                binding=binding,
                active_set=claim,
                request=request,
                specs=facts.specs,
                operations=operations,
                fields=fields,
            )
        )

    principal = snapshot.principal(facts.members)
    if principal is None:
        raise _denied()
    authority_revision = snapshot.live.fingerprint()
    closure_digest = read_manifest_digest(closure.manifest)
    revision = _scope_digest(
        closure=closure,
        closure_digest=closure_digest,
        facts=facts,
        members=tuple(members),
        request=request,
        principal=principal.identity,
        tenant=principal.tenant,
        authority_revision=authority_revision,
    )
    return AdmittedSetRead(
        contract=facts.contract,
        root=closure.manifest.root.key,
        closure=closure_digest,
        members=tuple(members),
        principal=principal.identity,
        tenant=principal.tenant,
        request=request,
        authority_revision=authority_revision,
        revision=revision,
    )


def admit_pinned_set_read(
    *,
    reference: str,
    expected_root: DefinitionKey,
    catalog: ReadClosureCatalog,
    deployments: LinkedDeclarations | Sequence[LinkedDeclarations],
    host: SetReadHost,
    deployment: SetReadDeployment,
    request: SetReadRequest,
    declared: Mapping[str, object] | None = None,
) -> AdmittedSetRead:
    """Resolve a trusted pin, then admit the exact closure it names."""
    try:
        closure = resolve_read_closure(reference, expected_root, catalog, deployments)
    except Exception:
        raise _unavailable() from None
    return admit_set_read(
        host=host,
        closure=closure,
        deployment=deployment,
        request=request,
        declared=declared,
    )


def read_set(
    *,
    provider: SetReadProvider,
    host: SetReadHost,
    closure: ResolvedReadClosure,
    deployment: SetReadDeployment,
    request: SetReadRequest,
    declared: Mapping[str, object] | None = None,
) -> QueryPage[object]:
    """Admit one whole-set read, then hand it to the portable provider port."""
    admitted = admit_set_read(
        host=host,
        closure=closure,
        deployment=deployment,
        request=request,
        declared=declared,
    )
    return provider.fetch(admitted)


__all__ = ["SetReadHost", "admit_pinned_set_read", "admit_set_read", "read_set"]
