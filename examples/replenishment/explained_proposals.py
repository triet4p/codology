"""Explainable replenishment proposals for a chosen set, read over the reserved binding.

This is the developer-facing journey over the typed decision proposals:
the caller chooses a set of products through the same
predicate/order/policy/limit selector the proposal computation already
exposes, and receives one ``DecisionProposal`` per member — quantity,
reason, rule, exact refs and input fingerprint all decided by the pinned
Function gate inside ``available_proposal``. Nothing here restates
shortage arithmetic: rendering copies the proposal's own fields, and the
only selection logic is translating product keys into the governed
query's predicate vocabulary. Computing or rendering a proposal writes
nothing and grants nothing.

The database entry binds the reserved mapping (the profile whose source
carries an explicit ``reserved_stock``) and supplies this demo reader's
own narrow field grant for the three stock sources; a caller over
already-assembled wiring passes its own current field authority instead.
Profiles whose mapping carries no reservation source have no derived
available stock to decide from and refuse at the command selector —
never a synthesized or substituted reservation.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from codology.actions.function_call import (
    FunctionCallDenied,
    FunctionContractError,
    FunctionUnavailable,
)
from codology.adapters.sqlite.link_execution import LinkExecutionRejected
from codology.read.query import (
    AnyOf,
    Comparison,
    OrderBy,
    QueryPolicy,
    QueryPredicate,
    ReadDenied,
    VersionedRef,
)
from codology.read.schema import FieldAuthority, FieldGrant, ProjectionRefused
from examples.replenishment.available_proposal import (
    DecisionProposal,
    proposals_for_selection,
)
from examples.replenishment.available_stock import AVAILABLE_STOCK, bind_reserved
from examples.replenishment.binding import BindingRefused, FixtureWiring
from examples.replenishment.model import PRODUCT

# This demo reader's own field authority for the stock sources, the same
# narrow grant the proposal computation is exercised with in tests.
PRODUCT_STOCK_GRANT = FieldGrant(
    PRODUCT,
    frozenset({AVAILABLE_STOCK.on_hand_field, AVAILABLE_STOCK.reserved_field, "target_stock"}),
)


def product_selection(product_keys: Sequence[str]) -> QueryPredicate | None:
    """The governed predicate choosing exactly ``product_keys``, or any set when empty.

    Keys are stripped, blank entries dropped and duplicates collapsed in
    first-seen order; one key becomes a single equality comparison and
    several become a disjunction of them, evaluated inside the provider.
    An empty selection means every readable product, matching the
    proposal computation's own default.
    """
    keys = tuple(dict.fromkeys(key.strip() for key in product_keys if key.strip()))
    if not keys:
        return None
    comparisons = tuple(Comparison("id", "==", key) for key in keys)
    return comparisons[0] if len(comparisons) == 1 else AnyOf(comparisons)


def proposals_for_wiring(
    wiring: FixtureWiring,
    authority: FieldAuthority | None,
    *,
    predicate: QueryPredicate | None = None,
    order: OrderBy | None = None,
    policy: QueryPolicy | None = None,
    limit: int = 20,
) -> tuple[DecisionProposal, ...]:
    """Explained proposals for every product of one authorized selection.

    The selection is resolved and verified complete under the wiring's
    grants, each member is decided through the Function gate over its own
    authorized projection, and both links are traversed whole-set — the
    exact computation of ``available_proposal.proposals_for_selection``.
    Any member refusal aborts the whole set before anything is returned.
    """
    return proposals_for_selection(
        wiring,
        authority,
        predicate=predicate,
        order=order,
        policy=policy,
        limit=limit,
    )


def proposals_for_database(
    database: Path,
    *,
    predicate: QueryPredicate | None = None,
    order: OrderBy | None = None,
    policy: QueryPolicy | None = None,
    limit: int = 20,
    authority: FieldAuthority | None = PRODUCT_STOCK_GRANT,
) -> tuple[DecisionProposal, ...]:
    """Explained proposals over one existing reserved-fixture database file.

    Raises:
        BindingRefused: If ``database`` does not carry the reserved mapping;
            the file is never seeded, reset or migrated.
    """
    return proposals_for_wiring(
        bind_reserved(Path(database)),
        authority,
        predicate=predicate,
        order=order,
        policy=policy,
        limit=limit,
    )


def _ref_document(ref: VersionedRef[object]) -> dict[str, object]:
    """One exact issued ref as JSON-ready identity, version, key and revision."""
    return {
        "definition": {"identity": ref.definition.identity, "version": ref.definition.version},
        "key": ref.key,
        "instance_version": ref.instance_version,
    }


def render_decision_proposals(proposals: Sequence[DecisionProposal]) -> str:
    """Render the proposals as one JSON object, copying each proposal's own fields."""
    return json.dumps(
        {
            "proposals": [
                {
                    "product": _ref_document(proposal.product),
                    "warehouse": _ref_document(proposal.warehouse),
                    "supplier": _ref_document(proposal.supplier),
                    "operands": {
                        "on_hand": proposal.operands.on_hand,
                        "reserved_stock": proposal.operands.reserved_stock,
                        "target_stock": proposal.operands.target_stock,
                        "available_stock": proposal.operands.available_stock,
                    },
                    "quantity": proposal.quantity,
                    "reason_code": proposal.reason_code,
                    "rule": {
                        "identity": proposal.rule.identity,
                        "version": proposal.rule.version,
                    },
                    "input_fingerprint": proposal.input_fingerprint,
                }
                for proposal in proposals
            ]
        },
        indent=2,
        ensure_ascii=False,
    )


