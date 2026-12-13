"""Reference read-only adapter package, outside the core distribution.

A host selects this package explicitly: it publishes the replenishment
snapshot, declares this package's :func:`reference_resources` mapping and
the read capabilities it wants in an ``AdapterBindingRequest``, and passes
:func:`sqlite_readonly_factory` for its source file to
``bind_external_adapter``. The provider implements only the published SDK
read surface over this package's own physical layout.

Declaring the read capabilities is not a conformance result and not a
runtime proof. This package grants no write capability: the order Action
refuses at the host's binding gate before any handler or unit of work,
and nothing here falls back to an in-tree backend.
"""

from replenishment_reference_adapter.mapping import (
    PRODUCT,
    REFERENCE_MAPPING_VERSION,
    SUPPLIER,
    WAREHOUSE,
    reference_resources,
)
from replenishment_reference_adapter.provider import (
    ReplenishmentProvider,
    sqlite_readonly_factory,
)

__all__ = [
    "PRODUCT",
    "REFERENCE_MAPPING_VERSION",
    "SUPPLIER",
    "WAREHOUSE",
    "ReplenishmentProvider",
    "reference_resources",
    "sqlite_readonly_factory",
]
