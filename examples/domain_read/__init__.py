"""Independent two-domain governed queue-read fixtures and shared consumer."""

from examples.domain_read.consumer import (
    ConsumerPage,
    ConsumerReport,
    QueueConsumer,
    refusal,
)
from examples.domain_read.fixture import QueueFixture, build, queue_fixture
from examples.domain_read.manifest import FixtureManifest, load_manifest

__all__ = [
    "ConsumerPage",
    "ConsumerReport",
    "FixtureManifest",
    "QueueConsumer",
    "QueueFixture",
    "build",
    "load_manifest",
    "queue_fixture",
    "refusal",
]
