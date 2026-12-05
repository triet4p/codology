"""Reproducible author-to-consumer governed read example."""

from examples.governed_read.consumer import GovernedReadConsumer, RouteUnavailable, run
from examples.governed_read.model import CLINIC, LIBRARY, PROCUREMENT_FINANCE
from examples.governed_read.wiring import ExampleHost, build

__all__ = [
    "CLINIC",
    "LIBRARY",
    "PROCUREMENT_FINANCE",
    "ExampleHost",
    "GovernedReadConsumer",
    "RouteUnavailable",
    "build",
    "run",
]
