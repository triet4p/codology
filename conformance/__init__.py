"""Shared conformance harness for backend substitution cases.

The harness owns backend descriptors, fixture DDL/seed, an independent read
connection and a runner. It imports the declared business layer and the shipped
consumers unchanged; it does not reimplement a provider, a policy or a handler.
"""

from __future__ import annotations

from conformance.backends import (
    Backend,
    BackendAvailability,
    MissingPrecondition,
    assigned_provider,
    probe_backend,
    register_provider,
)
from conformance.runner import CaseResult, CaseStatus, RunOutcome, run_all, run_case
from conformance.topology import Topology, available_topologies, target_topologies

__all__ = [
    "Backend",
    "BackendAvailability",
    "CaseResult",
    "CaseStatus",
    "MissingPrecondition",
    "RunOutcome",
    "Topology",
    "assigned_provider",
    "available_topologies",
    "probe_backend",
    "register_provider",
    "run_all",
    "run_case",
    "target_topologies",
]
