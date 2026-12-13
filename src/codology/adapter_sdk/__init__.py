"""Preview binding surface for external read adapters.

This submodule is the author-facing entry: a host declares the snapshot,
per-resource codec mappings with system columns and links, an explicit
narrow read-capability selection and a mapping version, and passes them
with an explicit adapter factory to :func:`bind_external_adapter`.

The published Preview list is exactly :data:`__all__` here. The root
package does not re-export these names: importing ``codology`` must stay
free of adapter modules and optional backend drivers, while this surface
pins the codec types an adapter author needs. Importing this submodule
loads no PostgreSQL, Databricks or SQLite adapter implementation and no
backend driver; capabilities beyond the read pair do not exist here, and
a declared capability is neither a conformance result nor a runtime proof.
"""

from codology.adapter_sdk.binding import (
    AdapterBindingError,
    AdapterBindingRequest,
    AdapterCapabilityRefused,
    AdapterFactory,
    AdapterMappingRefused,
    AdapterResource,
    BoundExternalAdapter,
    ExternalReadProvider,
    InvalidAdapterRequest,
    ReadCapability,
    bind_external_adapter,
)

__all__ = [
    "AdapterBindingError",
    "AdapterBindingRequest",
    "AdapterCapabilityRefused",
    "AdapterFactory",
    "AdapterMappingRefused",
    "AdapterResource",
    "BoundExternalAdapter",
    "ExternalReadProvider",
    "InvalidAdapterRequest",
    "ReadCapability",
    "bind_external_adapter",
]
