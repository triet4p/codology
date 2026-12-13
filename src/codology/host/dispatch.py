"""Host-selected execution dispatch in front of a guarded invocation.

The host may select one execution strategy for an already identified call:
the strategy decides only how that call reaches the place where the host
runs it. It does not authorize, does not open or commit a transaction, does
not deliver effects, and cannot fall back to another path when the call
cannot be handed off. Without an explicit selection the call runs inline,
which is the default and preserves the previous behavior exactly.

The payload crossing this seam is deliberately narrow: the pinned action,
the call's own parameters, its caller-issued request key, and the
principal/tenant names the execution place uses to identify the caller.
No issued read grant, principal permission set, unit of work, session,
provider or connection crosses dispatch, and no service identity is
substituted for the caller. The execution place re-derives scope and
intent and re-checks live authority there, immediately before the guarded
invocation runs, so a grant revoked after submission but before execution
starts refuses there and writes nothing.

A selection the host cannot resolve — an incomplete registry/selection
pair, an unregistered strategy, a strategy that is not active in the
registry, or an active handle that is not the pinned strategy — raises
:class:`DispatchRefused` before anything is submitted. That refusal is a
dispatch-layer outcome, distinct from an engine denial and from an
ambiguous commit outcome: nothing was handed off, nothing ran, and the
caller must fix the selection and resubmit the same identified call
rather than trying a new request key. A strategy that raises before it
invokes the execution callback, or returns without invoking it, is the
same class-A refusal. Once execution has started, its own outcome —
including a live refusal or an unknown commit outcome returned by the
guarded invocation — propagates unchanged; dispatch never re-labels it
and never retries it.

The execution callback takes no arguments on purpose: the strategy
receives the identified call for routing decisions, but it cannot supply,
replace or re-issue the parameters or request key the guarded invocation
was built with, and it may invoke the callback at most once.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal, Protocol, cast, final

from codology.model.snapshot import DefinitionKey
from codology.plugins.registry import PluginRegistry, PluginSelection
from codology.read.query import ReadGrant

__all__ = [
    "DispatchCall",
    "DispatchRefusalReason",
    "DispatchRefused",
    "ExecutionStrategy",
    "dispatch_identified_call",
    "resolve_execution_strategy",
]

#: Why a call was refused at the dispatch layer, before execution started.
DispatchRefusalReason = Literal[
    "selection_incomplete",
    "strategy_not_registered",
    "strategy_not_active",
    "strategy_invalid",
    "handoff_refused",
    "execute_reused",
]

_REFUSAL_TEXT: dict[str, str] = {
    "selection_incomplete": "a strategy selection needs its registry and selection.",
    "strategy_not_registered": "the selected execution strategy is not registered.",
    "strategy_not_active": "the selected execution strategy is not active.",
    "strategy_invalid": "the active execution strategy does not match the selection.",
    "handoff_refused": "the execution strategy did not hand the call off for execution.",
    "execute_reused": "the execution strategy invoked execution more than once.",
}


@final
class DispatchRefused(RuntimeError):
    """Class-A refusal at the dispatch layer, before execution starts.

    ``code`` is distinct from every engine attempt code; in particular it
    is neither a denial by the engine nor an unknown commit outcome. Every
    reason except ``execute_reused`` is raised only when no guarded
    invocation started; ``execute_reused`` means a strategy invoked the
    single-use execution callback a second time, which the wrapper refused
    without running the guarded invocation again.
    """

    code = "DISPATCH_REFUSED"

    def __init__(self, reason: DispatchRefusalReason) -> None:
        self.reason = reason
        super().__init__(_REFUSAL_TEXT[reason])


def _checked_name(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string.")
    return value


@dataclass(frozen=True, slots=True)
class DispatchCall:
    """One identified call handed to an execution strategy for routing.

    Carries exactly the pinned action, the call's parameters, the
    caller-issued request key and the caller's principal/tenant names.
    It carries no grant, permission set, unit of work, session or
    provider: the execution place derives scope and intent itself and
    authorizes live. Parameters are snapshotted behind a read-only
    mapping, so a strategy cannot rewrite the call in flight.
    """

    action: DefinitionKey
    parameters: Mapping[str, object]
    request_key: str
    principal_id: str
    tenant_id: str

    def __post_init__(self) -> None:
        if type(self.action) is not DefinitionKey:
            raise TypeError("a dispatch call must name a pinned action definition.")
        if not isinstance(cast(object, self.parameters), Mapping):
            raise TypeError("dispatch parameters must be a mapping of named inputs.")
        parameters = dict(self.parameters)
        for name, value in parameters.items():
            if not isinstance(cast(object, name), str) or not name:
                raise TypeError("dispatch parameter names must be non-empty strings.")
            if isinstance(value, ReadGrant):
                raise TypeError("dispatch parameters must not carry issued grants.")
        _checked_name(self.request_key, "request_key")
        _checked_name(self.principal_id, "principal_id")
        _checked_name(self.tenant_id, "tenant_id")
        object.__setattr__(self, "parameters", MappingProxyType(parameters))


class ExecutionStrategy(Protocol):
    """How the host hands one identified call to its execution place.

    ``submit`` receives the identified call and a zero-argument execution
    callback owned by the host. Calling the callback runs the guarded
    invocation at the execution place, after live authorization there;
    the strategy decides only when and where that happens. A strategy is
    trusted host code, not a sandbox boundary: this seam limits what it
    can supply to the invocation, not what trusted code could do in
    general.
    """

    strategy_id: str
    version: str

    def submit[T](self, call: DispatchCall, execute: Callable[[], T]) -> T:
        """Hand ``call`` off and return the execution callback's result."""
        ...


