"""Backend probes and the provider factory registry for the conformance runner.

A backend is usable only when a real adapter has been registered and its
runtime precondition is observable. An unavailable backend is reported as such;
the harness never substitutes a fake provider or a second SQLite file for it.
"""

from __future__ import annotations

import importlib.util
import os
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from codology.actions.engine import ScopedEngineProvider
from codology.read.query import SecureQueryProvider

POSTGRES_DRIVER = "psycopg"
POSTGRES_DSN_ENV = "CODOLOGY_TEST_POSTGRES_DSN"
POSTGRES_LIBPQ_ENV = ("PGHOST", "PGDATABASE", "PGUSER")


class Backend(StrEnum):
    """Deployment kinds the runner can describe."""

    SQLITE = "sqlite"
    POSTGRESQL = "postgresql"


class ConformanceProvider(ScopedEngineProvider, SecureQueryProvider, Protocol):
    """The read and write ports a conformance deployment must both expose."""


ProviderFactory = Callable[[Path], ConformanceProvider]


@dataclass(frozen=True, slots=True)
class BackendAvailability:
    """Observable precondition state; ``missing`` names what is absent."""

    backend: Backend
    available: bool
    missing: tuple[str, ...]
    detail: str


class MissingPrecondition(Exception):
    """Raised when a case asks an unavailable backend to run."""

    def __init__(self, backend: Backend, missing: tuple[str, ...]) -> None:
        self.backend = backend
        self.missing = tuple(missing)
        super().__init__(f"{backend.value} cannot run: {'; '.join(missing)}")


_PROVIDER_FACTORIES: dict[Backend, ProviderFactory] = {}


def register_provider(backend: Backend, factory: ProviderFactory) -> None:
    """Register a real adapter factory; a caller owns the dependency and DSN."""
    _PROVIDER_FACTORIES[backend] = factory


def assigned_provider(backend: Backend) -> ProviderFactory | None:
    """Return the registered factory without ever creating a stand-in."""
    return _PROVIDER_FACTORIES.get(backend)


def _sqlite_provider(path: Path) -> ConformanceProvider:
    """Build the shipped file-backed adapter over a fixture database."""
    from examples.atomic_approval.wiring import sqlite_provider

    return sqlite_provider(path)


register_provider(Backend.SQLITE, _sqlite_provider)


def probe_backend(backend: Backend) -> BackendAvailability:
    """Observe driver, endpoint and adapter registration without connecting."""
    factory = assigned_provider(backend)
    if backend is Backend.SQLITE:
        if factory is None:
            return BackendAvailability(
                backend,
                False,
                ("no SQLite provider is registered",),
                "SQLite file adapter is not available.",
            )
        return BackendAvailability(
            backend,
            True,
            (),
            "file-backed SQLite adapter registered; no endpoint is needed.",
        )

    missing: list[str] = []
    if importlib.util.find_spec(POSTGRES_DRIVER) is None:
        missing.append(f"{POSTGRES_DRIVER} 3 driver is not installed")
    endpoint = bool(os.environ.get(POSTGRES_DSN_ENV)) or all(
        bool(os.environ.get(name)) for name in POSTGRES_LIBPQ_ENV
    )
    if not endpoint:
        missing.append(
            f"endpoint is not configured (set {POSTGRES_DSN_ENV} or {'/'.join(POSTGRES_LIBPQ_ENV)})"
        )
    if factory is None:
        missing.append("no PostgreSQL provider is registered by this harness")
    detail = (
        "PostgreSQL target is not exercised; no substitute provider is used."
        if missing
        else "PostgreSQL driver, endpoint and adapter are registered."
    )
    return BackendAvailability(backend, not missing, tuple(missing), detail)


__all__ = [
    "POSTGRES_DSN_ENV",
    "POSTGRES_LIBPQ_ENV",
    "POSTGRES_DRIVER",
    "Backend",
    "BackendAvailability",
    "ConformanceProvider",
    "MissingPrecondition",
    "ProviderFactory",
    "assigned_provider",
    "probe_backend",
    "register_provider",
]
