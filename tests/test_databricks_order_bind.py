"""Databricks order binding refuses at bind while prerequisites are unproven.

The read-only lab profile must never publish an order: its proof selects
only read capabilities, maps no purchase-order resource, declares no
scoped ledger auxiliary and assembles no logical order authority. The
physical caller identity — even a catalog owner able to write through
Unity Catalog — supplies none of those prerequisites, so
``bind_databricks_lab_order`` derives each gap from the proven binding
and its logical authority, lets ``bind_action`` refuse the derived
deployment as a pure plan check, and refuses before any statement of a
write path runs. A wiring whose facts satisfy every prerequisite is the
only way ``bind_action`` success can produce an order wiring.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from typing import cast

import pytest

from codology.adapters.databricks.adapter import (
    BoundDatabricks,
    DatabricksReadProvider,
    DatabricksSession,
)
from codology.adapters.databricks.binding import (
    DatabricksCapability,
    DatabricksProof,
)
from codology.model.snapshot import DefinitionKey
from codology.read.query import Principal, ReadGrant
from examples.replenishment.action import CREATE_PURCHASE_ORDER_PERMISSION
from examples.replenishment.binding import (
    LAB_DEFINITIONS,
    ORDERER_IDENTITY,
    READER_IDENTITY,
    SCOPE,
    TENANT,
    ProfileRefused,
    read_permission,
)
from examples.replenishment.databricks_profile import (
    DatabricksReadWiring,
    _order_prerequisite_gaps,  # pyright: ignore[reportPrivateUsage]
    bind_databricks_lab_order,
)
from examples.replenishment.model import (
    PRODUCT,
    PURCHASE_ORDER,
    SUPPLIER,
    WAREHOUSE,
)

_READ_MAPPED = frozenset({WAREHOUSE, SUPPLIER, PRODUCT})
_OWNER = "owner@example.com"


def _reader_principal() -> Principal:
    return Principal(
        READER_IDENTITY,
        TENANT,
        frozenset(read_permission(definition) for definition in LAB_DEFINITIONS),
    )


def _orderer_principal() -> Principal:
    definitions = (*LAB_DEFINITIONS, PURCHASE_ORDER)
    return Principal(
        ORDERER_IDENTITY,
        TENANT,
        frozenset(
            {
                *(read_permission(definition) for definition in definitions),
                CREATE_PURCHASE_ORDER_PERMISSION,
            }
        ),
    )


def _grants(
    principal_identity: str, definitions: tuple[DefinitionKey, ...]
) -> dict[DefinitionKey, ReadGrant]:
    return {
        definition: ReadGrant(
            principal_identity,
            definition,
            TENANT,
            (SCOPE,),
            read_permission(definition),
        )
        for definition in definitions
    }


def _read_facts() -> tuple[Principal, dict[DefinitionKey, ReadGrant]]:
    return _reader_principal(), _grants(READER_IDENTITY, LAB_DEFINITIONS)


def _orderer_facts() -> tuple[Principal, dict[DefinitionKey, ReadGrant]]:
    definitions = (*LAB_DEFINITIONS, PURCHASE_ORDER)
    return _orderer_principal(), _grants(ORDERER_IDENTITY, definitions)


def test_read_only_proof_gaps_name_every_missing_prerequisite() -> None:
    principal, grants = _read_facts()
    gaps = _order_prerequisite_gaps(
        capability_values=frozenset({"link", "read_ref"}),
        mapped_definitions=_READ_MAPPED,
        ledger_declared=False,
        principal=principal,
        grants=grants,
    )
    assert len(gaps) == 4
    joined = "; ".join(gaps)
    assert "selects no write capability" in joined
    assert "no mapped Databricks resource" in joined
    assert "no scoped request-ledger auxiliary" in joined
    assert "logical order authority is absent" in joined


def test_business_authority_alone_does_not_enable_order() -> None:
    principal, grants = _orderer_facts()
    gaps = _order_prerequisite_gaps(
        capability_values=frozenset({"link", "read_ref"}),
        mapped_definitions=_READ_MAPPED | {PURCHASE_ORDER},
        ledger_declared=True,
        principal=principal,
        grants=grants,
    )
    assert len(gaps) == 1
    assert "selects no write capability" in gaps[0]


def test_write_capability_alone_does_not_supply_business_authority() -> None:
    principal, grants = _read_facts()
    gaps = _order_prerequisite_gaps(
        capability_values=frozenset({"atomic", "create", "link", "read_ref"}),
        mapped_definitions=_READ_MAPPED | {PURCHASE_ORDER},
        ledger_declared=True,
        principal=principal,
        grants=grants,
    )
    assert len(gaps) == 1
    assert "logical order authority is absent" in gaps[0]


def test_all_prerequisites_proven_leave_no_gap() -> None:
    principal, grants = _orderer_facts()
    gaps = _order_prerequisite_gaps(
        capability_values=frozenset({"atomic", "create", "link", "read_ref"}),
        mapped_definitions=_READ_MAPPED | {PURCHASE_ORDER},
        ledger_declared=True,
        principal=principal,
        grants=grants,
    )
    assert gaps == ()


@dataclass(frozen=True, slots=True)
class _FakeCapability:
    """A proof capability value stand-in for a selection this binding cannot mint."""

    value: str


def _fake_wiring(
    *,
    capabilities: frozenset[object],
    mapped_definitions: frozenset[DefinitionKey],
    ledger_declared: bool,
    principal: Principal,
    grants: dict[DefinitionKey, ReadGrant],
) -> tuple[DatabricksReadWiring, dict[str, object]]:
    state: dict[str, object] = {"closed": False, "statements": []}

    def execute(statement: str, parameters: object = ()) -> list[tuple[object, ...]]:
        cast("list[str]", state["statements"]).append(statement)
        return []

    def close() -> None:
        state["closed"] = True

    session = SimpleNamespace(
        label=f"codology.databricks:cat.sch:{_OWNER}:warehouse-1",
        principal=_OWNER,
        executor=SimpleNamespace(execute=execute),
        close=close,
    )
    request_attributes: dict[str, object] = {
        "resources": tuple(
            SimpleNamespace(definition=definition) for definition in mapped_definitions
        ),
    }
    if ledger_declared:
        request_attributes["auxiliaries"] = object()
    bound = SimpleNamespace(
        proof=DatabricksProof(
            "cat",
            "sch",
            "warehouse-1",
            "map-v1",
            _OWNER,
            cast(frozenset[DatabricksCapability], capabilities),
            {},
            "digest",
        ),
        request=SimpleNamespace(**request_attributes),
    )
    wiring = DatabricksReadWiring(
        bound=cast(BoundDatabricks, bound),
        session=cast(DatabricksSession, session),
        provider=cast(DatabricksReadProvider, SimpleNamespace()),
        principal=principal,
        grants=grants,
    )
    return wiring, state


def test_order_bind_refuses_from_proof_before_any_write_statement() -> None:
    # The physical caller is the catalog owner; that identity is not one
    # of the facts the gate consults, so the refusal names the logical
    # prerequisites instead of accepting Unity Catalog data rights.
    principal, grants = _read_facts()
    wiring, state = _fake_wiring(
        capabilities=frozenset({DatabricksCapability.READ_REF, DatabricksCapability.LINK}),
        mapped_definitions=_READ_MAPPED,
        ledger_declared=False,
        principal=principal,
        grants=grants,
    )
    with pytest.raises(ProfileRefused) as caught:
        bind_databricks_lab_order(wiring=wiring)
    message = str(caught.value)
    assert "binding refused for order" in message
    assert "selects no write capability" in message
    assert "logical order authority is absent" in message
    assert "bind_action refused the deployment" in message
    assert "atomic_transaction" in message
    assert "No order was attempted" in message
    assert state["closed"] is True
    assert state["statements"] == []


def test_order_bind_returns_wiring_only_when_every_prerequisite_is_proven() -> None:
    principal, grants = _orderer_facts()
    fake_capabilities = frozenset(
        _FakeCapability(name) for name in ("atomic", "create", "link", "read_ref")
    )
    wiring, state = _fake_wiring(
        capabilities=fake_capabilities,
        mapped_definitions=_READ_MAPPED | {PURCHASE_ORDER},
        ledger_declared=True,
        principal=principal,
        grants=grants,
    )
    order_wiring = bind_databricks_lab_order(wiring=wiring)
    try:
        assert order_wiring.bound_action.session is not None
        assert (
            order_wiring.bound_action.session.session
            == "codology.databricks:cat.sch:owner@example.com:warehouse-1"
        )
        assert state["closed"] is False
    finally:
        order_wiring.close()
    assert state["closed"] is True
