"""Sample host-declared Databricks configuration — placeholders only.

Copy the *shape*, never the values: every angle-bracketed token below is a
placeholder to be filled from the host's own secret/config store at runtime.
This file is never imported by the skill's verification script and contains
no real workspace, warehouse, hostname, token, or credential of any kind.
"""

from codology.adapters.databricks.adapter import connect_databricks_sql
from codology.adapters.databricks.binding import (
    DatabricksBindingRequest,
    DatabricksCapability,
    DatabricksHost,
    DatabricksResource,
)
from codology.adapters.value_codec import CODEC_REVISION, FieldCodec, StorageProfile, ValueCodec
from codology.model.snapshot import DefinitionKey
from codology.model.value_types import LogicalType

# The host declaration carries NO credential: catalog/schema are plain
# identifiers, warehouse_id and mapping_version are host-chosen text, and
# reader_principal optionally pins the identity the live session must
# report as current_user() (binding.py, DatabricksHost).
host = DatabricksHost(
    catalog="<catalog-name>",
    schema="<schema-name>",
    warehouse_id="<warehouse-id>",
    mapping_version="<mapping-version>",
    reader_principal="<reader-principal>",
)

# One resource per mapped definition, pinned to Databricks storage; the
# physical source is always the explicit three-part
# <catalog-name>.<schema-name>.<table-name> (DatabricksResource). Shown
# for one definition only — a real binding declares every resource it
# reads, with its declared links (DatabricksLink), in the same shape.
product = DatabricksResource(
    ValueCodec(
        DefinitionKey("<definition-identity>", "<definition-version>"),
        CODEC_REVISION,
        StorageProfile.DATABRICKS,
        "<table-name>",
        {
            # FieldCodec(name, logical type, validator, required, nullable).
            "<text-field>": FieldCodec(
                "<text-field>", LogicalType.TEXT, lambda value: isinstance(value, str), True, False
            ),
        },
        {"<text-field>": "<physical-column>"},
    ),
    key_column="<key-column>",
    tenant_column="<tenant-column>",
    scope_column="<scope-column>",
    revision_column="<revision-column>",
)

# Read-only capabilities only: READ_REF, plus LINK when declared links are
# traversed. There is no write capability to select, and LINK requires
# READ_REF in the same request (binding.py, DatabricksCapability).
request = DatabricksBindingRequest(
    host,
    (product,),
    frozenset({DatabricksCapability.READ_REF, DatabricksCapability.LINK}),
)

# Form B1 transport (product host): the host installs
# databricks-sql-connector itself (it is not a Codology extra) and passes
# the runtime values from its secret store. The token stays inside this
# factory closure; it never lands on the binding or its proof. For the
# lab CLI-profile form instead, the host passes its own executor whose
# login lives in its Databricks CLI profile (form A/B2 in
# references/profile-and-binding.md) — no token appears in code at all.
connect = connect_databricks_sql(
    server_hostname="<server-hostname>",
    http_path="<http-path>",
    access_token="<access-token>",
)
