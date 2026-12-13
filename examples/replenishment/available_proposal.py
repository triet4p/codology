"""Explainable replenishment proposals from the derived available stock.

A proposal is a typed, immutable explanation of one replenishment decision:
the exact versioned refs of the product and its warehouse and supplier
heads, the operands the caller was allowed to see (``on_hand``,
``reserved_stock`` and ``target_stock`` from one authorized projection, plus
the derived ``available_stock``), the shortage quantity decided through the
pinned ``AvailableStockShortage`` Function gate, the rule that decided it
with its reason code, and a fingerprint of every input above. The planner
recomputes that fingerprint and re-derives the quantity from the refs'
current rows: changing the reservation, the target or the supplier changes
the fingerprint (and, for stock inputs, the quantity and reason), so a
proposal built from stale inputs is recognizable instead of silently
trusted.

A proposal carries no authority. It names no permission, grant, principal,
action or request key, holds no capability, and cannot be committed: it is
evidence for a later planning step, which must re-check the exact refs
under its own live grants before anything is written. Descriptive fields
such as product or head names are deliberately absent — only identities
issued from governed reads travel here, so a field the caller's authority
denies cannot reach an explanation through this module, and refusals stay
static and value-free. Nothing here writes.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import cast

from codology.actions.function_call import FunctionCallDenied
from codology.model.snapshot import DefinitionKey
from codology.read.query import (
    OrderBy,
    QueryPolicy,
    QueryPredicate,
    QueryRow,
    VersionedRef,
)
from codology.read.schema import (
    FieldAuthority,
    ReadProjection,
    ReadRequest,
    project_row,
)
from examples.replenishment.available_shortage import (
    AvailableShortageGate,
    bind_available_shortage_gate,
    shortage_for_projection,
)
from examples.replenishment.available_shortage_set import verified_selection_rows
from examples.replenishment.available_stock import (
    AVAILABLE_STOCK,
    STOCK_UNIT,
    AvailableStockRefused,
    product_stock_schema,
    project_available_stock,
)
from examples.replenishment.binding import FixtureWiring
from examples.replenishment.model import (
    PRODUCT,
    SUPPLIER,
    WAREHOUSE,
    Product,
    Supplier,
    Warehouse,
    shortage_quantity,
)

_TARGET_FIELD = "target_stock"
_SELECTED = (AVAILABLE_STOCK.on_hand_field, AVAILABLE_STOCK.reserved_field, _TARGET_FIELD)

REASON_SHORTAGE = "available_stock_below_target"
REASON_SUFFICIENT = "available_stock_meets_target"

# Mirrors the portable gate's own static denial so a proposal refusal is
# indistinguishable from a single-object one; it carries no values.
_GATE_DENIED = "the function call was refused by the read gate."


@dataclass(frozen=True, slots=True)
class ProposalOperands:
    """The stock inputs one proposal explains, as the caller was allowed to see them."""

    on_hand: int
    reserved_stock: int
    target_stock: int
    available_stock: int

    def __post_init__(self) -> None:
        for value in (self.on_hand, self.reserved_stock, self.target_stock, self.available_stock):
            if type(value) is not int:
                raise ValueError("proposal operands must be integers.")
        if (
            self.on_hand < 0
            or self.reserved_stock < 0
            or self.reserved_stock > self.on_hand
            or self.target_stock < 0
            or self.available_stock < 0
        ):
            raise ValueError("proposal operands violate the stock invariant.")


@dataclass(frozen=True, slots=True)
class DecisionProposal:
    """One typed decision with its rule, operands, exact refs and input fingerprint.

    ``product``, ``warehouse`` and ``supplier`` are the exact refs issued
    from the governed rows the decision was computed over; ``rule`` is the
    exact Function revision that decided ``quantity``; ``reason_code`` is
    the outcome that rule reports for these operands. The proposal grants
    nothing: committing anything requires a later step to re-check these
    refs under live authority and recompute ``input_fingerprint``.
    """

    product: VersionedRef[Product]
    warehouse: VersionedRef[Warehouse]
    supplier: VersionedRef[Supplier]
    operands: ProposalOperands
    quantity: int
    rule: DefinitionKey
    reason_code: str
    input_fingerprint: str

    def __post_init__(self) -> None:
        if type(self.product) is not VersionedRef or self.product.definition != PRODUCT:
            raise ValueError("proposal product ref is not an exact product ref.")
        if type(self.warehouse) is not VersionedRef or self.warehouse.definition != WAREHOUSE:
            raise ValueError("proposal warehouse ref is not an exact warehouse ref.")
        if type(self.supplier) is not VersionedRef or self.supplier.definition != SUPPLIER:
            raise ValueError("proposal supplier ref is not an exact supplier ref.")
        if type(self.operands) is not ProposalOperands:
            raise ValueError("proposal operands are not typed proposal operands.")
        if type(self.quantity) is not int or self.quantity < 0:
            raise ValueError("proposal quantity must be a non-negative integer.")
        if type(self.rule) is not DefinitionKey:
            raise ValueError("proposal rule must be an exact definition ref.")
        expected_reason = REASON_SHORTAGE if self.quantity > 0 else REASON_SUFFICIENT
        if self.reason_code != expected_reason:
            raise ValueError("proposal reason does not match its quantity.")
        if self.quantity != shortage_quantity(
            self.operands.available_stock, self.operands.target_stock
        ):
            raise ValueError("proposal quantity does not match its operands and rule.")
        if type(self.input_fingerprint) is not str or not self.input_fingerprint.strip():
            raise ValueError("proposal fingerprint must be a non-empty string.")


def _require_invocable(gate: AvailableShortageGate) -> None:
    if gate.bound.permission not in gate.principal.permissions:
        raise FunctionCallDenied(_GATE_DENIED)


def _operands(projection: ReadProjection) -> ProposalOperands:
    """Typed operands from one projection the gate call already validated."""
    available_stock = project_available_stock(projection)
    values = projection.values
    operands: dict[str, int] = {}
    for field in (AVAILABLE_STOCK.on_hand_field, AVAILABLE_STOCK.reserved_field, _TARGET_FIELD):
        value = values.get(field)
        if type(value) is not int:
            raise AvailableStockRefused("available shortage operand is not an integer.")
        operands[field] = value
    return ProposalOperands(
        on_hand=operands[AVAILABLE_STOCK.on_hand_field],
        reserved_stock=operands[AVAILABLE_STOCK.reserved_field],
        target_stock=operands[_TARGET_FIELD],
        available_stock=available_stock,
    )


def _ref_parts(ref: VersionedRef[object]) -> list[object]:
    return [ref.definition.identity, ref.definition.version, ref.key, ref.instance_version]


def _input_fingerprint(
    product: VersionedRef[Product],
    warehouse: VersionedRef[Warehouse],
    supplier: VersionedRef[Supplier],
    operands: ProposalOperands,
    rule: DefinitionKey,
) -> str:
    """Digest of every input the decision rests on, in canonical form."""
    document = {
        "product": _ref_parts(product),
        "warehouse": _ref_parts(warehouse),
        "supplier": _ref_parts(supplier),
        "rule": [rule.identity, rule.version],
        "unit": STOCK_UNIT,
        "operands": {
            "on_hand": operands.on_hand,
            "reserved_stock": operands.reserved_stock,
            "target_stock": operands.target_stock,
            "available_stock": operands.available_stock,
        },
    }
    canonical = json.dumps(document, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(canonical).hexdigest()


def _build_proposal(
    gate: AvailableShortageGate,
    product_row: QueryRow[Product],
    warehouse_row: QueryRow[Warehouse],
    supplier_row: QueryRow[Supplier],
    operands: ProposalOperands,
    quantity: int,
) -> DecisionProposal:
    product_ref = product_row.as_ref()
    warehouse_ref = warehouse_row.as_ref()
    supplier_ref = supplier_row.as_ref()
    return DecisionProposal(
        product=product_ref,
        warehouse=warehouse_ref,
        supplier=supplier_ref,
        operands=operands,
        quantity=quantity,
        rule=gate.bound.function,
        reason_code=REASON_SHORTAGE if quantity > 0 else REASON_SUFFICIENT,
        input_fingerprint=_input_fingerprint(
            product_ref, warehouse_ref, supplier_ref, operands, gate.bound.function
        ),
    )


def _decide(
    gate: AvailableShortageGate,
    projection: ReadProjection,
) -> tuple[ProposalOperands, int]:
    """Quantity through the Function gate, plus the operands it saw."""
    quantity = shortage_for_projection(gate, projection)
    return _operands(projection), quantity


def proposal_for_product(
    wiring: FixtureWiring,
    authority: FieldAuthority | None,
    product_key: str,
    gate: AvailableShortageGate | None = None,
) -> DecisionProposal:
    """The explainable proposal for the one readable product ``product_key``.

    The product is read through the governed query, projected through the
    typed stock schema under the caller's current field authority, and
    decided through the Function gate; its warehouse and supplier links
    are then traversed under the wiring's grants. Any refusal — denied
    field, gate denial, unreadable link target — aborts the proposal:
    nothing partial is returned and no refusal names a withheld value.
    Computing the proposal writes nothing.

    Raises:
        LookupError: No readable product has that key, or a required link
            target is not readable.
        FunctionCallDenied: The gate's caller lacks the invoke permission
            (checked before any row is read).
        ProjectionRefused: The field authority denies a needed source.
        AvailableStockRefused: The typed sources refuse derivation.
    """
    resolved = gate if gate is not None else bind_available_shortage_gate()
    _require_invocable(resolved)
    row = wiring.read_product(product_key)
    projection = project_row(
        product_stock_schema(),
        cast(QueryRow[object], row),
        ReadRequest(selected=_SELECTED),
        authority,
    )
    operands, quantity = _decide(resolved, projection)
    return _build_proposal(
        resolved,
        row,
        wiring.warehouse_of(row),
        wiring.supplier_of(row),
        operands,
        quantity,
    )


def proposals_for_selection(
    wiring: FixtureWiring,
    authority: FieldAuthority | None,
    gate: AvailableShortageGate | None = None,
    *,
    predicate: QueryPredicate | None = None,
    order: OrderBy | None = None,
    policy: QueryPolicy | None = None,
    limit: int = 20,
) -> tuple[DecisionProposal, ...]:
    """Explainable proposals for every product of one authorized selection.

    The selection is resolved and verified complete exactly as in
    ``available_shortage_set.verified_selection_rows`` (the caller never
    supplies rows, pages or values), each member is decided through the
    Function gate over its own authorized projection, and the warehouse
    and supplier links are traversed whole-set under the wiring's grants.
    Any member refusal aborts the whole selection before anything is
    returned. A valid empty selection returns ``()``. Computing the
    proposals writes nothing.

    Raises:
        FunctionCallDenied: The gate's caller lacks the invoke permission.
        ProjectionRefused: The field authority denies a needed source.
        AvailableStockRefused: A member's typed sources refuse derivation.
        ShortageSetRefused: Pagination could not be verified complete.
        ReadDenied: The query or policy refuses the selection shape.
    """
    resolved = gate if gate is not None else bind_available_shortage_gate()
    rows = verified_selection_rows(
        wiring,
        resolved,
        predicate=predicate,
        order=order,
        policy=policy,
        limit=limit,
    )
    schema = product_stock_schema()
    request = ReadRequest(selected=_SELECTED)
    decided: list[tuple[QueryRow[Product], ProposalOperands, int]] = []
    for row in rows:
        projection = project_row(schema, cast(QueryRow[object], row), request, authority)
        operands, quantity = _decide(resolved, projection)
        decided.append((row, operands, quantity))
    warehouses = wiring.warehouses_of(rows)
    suppliers = wiring.suppliers_of(rows)
    proposals: list[DecisionProposal] = []
    for row, operands, quantity in decided:
        warehouse_row = warehouses.by_product[row.key]
        supplier_row = suppliers.by_product[row.key]
        proposals.append(
            _build_proposal(resolved, row, warehouse_row, supplier_row, operands, quantity)
        )
    return tuple(proposals)


__all__ = [
    "REASON_SHORTAGE",
    "REASON_SUFFICIENT",
    "DecisionProposal",
    "ProposalOperands",
    "proposal_for_product",
    "proposals_for_selection",
]
