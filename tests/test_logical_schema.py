"""Focused checks for the logical read schema and its projection boundary."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import cast

import pytest

from codology import (
    DefinitionKey,
    FieldAuthority,
    FieldGrant,
    FieldSpec,
    FieldValueRejected,
    LogicalSchema,
    ProjectionRefused,
    QueryRow,
    ReadRequest,
    SchemaError,
    checked_fields,
    describe_projection,
    project,
    project_row,
    visible_fields,
)
from codology.declarations import Link, ObjectType
from codology.read.query import issue_provenance

DEFINITION = DefinitionKey("schema.purchase_order", "1.0.0")


class PurchaseOrder(ObjectType):
    identity = "schema.purchase_order"
    version = "1.0.0"
    status: str
    note: str | None
    tax_id: str
    amount: int


class Budget(ObjectType):
    identity = "schema.budget"
    version = "1.0.0"
    code: str


class OrderWithLink(ObjectType):
    identity = "schema.order_with_link"
    version = "1.0.0"
    status: str
    budget = Link[Budget, "one", "navigable", "optional"]


def is_text(value: object) -> bool:
    return type(value) is str


def is_int(value: object) -> bool:
    return type(value) is int


def default_schema() -> LogicalSchema:
    return LogicalSchema(
        DEFINITION,
        PurchaseOrder,
        {
            "status": FieldSpec(is_text),
            "note": FieldSpec(
                is_text,
                required=False,
                nullable=True,
                descriptive={"description": "optional free text"},
            ),
            "tax_id": FieldSpec(is_text, descriptive={"sensitivity": "restricted"}),
            "amount": FieldSpec(
                is_int,
                required=False,
                default=0,
                descriptive={"unit": "minor units"},
            ),
        },
    )


@dataclass
class MutableAuthority:
    definition: DefinitionKey
    allowed: set[str]

    def permits(self, definition: DefinitionKey, name: str) -> bool:
        return self.definition == definition and name in self.allowed


def grant(*names: str) -> FieldGrant:
    return FieldGrant(DEFINITION, frozenset(names))


def test_valid_projection_exposes_only_selected_values() -> None:
    schema = default_schema()
    view = project(
        schema,
        {"status": "APPROVED", "note": None, "tax_id": "T-1", "amount": 40000},
        ReadRequest(("status", "note")),
        grant("status", "note"),
    )

    assert view.definition == DEFINITION
    assert view.selected == ("status", "note")
    assert view.values == {"status": "APPROVED", "note": None}
    assert view.status == "APPROVED"
    assert view.note is None
    assert "tax_id" not in view.values
    assert "amount" not in view.values


def test_nullable_null_is_distinct_from_an_omitted_optional_field() -> None:
    schema = default_schema()
    view = project(
        schema,
        {"status": "APPROVED", "note": None},
        ReadRequest(("status", "note", "amount")),
        grant("status", "note", "amount"),
    )

    assert view.values == {"status": "APPROVED", "note": None}
    assert "amount" not in view.values
    assert view.values["note"] is None


def test_declared_default_never_fills_a_missing_required_field() -> None:
    schema = LogicalSchema(
        DEFINITION,
        PurchaseOrder,
        {"tax_id": FieldSpec(is_text, required=True, default="UNKNOWN")},
    )

    with pytest.raises(FieldValueRejected):
        project(schema, {}, ReadRequest(("tax_id",)), grant("tax_id"))


@pytest.mark.parametrize(
    "values",
    [
        {},
        {"status": None},
        {"status": 42},
        {"status": "APPROVED", "tax_id": True},
    ],
    ids=("missing-required", "null-required", "wrong-type", "bool-as-text"),
)
def test_missing_null_and_wrong_type_never_issue_a_projection(
    values: Mapping[str, object],
) -> None:
    schema = default_schema()

    with pytest.raises(FieldValueRejected):
        project(schema, values, ReadRequest(("status", "tax_id")), grant("status", "tax_id"))


def test_bool_is_not_accepted_as_an_integer() -> None:
    schema = default_schema()

    with pytest.raises(FieldValueRejected):
        project(schema, {"amount": True}, ReadRequest(("amount",)), grant("amount"))


def test_denied_projection_field_refuses_the_whole_request() -> None:
    schema = default_schema()
    values = {"status": "APPROVED", "tax_id": "T-1"}

    with pytest.raises(ProjectionRefused) as refused:
        project(schema, values, ReadRequest(("status", "tax_id")), grant("status"))

    assert "tax_id" not in str(refused.value)
    assert "T-1" not in str(refused.value)


@pytest.mark.parametrize(
    "read_request",
    [
        ReadRequest(("status",), filters=("tax_id",)),
        ReadRequest(("status",), order=("tax_id",)),
    ],
    ids=("filter", "order"),
)
def test_denied_filter_or_order_field_refuses_before_any_value_is_read(
    read_request: ReadRequest,
) -> None:
    schema = default_schema()

    with pytest.raises(ProjectionRefused):
        checked_fields(schema, read_request, grant("status"))
    with pytest.raises(ProjectionRefused):
        project(schema, {"status": "APPROVED"}, read_request, grant("status"))


def test_missing_or_malformed_authority_fails_closed() -> None:
    schema = default_schema()
    request = ReadRequest(("status",))
    values = {"status": "APPROVED"}
    authorities: tuple[object, ...] = (
        None,
        object(),
        grant(),
        FieldGrant(DefinitionKey("other", "1.0.0"), frozenset({"status"})),
    )

    for candidate in authorities:
        authority = cast(FieldAuthority | None, candidate)
        with pytest.raises(ProjectionRefused):
            project(schema, values, request, authority)
        assert visible_fields(schema, authority) == ()


def test_current_authority_is_checked_on_every_call() -> None:
    schema = default_schema()
    request = ReadRequest(("status",))
    values = {"status": "APPROVED"}
    authority = MutableAuthority(DEFINITION, {"status"})

    first = project(schema, values, request, authority)
    assert first.status == "APPROVED"

    authority.allowed.clear()
    with pytest.raises(ProjectionRefused):
        project(schema, values, request, authority)
    assert visible_fields(schema, authority) == ()


def test_inspect_and_diagnostics_do_not_expose_hidden_fields() -> None:
    schema = default_schema()
    authority = grant("status", "amount")
    view = project(
        schema,
        {"status": "APPROVED", "tax_id": "T-1", "amount": 40000},
        ReadRequest(("status",)),
        authority,
    )

    assert set(describe_projection(view)) == {"status"}
    assert set(view.describe()) == {"status"}
    assert visible_fields(schema, authority) == ("status", "amount")
    assert "tax_id" not in repr(view)
    assert "amount" not in repr(view)
    assert "tax_id" not in dir(view)
    assert "amount" not in dir(view)
    hidden = "tax_id"
    with pytest.raises(AttributeError) as missing:
        getattr(view, hidden)
    assert "tax_id" not in str(missing.value)


def test_descriptive_metadata_neither_enforces_nor_grants() -> None:
    schema = LogicalSchema(
        DEFINITION,
        PurchaseOrder,
        {
            "status": FieldSpec(is_text, descriptive={"description": "state"}),
            "tax_id": FieldSpec(is_text, descriptive={"sensitivity": "restricted"}),
        },
    )
    request = ReadRequest(("status", "tax_id"))
    authority = grant("status", "tax_id")

    view = project(schema, {"status": "APPROVED", "tax_id": "T-1"}, request, authority)
    assert view.describe()["tax_id"]["sensitivity"] == "restricted"
    assert "accepts" not in view.describe()["tax_id"]
    with pytest.raises(FieldValueRejected):
        project(schema, {"status": 1, "tax_id": "T-1"}, request, authority)


@pytest.mark.parametrize(
    "make_spec",
    [
        lambda: FieldSpec(cast(Callable[[object], bool], "text")),
        lambda: FieldSpec(is_text, required=cast(bool, "yes")),
        lambda: FieldSpec(is_text, nullable=cast(bool, 1)),
        lambda: FieldSpec(is_int, default="40000"),
        lambda: FieldSpec(is_text, default=None),
        lambda: FieldSpec(is_text, descriptive={"": "empty"}),
        lambda: FieldSpec(is_text, descriptive={"unit": ["USD"]}),
    ],
    ids=(
        "validator",
        "required",
        "nullable",
        "default-type",
        "default-null",
        "metadata-key",
        "metadata-value",
    ),
)
def test_malformed_field_specs_are_refused_at_declaration(
    make_spec: Callable[[], FieldSpec],
) -> None:
    with pytest.raises(SchemaError):
        make_spec()


@pytest.mark.parametrize(
    "make_schema",
    [
        lambda: LogicalSchema(
            DefinitionKey("other", "1.0.0"), PurchaseOrder, {"status": FieldSpec(is_text)}
        ),
        lambda: LogicalSchema(DEFINITION, cast(type[object], 42), {"status": FieldSpec(is_text)}),
        lambda: LogicalSchema(DEFINITION, PurchaseOrder, {}),
        lambda: LogicalSchema(DEFINITION, PurchaseOrder, {"missing": FieldSpec(is_text)}),
        lambda: LogicalSchema(DEFINITION, PurchaseOrder, {"values": FieldSpec(is_text)}),
        lambda: LogicalSchema(DEFINITION, PurchaseOrder, {"status": cast(FieldSpec, object())}),
        lambda: LogicalSchema(
            DefinitionKey("schema.order_with_link", "1.0.0"),
            OrderWithLink,
            {"budget": FieldSpec(is_text)},
        ),
    ],
    ids=(
        "definition",
        "target-type",
        "empty",
        "undeclared",
        "reserved",
        "spec-type",
        "link-field",
    ),
)
def test_invalid_schema_shapes_are_refused_before_a_read(
    make_schema: Callable[[], LogicalSchema],
) -> None:
    with pytest.raises(SchemaError):
        make_schema()


@pytest.mark.parametrize(
    "selected",
    [(), ("status", "status"), ("definition",), "status"],
    ids=("empty", "duplicate", "reserved", "not-a-sequence"),
)
def test_invalid_read_requests_fail_closed(selected: object) -> None:
    with pytest.raises(SchemaError):
        ReadRequest(cast(tuple[str, ...], selected))


def test_unknown_requested_field_is_refused_without_naming_hidden_fields() -> None:
    schema = default_schema()
    request = ReadRequest(("status", "not_declared"))

    with pytest.raises(ProjectionRefused):
        checked_fields(schema, request, grant("status", "not_declared"))


def test_checked_fields_authorizes_extra_query_fields_without_naming_them() -> None:
    schema = default_schema()
    request = ReadRequest(("status",))

    assert checked_fields(schema, request, grant("status", "amount"), extra=("amount",)) == (
        "status",
    )
    with pytest.raises(ProjectionRefused) as refused:
        checked_fields(schema, request, grant("status"), extra=("tax_id",))
    assert "tax_id" not in str(refused.value)
    assert "T-1" not in str(refused.value)


def test_row_projection_requires_the_schemas_pinned_definition() -> None:
    schema = default_schema()
    request = ReadRequest(("status",))
    authority = grant("status")
    provenance = issue_provenance("tenant-a", ("team-1",))
    row = QueryRow.issue(DEFINITION, "PO-1", 3, {"status": "APPROVED"}, provenance=provenance)
    other = QueryRow.issue(
        DefinitionKey("other", "1.0.0"),
        "PO-1",
        3,
        {"status": "APPROVED"},
        provenance=provenance,
    )

    assert project_row(schema, row, request, authority).status == "APPROVED"
    with pytest.raises(ProjectionRefused):
        project_row(schema, other, request, authority)
