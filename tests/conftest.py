"""Session fixture registration for installed-candidate proof lanes.

The fixture objects live in heavy support modules (wheel builders,
candidate runners). The wrappers below register the same fixture names
with the same scopes and import the support module only when a test
actually requests the fixture (or, for the autouse report fixture, when
a report destination is configured or a durable-workflows fixture is in
play). Delegation unwraps the underlying fixture function; no fixture
logic lives in this file. This keeps every lane under ``tests/`` --
including fast unit lanes that never request provisioning -- free of any
import-time coupling to those modules.
"""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from typing import Any, cast

import pytest

__all__ = [
    "_write_report",
    "audit_installed",
    "audit_provisioned",
    "installed",
    "provisioned",
    "provisioned_pair",
]


def _delegate(fixture_def: Any, *args: Any) -> Iterator[Any]:
    # Pytest's fixture definition does not expose __wrapped__ to pyright.
    fn = cast("Callable[..., Iterator[Any]]", fixture_def.__wrapped__)
    yield from fn(*args)


@pytest.fixture(scope="session")
def provisioned() -> Iterator[Any]:
    from durable_workflows_candidate_support import provisioned as real

    yield from _delegate(real)


@pytest.fixture(scope="session")
def installed(provisioned: Any) -> Iterator[Any]:
    from durable_workflows_candidate_support import installed as real

    yield from _delegate(real, provisioned)


@pytest.fixture(scope="session")
def audit_provisioned() -> Iterator[Any]:
    from installed_audit_candidate_support import audit_provisioned as real

    yield from _delegate(real)


@pytest.fixture(scope="session")
def audit_installed(audit_provisioned: Any) -> Iterator[Any]:
    from installed_audit_candidate_support import audit_installed as real

    yield from _delegate(real, audit_provisioned)


@pytest.fixture(scope="session")
def provisioned_pair() -> Iterator[Any]:
    from pending_restart_support import provisioned_pair as real

    yield from _delegate(real)


@pytest.fixture(scope="session", autouse=True)
def _write_report(request: pytest.FixtureRequest) -> Iterator[None]:
    durable_fixtures = {"installed", "provisioned"}
    if "CODOLOGY_DURABLE_WORKFLOWS_REPORT" in os.environ or (
        durable_fixtures & set(request.fixturenames)
    ):
        from durable_workflows_candidate_support import _write_report as real

        yield from _delegate(real)
    else:
        yield
