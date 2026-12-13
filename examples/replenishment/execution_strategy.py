"""Reference execution strategy running the guarded call on a worker thread.

This strategy lives outside the core dispatch seam: the host selects it
through its plugin registry like any other strategy, and it decides only
how the identified call reaches execution. It owns a bounded Python
thread executor whose lifecycle the host drives — through registry
activation and deactivation when the descriptor below is used, or through
``close()`` or the context-manager protocol when constructed directly.

``submit`` schedules the host's zero-argument execution callback on a
worker thread and blocks until that thread reports back. The callback is
the guarded path itself — live authorization plus the engine invoke, built
by the host — so this strategy opens no transaction, writes no business
row, ledger entry or outbox intent of its own, and delivers nothing. It
never retries, never falls back to inline execution on the caller's
thread, and imposes no timeout or cancellation: once the callback has
started on a worker, whatever it returns or raises is handed back
unchanged. An ambiguous outcome therefore reaches the caller exactly as
the guarded path produced it, to be reconciled under the original scope
and request key rather than reported as rolled back. Only a failure to
schedule the callback at all (for example on a closed executor) escapes
before execution starts, and the dispatch seam turns that into its typed
pre-execution refusal.

The handle records, for host measurement, how many submissions reached it
and on which threads executions actually started.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from threading import Lock, current_thread, get_ident

from codology.host.dispatch import DispatchCall
from codology.plugins.registry import PluginDescriptor, PluginLifecycleContext

__all__ = [
    "STRATEGY_API_VERSION",
    "STRATEGY_ID",
    "STRATEGY_VERSION",
    "ThreadExecutorStrategy",
    "executor_strategy_descriptor",
]

STRATEGY_ID = "replenishment.thread-executor-strategy"
STRATEGY_VERSION = "1.0.0"
STRATEGY_API_VERSION = "1"

_DEFAULT_MAX_WORKERS = 2
_DEFAULT_THREAD_NAME_PREFIX = "codology-executor"
_CONFIG_KEYS = frozenset({"max_workers", "thread_name_prefix"})


def _checked_max_workers(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("max_workers must be a positive integer.")
    return value


def _checked_thread_name_prefix(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("thread_name_prefix must be a non-empty string.")
    return value


class ThreadExecutorStrategy:
    """Run the host's execution callback on an owned worker-thread pool.

    The host owns the lifecycle: activate and deactivate through the
    plugin registry (the descriptor's deactivation hook closes the pool),
    or call :meth:`close` directly. Closing is a host-thread act, never
    made from inside an execution running on the pool itself.
    """

    strategy_id = STRATEGY_ID
    version = STRATEGY_VERSION

    def __init__(
        self,
        *,
        max_workers: int = _DEFAULT_MAX_WORKERS,
        thread_name_prefix: str = _DEFAULT_THREAD_NAME_PREFIX,
    ) -> None:
        self._executor = ThreadPoolExecutor(
            max_workers=_checked_max_workers(max_workers),
            thread_name_prefix=_checked_thread_name_prefix(thread_name_prefix),
        )
        self._lock = Lock()
        self._submit_calls = 0
        self._execution_threads: list[tuple[int, str]] = []
        self._closed = False

    @property
    def submit_calls(self) -> int:
        """How many ``submit`` calls reached this strategy."""
        with self._lock:
            return self._submit_calls

    @property
    def execution_threads(self) -> tuple[tuple[int, str], ...]:
        """``(thread ident, thread name)`` of each execution start, in order."""
        with self._lock:
            return tuple(self._execution_threads)

    @property
    def closed(self) -> bool:
        """Whether the host has closed the underlying executor."""
        with self._lock:
            return self._closed

    def submit[T](self, call: DispatchCall, execute: Callable[[], T]) -> T:
        """Run ``execute`` on a worker thread and return its result unchanged.

        The identified call is accepted for routing only; this strategy
        cannot supply or alter the parameters or request key, because the
        callback it schedules takes no arguments. A closed executor
        refuses here, before any execution starts; every other outcome —
        result, refusal or error from the guarded path — propagates
        exactly once, with no retry and no relabelling.
        """
        del call
        with self._lock:
            self._submit_calls += 1

        def run() -> T:
            thread = current_thread()
            with self._lock:
                self._execution_threads.append((get_ident(), thread.name))
            return execute()

        return self._executor.submit(run).result()

    def close(self) -> None:
        """Shut the owned executor down, waiting for running executions."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self._executor.shutdown(wait=True)

    def __enter__(self) -> ThreadExecutorStrategy:
        return self

    def __exit__(self, *args: object) -> None:
        del args
        self.close()


def _strategy_from_config(config: Mapping[str, object]) -> ThreadExecutorStrategy:
    unknown = set(config) - _CONFIG_KEYS
    if unknown:
        raise ValueError("unknown executor strategy setting(s).")
    return ThreadExecutorStrategy(
        max_workers=_checked_max_workers(config.get("max_workers", _DEFAULT_MAX_WORKERS)),
        thread_name_prefix=_checked_thread_name_prefix(
            config.get("thread_name_prefix", _DEFAULT_THREAD_NAME_PREFIX)
        ),
    )


def _close_on_deactivate(handle: object, context: PluginLifecycleContext) -> None:
    del context
    if isinstance(handle, ThreadExecutorStrategy):
        handle.close()


def executor_strategy_descriptor() -> PluginDescriptor:
    """The registry descriptor for this strategy, with its lifecycle hook."""
    return PluginDescriptor(
        plugin_id=STRATEGY_ID,
        version=STRATEGY_VERSION,
        api_version=STRATEGY_API_VERSION,
        factory=_strategy_from_config,
        on_deactivate=_close_on_deactivate,
    )
