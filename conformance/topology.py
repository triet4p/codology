"""Independent deployment descriptors consumed by the shared runner.

Each topology carries its own database root, provider factory, fixture seed and
observer. Both descriptors point at the same expected outcome; only a backend
that has a registered real adapter and a met precondition can execute cases.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from conformance.backends import (
    Backend,
    BackendAvailability,
    ConformanceProvider,
    MissingPrecondition,
    ProviderFactory,
    assigned_provider,
    probe_backend,
)
from conformance.fixtures import EXPECTED, ExpectedOutcome, build_database
from conformance.observer import Observer, SqliteObserver


@dataclass(frozen=True, slots=True)
class Topology:
    """One runnable or explicitly unavailable deployment."""

    name: str
    backend: Backend
    availability: BackendAvailability
    provider_factory: ProviderFactory | None
    seed: Callable[[Path], Path] | None
    observer_factory: Callable[[Path], Observer] | None
    expected: ExpectedOutcome

    def require_provider(self, database: Path) -> ProviderFactory:
        """Return the real factory or name the missing preconditions."""
        if not self.availability.available or self.provider_factory is None:
            raise MissingPrecondition(self.backend, self.availability.missing)
        return self.provider_factory

    def new_provider(self, database: Path) -> ConformanceProvider:
        """Open a provider over this topology's fixture database."""
        return self.require_provider(database)(database)

    def require_seed(self, database: Path) -> Callable[[Path], Path]:
        """Return the DDL/seed builder for this topology."""
        if not self.availability.available or self.seed is None:
            raise MissingPrecondition(self.backend, self.availability.missing)
        return self.seed

    def require_observer(self, database: Path) -> Callable[[Path], Observer]:
        """Return the independent observer factory for this topology."""
        if not self.availability.available or self.observer_factory is None:
            raise MissingPrecondition(self.backend, self.availability.missing)
        return self.observer_factory


def available_topologies() -> tuple[Topology, ...]:
    """Descriptors whose preconditions are met and whose cases can run."""
    return tuple(item for item in target_topologies() if item.availability.available)


def target_topologies() -> tuple[Topology, Topology]:
    """The two independent deployment targets, in a fixed order."""
    sqlite = Topology(
        name="sqlite-file",
        backend=Backend.SQLITE,
        availability=probe_backend(Backend.SQLITE),
        provider_factory=assigned_provider(Backend.SQLITE),
        seed=build_database,
        observer_factory=SqliteObserver,
        expected=EXPECTED,
    )
    postgres = Topology(
        name="postgres-server",
        backend=Backend.POSTGRESQL,
        availability=probe_backend(Backend.POSTGRESQL),
        provider_factory=assigned_provider(Backend.POSTGRESQL),
        seed=None,
        observer_factory=None,
        expected=EXPECTED,
    )
    return sqlite, postgres


__all__ = ["Topology", "available_topologies", "target_topologies"]
