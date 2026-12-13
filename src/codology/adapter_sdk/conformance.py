"""Reusable conformance harness for an external read adapter.

An adapter author supplies one :class:`ConformanceProfile`: the exact
:class:`AdapterBindingRequest` a host would bind from (published snapshot,
per-resource mapping, explicit capability selection, mapping version), the
explicit adapter factory, and optional author case probes with their
expected outcomes and the independent oracle each expectation comes from.
The harness then checks the binding through the published SDK only.

For every profile the harness reports, per result, the expected outcome,
the observed outcome and the oracle. Built-in binding probes derive a
mapping-drift request and a capability-prerequisite request from the
profile itself and check that each refuses before the factory runs, and a
provider probe checks that a selected capability the returned provider
does not implement refuses at bind. Author cases run on the bound adapter
only when that binding succeeded.

Statuses keep three different claims apart:

- ``verified`` — the case ran and matched its expectation. For an
  expected-refusal case the refusal itself is the verified observation;
  the expected and observed fields name the refusal error.
- ``refused`` — the case ran and the SDK or adapter refused a case that
  could not proceed as expected to succeed (for example a binding refused
  for drift, or a selected capability the provider does not implement).
- ``not evaluated`` — the case did not run: the binding refused first, the
  capability was not selected and no case covered it, or a probe is not
  applicable to this profile. A case that did not run is never reported
  as refused.
- ``failed`` — the case ran and disagreed with its expectation without a
  refusal (wrong observed value, a missing refusal, or an unexpected
  error). This is distinct from all three statuses above.

A conformance result is not a runtime proof: it says what this harness
observed on this profile's fixture, nothing about another catalog, an
unselected capability, or a live session recheck. The harness imports no
reference adapter and no backend implementation; it needs only the
factory and fixture the author supplies.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import cast

from codology.adapter_sdk.binding import (
    AdapterBindingError,
    AdapterBindingRequest,
    AdapterCapabilityRefused,
    AdapterFactory,
    AdapterMappingRefused,
    AdapterResource,
    BoundExternalAdapter,
    ExternalReadProvider,
    ReadCapability,
    bind_external_adapter,
)
from codology.adapters.value_codec import ValueCodec
from codology.model.snapshot import DefinitionKey
from codology.read.query import QueryPage, QueryRequest, QueryRow, ReadGrant, VersionedRef

_DRIFT_SUFFIX = ".conformance-drift"
_BIND_ORACLE = "SDK bind preflight over the published snapshot"
_DRIFT_ORACLE = "published snapshot lookup in the SDK bind preflight"
_PREREQUISITE_ORACLE = "SDK capability prerequisite check at bind"
_PROVIDER_ORACLE = "SDK bind check of selected capability against the provider port"


class ConformanceStatus(StrEnum):
    """The honest verdict of one conformance case (see module docstring)."""

    VERIFIED = "verified"
    REFUSED = "refused"
    NOT_EVALUATED = "not evaluated"
    FAILED = "failed"


def _text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string.")
    return value


@dataclass(frozen=True, slots=True)
class ConformanceCase:
    """One author-supplied probe with its expectation and oracle.

    ``probe`` receives the bound adapter and returns the observed value.
    For an allow case the harness compares the return value with
    ``expected``. For a refusal case set ``expect_refusal`` to the exact
    binding-error type the probe must raise; ``expected`` is then unused.
    ``oracle`` names the independent source of the expectation (for
    example an observer over the author's physical fixture); it is
    required so a case never grades its own homework silently.
    """

    name: str
    capability: ReadCapability
    probe: Callable[[BoundExternalAdapter], object]
    oracle: str
    expected: object = None
    expect_refusal: type[AdapterBindingError] | None = None

    def __post_init__(self) -> None:
        _text(self.name, "case name")
        if not isinstance(cast(object, self.capability), ReadCapability):
            raise ValueError("a case needs a ReadCapability.")
        if not callable(self.probe):
            raise ValueError("a case needs a callable probe.")
        _text(self.oracle, "case oracle")
        if self.expect_refusal is not None and not (
            isinstance(cast(object, self.expect_refusal), type)
            and issubclass(cast(type[object], self.expect_refusal), AdapterBindingError)
        ):
            raise ValueError("expect_refusal must be an AdapterBindingError type.")


@dataclass(frozen=True, slots=True)
class ConformanceProfile:
    """One author-declared binding profile handed to the harness.

    ``request`` is the complete host declaration (snapshot, resources,
    capabilities, mapping version); ``factory`` is the author's explicit
    adapter factory; ``cases`` are the author's operation probes. Nothing
    here references any particular adapter implementation.
    """

    name: str
    request: AdapterBindingRequest
    factory: AdapterFactory
    cases: tuple[ConformanceCase, ...] = ()

    def __post_init__(self) -> None:
        _text(self.name, "profile name")
        if not isinstance(cast(object, self.request), AdapterBindingRequest):
            raise ValueError("a profile needs an AdapterBindingRequest.")
        if not callable(self.factory):
            raise ValueError("a profile needs a callable adapter factory.")
        cases = tuple(self.cases)
        seen: set[str] = set()
        for case in cases:
            if not isinstance(cast(object, case), ConformanceCase):
                raise ValueError("profile cases must be ConformanceCase instances.")
            if case.name in seen:
                raise ValueError(f"case {case.name!r} is declared twice in one profile.")
            seen.add(case.name)
        object.__setattr__(self, "cases", cases)


@dataclass(frozen=True, slots=True)
class CaseResult:
    """One observed conformance outcome with its expectation and oracle."""

    profile: str
    capability: ReadCapability | None
    case: str
    status: ConformanceStatus
    expected: str
    observed: str
    oracle: str
    detail: str = ""


@dataclass(frozen=True, slots=True)
class ConformanceReport:
    """All case results for one profile, plus the capability roll-up."""

    profile: str
    results: tuple[CaseResult, ...]

    def cell(self, capability: ReadCapability) -> ConformanceStatus:
        """Roll up one capability cell for this profile.

        Only capability-tagged results count; binding-level probes
        (capability ``None``) describe the binding as a whole. Precedence:
        any failed case fails the cell; otherwise an unexpected refusal
        refuses it; otherwise a verified case verifies it; a capability
        with no ran case is not evaluated.
        """
        if not isinstance(cast(object, capability), ReadCapability):
            raise TypeError("capability must be a ReadCapability member.")
        statuses = {
            result.status
            for result in self.results
            if result.capability is capability
            and result.status is not ConformanceStatus.NOT_EVALUATED
        }
        if ConformanceStatus.FAILED in statuses:
            return ConformanceStatus.FAILED
        if ConformanceStatus.REFUSED in statuses:
            return ConformanceStatus.REFUSED
        if ConformanceStatus.VERIFIED in statuses:
            return ConformanceStatus.VERIFIED
        return ConformanceStatus.NOT_EVALUATED

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-serializable capability-by-profile cells view."""
        return {
            "profile": self.profile,
            "cells": {
                capability.value: self.cell(capability).value for capability in ReadCapability
            },
            "results": [
                {
                    "profile": result.profile,
                    "capability": result.capability.value
                    if result.capability is not None
                    else None,
                    "case": result.case,
                    "status": result.status.value,
                    "expected": result.expected,
                    "observed": result.observed,
                    "oracle": result.oracle,
                    "detail": result.detail,
                }
                for result in self.results
            ],
        }


class _CountingFactory:
    """Delegating factory that records calls and built providers."""

    __slots__ = ("_factory", "calls", "providers")

    def __init__(self, factory: AdapterFactory) -> None:
        self._factory = factory
        self.calls = 0
        self.providers: list[ExternalReadProvider] = []

    def __call__(self, request: AdapterBindingRequest) -> ExternalReadProvider:
        self.calls += 1
        provider = self._factory(request)
        self.providers.append(provider)
        return provider

    def close_providers(self) -> None:
        for provider in self.providers:
            close = getattr(cast(object, provider), "close", None)
            if callable(close):
                close()


class _QueryPortsOnly:
    """A provider view exposing the query ports and nothing else."""

    __slots__ = ("_provider",)

    def __init__(self, provider: ExternalReadProvider) -> None:
        self._provider = provider

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        return self._provider.fetch(request)

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None:
        return self._provider.resolve(ref, grant)

    def close(self) -> None:
        close = getattr(cast(object, self._provider), "close", None)
        if callable(close):
            close()


def _error_text(error: BaseException) -> str:
    return f"{type(error).__name__}: {error}"


def _attempt_bind(
    request: AdapterBindingRequest,
    factory: Callable[[AdapterBindingRequest], ExternalReadProvider],
) -> tuple[BoundExternalAdapter | None, BaseException | None]:
    """Bind once, returning the bound adapter or the observed error."""
    try:
        return bind_external_adapter(request, factory), None
    except Exception as error:  # the harness records the refusal, never hides it
        return None, error


def _bind_results(
    profile: ConformanceProfile,
    bound: BoundExternalAdapter | None,
    error: BaseException | None,
    calls: int,
) -> list[CaseResult]:
    results: list[CaseResult] = []
    selected = sorted(profile.request.capabilities, key=lambda capability: capability.value)
    for capability in selected:
        if bound is not None:
            results.append(
                CaseResult(
                    profile=profile.name,
                    capability=capability,
                    case="bind",
                    status=ConformanceStatus.VERIFIED,
                    expected="binding succeeds for the selected capabilities",
                    observed=f"bound; factory_calls={calls}",
                    oracle=_BIND_ORACLE,
                )
            )
        else:
            assert error is not None
            status = (
                ConformanceStatus.REFUSED
                if isinstance(error, AdapterBindingError)
                else ConformanceStatus.FAILED
            )
            results.append(
                CaseResult(
                    profile=profile.name,
                    capability=capability,
                    case="bind",
                    status=status,
                    expected="binding succeeds for the selected capabilities",
                    observed=f"{_error_text(error)}; factory_calls={calls}",
                    oracle=_BIND_ORACLE,
                )
            )
    return results


def _refusal_probe(
    profile: ConformanceProfile,
    *,
    case: str,
    request: AdapterBindingRequest,
    refusal: type[AdapterBindingError],
    oracle: str,
    factory: Callable[[AdapterBindingRequest], ExternalReadProvider],
    counter: _CountingFactory,
) -> CaseResult:
    """Run one built-in probe that expects an exact refusal at bind."""
    expected = f"{refusal.__name__} at bind"
    bound, error = _attempt_bind(request, factory)
    if bound is not None:
        bound.close()
        return CaseResult(
            profile=profile.name,
            capability=None,
            case=case,
            status=ConformanceStatus.FAILED,
            expected=expected,
            observed=f"binding succeeded; factory_calls={counter.calls}",
            oracle=oracle,
        )
    assert error is not None
    counter.close_providers()
    if isinstance(error, AdapterMappingRefused) and not isinstance(error, refusal):
        # The mapping preflight refused before the probed check could run;
        # that check was not evaluated, which is not a failure of it.
        return CaseResult(
            profile=profile.name,
            capability=None,
            case=case,
            status=ConformanceStatus.NOT_EVALUATED,
            expected=expected,
            observed=(
                f"not evaluated: mapping refused in preflight before this check:"
                f" {_error_text(error)}; factory_calls={counter.calls}"
            ),
            oracle=oracle,
        )
    if isinstance(error, refusal) and counter.calls == 0:
        status = ConformanceStatus.VERIFIED
        observed = f"{_error_text(error)}; factory_calls=0"
    elif isinstance(error, refusal):
        status = ConformanceStatus.FAILED
        observed = (
            f"{_error_text(error)}; factory_calls={counter.calls} (factory ran before refusal)"
        )
    else:
        status = ConformanceStatus.FAILED
        observed = f"{_error_text(error)}; factory_calls={counter.calls}"
    return CaseResult(
        profile=profile.name,
        capability=None,
        case=case,
        status=status,
        expected=expected,
        observed=observed,
        oracle=oracle,
    )


def _drift_probe(profile: ConformanceProfile) -> CaseResult:
    request = profile.request
    first = request.resources[0]
    codec = first.codec
    drifted = ValueCodec(
        DefinitionKey(codec.definition.identity, codec.definition.version + _DRIFT_SUFFIX),
        codec.revision,
        codec.storage,
        codec.table,
        codec.fields,
        codec.columns,
        codec.passthrough,
    )
    drift_resource = AdapterResource(
        drifted,
        first.key_column,
        first.tenant_column,
        first.scope_column,
        first.revision_column,
        first.links,
    )
    drift_request = AdapterBindingRequest(
        request.snapshot,
        (drift_resource, *request.resources[1:]),
        request.capabilities,
        request.mapping_version,
    )
    counter = _CountingFactory(profile.factory)
    return _refusal_probe(
        profile,
        case="bind/mapping-drift",
        request=drift_request,
        refusal=AdapterMappingRefused,
        oracle=_DRIFT_ORACLE,
        factory=counter,
        counter=counter,
    )


def _prerequisite_probe(profile: ConformanceProfile) -> CaseResult:
    request = profile.request
    prerequisite_request = AdapterBindingRequest(
        request.snapshot,
        request.resources,
        frozenset({ReadCapability.LINK}),
        request.mapping_version,
    )
    counter = _CountingFactory(profile.factory)
    return _refusal_probe(
        profile,
        case="bind/capability-prerequisite",
        request=prerequisite_request,
        refusal=AdapterCapabilityRefused,
        oracle=_PREREQUISITE_ORACLE,
        factory=counter,
        counter=counter,
    )


def _provider_probe(profile: ConformanceProfile) -> CaseResult:
    case = "bind/provider-capability"
    expected = "AdapterCapabilityRefused at bind when the provider lacks the link port"
    if ReadCapability.LINK not in profile.request.capabilities:
        return CaseResult(
            profile=profile.name,
            capability=None,
            case=case,
            status=ConformanceStatus.NOT_EVALUATED,
            expected=expected,
            observed="not run: the link capability is not selected for this profile",
            oracle=_PROVIDER_ORACLE,
        )
    counter = _CountingFactory(profile.factory)

    def stripping_factory(request: AdapterBindingRequest) -> ExternalReadProvider:
        return cast(ExternalReadProvider, _QueryPortsOnly(counter(request)))

    bound, error = _attempt_bind(profile.request, stripping_factory)
    if bound is not None:
        bound.close()
        return CaseResult(
            profile=profile.name,
            capability=None,
            case=case,
            status=ConformanceStatus.FAILED,
            expected=expected,
            observed=f"binding succeeded without the link port; factory_calls={counter.calls}",
            oracle=_PROVIDER_ORACLE,
        )
    assert error is not None
    counter.close_providers()
    if isinstance(error, AdapterMappingRefused):
        # The mapping preflight refuses before the provider check can run;
        # the provider port was not evaluated, which is not a failure of it.
        return CaseResult(
            profile=profile.name,
            capability=None,
            case=case,
            status=ConformanceStatus.NOT_EVALUATED,
            expected=expected,
            observed=(
                f"not evaluated: mapping refused in preflight before the"
                f" provider check: {_error_text(error)}; factory_calls={counter.calls}"
            ),
            oracle=_PROVIDER_ORACLE,
        )
    status = (
        ConformanceStatus.VERIFIED
        if isinstance(error, AdapterCapabilityRefused)
        else ConformanceStatus.FAILED
    )
    return CaseResult(
        profile=profile.name,
        capability=None,
        case=case,
        status=status,
        expected=expected,
        observed=f"{_error_text(error)}; factory_calls={counter.calls}",
        oracle=_PROVIDER_ORACLE,
    )


def _case_expected_text(case: ConformanceCase) -> str:
    if case.expect_refusal is not None:
        return f"{case.expect_refusal.__name__}"
    return repr(case.expected)


def _run_case(
    profile: ConformanceProfile, case: ConformanceCase, bound: BoundExternalAdapter
) -> CaseResult:
    def make(status: ConformanceStatus, observed: str) -> CaseResult:
        return CaseResult(
            profile=profile.name,
            capability=case.capability,
            case=case.name,
            status=status,
            expected=_case_expected_text(case),
            observed=observed,
            oracle=case.oracle,
        )

    try:
        observed = case.probe(bound)
    except Exception as error:
        if case.expect_refusal is not None and isinstance(error, case.expect_refusal):
            return make(ConformanceStatus.VERIFIED, _error_text(error))
        if case.expect_refusal is not None:
            return make(ConformanceStatus.FAILED, _error_text(error))
        if isinstance(error, AdapterBindingError):
            return make(ConformanceStatus.REFUSED, _error_text(error))
        return make(ConformanceStatus.FAILED, _error_text(error))
    if case.expect_refusal is not None:
        return make(
            ConformanceStatus.FAILED,
            f"returned {observed!r} instead of refusing",
        )
    try:
        matched = bool(observed == case.expected)
    except Exception:
        matched = False
    status = ConformanceStatus.VERIFIED if matched else ConformanceStatus.FAILED
    return make(status, repr(observed))


def _evaluate(profile: ConformanceProfile) -> ConformanceReport:
    counter = _CountingFactory(profile.factory)
    bound, error = _attempt_bind(profile.request, counter)
    results = _bind_results(profile, bound, error, counter.calls)
    results.append(_drift_probe(profile))
    results.append(_prerequisite_probe(profile))
    results.append(_provider_probe(profile))
    if bound is None:
        assert error is not None
        # The factory may already have built a provider before the bind
        # refused (for example a capability the provider does not
        # implement); no bound adapter owns it, so the harness closes it.
        counter.close_providers()
        for case in profile.cases:
            results.append(
                CaseResult(
                    profile=profile.name,
                    capability=case.capability,
                    case=case.name,
                    status=ConformanceStatus.NOT_EVALUATED,
                    expected=_case_expected_text(case),
                    observed="not run: the binding did not succeed",
                    oracle=case.oracle,
                    detail=_error_text(error),
                )
            )
        return ConformanceReport(profile=profile.name, results=tuple(results))
    try:
        for case in profile.cases:
            results.append(_run_case(profile, case, bound))
    finally:
        bound.close()
    return ConformanceReport(profile=profile.name, results=tuple(results))


def run_conformance(profiles: Sequence[ConformanceProfile]) -> tuple[ConformanceReport, ...]:
    """Evaluate every profile and return one report per profile, in order."""
    return tuple(_evaluate(profile) for profile in profiles)


def evaluate_profile(profile: ConformanceProfile) -> ConformanceReport:
    """Evaluate a single profile; a convenience over :func:`run_conformance`."""
    return _evaluate(profile)


__all__ = [
    "CaseResult",
    "ConformanceCase",
    "ConformanceProfile",
    "ConformanceReport",
    "ConformanceStatus",
    "evaluate_profile",
    "run_conformance",
]
