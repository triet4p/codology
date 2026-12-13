"""Shortage for one product from its derived available stock, through the gate.

For a single product, the derived ``available_stock`` and the typed
``target_stock`` are read from one authorized projection, and the declared
``AvailableStockShortage`` Function is invoked through the portable Function
call gate under its own invoke permission. The shortage arithmetic itself
lives in one place (``shortage_quantity`` in the model declarations), shared
with the pre-existing on-hand journey: this module only supplies the derived
figure, and the older Function keeps its ``on_hand`` input meaning exactly
what it meant before.

Nothing here writes. The product row is read through the governed query,
the derived value is projected in memory, and the Function handler sees
only the two integers it is handed — no write port exists on that path.
A source that is missing, denied, mistyped, in the wrong unit, or in
violation of the stock invariant refuses before the Function is called;
a wrong Function revision refuses at bind time; a caller without the
invoke permission (for example after that permission was revoked) is
refused by the gate before the handler runs. No refusal substitutes a
zero or a partial result.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from typing import cast

from codology import DefinitionKey, LinkedDeclarations
from codology.actions.function_call import (
    BoundFunction,
    FunctionContract,
    bind_function,
    bind_function_contract,
    call_function,
)
from codology.adapters.value_codec import FieldCodec
from codology.model.snapshot import Snapshot, snapshot
from codology.model.value_types import LogicalType
from codology.read.query import Principal, QueryRow
from codology.read.schema import (
    FieldAuthority,
    ReadProjection,
    ReadRequest,
    project_row,
)
from examples.replenishment.available_stock import (
    AVAILABLE_STOCK,
    STOCK_UNIT,
    AvailableStockRefused,
    product_stock_schema,
    project_available_stock,
)
from examples.replenishment.binding import READER_IDENTITY, TENANT, FixtureWiring
from examples.replenishment.model import (
    AVAILABLE_STOCK_SHORTAGE,
    AVAILABLE_STOCK_SHORTAGE_PERMISSION,
    link_model,
)

_TARGET_FIELD = "target_stock"


@dataclass(frozen=True, slots=True)
class AvailableShortageGate:
    """The pinned pieces one ``AvailableStockShortage`` call needs."""

    published: Snapshot
    bound: BoundFunction
    linked: LinkedDeclarations
    contract: FunctionContract
    principal: Principal


def _int_codec(name: str) -> FieldCodec:
    return FieldCodec(name, LogicalType.INTEGER, lambda value: type(value) is int, True, False)


def bind_available_shortage_gate(
    function: DefinitionKey = AVAILABLE_STOCK_SHORTAGE,
    permissions: Collection[str] = (AVAILABLE_STOCK_SHORTAGE_PERMISSION,),
) -> AvailableShortageGate:
    """Pin one exact Function revision and its caller under the gate.

    Raises:
        Exception: The snapshot has no published definition at the exact
            requested revision; no other revision is substituted.
        FunctionUnavailable: The pinned definition is not a callable
            exported Function.
    """
    linked = link_model()
    published = snapshot(linked)
    bound = bind_function(published, function)
    contract = bind_function_contract(
        linked,
        bound,
        {
            "available_stock": _int_codec("available_stock"),
            _TARGET_FIELD: _int_codec(_TARGET_FIELD),
        },
        _int_codec("result"),
    )
    principal = Principal(READER_IDENTITY, TENANT, frozenset(permissions))
    return AvailableShortageGate(published, bound, linked, contract, principal)


def _target_stock(projection: ReadProjection) -> int:
    if _TARGET_FIELD not in projection.values:
        raise AvailableStockRefused("available shortage target is missing or denied.")
    if projection.describe().get(_TARGET_FIELD, {}).get("unit") != STOCK_UNIT:
        raise AvailableStockRefused("available shortage target unit does not match.")
    value = projection.values[_TARGET_FIELD]
    if type(value) is not int:
        raise AvailableStockRefused("available shortage target is not an integer.")
    return value


def shortage_for_projection(gate: AvailableShortageGate, projection: ReadProjection) -> int:
    """Units one projected product still needs, via the declared Function.

    The derived available stock and the target are taken from the same
    authorized typed projection. Derivation refuses first — missing or
    denied source, wrong unit or type, or a broken stock invariant — so
    invalid data never reaches the Function; the gate then checks the
    pinned revision and the caller's invoke permission before the handler
    runs.

    Raises:
        AvailableStockRefused: The projection cannot supply a typed,
            in-invariant derived available stock and target.
        FunctionCallDenied: The caller lacks the invoke permission.
        FunctionUnavailable: The pinned Function revision cannot be called.
    """
    available_stock = project_available_stock(projection)
    target_stock = _target_stock(projection)
    result = call_function(
        published=gate.published,
        bound=gate.bound,
        linked=gate.linked,
        principal=gate.principal,
        contract=gate.contract,
        parameters={"available_stock": available_stock, _TARGET_FIELD: target_stock},
    )
    return cast(int, result.value)


def shortage_for_product(
    wiring: FixtureWiring,
    authority: FieldAuthority | None,
    product_key: str,
    gate: AvailableShortageGate | None = None,
) -> int:
    """Units the one readable product ``product_key`` still needs.

    The product is read through the governed query, projected through the
    typed stock schema under the caller's current field authority, and
    decided through the Function gate exactly as in
    ``shortage_for_projection``. Computing the shortage writes nothing.

    Raises:
        LookupError: No readable product has that key.
        ProjectionRefused: The field authority denies a needed source.
        AvailableStockRefused: The typed sources refuse derivation.
        FunctionCallDenied: The caller lacks the invoke permission.
    """
    row = wiring.read_product(product_key)
    request = ReadRequest(
        selected=(
            AVAILABLE_STOCK.on_hand_field,
            AVAILABLE_STOCK.reserved_field,
            _TARGET_FIELD,
        )
    )
    projection = project_row(
        product_stock_schema(),
        cast(QueryRow[object], row),
        request,
        authority,
    )
    return shortage_for_projection(
        gate if gate is not None else bind_available_shortage_gate(),
        projection,
    )


__all__ = [
    "AvailableShortageGate",
    "bind_available_shortage_gate",
    "shortage_for_product",
    "shortage_for_projection",
]