def resolve_execution_strategy(
    registry: object = None,
    selection: object = None,
) -> ExecutionStrategy | None:
    """Resolve the host's strategy selection, or ``None`` for inline default.

    Selection is a registry act, in the same shape as a policy provider
    selection: both the registry and the exact selection are named, or
    neither is. A named strategy must be registered and active in that
    registry — registration alone, an unallowlisted plugin that could
    never activate, and a deactivated plugin all refuse — and the active
    handle must carry the pinned identity and version and a callable
    ``submit``. Every failure raises :class:`DispatchRefused`; there is
    no fallback to inline once a selection was made.
    """
    if registry is None and selection is None:
        return None
    if not isinstance(registry, PluginRegistry) or not isinstance(selection, PluginSelection):
        raise DispatchRefused("selection_incomplete")
    if selection.plugin_id not in registry.registered_ids:
        raise DispatchRefused("strategy_not_registered")
    handle = registry.active(selection.plugin_id)
    if handle is None:
        raise DispatchRefused("strategy_not_active")
    try:
        strategy_id = getattr(handle, "strategy_id", None)
        version = getattr(handle, "version", None)
        submit = getattr(handle, "submit", None)
    except Exception:
        raise DispatchRefused("strategy_invalid") from None
    if strategy_id != selection.plugin_id or version != selection.version or not callable(submit):
        raise DispatchRefused("strategy_invalid")
    return cast(ExecutionStrategy, handle)


def dispatch_identified_call[T](
    call: DispatchCall,
    *,
    execute: Callable[[], T],
    strategy_registry: object = None,
    strategy_selection: object = None,
) -> T:
    """Dispatch one identified call to the host-selected execution place.

    With no selection the call executes inline through ``execute``. With
    a selection, the resolved strategy's ``submit`` receives the call and
    a single-use wrapper around ``execute``; the wrapper takes no
    arguments, so the strategy cannot substitute parameters or a request
    key. A strategy that fails before invoking the wrapper, or returns
    without invoking it, refuses as class A with no backend detail. Once
    the wrapper ran, whatever the execution place produced — result,
    live refusal or error — propagates unchanged and is never retried.
    """
    if not isinstance(cast(object, call), DispatchCall):
        raise TypeError("dispatch needs an identified call.")
    if not callable(execute):
        raise TypeError("dispatch needs a guarded execution callback.")
    strategy = resolve_execution_strategy(strategy_registry, strategy_selection)

    started = False

    def run_once() -> T:
        nonlocal started
        if started:
            raise DispatchRefused("execute_reused")
        started = True
        return execute()

    if strategy is None:
        return run_once()
    try:
        result = strategy.submit(call, run_once)
    except DispatchRefused:
        raise
    except Exception:
        if started:
            raise
        raise DispatchRefused("handoff_refused") from None
    if not started:
        raise DispatchRefused("handoff_refused")
    return result