def run_propose(
    database: Path,
    *,
    predicate: QueryPredicate | None = None,
    order: OrderBy | None = None,
    policy: QueryPolicy | None = None,
    limit: int = 20,
    authority: FieldAuthority | None = PRODUCT_STOCK_GRANT,
) -> int:
    """Run the ``propose`` command over one existing reserved database file.

    Returns 0 on success, 2 when the file is missing or is not a regular
    file, and 1 when the reserved binding refuses the file or the decision
    for the chosen set is refused. This command never writes to the database.
    """
    target = Path(database)
    if not target.exists():
        print(f"error: database file does not exist: {target}", file=sys.stderr)
        print(
            "hint: create it first with "
            "python -m examples.replenishment.reserved_fixture --db <path>; "
            "existing files are never seeded, reset or migrated",
            file=sys.stderr,
        )
        return 2
    if not target.is_file():
        print(f"error: database path is not a file: {target}", file=sys.stderr)
        return 2
    try:
        proposals = proposals_for_database(
            target,
            predicate=predicate,
            order=order,
            policy=policy,
            limit=limit,
            authority=authority,
        )
    except BindingRefused as exc:
        print(f"error: binding refused for {target}: {exc}", file=sys.stderr)
        return 1
    except LookupError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except (FunctionCallDenied, FunctionUnavailable, FunctionContractError) as exc:
        print(f"error: function call refused: {exc}", file=sys.stderr)
        return 1
    except (ProjectionRefused, LinkExecutionRejected, ReadDenied) as exc:
        print(f"error: read refused: {exc}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"error: proposal refused: {exc}", file=sys.stderr)
        return 1
    print(render_decision_proposals(proposals))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m examples.replenishment.explained_proposals",
        description="Explain replenishment proposals from derived available stock (read-only).",
    )
    parser.add_argument(
        "--db",
        type=Path,
        required=True,
        help="path of the existing reserved-fixture database file to read",
    )
    parser.add_argument(
        "--product",
        action="append",
        default=[],
        metavar="KEY",
        help="choose one product key (repeatable); default is every readable product",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=20,
        help="products fetched per page while verifying the selection (default 20)",
    )
    args = parser.parse_args(argv)
    if args.limit < 1:
        parser.error("propose needs a positive --limit")
    return run_propose(
        args.db,
        predicate=product_selection(args.product),
        limit=args.limit,
    )


__all__ = [
    "PRODUCT_STOCK_GRANT",
    "main",
    "product_selection",
    "proposals_for_database",
    "proposals_for_wiring",
    "render_decision_proposals",
    "run_propose",
]

if __name__ == "__main__":
    raise SystemExit(main())
